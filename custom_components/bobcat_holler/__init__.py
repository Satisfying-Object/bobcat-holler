"""The Bobcat Holler integration: a local-push alarm panel integration."""

from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import CONF_HOST, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.hass_dict import HassKey

from .actions import async_register_actions
from .autobypass import LowBatteryBypass, delete_bypass_issues
from .const import (
    AUTH_LOST_AFTER,
    CONF_AUTO_BYPASS_LOW_BATTERY,
    CONF_CODE,
    CONF_IDENTITY,
    DOMAIN,
    ISSUE_DELETE_KEYPAD,
    ISSUE_KEYPAD_REMOVED,
    REASON_KEYPAD_REMOVED,
    REAUTH_REASON,
)
from .firmware import parse_firmware
from .models import BobcatHollerConfigEntry, BobcatHollerData, StoredCode
from .network import arp_lookup
from .panel import PanelClient, PanelUnavailable
from .sensor import keypad_pairs
from .vault import CodeDecryptError, async_drop_key_if_unused, async_get_vault

_LOGGER = logging.getLogger(__name__)

# More platforms (zones, bypass switches, panic buttons) follow in later phases.
PLATFORMS: list[Platform] = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.SENSOR,
    Platform.SWITCH,
]


# entry_id -> when the panel was first seen "reachable but silent" across failed setup attempts
_SILENT_SINCE: HassKey[dict[str, float]] = HassKey("bobcat_holler_silent_since")


def _monotonic() -> float:
    return time.monotonic()


