"""Discovery / enrollment handshake.

A client that wants a session sends *poll* datagrams to the panel.  When the panel IP is
known the polls go unicast; when it is not (auto-scan) they go to the discovery multicast
group.  A panel that recognizes the client (or, when it is in "add keypad" mode, any new
client) answers with a *challenge*; the client proves itself with an *answer*; the panel
then replies with a *bind* containing the session key and the initial IV for the TCP
session.  Enrolling a brand-new identity and reconnecting an enrolled one are the same
exchange -- the only difference is whether the panel is willing to answer an identity it
has not seen.

The packet layer (:class:`DiscoveryCodec`) is pure and deterministic given its ``rand``
source; the network layer is behind :class:`DiscoveryTransport` so it can be faked.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .const import (
    DISCOVERY_GROUP,
    DISCOVERY_PORT,
    IDENTITY_LEN,
    MARKER_BIND,
    MARKER_CHALLENGE,
)
from .crypto import aes_cbc_decrypt, aes_cbc_encrypt, discovery_key_iv
from .errors import HandshakeError, HandshakeTimeout

_LOGGER = logging.getLogger(__name__)

RandFn = Callable[[int], bytes]

# Only one handshake may own the (shared, fixed) discovery source port at a time.
_HANDSHAKE_LOCK = asyncio.Lock()


def challenge_response_bytes(challenge: bytes) -> bytes:
    """Derive the 5 bytes the answer must echo from a decrypted challenge."""
    if len(challenge) < 14:
        raise ValueError("challenge too short")
    c = challenge
    return bytes(
        [
            (c[4] + c[5] + c[6] + c[7]) & 0xFF,
            (c[6] + c[7] + c[8] + c[9]) & 0xFF,
            (c[8] + c[9] + c[10] + c[11]) & 0xFF,
            (c[10] + c[11] + c[12] + c[13]) & 0xFF,
            (c[2] + c[3] + c[4] + c[5]) & 0xFF,
        ]
    )


def build_plaintext(identity: bytes, head: bytes, selector_byte: int, tail: bytes) -> bytes:
    """Build the 16-byte poll/answer plaintext.

    ``head`` -> bytes 0..3, ``selector_byte`` -> byte 10, ``tail`` -> bytes 11..14.  For a poll
    these are random; for an answer ``head``/``selector_byte`` echo the challenge response bytes.
    """
    if len(identity) != IDENTITY_LEN or len(head) != 4 or len(tail) != 4:
        raise ValueError("bad field length")
    b = bytearray(16)
    b[0:4] = head
    b[10] = selector_byte & 0xFF
    b[4:10] = identity
    b[11:15] = tail
    selector = b[10] & 3
    sums = (
        b[4] + b[5] + b[6],
        b[5] + b[7] + b[9],
        b[4] + b[6] + b[8],
        b[7] + b[8] + b[9],
    )
    pos = ((b[10] & 0x30) >> 4) + 0xB
    b[15] = abs((sums[selector] & 0xFF) - b[pos]) & 0xFF
    # Identity bytes are masked in place, left to right (each uses already-masked inputs).
    for i in range(6):
        b[i + 4] = (b[i + 4] ^ b[i] ^ b[i + 1]) & 0xFF
    return bytes(b)


def plaintext_chain_byte(plaintext: bytes) -> int:
    """The running ``chain_byte`` value a packet hands to the *next* packet (``[0] + [3]``)."""
    return (plaintext[0] + plaintext[3]) & 0xFF


@dataclass(frozen=True)
class Poll:
    packet: bytes
    chain_byte: int  # the chain byte the panel uses to encrypt its challenge


@dataclass(frozen=True)
class Answer:
    packet: bytes
    chain_byte: int  # the chain byte the panel uses to encrypt the bind


#: The numbers of the panel's four keypad entries.
KEYPAD_NUMBERS = range(120, 124)


@dataclass(frozen=True)
class Bind:
    """Result of a successful handshake: everything needed to open the TCP session."""

    panel_key: bytes
    next_iv: bytes
    panel_ip: str

    @property
    def keypad_number(self) -> int | None:
        """The panel's number for this keypad (120 to 123, as on its Keypad screen).

        Byte 2 of the decrypted bind: seen as 121 on an L7000 and 123 on an L5100, each the entry
        that the panel's own screen lists with our ID.
        """
        number = self.next_iv[2]
        return number if number in KEYPAD_NUMBERS else None


def ip_to_bytes(ip: str) -> bytes:
    """Dotted quad -> 4 bytes in the *reversed* order the bind carries it."""
    return bytes(int(x) for x in reversed(ip.split(".")))


def bytes_to_ip(raw: bytes) -> str:
    """Inverse of :func:`ip_to_bytes`."""
    return ".".join(str(x) for x in reversed(raw))


class DiscoveryCodec:
    """Pure packet encoder/decoder for one (identity, client address) pair."""

    def __init__(self, identity: bytes, client_octet: int, rand: RandFn = os.urandom) -> None:
        if len(identity) != IDENTITY_LEN:
            raise ValueError("identity must be 6 bytes")
        if not 0 <= client_octet <= 255:
            raise ValueError("client_octet must be a byte")
        self.identity = identity
        self.client_octet = client_octet
        self._rand = rand

    def _encrypt(self, plaintext: bytes, chain_byte: int) -> bytes:
        key, iv = discovery_key_iv(self.client_octet, chain_byte)
        return aes_cbc_encrypt(key, iv, plaintext)

    def decrypt(self, data: bytes, chain_byte: int) -> bytes:
        key, iv = discovery_key_iv(self.client_octet, chain_byte)
        return aes_cbc_decrypt(key, iv, data)

    def poll(self) -> Poll:
        """Build an idle poll (encrypted with chain_byte = 0)."""
        head = self._rand(4)
        selector_byte = self._rand(1)[0]
        tail = self._rand(4)
        plain = build_plaintext(self.identity, head, selector_byte, tail)
        return Poll(self._encrypt(plain, 0), plaintext_chain_byte(plain))

    def parse_challenge(self, data: bytes, poll_chain_byte: int) -> bytes | None:
        """Return the decrypted challenge if ``data`` is one, else ``None``."""
        if len(data) < 16 or len(data) % 16:
            return None
        plain = self.decrypt(data, poll_chain_byte)
        return plain if plain[:2] == MARKER_CHALLENGE and len(plain) >= 14 else None

    def answer(self, challenge: bytes, poll_chain_byte: int) -> Answer:
        """Build the answer to a decrypted challenge."""
        response = challenge_response_bytes(challenge)
        plain = build_plaintext(self.identity, response[0:4], response[4], self._rand(4))
        return Answer(self._encrypt(plain, poll_chain_byte), plaintext_chain_byte(plain))

    def parse_bind(self, data: bytes, chain_byte: int, panel_ip: str | None = None) -> Bind | None:
        """Return the :class:`Bind` if ``data`` decrypts to one under ``chain_byte``."""
        if len(data) != 32:
            return None
        plain = self.decrypt(data, chain_byte)
        if plain[:2] != MARKER_BIND:
            return None
        ip_raw = plain[8:12]
        if panel_ip is not None and ip_raw != ip_to_bytes(panel_ip):
            return None
        return Bind(plain[16:32], plain[:16], bytes_to_ip(ip_raw))

    def find_bind(self, data: bytes, chain_byte: int, panel_ip: str | None) -> Bind | None:
        """Parse a bind at the expected ``chain_byte``; if the panel IP is known, also tolerate a
        different ``chain_byte`` by trying all 256 (the 4-byte IP match keeps this unambiguous)."""
        bind = self.parse_bind(data, chain_byte, panel_ip)
        if bind is not None or panel_ip is None:
            return bind
        for guess in range(256):
            if guess == chain_byte:
                continue
            bind = self.parse_bind(data, guess, panel_ip)
            if bind is not None:
                _LOGGER.debug("bind decrypted with an unexpected chain byte %#04x", guess)
                return bind
        return None


class DiscoveryTransport(Protocol):
    """Datagram transport used by :func:`handshake` (fakeable in tests)."""

    async def send(self, data: bytes) -> None: ...

    async def recv(self, timeout: float) -> tuple[bytes, str] | None:
        """Next datagram as ``(data, source_ip)``, or ``None`` on timeout."""

    def close(self) -> None: ...


def local_ip_for(panel_ip: str) -> str:
    """The local IPv4 address the OS would use to reach ``panel_ip`` (sends nothing)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((panel_ip, DISCOVERY_PORT))
        return str(s.getsockname()[0])
    finally:
        s.close()


