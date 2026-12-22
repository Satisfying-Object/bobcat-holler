"""Bypass zones that report a low battery (an option, off by default).

A sensor with a weak battery tends to start misbehaving in the middle of the night.  With the
option on, such a zone is bypassed as soon as it can be: the panel ignores bypass requests while
armed (checked on a real panel), so that is the next moment it is disarmed, and the panel forgets
every bypass at each disarm, so it is bypassed again after each one until the battery is replaced.
The price is that the zone is not monitored while the panel is armed, so each one gets a repair
notice.  Life-safety zones (fire, smoke, heat, carbon monoxide, medical, panic, 24-hour) are
never touched, and neither is any other zone on the same transmitter (a combination smoke / CO
unit has several): a weak battery there puts the unit's life-safety protection at risk, so those
get a stronger notice instead.

The low-battery signal is the zone's trouble letter ``b`` (seen on a real panel).  While a zone is
bypassed the panel stops showing its trouble letters, so a zone stays "low" until the panel clears
the bypass.  The "bypassed" notice is persistent: it survives a restart (when the panel still has
the zone bypassed) and is picked up again at start, and it offers a Fix button (see ``repairs.py``).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import CONF_AUTO_BYPASS_PERIMETER, DOMAIN, SIGNAL_AUTO_BYPASS
from .control import TYPED_CODE, ControlError, InvalidCode, async_set_bypass
from .models import BobcatHollerConfigEntry
from .partition import interpret
from .zones import display_names, life_safety_serials

_LOGGER = logging.getLogger(__name__)

ISSUE_LOW_BATTERY: Final = "low_battery_bypassed"
ISSUE_LIFE_SAFETY: Final = "life_safety_low_battery"
ISSUE_NOT_BYPASSED: Final = "low_battery_not_bypassed"
#: Let a burst of pushes settle (a disarm sends several) before acting on the state.
SETTLE: Final = 2.0
#: After a failed attempt on a zone, leave it alone for this long.
RETRY_AFTER: Final = 120.0


def bypass_issue_zones(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> list[int]:
    """The zones this entry has an open "bypassed for a low battery" notice for."""
    prefix = f"{ISSUE_LOW_BATTERY}_{entry.entry_id}_"
    zones = []
    for domain, issue_id in ir.async_get(hass).issues:
        if domain == DOMAIN and issue_id.startswith(prefix) and issue_id[len(prefix) :].isdigit():
            zones.append(int(issue_id[len(prefix) :]))
    return sorted(zones)


@callback
def delete_bypass_issues(hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
    """Remove this entry's "bypassed" notices (the option was turned off, or the entry deleted)."""
    for zone in bypass_issue_zones(hass, entry):
        ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_LOW_BATTERY}_{entry.entry_id}_{zone}")


