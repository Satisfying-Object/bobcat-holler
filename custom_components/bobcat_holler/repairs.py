"""What opening a fixable repair notice does: the dialog it shows, and its Submit button.

Two of this integration's notices are fixable: "a zone is bypassed for a low battery"
(:class:`RestoreZoneFlow`, which stops bypassing the zone) and the one left behind when the
integration is deleted (:class:`DeleteKeypadFlow`, which only asks whether the keypad was removed
from the panel and does nothing to it).
"""

from __future__ import annotations

from typing import cast

import probatio
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from .const import ISSUE_CODE_LOCKOUT, ISSUE_DELETE_KEYPAD
from .control import async_set_bypass
from .models import BobcatHollerConfigEntry
from .service import run_control


class RestoreZoneFlow(RepairsFlow):
    """Ask whether the battery was replaced, then stop bypassing the zone.

    If the battery is still weak the zone reports it again and is bypassed again within seconds.
    """

    def __init__(self, entry_id: str, zone: int) -> None:
        self._entry_id = entry_id
        self._zone = zone

    def _entry(self) -> BobcatHollerConfigEntry | None:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.state.value != "loaded":
            return None
        return cast(BobcatHollerConfigEntry, entry)

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        entry = self._entry()
        code = entry.runtime_data.code if entry is not None else None
        if entry is None or code is None:
            return self.async_abort(reason="not_available")
        if user_input is None:
            # The repair dialog shows THIS text, not the issue's: it names the zone, which the
            # issue carries as its placeholder.
            issue = ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id)
            return self.async_show_form(
                step_id="confirm",
                data_schema=probatio.Schema({}),
                description_placeholders=issue.translation_placeholders if issue else None,
            )
        try:
            await run_control(
                self.hass,
                entry,
                async_set_bypass(entry.runtime_data.client, code.reveal(), self._zone, False),
            )
        except HomeAssistantError:
            return self.async_abort(reason="failed")
        return self.async_create_entry(data={})


class ConfirmFlow(RepairsFlow):
    """A notice that Submit simply removes: the keypad left on the panel after the integration was
    deleted, and too many wrong codes."""

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={})
        # The repair dialog shows THIS text, not the issue's: what it needs filled in (the panel's
        # address and the end of the keypad's ID, or the list of events) the issue carries as its
        # placeholders.
        issue = ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id)
        return self.async_show_form(
            step_id="confirm",
            data_schema=probatio.Schema({}),
            description_placeholders=issue.translation_placeholders if issue else None,
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the flow for a fixable notice of this integration."""
    if issue_id.startswith((f"{ISSUE_DELETE_KEYPAD}_", f"{ISSUE_CODE_LOCKOUT}_")):
        return ConfirmFlow()
    assert data is not None
    return RestoreZoneFlow(str(data["entry_id"]), int(cast(int, data["zone"])))