class UnicastTransport:
    """UDP transport that sends polls directly to the panel's unicast address.

    Used when the panel IP is already known, so multicast is not required.
    The panel replies unicast to our source port.  Pass ``bind_port=DISCOVERY_PORT``
    for enrollment (the panel only challenges unknown identities from port 2562).  An L7000
    (firmware 07.00700) also answers an already-enrolled identity only from port 2562 (3 of 3
    handshakes from it, 0 of 3 from an ephemeral port); an L5100 answers from any port.
    """

    def __init__(self, panel_ip: str, *, port: int = DISCOVERY_PORT, bind_port: int = 0) -> None:
        self._dest = (panel_ip, port)
        self._bind_port = bind_port
        self._queue: asyncio.Queue[tuple[bytes, str]] = asyncio.Queue()
        self._transport: asyncio.DatagramTransport | None = None

    async def open(self) -> UnicastTransport:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            if self._bind_port != 0:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                with contextlib.suppress(OSError):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.bind(("0.0.0.0", self._bind_port))
            sock.setblocking(False)
        except OSError as err:
            sock.close()
            raise HandshakeError(f"cannot open discovery socket: {err}") from err
        queue = self._queue

        class _Proto(asyncio.DatagramProtocol):
            def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
                queue.put_nowait((data, addr[0]))

        loop = asyncio.get_running_loop()
        try:
            self._transport, _ = await loop.create_datagram_endpoint(_Proto, sock=sock)
        except BaseException:  # includes cancellation: never leak the bound discovery port
            sock.close()
            raise
        return self

    async def send(self, data: bytes) -> None:
        if self._transport is None:
            raise HandshakeError("transport closed")
        self._transport.sendto(data, self._dest)

    async def recv(self, timeout: float) -> tuple[bytes, str] | None:
        try:
            return await asyncio.wait_for(self._queue.get(), timeout)
        except TimeoutError:
            return None

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None


