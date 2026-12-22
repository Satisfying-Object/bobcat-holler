"""Command vocabulary -- only strings verified on a real panel.

Each builder returns a :class:`Command`.  Commands that carry the user code are marked
``sensitive`` so that nothing downstream logs them.  The code is interpolated into an
expression language, so it is validated strictly (digits only) to rule out injection.

Verified on a real panel: keep-alive, partition subscribe, time, firmware, zone lists, zone
settings, the panel's special records, partition config, quick arm (away, stay and their instant
variants), arm-with-code (all four: ``AW``, ``ST``, ``AI`` and ``SI``), disarm-with-code (which also clears ALL bypasses),
code validation, setting and clearing a single zone's bypass, restarting the exit delay, and
panic (fire, medical, police; tried in the panel's test mode).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_CODE_RE = re.compile(r"[0-9]{4}")  # user codes are 4 digits; explicit ASCII class + fullmatch
MAX_ZONE = 250


@dataclass(frozen=True, slots=True, repr=False)
class Command:
    """A command to send.  ``sensitive`` commands carry the user code."""

    text: str
    sensitive: bool = False

    def __repr__(self) -> str:  # never leak the code via repr/logging
        return "Command(<redacted>)" if self.sensitive else f"Command({self.text!r})"

    def __str__(self) -> str:
        return repr(self)


def _code(code: str) -> str:
    if not isinstance(code, str) or not _CODE_RE.fullmatch(code):
        raise ValueError("code must be exactly 4 digits")
    return code


def _zone(zone: int) -> int:
    if isinstance(zone, bool) or not isinstance(zone, int) or not 1 <= zone <= MAX_ZONE:
        raise ValueError("zone out of range")
    return zone


# ---- housekeeping / queries -------------------------------------------------------------
def keepalive() -> Command:
    return Command("A1Pt#5#106#W#1")


def subscribe_partition() -> Command:
    """Register for ``0P=s,"..."`` partition-state pushes."""
    return Command('A1Pt#,(+,"0P=s,\\"",b,"\\"".)')


def panel_time() -> Command:
    return Command("A0TM#5#20=L,U#L#M")


def firmware_version() -> Command:
    return Command("A1Pn#5#123#v")


def partition_config() -> Command:
    """The installer options, including ``t``, the alarm report delay (the burglary abort window).

    Not every panel may answer ``t``.  A panel that does not know a letter answers NOTHING AT
    ALL -- not an error, not a short reply, and the one bad letter poisons the whole query.  So a
    panel without ``t`` would lose every option here rather than just this one, which is why
    :func:`partition_config_without_report_delay` exists and the caller falls back to it on a
    timeout.
    """
    return Command("A1Pt#5#6#d#h#k#l#n#e#f#g#m#m#b#w#t#a:1Pn#c:1Pn#u:1Pn")


def partition_config_without_report_delay() -> Command:
    """The same query without ``t``, for a panel that does not answer it: fifteen fields."""
    return Command("A1Pt#5#6#d#h#k#l#n#e#f#g#m#m#b#w#a:1Pn#c:1Pn#u:1Pn")


def enrolled_zones() -> Command:
    return Command('A1Zn#5#68=I,0[I>-1{?w%"+"{#I}+I}')


def faulted_zones() -> Command:
    """Zones currently faulted, **as zero-based indexes** (zone number minus one: seen live, a
    zone-15 tamper listed as 14, on an L5100; the index is not the zone number for every zone, see
    :func:`zone_records`).  Only reports while disarmed.  Prefer the state pushes."""
    return Command('A1Zn#20#22=f,"0 1@ ` !"=I,0[I>-1{?f{#I}+I}')


_WORDS = '(=n,0=c:0Zd,P.c:0Zd),"~",(+n=c:0Zd,P.c:0Zd),"~",(+n=c:0Zd,P.c:0Zd)'  # the 3 name words
# Index windows used to page the full zone records.  The panel refuses any query whose reply would
# be over about 1 KB (it answers ``='A:0,"17@P"`` instead), so a page must stay under that.  One
# page of (0, 20) measured 984 bytes on one panel model: the margin is small.  A rejected page is
# split in half and retried by the zone read (see ``PanelClient._read_zones``).
ZONE_PAGES: tuple[tuple[int, int], ...] = (
    (0, 20),
    (20, 40),
    (40, 60),
    (60, 80),
    (80, 100),
    (100, 130),
)


def zone_records(low: int, high: int) -> Command:
    """Full records (``N~w~e~word1~word2~word3~p0~p1~p2``) of enrolled zones whose panel *index*
    is in ``[low, high)``.  Never interpret the index as a zone number; use ``N``."""
    return Command(
        f'A1Zn#20#23#0=I,{int(low)}[I<{int(high)}&I>-1{{?w%"+"{{#"\\r"#(+,N,"~",w,"~",e,"~",'
        f'{_WORDS},"~",(=n,0.P),"~",(+n.P),"~",(+n.P).)}}+I}}'
    )


_STATES_BODY = '{?w%"+"{#"\\r"#(+,N,"~",e.)}+I}'
_EXTRAS_BODY = '{?w%"+"{#"\\r"#(+,N,"~",r,"~",q,"~",g.)}+I}'
_SETTINGS_BODY = '{?w%"+"{#"\\r"#(+,N,"~",h,"~",u,"~",v,"~",O,"~",l.)}+I}'


def _window(low: int, high: int, body: str) -> Command:
    """*body* run over table indexes ``[low, high)``, with the same guard as :func:`zone_records`."""
    return Command(f"A1Zn#20#23#0=I,{int(low)}[I<{int(high)}&I>-1{body}")


def zone_states() -> Command:
    """Compact ``N~e`` live status of every enrolled zone in one reply (20 ms for 25 zones)."""
    return Command("A1Zn#20#23#0=I,0[I>-1" + _STATES_BODY)


def zone_states_window(low: int, high: int) -> Command:
    """:func:`zone_states` for table indexes ``[low, high)`` only (for a refused full query)."""
    return _window(low, high, _STATES_BODY)


def panel_problem_records() -> Command:
    """Status of the panel's special records at table indexes 92-99, ``I~status`` each.

    The table layout differs by model, so this is only the first of two windows (see
    :func:`panel_problem_records_high`).  Seen live on an L5100: the specials are at indexes
    92-99, index 93 reads ``0`p`` while AC power is lost and index 94 ``0`t`` while the case
    tamper is latched; both read ``0`` otherwise.  On an L7000 (firmware 07.00700) indexes 92-99
    are empty zone slots that all read ``N~1(``, so nothing in this window starts with ``0``.
    Unlike the ``0N`` push this can be read at any time, for example right after connecting."""
    return Command('A1Zn#20#23#0=I,92[I<100{#"\\r"#(+,I,"~",e.)+I}')


# Second window.  Seen on an L7000 (firmware 07.00700): the table runs keypad panics at indexes
# 127-129, the four keypad slots (zone numbers 120-123) at 130-133, then the special records at
# 134-146, and an ordinary record (status ``1``) at 147.  On an L5100 the panics are at 85-87 and
# the specials at 92-99; a guarded query for 127-160 and 160-255 there answered with no records.
PROBLEM_WINDOW_HIGH: tuple[int, int] = (134, 147)


def panel_problem_records_high() -> Command:
    """The same ``I~status`` query for table indexes 134-146, where an L7000 keeps its specials.

    Seen live on an L7000 (firmware 07.00700): index 134 reads ``0(`b`` while the system battery
    is low, every record there starts with ``0``.  The ``I>-1`` guard stops the walk at the end
    of the table, as in the zone record pages; an L5100 answers the guarded query for indexes it
    does not have with no records, and does not answer the unguarded one at all."""
    low, high = PROBLEM_WINDOW_HIGH
    return Command(f'A1Zn#20#23#0=I,{low}[I<{high}&I>-1{{#"\\r"#(+,I,"~",e.)+I}}')


def zone_extras() -> Command:
    """``N~loop~serial~response_type`` for every enrolled zone (attributes ``r``, ``q``, ``g``)."""
    return Command("A1Zn#20#23#0=I,0[I>-1" + _EXTRAS_BODY)


def zone_extras_window(low: int, high: int) -> Command:
    """:func:`zone_extras` for table indexes ``[low, high)`` only (for a refused full query)."""
    return _window(low, high, _EXTRAS_BODY)


def zone_settings() -> Command:
    """``N~supervision~alarm_report~chime~device_type~user`` for every enrolled zone.

    Attributes ``h`` ``u`` ``v`` ``O``, decoded by reprogramming one zone field at a
    time, and ``l``, the user number a key fob is assigned to (0 on every other zone; 2 is the
    Master user; read live).  A separate query from :func:`zone_extras` on purpose: if
    a panel does not answer it, the zone list and its loop / serial / response type
    are not affected.
    """
    return Command("A1Zn#20#23#0=I,0[I>-1" + _SETTINGS_BODY)


def zone_settings_window(low: int, high: int) -> Command:
    """:func:`zone_settings` for table indexes ``[low, high)`` only (for a refused full query)."""
    return _window(low, high, _SETTINGS_BODY)


def response_type_names() -> Command:
    """``id~name`` of the panel's zone response types."""
    return Command('A0Dr#5#95=t,1=c,0=I,0[I>-1{#(+,v,"~",n.)+I}')


# ---- control ----------------------------------------------------------------------------
def arm_away_quick() -> Command:
    """Quick-arm away (no code; only works if quick-arm is enabled on the panel)."""
    return arm_quick("AW")


def arm_stay_quick() -> Command:
    """Quick-arm stay (no code; only works if quick-arm is enabled on the panel)."""
    return arm_quick("ST")


def disarm_prepare() -> Command:
    """Sent immediately before a code-bearing disarm (never before an arm)."""
    return Command("A1Pt=F=H")


def restart_exit_delay() -> Command:
    """Restart the exit delay: the panel's Restart button.  Verified on a real panel.

    Only meaningful while the exit countdown runs, and needs no code.  The panel accepts any number
    of restarts from an enrolled keypad, although its own screen allows one per arming; this
    integration sends one restart per arming (``control.async_restart_exit`` refuses a second).
    The panel answers with a ``$0`` push and the countdown goes back to its full length.  (Quick
    Exit, once armed, is a different action: the quick-arm command of the current mode is sent
    again; it is not offered here.)
    """
    return Command("A1Pt=B")


def set_chime(on: bool) -> Command:
    """Turn the panel-wide chime on or off; needs no code.  Verified on an L7000 (07.00700).

    Only while disarmed: an armed panel acknowledges it like any command and does nothing, not even
    after the disarm.  The change shows as the ``.`` of the partition state and in the options.
    """
    return Command(f"A1Pt=d,{int(on)}")


#: The panic kinds the panel accepts, by number
#: (tried in the panel's test mode): 29 Fire (zone 95), 30 Medical (zone 96), 31 Police (zone 99).
PANIC_KINDS: dict[str, int] = {"fire": 29, "medical": 30, "police": 31}
#: The zone each of them sets off.
PANIC_ZONES: dict[str, int] = {"fire": 95, "medical": 96, "police": 99}


def panic(kind: str) -> Command:
    """Raise a panic alarm.  A REAL alarm: sirens, and the panel reports it to the monitoring
    company.  It needs no code; a code disarm acknowledges it and a second one clears it."""
    if kind not in PANIC_KINDS:
        raise ValueError(f"unknown panic kind {kind!r}")
    return Command(f"A1Pt=C,{PANIC_KINDS[kind]}")


def _with_code(code: str, state: str) -> Command:
    return Command(f'A1At=d,"{_code(code)}";?d>0{{=b:1Pt,"{state}"}}', sensitive=True)


def disarm_with_code(code: str) -> Command:
    """Disarm; also clears all zone bypasses (this is the panel's "Clear Bypasses" action)."""
    return _with_code(code, "D")


#: Partition states that can be written to arm: away, stay, away instant, stay instant, night stay.
#: ``NS`` was only seen on an L7000 (firmware 07.00700), and only written there as a Quick Arm.
ARM_STATES: tuple[str, ...] = ("AW", "ST", "AI", "SI", "NS")


def arm_quick(state: str) -> Command:
    """Quick Arm into ``state`` (no code).  Verified for ``AW`` ``ST`` ``AI`` ``SI``, and
    ``NS`` on an L7000.

    ONLY while the panel's Quick Arm option is on: with the option off the panel reboots when it
    gets this command (seen on an L5100 and an L7000)."""
    if state not in ARM_STATES:
        raise ValueError(f"cannot arm into {state!r}")
    return Command(f'A1Pt=b,"{state}"')


def arm_with_code(code: str, state: str) -> Command:
    """Arm into ``state`` with a code.  Verified on a real panel for all states but ``NS``.  A single
    message: unlike a disarm, no :func:`disarm_prepare` (``A1Pt=F=H``) is sent first."""
    if state not in ARM_STATES:
        raise ValueError(f"cannot arm into {state!r}")
    return _with_code(code, state)


def arm_away_with_code(code: str) -> Command:
    return arm_with_code(code, "AW")


def arm_stay_with_code(code: str) -> Command:
    return arm_with_code(code, "ST")


def validate_code(code: str) -> Command:
    """Ask the panel whether ``code`` is valid; reply is ``='A,3,118,1`` (ok) / ``0`` (bad)."""
    return Command(f'A1At#3#118=d,"{_code(code)}";?d>0{{#1}}{{#0}}', sensitive=True)


def bypass_zone(code: str, zone: int) -> Command:
    """Bypass ``zone`` (verified).  :func:`disarm_with_code` clears every bypass at once."""
    return Command(f'A1At=b,"{_code(code)}";Zn=N,{_zone(zone)}=s,1', sensitive=True)


def unbypass_zone(code: str, zone: int) -> Command:
    """Clear the bypass of ``zone`` only.  Verified on a real panel.  The other way to clear
    bypasses is a disarm (:func:`disarm_with_code`)."""
    return Command(f'A1At=b,"{_code(code)}";Zn=N,{_zone(zone)}=s,0', sensitive=True)
