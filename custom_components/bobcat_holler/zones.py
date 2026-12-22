"""Zones (no Home Assistant imports): what each zone is and what it is doing.

Everything here comes from per-zone records the panel returns.  One record is::

    N ~ w ~ e ~ word1 ~ word2 ~ word3 ~ p0 ~ p1 ~ p2

* ``N``   the zone number (the same number the ``0S`` zone pushes use).  Never use the panel's
  internal *index* instead: it is ``N - 1`` for ordinary zones but not for all of them.  Seen on an
  L5100 the keypad panic zones 95, 96 and 99 sit at indexes 85-87 and the panel's special records
  at 92-99; on an L7000 (firmware 07.00700) zones 180-187 sit at indexes 119-126, zones 95, 96 and
  99 at 127-129, and the special records at 134-146.
* ``w``   fixed attributes of the zone: ``+`` enrolled, ``*`` can be bypassed, ``F`` fire type,
  ``k`` keypad panic.
* ``e``   the zone's live status: ``1`` followed by flags -- ``!`` open while disarmed, ``%`` open
  while armed, ``*`` bypassed, ``@`` alarm, a backtick for trouble with ``t`` for tamper.  Observed
  on a real panel: ``1`` (quiet), ``1!'`` (open), ``1*`` (bypassed), ``1`t!'`` (tamper).
* the three words are the zone's name, picked from the panel's vocabulary (``Front`` ``` `` ```
  ``Door``); ``p2`` is the id of the last word, ``p0``/``p1`` are not used.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum

SERIAL_DIGITS = 7  # the panel shows and stores 7 digits; its network reply sends no leading zero


class ZoneKind(StrEnum):
    DOOR = "door"
    WINDOW = "window"
    MOTION = "motion"
    SMOKE = "smoke"
    HEAT = "heat"
    CARBON_MONOXIDE = "carbon_monoxide"
    GLASS_BREAK = "glass_break"
    WATER = "water"
    GARAGE_DOOR = "garage_door"
    ENVIRONMENTAL = "environmental"
    TEMPERATURE = "temperature"
    EMERGENCY = "emergency"  # a wireless Medical or Police button
    BUTTON = "button"  # a key fob
    PANIC = "panic"  # keypad fire / medical / police
    OTHER = "other"


# The panel's response types, by code: every one the tested panel offers (the
# 25 of its own list, plus 16, Fire With Verification, which that list leaves out; read live from
# a zone).  Decisions are made from the code, never from the name, so they do not
# depend on the language the panel sends names in.
RESPONSE_INTERIOR = frozenset({4, 10})  # Interior Follower, Interior With Delay
RESPONSE_FIRE = frozenset({9, 16})  # Fire No Verification, Fire With Verification
RESPONSE_CARBON_MONOXIDE = 14
RESPONSE_SILENT = frozenset({6, 24})  # 24 Hour Silent, Silent Burglary
# 24 Hour Silent / Audible / Auxiliary, Fire (both), Carbon Monoxide, Silent Burglary
RESPONSE_LIFE_SAFETY = frozenset({6, 7, 8, 9, 14, 16, 24})
KNOWN_RESPONSES = frozenset(
    {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16, 19, 20, 21, 22, 23, 24, 50, 53, 85, 86, 87, 88}
)
#: The one name the panel's own list lacks (it still sends the code).
_UNLISTED_RESPONSE_NAMES = {16: "Fire With Verification"}
# Life safety: zones that must always protect and are never bypassed, switched off or ignored.
# A zone is one when its response type is a life-safety one (above), when the panel sent a
# response type code we do not know (it cannot be shown safe to bypass), or when its kind is a
# smoke, heat, CO, emergency or panic device.
_ALWAYS_ON_KINDS = frozenset(
    {ZoneKind.SMOKE, ZoneKind.HEAT, ZoneKind.CARBON_MONOXIDE, ZoneKind.EMERGENCY, ZoneKind.PANIC}
)
# A zone's kind comes from the panel's device type (the installer's choice in the Zones menu, code
# 848 + slot), never from the words of its name.  Every code the panel's Zones
# menu offers is here, and the five key fobs, all read live: 848 1 Button, 849 2
# Button, 850 4 Button, 851 6 Button, 852 8 Button.  The panel offers no other device types.  The
# keypad's own panic zones are recognised by the ``k`` attribute, not by their device type.  Any
# other code is ``other``.
_DEVICE_TYPE_KINDS: dict[int, ZoneKind] = {
    848: ZoneKind.BUTTON,  # 1 Button
    849: ZoneKind.BUTTON,  # 2 Button
    850: ZoneKind.BUTTON,  # 4 Button
    851: ZoneKind.BUTTON,  # 6 Button
    852: ZoneKind.BUTTON,  # 8 Button
    854: ZoneKind.EMERGENCY,  # Police
    856: ZoneKind.CARBON_MONOXIDE,
    858: ZoneKind.DOOR,
    859: ZoneKind.ENVIRONMENTAL,
    860: ZoneKind.SMOKE,  # Fire
    861: ZoneKind.WATER,  # Flood
    862: ZoneKind.GLASS_BREAK,
    864: ZoneKind.HEAT,
    866: ZoneKind.EMERGENCY,  # Medical
    867: ZoneKind.MOTION,
    869: ZoneKind.OTHER,
    876: ZoneKind.SMOKE,
    877: ZoneKind.TEMPERATURE,
    878: ZoneKind.WINDOW,
    879: ZoneKind.GARAGE_DOOR,
}


#: The choices of a zone's Chime setting, by the number the panel stores (each one set on an L7000
#: and read back).  An L5100 only offers yes and no, which are 1 and 0.
CHIME_SOUNDS: tuple[str, ...] = (
    "Disabled",
    "Standard",
    "Melody",
    "Melody Long",
    "Ascend",
    "Ascend Long",
    "Alert 1",
    "Alert 2",
    "Doorbell 1",
    "Doorbell 2",
    "Evolve",
)


@dataclass(frozen=True, slots=True)
class ZoneInfo:
    """The fixed description of a zone."""

    number: int
    words: tuple[str, str, str]
    kind: ZoneKind
    #: The panel's own answer (``*``).  It leaves the ``*`` out for EVERY zone while it is armed, so
    #: that answer only counts while disarmed: ``None`` is a zone only ever read while armed.
    bypassable: bool | None
    fire: bool
    keypad_panic: bool
    attributes: str  # the raw ``w`` string
    loop: int | None = None  # the sensor input the zone listens to (1 = terminal, 2 = reed, ...)
    serial: str | None = None  # the transmitter's serial; zones sharing one belong to one device
    response_type: int | None = None  # how the panel reacts (entry/exit, follower, 24 hour ...)
    response_name: str | None = None  # the panel's own name for that response type
    # input type: 3 supervised, 4 unsupervised (a key fob reads 5, a keypad panic zone 102)
    supervision: int | None = None
    alarm_report: bool | None = None  # the zone's Alarm Report setting
    chime: bool | None = None  # the zone chimes (its Chime setting is not Disabled)
    chime_sound: int | None = None  # which sound: see ``CHIME_SOUNDS``
    device_type_code: int | None = None  # 854 Police ... 879 Garage Door
    user_number: int | None = None  # the user a key fob is assigned to (2 = Master); None if none

    @property
    def serial_number(self) -> str | None:
        """The serial as printed on the sensor and shown by the panel: 7 digits.

        The panel's network reply carries the number without its leading zero, so it is put back.

        ``serial`` stays as the panel sends it because ids are built from it.
        """
        return self.serial.zfill(SERIAL_DIGITS) if self.serial else None

    @property
    def device_type_name(self) -> str | None:
        """The panel's name for the device type (``Motion Sensor``): the last word of the name."""
        return self.words[2] or None

    @property
    def supervised(self) -> bool | None:
        """Whether the panel supervises the sensor; ``None`` for an input type that is neither."""
        return {3: True, 4: False}.get(self.supervision) if self.supervision is not None else None

    @property
    def interior(self) -> bool:
        """An interior zone (Interior Follower, Interior With Delay): inside the protected area and
        not a way in.  Only these are bypassed for a low battery unless the user opted in."""
        return self.response_type in RESPONSE_INTERIOR

    @property
    def chime_sound_name(self) -> str | None:
        """The name of the zone's chime sound (``Sound 11`` for a number without a known name)."""
        if (sound := self.chime_sound) is None:
            return None
        return CHIME_SOUNDS[sound] if sound < len(CHIME_SOUNDS) else f"Sound {sound}"

    @property
    def silent(self) -> bool:
        """A silent-alarm or duress zone: its alarm is not announced at the panel, so it
        is never shown in Home Assistant either (a wall dashboard would give it away)."""
        return self.response_type in RESPONSE_SILENT

    @property
    def always_on(self) -> bool:
        """A life-safety zone: it must never be switched off (see ``RESPONSE_LIFE_SAFETY``).  A
        response type code we do not know counts as one: the safe side."""
        code = self.response_type
        return (
            self.kind in _ALWAYS_ON_KINDS
            or code in RESPONSE_LIFE_SAFETY
            or (code is not None and code not in KNOWN_RESPONSES)
        )

    @property
    def can_bypass(self) -> bool:
        """The panel allows bypassing it and we offer to (never for an always-on zone)."""
        return bool(self.bypassable) and not self.always_on

    @property
    def may_bypass(self) -> bool:
        """As ``can_bypass``, or not known yet (only read while armed)."""
        return self.bypassable is not False and not self.always_on

    @property
    def name(self) -> str:
        """The zone's name as the panel shows it (``Front Door``, ``Living Room Motion Sensor``)."""
        tokens: list[str] = []
        for token in " ".join(w for w in self.words if w).split():
            if not tokens or tokens[-1].lower() != token.lower():  # "Garage Heat Heat Sensor"
                tokens.append(token)
        return " ".join(tokens) or f"Zone {self.number}"


