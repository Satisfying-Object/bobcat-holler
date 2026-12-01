"""What every zone entity shares: ids, devices, labels, and following the panel's zone list."""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Mapping

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import ChildDeviceInfo, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.util import slugify

from .const import DOMAIN
from .models import BobcatHollerConfigEntry
from .zones import ZoneInfo, ZoneKind, guess_area


def unique_id(entry: BobcatHollerConfigEntry, number: int, suffix: str = "") -> str:
    """The unique id of a zone entity.  It is built from the entry id, which is random: the keypad
    identity is a credential and must not end up in the registries (and in the records Home
    Assistant keeps of deleted entities and devices)."""
    return f"{entry.entry_id}_zone_{number}{suffix}"


def shared_serials(zones: Mapping[int, ZoneInfo]) -> frozenset[str]:
    """Transmitter serials that more than one zone uses (a key fob's buttons, a two-loop sensor)."""
    counts = Counter(i.serial for i in zones.values() if i.serial)
    return frozenset(serial for serial, n in counts.items() if n > 1)


def group_label(zones: Mapping[int, ZoneInfo], info: ZoneInfo) -> str:
    """What tells the zones of one transmitter apart: the panel's name for what the zone does
    (``Arm Away``, ``Disarm``), or the zone number if two of them do the same thing (they share a
    response type code) or the panel has no name for it.  The name is only shown; the codes
    decide."""
    if info.response_name and info.response_type is not None:
        same = [
            z
            for z in zones.values()
            if z.serial == info.serial and z.response_type == info.response_type
        ]
        if len(same) == 1:
            return info.response_name
    return f"Zone {info.number}"


def transmitter_name(zones: Mapping[int, ZoneInfo], info: ZoneInfo) -> str:
    """The name of the device of a transmitter that several zones use (a key fob).

    It is the panel's name for the zone (``4 Button``).  When another key fob has the same name
    (two 4 Button key fobs), the lowest zone number of this key fob is added, as it is for two
    sensors with one name: ``4 Button (49)``, ``4 Button (53)``."""
    by_serial: dict[str, list[ZoneInfo]] = {}
    for zone in zones.values():
        if zone.serial:
            by_serial.setdefault(zone.serial, []).append(zone)
    first = {
        serial: min(group, key=lambda z: z.number)
        for serial, group in by_serial.items()
        if len(group) > 1
    }
    mine = first.get(info.serial or "")
    if mine is None:
        return info.name
    same = [z for serial, z in first.items() if serial != info.serial and z.name == mine.name]
    return f"{mine.name} ({mine.number})" if same else mine.name


def follow_transmitter_names(
    hass: HomeAssistant, entry: BobcatHollerConfigEntry, zones: Mapping[int, ZoneInfo]
) -> None:
    """Keep each key fob's device named as ``transmitter_name`` says.  The zone entities of a key
    fob are disabled, so this runs from the zone sync, not from them.  A name the user chose in
    Home Assistant is kept (it is stored apart from this one)."""
    registry = dr.async_get(hass)
    for serial in shared_serials(zones):
        first = min((z for z in zones.values() if z.serial == serial), key=lambda z: z.number)
        device = registry.async_get_device_by_identifier(
            (DOMAIN, transmitter_key(entry, serial)), entry.entry_id
        )
        name = transmitter_name(zones, first)
        if device is not None and device.name != name:
            registry.async_update_device(device.id, name=name)


def suggested_area(hass: HomeAssistant, info: ZoneInfo) -> str | None:
    """The existing area a new zone device is probably in (its name's words match the area's).

    Home Assistant applies it only when it first creates the device, so it is a starting point the
    user can change, never something that moves a device later.  Key fobs and the keypad's own
    panic zones have no room in their names, and new areas are never created."""
    if info.kind in (ZoneKind.BUTTON, ZoneKind.PANIC):
        return None
    areas = {area.name: area.aliases for area in ar.async_get(hass).async_list_areas()}
    return guess_area(info, areas)


def transmitter_key(entry: BobcatHollerConfigEntry, serial: str | None) -> str:
    """The identifier of the device of a transmitter that more than one zone uses."""
    return f"{entry.entry_id}_transmitter_{serial}"


def _model(info: ZoneInfo) -> str:
    return info.kind.value.replace("_", " ").title()


def ensure_transmitter_device(
    hass: HomeAssistant, entry: BobcatHollerConfigEntry, info: ZoneInfo, name: str
) -> str:
    """Register (or find) the parent device of a transmitter shared by several zones.

    A key fob with four buttons is one device (the key fob) with a child device for each button, so
    the parent must exist before a child names it.  Returns the parent's device id.
    """
    registry = dr.async_get(hass)
    parent = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, transmitter_key(entry, info.serial))},
        name=name,
        serial_number=info.serial_number,
        model=_model(info),
        suggested_area=suggested_area(hass, info),
        via_device_id=dr.async_get_device_id_by_identifier(
            hass, (DOMAIN, entry.entry_id), config_entry_id=entry.entry_id
        ),
    )
    return parent.id


