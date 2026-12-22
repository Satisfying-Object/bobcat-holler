"""The alarm control panel entity."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from dataclasses import replace
from typing import Any

from homeassistant.components.alarm_control_panel import AlarmControlPanelEntity
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import CONF_NATIVE_NIGHT, DOMAIN
from .control import async_arm, async_disarm
from .models import BobcatHollerConfigEntry
from .partition import Arm, PartitionView, interpret
from .service import run_control
from .zones import GENERAL_RESPONSE, QUIET

_LOGGER = logging.getLogger(__name__)

#: The RF Sniffer Test never ends by itself (the panel's other test modes do, after hours), so
#: the owner is told when it has been running this long.
SNIFFER_NOTICE_AFTER = 900.0  # seconds

# Commands change the panel's state, so run them one at a time.
PARALLEL_UPDATES = 1

# Alarm types whose siren a disarm stops (the others are not assumed to behave that way).
_SILENCEABLE = frozenset({"burglary", "tamper", "system"})


def home_assistant_state(view: PartitionView) -> AlarmControlPanelState | None:
    """Map a partition to a Home Assistant state.

    The panel says which countdown it is (``>`` exit delay, ``<`` entry delay), so nothing needs
    guessing.  An alarm that a disarm already cancelled is only *remembered* (it clears on the next
    disarm) and does not make the partition ``triggered``.
    """
    if view.triggered:
        return AlarmControlPanelState.TRIGGERED
    if view.arm is not None:
        if view.countdown is not None:
            if view.countdown_kind == "entry":
                return AlarmControlPanelState.PENDING
            return AlarmControlPanelState.ARMING
        if view.arm is Arm.AWAY:
            if view.instant:
                return AlarmControlPanelState.ARMED_VACATION
            return AlarmControlPanelState.ARMED_AWAY
        if view.instant or view.arm is Arm.NIGHT:
            return AlarmControlPanelState.ARMED_NIGHT
        return AlarmControlPanelState.ARMED_HOME
    if view.disarmed:
        return AlarmControlPanelState.DISARMED
    return None  # a state code we know nothing about: report unknown rather than guess


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the alarm panel for a config entry."""
    async_add_entities([BobcatHollerAlarmPanel(entry)])


