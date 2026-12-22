"""Async TCP session with the panel.

One :class:`Session` is one connection.  It owns the framing state (the client->panel IV
ratchet and the message counters), correlates replies with requests, dispatches state
pushes, and sends keep-alives.  It never reconnects by itself: when the connection ends,
for whatever reason, pending requests fail and ``on_close`` fires; the caller (the
connection manager) decides what to do next -- typically a fresh discovery handshake,
because the session key/IV are single-use.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from . import commands
from .codec import Push, Rejected, Response, command_ids, encode_command, parse_payload
from .commands import Command
from .const import SESSION_PORT
from .crypto import aes_cbc_encrypt, pkcs7_pad
from .discovery import Bind
from .errors import CommandTimeout, FramingError, ProtocolError, QueryRejected, SessionError
from .framing import FrameParser, TxIvRatchet, build_frame, decode_panel_frame

_LOGGER = logging.getLogger(__name__)

RandFn = Callable[[int], bytes]
PushCallback = Callable[[Push], None]
CloseCallback = Callable[[Exception | None], None]


#: A "ghost" (see below) is dropped after this long even if its barrier reply never comes.
GHOST_FALLBACK_SECONDS = 30.0


@dataclass
class _Pending:
    ids: tuple[int, int] | None
    future: asyncio.Future[Response]
    #: Set once the request timed out or was cancelled with no reply: the entry stays in the queue
    #: as a "ghost" that absorbs the late reply, until the barrier sent after it is answered.
    ghost_until: float | None = None
    ghost_seq: int = 0
    #: For a barrier: the newest ghost it releases when its reply arrives.
    barrier_for: int = 0


def _describe(command: Command | str) -> str:
    return repr(command) if isinstance(command, Command) else repr(Command(command))


class Session:
    """A live, encrypted session with one panel."""

    def __init__(
        self,
        host: str,
        bind: Bind,
        *,
        port: int = SESSION_PORT,
        connect_timeout: float = 5.0,
        command_timeout: float = 10.0,
        keepalive_interval: float | None = 30.0,
        on_push: PushCallback | None = None,
        on_unsolicited: Callable[[Response], None] | None = None,
        on_close: CloseCallback | None = None,
        rand: RandFn = os.urandom,
    ) -> None:
        self._host = host
        self._port = port
        self._key = bind.panel_key
        self._rx_iv = bind.next_iv
        self._tx = TxIvRatchet(bind.next_iv)
        self._connect_timeout = connect_timeout
        self._command_timeout = command_timeout
        self._keepalive_interval = keepalive_interval
        self._on_push = on_push
        self._on_unsolicited = on_unsolicited
        self._on_close = on_close
        self._rand = rand

        self._parser = FrameParser()
        self._panel_frames = 0  # frames received and processed so far
        self._pending: deque[_Pending] = deque()
        self._ghost_seq = 0
        self._send_lock = asyncio.Lock()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._keepalive_task: asyncio.Task[None] | None = None
        self._closed = False
        self._close_notified = False

    # ---- lifecycle ----------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._closed

    async def connect(self, *, hello: bool = True) -> None:
        """Open the TCP connection and start the reader (and keep-alive) tasks.

        With ``hello`` (the default) the first message is a keep-alive; a panel that rejects the
        session closes the socket, which surfaces here as :class:`SessionError` instead of on the
        caller's first real command.
        """
        if self._writer is not None:
            raise SessionError("already connected")
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port), self._connect_timeout
            )
        except (OSError, TimeoutError) as err:
            raise SessionError(f"cannot connect to {self._host}:{self._port}: {err}") from err
        self._read_task = asyncio.create_task(self._read_loop(), name="bobcat_holler.read")
        if hello:
            try:
                await self.request(commands.keepalive())
            except BaseException:  # incl. cancellation: never leave a half-open session behind
                await self.close()
                raise
        if self._keepalive_interval:
            self._keepalive_task = asyncio.create_task(
                self._keepalive_loop(), name="bobcat_holler.keepalive"
            )

    async def close(self) -> None:
        """Close the connection and wait for the background tasks to finish."""
        await self._shutdown(None)
        current = asyncio.current_task()
        tasks = [
            t for t in (self._read_task, self._keepalive_task) if t is not None and t is not current
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            # asyncio.wait neither re-raises the tasks' outcome nor swallows *our own*
            # cancellation (a suppress(CancelledError) around ``await task`` would, which let a
            # cancelled caller carry on as if nothing happened).
            await asyncio.wait(tasks)

    async def _shutdown(self, error: Exception | None) -> None:
        if self._closed:
            return
        self._closed = True
        while self._pending:
            pending = self._pending.popleft()
            if not pending.future.done():
                pending.future.set_exception(
                    error if isinstance(error, SessionError) else SessionError("session closed")
                )
                pending.future.exception()  # mark retrieved; the waiter re-raises it
        writer, self._writer = self._writer, None
        if writer is not None:
            writer.close()
        # Tell the owner *before* the best-effort wait below: a state change must never depend on
        # an await that a cancellation (e.g. connect() failing and calling close()) can cut short.
        if not self._close_notified:
            self._close_notified = True
            if self._on_close is not None:
                try:
                    self._on_close(error)
                except Exception:  # pragma: no cover - defensive
                    _LOGGER.exception("on_close callback failed")
        if writer is not None:
            with contextlib.suppress(Exception):  # never CancelledError: that must propagate
                await writer.wait_closed()

    # ---- sending ------------------------------------------------------------------------
    async def _send_raw(self, text: str, pending: _Pending | None = None) -> None:
        writer = self._writer
        if writer is None or self._closed:
            raise SessionError("not connected")
        async with self._send_lock:
            if self._closed:
                raise SessionError("not connected")
            inner = self._rand(4)
            # The first message of a session is sent without the NUL terminator; every later
            # message carries it.
            body = encode_command(text, terminate=self._tx.sent != 0)
            plain = pkcs7_pad(inner + body)
            cipher = aes_cbc_encrypt(self._key, self._tx.iv, plain)
            frame = build_frame(cipher, self._panel_frames & 0xFF, self._tx.sent & 0xFF)
            # Register the reply slot in the same critical section as the write, so the
            # pending queue order is exactly the wire order (bare acks are matched FIFO).
            if pending is not None:
                self._pending.append(pending)
            try:
                writer.write(frame)
                # The frame is on its way: move the ratchet NOW.  A cancellation during the drain
                # must not leave it behind, or the panel cannot decode the next frame.
                self._tx.advance(inner)
                await writer.drain()
            except OSError as err:
                if pending is not None:
                    with contextlib.suppress(ValueError):
                        self._pending.remove(pending)
                raise SessionError(f"send failed: {err}") from err

    async def request(self, command: Command | str, timeout: float | None = None) -> Response:
        """Send a command and wait for the panel's reply.

        Replies are matched on the ``(sid, cid)`` pair the command carries, or -- for
        commands that carry none -- the next bare ack (``='A``).  Raises
        :class:`CommandTimeout` if nothing arrives in time, and :class:`QueryRejected` at once if the
        panel refuses the query (``='A:0,"E@P"``, a reply over ~1 KB).
        """
        text = command.text if isinstance(command, Command) else command
        loop = asyncio.get_running_loop()
        pending = _Pending(command_ids(text), loop.create_future())
        try:
            _LOGGER.debug("tx %s", _describe(command))
            await self._send_raw(text, pending)
            return await asyncio.wait_for(
                asyncio.shield(pending.future), timeout or self._command_timeout
            )
        except TimeoutError as err:
            await self._abandon(pending)
            raise CommandTimeout(f"no reply to {_describe(command)}") from err
        except asyncio.CancelledError:
            await self._abandon(pending)
            raise
        finally:
            if pending.ghost_until is None:
                with contextlib.suppress(ValueError):
                    self._pending.remove(pending)
            if not pending.future.done():
                pending.future.cancel()

    async def _abandon(self, pending: _Pending) -> None:
        """A request gave up (timeout or cancellation) without a reply.

        The panel may still answer, late, and the zone queries all carry the same ids, so that late
        reply must not be credited to the next one (it once parsed a status reply as the zone
        list).  The request stays in the queue as a *ghost* that absorbs the late reply, and a
        keep-alive is sent right behind it as a *barrier*: the panel answers in order, so when the
        barrier's reply arrives any late reply has either come already or never will, and the ghost
        is released.  A panel that never answers one optional query therefore costs nothing for the
        queries after it.
        """
        if pending.ids is None or pending.future.done() or self._closed:
            return
        self._ghost_seq += 1
        seq = pending.ghost_seq = self._ghost_seq
        pending.ghost_until = asyncio.get_running_loop().time() + GHOST_FALLBACK_SECONDS
        text = commands.keepalive().text
        loop = asyncio.get_running_loop()
        barrier = _Pending(
            command_ids(text),
            loop.create_future(),
            ghost_until=loop.time() + GHOST_FALLBACK_SECONDS,
            barrier_for=seq,
        )
        # (a stalled connection must not hold up a cancelled caller, and a closing session needs no
        # barrier)
        try:
            with contextlib.suppress(SessionError, TimeoutError):
                async with asyncio.timeout(self._command_timeout):
                    await self._send_raw(text, barrier)
        finally:
            if barrier not in self._pending:
                # No barrier is waiting behind the ghost, so nothing would ever release it: drop it
                # now instead of letting it swallow a genuine reply until the fallback time.
                with contextlib.suppress(ValueError):
                    self._pending.remove(pending)

    def _release_ghosts(self, seq: int) -> None:
        """The barrier behind ghost ``seq`` was answered: no late reply of theirs can still come."""
        for pending in list(self._pending):
            if pending.ghost_seq and pending.ghost_seq <= seq:
                self._pending.remove(pending)

    # ---- receiving ----------------------------------------------------------------------
    async def _read_loop(self) -> None:
        reader = self._reader
        assert reader is not None
        error: Exception | None = None
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    error = SessionError("panel closed the connection")
                    break
                for frame in self._parser.feed(data):
                    payload = decode_panel_frame(frame, self._key, self._rx_iv)
                    self._panel_frames += 1
                    for message in parse_payload(payload):
                        self._dispatch(message)
        except asyncio.CancelledError:
            raise
        except (ProtocolError, OSError) as err:
            error = err if isinstance(err, SessionError) else SessionError(str(err))
            if isinstance(err, FramingError):
                _LOGGER.warning("dropping session: %s", err)
        except Exception as err:
            _LOGGER.exception("unexpected error in session reader")
            error = SessionError(f"reader failed: {err}")
        finally:
            await self._shutdown(error)

    def _dispatch(self, message: object) -> None:
        if isinstance(message, Push):
            _LOGGER.debug("push %s%s=%r", message.partition, message.kind, message.value)
            self._call(self._on_push, message)
        elif isinstance(message, Rejected):
            self._dispatch_rejected(message)
        elif isinstance(message, Response):
            ids = None if message.sid is None else (message.sid, message.cid)
            now = asyncio.get_running_loop().time()
            for pending in list(self._pending):
                if pending.ghost_until is not None and pending.ghost_until < now:
                    self._pending.remove(pending)  # nothing came in time: forget it
                    continue
                if pending.ids != ids:
                    continue
                if pending.barrier_for:  # the keep-alive behind abandoned requests: released
                    self._pending.remove(pending)  # at once, so a reply right behind it is safe
                    self._release_ghosts(pending.barrier_for)
                    return
                if pending.ghost_seq:  # the late reply of an abandoned request
                    self._pending.remove(pending)
                    _LOGGER.debug("late reply %s absorbed", ids)
                    return
                if not pending.future.done():
                    pending.future.set_result(message)
                    return
            _LOGGER.debug("unmatched response %s", ids)
            self._call(self._on_unsolicited, message)
        else:
            _LOGGER.debug("unrecognised panel message: %r", message)

    def _dispatch_rejected(self, message: Rejected) -> None:
        """Fail the request a ``='A:0,"E@P"`` refusal belongs to.

        The refusal carries no sid/cid, so it is matched by *order*: it answers the OLDEST
        outstanding entry of the queue.  That is the same in-order assumption the barrier logic
        already makes (the panel answers in the order it was asked), and a refusal is only ever
        seen for a query sent on its own.  If the oldest entry is a ghost (an abandoned request) the
        refusal is its late reply: the ghost is consumed and no live request fails because of it.
        A barrier at the head is consumed like an answered barrier.  Entries whose future is
        already done (a caller that just gave up) are skipped, and expired ghosts are dropped.
        """
        now = asyncio.get_running_loop().time()
        for pending in list(self._pending):
            if pending.ghost_until is not None and pending.ghost_until < now:
                self._pending.remove(pending)  # nothing came in time: forget it
                continue
            if pending.barrier_for:
                self._pending.remove(pending)
                self._release_ghosts(pending.barrier_for)
                return
            if pending.ghost_seq:  # the late refusal of an abandoned request
                self._pending.remove(pending)
                _LOGGER.debug("late refusal absorbed")
                return
            if pending.future.done():
                continue
            pending.future.set_exception(QueryRejected(message.code, message.position))
            pending.future.exception()  # mark retrieved; the waiter re-raises it
            return
        _LOGGER.debug("unmatched refusal A:0,%s@%s", message.code, message.position)

    @staticmethod
    def _call(callback: Callable[..., None] | None, arg: object) -> None:
        if callback is None:
            return
        try:
            callback(arg)
        except Exception:
            _LOGGER.exception("callback failed")

    # ---- keep-alive ---------------------------------------------------------------------
    async def _keepalive_loop(self) -> None:
        assert self._keepalive_interval
        try:
            while True:
                await asyncio.sleep(self._keepalive_interval)
                try:
                    await self.request(commands.keepalive())
                except SessionError as err:
                    _LOGGER.warning("keep-alive failed: %s", err)
                    await self._shutdown(err)
                    return
        except asyncio.CancelledError:
            raise
