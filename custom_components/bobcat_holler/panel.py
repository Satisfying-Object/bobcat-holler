"""Connection manager for one panel (no Home Assistant imports).

:class:`PanelClient` owns the life cycle that the protocol layer deliberately leaves out:
handshake -> TCP session -> initial snapshot -> push subscription, then supervision with
reconnects (the session key/IV are single-use, so every reconnect is a fresh handshake).

Failure model.  A panel that does not know our identity -- or is simply off the network --
answers nothing at all, so those two cases look identical on the wire.  They are told apart by
probing the panel's TCP port: *reachable but silent for a long time* means the keypad entry was
removed from the panel, and :attr:`PanelClient` reports it through ``on_auth_lost`` once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace

from .const import (
    AUTH_LOST_AFTER,
    HANDSHAKE_TIMEOUT,
    PUSH_CADENCE_MAX,
    PUSH_CADENCE_PROOF,
    PUSH_CHECK_INTERVAL,
    PUSH_SILENCE,
    PUSH_SILENCE_WEDGED,
    ZONE_DEBOUNCE,
    ZONE_REFRESH_FAST,
    ZONE_REFRESH_FAST_FOR,
    ZONE_REFRESH_INTERVAL,
    ZONE_RESCAN_DELAY,
)
from .partition import interpret
from .problems import (
    PanelFlags,
    PanelProblems,
    has_panel_records,
    parse_flag_records,
    parse_panel_flags,
    parse_panel_push,
    parse_problem_records,
)
from .protocol import (
    Bind,
    CommandTimeout,
    HandshakeError,
    HandshakeTimeout,
    PartitionOptions,
    PartitionState,
    Push,
    QueryRejected,
    Response,
    Session,
    SessionError,
    commands,
    handshake,
    parse_partition_options,
    parse_partition_state,
)
from .protocol.codec import Field
from .protocol.commands import Command
from .protocol.const import SESSION_PORT
from .zones import (
    QUIET,
    ZoneInfo,
    ZoneSettings,
    ZoneStatus,
    parse_extras,
    parse_names,
    parse_records,
    parse_settings,
    parse_state_records,
    with_extras,
)

_LOGGER = logging.getLogger(__name__)

# Index of the partition-state string inside the partition-config reply; it has the same
# format as the value of a ``0P=s`` push.
_CONFIG_STATE_INDEX = 10

HandshakeFn = Callable[..., Awaitable[Bind]]
SessionFactory = Callable[
    [str, Bind, Callable[[Push], None], Callable[[Exception | None], None]], Session
]
ProbeFn = Callable[[str], Awaitable[bool]]
Listener = Callable[[], None]
PushListener = Callable[[Push], None]


@dataclass(frozen=True, slots=True)
class PanelStatus:
    """What we currently know about the panel."""

    connected: bool = False
    firmware: str | None = None
    keypad_number: int | None = None  # which of the panel's keypad entries is ours (120 to 123)
    #: How many times the zones were read (at every connect and every rescan).  A rescan that finds
    #: nothing new changes nothing else, and this tells a listener that one happened.
    zone_reads: int = 0
    partition: PartitionState | None = None
    options: PartitionOptions | None = None  # installer options, read when connecting
    exit_restarted: bool = False  # the panel restarted this arming's exit delay (one is allowed)
    last_error: str | None = None
    reconnects: int = 0
    zones: Mapping[int, ZoneInfo] = field(default_factory=dict)
    zone_status: Mapping[int, ZoneStatus] = field(default_factory=dict)
    #: Zones still marked "supervision lost" whose sensor has been heard from since: the panel
    #: keeps the mark until an Off sequence.
    supervision_latched: frozenset[int] = frozenset()
    problems: PanelProblems | None = None  # None until the panel reports (see _on_push)
    flags: PanelFlags | None = None  # what the panel itself is doing; None until it says


#: Wrong TYPED codes allowed within a window before the code checks are refused for a while.  The
#: panel documents no lockout of its own, and 10,000 codes are few: without this, anyone who can
#: call an action in Home Assistant (a leaked token, a wall tablet) could try them all.  Two
#: tiers: a burst (5 in 10 minutes pauses for 5) and slow guessing (10 in 24 hours pauses for an
#: hour).  The failures are kept, so after a pause the next wrong code locks again at once; only a
#: right code clears them.  The stored code is never counted or blocked: whoever can call an action
#: can already act with it, and blocking it would stop an automation that disarms on arrival.
CODE_MAX_FAILURES = 5
CODE_FAILURE_WINDOW = 600.0
CODE_LOCKOUT = 300.0
CODE_DAILY_MAX = 10
CODE_DAILY_WINDOW = 86400.0
CODE_DAILY_LOCKOUT = 3600.0


class CodeLockedOut(Exception):
    """Too many wrong codes recently; ``seconds`` is how long the checks stay refused."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"code checks refused for {seconds:.0f} s")
        self.seconds = seconds


class PanelUnavailable(Exception):
    """The panel could not be reached/used.  ``no_answer`` means the discovery handshake got no
    reply at all; ``reachable`` says whether the panel's TCP port accepted a connection."""

    def __init__(
        self, message: str, *, no_answer: bool = False, reachable: bool | None = None
    ) -> None:
        super().__init__(message)
        self.no_answer = no_answer
        self.reachable = reachable


async def tcp_probe(host: str, port: int = SESSION_PORT, timeout: float = 3.0) -> bool:
    """True if ``host:port`` accepts a TCP connection (nothing is sent)."""
    try:
        _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except OSError, TimeoutError:
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