@dataclass(frozen=True, slots=True)
class ZoneStatus:
    """What a zone is doing now (decoded from ``e``)."""

    # open/faulted, whether disarmed (``!``) or armed (``%``); None: not known, because the first
    # read was made during the RF Sniffer Test
    open: bool | None
    bypassed: bool
    alarm: bool
    trouble: bool
    tamper: bool
    raw: str
    low_battery: bool = False  # trouble letter ``b`` (seen live: ``1`30b``)
    # trouble letter ``s``: supervision lost, the sensor stopped reporting.  Shown as "supervision";
    # seen live on a real panel (``1`35s`).
    supervision_lost: bool = False
    silent_alarm: bool = False  # ``_``: a silent alarm, or the memory of one


QUIET = ZoneStatus(False, False, False, False, False, "1")


def classify(attributes: str, device_type_code: int | None) -> ZoneKind:
    """What kind of device a zone is: a keypad's panic zone (the ``k`` attribute), else what its
    device type code says, else ``other``.  The words of its name play no part."""
    if "k" in attributes:
        return ZoneKind.PANIC
    return (
        _DEVICE_TYPE_KINDS.get(device_type_code, ZoneKind.OTHER)
        if device_type_code
        else ZoneKind.OTHER
    )


def parse_status(e: str) -> ZoneStatus:
    """Decode a zone's live-status string."""
    flags = e[1:] if e.startswith("1") else e
    return ZoneStatus(
        open="!" in flags or "%" in flags,
        bypassed="*" in flags,
        alarm="@" in flags,
        trouble="`" in flags,
        # a tamper trouble (``t`` with the trouble backtick) or, while armed, a tamper alarm
        # (``@`` with kind ``T``, seen live as ``1@15T`` when a cover was opened)
        tamper=("t" in flags and "`" in flags) or ("@" in flags and "T" in flags),
        raw=e,
        low_battery="b" in flags and "`" in flags,
        supervision_lost="s" in flags and "`" in flags,
        silent_alarm="_" in flags,
    )


