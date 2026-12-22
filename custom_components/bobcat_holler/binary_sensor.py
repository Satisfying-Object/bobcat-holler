"""Zone sensors: one binary sensor per enrolled zone (doors, windows, motion, smoke ...)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import (
    CONF_AUTO_REMOVE_ZONES,
    CONF_MOTION_HOLD,
    DEFAULT_MOTION_HOLD,
    DOMAIN,
)
from .entity import ZoneEntity, follow_transmitter_names, shared_serials, unique_id
from .models import BobcatHollerConfigEntry
from .partition import interpret
from .problems import PanelFlags, PanelProblems
from .protocol import PartitionOptions
from .registry import ZonesSeen
from .zones import QUIET, ZoneInfo, ZoneKind, ZoneStatus, display_names

# (domain, unique-id suffix) of every entity a zone can have.  Add a new kind of zone entity HERE:
# deleting a zone removes exactly these, and the stale-entry cleanup recognizes exactly these.
_ZONE_ENTITIES = (
    ("binary_sensor", ""),
    ("binary_sensor", "_occupancy"),
    ("binary_sensor", "_battery"),
    ("binary_sensor", "_tamper"),
    ("binary_sensor", "_reporting"),
    ("binary_sensor", "_chime"),
    ("binary_sensor", "_alarm_report"),
    ("binary_sensor", "_supervised"),
    ("switch", "_bypass"),
    ("event", "_event"),
    ("sensor", "_number"),
    ("sensor", "_loop"),
    ("sensor", "_response"),
    ("sensor", "_device_type"),
    ("sensor", "_chime_sound"),
    ("sensor", "_user"),
)
_ZONE_ID = re.compile(
    r"^(\d+)(?:_(?:" + "|".join(suffix[1:] for _, suffix in _ZONE_ENTITIES if suffix) + "))?$"
)

# Zones only report; they never change anything, so updates may run in parallel.
PARALLEL_UPDATES = 0

DEVICE_CLASSES: dict[ZoneKind, BinarySensorDeviceClass | None] = {
    ZoneKind.DOOR: BinarySensorDeviceClass.DOOR,
    ZoneKind.WINDOW: BinarySensorDeviceClass.WINDOW,
    ZoneKind.MOTION: BinarySensorDeviceClass.MOTION,
    ZoneKind.SMOKE: BinarySensorDeviceClass.SMOKE,
    ZoneKind.HEAT: BinarySensorDeviceClass.HEAT,
    ZoneKind.CARBON_MONOXIDE: BinarySensorDeviceClass.CO,
    ZoneKind.GLASS_BREAK: BinarySensorDeviceClass.GLASS_BREAK,
    ZoneKind.WATER: BinarySensorDeviceClass.MOISTURE,
    ZoneKind.GARAGE_DOOR: BinarySensorDeviceClass.GARAGE_DOOR,
    ZoneKind.ENVIRONMENTAL: None,
    ZoneKind.TEMPERATURE: None,
    # a medical, police or panic zone: an emergency that is not smoke, gas or a tamper ("Unsafe" /
    # "Safe"); core uses the same class for a security panel's medical zones and emergency buttons
    ZoneKind.EMERGENCY: BinarySensorDeviceClass.SAFETY,
    ZoneKind.BUTTON: None,
    ZoneKind.PANIC: BinarySensorDeviceClass.SAFETY,
    ZoneKind.OTHER: None,
}
# A thermostat's temperature zone says which limit it watches in its supervision setting (seen on an
# L7000: zones 180 to 187, the even ones High Temp and the odd ones Low Temp).
TEMPERATURE_CLASSES: dict[int, BinarySensorDeviceClass] = {
    40: BinarySensorDeviceClass.COLD,
    41: BinarySensorDeviceClass.HEAT,
}


def device_class_of(info: ZoneInfo) -> BinarySensorDeviceClass | None:
    if info.kind is ZoneKind.TEMPERATURE and info.supervision is not None:
        return TEMPERATURE_CLASSES.get(info.supervision)
    return DEVICE_CLASSES[info.kind]


# Key fobs and keypad panic buttons are momentary event sources, not sensors worth a dashboard tile.
DISABLED_BY_DEFAULT = frozenset({ZoneKind.BUTTON, ZoneKind.PANIC})


@dataclass(frozen=True, slots=True)
class ZoneFlag:
    """A diagnostic yes/no of one zone (low battery, tamper), next to its main sensor."""

    key: str
    device_class: BinarySensorDeviceClass
    is_on: Callable[[ZoneStatus], bool]


ZONE_FLAGS: tuple[ZoneFlag, ...] = (
    ZoneFlag("battery", BinarySensorDeviceClass.BATTERY, lambda s: s.low_battery),
    ZoneFlag("tamper", BinarySensorDeviceClass.TAMPER, lambda s: s.tamper),
    ZoneFlag("reporting", BinarySensorDeviceClass.PROBLEM, lambda s: s.supervision_lost),
)


@dataclass(frozen=True, slots=True)
class PanelFlag:
    """A diagnostic yes/no of the panel itself."""

    key: str
    device_class: BinarySensorDeviceClass
    is_on: Callable[[PanelProblems], bool]
    enabled_by_default: bool = True


PANEL_FLAGS: tuple[PanelFlag, ...] = (
    # Home Assistant's "power" class is on while power is present, so AC loss is its inverse.
    PanelFlag("ac_power", BinarySensorDeviceClass.POWER, lambda p: not p.ac_loss),
    PanelFlag("battery", BinarySensorDeviceClass.BATTERY, lambda p: p.low_battery),
    PanelFlag("tamper", BinarySensorDeviceClass.TAMPER, lambda p: p.cover_tamper),
    # The three below are decoded from the panel's trouble report but have not yet been seen on
    # a panel, so they are off by default: the three above were each watched happening.
    # Radio jamming is also only detected at all when the panel's own RF Jam option is set to
    # log it, which is not its default, so this one can stay quiet for two separate reasons.
    # The manuals name what each condition IS but never how the panel decides: for jamming they
    # say only "an RF jamming condition or excessive interference", with no threshold or
    # duration, and nothing anywhere says how the panel decides or whether it tells the two
    # apart at all.  How much interference counts as "excessive" is undocumented too, so what
    # will and will not raise this is simply unknown: do not present it as proof of either.
    PanelFlag("rf_jam", BinarySensorDeviceClass.PROBLEM, lambda p: p.rf_jam, False),
    PanelFlag("phone_line", BinarySensorDeviceClass.PROBLEM, lambda p: p.phone_line_cut, False),
    # ``g`` of two neighbouring troubles: the panel also has ``c`` (reporter internal failure,
    # ``PanelProblems.reporter_failure``), which is NOT exposed.  The user manual shows a single
    # on-screen "Reporter Failure" for "a problem with the telephone dialer", and which of the
    # two letters drives it has never been observed, so do not assume this one covers it.
    PanelFlag("comm_failure", BinarySensorDeviceClass.PROBLEM, lambda p: p.comm_failure, False),
)


@dataclass(frozen=True, slots=True)
class PanelNotice:
    """What the panel itself is doing (programming, a message waiting ...), a diagnostic."""

    key: str
    is_on: Callable[[PanelFlags], bool]
    enabled_by_default: bool = False


PANEL_NOTICES: tuple[PanelNotice, ...] = (
    # seen live: the panel pushes ``0S "0P"`` while someone is in programming mode, but not while it
    # has a low backup battery; the partition state (``PM``) says it then
    PanelNotice("programming", lambda f: f.programming, enabled_by_default=True),
    # seen live: recording a message pushes ``0N?``; playing it leaves the flag on;
    # "delete all" clears it with a plain ``0N``.  It means "the message center is not empty".
    PanelNotice("message_waiting", lambda f: f.message_waiting, enabled_by_default=True),
    # these two are not yet confirmed on a panel, so they are off by default
    PanelNotice("remote_programming", lambda f: f.remote_programming),
    PanelNotice("rf_code_update", lambda f: f.rf_code_update),
)


@dataclass(frozen=True, slots=True)
class PanelOption:
    """One yes/no installer option of the panel, shown as a diagnostic (disabled by default)."""

    key: str
    is_on: Callable[[PartitionOptions], bool]


PANEL_OPTIONS: tuple[PanelOption, ...] = (
    PanelOption("chime_enabled", lambda o: o.chime_enabled),
    PanelOption("auto_stay", lambda o: o.auto_stay),
    PanelOption("quick_arm", lambda o: o.quick_arm),
    PanelOption("quick_exit", lambda o: o.quick_exit),
    PanelOption("restart_exit_time", lambda o: o.restart_exit_time),
    PanelOption("display_exit_time", lambda o: o.display_exit_time),
    PanelOption("display_alarm_cancel", lambda o: o.display_alarm_cancel),
)


@dataclass(frozen=True, slots=True)
class ZoneSetting:
    """A programmed yes/no setting of one zone (chime, alarm report, supervised)."""

    key: str
    value: Callable[[ZoneInfo], bool | None]
    # Whether the zone has this setting at all.  A binary sensor's ``unknown`` means "not yet
    # known" in Home Assistant, so a setting that can never have a value gets no entity rather
    # than one that sits at ``unknown`` for good.
    applies: Callable[[ZoneInfo], bool] = lambda info: True


ZONE_SETTINGS: tuple[ZoneSetting, ...] = (
    ZoneSetting("chime", lambda i: i.chime),
    ZoneSetting("alarm_report", lambda i: i.alarm_report),
    # A key fob's input type is neither supervised nor unsupervised (it reads 5, where a sensor
    # reads 3 or 4), so the panel has no answer to give for one.
    ZoneSetting("supervised", lambda i: i.supervised, lambda i: i.kind is not ZoneKind.BUTTON),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a sensor for each zone now and for every zone that appears later."""
    client = entry.runtime_data.client
    known: set[int] = set()
    wireless: set[int] = set()  # zones that have their battery / tamper / settings diagnostics
    settings: dict[int, set[str]] = {}  # per zone: the yes/no settings it has entities for
    motion: set[int] = set()  # zones that have an Occupancy sensor
    # One value for every motion zone: the hold is there to cover the detector's sleep window,
    # which is a property of the hardware and the same on each of them.  The entry reloads when
    # the options change, so this is read once.
    hold = float(entry.options.get(CONF_MOTION_HOLD, DEFAULT_MOTION_HOLD))
    seen = ZonesSeen()
    # Zones deleted while Home Assistant was not running still have registry entries.  They are
    # removed only once a SECOND read of the zones agrees, so one odd first read cannot wipe them.
    first_read: list[set[int] | None] = [
        set(client.status.zones) if entry.options.get(CONF_AUTO_REMOVE_ZONES, False) else None
    ]

    @callback
    def sync() -> None:
        zones = client.status.zones
        if first_read[0] is not None and client.status.zone_reads >= 2:
            _remove_stale_registry_entries(hass, entry, first_read[0] | set(zones))
            first_read[0] = None
        if not seen.changed(zones):
            return
        names = display_names(zones)
        shared = shared_serials(zones)
        follow_transmitter_names(hass, entry, zones)
        new = sorted(n for n in zones if n not in known)
        async_add_entities(
            BobcatHollerZone(hass, entry, zones[n], names[n], zones[n].serial in shared)
            for n in new
        )
        known.update(new)
        # A wireless sensor also has battery, tamper and settings diagnostics.  A zone reprogrammed
        # on the panel can start or stop being one, so they follow (a panic key never has them).
        for n in sorted(known & set(zones)):
            info = zones[n]
            is_wireless = bool(info.serial) and info.kind is not ZoneKind.PANIC
            # Which of the yes/no settings this zone has.  Reprogramming can change it too: a
            # zone turned into a key fob loses ``Supervised``, and one turned back into a sensor
            # gains it.
            wants = {s.key for s in ZONE_SETTINGS if s.applies(info)} if is_wireless else set()
            if is_wireless and n not in wireless:
                grouped = info.serial in shared
                async_add_entities(
                    [
                        *(
                            BobcatHollerZoneFlag(hass, entry, info, names[n], grouped, flag)
                            for flag in ZONE_FLAGS
                        ),
                        *(
                            BobcatHollerZoneSetting(hass, entry, info, names[n], grouped, setting)
                            for setting in ZONE_SETTINGS
                            if setting.key in wants
                        ),
                    ]
                )
                wireless.add(n)
                settings[n] = wants
            elif is_wireless and settings.get(n, set()) != wants:
                had = settings.get(n, set())
                grouped = info.serial in shared
                async_add_entities(
                    BobcatHollerZoneSetting(hass, entry, info, names[n], grouped, setting)
                    for setting in ZONE_SETTINGS
                    if setting.key in wants - had
                )
                _remove_zone_diagnostics(hass, entry, n, [f"_{key}" for key in had - wants])
                settings[n] = wants
            elif not is_wireless and n in wireless:
                _remove_zone_diagnostics(
                    hass,
                    entry,
                    n,
                    [
                        *(f"_{f.key}" for f in ZONE_FLAGS),
                        *(f"_{s.key}" for s in ZONE_SETTINGS),
                    ],
                )
                wireless.discard(n)
                settings.pop(n, None)
            # A motion zone also gets an Occupancy sensor, which holds ``on`` across the
            # detector's sleep window.  Reprogramming can turn a zone into a motion sensor or
            # stop it being one, so this follows the panel too.
            if info.kind is ZoneKind.MOTION and n not in motion:
                async_add_entities(
                    [
                        BobcatHollerZoneOccupancy(
                            hass, entry, info, names[n], info.serial in shared, hold
                        )
                    ]
                )
                motion.add(n)
            elif info.kind is not ZoneKind.MOTION and n in motion:
                _remove_zone_diagnostics(hass, entry, n, ["_occupancy"])
                motion.discard(n)
        if entry.options.get(CONF_AUTO_REMOVE_ZONES, False):
            _remove_deleted(hass, entry, known, set(zones))
            wireless.intersection_update(known)
            motion.intersection_update(known)
            for gone in set(settings) - known:
                del settings[gone]

    async_add_entities(
        [
            BobcatHollerPanelTrouble(entry),
            BobcatHollerPanelConnected(entry),
            BobcatHollerPanelSilentAlarm(entry),
            *(BobcatHollerPanelFlag(entry, f) for f in PANEL_FLAGS),
            *(BobcatHollerPanelOption(entry, o) for o in PANEL_OPTIONS),
            *(BobcatHollerPanelNotice(entry, n) for n in PANEL_NOTICES),
        ]
    )
    sync()
    entry.async_on_unload(client.add_listener(sync))


