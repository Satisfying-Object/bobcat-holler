"""Key fob buttons as events: one event entity per button of a wireless key fob.

A key fob button press is over in an instant: the panel pushes ``1%49`` (zone 49 open) and
``1%-49`` (closed) in the same moment, and by the time anything reads the zone it is closed
again, so a sensor would never show it.  The press itself is the push, so each button fires a
``single_press`` event when that push arrives (Home Assistant's standard type for one short
press; the panel does not report long or repeated presses).  (Seen on a real panel for all
four buttons of a 4-button key fob; a press while disarmed can read ``1!49`` instead of
``1%49``.)
"""

from __future__ import annotations

import re

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, SIGNAL_AUTO_BYPASS
from .entity import ZoneEntity, shared_serials, unique_id
from .models import BobcatHollerConfigEntry
from .protocol import Push
from .registry import ZonesSeen, forget_deleted_zones
from .zones import ZoneInfo, ZoneKind, display_names, parse_monitor_push

# Events only report; they never change anything, so updates may run in parallel.
PARALLEL_UPDATES = 0

EVENT_SINGLE_PRESS = "single_press"  # ButtonEventType.SINGLE_PRESS from 2026.12
# "<partition><open flag><zone>": the open push of a zone (``%`` open while armed, ``!`` while
# disarmed).  The matching close push has a ``-`` before the zone number and is ignored.
_OPEN_PUSH = re.compile(r"^\d[%!](\d+)$")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create an event entity for each key fob button now and for any that appear later."""
    client = entry.runtime_data.client
    known: set[int] = set()
    seen = ZonesSeen()
    async_add_entities([BobcatHollerMonitorAlert(entry), BobcatHollerAutoBypass(entry)])

    @callback
    def sync() -> None:
        zones = client.status.zones
        if not seen.changed(zones):
            return
        forget_deleted_zones(entry, known, zones)
        names = display_names(zones)
        shared = shared_serials(zones)
        new = sorted(n for n, i in zones.items() if i.kind is ZoneKind.BUTTON and n not in known)
        if new:
            async_add_entities(
                BobcatHollerKeyFobButton(hass, entry, zones[n], names[n], zones[n].serial in shared)
                for n in new
            )
            known.update(new)
        # A zone reprogrammed so that it is no longer a key fob button loses its event entity.
        registry = er.async_get(hass)
        for n in sorted(known & set(zones)):
            if zones[n].kind is not ZoneKind.BUTTON:
                entity_id = registry.async_get_entity_id(
                    "event", DOMAIN, unique_id(entry, n, "_event")
                )
                if entity_id:
                    registry.async_remove(entity_id)
                known.discard(n)

    sync()
    entry.async_on_unload(client.add_listener(sync))


class BobcatHollerKeyFobButton(ZoneEntity, EventEntity):
    """One button of a wireless key fob: fires ``single_press`` when the panel reports it."""

    _attr_device_class = EventDeviceClass.BUTTON
    _attr_name = None  # the button's device is named for what the panel does for it
    _platform_domain = "event"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool,
    ) -> None:
        self._attr_event_types = [EVENT_SINGLE_PRESS]
        self._init_zone(hass, entry, info, name, grouped, suffix="_event")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._client.add_push_listener(self._on_push))

    @callback
    def _on_push(self, push: Push) -> None:
        match = _OPEN_PUSH.match(push.value) if push.kind == "S" else None
        if match and int(match.group(1)) == self._number:
            self._trigger_event(EVENT_SINGLE_PRESS)
            self.async_write_ha_state()


EVENT_MONITOR = "monitor"
EVENT_MONITOR_CONFIRM = "monitor_confirm"
EVENT_MONITOR_CLEAR = "monitor_clear"


class BobcatHollerMonitorAlert(EventEntity):
    """A zone with a "monitor" response became active (``monitor``, seen live: ``1$10+30``) or went
    back to normal (``monitor_clear``, seen live: ``1+-30``); ``monitor_confirm`` (``++``,
    seen live from a Resident Response zone: ``1$10++30``).  The event data names the zone."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "monitor_alert"
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: BobcatHollerConfigEntry) -> None:
        self._client = entry.runtime_data.client
        self._attr_event_types = [EVENT_MONITOR, EVENT_MONITOR_CONFIRM, EVENT_MONITOR_CLEAR]
        base = entry.entry_id
        self._attr_unique_id = f"{base}_monitor_alert"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})

    @property
    def available(self) -> bool:
        return self._client.status.connected

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._client.add_push_listener(self._on_push))
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    @callback
    def _on_push(self, push: Push) -> None:
        parsed = parse_monitor_push(push.value) if push.kind == "S" else None
        if parsed is None:
            return
        kind, zone = parsed
        zones = self._client.status.zones
        name = display_names(zones).get(zone) if zone in zones else None
        self._trigger_event(kind, {"zone": zone, "zone_name": name})
        self.async_write_ha_state()


EVENT_BYPASSED = "bypassed"


class BobcatHollerAutoBypass(EventEntity):
    """The integration bypassed a zone for its low battery (the "Bypass zones that report a low
    battery" option).  The event data names the zone, so one automation covers every zone and a
    bypass made by hand never fires it."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "auto_bypass"
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: BobcatHollerConfigEntry) -> None:
        self._entry_id = entry.entry_id
        self._client = entry.runtime_data.client
        self._attr_event_types = [EVENT_BYPASSED]
        self._attr_unique_id = f"{entry.entry_id}_auto_bypass"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})

    @property
    def available(self) -> bool:
        return self._client.status.connected

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_AUTO_BYPASS.format(self._entry_id), self._on_bypassed
            )
        )
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    @callback
    def _on_bypassed(self, zone: int, name: str | None) -> None:
        self._trigger_event(EVENT_BYPASSED, {"zone": zone, "zone_name": name})
        self.async_write_ha_state()
