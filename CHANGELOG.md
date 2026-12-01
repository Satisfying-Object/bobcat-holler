# Changelog

All notable changes to Bobcat Holler are listed here, newest first. The version number is the one in the integration's `manifest.json`.

## 0.1.0 (first release)

- Arm (Away, Stay and their Instant variants), disarm and see the panel's state from Home Assistant, over your local network only.
- Zone sensors, bypass switches, panel status and problems, panel trouble sensors and diagnostic entities.
- Occupancy sensors for motion zones, with a configurable motion hold.
- Key fob buttons as event entities, one device per key fob.
- Restart exit delay, Clear all bypasses and Clear alarms and tamper buttons.
- Repair notices, for example when Auto Stay changes an Away arming to Stay, or when a zone reports a low battery.
- The user code stored encrypted or typed for each action, with a limit on wrong codes.
- Optional panic buttons (off by default) and optional automatic bypass for low-battery zones (off by default).
- The services `bypass_zone`, `clear_bypasses` and `clear_alarm`.
- English, Spanish, French and Portuguese.
- Tested on one panel model (L5100).
