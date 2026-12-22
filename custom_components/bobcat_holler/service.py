"""Running panel commands from entities: turn control errors into Home Assistant errors."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import NoReturn

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import DOMAIN
from .control import TYPED_CODE, ControlError, InvalidCode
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
    token = TYPED_CODE.set(not stored_code_used)
    try:
        await action
    except ControlError as err:
        if isinstance(err, InvalidCode) and stored_code_used:
            entry.async_start_reauth(hass)
        _raise(err, typed=not stored_code_used)
    finally:
        TYPED_CODE.reset(token)


def _raise(err: ControlError, *, typed: bool = False) -> NoReturn:
    error_class = ServiceValidationError if err.user_error else HomeAssistantError
    # A wrong typed code has its own message: the other one is about replacing the stored code.
    key = "invalid_typed_code" if typed and isinstance(err, InvalidCode) else err.key
    raise error_class(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=err.placeholders,
    ) from err
