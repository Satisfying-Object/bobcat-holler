"""Arming and disarming (no Home Assistant imports).

Commands are only half of the story: the panel answers a command with a bare acknowledgement
whether or not it acted on it (a wrong code, or a zone that is open, produces no error).  The
truth arrives as a state push, so every action here waits for the panel to confirm the new state
and reports a precise error when it does not.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Final

from .panel import CodeLockedOut, PanelClient, PanelStatus, PanelUnavailable
from .partition import Arm, PartitionView, interpret
from .protocol import SessionError, commands
from .protocol.commands import Command

_LOGGER = logging.getLogger(__name__)

#: How long to wait for the panel to report the new state after a command.
CONFIRM_TIMEOUT: Final = 5.0


class ControlError(Exception):
    """An arm/disarm request failed.  ``key`` is the translation key of the user-facing message."""

    key = "command_failed"
    #: True when the user can fix it (wrong code, not ready); False for connection trouble.
    user_error = False

    def __init__(self, message: str = "", **placeholders: str) -> None:
        super().__init__(message or self.key)
        self.placeholders = placeholders


class ConnectionLost(ControlError):
    key = "connection_lost"


class InvalidCode(ControlError):
    key = "invalid_code"
    user_error = True


class TooManyAttempts(ControlError):
    """Too many wrong codes: the checks are refused for a few minutes."""

    key = "too_many_attempts"
    user_error = True


class NotReady(ControlError):
    key = "not_ready"
    user_error = True


class AlreadyArmed(ControlError):
    key = "already_armed"
    user_error = True


class CodeRequired(ControlError):
    """No code is stored and none was given, but this action needs one."""

    key = "code_required"
    user_error = True


class NotBypassable(ControlError):
    key = "not_bypassable"
    user_error = True


class BypassWhileArmed(ControlError):
    key = "bypass_while_armed"
    user_error = True


class BypassFailed(ControlError):
    key = "bypass_failed"


class ClearBypassesFailed(ControlError):
    key = "clear_bypasses_failed"


class ClearAlarmWhileArmed(ControlError):
    key = "clear_alarm_while_armed"
    user_error = True


class ClearAlarmFailed(ControlError):
    key = "clear_alarm_failed"


class ChimeNotNow(ControlError):
    key = "chime_not_now"
    user_error = True


class ChimeFailed(ControlError):
    key = "chime_failed"


class NotInExitDelay(ControlError):
    key = "not_in_exit_delay"
    user_error = True


class RestartNotAllowed(ControlError):
    """The panel's *Restart Exit Time* option is off."""

    key = "restart_not_allowed"
    user_error = True


class AlreadyRestarted(ControlError):
    """The panel allows one restart of the exit delay per arming."""

    key = "already_restarted"
    user_error = True


class RestartFailed(ControlError):
    key = "restart_failed"


class PanicFailed(ControlError):
    key = "panic_failed"


class InProgramming(ControlError):
    """Someone is in the panel's programming screens: it ignores commands until they leave."""

    key = "in_programming"
    user_error = True


class ArmFailed(ControlError):
    key = "arm_failed"


class DisarmFailed(ControlError):
    key = "disarm_failed"


def arm_state(mode: Arm, instant: bool) -> str:
    """The partition state to write: away ``AW`` / instant ``AI``, stay ``ST`` / instant ``SI``,
    the panel's own Night Stay ``NS`` (which has no instant variant)."""
    if mode is Arm.NIGHT:
        return "NS"
    return {(Arm.AWAY, False): "AW", (Arm.AWAY, True): "AI", (Arm.STAY, False): "ST"}.get(
        (mode, instant), "SI"
    )


def _label(mode: Arm, instant: bool) -> str:
    return f"{mode.value} instant" if instant else mode.value


def current_view(client: PanelClient) -> PartitionView:
    status = client.status
    if not status.connected or status.partition is None:
        raise ConnectionLost("the panel is not connected")
    return interpret(status.partition)