@callback
def _remove_zone_diagnostics(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    number: int,
    suffixes: list[str],
) -> None:
    """Remove the binary sensors a zone no longer has (it was reprogrammed).

    The diagnostics of a zone that stopped being wireless, or the Occupancy of one that stopped
    being a motion sensor; ``suffixes`` names them."""
    registry = er.async_get(hass)
    for suffix in suffixes:
        entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, unique_id(entry, number, suffix)
        )
        if entity_id:
            registry.async_remove(entity_id)


def _remove_entity_and_device(hass: HomeAssistant, entity_id: str) -> None:
    entities = er.async_get(hass)
    entity = entities.async_get(entity_id)
    if entity is None:
        return
    device_id = entity.device_id
    entities.async_remove(entity_id)
    if device_id and not er.async_entries_for_device(entities, device_id):
        devices = dr.async_get(hass)
        device = devices.async_get(device_id)
        parent_id = device.parent_device_id if isinstance(device, dr.ChildDeviceEntry) else None
        devices.async_remove_device(device_id)
        # A key fob's buttons are child devices of the key fob's device, which has no entities of
        # its own: it goes with its last button.
        if (
            parent_id
            and not er.async_entries_for_device(entities, parent_id)
            and not any(
                isinstance(d, dr.ChildDeviceEntry) and d.parent_device_id == parent_id
                for d in devices.devices
            )
        ):
            devices.async_remove_device(parent_id)


