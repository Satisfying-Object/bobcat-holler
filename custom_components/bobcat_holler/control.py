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


class ArmFailed(ControlError):
    key = "arm_failed"


class DisarmFailed(ControlError):
    key = "disarm_failed"


def arm_state(mode: Arm, instant: bool) -> str:
    """The partition state to write: away ``AW`` / instant ``AI``, stay ``ST`` / instant ``SI``."""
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


async def async_arm(
    client: PanelClient,
    mode: Arm,
    code: str | None,
    *,
    instant: bool = False,
    timeout: float = CONFIRM_TIMEOUT,
) -> None:
    """Arm the partition ``mode``-way (no entry delay if ``instant``); wait for the panel."""
    label = _label(mode, instant)
    view = current_view(client)
    if view.arm is mode and view.instant == instant:
        return  # already armed (or arming) that way
    if view.arm is not None:
        raise AlreadyArmed(mode=label)  # switching modes means disarming first
    if mode is Arm.AWAY and view.ready is False:
        raise NotReady(mode=label)
    if mode is Arm.STAY and view.can_arm_stay is False:
        raise NotReady(mode=label)
    if view.programming:
        # A panel in its programming screens is disarmed, but it is being programmed.
        raise ArmFailed("someone is in the panel's programming screens")
    if not view.disarmed:
        raise ArmFailed(f"the panel is in an unexpected state ({view.code})")

    def armed(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and v.arm is mode and v.instant == instant

    state = arm_state(mode, instant)
    await _send(client, commands.arm_quick(state))
    if await client.async_wait_status(armed, timeout):
        return

    # Quick Arm is an installer option; without it the panel needs the code.  Unlike a disarm,
    # arming with a code sends no ``disarm_prepare`` first.
    if code is None:
        raise CodeRequired  # Quick Arm is off on this panel and there is no stored code to use
    _LOGGER.warning("the panel did not arm on a quick-arm command; retrying with the code")
    if not await _valid_code(client, code):
        raise InvalidCode
    await _send(client, commands.arm_with_code(code, state))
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
        raise DisarmFailed("someone is in the panel's programming screens")
    # A disarmed partition still needs the Off sequence while something is latched: a remembered
    # alarm, a bypassed zone, or a trouble such as a tamper.  Seen live: the first Off acknowledges
    # an alarm or trouble and the second clears it; bypasses clear on the first.
    if view.disarmed and not (view.alarm_present or view.bypassed or view.troubles):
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
    if info is None or not info.can_bypass:
        raise NotBypassable  # smoke, heat, CO and panic zones can never be bypassed
    if view.arm is not None:
        raise BypassWhileArmed
    if _zone_bypassed(client.status, zone) is bypass:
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
        return
    await async_disarm(client, code, timeout=timeout)

    def cleared(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and not v.bypassed

    if not await client.async_wait_status(cleared, timeout):
        raise ClearBypassesFailed
    await client.async_refresh_zone_status()  # the zones' own flags: do not wait for a push


def needs_clearing(view: PartitionView) -> bool:
    """Something the panel keeps showing until an Off sequence: an alarm, an exit error or a
    sensor's latched tamper (seen live: it stays after the cover is closed)."""
    return view.alarm_present or view.exit_error or "tamper" in view.troubles


async def async_clear_alarm(
    client: PanelClient, code: str | None, *, timeout: float = CONFIRM_TIMEOUT
) -> None:
    """Clear an alarm, exit error or latched sensor tamper still shown: the panel's Off sequence.

    The first Off sequence silences an alarm and the second clears the display, so one or two
    sequences are sent, whichever the panel needs.  Refused while armed: the same sequence would
    disarm.  Does nothing when no alarm is shown.
    """
    view = current_view(client)
    if view.arm is not None:
        raise ClearAlarmWhileArmed
    if not needs_clearing(view):
        return

    def cleared(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and not needs_clearing(v)

    for _ in range(2):
        await async_disarm(client, code, timeout=timeout)
        if await client.async_wait_status(cleared, timeout):
            await client.async_refresh_zone_status()
            await client.async_refresh_problems()  # a case tamper clears without a push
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


async def async_panic(client: PanelClient, kind: str, *, timeout: float = CONFIRM_TIMEOUT) -> None:
    """Raise a Fire, Medical or Police panic alarm (needs no code); wait for the panel to show it.

    This is a real alarm.  Clear it with the *Clear alarms and tamper* button or a disarm.
    """
    await _send(client, commands.panic(kind))

    def alarming(status: PanelStatus) -> bool:
        v = _status_view(status)
        return v is not None and v.alarm_present

    if not await client.async_wait_status(alarming, timeout):
        raise PanicFailed
