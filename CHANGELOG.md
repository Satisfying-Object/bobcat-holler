# Changelog

All notable changes to Bobcat Holler are listed here, newest first. The version number is the one in the integration's `manifest.json`.

## 0.2.1

This release only updates the README. The integration itself works exactly as in 0.2.0.

**README**

- The table of compatible panels is easier to read: one fact per column, with the explanations below it.
- The note near the top now says that two panels were tested.

## 0.2.0

The L7000 is now tested as well, next to the L5100, and most of the changes below come from those tests.

**Please note when you update**

- **Arming now uses your code.** Quick Arm is used only when Home Assistant has no code and the panel's Quick Arm option is on. If you enter the code each time and Quick Arm is off, arming now asks for the code.
- **Panic buttons** (only if you turned them on) are now offered only for the panic zones that the panel uses. The others are removed.
- Heat and cold zones of a thermostat are now heat and cold sensors, and the **Backup battery low** sensor is now called **Backup battery**. Entity IDs stay the same.

**New**

- **Night Stay:** the panel's own Night Stay shows as armed night, and a new option makes Arm night use it (off by default; only for panels that have it).
- **Chime switch** for the panel-wide chime, and a **Chime sound** sensor that names a zone's chime. Both are disabled by default.
- **Silent alarm** diagnostic sensor, disabled by default. The alarm panel itself still never shows a silent alarm.
- The device page shows which of the panel's keypad entries is Home Assistant, and the panel's product id.

**Arming and codes**

- Arming no longer restarts the panel when its Quick Arm option is off.
- A wrong code is now always refused, also when there is nothing to disarm, bypass or clear.
- A wrong code that you type has its own message and is no longer reported as a problem with the stored code.
- The "Too many wrong alarm codes" notice stays until you dismiss it and lists every time it happened.
- While the panel is in programming, Home Assistant says so instead of giving a wrong reason.
- Restart exit delay stays available after a Quick Exit.

**Alarms and troubles**

- **Clear alarms and tamper** now also clears an exit error, the tamper of the panel's own case, and the Reporting problem of a sensor that is back.
- A panel trouble, such as a low backup battery, no longer disappears after a disarm or a missed reply. Panel troubles now also show on the L7000.
- A panic button whose zone is silent on the panel no longer reports a failure.
- The Fire, Medical and Police zone sensors stay on until the alarm is cleared.
- The Programming mode sensor also works while the panel has another problem, such as a low backup battery.

**Zones**

- The Bypass switches no longer disappear while the panel is armed.
- Closed zones no longer show as open when Home Assistant connects during the panel's RF Sniffer Test.
- When one of the panel's tests ends (Walk, RF Sniffer or Go/No-Go), the zones are always read again, so a door that was opened or closed during the test no longer shows the wrong state afterward.
- The Chime sensor understands every chime sound, and a change of the panel's chime shows at once.

**Connection**

- Home Assistant reconnects to an L7000 after a lost connection, without a false notice that its keypad was removed.
- It keeps retrying after an unexpected error instead of giving up.
- Setup and zone updates no longer fail on panels with many zones or many sensor problems, when the panel refuses a reply as too large.
- The request to sign in to the panel again shows the panel's name instead of an error text.

**README**

- New sections and corrections from the tests on both panels, among them known firmware issues, the panel's test modes, silent alarms and sensor troubles, and new pictures of the options and the keypad notice.

## 0.1.2

Documentation only: the integration itself is unchanged from 0.1.1. Home Assistant still asks for a restart after the update; it only updates the version number shown.

- README: installation from the Marketplace catalog, now that Bobcat Holler is listed, with a button that opens it in your Home Assistant's Marketplace.
- README: the dark logo now also shows in the Marketplace when the device is in dark mode.

## 0.1.1

Documentation only: the integration itself is unchanged from 0.1.0.

- README: screenshots of setup, the options and Reconfigure dialogs, a zone, a key fob and the keypad notice.
- README: installation through Add from link until the integration is listed in the catalog.
- README: a note that the panels' Z-Wave and home automation features are out of scope.
- README: a note that updates are pushed by the panel over the local network, with no cloud delay.
- README: smaller wording fixes.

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
