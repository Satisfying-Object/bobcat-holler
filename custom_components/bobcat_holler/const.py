"""Constants for the Bobcat Holler integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "bobcat_holler"

CONF_IDENTITY: Final = "identity"  # hex of the 6-byte keypad identity we enrolled with
CONF_CODE: Final = "code"  # the user code, stored encrypted (see vault.py)
# Option: when a zone disappears from the panel, delete its entities and device (default: keep
# them, shown as unavailable, so automations that use them do not silently lose their entity).
CONF_AUTO_REMOVE_ZONES: Final = "auto_remove_deleted_zones"
CONF_AUTO_BYPASS_LOW_BATTERY: Final = "auto_bypass_low_battery"
CONF_AUTO_BYPASS_PERIMETER: Final = (
    "auto_bypass_perimeter"  # also perimeter and entry zones (off by default)
)
CONF_ALLOW_PANIC: Final = "allow_panic_buttons"  # off by default: the buttons raise a REAL alarm
#: Option: the Night button arms the panel's own Night Stay instead of Stay Instant.
CONF_NATIVE_NIGHT: Final = "native_night_stay"
#: Option: how long a motion zone's Occupancy sensor stays on after the panel last reported motion.
CONF_MOTION_HOLD: Final = "motion_hold"

# A wireless motion detector sleeps for about three minutes after each transmission to save its
# battery -- the panel's user guide says there is "a 3-minute delay between activations" -- so for
# most of that window it CANNOT report, whoever is in the room.  A motion zone reading closed
# therefore means "nothing was transmitted", never "nobody is there", and the Occupancy sensor
# holds on across the gap (see binary_sensor.BobcatHollerZoneOccupancy).
#
# The default is a little longer than the three minutes on purpose.  At exactly 180 s the hold ends
# just as the detector becomes able to transmit again, so a still-occupied room would blink off for
# the second or two the next report needs to arrive -- the one thing the hold exists to prevent.
DEFAULT_MOTION_HOLD: Final = 190.0
#: 0 turns the hold off (Occupancy then follows the zone exactly); an hour is the most we offer.
MOTION_HOLD_MAX: Final = 3600.0

# How long the config flow waits for the panel to answer while it is in enroll mode.
ENROLL_TIMEOUT: Final = 120.0
# Per-attempt handshake timeout for an already-enrolled identity (reconnects, setup).
HANDSHAKE_TIMEOUT: Final = 15.0
# Time without any answer (while the panel is reachable) after which we assume the keypad
# entry was removed from the panel and ask the user to re-enroll.
AUTH_LOST_AFTER: Final = 300.0

# The panel re-sends its partition state about every 8 seconds whether or not anything changed:
# its own heartbeat, seen live while the panel was idle.  Together with the keep-alive the
# integration sends every 30 seconds, that gives two independent signs of a live link -- the
# keep-alive catches a link we cannot write to, these catch a panel that answers but has stopped
# telling us anything.  The watchdog below arms itself only once it has actually seen the repeat,
# so a panel model that does not repeat is never dropped for being quiet.
PUSH_HEARTBEAT: Final = 8.0
# Silence longer than this (five missed repeats) means the pushes have stopped.
PUSH_SILENCE: Final = 5 * PUSH_HEARTBEAT
# ... and silence this long on a panel that still answers commands means it is wedged: reconnect,
# which re-subscribes to the pushes and re-reads everything.
PUSH_SILENCE_WEDGED: Final = 90.0
# How often the watchdog looks, and the longest gap it accepts as proof of the repeat (with how
# many such gaps in a row arm it).
PUSH_CHECK_INTERVAL: Final = 5.0
PUSH_CADENCE_MAX: Final = 20.0
PUSH_CADENCE_PROOF: Final = 3

# How often the zone list is re-read to notice zones that were added, removed or renamed.
ZONE_REFRESH_INTERVAL: Final = 900.0
# After programming ends a zone deleted in the tools screen is only committed when that screen is
# left, silently (seen live): read the zones this often, for this long, then go back to the above.
ZONE_REFRESH_FAST: Final = 60.0
ZONE_REFRESH_FAST_FOR: Final = 900.0
# Pushes arrive in bursts; wait this long for the burst to end before re-reading zone status.
ZONE_DEBOUNCE: Final = 0.15
ZONE_RESCAN_DELAY: Final = 1.0  # after the panel says programming ended, before re-reading zones

ISSUE_KEYPAD_REMOVED: Final = "keypad_removed"
#: After the entry is deleted: the panel still lists Home Assistant as a keypad (``_<entry id>``).
ISSUE_DELETE_KEYPAD: Final = "delete_keypad"
ISSUE_CODE_LOCKOUT: Final = "code_lockout"

# Passed to the reauth flow (never stored) to say *why* it was started.
REAUTH_REASON: Final = "reauth_reason"
REASON_KEYPAD_REMOVED: Final = "keypad_removed"

#: Sent when the integration bypasses a zone for a low battery (formatted with the entry id).
SIGNAL_AUTO_BYPASS = "bobcat_holler_auto_bypass_{}"