# A zone push with a monitor token.  Seen live (a Resident Monitor door): opening
# pushed ``1$10+30`` (zone 30; ``$10`` is the beep marker, two beeps) and closing pushed ``1+-30``.
# A Resident Response zone pushes ``++n`` ("monitor confirm") instead: ``1$10++30`` (seen live).
_MONITOR_PUSH = re.compile(r"^\d(?:[$&]\d+\s*)?(\+\+|\+)(-?)(\d+)")


def parse_monitor_push(value: str) -> tuple[str, int] | None:
    """``("monitor" | "monitor_confirm" | "monitor_clear", zone)`` for a monitor-zone push."""
    match = _MONITOR_PUSH.match(value)
    if match is None:
        return None
    zone = int(match.group(3))
    if match.group(2):  # a minus before the zone number: the zone went back to normal
        return ("monitor_clear", zone)
    return ("monitor_confirm" if match.group(1) == "++" else "monitor", zone)


#: The response type (General Response, code 88) whose open zone the panel keeps announcing until
#: an Off sequence (seen live: ``1$10!!37`` on the first open, ``1$10!37`` repeats,
#: restored only by the disarm).
GENERAL_RESPONSE = 88


_RECORD_RE = re.compile(r"^\d+~")


def _records(fields: tuple[object, ...]) -> Iterator[tuple[int, str]]:
    """The ``N~rest`` records of a reply's fields, as ``(N, rest)`` (anything else is skipped)."""
    for field in fields:
        if isinstance(field, str) and _RECORD_RE.match(field):
            number, _, rest = field.partition("~")
            yield int(number), rest