@callback
def _remove_deleted(
    hass: HomeAssistant, entry: BobcatHollerConfigEntry, known: set[int], present: set[int]
) -> None:
    if not present:
        return
    entities = er.async_get(hass)
    for number in sorted(known - present):
        for domain, suffix in _ZONE_ENTITIES:
            entity_id = entities.async_get_entity_id(
                domain, DOMAIN, unique_id(entry, number, suffix)
            )
            if entity_id:
                _remove_entity_and_device(hass, entity_id)
        known.discard(number)


@callback
def _remove_stale_registry_entries(
    hass: HomeAssistant, entry: BobcatHollerConfigEntry, present: set[int]
) -> None:
    if not present:
        return  # an empty list is a bad read, never "every zone was deleted"
    prefix = f"{entry.entry_id}_zone_"
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if entity.domain not in {"binary_sensor", "switch", "event", "sensor"}:
            continue
        if not entity.unique_id.startswith(prefix):
            continue
        match = _ZONE_ID.match(entity.unique_id[len(prefix) :])
        if match and int(match.group(1)) not in present:
            _remove_entity_and_device(hass, entity.entity_id)


class BobcatHollerZone(ZoneEntity, BinarySensorEntity):
    """A zone: ``on`` while the panel reports it open (or violated); a keypad panic zone from the
    panic until its alarm is cleared on the panel."""

    _attr_name = None
    _platform_domain = "binary_sensor"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool = False,
    ) -> None:
        self._init_zone(hass, entry, info, name, grouped)
        self._info = info
        self._display_name = name
        self._attr_device_class = device_class_of(info)
        self._attr_entity_registry_enabled_default = info.kind not in DISABLED_BY_DEFAULT
        if info.kind is ZoneKind.PANIC:
            self._attr_name = (
                info.name
            )  # a lone entity of the panel's device: "Alarm panel Medical"

    # ---- state ---------------------------------------------------------------------------
    def _status(self) -> ZoneStatus:
        return self._client.status.zone_status.get(self._number, QUIET)

    @property
    def is_on(self) -> bool | None:
        status = self._status()
        if self._info.kind is ZoneKind.PANIC:
            # A panic opens and closes its zone in one burst, too short to be seen; what stays is
            # the panel's memory of the alarm (``@F``, or ``_`` when the zone is silent).
            return bool(status.open or status.alarm or status.silent_alarm)
        return status.open

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        s = self._status()
        return {
            "zone": self._number,
            "bypassable": self._info.can_bypass,
            "bypassed": s.bypassed,
            "alarm": s.alarm and not self._info.silent,  # a silent alarm is never shown
            "trouble": s.trouble,
            "tamper": s.tamper,
            "supervision_lost": s.supervision_lost,
            "loop": self._info.loop,
            "response_type": self._info.response_name,
        }

    def _snapshot(self) -> tuple[ZoneInfo | None, ZoneStatus, bool]:
        return self._client.status.zones.get(self._number), self._status(), self.available

    @callback
    def _zone_changed(self) -> None:
        info = self._snapshot()[0]
        if info is not None and info != self._info:
            self._info = info
            if info.kind is not ZoneKind.PANIC:
                # The device type was changed on the panel (a Door became a Garage Door): follow it.
                self._attr_device_class = device_class_of(info)
                self._update_model(info)
            self._rename(info)

    @callback
    def _update_model(self, info: ZoneInfo) -> None:
        """Keep the device's model line (``Garage Door``) right; a shared key fob keeps its own."""
        if self._grouped or not self.registry_entry or not self.registry_entry.device_id:
            return
        model = info.kind.value.replace("_", " ").title()
        dr.async_get(self.hass).async_update_device(self.registry_entry.device_id, model=model)

    @callback
    def _rename(self, info: ZoneInfo) -> None:
        """The zone was renamed on the panel: follow it (a name the user set stays untouched).

        A zone on its own renames its device.  The device of a transmitter that several zones
        share (a key fob) is renamed by ``follow_transmitter_names`` instead (its zone entities are
        disabled, so they would never see it)."""
        if info.kind is ZoneKind.PANIC or self._grouped:
            return  # a panic key's device is the panel's own: never rename that
        names = display_names(self._client.status.zones)
        new_name = names.get(info.number, info.name)
        if new_name == self._display_name:
            return
        device_id = self.registry_entry.device_id if self.registry_entry else None
        if device_id is None:
            return
        self._display_name = new_name
        dr.async_get(self.hass).async_update_device(device_id, name=new_name)