def _status_view(status: PanelStatus) -> PartitionView | None:
    return interpret(status.partition) if status.partition is not None else None


async def _send(client: PanelClient, *cmds: Command) -> None:
    try:
        for command in cmds:
            await client.async_request(command)
    except (PanelUnavailable, SessionError) as err:
        raise ConnectionLost(str(err)) from err


#: True unless the caller says the code is the stored one: ``run_control`` sets it from its
#: ``stored_code_used`` argument and the low-battery bypass sets it to False.  Only typed codes are
#: counted and limited.  The default is "typed", so a call site that forgets to say anything gets
#: the throttle instead of silently skipping it.
TYPED_CODE: ContextVar[bool] = ContextVar("bobcat_holler_typed_code", default=True)


async def _valid_code(client: PanelClient, code: str) -> bool:
    try:
        return await client.async_validate_code(code, typed=TYPED_CODE.get())
    except CodeLockedOut as err:
        raise TooManyAttempts(minutes=str(max(1, round(err.seconds / 60)))) from err
    except (PanelUnavailable, SessionError) as err:
        raise ConnectionLost(str(err)) from err
    except ValueError as err:  # the code is not 4 digits: the panel could never accept it
        raise InvalidCode(str(err)) from err


async def _check_typed_code(client: PanelClient, code: str | None) -> None:
    """Check a typed code even when it turns out that there is nothing to do with it: answering
    "done" to a wrong code would mislead, and would leave it out of the count of wrong ones."""
    if code is not None and TYPED_CODE.get() and not await _valid_code(client, code):
        raise InvalidCode


async def _quick_arm_allowed(client: PanelClient) -> bool:
    try:
        return await client.async_quick_arm_allowed()
    except (PanelUnavailable, SessionError) as err:
        raise ConnectionLost(str(err)) from err


