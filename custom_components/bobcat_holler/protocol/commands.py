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
    zone-15 tamper listed as 14).  Only reports while disarmed.  Prefer the state pushes."""
    return Command('A1Zn#20#22=f,"0 1@ ` !"=I,0[I>-1{?f{#I}+I}')


_WORDS = '(=n,0=c:0Zd,P.c:0Zd),"~",(+n=c:0Zd,P.c:0Zd),"~",(+n=c:0Zd,P.c:0Zd)'  # the 3 name words
# Index windows used to page the full zone records (a reply must fit in one 4 KB frame).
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


def zone_states() -> Command:
    """Compact ``N~e`` live status of every enrolled zone in one reply (20 ms for 25 zones)."""
    return Command('A1Zn#20#23#0=I,0[I>-1{?w%"+"{#"\\r"#(+,N,"~",e.)}+I}')


def panel_problem_records() -> Command:
    """Status of the panel's special records (table indexes 92-99), ``I~status`` each.

    Verified live: index 93 reads ``0`p`` while AC power is lost and index 94 ``0`t`` while the
    case tamper is latched; both read ``0`` otherwise.  Unlike the ``0N`` push this can be read
    at any time, for example right after connecting."""
    return Command('A1Zn#20#23#0=I,92[I<100{#"\\r"#(+,I,"~",e.)+I}')


def zone_extras() -> Command:
    """``N~loop~serial~response_type`` for every enrolled zone (attributes ``r``, ``q``, ``g``)."""
    return Command('A1Zn#20#23#0=I,0[I>-1{?w%"+"{#"\\r"#(+,N,"~",r,"~",q,"~",g.)}+I}')


def zone_settings() -> Command:
    """``N~supervision~alarm_report~chime~device_type~user`` for every enrolled zone.

    Attributes ``h`` ``u`` ``v`` ``O``, decoded by reprogramming one zone field at a
    time, and ``l``, the user number a key fob is assigned to (0 on every other zone; 2 is the
    Master user; read live).  A separate query from :func:`zone_extras` on purpose: if
    a panel does not answer it, the zone list and its loop / serial / response type
    are not affected.
    """
    return Command('A1Zn#20#23#0=I,0[I>-1{?w%"+"{#"\\r"#(+,N,"~",h,"~",u,"~",v,"~",O,"~",l.)}+I}')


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

    Only meaningful while the exit countdown runs, needs no code, and the panel allows ONE
    restart per arming (a second one is ignored).  The panel answers with a ``$0`` push and the
    countdown goes back to its full length.  (Quick Exit, once armed, is a different action: the
    quick-arm command of the current mode is sent again; it is not offered here.)
    """
    return Command("A1Pt=B")


#: The panic kinds the panel accepts, by number
#: (tried in the panel's test mode): 29 Fire (zone 95), 30 Medical (zone 96), 31 Police (zone 99).
PANIC_KINDS: dict[str, int] = {"fire": 29, "medical": 30, "police": 31}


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


#: Partition states that can be written to arm: away, stay, away instant, stay instant.
ARM_STATES: tuple[str, ...] = ("AW", "ST", "AI", "SI")


def arm_quick(state: str) -> Command:
    """Quick Arm into ``state`` (no code).  Verified for ``AW`` ``ST`` ``AI`` ``SI``."""
    if state not in ARM_STATES:
        raise ValueError(f"cannot arm into {state!r}")
    return Command(f'A1Pt=b,"{state}"')


def arm_with_code(code: str, state: str) -> Command:
    """Arm into ``state`` with a code.  Verified on a real panel for all four states.  A single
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