def zone_device(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    info: ZoneInfo,
    display_name: str,
    grouped: bool,
    label: str | None = None,
    parent_name: str | None = None,
) -> DeviceInfo | ChildDeviceInfo:
    """The device a zone belongs to: its own; or, when zones share a transmitter, a child device
    (named for what the zone does, ``label``) of that transmitter's device.

    The keypad's own panic zones (Fire, Medical, Police) are not devices anyone has: their
    entities sit under the panel's device."""
    base = entry.entry_id
    if info.kind is ZoneKind.PANIC:
        return DeviceInfo(identifiers={(DOMAIN, base)})
    if grouped:
        return ChildDeviceInfo(
            identifiers={(DOMAIN, unique_id(entry, info.number))},
            name=label or f"Zone {info.number}",
            parent_device_id=ensure_transmitter_device(hass, entry, info, parent_name or info.name),
            suggested_area=suggested_area(hass, info),
        )
    return DeviceInfo(
        identifiers={(DOMAIN, unique_id(entry, info.number))},
        name=display_name,
        serial_number=info.serial_number,
        model=_model(info),
        suggested_area=suggested_area(hass, info),
        via_device_id=dr.async_get_device_id_by_identifier(
            hass, (DOMAIN, base), config_entry_id=entry.entry_id
        ),
    )


class ZoneEntity(Entity):
    """The base of every entity that belongs to one zone.

    It sets up the id and the device, writes the entity's state when something it shows changed
    (``_snapshot``), and follows what the panel does for a key fob's button: the label
    (``Arm Away``, ``Disarm``) comes from the zone's response type and names the button's child
    device.  It is read when the entity is created and again whenever the zones are read, so
    reprogramming a button renames the child device at once.  Only the device's name changes,
    never an entity id, and a name the user chose in Home Assistant is kept.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    #: The entity platform's domain (``binary_sensor`` ...): a key fob's button builds its entity
    #: id.
    _platform_domain = ""

    def _init_zone(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool,
        *,
        suffix: str = "",
        kind: str = "",
        translation_key: str | None = None,
    ) -> None:
        """``suffix`` ends the unique id and ``kind`` ends a key fob button's entity id.

        Zones that share a transmitter (``grouped``) are child devices of the transmitter's own
        device, named for what each does, so their entities need no label in their names."""
        self._client = entry.runtime_data.client
        self._number = info.number
        self._grouped = grouped
        self._entry_id = entry.entry_id
        self._device_key = unique_id(entry, info.number)
        self._label = group_label(self._client.status.zones, info) if grouped else None
        self._attr_unique_id = unique_id(entry, info.number, suffix)
        self._transmitter_name = (
            transmitter_name(self._client.status.zones, info) if grouped else None
        )
        self._attr_device_info = zone_device(
            hass, entry, info, name, grouped, self._label, self._transmitter_name
        )
        if translation_key is not None:
            self._attr_translation_key = translation_key
        if grouped and self._platform_domain:
            # The entity id of a key fob's button never says what the button does (that can be
            # reprogrammed): it says which button it is, by the sensor input (loop) it listens to.
            # (a 6 or 8 Button key fob has two halves that both listen to loops 1 to 4: the zone
            # number then tells its buttons apart)
            loops = [z.loop for z in self._client.status.zones.values() if z.serial == info.serial]
            unique = len(set(loops)) == len(loops)
            which = f"loop {info.loop}" if info.loop and unique else f"zone {info.number}"
            self.entity_id = (
                f"{self._platform_domain}."
                f"{slugify(f'{self._transmitter_name} {which} {kind}'.strip())}"
            )
        self._shown: Hashable | None = None

    @property
    def available(self) -> bool:
        status = self._client.status
        return status.connected and self._number in status.zones

    def _snapshot(self) -> Hashable:
        """What this entity shows; its state is written when this changes."""
        return self.available

    @callback
    def _zone_changed(self) -> None:
        """Called (before the state is written) when what the entity shows changed."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._shown = self._snapshot()
        self.async_on_remove(self._client.add_listener(self._changed))

    @callback
    def _changed(self) -> None:
        self._follow_label()
        snapshot = self._snapshot()
        if snapshot == self._shown:
            return  # something else on the panel changed; nothing to do for this zone
        self._shown = snapshot
        self._zone_changed()
        self.async_write_ha_state()

    @callback
    def _follow_label(self) -> None:
        """Adopt the panel's current label: it names the zone's child device."""
        zones = self._client.status.zones
        info = zones.get(self._number)
        if not self._grouped or info is None:
            return
        label = group_label(zones, info)
        if label == self._label:
            return
        self._label = label
        registry = dr.async_get(self.hass)
        device = registry.async_get_child_device_by_identifier(
            (DOMAIN, self._device_key), self._entry_id
        )
        if device is not None and device.name != label:
            registry.async_update_child_device(device.id, name=label)  # (a user's name stays)
