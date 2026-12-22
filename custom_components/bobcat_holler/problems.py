"""The panel's own trouble report (no Home Assistant imports).

The panel announces conditions of the unit itself in a zone-push for "zone 0": ``0S "0N"`` is
quiet, ``0S "0N`p"`` is a power failure.  After the backtick (trouble present) each letter is one
trouble.  Seen on a real panel: ``t`` (case tamper, opening the case) and ``p`` (AC power lost);
both were followed by a plain ``0N`` when the cause went away (power restored at once, the tamper
only after a disarm).  The other letters (except ``b``) are not yet confirmed on a panel:
``b`` system low battery (seen live, ``0N@T`b``), ``e`` bus error, ``l`` phone line cut,
``j`` radio jamming, ``g`` reporter communication failure, ``r`` cellular failure, ``c`` reporter
internal failure.  Opening the case while ARMED is an alarm, reported before the backtick:
``0N@T`b`` (the ``@T`` is the tamper alarm; the ``b`` was a low battery the panel already had).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

_TROUBLES = {
    "p": "ac_loss",
    "b": "low_battery",
    "t": "cover_tamper",
    "e": "bus_error",
    "l": "phone_line_cut",
    "j": "rf_jam",
    "g": "comm_failure",
    "r": "cellular_failure",
    "c": "reporter_failure",
}


@dataclass(frozen=True, slots=True)
class PanelProblems:
    """What is wrong with the panel itself."""

    ac_loss: bool = False
    low_battery: bool = False
    cover_tamper: bool = False
    bus_error: bool = False
    phone_line_cut: bool = False
    rf_jam: bool = False
    comm_failure: bool = False
    cellular_failure: bool = False
    reporter_failure: bool = False

    @property
    def any(self) -> bool:
        return any(getattr(self, name) for name in _TROUBLES.values())

    @property
    def names(self) -> tuple[str, ...]:
        """The troubles that are set, by name.

        These names are the ones the alarm panel's ``troubles`` attribute lists, so they are
        part of what this integration promises: do not rename one without the README.  Note
        ``ac_loss`` rather than the AC power entity's inverted sense -- a list of troubles
        names what is wrong, not what is well.
        """
        return tuple(name for name in _TROUBLES.values() if getattr(self, name))


def parse_panel_push(value: str) -> PanelProblems | None:
    """Decode a ``0S`` push value for zone 0, or ``None`` if it is not a panel report."""
    if len(value) < 2 or value[0] != "0" or value[1] != "N":
        # another zone ("10N..."), a special push such as "Z253,GD,2", or another status of the
        # panel itself: "0P" arrives while someone is in programming and is not a trouble report
        return None
    head, _tick, letters = value[2:].partition("`")
    problems = {name: letter in letters for letter, name in _TROUBLES.items()}
    # Opening the case while armed is an alarm, reported before the backtick: ``0N@T`b``.
    problems["cover_tamper"] = problems["cover_tamper"] or ("@" in head and "T" in head)
    return PanelProblems(**problems)


def _panel_statuses(fields: tuple[object, ...]) -> Iterator[str]:
    """The statuses of the special records that are the panel's own, without their leading ``0``.

    Only a status starting with ``0`` counts: an ordinary zone's status starts with ``1`` and
    must never be taken for the panel's own.
    """
    for field in fields:
        if not isinstance(field, str) or "~" not in field:
            continue
        status = field.partition("~")[2]
        if status.startswith("0"):
            yield status[1:]


def has_panel_records(fields: tuple[object, ...]) -> bool:
    """Whether any of the fields is a special record of the panel itself (status starting ``0``)."""
    return any(True for _ in _panel_statuses(fields))


def parse_problem_records(fields: tuple[object, ...]) -> PanelProblems:
    """Combine the special records read by :func:`commands.panel_problem_records` (indexes 92-99,
    L5100) and :func:`commands.panel_problem_records_high` (indexes 134-146, L7000)."""
    letters = "".join(status.partition("`")[2] for status in _panel_statuses(fields))
    return PanelProblems(**{name: letter in letters for letter, name in _TROUBLES.items()})


@dataclass(frozen=True, slots=True)
class PanelFlags:
    """What the panel itself is doing, from the same zone-0 report as the troubles.

    ``programming`` (mode letter ``P``) was seen live: ``0S "0P"`` while someone is in programming.
    ``message_waiting`` (``?``) was seen live: ``0N?`` after recording a voice message
    (it stays on while the message is played, and ``delete all`` brings back a plain ``0N``).
    The other two are not yet confirmed on a panel: ``=`` a remote programming session is
    in progress, ``,`` an RF code update is in progress.
    """

    programming: bool = False
    message_waiting: bool = False
    remote_programming: bool = False
    rf_code_update: bool = False


def _flags_from(head: str, *, programming: bool = False) -> PanelFlags:
    return PanelFlags(
        programming=programming,
        message_waiting="?" in head,
        remote_programming="=" in head,
        rf_code_update="," in head,
    )


def parse_panel_flags(value: str) -> PanelFlags | None:
    """Decode a ``0S`` push for zone 0: mode ``N`` (normal), ``P`` (programming) or ``B``.

    Returns ``None`` for anything else (another zone, ``Z253,GD,2``, ``W0`` ...).  Letters after the
    trouble backtick are troubles, not flags, so only what comes before it is read.
    """
    if len(value) < 2 or value[0] != "0" or value[1] not in "NPB":
        return None
    head = value[2:].partition("`")[0]
    return _flags_from(head, programming=value[1] == "P")


def parse_flag_records(fields: tuple[object, ...]) -> PanelFlags:
    """The same flags from the special records (the status has no mode letter there)."""
    return _flags_from("".join(status.partition("`")[0] for status in _panel_statuses(fields)))
