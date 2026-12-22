"""Diagnostics for Bobcat Holler (identity, address and code are redacted)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import CONF_CODE, CONF_IDENTITY
from .firmware import parse_firmware
from .models import BobcatHollerConfigEntry

TO_REDACT = {CONF_HOST, CONF_IDENTITY, CONF_CODE}


def _scrub(text: str | None, host: str) -> str | None:
    """An error message can quote the panel's address: that is redacted too."""
    return None if text is None else text.replace(host, "**REDACTED**")


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BobcatHollerConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    status = entry.runtime_data.client.status
    partition = status.partition
    return {
        "entry_data": async_redact_data(entry.data, TO_REDACT),
        "code_stored": entry.runtime_data.code is not None,
        # every time typed codes were refused: when, and after how many wrong ones
        "wrong_code_events": [
            {
                "time": dt_util.utc_from_timestamp(e["time"]).isoformat(timespec="seconds"),
                "attempts": e["attempts"],
            }
            for e in entry.runtime_data.wrong_codes.events
        ],
        "status": {
            "connected": status.connected,
            "firmware": status.firmware,
            "firmware_product_id": fw.product_id
            if (fw := parse_firmware(status.firmware))
            else None,
            "firmware_version": fw.version if fw else None,
            "reconnects": status.reconnects,
            "last_error": _scrub(status.last_error, entry.data[CONF_HOST]),
            "partition": None
            if partition is None
            else {
                "state": partition.state,
                "countdown": partition.countdown,
                "transient": partition.transient,
                "flags": partition.flags,
                "raw": partition.raw,
            },
            "problems": None if status.problems is None else asdict(status.problems),
            # How the panel itself is set up (Auto Stay, Quick Arm, the delays ...)
            "options": None if status.options is None else asdict(status.options),
            "zones": [
                {
                    "zone": n,
                    "kind": info.kind.value,
                    "bypassable": info.can_bypass,
                    "loop": info.loop,
                    "response_type": info.response_name,
                    "response_type_code": info.response_type,
                    "device_type": info.device_type_name,
                    "device_type_code": info.device_type_code,
                    "user_number": info.user_number,
                    "input_type": info.supervision,
                    "supervised": info.supervised,
                    "alarm_report": info.alarm_report,
                    "chime": info.chime,
                    "attributes": info.attributes,  # the raw settings string, for new models
                    "wireless": info.serial is not None,  # the serial itself is not shared
                    # (a silent zone's flags would give away its alarm: not shown here either)
                    "status": "(hidden)"
                    if info.silent
                    else (status.zone_status[n].raw if n in status.zone_status else None),
                }
                for n, info in sorted(status.zones.items())
            ],
        },
    }