class BobcatHollerAlarmPanel(AlarmControlPanelEntity):
    """The partition, controlled with the stored code (no code is asked of the user)."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    # Disarming needs a code, so when none is stored (see __init__) Home Assistant shows its keypad.
    # Whether arming needs one too is kept up to date in ``_recompute``.
    _attr_code_arm_required = False
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_NIGHT
        | AlarmControlPanelEntityFeature.ARM_VACATION
    )

    def __init__(self, entry: BobcatHollerConfigEntry) -> None:
        self._entry = entry
        self._client = entry.runtime_data.client
        self._stored_code = entry.runtime_data.code
        self._attr_code_format = CodeFormat.NUMBER if self._stored_code is None else None
        base = entry.entry_id
        self._attr_unique_id = f"{base}_partition_1"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, base)})
        self._state: AlarmControlPanelState | None = None
        self._view: PartitionView | None = None
        self._silenced = False  # a disarm stopped the alarm, which is now only remembered
        # The panel's Auto Stay option arms Stay instead of Away when no exit door was used.
        self._auto_stay_converted = False
        self._auto_stay_warned = False  # the arming-time log warning is given once per start
        self._sniffer_timer: CALLBACK_TYPE | None = None

    @property
    def _auto_stay_issue_id(self) -> str:
        return f"auto_stay_converted_{self._entry.entry_id}"

    @property
    def _sniffer_issue_id(self) -> str:
        return f"rf_sniffer_left_on_{self._entry.entry_id}"

    # ---- state --------------------------------------------------------------------------
    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._client.add_listener(self._status_changed))
        self._recompute()

    async def async_will_remove_from_hass(self) -> None:
        ir.async_delete_issue(self.hass, DOMAIN, self._auto_stay_issue_id)
        self._cancel_sniffer_timer()
        ir.async_delete_issue(self.hass, DOMAIN, self._sniffer_issue_id)

    @callback
    def _status_changed(self) -> None:
        self._recompute()
        self.async_write_ha_state()

    def _recompute(self) -> None:
        partition = self._client.status.partition
        view = interpret(partition) if partition is not None else None
        # After the first disarm of a burglary or tamper alarm the siren stops and the panel waits
        # for a second disarm, but (observed for tamper) it does not always add the ``:`` cancel
        # flag.  So remember that this disarm silenced the alarm until the alarm goes away or
        # sounds again.  Fire, CO and other alarms are never treated this way.
        if view is None or not view.disarmed or not view.alarm_present or view.sounding:
            self._silenced = False
        elif view.disarm_event and view.alarms <= _SILENCEABLE:
            self._silenced = True
        if view is not None and self._silenced:
            view = replace(view, alarm_cancelled=True)
        converted = self._auto_stay_converted
        self._track_auto_stay(self._view, view)
        if self._auto_stay_converted != converted and self.hass is not None:
            self._sync_auto_stay_issue()
        # With no stored code, arming can do without one only while the panel's Quick Arm option is
        # known to be on (quick-arming with the option off reboots the panel).
        options = self._client.status.options
        self._attr_code_arm_required = self._stored_code is None and not (
            options is not None and options.quick_arm
        )
        self._view = view
        self._state = None if self._view is None else home_assistant_state(self._view)
        if self.hass is not None:
            self._watch_sniffer(view is not None and view.test_mode == "rf_sniffer")

    def _track_auto_stay(self, old: PartitionView | None, new: PartitionView | None) -> None:
        """Notice an Away arming that the panel turned into Stay (its Auto Stay option).

        Auto Stay acts when the exit delay ends and no exit door was used: the push after an Away
        exit countdown is then the Stay code (``AW`` -> ``ST``, ``AI`` -> ``SI``).  The flag is
        kept until the panel disarms or starts arming again.
        """
        if new is None or new.disarmed or new.countdown is not None:
            self._auto_stay_converted = False
        elif (
            old is not None
            and old.arm is Arm.AWAY
            and old.countdown_kind == "exit"
            and new.arm is Arm.STAY
            and new.instant == old.instant
        ):
            self._auto_stay_converted = True

    def _cancel_sniffer_timer(self) -> None:
        if self._sniffer_timer is not None:
            self._sniffer_timer()
            self._sniffer_timer = None

    def _watch_sniffer(self, running: bool) -> None:
        """Time the RF Sniffer Test: a timer starts with it and ends, with the notice, when it does.

        The sniffer does not end by itself, and while a test mode runs the panel may not be
        protecting fire and panic zones, so a sniffer left on for a long time is reported.
        """
        if not running:
            self._cancel_sniffer_timer()
            ir.async_delete_issue(self.hass, DOMAIN, self._sniffer_issue_id)
        elif self._sniffer_timer is None:
            self._sniffer_timer = async_call_later(
                self.hass, SNIFFER_NOTICE_AFTER, self._sniffer_still_running
            )

    @callback
    def _sniffer_still_running(self, _now: Any) -> None:
        self._sniffer_timer = None
        if self._view is not None and self._view.test_mode == "rf_sniffer":
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._sniffer_issue_id,
                config_entry_id=self._entry.entry_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="rf_sniffer_left_on",
            )

    def _sync_auto_stay_issue(self) -> None:
        """Tell the owner when an Away arming ended as Stay; take the notice away when it is over.

        The state shown is right (armed home), but an automation that armed Away believes the
        interior sensors are armed and they are not, so this must not pass unnoticed.  The notice
        appears only when it really happened and goes at the next disarm or arming.
        """
        if self._auto_stay_converted:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._auto_stay_issue_id,
                config_entry_id=self._entry.entry_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="auto_stay_converted",
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, self._auto_stay_issue_id)

    def _warn_if_auto_stay(self) -> None:
        """Log, once per start, that an Away arming may end as Stay (the panel's Auto Stay)."""
        options = self._client.status.options
        if options is not None and options.auto_stay and not self._auto_stay_warned:
            self._auto_stay_warned = True
            _LOGGER.warning(
                "Arming Away while the panel's Auto Stay Arming option is on: if nobody opens "
                "an exit door during the exit delay, the panel changes the arming to Stay and "
                "the interior sensors are not armed. Watch the auto_stay_converted attribute"
            )

    @property
    def available(self) -> bool:
        return self._client.status.connected

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        return self._state

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        view = self._view
        if view is None:
            return None
        status = self._client.status
        options = status.options
        # ``trouble_present`` is the panel's marker that troubles follow, not a kind of trouble,
        # so it is not one of the kinds shown.  When it is ALL the panel sent, something is
        # wrong but it did not say what, which is reported as "unspecified" rather than as an
        # empty list: the list is then non-empty exactly when the Trouble entity is on.
        # Everything the panel says is wrong with itself, from BOTH of the messages that carry
        # it: the partition status (which mostly only says "something"), and the panel's own
        # trouble report, which is where the conditions actually seen on a panel come from.
        # Merged into one list so an automation has one place to look -- the two messages are
        # not interchangeable and neither is complete on its own.
        kinds = set(view.troubles) - {"trouble_present"}
        problems = self._client.status.problems
        if problems is not None:
            kinds |= set(problems.names)
        # The partition's own ``tamper`` and the panel report's ``cover_tamper`` are probably
        # the same event reported twice, but that has never been shown, so they stay separate
        # rather than be collapsed into one name that would hide a real difference.
        names = sorted(kinds)
        if not names and view.troubles:
            names = ["unspecified"]  # the panel said something is wrong without saying what
        return {
            "panel_state": view.code,
            "countdown": view.countdown,
            "ready_to_arm": view.ready,
            "ready_to_arm_stay": view.can_arm_stay,
            "instant": view.instant,
            "zones_bypassed": view.bypassed,
            "zones_faulted": view.fault,
            # The panel's chime setting, true whatever the panel is doing; empty until the
            # options have been read.  The partition also carries a live chime flag
            # (``view.chime``, the ``.`` character) and it is DELIBERATELY not exposed: it is
            # the same one setting read a second way, and it is absent while the panel is armed,
            # so as a boolean it would read "off" for every armed system however the setting is
            # left -- a wrong answer that any template would take at face value.  This one is
            # only as fresh as the last options read (connect and each rescan), which is soon
            # enough for a convenience beep.  Neither says whether a given door will beep: that
            # also needs the ZONE's own Chime setting, an independent layer (see zones.py).
            "chime_enabled": options.chime_enabled if options else None,
            # The panel's own deadlines, in seconds, so an automation can work to the same ones
            # it does.  Each is also a diagnostic sensor, but those are disabled by default and
            # a template should not need four entities enabled first.  All are empty until the
            # panel's options have been read.
            "exit_delay": options.exit_delay if options else None,
            "entry_delay_1": options.entry_delay_1 if options else None,
            "entry_delay_2": options.entry_delay_2 if options else None,
            # Not a delay anyone waits out: the window in which disarming stops a burglary alarm
            # from reaching the monitoring station.  Fire and panic alarms are reported at once
            # and are NOT held back by it.
            "alarm_report_delay": options.alarm_report_delay if options else None,
            # The rest of the programmed settings, mirrored for the same reason as the delays:
            # each is also a diagnostic entity, but those are disabled by default and a template
            # should not need one enabled first.  ``auto_stay`` is the one most worth having --
            # it is why an Away arming can end up Stay.  All are empty until the options arrive.
            "auto_stay": options.auto_stay if options else None,
            "quick_arm": options.quick_arm if options else None,
            "quick_exit": options.quick_exit if options else None,
            "restart_exit_time": options.restart_exit_time if options else None,
            "display_exit_time": options.display_exit_time if options else None,
            "display_alarm_cancel": options.display_alarm_cancel if options else None,
            "alarm_types": sorted(view.alarms),
            "exit_error": view.exit_error,
            "test_mode": view.test_mode,
            "auto_stay_converted": self._auto_stay_converted,
            "burglary_abort": view.burglary_abort,
            "monitor_alert": view.monitor_alert,
            "phone_test_ok": view.phone_test_ok,
            # True while a zone set to the General Response type is open: the panel announces
            # it until an Off sequence, and the zone stays open until then.
            "general_response": any(
                info.response_type == GENERAL_RESPONSE
                and self._client.status.zone_status.get(number, QUIET).open
                for number, info in self._client.status.zones.items()
            ),
            "alarm_in_memory": view.alarm_present and view.alarm_cancelled,
            "troubles": names,
            # A panic key alarm looks like a burglary alarm; the zone that went off tells them
            # apart.
            "alarm_zones": [
                info.name
                for number, info in sorted(self._client.status.zones.items())
                if self._client.status.zone_status.get(number, QUIET).alarm and not info.silent
            ],
        }

    # ---- commands -----------------------------------------------------------------------
    def _code(self, typed: str | None) -> str | None:
        """The stored code, or else the one typed for this action (``None`` if neither)."""
        if self._stored_code is not None:
            return self._stored_code.reveal()  # a code passed by the caller is ignored
        return typed.strip() or None if typed else None

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        self._warn_if_auto_stay()
        await self._run(async_arm(self._client, Arm.AWAY, self._code(code)))

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self._run(async_arm(self._client, Arm.STAY, self._code(code)))

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Night = Stay Instant (stay, no entry delay), or the panel's own Night Stay by option."""
        if self._entry.options.get(CONF_NATIVE_NIGHT):
            await self._run(async_arm(self._client, Arm.NIGHT, self._code(code)))
            return
        await self._run(async_arm(self._client, Arm.STAY, self._code(code), instant=True))

    async def async_alarm_arm_vacation(self, code: str | None = None) -> None:
        """Vacation = Away Instant (away, no entry delay)."""
        self._warn_if_auto_stay()
        await self._run(async_arm(self._client, Arm.AWAY, self._code(code), instant=True))

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        await self._run(async_disarm(self._client, self._code(code)))

    async def _run(self, action: Awaitable[None]) -> None:
        await run_control(
            self.hass, self._entry, action, stored_code_used=self._stored_code is not None
        )
