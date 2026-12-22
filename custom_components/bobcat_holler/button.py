"""The panel's "Restart exit delay", "Clear all bypasses" and "Clear alarm" buttons."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_ALLOW_PANIC, DOMAIN
from .control import (
    async_clear_alarm,
    async_clear_bypasses,
    async_panic,
    async_restart_exit,
    can_restart_exit,
    needs_clearing,
)
from .models import BobcatHollerConfigEntry
from .partition import interpret
from .protocol import commands
from .registry import ZonesSeen, forget_entities
from .service import run_control

# Commands change the panel's state, so run them one at a time.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    entities: list[ButtonEntity] = [BobcatHollerRestartExit(hass, entry)]  # needs no code
    if entry.runtime_data.code is None:
        # These need the code and a button cannot ask for one: use the actions instead.
        forget_entities(
            hass,
            entry,
            "button",
            lambda unique_id: unique_id.endswith(("_clear_bypasses", "_clear_alarm")),
        )
    else:
        entities += [BobcatHollerClearBypasses(hass, entry), BobcatHollerClearAlarm(hass, entry)]
    if entry.options.get(CONF_ALLOW_PANIC):
        # Second layer: each one is also disabled until the user enables it for itself.
        # Third: only while the panel uses its zone (its own screen hides the others too).
        _follow_panic_zones(hass, entry, async_add_entities)
    else:
        # (disabled first: a button the user enabled must not come back enabled with the option)
        forget_entities(
            hass,
            entry,
            "button",
            lambda unique_id: "_panic_" in unique_id,
            disable_first=True,
        )
    async_add_entities(entities)


def _follow_panic_zones(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Offer each panic button only while its zone is in use, also when that changes later.

    With the zone's response type set to Not Used the panel acknowledges a panic and does nothing
    (seen on an L7000), and such a zone is not among the zones that are read.
    """
    client = entry.runtime_data.client
    present: set[str] = set()
    seen = ZonesSeen()

    @callback
    def sync() -> None:
        zones = client.status.zones
        if not seen.changed(zones) or not zones:
            return  # (an empty list is a bad read, not "no panic zones")
        wanted = {kind for kind, zone in commands.PANIC_ZONES.items() if zone in zones}
        unwanted = tuple(f"_panic_{kind}" for kind in commands.PANIC_ZONES if kind not in wanted)
        forget_entities(hass, entry, "button", lambda unique_id: unique_id.endswith(unwanted))
        async_add_entities(BobcatHollerPanic(hass, entry, k) for k in sorted(wanted - present))
        present.clear()
        present.update(wanted)

    sync()
    entry.async_on_unload(client.add_listener(sync))


class BobcatHollerRestartExit(ButtonEntity):
    """Restarts the exit delay while it counts down (someone is still leaving).

    The panel offers this once per arming and only when its *Restart Exit Time* option is on, so
    the button is unavailable at any other time.  It needs no code.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "restart_exit"

    def __init__(self, hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._client = entry.runtime_data.client
        base = entry.entry_id
        self._attr_unique_id = f"{base}_restart_exit"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})

    @property
    def available(self) -> bool:
        return can_restart_exit(self._client.status)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    async def async_press(self) -> None:
        await run_control(self._hass, self._entry, async_restart_exit(self._client))


class BobcatHollerClearBypasses(ButtonEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "clear_bypasses"

    def __init__(self, hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._client = entry.runtime_data.client
        code = entry.runtime_data.code
        assert code is not None  # the button is only created with a stored code
        self._code = code
        base = entry.entry_id
        self._attr_unique_id = f"{base}_clear_bypasses"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})

    @property
    def available(self) -> bool:
        return self._client.status.connected

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    async def async_press(self) -> None:
        await run_control(
            self._hass, self._entry, async_clear_bypasses(self._client, self._code.reveal())
        )


class BobcatHollerClearAlarm(BobcatHollerClearBypasses):
    """Clears an alarm the panel still shows after a disarm; unavailable when none is shown.

    The alarm panel card hides Disarm once the state reads Disarmed, so without this there is no
    obvious way to clear a remembered alarm from Home Assistant.
    """

    _attr_translation_key = "clear_alarm"

    def __init__(self, hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
        super().__init__(hass, entry)
        self._attr_unique_id = f"{entry.entry_id}_clear_alarm"

    @property
    def available(self) -> bool:
        partition = self._client.status.partition
        if not self._client.status.connected or partition is None:
            return False
        return interpret(partition).arm is None and needs_clearing(self._client.status)

    async def async_press(self) -> None:
        await run_control(
            self._hass, self._entry, async_clear_alarm(self._client, self._code.reveal())
        )


class BobcatHollerPanic(ButtonEntity):
    """Raises a Fire, Medical or Police alarm: a REAL alarm (sirens, reported to monitoring).

    Two safeguards: the integration option *Allow panic buttons* (off by default) decides whether
    these exist at all, and each one is disabled until the user enables it.  Needs no code.  Exists
    only while the panel uses the zone it sets off.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_registry_enabled_default = False

    def __init__(self, hass: HomeAssistant, entry: BobcatHollerConfigEntry, kind: str) -> None:
        self._hass = hass
        self._entry = entry
        self._client = entry.runtime_data.client
        self._kind = kind
        base = entry.entry_id
        self._attr_unique_id = f"{base}_panic_{kind}"
        self._attr_translation_key = f"panic_{kind}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})

    @property
    def available(self) -> bool:
        return self._client.status.connected

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    async def async_press(self) -> None:
        await run_control(self._hass, self._entry, async_panic(self._client, self._kind))