async def async_arm(
    client: PanelClient,
    mode: Arm,
    code: str | None,
    *,
    instant: bool = False,
    timeout: float = CONFIRM_TIMEOUT,
) -> None:
    """Arm the partition ``mode``-way (no entry delay if ``instant``); wait for the panel.

    With a ``code`` the panel is always armed with it.  Without one, Quick Arm is used, and only
    when the panel says that the option is on.
    """
    label = _label(mode, instant)
    view = current_view(client)
    if view.arm is mode and view.instant == instant:
        return  # already armed (or arming) that way
    if view.arm is not None:
        raise AlreadyArmed(mode=label)  # switching modes means disarming first
    if mode is Arm.AWAY and view.ready is False:
        raise NotReady(mode=label)
    if mode in (Arm.STAY, Arm.NIGHT) and view.can_arm_stay is False:
        raise NotReady(mode=label)
    if view.programming:
        # A panel in its programming screens is disarmed, but it is being programmed.
        raise InProgramming
    if not view.disarmed:
        raise ArmFailed(f"the panel is in an unexpected state ({view.code})", mode=label)

    def armed(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and v.arm is mode and v.instant == instant

    state = arm_state(mode, instant)
    if code is not None:
        # Unlike a disarm, arming with a code sends no ``disarm_prepare`` first.
        if not await _valid_code(client, code):
            raise InvalidCode
        await _send(client, commands.arm_with_code(code, state))
    else:
        # NEVER quick-arm on a guess: with its Quick Arm option off the panel does not refuse the
        # command, it REBOOTS (seen on an L5100 and an L7000).  So the option is read again now,
        # and anything but a clear "on" means that a code is needed.
        if not await _quick_arm_allowed(client):
            raise CodeRequired
        await _send(client, commands.arm_quick(state))
    if not await client.async_wait_status(armed, timeout):
        raise ArmFailed(mode=label)


async def async_disarm(
    client: PanelClient, code: str | None, *, timeout: float = CONFIRM_TIMEOUT
) -> None:
    """Disarm (also clears bypasses, a remembered alarm and latched troubles); await the panel."""
    view = current_view(client)
    if view.programming:
        # Disarmed already, but someone is in the programming screens; say so instead of either
        # reporting success or waiting for a confirmation the panel will not send.
        raise InProgramming
    # A disarmed partition still needs the Off sequence while something is latched: a remembered
    # alarm or exit error, a bypassed zone, or a trouble such as a tamper.  Seen live: the first Off
    # acknowledges an alarm or trouble and the second clears it; bypasses and an exit error clear
    # on the first.
    if view.disarmed and not (needs_clearing(client.status) or view.bypassed or view.troubles):
        await _check_typed_code(client, code)
        return
    if code is None:
        raise CodeRequired
    if not await _valid_code(client, code):
        raise InvalidCode

    def disarmed(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and v.disarmed and v.countdown is None

    await _send(client, commands.disarm_prepare(), commands.disarm_with_code(code))
    if not await client.async_wait_status(disarmed, timeout):
        raise DisarmFailed


async def async_set_bypass(
    client: PanelClient,
    code: str | None,
    zone: int,
    bypass: bool,
    *,
    timeout: float = CONFIRM_TIMEOUT,
) -> None:
    """Bypass (or stop bypassing) one zone and wait until the panel reports it."""
    view = current_view(client)
    info = client.status.zones.get(zone)
    if info is None or info.always_on:
        raise NotBypassable  # smoke, heat, CO and panic zones can never be bypassed
    if view.arm is not None:
        raise BypassWhileArmed  # (and what the panel lets us bypass is only known while disarmed)
    if view.programming:
        raise InProgramming  # the panel would acknowledge the bypass and not do it
    if not info.can_bypass:
        raise NotBypassable
    if _zone_bypassed(client.status, zone) is bypass:
        await _check_typed_code(client, code)
        return
    if code is None:
        raise CodeRequired
    if not await _valid_code(client, code):
        raise InvalidCode

    def done(status: PanelStatus) -> bool:
        return _zone_bypassed(status, zone) is bypass

    build = commands.bypass_zone if bypass else commands.unbypass_zone
    await _send(client, build(code, zone))
    if await client.async_wait_status(done, timeout):
        return
    # The panel normally pushes the change; ask once in case that push was missed.
    await client.async_refresh_zone_status()
    if not done(client.status):
        raise BypassFailed


def _zone_bypassed(status: PanelStatus, zone: int) -> bool:
    zone_status = status.zone_status.get(zone)
    return zone_status is not None and zone_status.bypassed


async def async_clear_bypasses(
    client: PanelClient, code: str | None, *, timeout: float = CONFIRM_TIMEOUT
) -> None:
    """Stop bypassing every zone (the panel's "Clear Bypasses" is the disarm sequence)."""
    view = current_view(client)
    if view.arm is not None:
        raise BypassWhileArmed  # the same sequence would disarm the system
    if not view.bypassed:
        await _check_typed_code(client, code)
        return
    await async_disarm(client, code, timeout=timeout)

    def cleared(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and not v.bypassed

    if not await client.async_wait_status(cleared, timeout):
        raise ClearBypassesFailed
    await client.async_refresh_zone_status()  # the zones' own flags: do not wait for a push


def _partition_needs_clearing(view: PartitionView) -> bool:
    return view.alarm_present or view.exit_error or "tamper" in view.troubles


def needs_clearing(status: PanelStatus) -> bool:
    """Something the panel keeps showing until an Off sequence: an alarm, an exit error, a
    sensor's latched tamper, the panel's own case tamper (seen live: a tamper stays after the
    cover is closed) or the lost supervision of a sensor that has reported since.  The case tamper
    is in the panel's own report and the supervision in the zones', not in the partition state."""
    view = _status_view(status)
    if view is None:
        return False
    return (
        _partition_needs_clearing(view)
        or bool(status.problems and status.problems.cover_tamper)
        or bool(status.supervision_latched)
    )


async def async_clear_alarm(
    client: PanelClient, code: str | None, *, timeout: float = CONFIRM_TIMEOUT
) -> None:
    """Clear an alarm, exit error or latched trouble still shown: the panel's Off sequence.

    The first Off sequence silences an alarm and the second clears the display, so one or two
    sequences are sent, whichever the panel needs.  Refused while armed: the same sequence would
    disarm.  Does nothing when no alarm is shown.
    """
    view = current_view(client)
    if view.arm is not None:
        raise ClearAlarmWhileArmed
    if not needs_clearing(client.status):
        await _check_typed_code(client, code)
        return

    def cleared(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and not _partition_needs_clearing(v)

    for _ in range(2):
        await async_disarm(client, code, timeout=timeout)
        if await client.async_wait_status(cleared, timeout):
            await client.async_refresh_zone_status()
            await client.async_refresh_problems()  # a case tamper clears without a push
            if not needs_clearing(client.status):
                return
    raise ClearAlarmFailed


def can_restart_exit(status: PanelStatus) -> bool:
    """The exit delay is running and the panel would restart it (one restart per arming)."""
    if not status.connected or status.partition is None:
        return False
    view = interpret(status.partition)
    if view.arm is None or view.countdown is None or view.countdown_kind != "exit":
        return False
    if status.options is not None and not status.options.restart_exit_time:
        return False
    return not status.exit_restarted


async def async_restart_exit(client: PanelClient, *, timeout: float = CONFIRM_TIMEOUT) -> None:
    """Restart the exit delay (the panel's Restart button); needs no code.

    Only while the exit countdown runs, only when the panel's *Restart Exit Time* option is on,
    and once per arming.  The panel confirms with a ``$0`` push; without it the request failed.
    """
    view = current_view(client)
    if view.arm is None or view.countdown is None or view.countdown_kind != "exit":
        raise NotInExitDelay
    status = client.status
    if status.options is not None and not status.options.restart_exit_time:
        raise RestartNotAllowed
    if status.exit_restarted:
        raise AlreadyRestarted
    await _send(client, commands.restart_exit_delay())
    if not await client.async_wait_status(lambda s: s.exit_restarted, timeout):
        raise RestartFailed


async def async_set_chime(
    client: PanelClient, on: bool, *, timeout: float = CONFIRM_TIMEOUT
) -> None:
    """Turn the panel-wide chime on or off (needs no code) and wait until the panel shows it."""
    if current_view(client).ready is None:
        raise ChimeNotNow  # armed, in programming or in a test mode: the panel would ignore it

    def done(status: PanelStatus) -> bool:
        return status.options is not None and status.options.chime_enabled is on

    if done(client.status):
        return
    await _send(client, commands.set_chime(on))
    if await client.async_wait_status(done, timeout):
        return
    # The panel normally pushes the change; ask once in case that push was missed.
    try:
        await client.async_refresh_options()
    except (PanelUnavailable, SessionError) as err:
        raise ConnectionLost(str(err)) from err
    if not done(client.status):
        raise ChimeFailed


async def async_panic(client: PanelClient, kind: str, *, timeout: float = CONFIRM_TIMEOUT) -> None:
    """Raise a Fire, Medical or Police panic alarm (needs no code); wait for the panel to show it.

    This is a real alarm.  Clear it with the *Clear alarms and tamper* button or a disarm.

    A panic zone with a silent response type (seen on an L7000: Police, 24 Hour Silent) raises a
    silent alarm, so that is what confirms it.  For any other zone a silent alarm does not count.
    """
    zone = client.status.zones.get(commands.PANIC_ZONES[kind])
    silent = zone is not None and zone.silent
    await _send(client, commands.panic(kind))

    def alarming(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and (v.alarm_present or (silent and v.silent))

    if not await client.async_wait_status(alarming, timeout):
        raise PanicFailed
    _LOGGER.info("%s %s alarm raised", "silent" if silent else "audible", kind)