def parse_records(fields: tuple[object, ...]) -> dict[int, tuple[ZoneInfo, ZoneStatus]]:
    """Parse the ``~``-delimited zone records out of a reply's fields."""
    zones: dict[int, tuple[ZoneInfo, ZoneStatus]] = {}
    for number, rest in _records(fields):
        parts = rest.split("~")
        if len(parts) < 5:
            continue
        attributes, e = parts[0], parts[1]
        if "+" not in attributes:
            continue  # not an enrolled zone
        words = (parts[2], parts[3], parts[4])
        code = int(parts[7]) if len(parts) > 7 and parts[7].isdigit() else None
        info = ZoneInfo(
            number=number,
            words=words,
            kind=classify(attributes, code),
            bypassable="*" in attributes,
            fire="F" in attributes,
            keypad_panic="k" in attributes,
            attributes=attributes,
            device_type_code=code,
        )
        zones[number] = (info, parse_status(e))
    return zones


def parse_state_records(fields: tuple[object, ...]) -> dict[int, ZoneStatus]:
    """Parse the compact ``N ~ e`` records of the state-only query."""
    return {number: parse_status(e) for number, e in _records(fields)}


def parse_extras(
    fields: tuple[object, ...],
) -> dict[int, tuple[int | None, str | None, int | None]]:
    """Parse ``N~loop~serial~response_type`` records; an empty or odd value becomes ``None``."""
    extras: dict[int, tuple[int | None, str | None, int | None]] = {}
    for number, rest in _records(fields):
        parts = rest.split("~")
        if len(parts) < 3:
            continue
        loop, serial, rtype = parts[0], parts[1], parts[2]
        extras[number] = (
            int(loop) if loop.isdigit() else None,
            serial if serial.isdigit() and int(serial) else None,
            int(rtype) if rtype.isdigit() else None,
        )
    return extras


