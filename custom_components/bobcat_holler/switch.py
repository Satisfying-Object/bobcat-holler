"""Bypass switches: one per zone that the panel allows to be bypassed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .control import async_set_bypass
from .entity import ZoneEntity, shared_serials, unique_id
from .models import BobcatHollerConfigEntry
from .registry import ZonesSeen, forget_deleted_zones, forget_entities
from .service import run_control
from .zones import QUIET, ZoneInfo, display_names

# Commands change the panel's state, so run them one at a time.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a switch for each zone that can be bypassed, now and when new ones appear."""
    if entry.runtime_data.code is None:
        # Bypassing needs the code and a switch cannot ask for one: with the code entered each
        # time, use the bypass_zone action instead.
        forget_entities(hass, entry, "switch", lambda unique_id: unique_id.endswith("_bypass"))
        return
    client = entry.runtime_data.client
    known: set[int] = set()
    seen = ZonesSeen()

    @callback
    def sync() -> None:
        zones = client.status.zones
        if not seen.changed(zones):
            return
        forget_deleted_zones(entry, known, zones)
        names = display_names(zones)
        shared = shared_serials(zones)
        new = sorted(n for n, info in zones.items() if info.can_bypass and n not in known)
        if new:
            async_add_entities(
                BobcatHollerBypass(hass, entry, zones[n], names[n], zones[n].serial in shared)
                for n in new
            )
            known.update(new)
        # A zone reprogrammed to a life-safety type (fire, 24 hour ...) must lose its switch.
        registry = er.async_get(hass)
        for n in sorted(known & set(zones)):
            if not zones[n].can_bypass:
                entity_id = registry.async_get_entity_id(
                    "switch", DOMAIN, unique_id(entry, n, "_bypass")
                )
                if entity_id:
                    registry.async_remove(entity_id)
                known.discard(n)

    sync()
    entry.async_on_unload(client.add_listener(sync))


class BobcatHollerBypass(ZoneEntity, SwitchEntity):
    """On while the zone is bypassed (ignored by the panel until cleared)."""

    _platform_domain = "switch"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool,
    ) -> None:
        self._hass = hass
        self._entry = entry
        code = entry.runtime_data.code
        assert code is not None  # no switches are created without a stored code
        self._code = code
        self._init_zone(
            hass,
            entry,
            info,
            name,
            grouped,
            suffix="_bypass",
            kind="bypass",
            translation_key="zone_bypass",
        )

    @property
    def is_on(self) -> bool:
        return self._client.status.zone_status.get(self._number, QUIET).bypassed

    def _snapshot(self) -> tuple[bool, bool]:
        return self.is_on, self.available

    async def async_turn_on(self, **kwargs: Any) -> None:
        await run_control(
            self._hass,
            self._entry,
            async_set_bypass(self._client, self._code.reveal(), self._number, True),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await run_control(
            self._hass,
            self._entry,
            async_set_bypass(self._client, self._code.reveal(), self._number, False),
        )