class BobcatHollerZoneOccupancy(ZoneEntity, BinarySensorEntity):
    """A motion zone's occupancy: ``on`` while the panel reported motion within the hold.

    A wireless motion detector sleeps for about three minutes after each transmission to save its
    battery, so for most of that window its zone reads closed however much movement there is.
    The Motion sensor next to this one reports exactly what the panel reports, which means its
    ``off`` says only "nothing was transmitted" and never "the room is empty".  This entity holds
    ``on`` across that blind spot, so it is the one to use for presence.

    The hold restarts on every report of motion, so somebody who keeps moving keeps it on, and it
    clears a little over three minutes after the last report.  It is not remembered: after a
    restart of Home Assistant it starts ``off``, like the zone it follows.  A hold of 0 turns it
    off and the entity follows the zone exactly.  Disabled by default (the Motion sensor is the
    one most installations want), and created only for a zone the panel calls a motion sensor.
    """

    _platform_domain = "binary_sensor"
    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool,
        hold: float,
    ) -> None:
        self._init_zone(
            hass,
            entry,
            info,
            name,
            grouped,
            suffix="_occupancy",
            kind="occupancy",
            translation_key="zone_occupancy",
        )
        self._hold = hold
        self._held = False
        self._timer: Callable[[], None] | None = None

    def _motion(self) -> bool | None:
        """What the panel says right now (the same thing the Motion sensor shows)."""
        return self._client.status.zone_status.get(self._number, QUIET).open

    @property
    def is_on(self) -> bool | None:
        return self._held or self._motion()

    def _snapshot(self) -> tuple[bool | None, bool]:
        return self.is_on, self.available

    @callback
    def _cancel(self) -> None:
        if self._timer is not None:
            self._timer()
            self._timer = None

    @callback
    def _start_hold(self) -> None:
        """Motion was reported: hold from now, whether or not this entity was already on."""
        self._cancel()
        if self._hold <= 0:
            return
        self._held = True
        self._timer = async_call_later(self.hass, self._hold, self._hold_ended)

    @callback
    def _hold_ended(self, _now: Any) -> None:
        self._timer = None
        self._held = False
        self._shown = self._snapshot()
        self.async_write_ha_state()

    @callback
    def _changed(self) -> None:
        """As the base class, except that every report of motion restarts the hold.

        The base class calls back only when what the entity shows changed, and a second trip while
        this entity is already on changes nothing it shows -- yet that is exactly when the hold
        has to be pushed out.
        """
        self._follow_label()
        if self._motion():
            self._start_hold()
        snapshot = self._snapshot()
        if snapshot == self._shown:
            return
        self._shown = snapshot
        self._zone_changed()
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel)
        if self._motion():  # the zone is already open: start the hold with it
            self._start_hold()