@dataclass(frozen=True, slots=True)
class ZoneSettings:
    """A zone's programmable settings (the ``h`` ``u`` ``v`` ``O`` attributes)."""

    supervision: int | None
    alarm_report: bool | None
    chime_sound: int | None  # 0: no chime
    device_type_code: int | None
    user: int | None = None  # attribute ``l``: the user a key fob is assigned to (0: none)


def parse_settings(fields: tuple[object, ...]) -> dict[int, ZoneSettings]:
    """Parse ``N~supervision~alarm_report~chime~device_type`` records (odd values: ``None``)."""

    def number(value: str) -> int | None:
        return int(value) if value.isdigit() else None

    def flag(value: str) -> bool | None:
        return {"0": False, "1": True}.get(value)

    settings: dict[int, ZoneSettings] = {}
    for key, rest in _records(fields):
        parts = rest.split("~")
        if len(parts) < 4:
            continue
        settings[key] = ZoneSettings(
            supervision=number(parts[0]),
            alarm_report=flag(parts[1]),
            chime_sound=number(parts[2]),
            device_type_code=number(parts[3]),
            user=number(parts[4]) if len(parts) > 4 else None,
        )
    return settings


def parse_names(fields: tuple[object, ...]) -> dict[int, str]:
    """Parse the ``id~name`` records of the response-type list."""
    return {key: name for key, name in _records(fields) if name}


def _kind_from_response(kind: ZoneKind, response: int | None) -> ZoneKind:
    """Correct a zone's kind (from its device type) with what the panel does for it.

    A detector often owns several zones (a combination smoke / CO unit has the alarm loop and, say,
    a maintenance loop) and they may all carry the same device type: the response type says which
    is which.  Fire is smoke, Carbon Monoxide is CO, and a smoke / heat / CO zone that responds
    with anything else (Trouble, Monitor ...) is a plain problem signal, not a detection.
    """
    if response is None or kind in (ZoneKind.BUTTON, ZoneKind.PANIC):
        return kind
    if response == RESPONSE_CARBON_MONOXIDE:
        return ZoneKind.CARBON_MONOXIDE
    if response in RESPONSE_FIRE:
        return kind if kind in (ZoneKind.SMOKE, ZoneKind.HEAT) else ZoneKind.SMOKE
    if kind in (ZoneKind.SMOKE, ZoneKind.HEAT, ZoneKind.CARBON_MONOXIDE):
        return ZoneKind.OTHER
    return kind


def _area_words(text: str) -> list[str]:
    """The words of a name for matching: letters and digits only, case ignored."""
    return re.findall(r"[^\W_]+", text.casefold())


def guess_area(info: ZoneInfo, areas: Mapping[str, Iterable[str]]) -> str | None:
    """The existing area a zone is probably in, from the words of its name.

    ``areas`` maps each area's name to its aliases.  An area matches when all its words (or all
    the words of one alias) are among the zone's description words, not its device type: the
    zone ``Master Bedroom Door`` matches the area ``Master Bedroom`` (two words) in preference to
    ``Bedroom`` (one), and ``Kitchen Motion Sensor`` matches ``Kitchen``.  Two areas that match
    equally well are no guess at all.  Nothing is ever created: no match, no suggestion.

    Words are runs of letters and digits, so punctuation and the order do not matter: the area
    ``Bedroom - Front`` matches the zone ``Front Bedroom Smoke Detector``."""
    words = {w for part in info.words[:2] for w in _area_words(part)}
    best: str | None = None
    size = 0
    tied = False
    for name, aliases in areas.items():
        for text in (name, *aliases):
            tokens = _area_words(text)
            if not tokens or not set(tokens) <= words:
                continue
            if len(tokens) > size:
                best, size, tied = name, len(tokens), False
            elif len(tokens) == size and name != best:
                tied = True
    return None if tied else best


