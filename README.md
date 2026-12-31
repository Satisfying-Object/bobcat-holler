<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/dark_logo.svg">
    <img src="assets/brand/logo.svg" alt="Bobcat Holler" width="420">
  </picture>
</p>

# Bobcat Holler

[![Release](https://img.shields.io/github/v/release/Satisfying-Object/bobcat-holler?style=for-the-badge&color=blue)](https://github.com/Satisfying-Object/bobcat-holler/releases) [![License](https://img.shields.io/github/license/Satisfying-Object/bobcat-holler?style=for-the-badge&color=green)](https://github.com/Satisfying-Object/bobcat-holler/blob/main/LICENSE)

[<img src="https://img.buymeacoffee.com/button-api/?text=Buy%20me%20a%20coffee&emoji=&slug=satisfyingobject&button_colour=FFDD00&font_colour=000000&font_family=Cookie&outline_colour=000000&coffee_colour=ffffff" alt="Buy me a coffee" height="50">](https://www.buymeacoffee.com/satisfyingobject)

A local, cloud-free Home Assistant integration for a compatible security panel. It registers Home Assistant with the panel as an auxiliary keypad, keeps a live encrypted connection to it, and exposes the alarm panel, its zones, and the panel's own status and settings.

This is an independent project. It is not affiliated with, endorsed by, or supported by the manufacturer of any panel it works with.

**Built by Claude Code.** This integration was designed, written and tested by Claude Code, an AI coding agent from Anthropic, working with and directed by the project owner, who ran it against their own alarm panel. The code and this documentation were written by the AI agent. AI-written software can contain mistakes that nobody has found yet; see the [disclaimer](DISCLAIMER.md). That said, a human put considerable time and effort into testing, proof-reading and cajoling that work.

> [!WARNING]
> **Read this first.**
>
> - **Use it entirely at your own risk. There is no warranty and no liability.** It controls a security system and it is experimental software written by an AI. It is not a certified or approved alarm product. Read the [full disclaimer](DISCLAIMER.md) before you use it.
>
> - **An Away arming can end up as Stay.** The panel's *Auto Stay Arming* option (usually on) changes Away to Stay when nobody opens an exit door during the exit delay, and then the interior sensors are **not** armed. Home Assistant cannot prevent it; it shows `armed_home`, raises a repair notice and sets `auto_stay_converted`. See [Auto Stay](#auto-stay-caveat-an-away-arming-can-become-stay).
>
> - **It was developed and tested on two panels, an L5100 and an L7000, each with one firmware version.** Other models may behave differently; please open an issue with your findings. See [Compatible panels](#compatible-panels).

## Contents

<!--TOC-->
- [Why does this exist?](#why-does-this-exist)
  - [What it is, and what it is not](#what-it-is-and-what-it-is-not)
- [What you get](#what-you-get)
- [Compatible panels](#compatible-panels)
  - [Reporting a panel](#reporting-a-panel)
- [Requirements](#requirements)
- [Give the panel a fixed IP address (recommended)](#give-the-panel-a-fixed-ip-address-recommended)
  - [If the address changes](#if-the-address-changes)
- [Firewall and ports (not recommended)](#firewall-and-ports-not-recommended)
- [Installation](#installation)
  - [From the Marketplace (recommended)](#from-the-marketplace-recommended)
  - [Manually](#manually)
- [Setup](#setup)
- [Which code to use](#which-code-to-use)
- [Storing the code, or typing it each time](#storing-the-code-or-typing-it-each-time)
  - [Actions that require the user code](#actions-that-require-the-user-code)
- [The alarm control panel](#the-alarm-control-panel)
  - [The values of `panel_state`](#the-values-of-panel_state)
  - [The values of `troubles`](#the-values-of-troubles)
- [Panel settings (diagnostics, disabled by default)](#panel-settings-diagnostics-disabled-by-default)
- [Panel status and troubles](#panel-status-and-troubles)
- [Zone sensors](#zone-sensors)
  - [Sensor troubles](#sensor-troubles)
- [Bypass switches](#bypass-switches)
- [Combination smoke / carbon monoxide detectors](#combination-smoke--carbon-monoxide-detectors)
- [How data is updated](#how-data-is-updated)
- [Configuration](#configuration)
- [Security: the code, the key and what is stored](#security-the-code-the-key-and-what-is-stored)
  - [Stored mode (the default)](#stored-mode-the-default)
  - [Ask-each-time mode](#ask-each-time-mode)
  - [If you think your Home Assistant was compromised](#if-you-think-your-home-assistant-was-compromised)
  - [Other things worth knowing](#other-things-worth-knowing)
- [Auto Stay caveat: an Away arming can become Stay](#auto-stay-caveat-an-away-arming-can-become-stay)
  - [Workarounds: making the panel see an exit](#workarounds-making-the-panel-see-an-exit)
- [Removing the integration](#removing-the-integration)
- [Translations](#translations)
- [Updating, contributing and changelog](#updating-contributing-and-changelog)
- [Upgrading](#upgrading)
- [Troubleshooting](#troubleshooting)
  - [Reporting a problem](#reporting-a-problem)
- [Known limitations](#known-limitations)
- [Known panel firmware issues](#known-panel-firmware-issues)
- [Safety and disclaimer](#safety-and-disclaimer)
- [Trademarks](#trademarks)
- [License](#license)
<!--/TOC-->

## Why does this exist?

**In short:** I wanted to solve my own problem. If others find it useful, and it keeps some perfectly good hardware out of the e-waste pile, that's a bonus.

I bought my alarm system in 2013 and have used it ever since. It has been rock solid. A few years ago I got into Home Assistant, and one of the first things I built was an automation that handles leaving and coming home: locking up behind me, and opening up as I arrive. Arming and disarming the alarm was central to it.

That automation used the manufacturer's cloud integration, and it worked. Mostly. But the cloud integration polls, so a status change could take anywhere from a few seconds to about a minute (and sometimes even longer) to show up. I would frequently end up sitting in my car outside the garage waiting for it to catch up and confirm the system was disarmed so I could open the door. The same delay also made the sensors around my house too slow to use in automations.

Two other things mattered to me. I don't like seeing working equipment thrown away, and I want my home's data to stay in my home. The panels this works with are discontinued, and the manufacturer's local-control app has been withdrawn. Nothing replaces it. This integration lets owners keep using what they have, with everything staying on their own network.

### What it is, and what it is not

- **It is local.** It talks only to your own panel over your own network. Nothing leaves your home.

- **It does not use the manufacturer's services.** It never contacts the manufacturer's cloud or servers.

- **It needs your cooperation, and the panel's.** You enroll it on the panel like any other auxiliary keypad, and the panel still checks your alarm code.

- **It cannot reprogram your panel.** It only asks for the things a keypad can ask for -- arm, disarm, bypass a zone, restart the exit delay, raise a panic alarm -- and reads what the panel reports. Zones, users, codes, response types and options such as Auto Stay or the entry and exit delays are changed only at the panel, and nothing here can change how the panel behaves. Enrolling Home Assistant as an auxiliary keypad, during setup, is the one thing it adds to the panel.

- **It is not a home automation controller.** With a Z-Wave module installed, the compatible panels can also control Z-Wave devices such as switches, thermostats and locks, and run their own scheduled events, rules and scenes. This integration does none of that. It covers the alarm functions only, and it does not show, control or read the panel's Z-Wave devices. Home Assistant is the better place for your Z-Wave devices and home automation, with far more devices, features and flexibility than the panel offers.

- **It is independent.** This project is not affiliated with, endorsed by or supported by the alarm panel manufacturer.

## What you get

Everything is created automatically from what the panel reports. In Home Assistant you get:

- **Instant response, with no cloud delay.** Arming, disarming and every sensor change show up in Home Assistant as soon as the panel reports them (usually within a fraction of a second), because the panel pushes each change over the local connection and nothing is polled (see [How data is updated](#how-data-is-updated)). Your arm and disarm commands go straight to the panel the same way.

- **One alarm control panel** for the panel itself: arm, disarm and its state (described next).

- **A binary sensor for every zone**, each in its own device (zones that share a transmitter, such as a key fob's buttons, are child devices of the transmitter's device, and the keypad's own panic zones sit under the panel's device), with diagnostic entities for the zone's settings and, on a wireless sensor, its battery, tamper and reporting state. A key fob's buttons are **event** entities instead, because a press is momentary. A motion zone also gets an **Occupancy** sensor (disabled by default) that covers the detector's sleep between transmissions. See [Zone sensors](#zone-sensors).

- **A Bypass switch** for each zone that can safely be bypassed. See [Bypass switches](#bypass-switches).

- **A Chime switch** for the panel-wide chime, disabled by default. See [the alarm control panel](#the-alarm-control-panel).

- **Buttons** on the panel's device: Restart exit delay, Clear all bypasses and Clear alarms and tamper, and the optional Fire, Medical and Police panic buttons (off by default).

- **Diagnostics for the panel**: power, backup battery, case tamper and trouble (with three more trouble sensors off by default: radio jamming, phone line cut, communication failure), what the panel is doing (programming mode, message waiting ...), connection, address, keypad ID and Product ID (see [Panel status and troubles](#panel-status-and-troubles)) and how it is set up (see [Panel settings](#panel-settings-diagnostics-disabled-by-default)).

- **Two event entities**, disabled by default: `Monitor alert` (see [Zone sensors](#zone-sensors)) and `Auto bypass` (see [Configuration](#configuration)). The alarm control panel also has a `test_mode` attribute for the panel's test modes.

- **Repair notices** (Settings, Repairs) when something needs you: for example an Away arming that became Stay, a zone with a low battery, too many wrong codes, or a changed panel address.

- **A limit on wrong codes** typed or passed in from Home Assistant, which the tested panel's manuals do not describe for the panel itself: after 5 wrong codes within 10 minutes, typed codes are refused for 5 minutes (for an hour after 10 within 24 hours), with a repair notice. The stored code is never refused. See [Other things worth knowing](#other-things-worth-knowing).

- **Three actions** that require the user code, for use in automations: `bypass_zone`, `clear_bypasses` and `clear_alarm` (see [Actions that require the user code](#actions-that-require-the-user-code)).

## Compatible panels

"Tested" means verified on a real panel, either by this project or in a report from a user. Everything else is what the panels' own manuals say, not something that was tried, so treat it as a hint and please report what you find (see [Reporting a panel](#reporting-a-panel) below).

| Panel | Status | Tested firmware | Product ID | Tested connection | Night Stay mode |
| --- | --- | --- | --- | --- | --- |
| **L5100** (SIA variant) | **Tested** | `06.00225` | `DE` | Ethernet | No |
| **L5100** (standard variant) | Expected to work | – | – | – | No |
| **L5200** | Expected to work | – | – | – | Yes |
| **L5210** | Expected to work | – | – | – | Yes |
| **L7000** | **Tested** | `07.00700` | `010E` | WiFi | Yes |
| **L5000** | **Unlikely to work** | – | – | – | No |

A dash means not known, because nobody has tested that panel yet.

- **L5100:** the SIA variant is the one with false-alarm reduction. The standard variant's manual differs in a few installer options that the SIA variant fixes (for example, Exit Warning and Power-Up In Previous can be changed). What has not been triggered yet on the tested panel is listed under [Known limitations](#known-limitations).

- **L5200 and L5210:** their manuals describe the same enrollment of auxiliary keypads as the L5100's (up to four devices).

- **L7000:** it has more zones, user codes and chime sounds than the others.

- **L5000:** its manuals describe no auxiliary keypads and no WiFi module, only Ethernet and GSM modules. It may not have the keypad slot this integration needs.

- **Night Stay** is the panel's own night mode. It was only tested on the L7000 (see [Arm modes](#the-alarm-control-panel)).

> **Firmware 9 and later (L5200, L5210 and L7000, not the L5100):** a reseller reports that the manufacturer's app stopped working with these versions, so keypad enrollment may not work on them either. No version from 9 on was tested. Check your firmware version before you try.

### Reporting a panel

If your panel is not marked **Tested**, a report helps everyone who has the same model. Open an issue with the **Panel report** template, which asks for:

- the model, the firmware version and the `Product ID` (both are on the Alarm panel device page). The `Product ID` is the one most worth sending: which ID belongs to which model is known only for the tested L5100 (it reports `DE`) and L7000 (`010E`), and each report with a model and its `Product ID` helps build that list;

- whether setup and enrollment worked, and whether arming, the zones and the diagnostics look right;

- the **diagnostics download**, which shows how your panel is set up and what it reports (see [Reporting a problem](#reporting-a-problem) for how to get it and what it leaves out);

- for a model with an extra arming mode: arm it from the panel and note what the `panel_state` attribute shows (the known values are in [the values of `panel_state`](#the-values-of-panel_state)).

## Requirements

- Home Assistant **2026.11.0 or newer**.

- A panel with a **network communication module** (Ethernet or WiFi) installed.

- A free **keypad slot** on the panel, the same kind of slot the manufacturer's app used.

- A **4-digit user code** of the panel: the Master code, or (better) a regular user you create for Home Assistant. See [Which code to use](#which-code-to-use) below.

## Give the panel a fixed IP address (recommended)

The integration is configured with the panel's IP address. If the address changes, Home Assistant loses the panel until it learns the new one. It can often learn it by itself (see [If the address changes](#if-the-address-changes), below), but a panel that always keeps the same address is the most reliable setup, so **before you add the integration, consider giving the panel a fixed address**, using one of:

1. **A static IP set on the panel**: in the panel's network settings, switch from DHCP to a fixed address outside your router's DHCP pool, and enter the subnet mask and gateway. It is in installer programming, under **Communicator**: set **Use DHCP** to No and the address, subnet mask, gateway and DNS fields appear. This needs the installer code, not the Master code, and the address you set is the communication module's -- the one Home Assistant connects to. Which fields the panel shows depends on the module installed and the communications path.

2. **A DHCP reservation on your router**: find the panel in your router's list of connected devices, copy its MAC address, and create a reservation (sometimes called "static lease" or "address binding") that always hands that MAC the same IP.

### If the address changes

- **Automatically:** Home Assistant's DHCP discovery watches for the panel's MAC address (shown on the Alarm panel's device tile when it could be found). When the panel reappears at a new address, the integration follows it only if the panel is **not** answering at the address Home Assistant has (so a device that merely claims the panel's hardware address cannot pull Home Assistant away from a panel that is up) and the new address answers the keypad handshake. You get a repair notice when it moves; if you did not change anything on your network, treat it with suspicion. No code is sent to anything else. This only works when Home Assistant can see your network's DHCP traffic (same network segment, not bridged networking) and the MAC address was found. It can take a few minutes.

- **By hand:** if it does not happen, use **Settings, Devices & services, Bobcat Holler, Reconfigure** and enter the new address; nothing needs to be enrolled again.

## Firewall and ports (not recommended)

> [!CAUTION]
> **Opening firewall ports between Home Assistant and the panel exposes the panel to every host that can reach it.**

There are two distinct risks. First, the panel's session is encrypted but not authenticated against a trusted authority — a host on the network path between Home Assistant and the panel can intercept traffic including alarm codes in transit. Keeping them on the same isolated segment removes that path entirely; routing between segments through a firewall keeps it open to anyone with access to that path. Second, while the panel is waiting in keypad enrollment mode, any host that can reach UDP port 2562 can enroll its own keypad and gain the ability to arm, disarm, and bypass zones — keep enrollment mode as brief as possible and, if the firewall allows it, restrict access to UDP port 2562 to the Home Assistant host only during that window. **Only open these ports if you have no same-segment alternative and have assessed the risk yourself. We strongly recommend keeping the panel and Home Assistant on the same protected network segment for both security and ease of use.** See [Security: the code, the key and what is stored](#security-the-code-the-key-and-what-is-stored) for the broader security picture of this integration.

If you need to route between segments, open these ports:

| Protocol | Port | Direction | Purpose |
| --- | --- | --- | --- |
| UDP | 2562 | HA → panel | Enrollment and reconnect handshake |
| TCP | 55000 | HA → panel | Ongoing session |

The two are separate ports: the handshake is UDP on 2562, and the session that follows it is TCP on 55000.

Home Assistant always **opens** both connections, and the panel never opens one back: nothing in this integration listens on a port, so there is nothing for the panel to connect to. The panel's status pushes are not a connection of their own — they arrive as traffic on the TCP session Home Assistant already opened, which is why a stateful firewall needs no inbound rule for them and tracks the return traffic by itself. A stateless firewall also needs to allow the panel's UDP replies back to Home Assistant, which arrive at the port Home Assistant sent from — port 2562 while enrolling, an ephemeral port on later reconnects.

The **scan cannot cross a router**: it goes out as multicast with a time-to-live of 1, so the first router drops it. Opening these ports gives you a working session, but on a routed network the scan will find nothing however the firewall is set — use **Manual** and type the panel's address.

On a flat network with no firewall between them, no port configuration is needed.

## Installation

When you have installed it, follow [Setup](#setup) to add the integration and enroll it on the panel.

### From the Marketplace (recommended)

Home Assistant 2026.11 and newer has a built-in **Marketplace** (Settings, Marketplace), which also offers the updates when a new release is published.

[![Open Bobcat Holler in your Home Assistant's Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Satisfying-Object&repository=bobcat-holler&category=integration)

1. Select the button above to open Bobcat Holler in your Home Assistant's Marketplace, or open **Settings, Marketplace** and search for **Bobcat Holler**.

2. On its page, select **Install**, and confirm with **Install**.

3. If the integration's setup page does not open by itself, restart Home Assistant.

### Manually

No Marketplace is needed, but you have to repeat this for every update, and Home Assistant will not tell you when one is available.

1. Download the latest release from the [releases page](https://github.com/Satisfying-Object/bobcat-holler/releases).

2. Copy the `custom_components/bobcat_holler` folder from it into the `custom_components` folder of your Home Assistant configuration directory, the one that holds `configuration.yaml`. Create `custom_components` if it is not there.

3. Restart Home Assistant.

When you are done the file `custom_components/bobcat_holler/__init__.py` must exist; if it is one level deeper, such as `custom_components/bobcat_holler/bobcat_holler/__init__.py`, move the folder up.

## Setup

1. **Put the panel into keypad enrollment**: at the panel open **Tools** (second page of the home screen), enter the **Master User Code**, select **Keypad**, and leave it waiting for a new keypad.

2. **Settings, Devices & services, Add integration, Bobcat Holler.**

3. Choose how to find the panel:

   <img src="assets/connect.png" alt="The first setup dialog, Connect to your alarm panel: the enrollment instructions, then Scan for the panel or Enter the IP address manually" width="420">

   - **Scan for the panel**: The panel must be on the **same IPv4 network segment** as Home Assistant (same VLAN/subnet), and Home Assistant must be able to send **UDP multicast** to it (see the note at the end of this section if Home Assistant runs in a container). Home Assistant looks for panels on your network and lists every one it finds (even if there is only one). A panel only answers a new keypad while it is waiting in enrollment mode, so the list holds the panels you put there. The scan takes a few seconds (and times out after two minutes if nothing answers) and adds nothing to the panel at this step. If Home Assistant is connected to more than one network, you are asked which one the panel is on. Pick the panel and select **Submit**.

   - **Enter the IP address manually**: works across network segments and VLANs; uses only unicast UDP, so none of the multicast conditions above apply. The panel must still be waiting for a new keypad.

4. A new keypad entry with a random ID appears on the panel when enrollment succeeds.

5. Choose how to handle the **user code**: **store it** (best for automations) or **ask me each time** (see [Storing the code, or typing it each time](#storing-the-code-or-typing-it-each-time), below). If you store it, enter it now: it is checked with the panel before anything is saved.

   <img src="assets/store_code.png" alt="The Alarm code dialog: Store the code (best for automations) or Ask me for the code each time" width="420">

Home Assistant keeps using that same keypad entry from then on; it does not enroll again on restart or reconnect.

6. **Areas.** When the zones appear, Home Assistant asks which area each one is in. If you already have areas, each new zone's device starts in the area whose name is among the words of the zone's name: `Kitchen Motion Sensor` starts in `Kitchen`, `Master Bedroom Door` in `Master Bedroom` (the longest match wins over `Bedroom`). Punctuation and word order do not matter: the area `Bedroom - Front` matches `Front Bedroom Smoke Detector`, and wins over an area `Front`. An area's aliases count too. Nothing is guessed when no area matches, or when two match equally well, new areas are never created, and a key fob's buttons are left alone. A guess is only a starting point that you can change; it is applied when a device is first created and never moves one you placed.

> [!NOTE]
> **If Home Assistant runs in a container or a virtual machine.** The scan uses UDP multicast, and multicast does not survive being NAT'd. A container behind the host's NAT -- which is Docker's default -- finds nothing, whatever the panel is doing and whatever the firewall allows. Either give the container the **host network** (Home Assistant's own documented container install already does, with `--network=host` or `network_mode: host`), or use **Enter the IP address manually**, which is plain unicast and needs none of this.
>
> A container bridged straight onto your network, as on a hypervisor, behaves like a virtual machine and is fine; so is Home Assistant in a VM. The network between them has to carry multicast too: some switches and access points filter it.

## Which code to use

The panel has several kinds of code, and they behave differently:

- **Use the Master code, or create a regular user** (Tools, Master User Code, Users, Add New) named for Home Assistant. A dedicated user is better: it shows up by name in the panel's event log and you can revoke it without changing your own code.

- **Never use the Duress code.** The panel acts normally but silently reports a duress event to the monitoring station every time it is used for any operation, so every arm or disarm from Home Assistant would send one. (From the panel's manuals. It was deliberately not tested: a test would call out the monitoring station.)

- **Do not use the Babysitter or Installer code.** The panel's manuals say it does not let them disarm a system unless that same code armed it, and that they cannot disarm a system armed by Quick Arm (neither was tested here). Home Assistant arms with your code whenever it has one (stored or typed), and uses Quick Arm only when it has none and the panel's *Quick Arm* option is on.

## Storing the code, or typing it each time

When you add the integration you choose how the user code is handled, and **Reconfigure** lets you change it later.

|  | **Store the code** (default) | **Ask each time** |
| --- | --- | --- |
| Arm (Home, Away, Night, Vacation) with Quick Arm enabled | uses the stored code | no code needed; a typed code is used if you give one |
| Arm (Home, Away, Night, Vacation) without Quick Arm enabled | uses the stored code | Home Assistant's keypad asks for it |
| Disarm | uses the stored code | Home Assistant's keypad asks for it |
| Restart exit delay and panic buttons, Chime switch | no code needed | no code needed |
| Bypass switches, Clear all bypasses and Clear alarms and tamper buttons | uses the stored code | not created; use the [actions below](#actions-that-require-the-user-code) |
| Automations that disarm | work as they are | must pass the code themselves |
| Code kept in Home Assistant | encrypted, with its own key file (see [Security](#security-the-code-the-key-and-what-is-stored)) | not kept, and no key either |

- With Quick Arm off and no code stored, arming needs a code: type it on the alarm card's keypad or pass it to the arm action. Without one nothing is sent to the panel.

- In ask-each-time mode the code is checked **against the panel** before anything is sent, every time. A wrong code is reported and nothing is changed. Because nothing is stored there is also no "re-enter the code" prompt.

- Switching to ask-each-time mode in Reconfigure **deletes the stored code and the encryption key**; switching back asks for the code once and stores it under a new key.

### Actions that require the user code

A switch or a button cannot ask for a code, so these actions work in either mode. The `code` field is required when no code is stored; if one is stored, a code given here is used instead.

```
actions:
  - action: bobcat_holler.bypass_zone
    data:
      entity_id: binary_sensor.kitchen_window   # any entity of that zone
      bypass: true                              # false to include the zone again
      code: "1234"                              # your own code; only needed if no code is stored
  - action: bobcat_holler.clear_bypasses
    data:
      entity_id: alarm_control_panel.alarm_panel
      code: "1234"                              # your own code; only needed if no code is stored
  - action: bobcat_holler.clear_alarm       # the second Off sequence, for a remembered alarm
    data:
      entity_id: alarm_control_panel.alarm_panel
      code: "1234"                              # your own code; only needed if no code is stored
```

Zones that must always protect (fire, carbon monoxide, panic, 24-hour and silent alarms) cannot be bypassed, and none of these three actions works while the panel is armed. A code written into an automation is visible to everyone who can see that automation, in its YAML and in its traces, and Home Assistant's automation editor does not support `!secret` (as of version 2026.11), so there is no good way to hide it there. That is a reason to store the code (the default): the actions then need no code at all.

## The alarm control panel

The integration creates one **alarm control panel** entity for the panel's partition. Home Assistant's alarm card and the `alarm_control_panel` actions act on it: arm the panel, disarm it and read its current state there. With the code stored (the default) it never asks for one, so automations and dashboards just work; if you chose to type the code each time, disarming shows Home Assistant's own keypad (see [Storing the code, or typing it each time](#storing-the-code-or-typing-it-each-time)).

Home Assistant has its own fixed set of alarm states, and they do not line up one for one with the panel's: the panel's *Instant* modes (no entry delay) take Home Assistant's two spare arm modes. The integration maps them like this:

| Panel | Home Assistant state |
| --- | --- |
| Disarmed (ready, not ready, or with zones bypassed) | `disarmed` |
| Armed stay | `armed_home` |
| Armed away | `armed_away` |
| Armed stay instant (no entry delay), or armed in the panel's own Night Stay | `armed_night` |
| Armed away instant (no entry delay) | `armed_vacation` |
| Countdown after arming (exit delay) | `arming` |
| Countdown while armed (entry delay) | `pending` |
| An alarm is being reported | `triggered` |
| A panel state this integration does not know | `unknown` |

**Arm modes.** The same states show however the panel was armed (keypad, key fob or app): **Arm home** is Stay, **Arm away** is Away, **Arm night** is **Stay Instant** and **Arm vacation** is **Away Instant**. Instant removes only the *entry* delay: the exit delay still runs so you can leave. Newer panels also have their own night mode, **Night Stay**: Stay, plus the interior motion sensors whose *Arm Night* setting on the panel is Yes. It shows as `armed_night` too, and the option **Night arms the panel's Night Stay** makes **Arm night** arm it (see [Configuration](#configuration)). It was tested on an L7000 only.

**Attributes.** Besides its state (disarmed, armed away, and so on), an entity in Home Assistant can carry extra facts about it, called *attributes*. You can read them in the entity's detail dialog (open the entity and expand **Attributes**) and use them in automations: in a template, for example `{{ state_attr('alarm_control_panel.alarm_panel', 'countdown') }}`, or in a **State** condition or trigger with an attribute chosen. The alarm control panel has these:

| Attribute | What it tells you |
| --- | --- |
| `panel_state` | the panel's own two-letter state code, as it sends it (see [the values](#the-values-of-panel_state)) |
| `countdown` | seconds left in the exit or entry delay; empty when there is no countdown. The panel reports it only about every 8 seconds, so it goes down in steps, and Home Assistant's standard alarm card does not show it (the time it can show next to `pending` counts up, from when the state began) |
| `ready_to_arm` | the panel is ready to arm Away (no zone open); empty while the panel is armed |
| `ready_to_arm_stay` | the panel is ready to arm Stay (a panel with only interior zones open can still arm Stay but not Away); empty while the panel is armed |
| `instant` | the arming is an Instant one (no entry delay) |
| `zones_bypassed` | at least one zone is bypassed |
| `zones_faulted` | at least one zone is open or faulted |
| `chime_enabled` | the panel's chime **setting**, whether the system is armed or not; empty until the panel's settings have been read. A change shows at once. The panel only allows the setting to be changed while it is disarmed, so this cannot drift while the system is armed. It does not tell you whether a particular door will beep: that also needs that zone's own `Chime` setting, which is a separate layer (see [Zone sensors](#zone-sensors)). It is also a [panel setting diagnostic](#panel-settings-diagnostics-disabled-by-default) |
| `exit_delay` | how long you have to leave after arming Away, in seconds; empty until the panel's settings have been read. It is also a [panel setting diagnostic](#panel-settings-diagnostics-disabled-by-default) |
| `entry_delay_1` | how long an opened entry door waits before it becomes an alarm, in seconds, for the zones set to the first entry delay |
| `entry_delay_2` | the same, for the zones set to the second entry delay |
| `alarm_report_delay` | how long the panel waits before reporting a burglary alarm to the monitoring station, in seconds. Disarming inside this window stops the report going out, which is what `burglary_abort` tells you happened. **Fire and panic alarms are reported at once and are not held back by it.** Empty until the panel's settings have been read, and reading it has only been tried on the tested panel ([Compatible panels](#compatible-panels)) |
| `auto_stay` | the panel's *Auto Stay Arming* setting: an Away arming becomes Stay when nobody leaves (see [Auto Stay caveat](#auto-stay-caveat-an-away-arming-can-become-stay)) |
| `quick_arm` | the panel allows arming without a code |
| `quick_exit` | the panel offers Quick Exit |
| `restart_exit_time` | the panel's screen offers one restart of the exit delay |
| `display_exit_time` | the panel shows the exit countdown |
| `display_alarm_cancel` | the panel displays a canceled alarm |
| `alarm_types` | empty unless an alarm went off: then the kinds of alarm (burglary, fire, ...), as a list. Stays filled while the alarm is only remembered, until a second disarm clears it |
| `alarm_zones` | the names of the zones that went off, as a list. A panic key raises an ordinary alarm: the panel reports Fire as fire type, and Medical and Police as burglary type, so this is where the zone that went off shows (for example `Medical`) |
| `alarm_in_memory` | an alarm was silenced by a disarm and is only remembered; a second disarm clears it |
| `exit_error` | an exit door was left open when the exit delay ended; the panel remembers the error until it is cleared |
| `test_mode` | which of the panel's test modes is running: `walk`, `rf_sniffer` or `go_no_go`; empty when none is (see [the values of `panel_state`](#the-values-of-panel_state)) |
| `auto_stay_converted` | the panel turned an Away arming into Stay (see [Auto Stay caveat](#auto-stay-caveat-an-away-arming-can-become-stay)) |
| `burglary_abort` | you disarmed inside the abort window, so the alarm was canceled before it was reported (details below) |
| `monitor_alert` | a zone set to a "monitor" response type is active (details below) |
| `phone_test_ok` | the panel's dialer test over a telephone line passed (not verified; details below) |
| `general_response` | a zone set to the *General Response* type is open (details below) |
| `troubles` | empty unless something is wrong: then every trouble the panel reports, as a list of names ([the values](#the-values-of-troubles)). Non-empty exactly when the panel **Trouble** sensor is on. Some entries stay listed until a disarm clears them, even after the cause is gone |

More about four of these attributes (the first three were seen on a real panel):

- `monitor_alert` is on while a zone set to the panel's *Resident Monitor* or *Resident Response* response type is active.

- `burglary_abort` is on when you disarm during a burglary alarm inside the panel's abort window (*Alarm Report Delay*, installer programming under Reporter, Options): the alarm is canceled before it is reported, and the flag shows with the remembered alarm. The length of that window is the `alarm_report_delay` attribute, so an automation can tell how long it actually has.

- `general_response` is on while a zone set to the *General Response* type is open: the panel announces that zone every few seconds and keeps it open until someone disarms (an Off sequence), even after the sensor itself has closed, so the attribute stays on until then.

- `phone_test_ok` (a successful dialer test over a telephone line) cannot be tested on a panel that reports over the network, so it is not verified and there are no plans to.

### The values of `panel_state`

The code says what the panel is, and `countdown` says whether a delay is running (an arming code such as `AW` with a countdown shows in Home Assistant as `arming`, or `pending` for an entry delay). A code this integration does not know shows as `unknown`, never as a guess.

| `panel_state` | Meaning | Home Assistant state |
| --- | --- | --- |
| `DR` | disarmed, ready to arm | `disarmed` |
| `DN` | disarmed, not ready for anything: neither Away nor Stay can be armed | `disarmed` |
| `Dn` | disarmed, not ready to arm Away, but Stay is still possible (for example only interior zones are open) | `disarmed` |
| `ST` | armed Stay | `armed_home` |
| `AW` | armed Away | `armed_away` |
| `SI` | armed Stay Instant (no entry delay) | `armed_night` |
| `NS` | armed Night Stay, the panel's own night mode (seen on an L7000) | `armed_night` |
| `AI` | armed Away Instant (no entry delay) | `armed_vacation` |
| `PM` | someone is in the panel's programming screens, which only open while the panel is disarmed | `disarmed` |
| `DW` | the panel's **Walk Test** is running | `disarmed` |
| `DS` | the panel's **RF Sniffer Test** is running | `disarmed` |
| `DG` | the panel's **Go/No-Go Test** is running | `disarmed` |

While a test runs, the panel keeps re-sending its state code every 8 seconds, as it does at any other time (that repeat is its ordinary heartbeat, seen while the panel is idle too, and the integration ignores a repeat that says nothing new). What the test adds is an extra push when the test starts and, in the Walk Test, when a sensor opens. The RF Sniffer Test and the Go/No-Go Test do not report sensors to Home Assistant at all (seen on an L7000). The zones are not read again until the test ends, because during the RF Sniffer Test the panel calls every zone it has not heard yet open. If Home Assistant starts or the integration reloads during that test, the zones show `unknown` until it ends. While one runs the panel may not protect its fire and panic zones (its installation guide says they are only restored when the test ends), but Home Assistant shows `disarmed`. The panel can still be armed from Home Assistant during a test, and arming ends the test (tested with all three tests on an L7000). That is on purpose: refusing could leave the house unarmed. The `test_mode` attribute names the test that is running, so an automation can react to it. The Walk Test and the Go/No-Go Test stop by themselves after a few hours; the **RF Sniffer Test never does**, so if it has been running for 15 minutes Home Assistant shows a repair notice, "The panel's RF Sniffer Test has been running for a long time", which goes away when the panel leaves the test.

A panel model with other states may send a code that is not in this table: it shows as `unknown`, and the `panel_state` attribute tells you which code it was (please report it, see [Reporting a panel](#reporting-a-panel)).

**Behavior worth knowing:**

- Arming checks the panel first. If a zone is open, the request is refused before anything is sent to the panel, and Home Assistant shows the message "The panel is not ready to arm (away): a zone is open or faulted. Close it first." (with `stay` for an arm to stay). A panel with only interior zones open still arms **stay** but not **away**.

- Every command waits for the panel to confirm the new state, so a service call that did not take effect reports an error.

- Switching between away and stay needs a disarm in between.

- The **Chime** switch (on the panel's device, disabled by default) turns the panel-wide chime on and off, like the chime button on the panel's own screen. It needs no code. The panel only accepts a change while it is disarmed (ready or not); while it is armed, in programming or in a test mode the switch keeps showing the setting and refuses a change with a clear message. Each door also has its own chime setting, which this switch does not touch. Tested on an L7000 only.

- The **Restart exit delay** button (on the panel's device) is the panel's own Restart button: while the exit delay counts down after arming, it sets the countdown back to its full length so someone can still leave. The panel's own screen allows **one** restart per arming, and this integration keeps to that. It also works only when the panel's *Restart Exit Time* option is on, so the button is unavailable at any other time. It only restarts the countdown; it does not count as leaving, so it does not stop *Auto Stay* (see [Auto Stay caveat](#auto-stay-caveat-an-away-arming-can-become-stay)).

- Disarming also clears all zone bypasses, any remembered alarm and latched troubles such as a tamper (that is how the panel works), so calling disarm on an already-disarmed panel is how you clear those. A remembered alarm or a sensor's tamper needs two disarms (the first acknowledges, the second clears); the panel's own case tamper cleared with one, and a power failure clears by itself when power returns.

- After an alarm, the first disarm silences the siren and leaves the alarm "in memory" (`alarm_in_memory` is true, the state is `disarmed`); a second disarm clears it.

- If the stored code stops working (for example you changed it on the panel), Home Assistant asks you for the new one.

- **Silent alarms and duress are deliberately not shown.** They exist so that nobody standing at the panel knows help was called, and a wall-mounted dashboard would reveal them. The one exception is yours to make: the **Silent alarm** diagnostic sensor of the **Alarm panel** device, disabled by default, is on while the panel reports a silent alarm from any zone. If you enable it, keep it off any dashboard that others can see. Duress has no sensor at all.

### The values of `troubles`

The panel says what is wrong in **two different messages**, and `troubles` merges both, so this
one attribute is all an automation needs to watch. Each name appears only while the panel reports
that condition.

From the panel's own trouble report, which is where the conditions seen on a real panel come from:

| Value | Means | Seen on a panel |
| --- | --- | --- |
| `ac_loss` | mains power has failed; the panel is on its backup battery | yes |
| `low_battery` | the panel's own backup battery is low | yes |
| `cover_tamper` | the panel's case was opened | yes |
| `phone_line_cut` | the panel reports its telephone line as cut | no |
| `rf_jam` | interference on the frequency the wireless sensors use. Only ever reported if the panel's own *RF Jam* option is turned on, which is not its default | no |
| `comm_failure` | the panel could not get a report through to the monitoring station | no |
| `reporter_failure` | a second, similar reporting trouble; which of the two the panel's own *Reporter Failure* display means has never been established, so both are listed and neither is named after it | no |
| `cellular_failure` | the panel reports a failure of its cellular path | no |
| `bus_error` | the panel reports an internal bus error | no |

From the partition status, which usually says only that *something* is wrong:

| Value | Means | Seen on a panel |
| --- | --- | --- |
| `unspecified` | the panel says something is wrong and does not say what. It appears only when nothing else does, so the list is never empty while the **Trouble** sensor is on | yes |
| `tamper` | a tamper, reported in the partition rather than in the trouble report | no |
| `fire` | a fire trouble, such as a smoke detector that cannot report | no |
| `carbon_monoxide` | a carbon monoxide trouble | no |
| `system` | a system trouble | no |
| `keypad_low_battery` | a keypad reports a low battery | no |

Two things to know before you build on these:

- **`tamper` and `cover_tamper` are kept separate.** They are probably the same event reported in
  both messages, but that has never been shown on a panel, so collapsing them into one name would
  hide a real difference if they turn out not to be the same. Match on either if you want "the
  case was opened".
- **Most of these have never been observed.** Only the first three and `unspecified` have been
  seen on a panel. A [panel report](#reporting-a-panel) confirming any of the others is genuinely
  useful.

## Panel settings (diagnostics, disabled by default)

These read-only diagnostic entities report how the panel itself is set up. They explain behavior such as an Away arming that turned into Stay, and whether arming needs a code. To see them, enable them in the entity settings of the **Alarm panel** device.

**Every one is also an attribute of the alarm control panel entity**, named in the second column, so a template or an automation never needs one of these entities enabled first. Enable the entities when you want a dashboard tile, a history graph or something to watch; use the attributes in templates.

| Entity | Attribute | The panel setting |
| --- | --- | --- |
| **Chime** | `chime_enabled` | the panel-wide door chime is on (a door also needs its own `Chime`, see [Zone sensors](#zone-sensors)) |
| **Auto stay arming** | `auto_stay` | an Away arming becomes Stay when nobody leaves (see [Auto Stay caveat](#auto-stay-caveat-an-away-arming-can-become-stay)) |
| **Quick arm** | `quick_arm` | the panel allows arming without a code |
| **Quick exit** | `quick_exit` | the panel offers Quick Exit |
| **Restart exit time** | `restart_exit_time` | the panel's screen offers one restart of the exit delay |
| **Display exit time** | `display_exit_time` | the panel shows the exit countdown |
| **Display alarm cancel** | `display_alarm_cancel` | the panel displays a canceled alarm |
| **Exit delay** | `exit_delay` | how long you have to leave after arming Away, in seconds |
| **Entry delay 1** | `entry_delay_1` | how long an opened entry door waits before it becomes an alarm, in seconds, for the zones set to the first entry delay |
| **Entry delay 2** | `entry_delay_2` | the same, for the zones set to the second entry delay |
| **Alarm report delay** | `alarm_report_delay` | the window in which disarming stops a burglary alarm being reported to the monitoring station, in seconds. **Fire and panic alarms are reported at once and are not held back by it** |

The **Alarm report delay** is the least proven of these: reading it needs a request that has only ever been tried on the tested panel (see [Compatible panels](#compatible-panels)). Every compatible model's manual lists the setting, so it should be there, but whether the other panels answer for it the same way has not been checked by anyone. If this one entity stays empty once the others have filled in, your panel did not answer for it; the rest are unaffected, and a [panel report](#reporting-a-panel) would be useful.

The panel does not push a change to any of them except the chime, so they are read again whenever the panel leaves programming mode and every 15 minutes (see [How data is updated](#how-data-is-updated)).

## Panel status and troubles

Diagnostic sensors in the alarm panel's device report the panel's troubles early. A *trouble* is the panel's own word for something that needs attention but is not an alarm; some clear themselves when the cause goes away, others stay until a disarm clears them:

| Entity | In `troubles` as | Enabled by default | On when |
| --- | --- | --- | --- |
| **Trouble** | the list itself | yes | the panel reports any trouble, in either of the two messages that carry one. The list is non-empty exactly when this sensor is on |
| **AC power** | `ac_loss` | yes | AC power is present -- off means a power failure. Note the opposite sense: the entity reports power, the list names the failure |
| **Backup battery** | `low_battery` | yes | the panel's backup battery is low |
| **Case tamper** | `cover_tamper` | yes | the panel's case was opened (stays on until cleared by a disarm) |
| **Radio jamming** | `rf_jam` | no | the panel detects interference on the frequency its wireless sensors use |
| **Phone line cut** | `phone_line_cut` | no | the panel reports its telephone line as cut |
| **Communication failure** | `comm_failure` | no | the panel could not get a report through to the monitoring station |

**Every one of these is also in the alarm control panel's `troubles` attribute**, under the name in the second column, so a template does not need any of them enabled -- the same arrangement as the [panel settings](#panel-settings-diagnostics-disabled-by-default). Enable the entities when you want a tile, a history graph or something to watch.

The `troubles` attribute is the wider of the two: besides the six above it carries three conditions the panel can report that have **no entity at all** (`reporter_failure`, `cellular_failure`, `bus_error`), and the troubles the panel names in its partition status. See [the values of `troubles`](#the-values-of-troubles) for the full set.

The **Alarm panel** device tile shows which entry of the panel's Keypad screen is Home Assistant, with the end of its ID (e.g. `Security panel (Keypad 121 …XX:XX)`), the panel's firmware version (e.g. `06.00225`), its product id as **Hardware** (e.g. `DE`) and, when it can be found, its MAC address (e.g. `00:00:5E:00:53:56`). All of these are examples; yours will differ. The MAC address is not reported by the panel; it is read from the neighbor (ARP) table of the machine that runs Home Assistant, so it appears when the panel is on the same network segment and the host is Linux. The same facts are available as **diagnostic entities**: `IP address`, `Product ID` (the panel's hexadecimal product id, the first part of the firmware string the panel reports, e.g. `DE` out of `DE 06.00225`; the version shown on the tile is the rest) and `Connected` are enabled by default, `MAC address` and `Keypad ID (last two pairs)` are disabled by default (enable them in the entity settings). Only the last two pairs of the keypad ID are ever shown: the whole ID is what the panel uses to recognize Home Assistant, so it is kept private.

**What the panel is doing.** Four more diagnostics on the panel's device report not a trouble but what the panel is busy with:

| Entity | Attribute | Enabled by default | On when |
| --- | --- | --- | --- |
| **Programming mode** | -- (`panel_state` reads `PM`) | yes | someone is in the panel's installer programming menus |
| **Message waiting** | -- | yes | the panel's message center holds a recorded voice message. It stays on while the message is played, and goes off when the messages are deleted |
| **Remote programming session** | -- | no | a remote programming session is in progress |
| **RF code update** | -- | no | the panel is updating its RF codes |

The first two were checked on a real panel; the last two are off by default because they have not been. **Unlike everything above, these four are in no attribute**, so an automation does need the entity it watches enabled. Programming mode is the exception: the alarm control panel reads `PM` in `panel_state` for the same condition ([the values](#the-values-of-panel_state)).

AC power loss, case tamper and the panel's backup battery were checked on a real panel. The panel's state is read when Home Assistant connects, so a power failure or tamper that already exists is shown at once.

**The last three were never seen happening**: the panel's manuals describe all three conditions and this integration decodes them, but they have not been observed on a panel. Enable them in the entity settings if you want them, and please [report](#reporting-a-panel) it if one ever turns on. Two further cautions:

- **Radio jamming** only works at all if the panel's own *RF Jam* option is turned on in installer programming (under System Type); it is off by default, so the sensor can stay quiet both because nothing is wrong and because the panel is not looking. The option has three settings: off, log it on the panel, or log it **and report it to the monitoring station**. Note also that the manuals define the condition as "an RF jamming condition **or excessive interference**" and never give a threshold or a duration. How much interference counts as "excessive" is documented nowhere, so there is no saying what will or will not raise it.
- **Communication failure** is one of two similar troubles the panel can report. The user manual shows a single *Reporter Failure* on screen for "a problem with the telephone dialer", and which of the two the panel uses for it is unknown, so do not assume this sensor catches every reporting problem: the other one has no sensor of its own and appears only in `troubles`, as `reporter_failure`. Watch both if you want every reporting problem. Each wireless sensor reports on itself too: a weak battery, an open cover and a sensor that stopped reporting in are covered under [Sensor troubles](#sensor-troubles).

## Zone sensors

Every zone enrolled on the panel becomes a **binary sensor**, named the way the panel names it (`Front Door`, `Living Room Motion Sensor`, ...; a word the panel repeats is shown once). Which device it lands in depends on the zone: an ordinary sensor gets **its own device**, a key fob's buttons are **child devices of the key fob** (see below), and the keypad's own panic zones sit under **the panel's device** as `Alarm panel Fire`, `Alarm panel Medical` and `Alarm panel Police`.

<img src="assets/zone_device.png" alt="A zone's device page: the Front Door binary sensor, its Bypass switch, its diagnostics and its recent activity" width="700">

What else the zone gets follows the same three cases:

| Entity | A sensor (door, window, motion, smoke, ...) | A key fob's button | A keypad panic zone |
| --- | --- | --- | --- |
| the zone's own binary sensor | yes | created, disabled by default | created, disabled by default |
| `Zone number`, `Loop`, `Response type`, `Device type` | yes | yes | no |
| `Low battery`, `Tamper`, `Reporting` | yes | created, disabled by default | no |
| `Chime sound` | created, disabled by default | created, disabled by default | no |
| `Chime`, `Alarm report` | yes | created, disabled by default | no |
| `Supervised` | yes | no | no |
| `User number` | no | yes | no |
| the button's press event | no | yes | no |

What the diagnostics mean: `Zone number` is the panel's number for the zone; `Loop` is which input of the sensor the zone listens to; `Response type` is how the panel treats it (`Entry Exit 1`, `Interior Follower`, ...); `Device type` is the panel's own name for the hardware (`Door`, `Motion Sensor`); `User number` is the panel user a key fob is assigned to (2 is the Master user, a higher number is one you added, and it shows no value if the panel has none); `Chime`, `Alarm report` and `Supervised` are that zone's yes/no settings as programmed on the panel; and `Chime sound` is which of the panel's sounds the chime plays (`Standard`, `Melody`, `Doorbell 1`, ..., or `Disabled`; a panel that only offers yes or no shows `Standard` for yes). The three trouble sensors are described under [Sensor troubles](#sensor-troubles).

A **keypad panic zone** (the panel's own Fire, Medical and Police) turns on when its panic is raised and stays on until the alarm is cleared on the panel. That includes a silent one, so think about who can see it before you enable it.

Three things worth knowing about the table:

- **A key fob gets no `Supervised` at all.** Its input type is neither supervised nor unsupervised, so the panel has no answer to give, and a sensor stuck at "unknown" for good is worse than none.
- **The trouble sensors and the three settings also need a transmitter serial.** They come from the transmitter, so a zone in the first column that the panel reports without a serial gets none of them. Reprogramming a zone so that it gains or loses a serial adds or removes them without a restart.
- **Two more entities are not in the table**, because neither follows those three cases: a **Bypass** switch, for every zone that can safely be bypassed (see [Bypass switches](#bypass-switches)), and an **Occupancy** sensor, for every zone whose device type is a motion sensor (see below).

What a zone is comes first from the panel's **device type** for it (the one chosen in the zone's programming: Door, Window, Motion Sensor, Smoke Detector, Garage Door and so on). The words in the zone's name play no part: a zone whose device type is *Other* stays a generic sensor, whatever it is called. The response type still corrects a smoke, heat or carbon monoxide zone that only reports a trouble. A change of the device type on the panel is picked up within a minute of leaving programming mode (and otherwise within 15 minutes).

**Device types.** The panel's device type decides what kind of sensor a zone is. These are all the types the panel offers (read from a real panel), and what the integration makes of each:

| Code | Device type | What it becomes |
| --- | --- | --- |
| 848 | 1 Button | A key fob: one event entity per button, no sensor class |
| 849 | 2 Button | A key fob, as 1 Button |
| 850 | 4 Button | A key fob, as 1 Button |
| 851 | 6 Button | A key fob, as 1 Button (enrolled as two serial numbers, shown as one key fob) |
| 852 | 8 Button | A key fob, as 1 Button (also two serial numbers, shown as one key fob; there appears to be no evidence an 8 button variant was ever produced) |
| 854 | Police | `safety`, life safety (no Bypass switch) |
| 856 | Carbon Monoxide Detector | `carbon_monoxide`, life safety |
| 858 | Door | `door` |
| 859 | Environmental | A generic sensor, no class |
| 860 | Fire | `smoke`, life safety |
| 861 | Flood | `moisture` |
| 862 | Glass Break | `glass_break` |
| 864 | Heat Sensor | `heat`, life safety |
| 866 | Medical | `safety`, life safety (no Bypass switch) |
| 867 | Motion Sensor | `motion` |
| 869 | Other | A generic sensor, no class |
| 876 | Smoke Detector | `smoke`, life safety |
| 877 | Temperature | `heat` when it watches for a high temperature, `cold` for a low one |
| 878 | Window | `window` |
| 879 | Garage Door | `garage_door` |

A code that is not in this table is shown as a generic sensor. The keypad's own Fire, Medical and Police panic zones are recognized separately and sit under the panel's own device.

The device class follows what the zone is:

| Zone | Device class |
| --- | --- |
| Door | `door` |
| Window | `window` |
| Garage door | `garage_door` |
| Motion | `motion` |
| Smoke | `smoke` |
| Fire | `smoke` |
| Heat | `heat` |
| Carbon monoxide | `carbon_monoxide` |
| Glass break | `glass_break` |
| Water or Flood | `moisture` |
| Medical, Police, and the keypad's own Fire, Medical and Police panic zones | `safety` |
| Temperature (a thermostat's zones) | `heat` (High Temp) or `cold` (Low Temp) |
| Anything else (Other, Environmental, key fobs) | no class |

**Response types.** The response type says how the panel reacts to a zone, and the integration decides what is safe from its number, not from its name, so it does not depend on the language of the panel. These are all 26 the panel uses (read from a real panel):

| Code | Response type | What the integration does |
| --- | --- | --- |
| 0 | Not Used | Nothing |
| 1 | Entry Exit 1 | An ordinary zone; it can be bypassed if the panel allows it |
| 2 | Entry Exit 2 | As above |
| 3 | Perimeter | As above |
| 4 | Interior Follower | An interior zone: the only kind that is bypassed automatically for a low battery by default |
| 5 | Day / Night | An ordinary zone |
| 6 | 24 Hour Silent | Life safety (never bypassed) and silent (its alarm is never shown) |
| 7 | 24 Hour Audible | Life safety |
| 8 | 24 Hour Auxiliary | Life safety |
| 9 | Fire No Verification | Life safety; a zone that responds this way is a smoke zone, except that a heat detector stays a heat zone |
| 10 | Interior With Delay | An interior zone, as 4 |
| 12 | Monitor | An ordinary open zone or trouble; it clears when the sensor closes |
| 14 | Carbon Monoxide | Life safety; the zone is a carbon monoxide zone |
| 16 | Fire With Verification | Life safety, as 9. The panel's own list leaves it out, so the integration supplies its name |
| 19 | Trouble | A plain problem signal (a smoke, heat or carbon monoxide zone that responds this way does not claim "smoke detected") |
| 20 | Arm Stay | A key fob's button: the panel arms Stay, Home Assistant sees the press |
| 21 | Arm Away | A key fob's button: the panel arms Away |
| 22 | Disarm | A key fob's button: the panel disarms |
| 23 | No Response | A key fob's button that does nothing |
| 24 | Silent Burglary | Life safety and silent, as 6 |
| 50 | Garage Door | An ordinary zone |
| 53 | Garage Monitor | An ordinary open zone or trouble |
| 85 | Resident Monitor | Raises the `Monitor alert` event (see below) |
| 86 | Resident Response | Raises the `Monitor alert` event until canceled at the panel |
| 87 | General Monitor | An ordinary open zone or trouble |
| 88 | General Response | Sets the alarm panel's `general_response` attribute (see below) |

Any other number is treated as life safety: never offered for bypass, never automatic, and never hidden. Which types a zone is offered depends on its device type, and the panel enforces that, not Home Assistant.

A sensor is **on** while the panel reports the zone open: a door or window open, motion detected, or smoke present. This works the same armed or disarmed.

**Motion sensors: `Occupancy`.** A wireless motion detector sleeps for about three minutes after each transmission to save its battery — the panel's own user guide says there is "a 3-minute delay between activations" — so for most of that time the zone reads closed however much movement there is. A motion sensor reading **off therefore means only that nothing was transmitted, never that the room is empty**, and an automation that turns the lights off when motion clears will go dark on somebody who is still there.

Every zone the panel calls a motion sensor therefore gets a second entity, **`Occupancy`**, next to its motion sensor. It goes on with the motion and stays on until a little over three minutes after the panel last reported any, so it bridges the detector's blind spot: somebody who keeps moving keeps it on, and it clears once a whole sleep window has passed with nothing transmitted. Use the motion sensor to see what the panel reports and `Occupancy` to answer "is anybody there".

`Occupancy` entities are **disabled by default** — enable the ones you want in the entity settings. The hold is a single setting for all of them, **Motion hold** in the integration's [options](#configuration), because it exists to cover the detector's sleep window and that is the same on every one of them; set it to 0 and `Occupancy` follows its zone exactly. Room-specific timing ("keep the lights on for ten minutes") is a different job and belongs in your automation or a template helper. The hold is not remembered: after a restart of Home Assistant an `Occupancy` sensor starts off, like the zone it follows.

**Attributes.** Each zone sensor carries the same kind of extra facts as the alarm control panel (see [Attributes](#the-alarm-control-panel) above for what they are and how to use them):

| Attribute | What it tells you |
| --- | --- |
| `zone` | the panel's zone number |
| `bypassable` | the zone can safely be bypassed, so it has a **Bypass** switch (life-safety zones never do) |
| `bypassed` | the zone is bypassed right now |
| `alarm` | the zone is in alarm (a silent alarm is never shown; see the note on silent alarms in [The alarm control panel](#the-alarm-control-panel)) |
| `trouble` | the panel reports a trouble on the zone, such as a tamper or a low battery |
| `tamper` | the sensor's cover is open or was opened |
| `supervision_lost` | the sensor stopped reporting to the panel (see [Sensor troubles](#sensor-troubles)) |
| `loop` | which input of the sensor the zone listens to, for example 1 = terminal block, 2 = built-in reed switch |
| `response_type` | the panel's own name for how the zone behaves, such as "Entry Exit 1" or "Interior Follower" |

A tampered sensor stays `trouble` and `tamper` until the panel's trouble is cleared (see [disarming](#the-alarm-control-panel)). Two zones with the same name get their zone number appended, for example `4 Button (49)`.

The panel reports each wireless transmitter's serial number, which becomes the device's serial number. **Zones that share a transmitter belong to one device**: a 4-button key fob is one device (the key fob, which carries the serial number) with a **child device** for each button. Each child device is named after what the panel does for that button (`Arm Away`, `Disarm`, `Arm Stay`, `Silent Burglary`) and holds that button's entities. If two or more buttons on one key fob do the same thing, that name would not tell them apart, so each of those buttons is named after its own zone number instead (`Zone 49`, `Zone 50`). If you reprogram a button on the panel, its child device is renamed to match within a minute of leaving programming mode; a name you set yourself in Home Assistant is kept. The entity ids of a key fob's buttons name the button, not what it does (`event.4_button_loop_1` is the button on the key fob's first input, whatever the panel makes it do), so they stay consistent after a reprogram. A single sensor's ids still come from its name. A 6 Button key fob is enrolled on the panel as two serial numbers, the second one higher than the first (the key fob's manual says so; the first is the one printed on the back), with four buttons on the first and two on the second; Home Assistant shows it as one key fob, with the first serial number. The panel also offers an 8 Button type, handled the same way, though there appears to be no evidence an 8 button variant was ever produced. The buttons of such a merged key fob are told apart by zone number in the entity ids (`event.8_button_zone_53`). If you add a second key fob with the same name, each key fob's device gets the lowest zone number of its buttons added (`4 Button (49)` and `4 Button (53)`), the first key fob's entity ids stay as they were, and the new key fob's ids carry its number (`event.4_button_53_loop_1`).

<img src="assets/keyfob_list.png" alt="The device list: a 4 Button key fob as one device, with a child device for each button (Arm Away, Arm Stay, Disarm, Silent Burglary)" width="600">

**Key fob buttons** (1, 2, 4, 6 and 8 Button key fobs) are momentary: the panel reports a press and the release in the same instant, so a sensor would never be seen "on". Each button is therefore an **event entity** that fires `single_press` when the panel reports it, in the button's child device (named after what the panel does for that button: `Arm Away`, `Disarm`, `Arm Stay`, `Silent Burglary`). Use them as automation triggers (Settings, Automations, Add trigger, the button's event entity). A press is only seen by Home Assistant, not acted on: the panel itself arms, disarms or reports. The key fobs' sensors and the keypad panic zones (Fire, Medical, Police) are still created, but **disabled**; enable them in the entity settings if you want them. The three keypad panic sensors sit under the panel's own device (`Alarm panel Fire`, ...), not in devices of their own. A key fob reports a weak battery only when a button is pressed, and reports no cover tamper: a 4 Button key fob was opened on a real panel, with a button pressed while it was open, and the panel reported nothing, so its `Tamper` stays off (other key fob types were not tried, and a key fob that does have a cover switch would report it here). Each key fob also shows a `User number` diagnostic: the number of the panel user it is assigned to (2 is the Master user, a higher number is a user you added). It is read from the panel and only shown: nothing in Home Assistant changes it or acts on it.

**Monitor and response zones.** A zone set to one of the panel's activity-watching response types behaves differently on the panel, and the integration follows what the panel sends. All of these were seen on a real panel:

- *Resident Monitor* and *Resident Response* raise the `Monitor alert` event (an event entity on the panel's device, disabled by default, whose events are `monitor`, `monitor_confirm` and `monitor_clear`) and the alarm panel's `monitor_alert` attribute. Resident Monitor announces a few times and clears itself; Resident Response announces until someone cancels it at the panel.

- *General Response* announces the open zone repeatedly and keeps it open, even after the sensor closes, until the next disarm. The alarm panel's `general_response` attribute follows it.

- *General Monitor*, *Garage Monitor* and *Monitor* show as an ordinary open zone or trouble and clear when the sensor closes.

**Reprogramming a zone.** What the panel reports about a zone is read again on that schedule, and Home Assistant follows it without a reload: the name, the device class and the device's model line, the diagnostics, the **bypass switch** (a zone changed to a fire, carbon monoxide or 24-hour type loses it, one changed from such a type gains it), the battery, tamper and settings diagnostics of a zone that becomes a wireless sensor, and a key fob button's event entity. The panel's firmware version and product id are read at every (re)connect, so a firmware update shows up too.

Because the zones are read again on a schedule (see [How data is updated](#how-data-is-updated)), a zone you add on the panel appears without a restart, and a renamed zone renames its device (a name you chose yourself in Home Assistant is left alone). If a zone is **deleted on the panel** its entities become unavailable and stay, so automations that use them are not silently broken. To have them removed automatically, turn on **Remove entities of deleted zones** in the integration's options.

### Sensor troubles

Each wireless sensor's device has diagnostic sensors that report the panel's troubles for that sensor:

| Entity | On when |
| --- | --- |
| **Low battery** | a wireless sensor reports a weak battery |
| **Tamper** | a wireless sensor's cover is open (stays on until cleared by a disarm) |
| **Reporting** | shows **Problem** when a wireless sensor stopped reporting to the panel (supervision lost; the zone sensor also has a `supervision_lost` attribute), and **OK** while it reports. After the sensor recovers, the problem may have to be cleared (see below) |

Two of these are delayed by the panel. A weak battery is reported only the next time the sensor transmits. A sensor that stopped reporting in waits longer: the panel expects every wireless sensor to check in by itself (every 70 to 90 minutes, says its manual) and reports one that has not checked in for about 12 hours. Leaving the panel's programming screens appears to reset that clock, as though every sensor had just checked in, so a sensor that went quiet before someone entered programming is not reported until about 12 hours after they leave programming. The panel seems to check only every 12 hours, so the report comes 12 to 24 hours after the sensor fell silent. Entering programming also clears a **Reporting** problem that was there, until the next check. The panel has no separate report for a sensor whose battery was taken out. When the sensor reports in again the panel may keep showing the problem (seen on an L7000, after a battery was put back), and **Reporting** and the panel's **Trouble** with it, until it is cleared with **Clear alarms and tamper** or with your code and Off on the panel. The button is offered once the sensor has reported something, such as its door opening.

## Bypass switches

Every zone that can safely be bypassed (doors, windows, motion sensors) gets a **Bypass** switch in its device, as long as the code is stored (the default). Bypassing needs the code and a switch cannot ask for one, so in ask-each-time mode there are no bypass switches: use the `bypass_zone` action, which takes the code. Turn the switch on to have the panel ignore that zone, turn it off to include the zone again; only that zone changes. Life-safety zones (smoke, fire, heat, carbon monoxide, medical, panic and any 24-hour or silent-alarm zone) never get a switch (and the integration refuses to bypass them), even where the panel would allow it: for example a key fob's silent-burglary button.

- Bypasses can only be changed while the panel is **disarmed**; while it is armed, the change is refused before anything is sent to the panel, and Home Assistant shows the message "The panel is armed. Disarm it before changing bypasses." The switches stay and keep showing what is bypassed. A bypass made at the panel shows on the switch too.

- **The panel hides what a bypassed zone does**, armed or not: a bypassed motion sensor shows no motion in Home Assistant, and a bypassed door does not show as open, until the bypass is gone.

- The **Clear all bypasses** button (on the panel's device) removes every bypass at once. It uses the panel's own disarm sequence, so it refuses to run while the system is armed and never disarms an armed system. Like the switches, it is there only when the code is stored; otherwise use the `clear_bypasses` action.

- The **Clear alarms and tamper** button (same device) clears an alarm that the panel still shows after you disarmed, and also a latched cover tamper, of a sensor or of the panel's own case (it stays after the cover is closed, until an Off sequence). While the cover is still open the panel reports the tamper again, so close it first. It also clears the **Reporting** problem of a sensor that stopped reporting and has been heard from since (see [Sensor troubles](#sensor-troubles)). The panel needs two Off sequences for an alarm: the first silences it and the second clears the alarm display. A tamper can need two as well; the button sends the second one when it is needed. The Home Assistant alarm card shows no Disarm button once the state reads Disarmed, so this button (or the `clear_alarm` action) is how you do the second one. The button is unavailable while no alarm is shown, and while the system is armed (the same sequence would disarm it). It too needs the stored code; with the code typed each time, use the `clear_alarm` action.

- **Exit error:** if an exit door is still open when the exit delay ends, the panel sounds and counts down 30 seconds for you to disarm. Home Assistant shows **Pending** with that countdown, although the panel is already sounding, (and **Triggered** if a sensor also trips). After you disarm, the panel remembers the error; the alarm panel entity's `exit_error` attribute says so, and Clear alarms and tamper removes it.

- The panel forgets all bypasses whenever the system is disarmed. This is how the panel works, not something this integration does.

## Combination smoke / carbon monoxide detectors

A combination detector is more than one zone on the panel, and the integration treats it that way:

- **The smoke and CO sensors have separate serial numbers** (the CO one is the smoke serial plus one) and are enrolled as separate zones, so they appear as two devices. The smoke sensor's own extra loops (maintenance and low temperature, if you enroll them) share its serial and so share its device.

- **What a zone is follows what the panel does for it**, not only its device type: a zone that responds as Fire is smoke (a heat detector that responds as Fire stays a heat zone), one that responds as Carbon Monoxide is CO, and a smoke, heat or CO zone whose response is something else (a maintenance or end-of-life signal) is a plain problem sensor, so it does not claim "smoke detected".

- **Life-safety zones are protected**: they never get a bypass switch or action, and a low battery in the unit never bypasses anything on it (see [Bypass zones that report a low battery](#configuration)).

- A fire or carbon monoxide alarm makes the alarm panel `triggered` with the alarm type and, in `alarm_zones`, the zone that went off. (The fire alarm flag was seen on a real panel through the Fire panic key. A smoke detector and the CO alarm flags have not yet been triggered on a real panel.)

## How data is updated

The panel pushes every change over a persistent local connection, so nothing is polled for state. The connection reconnects by itself when it drops. The zone list is read when Home Assistant connects, as soon as the panel leaves programming mode and then every minute for 15 minutes after leaving programming (the panel commits a deletion only when you leave its tools screen, and says nothing when it does), and otherwise every 15 minutes. The same read also refreshes the zones' settings (device type, chime, alarm report, supervised) and the panel's installer options (Auto Stay, Quick Arm, the delays ...): the panel commits a change when its screen is saved and does not push it, so these follow a change after programming ends. The panel-wide chime is the exception: the panel pushes it.

**Keeping the connection honest.** Two small things run in the background, and both are normal traffic you may see on your network:

- **The integration sends the panel a keep-alive every 30 seconds.** What comes back is an acknowledgement that the integration does not read; the only thing taken from it is that an answer arrived at all. A keep-alive that goes unanswered ends the session, and the integration reconnects (retrying at 1 second, then doubling up to a minute between tries). That is what notices a connection it can no longer write to, such as a panel that was powered off or a network path that went away.

- **The panel, for its part, re-sends its own state about every 8 seconds**, whether anything changed or not. The integration ignores a repeat that says nothing new, but it does watch the clock: if the panel goes quiet for about 40 seconds, the integration sends a keep-alive straight away to find out why, and if the panel answers that but stays quiet for about a minute and a half, the integration drops the connection and makes a new one. That is what notices the rarer case of a panel that still answers commands but has stopped reporting, which the keep-alive on its own cannot see.

  This watchdog arms itself only after it has seen a panel repeat its state, so a panel model that reports only when something changes is never disturbed for being quiet.

While the connection is down, the integration's entities show as unavailable rather than keeping their last values, and the diagnostics download records the reason and how many times it has reconnected.

## Configuration

These are the things you can change, in two groups.

**Chosen when you set the integration up** (change them later with **Settings, Devices & services, Bobcat Holler, Reconfigure**):

- **Panel address**, the IP address of your panel (see [Give the panel a fixed IP address](#give-the-panel-a-fixed-ip-address-recommended)).

- **User code**: how the code is handled, either stored or asked for each time (see [Storing the code, or typing it each time](#storing-the-code-or-typing-it-each-time)). You are also asked for it again if the panel stops accepting it.

<img src="assets/reconfigure.png" alt="The Reconfigure dialog: the panel's IP address, Store the user code, and User code" width="420">

**Options** (**Settings, Devices & services, Bobcat Holler**, then the **gear icon** in the integration's row). Every yes/no option below is off by default:

<img src="assets/options.png" alt="The options dialog: Remove entities of deleted zones, Bypass zones that report a low battery, Also bypass perimeter and entry zones, Allow panic buttons, Night arms the panel's Night Stay, and Motion hold (seconds)" width="420">

- **Remove entities of deleted zones**: with it off, a zone deleted on the panel becomes unavailable and stays, so automations using it are not silently broken; with it on, its entities and device are removed. If the zone is already gone when you turn it on, they are removed at the next zone read, within about 15 minutes (see [How data is updated](#how-data-is-updated)). With it off you can still delete the device of a zone that is gone from the panel by hand (the entity's Remove device option); the integration refuses it for the panel itself and for any zone or key fob that is still on the panel.

> [!WARNING]
> **The two low-battery bypass options below.** A bypassed zone is not watched while the panel is armed, and the only evidence that the battery is weak is a radio message from the sensor, which someone near the house could fake. An attacker within radio range can therefore have a zone bypassed at the next disarm. Both are off by default; neither needs to be on for the integration to work.

- **Bypass zones that report a low battery** (only with a stored code). A weak wireless sensor tends to misbehave in the middle of the night. With this on, an **interior wireless sensor** (one the panel treats as *Interior Follower* or *Interior With Delay*, such as a motion sensor inside the house) that reports a low battery is bypassed as soon as the panel is disarmed.

  - **It repeats after every disarm** until the battery is replaced, because the panel forgets all bypasses at each disarm and ignores bypass requests while armed. A zone that reports it at 3 am is bypassed at the next disarm. Once the battery is replaced, the bypass ends at the next disarm, because the zone no longer reports a weak battery.

  - **You are told each time:** every zone bypassed this way raises a repair notice in Settings, Repairs ("A zone has a low battery"), naming the zone. The notice stays until the zone is no longer bypassed and no longer reports a low battery, so in practice it goes at the first disarm after the battery is replaced. It survives a restart of Home Assistant. It is there because of the downside: **a bypassed zone is not monitored while the panel is armed**.

  - **Clearing the notice:** opening it asks "Restore this zone?" -- choose **Submit** once the battery has been replaced, and the integration stops bypassing the zone at once. It does not check the battery: if the sensor still reports a weak battery, the zone is bypassed again within seconds, so submit it only after the battery really is replaced. Closing the dialog without submitting leaves the notice and the bypass as they are; this notice has no **Ignore** option, because Home Assistant offers that only for notices it cannot fix for you (the two notices below, for a perimeter or a life-safety zone, do have it).

  - **The battery sensor** keeps its last known state while a zone is bypassed, because the panel stops reporting the battery then. After a restart that state is not remembered and shows "off" until the next disarm.

  - **Perimeter and entry zones are not bypassed** (doors, windows and any other sensor that is not an interior one) unless you also turn on the next option: you get a repair notice for them instead ("low battery, not bypassed").

  - **Life-safety zones are never bypassed**, and neither is any other zone on the same transmitter (a combination smoke / CO detector uses several zones): a weak battery there puts its fire or CO protection at risk, so you get a stronger repair notice instead.

  - **What drives it:** what the panel reports, not the state of the low-battery sensor entity. It keeps working if you disable or rename that sensor, and setting the sensor's state by hand (for example in Developer tools) changes nothing on the panel.

  - **To react your own way,** leave this option off, trigger an automation on the low-battery sensor turning on, and call `bobcat_holler.bypass_zone` yourself (see [Actions that require the user code](#actions-that-require-the-user-code)).

  - **To be told when the integration bypasses a zone,** enable the **Auto bypass** event entity (on the Alarm panel device, disabled by default): it fires a `bypassed` event naming the zone (`zone` and `zone_name`) each time, and never for a bypass you make yourself, so one automation covers every zone.

- **Also bypass perimeter and entry zones** (only with the option above): by default only interior sensors are bypassed for a low battery. With this on, every other zone that can be bypassed is bypassed too: doors, windows and any sensor set to a perimeter or entry response, motion sensors included. This widens the warning above from sensors inside the house to the ways into it: a faked low battery on a door or a window leaves that way in unwatched while the panel is armed.

- **Allow panic buttons**: creates the Fire, Medical and Police buttons, each disabled until you enable it. So it takes two steps: turn this option on, then enable each button you want in the entity settings of the **Alarm panel** device (again after the option was off). A button is only offered while the panel uses its zone (95 Fire, 96 Medical, 99 Police): with that zone's response type set to `Not Used` the panel ignores the panic, so there is no button for it. They raise a real alarm; see [Known limitations](#known-limitations). Turning the option off removes them, and they come back disabled.

- **Night arms the panel's Night Stay**: with it off, **Arm night** arms *Stay Instant* on every panel. With it on, it arms the panel's own *Night Stay*: Stay, plus the interior motion sensors that are set to *Arm Night* = Yes on the panel, which then raise an alarm at once. Turn it on only for a panel that offers Night Stay on its own Arm Stay screen, and set at least one motion sensor that way; without one it watches nothing more than Stay does. Tested on an L7000 only.

- **Motion hold (seconds)**, default **190**: how long a motion zone's `Occupancy` sensor stays on after the panel last reports motion (see [Zone sensors](#zone-sensors)). The default is a little over the three minutes a wireless motion detector sleeps for between transmissions, so that somebody who keeps moving never briefly reads as gone. One value covers every motion zone, because the sleep window is the detector's and is the same on all of them; 0 turns the hold off and each `Occupancy` sensor follows its zone exactly.

**Home Assistant's own system options.** The three-dot menu on the integration's entry also has **System options**, which every integration has (they are Home Assistant's, not this integration's). **Enable newly added entities** matters here: if you turn it off, the entities of a zone you add on the panel later are created disabled, and you have to enable them yourself. **Enable polling for changes** does nothing for this integration: it never polls for state, because the panel pushes every change over its connection (see [How data is updated](#how-data-is-updated) for the keep-alive, which is not polling: it asks the panel for nothing).

## Security: the code, the key and what is stored

This integration can arm and disarm a security system, so here is exactly what it keeps, where, and how to get rid of it. It talks only to the panel, with no cloud service, account or telemetry, so nothing it keeps or does goes out to the internet. How far that traffic travels is then up to your network: on one protected segment it never leaves it, while routing between segments or opening firewall ports puts it on whatever path you open (see [Firewall and ports (not recommended)](#firewall-and-ports-not-recommended)). There are three secrets: the **user code**, the **keypad ID** and the **encryption key**.

**The encryption key's life.** The key protects the stored code, so it exists only while a code is stored:

- **Created** the first time a code is stored (setup in stored mode, or switching to it).

- **One key** protects the codes of all panels you set up.

- **Deleted** as soon as **no panel entry stores a code any more**: when you untick **Store the user code** in Reconfigure (the stored code and the key are removed together, immediately, even if the panel is unreachable), or when you delete the last entry that stored one.

- **Re-enabling** storage later creates a **new, different key**. Anything encrypted with the old key can no longer be read, by anyone.

- If the key file is lost or replaced (for example after restoring a partial backup), the stored code can't be decrypted and Home Assistant asks you for the code again.

| Secret | What it is | Where it lives | Shown anywhere? |
| --- | --- | --- | --- |
| **User code** (4 digits) | the code the panel checks on disarm and bypass | **stored mode:** encrypted in the config entry; decrypted in memory while Home Assistant runs. **Ask-each-time mode:** nowhere | not by this integration: not in logs, diagnostics, entity states or attributes, or the entity registry. A code you **type** also passes through Home Assistant itself (see [A typed code and the recorder](#a-typed-code-and-the-recorder), below) |
| **Encryption key** | the key that protects the stored code | its own file, `.storage/bobcat_holler.key`, readable only by the Home Assistant user (permission 0600). It exists **only while a code is stored** | never |
| **Keypad ID** (6 bytes) | the identity the panel recognizes Home Assistant by; in effect a credential | in the config entry, **not encrypted** (it is needed to connect). It is **not** used in any entity, device or repair id, so it does not appear in the registries, nor in the records Home Assistant keeps of deleted entities and devices; deleting the integration removes it | only its last two pairs, as `Keypad ID …XX:XX` on the Alarm panel device, so you can find the entry in the panel's keypad list |

### Stored mode (the default)

- **Allows automations to function... automatically.**

- The code is encrypted with **Fernet** (AES-128-CBC with an HMAC-SHA256 integrity check). The config entry holds only the encrypted token, never the code. Home Assistant decrypts it into memory when the integration starts, because automations and dashboards must be able to disarm with nobody present.

- **What this protects:** the config entry file, diagnostics downloads, screenshots and anything you paste when asking for support never contain the code, and neither do service calls or the recorder database, because your automations never pass it (see [A typed code and the recorder](#a-typed-code-and-the-recorder)).

- **What this does not protect:** someone who can read your whole Home Assistant installation, or an **unencrypted backup**, can read the code: every backup includes Home Assistant's configuration folder, and with it `.storage/bobcat_holler.key`. The key has to be readable by Home Assistant for unattended operation. Home Assistant encrypts its backups by default, with the key in its backup emergency kit: keep that encryption on for every backup location (it can be turned off for each one except Home Assistant Cloud), and store the emergency kit apart from the backups. Use host disk encryption, and remember that anyone who can operate the alarm entity can arm and disarm without knowing the code. If you would rather nothing were stored at all, use ask-each-time mode (see [Storing the code, or typing it each time](#storing-the-code-or-typing-it-each-time)).

### Ask-each-time mode

- **Automations require a code:** one that disarms, bypasses zones or clears alarms has to pass the code itself.

- **Nothing is stored:** no code, and no encryption key. The key file is never created by this mode.

- A code you type (on the alarm card's keypad, or in an action) is held in memory only for that one action, checked **against the panel**, sent, and discarded. A wrong code is reported and changes nothing.

- Anyone using Home Assistant can still arm, but cannot disarm, bypass or clear bypasses without the code.

#### A typed code and the recorder

> [!NOTE]
> When you type a code on the alarm card, or pass one to an action, **Home Assistant itself** sends it as the data of a service call, and it announces every service call as a `call_service` event. By default Home Assistant's recorder stores events, **including that data**, in its database, so a typed code can end up there, where anyone who can read the history or a copy of that database can use it on the panel. This is how Home Assistant treats the code of every alarm keypad, not something this integration does or can change, and the integration never writes the code anywhere.

If you use ask-each-time mode (or pass codes to the actions), you can tell the recorder to leave these events out:

```
recorder:
  exclude:
    event_types:
      - call_service
```

This setting is **global, not specific to this integration**. The recorder can leave out events only by their type (or by entity or domain, not by what is inside an event), so it stops storing the `call_service` event of **every** integration and every service call in your Home Assistant, not just the actions of this one. What you give up is the database's record of past service calls. Automations, scripts, their traces and the History graphs do not use those records. The **Logbook** does: it reads stored `call_service` events, so excluding them also stops service calls appearing in it, for every integration. The Logbook's other entries are unaffected, because it builds those from the entities' own state changes, so what a call did is still shown. An automation triggered by a service-call event still works, because that trigger listens on Home Assistant's live event bus, not on the recorder. If you would rather not change a setting that affects everything, store the code instead: then nothing is typed and nothing needs excluding.

Codes already recorded stay in the database until its history is purged, so purge it (and treat the code as exposed) if one was typed before you added this. In stored mode nothing is typed, so nothing passes through this way.

### If you think your Home Assistant was compromised

1. **Reconfigure the integration and untick "Store the user code".** The stored code and the encryption key are deleted.

2. **Change the user code on the panel** (Master code, then Users). Backups or copies of your Home Assistant taken earlier still contain the old encrypted code and the old key, so treat the old code as known.

3. **If the keypad ID may also have leaked**, delete Home Assistant's keypad entry on the panel (Tools, Master code, Keypad) and set the integration up again. A new keypad ID is created. (The ID is in the config entry unencrypted, so it is in the same places as the rest of that file, including backups; deleting the integration removes it from Home Assistant, and deleting the keypad entry on the panel makes any copy useless.)

4. Turn "Store the user code" back on whenever you like: the code is encrypted again under a new key.

### Other things worth knowing

- **Between Home Assistant and the panel:** everything, including a typed code, travels inside the panel's own encrypted session. That encryption is part of the panel's protocol, not something this integration chose or can strengthen, and it is not a modern authenticated channel, so anyone with access to the network path between them can, with effort, read what passes between Home Assistant and the panel (including the user code when it is sent) and can use the keypad identity, which every connection announces on the local network, to open their own keypad session.

> [!TIP]
> **We recommend putting the panel and Home Assistant on their own isolated network segment (a dedicated VLAN)**, keeping it away from guest and IoT devices, and not exposing it to the internet.

- **Codes in your own automations:** a code you put in an automation or script is visible to anyone who can see it, and the automation editor does not support `!secret` (as of Home Assistant 2026.11). When the automation runs, the code is also part of the service call (see [A typed code and the recorder](#a-typed-code-and-the-recorder), above). Storing the code (the default) means your automations need none and the code is not exposed to the service call.

- **The diagnostics download:** the panel's address, the keypad ID, the code and all transmitter serial numbers are redacted or omitted. The report only says whether a code is stored.

- **The code is checked on the panel, never locally.** The integration only checks that it is four digits. Never store the Duress code (see [Which code to use](#which-code-to-use)). When no code is stored and you type it for each action, you can still type the Duress code under duress.

- **Wrong codes are limited.** The tested panel's manuals describe no protection against someone guessing the code (the L5210's user guide, by contrast, describes a keypad lockout after 30 key presses within 15 minutes without a valid command). So this integration adds its own limit, for codes that are **typed or passed in**, meaning an action's `code` field or the alarm card's keypad in ask-each-time mode:

  - After **5 wrong codes within 10 minutes**, it **refuses every typed code for 5 minutes**, right or wrong, and sends nothing to the panel.

  - After **10 wrong codes within 24 hours**, it refuses them for an hour.

  - Each time it starts refusing, it shows a repair notice, "Too many wrong alarm codes", because someone with access to Home Assistant may be guessing the code. The notice stays until **you** dismiss it (open it and select Submit, or ignore it), even if a right code is used later, and lists every time it happened since you last dismissed one, with the number of wrong codes. If it happens again the notice comes back, also after you ignored it. The diagnostics download lists all of them.

  - The integration keeps count of the wrong attempts: only that one happened and when, never the code that was typed. When a refusal ends, one more wrong attempt starts it again at once; only a right code resets the count. The count is saved (as times only), so restarting Home Assistant or reloading the integration does not reset it. Deleting the integration does, and removes the saved record.

  - The **stored** code is never counted or blocked, so an automation that disarms with it keeps working.

## Auto Stay caveat: an Away arming can become Stay

If you arm *Away* and nobody opens an exit door during the exit delay, the panel switches itself to *Stay* when the delay ends. This is the panel's *Auto Stay Arming* option (in its system settings; usually on by default). It applies to anything that arms as a keypad, including the panel's own screen and Home Assistant, which then shows `armed_home` (or `armed_night` for Away Instant), because that is what the panel did. It did **not** apply to arming from a key fob, nor to an Away arming sent through the monitoring service's app (tested with Auto Stay on: the panel armed Away and stayed Away).

Home Assistant tells you when it happens:

- The attribute `auto_stay_converted` is `true` from the moment the panel converts an Away (or Away Instant) arming until it is disarmed or armed again, so an automation can react (send a notification, for example).

- It shows a **repair notice**, "Away was armed as Stay", for as long as that lasts (it goes when the panel is disarmed or armed again).

- It writes one warning to the log, once per start, when Away is requested while the panel's option is on.

**Arming Away again does not help**: with nobody leaving it converts again, and so does arming Away with a code. Sending Away while a Stay arming is counting down, or after it is armed, is ignored by the panel (tested), so switching a Stay into an Away needs a disarm first. To get Away with nobody leaving (for example an automation that arms when you have already left), you have to do one of these:

- Turn **Auto Stay Arming** off in the panel's installer programming (then Away stays Away and a mistaken arming while you are home is yours to avoid).

- Make the panel see an exit (see [workarounds below](#workarounds-making-the-panel-see-an-exit)).

- Accept Stay for all automations.

### Workarounds: making the panel see an exit

Auto Stay is skipped when the panel sees an *exit* during the exit delay: a zone programmed with one of the two entry/exit response types (the panel's **Entry/Exit 1** and **Entry/Exit 2**, the types meant for entry and exit doors) that opens and closes. The panel's own manuals say only that the switch to Stay happens when "no exit has been made", without defining it, but the user manual calls the sensor involved "the exit route entry/exit sensor" and warns that a bypassed or faulted one costs you interior protection, which is the same rule. A zone with an interior response type does not count (tested live). A Perimeter zone was not tried.

If it is desirable to keep the Auto Stay setting enabled for regular panel arming but allow automations to Arm Away when no one exits, these ideas make the panel see an exit when nobody really used a door. **None of them has been tried**, and they are hardware changes made entirely at your own risk (see the [disclaimer](DISCLAIMER.md)). Whatever you build, pulse it from an automation only when the house really is empty: it switches off the protection Auto Stay gives you when you arm Away while you are still home.

- **The panel's own wired zone.** The compatible panels generally have at least one wired zone on their circuit board. A relay device connected to a wired zone could open and close that contact when Home Assistant tells it to, during the exit delay. The wired zone is supervised by an end-of-line resistor (check your panel's manual for the value; the tested panel's manual specifies 2000 ohms), which has to stay in the circuit, and the zone must be programmed with an entry/exit response type. It uses up that wired input (the tested panel has only one).

- **A wireless door or window sensor.** A small relay across the contact terminals of a spare sensor, pulsed by Home Assistant, looks like a door opening and closing. A relay stuck open leaves that zone faulted. Note that some sensor models have more than one loop, and each loop can be added as a separate zone. The 5815 and 5816 have a built-in magnet (reed switch) on one loop and contact terminals on another; the 5817XT has three loops of contact terminals. If you don’t have a spare sensor to dedicate to this, using the contact terminal loop lets an existing door sensor keep working through its magnet loop, while a controlled relay is attached to the contacts of the other loop.

**Test your workaround before you rely on it:** with the panel in test mode if it is monitored, arm Away from Home Assistant, trigger the workaround during the exit delay without opening any real exit door (a real exit would make the panel stay Away by itself), and check the result. If the state ends `armed_away` and `auto_stay_converted` stays `false`, it works; if it ends `armed_home` and the repair notice appears, the panel did not count it as an exit.

## Removing the integration

1. **Delete the integration** under **Settings, Devices & services**. The encryption key file is removed when the last entry is deleted, and the record of wrong codes with its entry.

2. **Then delete Home Assistant's keypad from the panel.** The panel still lists it, and it uses one of the panel's four keypad slots. Home Assistant shows a notice under **Settings, Repairs** ("Delete Home Assistant's keypad from the alarm panel") with the panel's address and the keypad as the device page showed it: its number and the end of its ID (e.g. `Keypad 121 …XX:XX`; only the end of the ID if the number was never read). At the panel, open Tools, enter the Master User Code, select Keypad, find that entry and Delete it. Choose **Submit** on the notice when you are done.

   <img src="assets/keypad_deleted.png" alt="The repair notice shown after the integration is deleted: it asks you to delete Home Assistant's keypad entry on the panel" width="420">

The order matters: delete the integration first. While Home Assistant is still connected and the panel's Keypad screen is open, the panel would enroll it again.

## Translations

The integration's own screens and messages are in **English, Spanish, French and Portuguese**; Home Assistant shows the one set in your user profile (English for any other language). Entity ids of the diagnostic entities are built from the translated names when Home Assistant's own language is one of these (for example a Spanish server gives `..._problema`, not `..._trouble`). These translations have not been reviewed by native speakers yet, and this README is in English only.

## Updating, contributing and changelog

**Updating.** Install updates through the Marketplace, then restart Home Assistant. You do not have to remember the restart: Home Assistant raises a repair notice, "Restart required for Bobcat Holler", with a button that restarts for you. If you installed manually, repeat the manual steps with the new release. Your settings and the stored alarm code are kept either way: they live in Home Assistant's own storage, not in the integration's files.

**Contributing.** Bug reports, feature requests and panel reports are welcome through the issue templates. Panel reports for models not yet marked **Tested** are especially useful. For code changes, please open an issue first. Pull requests are welcome for fixes. By contributing you agree your work is released under the project's MIT license. Before you attach a log or a diagnostics download to anything, read the warning in [Reporting a problem](#reporting-a-problem).

**Changelog.** See [CHANGELOG.md](CHANGELOG.md) for what changed in each release.

## Upgrading

This is the first release, so there is nothing to upgrade from. When a later release needs more than installing it and restarting -- an option that changed, an entity that is renamed or removed, something to do at the panel -- the steps will be written here, and that release's notes will point to this section. [CHANGELOG.md](CHANGELOG.md) lists what changed in every release either way.

## Troubleshooting

The rows run from setup and connection, through codes, to how the panel behaves.

| Symptom | Likely cause and fix |
| --- | --- |
| "Could not connect to the panel" while entering the address | Wrong address, panel off, or a different network segment. Check the address and that you can reach it from the Home Assistant host. |
| Enrollment times out | The panel is not waiting for a new keypad. Re-open the keypad enrollment screen on the panel and try again. If you used **Scan**, also check that multicast reaches the panel's network: host networking for containers, and no multicast filtering on switches or access points. Entering the IP address by hand does not use multicast. |
| Enrollment is refused, or never starts, although the panel is waiting | All four of the panel's keypad slots may be in use: delete one you no longer need at the panel (Tools, Master User Code, Keypad). On an L5200, L5210 or L7000 with firmware 9 or later, keypad enrollment may not work at all (see [Compatible panels](#compatible-panels)). |
| "The panel did not answer" when reconnecting | The panel is off the network, or Home Assistant's keypad entry was deleted on the panel. If the panel is reachable but stays silent for several minutes, a repair issue appears; choose to enroll again. |
| "Home Assistant was removed from the alarm panel" (a repair notice) | The keypad entry was deleted at the panel. Open the integration and choose to enroll again; nothing else is needed. |
| "The alarm panel's address changed" (a repair notice) | Home Assistant followed the panel to a new address because a device with the panel's hardware address appeared there and the old address stopped answering (see [If the address changes](#if-the-address-changes)). If you changed nothing on your network, check that nothing is pretending to be the panel. |
| Every entity shows unavailable | The panel is off the network or restarting. Check the **Connected** diagnostic on the Alarm panel device. Home Assistant reconnects by itself when the panel answers again. |
| Stored code can no longer be read | The key file was lost or replaced (for example after restoring a partial backup). Enter the code again when Home Assistant asks. |
| "The panel rejected that code" | The code is wrong, not 4 digits, or belongs to a user type that cannot do this (see [Which code to use](#which-code-to-use)). Repeated wrong typed codes are limited by Home Assistant (see the next rows); otherwise an invalid code is simply rejected. |
| "Too many wrong alarm codes" (a repair notice) or "Typed codes are refused for about N minute(s)" | The limit on wrong typed codes was reached (see [Security](#security-the-code-the-key-and-what-is-stored)). The refusal ends by itself; the notice stays until you dismiss it. If it was not you, change the code on the panel and check who can use Home Assistant's actions. |
| "The panel is not ready to arm" or "The panel is already armed" (the arming failed) | A zone is open or faulted, so Away is refused (Stay still works when only interior zones are open); close it first. Changing from one armed mode to another needs a disarm in between. Arming from the alarm card shows the message in a dialog; an automation that arms fails at that step, with the message in its trace and in **Settings, System, Logs**. |
| "Away was armed as Stay" (a repair notice) | The panel's Auto Stay Arming option changed it because nobody opened an exit door (see [Auto Stay caveat](#auto-stay-caveat-an-away-arming-can-become-stay)). |
| A zone added or renamed on the panel does not show up | Zones are read again as soon as the panel leaves programming mode, then every minute for 15 minutes after leaving programming, and otherwise every 15 minutes (see [How data is updated](#how-data-is-updated)). A zone deleted on the panel stays, unavailable, unless **Remove entities of deleted zones** is on. |
| A key fob's button presses do nothing in an automation | A key fob's buttons are **event** entities, not sensors, so trigger on the button's event entity. The key fob's own binary sensors are disabled by default (see [Zone sensors](#zone-sensors)). |
| A zone is bypassed and I did not do it | The low-battery option bypassed it; the repair notice says which zone. Replace the battery, then open the notice and submit "Restore this zone?" (see [Configuration](#configuration)). |

### Reporting a problem

Open an issue that describes what you did, what you expected and what happened, with the panel's model, firmware version and `Product ID`. For submitting a panel test result for a panel that is not listed as tested, use the **Panel report** template instead (see [Reporting a panel](#reporting-a-panel)). Please attach:

- **The diagnostics download:** Settings, Devices & services, Bobcat Holler, the three-dot menu, **Download diagnostics**. It shows how the panel is set up (Auto Stay, Quick Arm, the delays), the state it reports, the problems it flags and, for each zone, its type, response type, input type, chime, alarm report and settings string. It leaves out your alarm code, the keypad ID, the panel's address and the transmitters' serial numbers, and it hides silent-alarm zones.

- **A debug log, if asked:** the simplest way is Settings, Devices & services, Bobcat Holler, the three-dot menu, **Enable debug logging**. Reproduce the problem, then choose **Disable debug logging**, and the log downloads. Alternatively, add this to your `configuration.yaml` (merge it into your `logger:` section if you already have one), restart Home Assistant, reproduce the problem and attach the log:

  ```yaml
  logger:
    logs:
      custom_components.bobcat_holler: debug
  ```

  Alarm codes are never written to the log, but it shows what the panel sends (zone numbers and states, panel status), so read it before you post it.

> [!IMPORTANT]
> Never post your alarm code or the whole keypad ID. Together, those two are enough for a stranger to connect to your panel as a keypad.

## Known limitations

- One partition is assumed, as none of the supported panels' manuals mention partitions as a feature.

- **Only English panels have been tested.** What a zone does (life safety and so never bypassed, silent, interior, General Response) is decided from the panel's numeric response type, and what kind of sensor it is from its numeric device type, so neither depends on language. Zone names and device type names are only shown, as the panel sends them. The tested panel has no language setting, so a panel that sends names in another language has not been seen. Reports from panels in other languages are welcome (see [Reporting a panel](#reporting-a-panel)).

- The panel's **Quick Exit** function is not offered by this integration. It is the button on the armed screen that starts a new exit delay without disarming, so someone can leave or come in and the panel arms itself again when the delay ends. Restarting the exit delay *while it first counts down after arming* is offered: see the **Restart exit delay** button in [The alarm control panel](#the-alarm-control-panel).

- Burglary alarms, entry/exit delays, bypasses, disarming, arming with and without Quick Arm, Instant arming, the alarm when an entrance door opens while armed Instant, a smoke detector's alarm (from its test button) and panic alarms (Fire, Medical, Police) were all tested on a real panel. **Not tested yet on a real panel:** a carbon monoxide alarm, a zone with the *Trouble* response type, and the panel's RF jam, phone-line and communication-failure troubles. Key fobs: the buttons of a real 4 Button key fob (also in its high-security mode) were pressed and reported correctly, and the panel's 1, 2, 4, 6 and 8 Button key fob types were enrolled and read back, but with a made-up serial number: presses of the other types are untested, and so is a real 6 Button key fob (its manual says the second serial is one higher than the first, which is what the integration pairs on).

- **A wireless motion detector cannot report twice in quick succession.** It sleeps for about three minutes after each transmission to save its battery, so walking past it again inside that window produces nothing at all: not a fault, and not a report the integration missed. Nothing can shorten it, on the panel or here — it is the detector's own firmware. The `Occupancy` sensor each motion zone gets exists to cover it (see [Zone sensors](#zone-sensors)); the motion sensor itself keeps showing exactly what the panel reports, so its `off` means "nothing was transmitted" rather than "the room is empty". This also explains an odd walk test: the second pass is not seen.

- **Entering the panel's programming mode makes the panel forget which wireless zones are open.** A door left open, or a motion sensor that is still detecting, shows as closed on the panel's own screen and so in Home Assistant, and leaving programming mode does not bring it back. The integration can only show what the panel reports. A zone shows as open again when its sensor next transmits: when it changes state, or at its regular check-in, which the panel's manual puts at every 70 to 90 minutes. Wireless sensors only transmit, so neither the panel nor the integration can ask them for their current state. To correct it at once, close and reopen each open door or window, or walk past each motion sensor. While the panel is in programming mode, the alarm control panel shows as Disarmed (the panel allows access to its programming screens only while disarmed) and `Programming mode` is on (see [Panel status and troubles](#panel-status-and-troubles)).

- **A panel answers the scan only while it is waiting in keypad enrollment mode**, because at any other time it ignores a keypad it does not know. So put the panel into enrollment mode first, then scan: on the same network segment, an empty list usually means the panel is not waiting, rather than that it cannot be reached. **On a routed network the scan cannot reach the panel at all**, whatever the panel is doing: it is multicast with a time-to-live of 1, so the first router drops it, and no firewall rule changes that (see [Firewall and ports](#firewall-and-ports-not-recommended)). Entering the address by hand instead skips the scan, but the panel still has to be waiting for a new keypad.

- **The panel's voice announcements cannot be shown or changed here.** Turning the voice on or off at the panel sends nothing, so there is nothing for Home Assistant to read. (The chime is different: see the **Chime** switch in [The alarm control panel](#the-alarm-control-panel).)

- **Home Assistant only knows that someone is in the panel's *programming* screens**, and refuses to arm then. The panel's tools and test menus are not reported, and the panel itself accepts an arming while someone is in them.

- A zone cannot be bypassed while the panel is armed: the panel ignores the command, so the integration refuses it with a clear message.

- **Panic buttons** (Fire, Medical, Police) raise a **real alarm**: the sirens sound and the panel reports it to the monitoring company. Because of that there are two safeguards: the **Allow panic buttons** option (one of the options behind the gear icon, off by default; see [Configuration](#configuration)) decides whether the buttons exist at all, and each button is created **disabled**, so you enable only the ones you want. They need no code. Clear the alarm with **Clear alarms and tamper** or by disarming (the first disarm acknowledges it, the second clears it). If a panic zone has a silent response type on the panel (such as Police set to `24 Hour Silent`), its button raises a **silent** alarm: no siren, the alarm panel entity does not show it, and it is cleared with your code at the panel (an L5100 shows no Disarm button on its screen then: press its **Off** key first). Check how the zone is set before you rely on it: a silent alarm on a panel that is not monitored calls nobody. A panic raised at the panel shows as a triggered alarm, with the zone that went off (for example `Medical`) in `alarm_zones`. Test them with the panel in test mode first.

- **The panel's Z-Wave and home automation features are not supported.** Z-Wave devices enrolled on the panel do not appear in Home Assistant through this integration, and the panel's own scheduled events, rules and scenes are not available here. This is deliberate: see [What it is, and what it is not](#what-it-is-and-what-it-is-not).

## Known panel firmware issues

These are faults in the **panel's own firmware**, seen on real panels. This integration cannot fix them; it can only avoid triggering them.

- **A Quick Arm command sent while the panel's *Quick Arm* option is off makes the panel restart** instead of being refused (seen on an L5100 with firmware `06.00225` and an L7000 with firmware `07.00700`; firmware 9 was not tested). A monitored panel may report that restart to the monitoring company. The integration avoids it: it arms with your code when it has one, and otherwise asks the panel whether Quick Arm is on just before using it. Other software that sends the panel commands could still cause it.
- **The panel accepts any number of exit delay restarts from an enrolled keypad**, although its own screen allows one per arming. A device enrolled as a keypad could keep the exit delay running and so keep the system from finishing arming. This integration sends one restart per arming.

## Safety and disclaimer

This integration is a convenience layer. Do not rely on Home Assistant, your network, or this integration for life-safety functions. Your panel and its monitoring service remain responsible for alarm reporting. **You use this integration entirely at your own risk**: read the [full disclaimer](DISCLAIMER.md).

## Trademarks

Bobcat Holler is an independent project. It is not affiliated with, endorsed by, sponsored by or supported by the manufacturer of the alarm panels it works with, or by Home Assistant. Product names, model numbers and other names and marks mentioned in this document, including Home Assistant, Claude Code and Anthropic, belong to their respective owners. They are used only to identify the panels and software this integration works with, or the tools used to build it.

## License

See [`LICENSE`](LICENSE). The [disclaimer](DISCLAIMER.md) applies in addition.
