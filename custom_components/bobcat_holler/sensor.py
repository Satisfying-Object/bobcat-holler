"""Diagnostic sensors of the panel's device: where it is and which keypad entry is ours."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import CONF_HOST, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_IDENTITY, DOMAIN
from .entity import ZoneEntity, shared_serials, unique_id
from .firmware import parse_firmware
from .models import BobcatHollerConfigEntry
from .protocol import PartitionOptions
from .registry import ZonesSeen, forget_deleted_zones
from .zones import ZoneInfo, ZoneKind, display_names

# These only read what was set up; nothing to poll and nothing to run in parallel.
PARALLEL_UPDATES = 0


def keypad_pairs(identity: str) -> str:
    """The last two bytes of the keypad identity, as the panel's keypad list writes them.

    The identity is what the panel recognizes a keypad by, so it is a credential: only a hint
    that is enough to find the entry in the list is ever shown.
    """
    pairs = [identity[i : i + 2].upper() for i in range(0, len(identity), 2)]
    return ":".join(pairs[-2:])


@dataclass(frozen=True, slots=True)
class PanelInfo:
    key: str
    value: Callable[[BobcatHollerConfigEntry], str | None]
    enabled_by_default: bool = False


PANEL_INFO: tuple[PanelInfo, ...] = (
    PanelInfo("ip_address", lambda entry: str(entry.data[CONF_HOST]), enabled_by_default=True),
    PanelInfo(
        "product_id",
        lambda entry: (
            fw.product_id
            if (fw := parse_firmware(entry.runtime_data.client.status.firmware))
            else None
        ),
        enabled_by_default=True,
    ),
    PanelInfo("mac_address", lambda entry: entry.runtime_data.mac),
    PanelInfo("keypad_id", lambda entry: keypad_pairs(entry.data[CONF_IDENTITY])),
)


@dataclass(frozen=True, slots=True)
class PanelDelay:
    """One of the panel's delay times (seconds), shown as a diagnostic."""

    key: str
    # ``None`` where the panel did not report that particular delay, which leaves the entity
    # unknown rather than showing a made-up number.
    value: Callable[[PartitionOptions], int | None]