def life_safety_serials(zones: Mapping[int, ZoneInfo]) -> frozenset[str]:
    """Transmitters that carry at least one life-safety zone (all their zones share the risk)."""
    return frozenset(z.serial for z in zones.values() if z.serial and z.always_on)


#: The key fobs that use TWO serial numbers on the panel: the panel enrolls a 6 or 8 Button key fob
#: as two consecutive serials, the first for four buttons (loops 3, 2, 4, 1) and the second for
#: the other two or four.  851 is 6 Button, 852 is 8 Button.  The second serial is one higher than
#: the first, which is the one printed on the transmitter.  The panel offers the 8 button type
#: too, so it is handled the same way.
_TWO_SERIAL_KEY_FOBS = frozenset({851, 852})


def merge_key_fob_serials(zones: dict[int, ZoneInfo]) -> dict[int, ZoneInfo]:
    """Give both halves of a 6 or 8 Button key fob one serial (the first), so they are one key fob.

    A half is paired with the serial that follows it (``123456`` and ``123457``) when that serial
    also has zones of the same key fob type.  Anything else keeps its own serial."""
    firsts: dict[str, tuple[int, int]] = {}  # serial -> (lowest zone number, device type code)
    for zone in zones.values():
        if zone.serial and zone.device_type_code in _TWO_SERIAL_KEY_FOBS:
            low = firsts.get(zone.serial, (zone.number, zone.device_type_code))[0]
            firsts[zone.serial] = (min(low, zone.number), zone.device_type_code)
    to_first: dict[str, str] = {}
    claimed: set[str] = set()
    for serial, (_, code) in sorted(firsts.items(), key=lambda item: item[1][0]):
        following = str(int(serial) + 1) if serial.isdigit() else ""
        if serial in claimed or following not in firsts or following in claimed:
            continue
        if firsts[following][1] == code:
            to_first[following] = serial
            claimed |= {serial, following}
    if not to_first:
        return zones
    return {
        number: replace(zone, serial=to_first[zone.serial]) if zone.serial in to_first else zone
        for number, zone in zones.items()
    }


def with_extras(
    zones: Mapping[int, ZoneInfo],
    extras: Mapping[int, tuple[int | None, str | None, int | None]],
    names: Mapping[int, str],
    settings: Mapping[int, ZoneSettings] | None = None,
) -> dict[int, ZoneInfo]:
    """Attach loop, serial, response type and (when the panel gave them) the zone settings."""
    out: dict[int, ZoneInfo] = {}
    for number, info in zones.items():
        loop, serial, rtype = extras.get(number, (None, None, None))
        response = (
            (names.get(rtype) or _UNLISTED_RESPONSE_NAMES.get(rtype)) if rtype is not None else None
        )
        setting = (settings or {}).get(number)
        code = (
            setting.device_type_code
            if setting and setting.device_type_code
            else info.device_type_code
        )
        out[number] = replace(
            info,
            kind=_kind_from_response(classify(info.attributes, code), rtype),
            loop=loop,
            serial=serial,
            response_type=rtype,
            response_name=response,
            supervision=setting.supervision if setting else None,
            alarm_report=setting.alarm_report if setting else None,
            chime=None
            if setting is None or setting.chime_sound is None
            else setting.chime_sound != 0,
            chime_sound=setting.chime_sound if setting else None,
            device_type_code=code,
            user_number=(setting.user or None) if setting else None,
        )
    return merge_key_fob_serials(out)


def display_names(zones: Mapping[int, ZoneInfo]) -> dict[int, str]:
    """Names to show: the panel's own, with the zone number added where two zones share one."""
    counts: dict[str, int] = {}
    for info in zones.values():
        counts[info.name] = counts.get(info.name, 0) + 1
    return {
        n: (info.name if counts[info.name] == 1 else f"{info.name} ({info.number})")
        for n, info in zones.items()
    }