class BobcatHollerZoneFlag(ZoneEntity, BinarySensorEntity):
    """A zone's low-battery or tamper flag (diagnostic), in the zone's device."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _platform_domain = "binary_sensor"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool,
        flag: ZoneFlag,
    ) -> None:
        self._init_zone(
            hass,
            entry,
            info,
            name,
            grouped,
            suffix=f"_{flag.key}",
            kind=flag.key,
            translation_key=f"zone_{flag.key}",
        )
        self._flag = flag
        self._attr_device_class = flag.device_class
        self._attr_entity_registry_enabled_default = info.kind not in DISABLED_BY_DEFAULT

    @property
    def is_on(self) -> bool | None:
        return self._flag.is_on(self._client.status.zone_status.get(self._number, QUIET))

    def _snapshot(self) -> tuple[bool | None, bool]:
        return self.is_on, self.available


class BobcatHollerZoneSetting(ZoneEntity, BinarySensorEntity):
    """A zone's chime, alarm report or supervision setting (diagnostic).

    Read with the zones, so a change made in the panel's zone programming shows up after the
    rescan that follows it.  Unknown until the panel has given a value for it.  Enabled by default
    like the other zone diagnostics, except for key fobs and keypad panic buttons.  A setting the
    zone cannot have gets no entity at all (see :attr:`ZoneSetting.applies`).
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _platform_domain = "binary_sensor"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: BobcatHollerConfigEntry,
        info: ZoneInfo,
        name: str,
        grouped: bool,
        setting: ZoneSetting,
    ) -> None:
        self._init_zone(
            hass,
            entry,
            info,
            name,
            grouped,
            suffix=f"_{setting.key}",
            kind=setting.key,
            translation_key=f"zone_{setting.key}",
        )
        self._setting = setting
        self._attr_entity_registry_enabled_default = info.kind not in DISABLED_BY_DEFAULT

    @property
    def is_on(self) -> bool | None:
        info = self._client.status.zones.get(self._number)
        return None if info is None else self._setting.value(info)

    def _snapshot(self) -> tuple[bool | None, bool]:
        return self.is_on, self.available


