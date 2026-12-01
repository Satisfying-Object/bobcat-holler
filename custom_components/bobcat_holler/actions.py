"""Actions that require the user code: bypass a zone, clear every bypass, clear a remembered alarm.

A switch or a button cannot ask for a code, so with the code entered each time these are the way
to bypass.  They work in both modes: with a stored code the ``code`` field is optional (a code
given here is used instead of the stored one); without one it is required.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import probatio
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .control import async_clear_alarm, async_clear_bypasses, async_set_bypass
from .models import BobcatHollerConfigEntry
from .panel import PanelClient
from .service import run_control

SERVICE_BYPASS_ZONE = "bypass_zone"
SERVICE_CLEAR_BYPASSES = "clear_bypasses"
SERVICE_CLEAR_ALARM = "clear_alarm"
ATTR_ENTITY_ID = "entity_id"
ATTR_BYPASS = "bypass"
ATTR_CODE = "code"

_ZONE_UNIQUE_ID = re.compile(r"_zone_(\d+)(?:_\w+)?$")

BYPASS_ZONE_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_ENTITY_ID): cv.entity_id,
        probatio.Optional(ATTR_BYPASS, default=True): cv.boolean,
        probatio.Optional(ATTR_CODE): cv.string,
    }
)
CLEAR_BYPASSES_SCHEMA = probatio.Schema(
    {probatio.Required(ATTR_ENTITY_ID): cv.entity_id, probatio.Optional(ATTR_CODE): cv.string}
)


def _entry_for(hass: HomeAssistant, entity_id: str) -> tuple[BobcatHollerConfigEntry, str]:
    """The (loaded) config entry an entity of this integration belongs to, and its unique id."""
    entity = er.async_get(hass).async_get(entity_id)
    if entity is None or entity.platform != DOMAIN or entity.config_entry_id is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="not_a_panel_entity",
            translation_placeholders={"entity_id": entity_id},
        )
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    if entry is None or entry.state.value != "loaded":
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="connection_lost")
    return entry, entity.unique_id


def _code_for(entry: BobcatHollerConfigEntry, call: ServiceCall) -> tuple[str | None, bool]:
    """The code to use and whether it is the stored one (a wrong stored code needs re-auth)."""
    typed = (call.data.get(ATTR_CODE) or "").strip()
    if typed:
        return typed, False
    stored = entry.runtime_data.code
    return (stored.reveal(), True) if stored is not None else (None, False)


async def _bypass_zone(call: ServiceCall) -> None:
    hass = call.hass
    entry, unique_id = _entry_for(hass, call.data[ATTR_ENTITY_ID])
    match = _ZONE_UNIQUE_ID.search(unique_id)
    if match is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="not_a_zone_entity",
            translation_placeholders={"entity_id": call.data[ATTR_ENTITY_ID]},
        )
    code, stored = _code_for(entry, call)
    await run_control(
        hass,
        entry,
        async_set_bypass(
            entry.runtime_data.client, code, int(match.group(1)), bool(call.data[ATTR_BYPASS])
        ),
        stored_code_used=stored,
    )


def _panel_action(
    action: Callable[[PanelClient, str | None], Awaitable[None]],
) -> Callable[[ServiceCall], Coroutine[Any, Any, None]]:
    """An action that only needs the panel and a code (clear every bypass, clear an alarm)."""

    async def handler(call: ServiceCall) -> None:
        entry, _ = _entry_for(call.hass, call.data[ATTR_ENTITY_ID])
        code, stored = _code_for(entry, call)
        await run_control(
            call.hass, entry, action(entry.runtime_data.client, code), stored_code_used=stored
        )

    return handler


_clear_bypasses = _panel_action(async_clear_bypasses)
_clear_alarm = _panel_action(async_clear_alarm)


def async_register_actions(hass: HomeAssistant) -> None:
    """Register the actions (once, when the integration is set up: not per config entry)."""
    hass.services.async_register(
        DOMAIN, SERVICE_BYPASS_ZONE, _bypass_zone, schema=BYPASS_ZONE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CLEAR_BYPASSES, _clear_bypasses, schema=CLEAR_BYPASSES_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CLEAR_ALARM, _clear_alarm, schema=CLEAR_BYPASSES_SCHEMA
    )