def _lockout_store(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.lockout_{entry.entry_id}")


def _issue_id(entry: BobcatHollerConfigEntry) -> str:
    return f"{ISSUE_KEYPAD_REMOVED}_{entry.entry_id}"


@callback
def _report_keypad_removed(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
    """The panel is reachable but no longer answers our identity: tell the user how to fix it."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry),
        config_entry_id=entry.entry_id,
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=ISSUE_KEYPAD_REMOVED,
        translation_placeholders={"host": entry.data[CONF_HOST]},
    )
    entry.async_start_reauth(hass, data={REAUTH_REASON: REASON_KEYPAD_REMOVED})


@callback
def _clear_keypad_removed(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
    """The panel answers again: drop the repair issue and any reauth dialog still open for it."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))
    hass.data.get(_SILENT_SINCE, {}).pop(entry.entry_id, None)
    for flow in hass.config_entries.flow.async_progress_by_handler(
        DOMAIN, match_context={"entry_id": entry.entry_id, "source": SOURCE_REAUTH}
    ):
        hass.config_entries.flow.async_abort(flow["flow_id"])


@callback
def _note_setup_failure(
    hass: HomeAssistant, entry: BobcatHollerConfigEntry, err: PanelUnavailable
) -> None:
    """Track silence across setup retries: the connection manager that normally detects a removed
    keypad only exists once a first connection succeeded."""
    silent = hass.data.setdefault(_SILENT_SINCE, {})
    if not (err.no_answer and err.reachable):
        silent.pop(entry.entry_id, None)  # offline or a different failure: not a keypad problem
        return
    first = silent.setdefault(entry.entry_id, _monotonic())
    if _monotonic() - first >= AUTH_LOST_AFTER:
        _report_keypad_removed(hass, entry)


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions once; everything else is set up per config entry."""
    async_register_actions(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> bool:
    """Set up a panel from a config entry."""
    host: str = entry.data[CONF_HOST]
    code: str | None = None
    if CONF_CODE in entry.data:  # absent when the user chose to enter the code each time
        try:
            code = (await async_get_vault(hass)).decrypt(entry.data[CONF_CODE])
        except CodeDecryptError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="code_unreadable"
            ) from err

    @callback
    def keypad_removed() -> None:
        _report_keypad_removed(hass, entry)

    client = PanelClient(
        host, bytes.fromhex(entry.data[CONF_IDENTITY]), on_auth_lost=keypad_removed
    )
    # The wrong codes seen lately are kept (as times only, never the codes) so that restarting
    # Home Assistant or reloading the integration cannot be used to reset the limit on them.
    lockout_store = _lockout_store(hass, entry)
    if (saved := await lockout_store.async_load()) and isinstance(saved.get("failures"), list):
        client.restore_code_failures([float(t) for t in saved["failures"]])

    def _lockout_data() -> dict[str, list[float]]:
        return {"failures": client.export_code_failures()}

    @callback
    def _save_lockout() -> None:
        lockout_store.async_delay_save(_lockout_data, 1.0)

    async def _flush_lockout() -> None:
        await lockout_store.async_save(_lockout_data())  # (before a reload loads it again)

    client.code_failures_changed = _save_lockout
    entry.async_on_unload(_flush_lockout)
    try:
        await client.async_start()
        # From here on a failed setup must not leave the client running (it would keep
        # reconnecting with the same keypad id while Home Assistant retries): unload stops it.
        entry.async_on_unload(client.async_stop)
    except PanelUnavailable as err:
        _note_setup_failure(hass, entry, err)
        key = "no_answer" if err.no_answer and err.reachable else "cannot_connect"
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key=key, translation_placeholders={"host": host}
        ) from err

    mac = await hass.async_add_executor_job(arp_lookup, entry.data[CONF_HOST])
    entry.runtime_data = BobcatHollerData(
        client=client, code=None if code is None else StoredCode(code), mac=mac
    )
    _clear_keypad_removed(hass, entry)

    @callback
    def _recovered() -> None:
        if client.status.connected:
            _clear_keypad_removed(hass, entry)

    entry.async_on_unload(client.add_listener(_recovered))

    async def _stop(_: Event) -> None:
        await client.async_stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop))

    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name="Alarm panel",
        connections={(dr.CONNECTION_NETWORK_MAC, dr.format_mac(mac))} if mac else None,
        model="Security panel",
        model_id=entry.data[CONF_HOST],
        sw_version=firmware.version
        if (firmware := parse_firmware(client.status.firmware))
        else None,
        hw_version=_keypad_hint(entry.data[CONF_IDENTITY]),
    )

    @callback
    def _firmware_changed() -> None:
        """The panel's firmware was updated: the device shows the new version without a reload."""
        firmware = parse_firmware(client.status.firmware)
        registry = dr.async_get(hass)
        device = registry.async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
        if device and firmware and device.sw_version != firmware.version:
            registry.async_update_device(device.id, sw_version=firmware.version)

    entry.async_on_unload(client.add_listener(_firmware_changed))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if entry.options.get(CONF_AUTO_BYPASS_LOW_BATTERY) and entry.runtime_data.code is not None:
        LowBatteryBypass(hass, entry).start()
    else:
        delete_bypass_issues(hass, entry)  # the option is off: no notice may outlive it
    if entry.runtime_data.code is None:
        await async_drop_key_if_unused(hass)  # nothing stored any more: nothing to keep a key for
    return True


def _keypad_hint(identity: str) -> str:
    return "Keypad ID …" + keypad_pairs(identity)


async def async_unload_entry(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.client.async_stop()
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    device_entry: dr.DeviceEntry | dr.ChildDeviceEntry,
) -> bool:
    """Let the user delete a device the panel no longer has (the Delete button of the device page).

    Only a stale one: the panel's own device, and any zone or key fob that is still on the panel,
    are refused.  Nothing is decided while the panel's zone list is empty (a bad read is never
    "every zone was deleted")."""
    zones = entry.runtime_data.client.status.zones
    if not zones:
        return False
    zone_prefix = f"{entry.entry_id}_zone_"
    key_fob_prefix = f"{entry.entry_id}_transmitter_"
    for domain, key in device_entry.identifiers:
        if domain != DOMAIN:
            continue
        if key.startswith(zone_prefix) and key[len(zone_prefix) :].isdigit():
            return int(key[len(zone_prefix) :]) not in zones
        if key.startswith(key_fob_prefix):
            return key[len(key_fob_prefix) :] not in {z.serial for z in zones.values()}
    return False  # the panel itself


async def async_remove_entry(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
    """Clean up after an entry is deleted; drop the key when nothing needs it any more.

    (Its repair issues belong to the entry, so Home Assistant removes them itself.)

    The panel still lists Home Assistant as a keypad, and deleting that entry on the panel is best
    done now: with the integration gone nothing connects again while the panel's Keypad screen is
    open (a panel waiting there enrolls whatever knocks).  A repair issue, kept apart from the
    entry so it outlives it, says which entry to delete (the last two pairs of its ID only: the
    rest is a credential)."""
    await _lockout_store(hass, entry).async_remove()
    await async_drop_key_if_unused(hass)
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"{ISSUE_DELETE_KEYPAD}_{entry.entry_id}",
        is_fixable=True,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="delete_keypad_on_panel",
        translation_placeholders={
            "host": str(entry.data[CONF_HOST]),
            "keypad_id": keypad_pairs(entry.data[CONF_IDENTITY]),
        },
    )