def _problems(client_status: Any) -> PanelProblems | None:
    """What is wrong with the panel, or ``None`` when it has not said.

    The partition's trouble flag is set whenever the panel has any trouble (seen for both a case
    tamper and an AC failure).  Without it nothing is wrong, even before the panel's detailed
    report has arrived, so a restart of Home Assistant does not leave these unknown.
    """
    if client_status.problems is not None:
        return client_status.problems  # type: ignore[no-any-return]
    partition = client_status.partition
    if partition is not None and not interpret(partition).troubles:
        return PanelProblems()
    return None


class _PanelEntity(BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry: BobcatHollerConfigEntry, key: str) -> None:
        self._client = entry.runtime_data.client
        base = entry.entry_id
        self._attr_unique_id = f"{base}_panel_{key}"
        self._attr_translation_key = f"panel_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})
        self._shown: tuple[bool | None, bool] | None = None

    @property
    def available(self) -> bool:
        return self._client.status.connected

    async def async_added_to_hass(self) -> None:
        self._shown = (self.is_on, self.available)
        self.async_on_remove(self._client.add_listener(self._changed))

    @callback
    def _changed(self) -> None:
        snapshot = (self.is_on, self.available)
        if snapshot != self._shown:
            self._shown = snapshot
            self.async_write_ha_state()