class MulticastTransport:
    """Real UDP transport: fixed source port, multicast TTL 1, pinned to one interface."""

    def __init__(
        self,
        local_ip: str,
        *,
        group: str = DISCOVERY_GROUP,
        port: int = DISCOVERY_PORT,
        bind_port: int | None = None,
    ) -> None:
        self._dest = (group, port)
        self._queue: asyncio.Queue[tuple[bytes, str]] = asyncio.Queue()
        self._transport: asyncio.DatagramTransport | None = None
        self._local_ip = local_ip
        self._bind_port = port if bind_port is None else bind_port

    async def open(self) -> MulticastTransport:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                with contextlib.suppress(OSError):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
            sock.setsockopt(
                socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(self._local_ip)
            )
            sock.bind(("0.0.0.0", self._bind_port))
            sock.setblocking(False)
        except OSError as err:
            sock.close()
            raise HandshakeError(f"cannot open discovery socket: {err}") from err
        queue = self._queue

        class _Proto(asyncio.DatagramProtocol):
            def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
                queue.put_nowait((data, addr[0]))

        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(_Proto, sock=sock)
        return self

    async def send(self, data: bytes) -> None:
        if self._transport is None:
            raise HandshakeError("transport closed")
        self._transport.sendto(data, self._dest)

    async def recv(self, timeout: float) -> tuple[bytes, str] | None:
        try:
            return await asyncio.wait_for(self._queue.get(), timeout)
        except TimeoutError:
            return None

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None


async def _await_bind(
    transport: DiscoveryTransport,
    codec: DiscoveryCodec,
    answer: Answer,
    panel_addr: str,
    expected_ip: str | None,
    window: float,
) -> Bind | None:
    end = time.monotonic() + window
    while (left := end - time.monotonic()) > 0:
        got = await transport.recv(left)
        if got is None:
            return None
        data, src = got
        if src != panel_addr:
            continue
        bind = codec.find_bind(data, answer.chain_byte, expected_ip)
        if bind is not None:
            return bind
    return None


