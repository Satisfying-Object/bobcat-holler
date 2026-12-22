"""The record of wrong codes: what the limit on them needs, and the notice that tells the owner.

Only times and counts are kept, never a code.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, ISSUE_CODE_LOCKOUT
from .panel import PanelClient

SAVE_DELAY = 1.0


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.lockout_{entry_id}")


async def async_remove_record(hass: HomeAssistant, entry_id: str) -> None:
    """Forget everything about a deleted entry (its notice goes with the entry)."""
    await _store(hass, entry_id).async_remove()


class WrongCodes:
    """Keeps one entry's record across restarts and shows its notice.

    There is ONE notice per entry.  It stays until the user dismisses it: a right code does not
    remove it, because the person who typed that code need not be the owner.  Each time the typed
    codes are paused it is created anew, so that it shows even if the last one was ignored, and it
    lists every pause since the user last dismissed it (by submitting or by ignoring it).
    """

    def __init__(self, hass: HomeAssistant, entry_id: str, client: PanelClient) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._client = client
        self._store = _store(hass, entry_id)
        self._issue_id = f"{ISSUE_CODE_LOCKOUT}_{entry_id}"
        #: Every pause so far, oldest first: when (wall clock) and after how many wrong codes.
        self.events: list[dict[str, float]] = []
        self._first_shown = 0  # index of the first event that the notice lists

    async def async_load(self) -> None:
        """Restore the record, so that a restart or a reload does not reset the limit."""
        saved = await self._store.async_load() or {}
        if isinstance(failures := saved.get("failures"), list):
            self._client.restore_code_failures([float(t) for t in failures])
        if isinstance(events := saved.get("events"), list):
            self.events = events
            self._first_shown = int(saved.get("first_shown", 0))
        self._client.code_failures_changed = self._save_soon
        self._client.code_lockout_started = self._lockout_started

    async def async_flush(self) -> None:
        """Write the record now (before a reload loads it again)."""
        await self._store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {
            "failures": self._client.export_code_failures(),
            "events": self.events,
            "first_shown": self._first_shown,
        }

    @callback
    def _save_soon(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)

    @callback
    def _lockout_started(self, attempts: int) -> None:
        issue = ir.async_get(self._hass).async_get_issue(DOMAIN, self._issue_id)
        if issue is None or issue.dismissed_version is not None:
            self._first_shown = len(self.events)  # dismissed since: start a new list
        self.events.append({"time": dt_util.utcnow().timestamp(), "attempts": attempts})
        self._save_soon()
        lines = [
            f"- {dt_util.as_local(dt_util.utc_from_timestamp(e['time'])):%Y-%m-%d %H:%M}"
            f" ({e['attempts']:.0f})"
            for e in self.events[self._first_shown :]
        ]
        # Deleted first: an update would leave an ignored notice ignored.
        ir.async_delete_issue(self._hass, DOMAIN, self._issue_id)
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            self._issue_id,
            is_fixable=True,
            is_persistent=True,
            config_entry_id=self._entry_id,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_CODE_LOCKOUT,
            translation_placeholders={"events": "\n".join(lines)},
        )
