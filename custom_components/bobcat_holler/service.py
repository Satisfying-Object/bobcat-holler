"""Running panel commands from entities: turn control errors into Home Assistant errors."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import NoReturn

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .control import TYPED_CODE, ControlError, InvalidCode, TooManyAttempts
from .models import BobcatHollerConfigEntry


async def run_control(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    action: Awaitable[None],
    *,
    stored_code_used: bool = True,
) -> None:
    """Await ``action``; a stored code the panel no longer accepts starts re-authentication.

    A code the user typed for this one action is simply reported when it is wrong: there is
    nothing stored to ask them to replace.
    """
    issue_id = f"code_lockout_{entry.entry_id}"
    token = TYPED_CODE.set(not stored_code_used)
    try:
        await action
    except ControlError as err:
        if isinstance(err, InvalidCode) and stored_code_used:
            entry.async_start_reauth(hass)
        if isinstance(err, InvalidCode | TooManyAttempts) and (
            entry.runtime_data.client.code_lockout_remaining() > 0
        ):
            # Too many wrong codes: tell the owner, in case it was not them.
            ir.async_create_issue(
                hass,
                DOMAIN,
                issue_id,
                config_entry_id=entry.entry_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="code_lockout",
            )
        _raise(err)
    else:
        if entry.runtime_data.client.code_lockout_remaining() <= 0:
            ir.async_delete_issue(hass, DOMAIN, issue_id)  # (nothing happens when there is none)
    finally:
        TYPED_CODE.reset(token)


def _raise(err: ControlError) -> NoReturn:
    error_class = ServiceValidationError if err.user_error else HomeAssistantError
    raise error_class(
        translation_domain=DOMAIN,
        translation_key=err.key,
        translation_placeholders=err.placeholders,
    ) from err
