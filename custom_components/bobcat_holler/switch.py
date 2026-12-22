"""The panel's Chime switch, and a Bypass switch for each zone that can be bypassed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .control import async_set_bypass, async_set_chime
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
    async_add_entities([BobcatHollerChime(hass, entry)])  # needs no code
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
        registry = er.async_get(hass)

        def switch_of(number: int) -> str | None:
            return registry.async_get_entity_id(
                "switch", DOMAIN, unique_id(entry, number, "_bypass")
            )

        # Home Assistant may start while the panel is armed, when the panel does not tell which
        # zones it lets us bypass: the zones that had a switch before get it back at once.
        new = sorted(
            n
            for n, info in zones.items()
            if n not in known
            and (info.can_bypass or (info.may_bypass and switch_of(n) is not None))
        )
        if new:
            async_add_entities(
                BobcatHollerBypass(hass, entry, zones[n], names[n], zones[n].serial in shared)
                for n in new
            )
            known.update(new)
        # A zone reprogrammed to a life-safety type (fire, 24 hour ...) must lose its switch.
        for n in sorted(known & set(zones)):
            if not zones[n].may_bypass:
                if entity_id := switch_of(n):
                    registry.async_remove(entity_id)
                known.discard(n)

    sync()
    entry.async_on_unload(client.add_listener(sync))


class BobcatHollerChime(SwitchEntity):
    """The panel-wide chime, as on the panel's own screen.

    The panel only takes a change while it is disarmed.  Disabled by default.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "panel_chime"
    _attr_entity_registry_enabled_default = False

    def __init__(self, hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._client = entry.runtime_data.client
        base = entry.entry_id
        self._attr_unique_id = f"{base}_panel_chime"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})
        self._shown: tuple[bool | None, bool] | None = None

    @property
    def available(self) -> bool:
        return self._client.status.connected and self._client.status.options is not None

    @property
    def is_on(self) -> bool | None:
        options = self._client.status.options
        return None if options is None else options.chime_enabled

    async def async_added_to_hass(self) -> None:
        self._shown = (self.is_on, self.available)
        self.async_on_remove(self._client.add_listener(self._changed))

    @callback
    def _changed(self) -> None:
        snapshot = (self.is_on, self.available)
        if snapshot != self._shown:
            self._shown = snapshot
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        await run_control(self._hass, self._entry, async_set_chime(self._client, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await run_control(self._hass, self._entry, async_set_chime(self._client, False))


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