PANEL_DELAYS: tuple[PanelDelay, ...] = (
    PanelDelay("exit_delay", lambda o: o.exit_delay),
    PanelDelay("entry_delay_1", lambda o: o.entry_delay_1),
    PanelDelay("entry_delay_2", lambda o: o.entry_delay_2),
    # Not a delay the user waits out like the others: it is the window in which disarming stops
    # a burglary alarm from being reported to the monitoring station.  Fire and panic alarms go
    # out at once and are not held back by it.
    PanelDelay("alarm_report_delay", lambda o: o.alarm_report_delay),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(BobcatHollerPanelInfo(entry, info) for info in PANEL_INFO)
    async_add_entities(BobcatHollerPanelDelay(entry, delay) for delay in PANEL_DELAYS)

    client = entry.runtime_data.client
    known: set[int] = set()
    known_users: set[int] = set()
    seen = ZonesSeen()

    @callback
    def sync() -> None:
        zones = client.status.zones
        if not seen.changed(zones):
            return
        forget_deleted_zones(entry, known, zones)
        forget_deleted_zones(entry, known_users, zones)
        names = display_names(zones)
        shared = shared_serials(zones)
        # (the keypad's panic zones live under the panel's own device: no extra clutter there)
        new = sorted(n for n, i in zones.items() if i.kind is not ZoneKind.PANIC and n not in known)
        if new:
            async_add_entities(
                BobcatHollerZoneField(hass, entry, zones[n], names[n], zones[n].serial in shared, f)
                for n in new
                for f in ZONE_FIELDS
            )
            known.update(new)
        # a key fob's user (a zone reprogrammed into a key fob gains it, out of one loses it)
        key_fobs = {n for n, i in zones.items() if i.kind is ZoneKind.BUTTON}
        fresh = sorted(key_fobs - known_users)
        if fresh:
            async_add_entities(
                BobcatHollerZoneField(
                    hass, entry, zones[n], names[n], zones[n].serial in shared, USER_FIELD
                )
                for n in fresh
            )
            known_users.update(fresh)
        registry = er.async_get(hass)
        for n in sorted(known_users - key_fobs):
            if entity_id := registry.async_get_entity_id(
                "sensor", DOMAIN, unique_id(entry, n, "_user")
            ):
                registry.async_remove(entity_id)
            known_users.discard(n)

    sync()
    entry.async_on_unload(client.add_listener(sync))


class BobcatHollerPanelInfo(SensorEntity):
    """A fixed fact about the panel connection (the address is enabled by default, the rest not)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: BobcatHollerConfigEntry, info: PanelInfo) -> None:
        self._attr_entity_registry_enabled_default = info.enabled_by_default
        base = entry.entry_id
        self._attr_unique_id = f"{base}_panel_{info.key}"
        self._attr_translation_key = f"panel_{info.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})
        self._entry = entry
        self._info = info
        self._attr_native_value = info.value(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._entry.runtime_data.client.add_listener(self._refresh))

    @callback
    def _refresh(self) -> None:
        """The product id comes from the firmware, which is read again on every reconnect."""
        value = self._info.value(self._entry)
        if value != self._attr_native_value:
            self._attr_native_value = value
            self.async_write_ha_state()


class BobcatHollerPanelDelay(SensorEntity):
    """The exit delay or an entry delay of the panel, in seconds (disabled by default).

    Read when Home Assistant connects and then with the zone rescans (right after programming
    ends, and every 15 minutes); the panel does not push a change.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    # The panel only ever gives whole seconds, so show none: without this Home Assistant
    # renders a duration as "15.00 s", implying a precision the panel does not have.  It is a
    # default the user can still override per entity.
    _attr_suggested_display_precision = 0

    def __init__(self, entry: BobcatHollerConfigEntry, delay: PanelDelay) -> None:
        self._client = entry.runtime_data.client
        self._delay = delay
        base = entry.entry_id
        self._attr_unique_id = f"{base}_panel_{delay.key}"
        self._attr_translation_key = f"panel_{delay.key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})
        self._shown: tuple[int | None, bool] | None = None

    @property
    def available(self) -> bool:
        return self._client.status.connected and self._client.status.options is not None

    @property
    def native_value(self) -> int | None:
        options = self._client.status.options
        return None if options is None else self._delay.value(options)

    async def async_added_to_hass(self) -> None:
        self._shown = (self.native_value, self.available)
        self.async_on_remove(self._client.add_listener(self._changed))

    @callback
    def _changed(self) -> None:
        snapshot = (self.native_value, self.available)
        if snapshot != self._shown:
            self._shown = snapshot
            self.async_write_ha_state()


@dataclass(frozen=True, slots=True)
class ZoneField:
    """One fixed fact about a zone, shown as a diagnostic sensor on the zone's device."""

    key: str  # the unique-id suffix and the translation-key stem
    value: Callable[[ZoneInfo], int | str | None]
    enabled_by_default: bool = True


#: The user a key fob is assigned to (``l``: 2 is the Master user, a number for the others).  Only
#: key fobs have one, so only their devices get this sensor.
USER_FIELD = ZoneField("user", lambda i: i.user_number)

ZONE_FIELDS: tuple[ZoneField, ...] = (
    ZoneField("number", lambda i: i.number),
    ZoneField("loop", lambda i: i.loop),  # which input of the sensor the zone listens to
    ZoneField("response", lambda i: i.response_name),  # how the panel treats the zone
    # The panel's name for the device type (Door, Motion Sensor ...), from the zone's name.
    ZoneField("device_type", lambda i: i.device_type_name),
    # Next to the Chime yes/no sensor: which of the panel's sounds it is.
    ZoneField("chime_sound", lambda i: i.chime_sound_name, enabled_by_default=False),
)


class BobcatHollerZoneField(ZoneEntity, SensorEntity):
    """A zone's number, loop, response type, device type or chime sound (diagnostic, follows rescans)."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _platform_domain = "sensor"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool,
        field: ZoneField,
    ) -> None:
        self._init_zone(
            hass,
            entry,
            info,
            name,
            grouped,
            suffix=f"_{field.key}",
            kind=field.key,
            translation_key=f"zone_{field.key}",
        )
        self._field = field
        self._attr_entity_registry_enabled_default = field.enabled_by_default

    @property
    def native_value(self) -> int | str | None:
        info = self._client.status.zones.get(self._number)
        return None if info is None else self._field.value(info)

    def _snapshot(self) -> tuple[int | str | None, bool]:
        return self.native_value, self.available