async def run_handshake(
    transport: DiscoveryTransport,
    codec: DiscoveryCodec,
    *,
    panel_ip: str | None = None,
    timeout: float = 90.0,
    poll_interval: float = 3.0,
    answer_window: float = 3.0,
    on_challenge: Callable[[str], None] | None = None,
) -> Bind:
    """Drive the handshake over an already-open ``transport``.

    Polls every ``poll_interval`` seconds until a panel answers with a valid challenge and
    then binds, or ``timeout`` elapses (:class:`HandshakeTimeout`).  A panel only answers
    an identity it knows, unless it is in "add keypad" mode.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        poll = codec.poll()
        await transport.send(poll.packet)
        window_end = min(time.monotonic() + poll_interval, deadline)
        while (left := window_end - time.monotonic()) > 0:
            got = await transport.recv(left)
            if got is None:
                break
            data, src = got
            if panel_ip is not None and src != panel_ip:
                continue
            challenge = codec.parse_challenge(data, poll.chain_byte)
            if challenge is None:
                continue
            _LOGGER.debug("challenge from %s", src)
            if on_challenge is not None:
                on_challenge(src)
            answer = codec.answer(challenge, poll.chain_byte)
            await transport.send(answer.packet)
            bind = await _await_bind(transport, codec, answer, src, panel_ip, answer_window)
            if bind is not None:
                return bind
            break  # no bind: poll again
    raise HandshakeTimeout("no panel completed the handshake")


async def handshake(
    identity: bytes,
    *,
    panel_ip: str | None = None,
    local_ip: str | None = None,
    enrollment: bool = False,
    fixed_port: bool = True,
    timeout: float = 90.0,
    poll_interval: float = 3.0,
    on_challenge: Callable[[str], None] | None = None,
    rand: RandFn = os.urandom,
) -> Bind:
    """Enroll ``identity`` (panel in add-keypad mode) or reconnect it, over real UDP.

    When ``panel_ip`` is known the polls are always sent unicast.  The socket is bound to
    ``DISCOVERY_PORT`` when ``fixed_port`` is true (the default) or for enrollment
    (``enrollment=True``, which always uses it: the panel only challenges unknown identities from
    that port, even over unicast).  Reconnecting an enrolled identity also needs the fixed port:
    an L7000 (firmware 07.00700) answers it only from port 2562, while an L5100 answers from any
    source port.  ``fixed_port=False`` selects an ephemeral port, which suits only the latter.
    The fixed port is shared by every handshake in the process (``_HANDSHAKE_LOCK`` serializes
    them, and the socket is bound with SO_REUSEADDR), so two panels never collide.

    When ``panel_ip`` is ``None`` (auto-scan path), multicast is used and ``local_ip``
    is required to select the outbound interface.  When ``panel_ip`` is known,
    ``local_ip`` is ignored and may be omitted.
    """
    if local_ip is None:
        if panel_ip is None:
            raise ValueError("local_ip is required when panel_ip is unknown")
        local_ip = local_ip_for(panel_ip)
    codec = DiscoveryCodec(identity, int(local_ip.split(".")[-1]), rand)
    async with _HANDSHAKE_LOCK:
        transport: DiscoveryTransport
        if panel_ip is not None:
            bind_port = DISCOVERY_PORT if (enrollment or fixed_port) else 0
            transport = await UnicastTransport(panel_ip, bind_port=bind_port).open()
        else:
            transport = await MulticastTransport(local_ip).open()
        try:
            return await run_handshake(
                transport,
                codec,
                panel_ip=panel_ip,
                timeout=timeout,
                poll_interval=poll_interval,
                on_challenge=on_challenge,
            )
        finally:
            transport.close()


async def run_scan(
    transport: DiscoveryTransport,
    codec: DiscoveryCodec,
    *,
    timeout: float = 120.0,
    poll_interval: float = 3.0,
    settle: float = 6.0,
) -> list[str]:
    """Poll for panels without answering any challenge (so nothing is enrolled).

    Returns the sorted addresses that sent a valid challenge, as soon as ``settle`` seconds
    have passed since the first one (to let slower panels answer too), or whatever was found
    when ``timeout`` elapses (possibly nothing).
    """
    deadline = time.monotonic() + timeout
    found: set[str] = set()
    settle_end: float | None = None
    while time.monotonic() < deadline:
        if settle_end is not None and time.monotonic() >= settle_end:
            break
        poll = codec.poll()
        await transport.send(poll.packet)
        window_end = min(time.monotonic() + poll_interval, deadline)
        while (left := window_end - time.monotonic()) > 0:
            got = await transport.recv(left)
            if got is None:
                break
            data, src = got
            if codec.parse_challenge(data, poll.chain_byte) is None:
                continue
            if settle_end is None:
                settle_end = time.monotonic() + settle
            found.add(src)
    return sorted(found, key=lambda ip: tuple(int(p) for p in ip.split(".")))


async def scan(
    local_ip: str,
    *,
    timeout: float = 120.0,
    poll_interval: float = 3.0,
    settle: float = 6.0,
    rand: RandFn = os.urandom,
) -> list[str]:
    """Find panels waiting for a new keypad on the network behind ``local_ip``.

    A throwaway identity is used and no challenge is ever answered, so the panel does not
    record anything.  A panel only challenges an unknown identity while it is in keypad
    enrollment mode.
    """
    identity = bytearray(rand(6))
    identity[0] = (identity[0] & 0xFC) | 0x02
    codec = DiscoveryCodec(bytes(identity), int(local_ip.split(".")[-1]), rand)
    async with _HANDSHAKE_LOCK:
        transport = await MulticastTransport(local_ip).open()
        try:
            return await run_scan(
                transport, codec, timeout=timeout, poll_interval=poll_interval, settle=settle
            )
        finally:
            transport.close()