def _default_session_factory(
    host: str,
    bind: Bind,
    on_push: Callable[[Push], None],
    on_close: Callable[[Exception | None], None],
) -> Session:
    return Session(host, bind, on_push=on_push, on_close=on_close)


async def session_validate_code(session: Session, code: str) -> bool:
    """Ask the panel whether ``code`` is a valid user code (changes nothing on the panel)."""
    reply = await session.request(commands.validate_code(code))
    return reply.fields[:1] == (1,)


class PanelClient:
    """Keeps one authenticated session to the panel alive and mirrors its state."""

    def __init__(
        self,
        host: str,
        identity: bytes,
        *,
        handshake_fn: HandshakeFn = handshake,
        session_factory: SessionFactory = _default_session_factory,
        probe: ProbeFn = tcp_probe,
        on_auth_lost: Callable[[], None] | None = None,
        handshake_timeout: float = HANDSHAKE_TIMEOUT,
        backoff_initial: float = 1.0,
        backoff_max: float = 60.0,
        auth_lost_after: float = AUTH_LOST_AFTER,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        zone_refresh_interval: float | None = ZONE_REFRESH_INTERVAL,
        zone_refresh_fast: float = ZONE_REFRESH_FAST,
        zone_refresh_fast_for: float = ZONE_REFRESH_FAST_FOR,
        push_silence: float | None = PUSH_SILENCE,
        push_silence_wedged: float = PUSH_SILENCE_WEDGED,
        push_check_interval: float = PUSH_CHECK_INTERVAL,
    ) -> None:
        self._host = host
        self._identity = identity
        self._handshake = handshake_fn
        self._session_factory = session_factory
        self._probe = probe
        self._on_auth_lost = on_auth_lost
        self._handshake_timeout = handshake_timeout
        self._backoff_initial = backoff_initial
        self._backoff_max = backoff_max
        self._auth_lost_after = auth_lost_after
        self._sleep = sleep
        self._clock = clock
        self._wall_clock = wall_clock
        self._rng = rng or random.Random()
        self._zone_refresh_interval = zone_refresh_interval
        self._zone_refresh_fast = zone_refresh_fast
        self._zone_refresh_fast_for = zone_refresh_fast_for
        self._push_silence = push_silence  # None disables the push watchdog
        self._push_silence_wedged = push_silence_wedged
        self._push_check_interval = push_check_interval
        self._fast_until = 0.0  # until this time (self._clock) the zones are re-read often
        self._fast_event = asyncio.Event()
        self._zone_task: asyncio.Task[None] | None = None
        self._problems_task: asyncio.Task[None] | None = None
        # The panel's own records were found in the second window of the zone table, so only that
        # one is read (see ``_read_problems``).
        self._problems_high = False
        self._zone_info_task: asyncio.Task[None] | None = None
        self._rescan_due = False  # read the zones when the running test mode ends
        self._missing_once: set[int] = set()  # zones the last scan did not find
        self._code_failures: list[float] = []  # when recent wrong codes were seen
        self._code_locked_until = 0.0
        #: Called when the wrong-code record changed, so it can be saved (see ``__init__``).
        self.code_failures_changed: Callable[[], None] | None = None
        # Called when typed codes start being refused, with how many wrong ones led to it.
        self.code_lockout_started: Callable[[int], None] | None = None
        self._rescan_task: asyncio.Task[None] | None = None
        self._zone_dirty = False
        self._push_task: asyncio.Task[None] | None = None
        self._last_push_at: float | None = None  # self._clock() when the panel last said anything
        self._push_cadence_seen = 0  # short gaps in a row: proof that this panel repeats itself
        self._push_watchdog_armed = False  # only then is silence treated as a dead link
        self._push_probed = False  # one probe per silence, not one per check
        # Set once if this panel will not answer the alarm report delay, so the query without
        # ``t`` is sent from then on.  Never unset: a panel does not grow
        # the field, and retrying it every rescan would mean a timeout every rescan.
        self._config_without_report_delay = False

        self._ever_connected = False  # True after the first successful session
        self._status = PanelStatus()
        self._listeners: list[Listener] = []
        self._push_listeners: list[PushListener] = []
        self._session: Session | None = None
        self._lost = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._silent_since: float | None = None
        self._auth_lost_fired = False

    # ---- public state -------------------------------------------------------------------
    @property
    def status(self) -> PanelStatus:
        return self._status

    @property
    def host(self) -> str:
        return self._host

    def add_listener(self, callback: Listener) -> Callable[[], None]:
        """Call ``callback`` whenever :attr:`status` changes.  Returns an unsubscribe function."""
        self._listeners.append(callback)
        return lambda: self._remove(self._listeners, callback)

    def add_push_listener(self, callback: PushListener) -> Callable[[], None]:
        """Call ``callback`` for every raw push (including repeats and zone pushes)."""
        self._push_listeners.append(callback)
        return lambda: self._remove(self._push_listeners, callback)

    @staticmethod
    def _remove(items: list, item: object) -> None:  # type: ignore[type-arg]
        with contextlib.suppress(ValueError):
            items.remove(item)

    # ---- life cycle ---------------------------------------------------------------------
    async def async_start(self) -> None:
        """Connect once (raising :class:`PanelUnavailable` on failure) and start supervising."""
        if self._task is not None:
            raise RuntimeError("already started")
        self._stopping = False
        try:
            await self._connect_once()
        except (HandshakeError, SessionError, OSError) as err:
            raise await self._unavailable(err) from err
        self._task = asyncio.create_task(self._supervise(), name="bobcat_holler.supervisor")

    async def async_stop(self) -> None:
        """Stop supervising and close the session (idempotent)."""
        self._stopping = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.wait({task})  # see Session.close: keeps *our* cancellation intact
        await self._drop_session()

    async def async_wait_status(
        self, predicate: Callable[[PanelStatus], bool], timeout: float
    ) -> bool:
        """Wait until ``predicate(status)`` holds; False if ``timeout`` seconds pass first."""
        if predicate(self._status):
            return True
        done = asyncio.Event()

        def check() -> None:
            if predicate(self._status):
                done.set()

        remove = self.add_listener(check)
        try:
            async with asyncio.timeout(timeout):
                await done.wait()
        except TimeoutError:
            return False
        finally:
            remove()
        return True

    # ---- commands -----------------------------------------------------------------------
    async def async_request(self, command: Command | str) -> Response:
        """Send ``command`` on the live session and return the panel's reply."""
        session = self._session
        if session is None or not session.connected:
            raise PanelUnavailable("not connected")
        return await session.request(command)

    def code_lockout_remaining(self) -> float:
        """Seconds the code checks are still refused (0 when they are allowed)."""
        return max(0.0, self._code_locked_until - self._clock())

    async def async_validate_code(self, code: str, *, typed: bool = True) -> bool:
        """True if the panel accepts ``code``.

        ``typed`` is True for a code somebody typed or passed in (the default), False for the
        stored one.  Only typed codes are limited: raises :class:`CodeLockedOut` instead of asking
        the panel while too many wrong ones were seen lately (see :data:`CODE_MAX_FAILURES`).
        """
        if typed and (remaining := self.code_lockout_remaining()) > 0:
            raise CodeLockedOut(remaining)
        session = self._session
        if session is None or not session.connected:
            raise PanelUnavailable("not connected")
        valid = await session_validate_code(session, code)
        if typed:
            self._note_code_result(valid)
        return valid

    async def async_refresh_options(self) -> PartitionOptions | None:
        """Read the panel's options now (``None`` when the reply gave nothing usable)."""
        session = self._session
        if session is None or not session.connected:
            raise PanelUnavailable("not connected")
        options = await self._read_options(session)
        if options is not None and options != self._status.options:
            self._update(options=options)
        return options

    async def async_quick_arm_allowed(self) -> bool:
        """Ask the panel, now, whether its Quick Arm option is on.

        The option is read again rather than taken from the last read: the panel does not push a
        change of it, and quick-arming while it is off reboots the panel.  False when the reply
        gave nothing usable.
        """
        options = await self.async_refresh_options()
        return options is not None and options.quick_arm

    def _note_code_result(self, valid: bool, now: float | None = None) -> None:
        """Record the outcome of a typed code (``now`` is only given when replaying saved ones)."""
        replay = now is not None
        now = self._clock() if now is None else now
        if valid:
            if self._code_failures:
                self._code_failures.clear()
                self._code_failures_changed(replay)
            return
        self._code_failures = [t for t in self._code_failures if now - t < CODE_DAILY_WINDOW]
        self._code_failures.append(now)
        burst = sum(1 for t in self._code_failures if now - t < CODE_FAILURE_WINDOW)
        if burst >= CODE_MAX_FAILURES:
            self._code_locked_until = now + CODE_LOCKOUT
            attempts = burst
        elif len(self._code_failures) >= CODE_DAILY_MAX:
            self._code_locked_until = now + CODE_DAILY_LOCKOUT
            attempts = len(self._code_failures)
        else:
            attempts = 0
        self._code_failures_changed(replay)
        if attempts and not replay and self.code_lockout_started is not None:
            self.code_lockout_started(attempts)

    def _code_failures_changed(self, replay: bool) -> None:
        if not replay and self.code_failures_changed is not None:
            self.code_failures_changed()

    def export_code_failures(self) -> list[float]:
        """When the recent wrong codes were seen, as wall-clock times (never the codes), so the
        record can be saved: a restart or a reload of the integration must not reset the limit."""
        age_now = self._clock()
        wall_now = self._wall_clock()
        return [wall_now - (age_now - t) for t in self._code_failures]

    def restore_code_failures(self, wall_times: list[float]) -> None:
        """Load a saved record: replay each wrong code at its original time, so the same limits
        (and any pause that was running) come out as before."""
        age_now = self._clock()
        wall_now = self._wall_clock()
        self._code_failures = []
        self._code_locked_until = 0.0
        for wall in sorted(wall_times):
            if wall > wall_now or wall_now - wall >= CODE_DAILY_WINDOW:
                continue  # from the future (the clock was set back) or older than any window
            self._note_code_result(False, now=age_now - (wall_now - wall))

    # ---- connecting ---------------------------------------------------------------------
    async def _connect_once(self) -> None:
        bind = await self._handshake(
            self._identity,
            panel_ip=self._host,
            enrollment=not self._ever_connected,
            # An L7000 answers an enrolled identity only from the fixed discovery port, so a
            # reconnect uses it too (an L5100 answers from any port).
            fixed_port=True,
            timeout=self._handshake_timeout,
        )
        lost = asyncio.Event()

        def on_close(error: Exception | None) -> None:
            if error is not None:
                self._status = replace(self._status, last_error=str(error))
            lost.set()

        session = self._session_factory(self._host, bind, self._on_push, on_close)
        try:
            await session.connect()
            firmware = await self._read_firmware(session)
            partition, options = await self._read_partition(session)
            zones, zone_status = await self._read_zones(session)
            problems, flags = await self._read_problems(session)
            await session.request(commands.subscribe_partition())
        except BaseException:
            await session.close()
            raise
        self._session = session
        self._ever_connected = True
        self._lost = lost
        self._silent_since = None
        self._auth_lost_fired = False
        # The push watchdog starts from scratch on every session: it has to see this panel's
        # state repeat again before it will treat silence as a dead link.
        self._last_push_at = self._clock()
        self._push_cadence_seen = 0
        self._push_watchdog_armed = False
        self._push_probed = False
        zones, zone_status = self._reconcile(zones, zone_status, armed=self._armed(partition))
        if partition is not None and interpret(partition).test_mode == "rf_sniffer":
            zone_status = self._without_sniffer_marks(zone_status)
        self._update(
            connected=True,
            firmware=firmware,
            keypad_number=bind.keypad_number,
            partition=partition,
            options=options,
            exit_restarted=False,
            last_error=None,
            zones=zones,
            zone_status=zone_status,
            zone_reads=self._status.zone_reads + 1,
            problems=problems,
            flags=flags,
        )
        if self._in_test_mode():
            self._rescan_due = True  # (the zones had to be read, but see _rescan)
        self._start_zone_info_loop()
        self._start_push_watchdog()

    async def _read_problems(
        self, session: Session
    ) -> tuple[PanelProblems | None, PanelFlags | None]:
        """What is wrong with the panel now, and what it is doing (``None`` if it does not say).

        The special records sit at table indexes 92-99 on an L5100 and at 134-146 on an L7000
        (where 92-99 are empty zone slots).  The first window is read, and the second one only when
        the first has no record of the panel's own (none with a status starting with ``0``), so an
        L5100 never sees the new query.  Once the second window had them that is remembered, and
        from then on only that one is read; should it ever come back without such a record, both
        are tried again.
        """
        if self._problems_high:
            try:
                fields = (await session.request(commands.panel_problem_records_high())).fields
            except CommandTimeout:
                # This is where the panel keeps them, so no answer means "unknown", not "none".
                _LOGGER.debug("panel did not answer the problem query (second window)")
                return None, None
            if has_panel_records(fields):
                return parse_problem_records(fields), parse_flag_records(fields)
            self._problems_high = False
        try:
            fields = (await session.request(commands.panel_problem_records())).fields
        except CommandTimeout:
            _LOGGER.debug("panel did not answer the problem query")
            return None, None
        if not has_panel_records(fields):
            # A second window that times out, or answers nothing, counts as no records here, not
            # as a failed connect.
            try:
                high = (await session.request(commands.panel_problem_records_high())).fields
            except CommandTimeout:
                _LOGGER.debug("panel did not answer the second problem window")
            else:
                self._problems_high = has_panel_records(high)
                fields = (*fields, *high)
        return parse_problem_records(fields), parse_flag_records(fields)

    @staticmethod
    async def _read_firmware(session: Session) -> str | None:
        reply = await session.request(commands.firmware_version())
        first = reply.fields[0] if reply.fields else None
        return first if isinstance(first, str) else None

    async def _read_partition(
        self,
        session: Session,
    ) -> tuple[PartitionState | None, PartitionOptions | None]:
        # The usual query includes the alarm report delay (``t``), which a panel may not
        # answer.  A panel that does not know a letter answers NOTHING -- the one bad letter
        # poisons the whole query -- so a timeout here is not necessarily a dead link: fall back
        # to the query without it, which costs every panel option rather than just the one if we
        # get it wrong.  The choice sticks, so the slow path is paid once, not every rescan.
        if self._config_without_report_delay:
            reply = await session.request(commands.partition_config_without_report_delay())
        else:
            try:
                reply = await session.request(commands.partition_config())
            except CommandTimeout:
                _LOGGER.debug(
                    "no reply to the partition config query; retrying without the alarm "
                    "report delay, which this panel may not have"
                )
                reply = await session.request(commands.partition_config_without_report_delay())
                self._config_without_report_delay = True
                _LOGGER.info(
                    "this panel does not answer the alarm report delay; using the shorter "
                    "configuration query from now on"
                )
        # Only option flags, delay times and the state string (no code): kept in the debug log so
        # the positions of the installer options can be decoded against a panel's settings.
        _LOGGER.debug("partition config fields: %r", reply.fields)
        state: PartitionState | None = None
        if len(reply.fields) > _CONFIG_STATE_INDEX:
            value = reply.fields[_CONFIG_STATE_INDEX]
            if isinstance(value, str):
                state = parse_partition_state(value)
        return state, parse_partition_options(reply.fields)

    async def _read_options(self, session: Session) -> PartitionOptions | None:
        """The installer options again (a change is not pushed, so it is re-read with the zones)."""
        return (await self._read_partition(session))[1]

    @staticmethod
    async def _read_zones(
        session: Session,
    ) -> tuple[dict[int, ZoneInfo], dict[int, ZoneStatus]]:
        """Every enrolled zone's description and live status (paged to fit the reply size)."""
        zones: dict[int, ZoneInfo] = {}
        statuses: dict[int, ZoneStatus] = {}
        for low, high in commands.ZONE_PAGES:
            for fields in await PanelClient._read_zone_page(session, low, high):
                for number, (info, status) in parse_records(fields).items():
                    zones[number] = info
                    statuses[number] = status
        # Loop, serial and response type are extras: a panel that does not answer them must not
        # cost us the zones.
        extras: dict[int, tuple[int | None, str | None, int | None]] = {}
        names: dict[int, str] = {}
        settings: dict[int, ZoneSettings] = {}
        try:
            extras = parse_extras(
                await PanelClient._read_all_zones(
                    session, commands.zone_extras(), commands.zone_extras_window
                )
            )
            names = parse_names((await session.request(commands.response_type_names())).fields)
        except CommandTimeout:
            _LOGGER.debug("panel did not answer the zone attribute queries")
        try:  # its own query: a panel that does not answer it still gives us everything above
            settings = parse_settings(
                await PanelClient._read_all_zones(
                    session, commands.zone_settings(), commands.zone_settings_window
                )
            )
        except CommandTimeout:
            _LOGGER.debug("panel did not answer the zone settings query")
        return with_extras(zones, extras, names, settings), statuses

    @staticmethod
    async def _read_zone_page(session: Session, low: int, high: int) -> list[tuple[Field, ...]]:
        """The record fields of index window ``[low, high)``, in index order (see
        :meth:`_read_window`)."""
        return await PanelClient._read_window(session, commands.zone_records, low, high)

    @staticmethod
    async def _read_window(
        session: Session, build: Callable[[int, int], Command], low: int, high: int
    ) -> list[tuple[Field, ...]]:
        """The fields of the windowed query ``build(low, high)``, in index order.

        The panel refuses a query whose reply would be over ~1 KB.  A refused window is split in
        half and each half is read again, down to single indexes, so the merged result equals an
        unsplit read.  A single index that is still refused fails like an unanswered query does
        (:class:`CommandTimeout`), after a log line.
        """
        try:
            return [(await session.request(build(low, high))).fields]
        except QueryRejected as err:
            if high - low <= 1:
                query = getattr(build, "__name__", "zone query")
                _LOGGER.warning(
                    "the panel refuses to answer %s for zone index %d (%s)", query, low, err
                )
                raise CommandTimeout(f"{query} for zone index {low} refused by the panel") from err
            mid = (low + high) // 2
            _LOGGER.debug("zone window %d-%d refused as too large; reading it in halves", low, high)
            return [
                *await PanelClient._read_window(session, build, low, mid),
                *await PanelClient._read_window(session, build, mid, high),
            ]

    @staticmethod
    async def _read_all_zones(
        session: Session, unpaged: Command, build: Callable[[int, int], Command]
    ) -> tuple[Field, ...]:
        """Every enrolled zone's fields (flattened) for one attribute query.

        The one unpaged query is tried first (one request, enough on a small panel).  If the panel
        refuses it as too large, each of the zone pages is read with the windowed query *build*.
        """
        try:
            return (await session.request(unpaged)).fields
        except QueryRejected:
            _LOGGER.debug("zone query refused as too large; reading it page by page")
        fields: list[Field] = []
        for low, high in commands.ZONE_PAGES:
            for chunk in await PanelClient._read_window(session, build, low, high):
                fields.extend(chunk)
        return tuple(fields)

    # ---- zone refresh -------------------------------------------------------------------
    def _keep_hidden_low_battery(
        self, incoming: Mapping[int, ZoneStatus]
    ) -> Mapping[int, ZoneStatus]:
        """The panel stops showing a zone's trouble letters while it is bypassed (seen live: the
        push is a bare ``1*30``), so a bypassed zone keeps the low battery (and a lost supervision)
        it last reported until the bypass is gone."""
        old = self._status.zone_status
        merged = None
        for number, status in incoming.items():
            before = old.get(number)
            if not (status.bypassed and before):
                continue
            keep_battery = before.low_battery and not status.low_battery
            keep_supervision = before.supervision_lost and not status.supervision_lost
            if keep_battery or keep_supervision:
                merged = merged if merged is not None else dict(incoming)
                merged[number] = replace(
                    status,
                    low_battery=status.low_battery or before.low_battery,
                    supervision_lost=status.supervision_lost or before.supervision_lost,
                )
        return merged if merged is not None else incoming

    def _latched_supervision(self, incoming: Mapping[int, ZoneStatus]) -> frozenset[int]:
        """The zones whose lost supervision is only latched: the sensor has transmitted since.

        Seen live on an L7000: a sensor that got its battery back reported its cover and its door,
        yet the panel kept the ``s`` until an Off sequence.  A sensor that only checks in changes
        nothing in its status, so it is not noticed here.
        """
        old = self._status.zone_status
        partition = self._status.partition
        # Entering programming makes the panel forget which zones are open: that is not a sensor
        # reporting that it closed.
        programming = partition is not None and interpret(partition).programming
        latched = set()
        for number, status in incoming.items():
            before = old.get(number)
            if before is None or not (status.supervision_lost and before.supervision_lost):
                continue
            heard = status.bypassed == before.bypassed and (
                (status.open and before.open is False)
                or (before.open and not status.open and not programming)
                or (status.tamper and not before.tamper)
                or (status.low_battery and not before.low_battery)
            )
            if heard or number in self._status.supervision_latched:
                latched.add(number)
        return frozenset(latched)

    def _schedule_zone_refresh(self) -> None:
        """Re-read zone status soon.  A burst of pushes costs one query, not one per push."""
        if self._session is None:
            return
        if self._zone_task is None or self._zone_task.done():
            self._zone_task = asyncio.create_task(
                self._refresh_zone_status(), name="bobcat_holler.zone_status"
            )
        else:
            self._zone_dirty = True

    async def _refresh_zone_status(self) -> None:
        try:
            while True:
                await asyncio.sleep(ZONE_DEBOUNCE)
                # The query below covers every push that arrived while we waited; only pushes
                # that arrive during the query itself need another round.
                self._zone_dirty = False
                session = self._session
                if session is None:
                    return
                partition = self._status.partition
                if partition is not None and interpret(partition).test_mode == "rf_sniffer":
                    self._rescan_due = True  # every zone not heard yet reads as open: see _rescan
                    return
                states = parse_state_records(
                    await PanelClient._read_all_zones(
                        session, commands.zone_states(), commands.zone_states_window
                    )
                )
                if states:
                    self._update(zone_status={**self._status.zone_status, **states})
                if not self._zone_dirty:
                    return
        except SessionError, PanelUnavailable:
            # The connection dropped; the supervisor reconnects and re-reads everything.  This
            # also ends the refresh when the panel refuses even a single zone index (a
            # CommandTimeout, after a warning): one status record is far below the reply limit,
            # so a retry would be refused again and could loop.  The next push starts a new
            # refresh.
            return

    async def async_refresh_problems(self) -> None:
        """Read what is wrong with the panel itself now.

        The panel pushes a trouble when it starts but not always when it ends (a case tamper that
        is cleared by the Off sequence sent no push at all), so this is read again after a disarm.
        """
        session = self._session
        if session is None:
            return
        try:
            problems, flags = await self._read_problems(session)
        except SessionError, PanelUnavailable:
            return
        if problems is not None:
            self._update(problems=problems, flags=flags)

    def _schedule_problems_refresh(self) -> None:
        if self._session is None or (self._problems_task and not self._problems_task.done()):
            return
        self._problems_task = asyncio.create_task(
            self._refresh_problems_soon(), name="bobcat_holler.problems"
        )

    async def _refresh_problems_soon(self) -> None:
        await asyncio.sleep(ZONE_DEBOUNCE)
        await self.async_refresh_problems()

    async def async_refresh_zone_status(self) -> None:
        """Read every zone's live status now (used to double-check after a command)."""
        await self._refresh_zone_status()

    def _start_zone_info_loop(self) -> None:
        if self._zone_refresh_interval and self._zone_info_task is None:
            self._zone_info_task = asyncio.create_task(
                self._zone_info_loop(), name="bobcat_holler.zone_info"
            )

    async def _zone_info_loop(self) -> None:
        """Periodically rescan the zones so added, removed and renamed ones are noticed.

        Often for a while after programming ended (see :data:`ZONE_REFRESH_FAST`), else rarely.
        """
        assert self._zone_refresh_interval
        try:
            while True:
                fast = self._clock() < self._fast_until
                delay = self._zone_refresh_fast if fast else self._zone_refresh_interval
                try:
                    await asyncio.wait_for(self._fast_event.wait(), delay)
                except TimeoutError:
                    pass
                else:
                    self._fast_event.clear()
                    continue  # fast mode was just switched on: work out the new delay
                session = self._session
                if session is None:
                    return
                try:
                    await self._rescan(session)
                except CommandTimeout:
                    # One unanswered command is not a lost connection: keep the loop alive (it
                    # used to end here and the zones were never read again until a reconnect).
                    _LOGGER.warning("the zone rescan timed out; trying again next time")
        except SessionError, PanelUnavailable:
            return

    async def _rescan(self, session: Session) -> None:
        """Read again everything an installer can change in programming and apply it at once.

        The zones (descriptions, live status, loop, serial, response type and settings) and the
        panel's own installer options.  A change is committed silently when its screen is saved
        (the panel pushes nothing), so this runs when programming ends and every few minutes.

        Not during the panel's Walk, RF Sniffer and Go/No-Go tests: there every zone that has not
        been heard yet reads as open (seen in the sniffer test), and some queries fail.
        """
        if self._in_test_mode():
            self._rescan_due = True  # as soon as the test ends, see _on_push
            return
        armed = self._armed(self._status.partition)
        zones, statuses = await self._read_zones(session)
        if self._in_test_mode():  # it started during the read: that read cannot be trusted
            self._rescan_due = True
            return
        armed = armed or self._armed(self._status.partition)  # (it may have been armed meanwhile)
        zones, statuses = self._reconcile(zones, statuses, armed=armed)
        options = await self._read_options(session)
        changes: dict[str, object] = {
            "zones": zones,
            "zone_status": statuses,
            "zone_reads": self._status.zone_reads + 1,
        }
        if options is not None:  # keep the last known options when a read gave nothing usable
            changes["options"] = options
        self._update(**changes)

    def _in_test_mode(self) -> bool:
        partition = self._status.partition
        return partition is not None and interpret(partition).test_mode is not None

    @staticmethod
    def _armed(partition: PartitionState | None) -> bool:
        return partition is not None and not interpret(partition).disarmed

    def _reconcile(
        self, zones: dict[int, ZoneInfo], statuses: dict[int, ZoneStatus], *, armed: bool
    ) -> tuple[dict[int, ZoneInfo], dict[int, ZoneStatus]]:
        """Guard a fresh zone read against the one odd read that would delete entities.

        An empty list for a panel that had zones is a bad read, never a panel without zones (a reply
        taken for another command once looked like that), so the known zones are kept.  A zone that
        is gone from the panel is dropped only when two reads in a row agree.  Used for the periodic
        rescan and for a reconnect alike.

        While armed the panel calls no zone bypassable, so what was read while disarmed is kept.
        """
        known = self._status.zones
        if not zones and known:
            _LOGGER.warning("the panel reported no zones; keeping the %d known", len(known))
            return dict(known), dict(self._status.zone_status)
        if armed:
            for number, info in zones.items():
                if not info.bypassable:
                    before = known.get(number)
                    zones[number] = replace(info, bypassable=before.bypassable if before else None)
        gone = set(known) - set(zones)
        for number in gone - self._missing_once:
            zones[number] = known[number]
            statuses[number] = self._status.zone_status.get(number, QUIET)
        self._missing_once = gone - self._missing_once
        return zones, statuses

    def _without_sniffer_marks(self, statuses: dict[int, ZoneStatus]) -> dict[int, ZoneStatus]:
        """A zone read made while connecting during the RF Sniffer Test, without its open marks.

        There the panel calls every zone it has not heard yet open (seen live: 17 closed zones,
        smoke detectors included).  A zone known from before keeps its last status; for the others
        open is unknown.  They are all read again when the test ends.
        """
        known = self._status.zone_status
        return {n: known.get(n) or replace(s, open=None) for n, s in statuses.items()}

    def _schedule_zone_rescan(self) -> None:
        """Read the zones again soon (the panel just left programming, so some may have changed)."""
        if self._session is None or (
            self._rescan_task is not None and not self._rescan_task.done()
        ):
            return
        self._rescan_task = asyncio.create_task(self._rescan_zones(), name="bobcat_holler.rescan")

    async def _rescan_zones(self) -> None:
        try:
            await asyncio.sleep(ZONE_RESCAN_DELAY)
            session = self._session
            if session is None:
                return
            await self._rescan(session)
        except SessionError, PanelUnavailable:
            return

    async def _cancel_zone_tasks(self) -> None:
        tasks = [
            t
            for t in (
                self._zone_task,
                self._zone_info_task,
                self._rescan_task,
                self._problems_task,
                self._push_task,
            )
            if t is not None
        ]
        self._zone_task = self._zone_info_task = self._rescan_task = self._problems_task = None
        self._push_task = None
        current = asyncio.current_task()
        tasks = [t for t in tasks if t is not current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

    async def _unavailable(self, err: Exception) -> PanelUnavailable:
        no_answer = isinstance(err, HandshakeTimeout)
        reachable = await self._probe(self._host) if no_answer else None
        return PanelUnavailable(str(err), no_answer=no_answer, reachable=reachable)

    # ---- supervision --------------------------------------------------------------------
    async def _supervise(self) -> None:
        while True:
            await self._lost.wait()
            if self._stopping:
                return
            _LOGGER.warning("lost the connection to %s; reconnecting", self._host)
            await self._drop_session()
            await self._reconnect_until_connected()

    async def _reconnect_until_connected(self) -> None:
        delay = self._backoff_initial
        while not self._stopping:
            try:
                await self._connect_once()
            except (HandshakeError, SessionError, OSError) as err:
                self._update(last_error=str(err))
                await self._note_failure(err)
                _LOGGER.debug(
                    "reconnect to %s failed (%s); retrying in %.1fs", self._host, err, delay
                )
                await self._sleep(delay * self._rng.uniform(0.8, 1.2))
                delay = min(delay * 2, self._backoff_max)
            except Exception as err:
                # Anything else (a parser meeting odd data from a half-booted panel, say) must
                # not end the supervisor: log it with its traceback and try again.  Cancellation
                # is a BaseException and still propagates.
                self._update(last_error=f"{type(err).__name__}: {err}")
                _LOGGER.warning(
                    "unexpected error reconnecting to %s; retrying in %.1fs",
                    self._host,
                    delay,
                    exc_info=True,
                )
                await self._sleep(delay * self._rng.uniform(0.8, 1.2))
                delay = min(delay * 2, self._backoff_max)
            else:
                self._update(reconnects=self._status.reconnects + 1)
                _LOGGER.info("reconnected to %s", self._host)
                return

    async def _note_failure(self, err: Exception) -> None:
        """Track 'reachable but silent' so a removed keypad entry can be reported once."""
        if not isinstance(err, HandshakeTimeout):
            self._silent_since = None
            return
        if not await self._probe(self._host):
            self._silent_since = None  # panel is offline, which is not an authentication problem
            return
        now = self._clock()
        if self._silent_since is None:
            self._silent_since = now
        elif now - self._silent_since >= self._auth_lost_after and not self._auth_lost_fired:
            self._auth_lost_fired = True
            _LOGGER.error(
                "%s is reachable but has not answered for %.0fs; the keypad entry was probably "
                "removed from the panel",
                self._host,
                now - self._silent_since,
            )
            if self._on_auth_lost is not None:
                try:
                    self._on_auth_lost()
                except Exception:
                    _LOGGER.exception("on_auth_lost callback failed")

    def _note_push(self) -> None:
        """Remember when the panel last said anything, and learn whether it repeats itself.

        The tested panel re-sends its partition state about every 8 s whether or not anything
        changed (:data:`PUSH_HEARTBEAT`).  Once that cadence has been seen, a long silence is a
        sign of a dead link in its own right, which catches a panel that still answers the
        keep-alive but has stopped pushing.  A panel that does NOT repeat never arms the
        watchdog, so an untested model is never dropped merely for being quiet.
        """
        now = self._clock()
        last, self._last_push_at = self._last_push_at, now
        self._push_probed = False
        if self._push_watchdog_armed or last is None:
            return
        if now - last <= PUSH_CADENCE_MAX:
            self._push_cadence_seen += 1
            if self._push_cadence_seen >= PUSH_CADENCE_PROOF:
                self._push_watchdog_armed = True
                _LOGGER.debug("%s repeats its state: the push watchdog is armed", self._host)
        else:
            self._push_cadence_seen = 0

    def _start_push_watchdog(self) -> None:
        if self._push_silence and self._push_task is None:
            self._push_task = asyncio.create_task(
                self._watch_pushes(), name="bobcat_holler.push_watchdog"
            )

    async def _watch_pushes(self) -> None:
        """End a session whose pushes have stopped, so the supervisor reconnects.

        The keep-alive (every 30 s, in :class:`~.protocol.session.Session`) and the panel's own
        state repeat are independent: the first catches a link we cannot write to, this catches a
        panel that answers but has gone quiet.  Silence first costs one keep-alive probe: if that
        goes unanswered too the link is dead and the session is ended here, and a panel that
        answers it and still says nothing is wedged, which only a reconnect repairs (it makes a
        fresh subscription and re-reads everything).
        """
        assert self._push_silence is not None
        try:
            while True:
                await asyncio.sleep(self._push_check_interval)
                session = self._session
                if session is None:
                    return
                if not self._push_watchdog_armed or self._last_push_at is None:
                    continue
                quiet = self._clock() - self._last_push_at
                if quiet < self._push_silence:
                    continue
                if quiet >= self._push_silence_wedged:
                    _LOGGER.warning(
                        "%s answers but has not pushed for %.0f s; reconnecting",
                        self._host,
                        quiet,
                    )
                    self._lost.set()
                    return
                if not self._push_probed:
                    self._push_probed = True
                    _LOGGER.warning(
                        "no push from %s for %.0f s; probing the connection", self._host, quiet
                    )
                    try:
                        await session.request(commands.keepalive())
                    except SessionError as err:
                        # Quiet AND unable to answer: two independent failures, so this is not
                        # the "one unanswered query" case that the zone rescan tolerates.
                        _LOGGER.warning(
                            "%s did not answer after %.0f s of silence (%s); reconnecting",
                            self._host,
                            quiet,
                            err,
                        )
                        self._lost.set()
                        return
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - defensive: a watchdog must not die quietly
            _LOGGER.exception("the push watchdog failed")

    async def _drop_session(self) -> None:
        await self._cancel_zone_tasks()
        session, self._session = self._session, None
        if session is not None:
            await session.close()
        if self._status.connected:
            self._update(connected=False, problems=None, flags=None)

    # ---- pushes / notification ----------------------------------------------------------
    def _on_push(self, push: Push) -> None:
        self._note_push()
        for listener in list(self._push_listeners):
            try:
                listener(push)
            except Exception:
                _LOGGER.exception("push listener failed")
        if push.kind == "S":
            if (problems := parse_panel_push(push.value)) is not None:
                self._update(problems=problems)
            if (flags := parse_panel_flags(push.value)) is not None:
                self._update(flags=flags)
            # Programming ended.  The panel sends ``W0`` about 3 s after leaving programming (seen
            # live every time); ``0N`` alone only when it has no trouble, so ``0N`b`` (a weak
            # battery) would never have matched.
            if push.value in ("0N", "W0"):
                self._schedule_zone_rescan()
                self._fast_until = self._clock() + self._zone_refresh_fast_for
                self._fast_event.set()  # a deletion is committed later, silently: look often
            self._schedule_zone_refresh()  # zone pushes are triggers; the status query is the truth
            return
        if push.kind != "P":
            return
        state = parse_partition_state(push.value)
        if state is None:
            _LOGGER.debug("unrecognised partition value %r", push.value)
            return
        # The panel allows ONE restart of the exit delay per arming and marks it with ``$0``; the
        # mark is gone from the next push, so remember it until the exit delay is over.  Quick Exit
        # sends the very same push; what tells them apart is that a restart comes while the exit
        # delay is already counting down, and Quick Exit starts one on a system that is armed.
        restarted = self._status.exit_restarted
        before = self._status.partition
        counting = before is not None and before.countdown_kind == "exit"
        if state.countdown is None or state.countdown_kind != "exit":
            restarted = False
        elif state.marker == "$" and state.transient == 0 and counting:
            restarted = True
        # The panel re-sends an unchanged state every few seconds; _update() drops no-ops.
        self._update(
            partition=state, exit_restarted=restarted, options=self._options_with_chime(state)
        )
        if not self._armed(state) and any(
            zone.bypassable is None for zone in self._status.zones.values()
        ):
            self._schedule_zone_rescan()  # connected while armed: now the panel can tell
        if self._in_test_mode():
            # Read the zones when it ends: the panel does not push a door that closes during it.
            self._rescan_due = True
        elif self._rescan_due:
            self._rescan_due = False
            self._schedule_zone_rescan()
        if (
            state.marker == "$"
            and state.transient == 9
            and self._status.problems is not None
            and self._status.problems.any
        ):
            self._schedule_problems_refresh()  # a disarm may have cleared a remembered trouble

    def _options_with_chime(self, state: PartitionState) -> PartitionOptions | None:
        """The panel's options, with the chime setting that this partition state shows.

        A change of the setting is pushed at once as the ``.`` coming or going, while the options
        are read only now and then.  The ``.`` means the setting only on the ordinary disarmed
        screen: it is gone while armed, in programming and in the test modes.
        """
        options = self._status.options
        view = interpret(state)
        if options is None or view.ready is None or view.chime == options.chime_enabled:
            return options
        return replace(options, chime_enabled=view.chime)

    def _update(self, **changes: object) -> None:
        if (incoming := changes.get("zone_status")) is not None:
            statuses = self._keep_hidden_low_battery(incoming)  # type: ignore[arg-type]
            changes["zone_status"] = statuses
            changes["supervision_latched"] = self._latched_supervision(statuses)
        new = replace(self._status, **changes)  # type: ignore[arg-type]
        if new == self._status:
            return
        self._status = new
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception("status listener failed")