class BobcatHollerPanelFlag(_PanelEntity):
    """A trouble the panel reports about itself (AC power, battery, tamper, radio jamming, the
    phone line, reporting to the monitoring station); unknown while the panel has not said."""

    def __init__(self, entry: BobcatHollerConfigEntry, flag: PanelFlag) -> None:
        super().__init__(entry, flag.key)
        self._flag = flag
        self._attr_device_class = flag.device_class
        self._attr_entity_registry_enabled_default = flag.enabled_by_default

    @property
    def is_on(self) -> bool | None:
        problems = _problems(self._client.status)
        return None if problems is None else self._flag.is_on(problems)


class BobcatHollerPanelOption(_PanelEntity):
    """An installer option of the panel (Auto Stay, Quick Arm ...).  Read when Home Assistant
    connects and then with the zone rescans (right after programming ends, and every 15 minutes),
    because the panel does not push a change.  Disabled by default."""

    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: BobcatHollerConfigEntry, option: PanelOption) -> None:
        super().__init__(entry, option.key)
        self._option = option

    @property
    def available(self) -> bool:
        return self._client.status.connected and self._client.status.options is not None

    @property
    def is_on(self) -> bool | None:
        options = self._client.status.options
        return None if options is None else self._option.is_on(options)


class BobcatHollerPanelNotice(_PanelEntity):
    """Whether the panel is in programming mode, has a voice message waiting, is in a remote
    programming session or is updating RF codes.  Unknown until the panel has said."""

    def __init__(self, entry: BobcatHollerConfigEntry, notice: PanelNotice) -> None:
        super().__init__(entry, notice.key)
        self._notice = notice
        self._attr_entity_registry_enabled_default = notice.enabled_by_default

    @property
    def is_on(self) -> bool | None:
        status = self._client.status
        if (
            self._notice.key == "programming"
            and status.partition is not None
            and interpret(status.partition).programming
        ):
            return True
        return None if status.flags is None else self._notice.is_on(status.flags)


class BobcatHollerPanelTrouble(_PanelEntity):
    """On while the panel reports any trouble, from EITHER message that carries one.

    The partition status has a trouble flag, and the panel's own trouble report names the
    conditions.  Both are consulted, because neither is complete: the partition mostly says only
    that something is wrong, while the panel report can arrive before any partition status
    has.  This also keeps the alarm panel's ``troubles`` attribute non-empty exactly when this
    sensor is on.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, entry: BobcatHollerConfigEntry) -> None:
        super().__init__(entry, "trouble")

    @property
    def is_on(self) -> bool | None:
        status = self._client.status
        problems = _problems(status)
        partition = status.partition
        if partition is None and problems is None:
            return None  # the panel has said nothing either way yet
        flagged = bool(interpret(partition).troubles) if partition is not None else False
        return flagged or (problems is not None and problems.any)


class BobcatHollerPanelSilentAlarm(_PanelEntity):
    """On while the panel reports a silent alarm, from any zone.

    Silent alarms are kept out of everything else, because a wall dashboard would tell an intruder
    that help was called.  Disabled by default: whoever enables it decides who gets to see it.
    """

    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: BobcatHollerConfigEntry) -> None:
        super().__init__(entry, "silent_alarm")

    @property
    def is_on(self) -> bool | None:
        partition = self._client.status.partition
        return None if partition is None else interpret(partition).silent


class BobcatHollerPanelConnected(_PanelEntity):
    """On while Home Assistant has a live session with the panel."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, entry: BobcatHollerConfigEntry) -> None:
        super().__init__(entry, "connected")

    @property
    def available(self) -> bool:
        return True  # it reports the connection, so it must still work when there is none

    @property
    def is_on(self) -> bool:
        return self._client.status.connected

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        status = self._client.status
        return {"last_error": status.last_error, "reconnects": status.reconnects}