class LowBatteryBypass:
    """Watches the zones of one entry and bypasses the ones with a low battery."""

    def __init__(self, hass: HomeAssistant, entry: BobcatHollerConfigEntry) -> None:
        self._hass = hass
        self._entry = entry
        self._client = entry.runtime_data.client
        self._ours: set[int] = set()  # zones this object bypassed
        self._issues: set[int] = set()  # zones with an open "bypassed" repair notice
        self._safety_issues: set[int] = set()  # zones with an open life-safety repair notice
        self._held_issues: set[int] = set()  # doors / windows left alone (not opted in)
        self._failed: dict[int, float] = {}
        self._task: asyncio.Task[None] | None = None

    @callback
    def start(self) -> None:
        self._adopt_issues()
        self._entry.async_on_unload(self._client.add_listener(self._schedule))
        self._entry.async_on_unload(self._stop)
        self._schedule()

    @callback
    def _adopt_issues(self) -> None:
        """Take over the "bypassed" notices left by an earlier run (they are persistent)."""
        for zone in bypass_issue_zones(self._hass, self._entry):
            self._issues.add(zone)
            self._ours.add(zone)  # dropped again at once if the panel no longer has it bypassed

    def _issue_id(self, zone: int, kind: str = ISSUE_LOW_BATTERY) -> str:
        return f"{kind}_{self._entry.entry_id}_{zone}"

    @callback
    def _stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
        # The "bypassed" notices stay: they are persistent and are adopted again at the next start.
        for zone in self._safety_issues:
            ir.async_delete_issue(self._hass, DOMAIN, self._issue_id(zone, ISSUE_LIFE_SAFETY))
        for zone in self._held_issues:
            ir.async_delete_issue(self._hass, DOMAIN, self._issue_id(zone, ISSUE_NOT_BYPASSED))
        self._issues.clear()
        self._safety_issues.clear()
        self._held_issues.clear()

    @callback
    def _schedule(self) -> None:
        if self._task is None or self._task.done():
            self._task = self._hass.async_create_background_task(
                self._run(), "bobcat_holler.low_battery_bypass"
            )

    async def _run(self) -> None:
        await asyncio.sleep(SETTLE)
        status = self._client.status
        if not status.connected or status.partition is None:
            return
        view = interpret(status.partition)
        zones = status.zones
        shared = life_safety_serials(zones)
        reporting = {n for n, s in status.zone_status.items() if s.low_battery and n in zones}
        # Life safety first: such a zone, and any zone on the same transmitter, is never bypassed.
        protected = {n for n in reporting if zones[n].always_on or zones[n].serial in shared}
        candidates = {n for n in reporting - protected if zones[n].may_bypass}
        # A way in (a door, a window) is bypassed only when the user opted in: the low-battery
        # report is a radio message anyone nearby could fake, and a bypassed door is an open door.
        everything = bool(self._entry.options.get(CONF_AUTO_BYPASS_PERIMETER))
        held = set() if everything else {n for n in candidates if not zones[n].interior}
        low = candidates - held
        # While a zone is bypassed the panel stops showing its trouble letters (seen live: the
        # push is a bare ``1*30``), so a bypassed zone must stay "low" until the bypass is gone.
        # The panel clears every bypass at each disarm; a zone that is then quiet is fine again.
        self._ours = {
            n
            for n in self._ours
            if n in zones and (st := status.zone_status.get(n)) and st.bypassed
        }
        self._sync_issues(low | self._ours, protected, held)
        # Only a quiet, disarmed panel accepts (and should get) a bypass -- and not one whose
        # programming screens are open, because the panel is being programmed.
        if not view.disarmed or view.programming or view.countdown is not None or view.triggered:
            return
        for zone in sorted(low):
            if zones[zone].can_bypass and not status.zone_status[zone].bypassed:
                await self._bypass(zone)

    @callback
    def _sync_issues(self, low: set[int], protected: set[int], held: set[int]) -> None:
        zones = self._client.status.zones
        for zone in sorted(low - self._issues):
            self._create_issue(zone, ISSUE_LOW_BATTERY, zones[zone].name)
            self._issues.add(zone)
        for zone in sorted(self._issues - low):
            ir.async_delete_issue(self._hass, DOMAIN, self._issue_id(zone))
            self._issues.discard(zone)
        for zone in sorted(protected - self._safety_issues):
            self._create_issue(zone, ISSUE_LIFE_SAFETY, zones[zone].name, ir.IssueSeverity.ERROR)
            self._safety_issues.add(zone)
        for zone in sorted(self._safety_issues - protected):
            ir.async_delete_issue(self._hass, DOMAIN, self._issue_id(zone, ISSUE_LIFE_SAFETY))
            self._safety_issues.discard(zone)
        for zone in sorted(held - self._held_issues):
            self._create_issue(zone, ISSUE_NOT_BYPASSED, zones[zone].name)
            self._held_issues.add(zone)
        for zone in sorted(self._held_issues - held):
            ir.async_delete_issue(self._hass, DOMAIN, self._issue_id(zone, ISSUE_NOT_BYPASSED))
            self._held_issues.discard(zone)

    def _create_issue(
        self,
        zone: int,
        kind: str,
        name: str,
        severity: ir.IssueSeverity = ir.IssueSeverity.WARNING,
    ) -> None:
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            self._issue_id(zone, kind),
            config_entry_id=self._entry.entry_id,
            is_fixable=kind == ISSUE_LOW_BATTERY,  # restore the zone once the battery is replaced
            is_persistent=kind == ISSUE_LOW_BATTERY,  # the zone stays bypassed across a restart
            data={"entry_id": self._entry.entry_id, "zone": zone},
            severity=severity,
            translation_key=kind,
            translation_placeholders={"zone": name},
        )

    async def _bypass(self, zone: int) -> None:
        code = self._entry.runtime_data.code
        if code is None or time.monotonic() - self._failed.get(zone, -RETRY_AFTER) < RETRY_AFTER:
            return
        token = TYPED_CODE.set(False)  # the stored code: never counted or blocked
        try:
            await async_set_bypass(self._client, code.reveal(), zone, True)
        except ControlError as err:
            self._failed[zone] = time.monotonic()
            _LOGGER.warning("Could not bypass zone %s for its low battery: %s", zone, err.key)
            if isinstance(err, InvalidCode):
                self._entry.async_start_reauth(self._hass)
            return
        finally:
            TYPED_CODE.reset(token)
        self._failed.pop(zone, None)
        self._ours.add(zone)
        _LOGGER.info("Bypassed zone %s: it reports a low battery", zone)
        zones = self._client.status.zones
        name = display_names(zones).get(zone) if zone in zones else None
        async_dispatcher_send(
            self._hass, SIGNAL_AUTO_BYPASS.format(self._entry.entry_id), zone, name
        )
