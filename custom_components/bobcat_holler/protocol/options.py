"""The partition's installer options (the reply to the partition-config query, no HA imports).

The reply fields are positional, in the order of the letters the query asks for
(``d h k l n e f g m m b w t a c u``).  Decoded live by changing each setting in the
panel's installer programming and reading the reply again.  Only the confirmed positions are
used; position 11 is Exit Warning, which this panel variant fixes on and does not let anyone
change, and the last two are read but not needed here.

The query also asks for ``t``, the **alarm report delay**, the window in which disarming stops a
burglary alarm from reaching the monitoring station.  It is appended to the partition run and before
the three panel-scoped fields, so those stay last.

That makes TWO layouts to read, told apart by length.  A panel that does not know a letter answers
nothing at all and the bad letter poisons the whole query, so the caller falls back to the query
without ``t`` and gets fifteen fields, in which everything from position 12 on sits one place
earlier.  A reply of any other length is refused rather than read at offsets that might be the wrong
ones.

Position 0 is the panel's **chime** setting, confirmed live (three reads around saved toggles of
the panel's Settings / Chime button).  It is worth having even though the partition state string
carries a chime flag as well: the flag is prompt but only present while the panel is disarmed,
while this holds the setting whatever the panel is doing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

# Positions in the reply (letter in the comment).
_CHIME_ENABLED = 0  # d
_AUTO_STAY = 1  # h
_QUICK_ARM = 2  # k
_QUICK_EXIT = 3  # l
_DISPLAY_EXIT_TIME = 4  # n
_EXIT_DELAY = 5  # e (seconds)
_ENTRY_DELAY_1 = 6  # f (seconds)
_ENTRY_DELAY_2 = 7  # g (seconds)
_RESTART_EXIT_TIME = 8  # m (asked twice by the query, so it also appears at position 9)
_ALARM_REPORT_DELAY = 12  # t (seconds), sixteen-field layout only

# Two layouts, told apart by LENGTH alone, never by guessing: sixteen fields answer the query
# with ``t`` in it, fifteen answer the query without it, which the caller falls back to
# when a panel does not know that letter.  Everything from position 12 on shifts between them,
# so a length that is neither is refused rather than read at the wrong offsets.
_WITH_REPORT_DELAY = 16
_WITHOUT_REPORT_DELAY = 15
_DISPLAY_ALARM_CANCEL = {_WITH_REPORT_DELAY: 13, _WITHOUT_REPORT_DELAY: 12}  # a


@dataclass(frozen=True, slots=True)
class PartitionOptions:
    """Installer options of the panel that change how arming behaves."""

    chime_enabled: bool  # the panel's chime setting, whatever the panel is doing right now
    auto_stay: bool  # Away becomes Stay when nobody exits (keypad-class arming only)
    quick_arm: bool  # arming needs no code
    quick_exit: bool  # the panel offers Quick Exit
    display_exit_time: bool
    exit_delay: int  # seconds
    entry_delay_1: int  # seconds
    entry_delay_2: int  # seconds
    restart_exit_time: bool  # the panel allows (and offers) one restart of the exit delay
    # Seconds in which disarming stops a burglary alarm being reported.  ``None`` on a panel
    # that did not understand the letter, so the query without it was used.
    alarm_report_delay: int | None
    display_alarm_cancel: bool


#: Positions that mean the same thing in both layouts (everything before the shift).
_SHARED = (
    _CHIME_ENABLED,
    _AUTO_STAY,
    _QUICK_ARM,
    _QUICK_EXIT,
    _DISPLAY_EXIT_TIME,
    _EXIT_DELAY,
    _ENTRY_DELAY_1,
    _ENTRY_DELAY_2,
    _RESTART_EXIT_TIME,
)


def parse_partition_options(fields: Sequence[object]) -> PartitionOptions | None:
    """Decode the reply fields, or ``None`` for a reply of unexpected length or content."""
    cancel_at = _DISPLAY_ALARM_CANCEL.get(len(fields))
    if cancel_at is None:
        return None
    wanted = [*_SHARED, cancel_at]
    if len(fields) == _WITH_REPORT_DELAY:
        wanted.append(_ALARM_REPORT_DELAY)
    numbers: list[int] = []
    for index in wanted:
        value = fields[index]
        if not isinstance(value, int) or isinstance(value, bool):
            return None
        numbers.append(value)
    report_delay = numbers.pop() if len(fields) == _WITH_REPORT_DELAY else None
    cancel = numbers.pop()
    (
        chime,
        auto_stay,
        quick_arm,
        quick_exit,
        display,
        exit_delay,
        entry_1,
        entry_2,
        restart,
    ) = numbers
    return PartitionOptions(
        chime_enabled=bool(chime),
        auto_stay=bool(auto_stay),
        quick_arm=bool(quick_arm),
        quick_exit=bool(quick_exit),
        display_exit_time=bool(display),
        exit_delay=exit_delay,
        entry_delay_1=entry_1,
        entry_delay_2=entry_2,
        restart_exit_time=bool(restart),
        alarm_report_delay=report_delay,
        display_alarm_cancel=bool(cancel),
    )
