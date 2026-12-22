"""Interpretation of the panel's partition state string (no Home Assistant imports).

A partition value looks like ``1DR.``, ``1$11ST>60`` or ``1Dn.!`` -- see
:func:`protocol.parse_partition_state` for the split into state code, countdown and the trailing
flag characters.  This module gives those pieces meaning.

What the tables below are based on:

* **Verified live**: state codes ``DR``, ``DN``, ``Dn``, ``ST``, ``AW``; flags ``*`` (a zone is
  bypassed), ``.`` (chime), ``!`` (a zone is open), ``@`` (alarm) with ``A`` (burglary) and ``:``
  (alarm cancelled, kept in memory until the next disarm); the ``>NN`` exit and ``<NN`` entry
  delay countdowns; the ``$n`` event and ``&n`` alarm prefixes.
* **Also verified live**: the instant variants ``AI``/``SI``, ``PM`` (programming
  screens) and the three test modes ``DW`` (Walk Test), ``DS`` (RF Sniffer Test) and ``DG``
  (Go/No-Go Test).  Each test mode pushes ``1$1D?!`` on entry and again while it runs (a sensor
  reporting: the ``$1`` was timed mid-test in all three modes but never tied to a named zone),
  repeats ``1D?!`` every 8 seconds -- the panel's ordinary push heartbeat, seen while the panel is
  idle too -- and ends with the disarm marker ``1$9DN.!``.
* **Not yet confirmed on a panel**: the other alarm types
  (``F`` ``T`` ``^`` ``C``) and the trouble flags.  They are treated conservatively: an unknown
  state yields an unknown HA state rather than a wrong one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .protocol import PartitionState


class Arm(StrEnum):
    """Which way the partition is armed."""

    AWAY = "away"
    STAY = "stay"
    NIGHT = "night"  # the panel's own Night Stay, which newer models have


# state code -> (arm mode, instant).  ``None`` mode means a disarmed-family code.
_ARMED: dict[str, tuple[Arm, bool]] = {
    "AW": (Arm.AWAY, False),
    "AI": (Arm.AWAY, True),
    "ST": (Arm.STAY, False),
    "SI": (Arm.STAY, True),
    # Seen on an L7000 (firmware 07.00700): stay, plus the interior zones set to Arm Night = Yes.
    "NS": (Arm.NIGHT, False),
}
# Disarmed family: DR ready, DN not ready for anything, Dn not ready to arm *away* (Stay is
# still possible, e.g. only interior zones are open).  DW, DS and DG are the panel's Walk Test, RF
# Sniffer Test and Go/No-Go Test (seen live); the panel is disarmed while they run.  PM is the
# programming screens, which the panel opens only while disarmed: its installation guide says the
# Tools icon does nothing while the system is armed or in alarm, and that was confirmed on a panel.
_DISARMED = frozenset({"DR", "DN", "Dn", "DW", "DS", "DG", "PM"})
# The panel's three test modes (seen live): state code -> the name shown in ``test_mode``.
TEST_MODES: dict[str, str] = {"DW": "walk", "DS": "rf_sniffer", "DG": "go_no_go"}

# flag character -> name (alarm / trouble / status).
ALARM_FLAGS: dict[str, str] = {
    "@": "alarm_present",
    "A": "burglary",
    "F": "fire",
    "T": "tamper",
    "^": "system",
    "C": "carbon_monoxide",
    "_": "silent",
}
TROUBLE_FLAGS: dict[str, str] = {
    "`": "trouble_present",
    "f": "fire",
    "t": "tamper",
    # The panel's generic trouble: it says something is wrong without saying what.  NOT named
    # "trouble", so that a member of the ``troubles`` list can never be confused with the
    # panel-wide Trouble entity, which is on whenever that list is not empty.
    "z": "unspecified",
    "~": "system",
    "c": "carbon_monoxide",
    "k": "keypad_low_battery",
}
STATUS_FLAGS: dict[str, str] = {
    "*": "bypassed",
    ".": "chime",
    ";": "burglary_abort",
    ":": "cancel_alarm",
    "=": "exit_error",
    "'": "duress",
    "+": "monitor_alert",
    "(": "phone_test_ok",
    "!": "fault",
}


@dataclass(frozen=True, slots=True)
class PartitionView:
    """What a partition value means."""

    code: str  # two-letter state code as sent
    known: bool  # False for a code we have no table entry for
    arm: Arm | None  # set while armed
    instant: bool  # armed without an entry delay
    disarmed: bool
    ready: bool | None  # ready to arm (away); None when armed / not applicable
    can_arm_stay: bool | None  # ready to arm stay; None when armed / not applicable
    countdown: int | None  # exit/entry delay seconds remaining
    countdown_kind: str | None  # ``exit`` or ``entry``
    bypassed: bool
    chime: bool
    fault: bool
    alarms: frozenset[str]  # audible/visible alarm types currently reported
    alarm_present: bool  # an alarm is reported or remembered (silent alarms are not counted)
    alarm_cancelled: bool  # ...but already cancelled by a disarm: it is only in memory
    sounding: bool  # this push carries the ``&n`` alarm prefix (sent while the siren runs)
    disarm_event: bool  # this push is the disarm event itself (``$9``)
    silent: bool  # a silent alarm is reported; deliberately kept out of everything user-visible
    troubles: frozenset[str]
    duress: bool
    exit_error: bool  # the exit door was left open when the exit delay ended (``=``)
    # ``;`` and ``+`` were seen on a real panel; ``(`` is not yet confirmed.  A General Response
    # zone shows as a plain ``!`` (see zones.py).
    burglary_abort: (
        bool  # ``;`` the alarm was cancelled inside the abort window, before it was reported
    )
    monitor_alert: bool  # ``+`` a "monitor" zone is active
    phone_test_ok: bool  # ``(`` the phone test passed
    # ``PM``: someone is in the panel's programming screens.  Such a panel is disarmed, but it is
    # being programmed, so nothing here sends it commands of its own accord.
    programming: bool
    raw: str
    test_mode: str | None = None  # ``walk``, ``rf_sniffer`` or ``go_no_go`` while one runs

    @property
    def triggered(self) -> bool:
        """An alarm is active right now (as opposed to merely remembered after a disarm)."""
        return self.alarm_present and not self.alarm_cancelled


def interpret(state: PartitionState) -> PartitionView:
    """Decode ``state`` (see the module docstring for how much of this is verified)."""
    armed = _ARMED.get(state.state)
    disarmed = state.state in _DISARMED
    flags = set(state.flags)
    alarm_names = {ALARM_FLAGS[c] for c in flags if c in ALARM_FLAGS}
    # Silent alarms and duress exist so that an intruder does not know help was called; a wall
    # tablet showing them would defeat that, so they never make the partition "triggered".
    visible = alarm_names - {"silent"}
    alarm_types = frozenset(visible - {"alarm_present"})

    ready: bool | None = None
    can_stay: bool | None = None
    if state.state == "DR":
        ready, can_stay = True, True
    elif state.state == "DN":
        ready, can_stay = False, False
    elif state.state == "Dn":
        ready, can_stay = False, True

    return PartitionView(
        code=state.state,
        known=armed is not None or disarmed,
        arm=armed[0] if armed else None,
        instant=armed[1] if armed else False,
        disarmed=disarmed,
        ready=ready,
        can_arm_stay=can_stay,
        countdown=state.countdown,
        countdown_kind=state.countdown_kind,
        bypassed="*" in flags,
        chime="." in flags,
        fault="!" in flags,
        alarms=alarm_types,
        alarm_present=bool(visible),
        alarm_cancelled=":" in flags,
        sounding=state.marker == "&",
        disarm_event=disarmed and state.marker == "$" and state.transient == 9,
        silent="silent" in alarm_names,
        troubles=frozenset(TROUBLE_FLAGS[c] for c in flags if c in TROUBLE_FLAGS),
        duress="'" in flags,
        exit_error="=" in flags,
        burglary_abort=";" in flags,
        monitor_alert="+" in flags,
        phone_test_ok="(" in flags,
        programming=state.state == "PM",
        raw=state.raw,
        test_mode=TEST_MODES.get(state.state),
    )
