"""Registry housekeeping shared by the platforms."""

from __future__ import annotations

from collections.abc import Callable, Collection

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_AUTO_REMOVE_ZONES
from .models import BobcatHollerConfigEntry


def forget_entities(
    hass: HomeAssistant,
    entry: BobcatHollerConfigEntry,
    domain: str,
    wanted: Callable[[str], bool],
    *,
    disable_first: bool = False,
) -> None:
    """Remove the entry's ``domain`` entities whose unique id matches ``wanted``.

    ``disable_first`` disables them before removing: Home Assistant remembers a removed entity's
    settings and restores them if the same entity returns, so an entity the user had enabled
    would otherwise come back enabled (wrong for entities that must be enabled on purpose).

    A platform that stops providing entities (here: the ones that need the stored code, after the
    user chose to enter the code each time) would otherwise leave "no longer provided" ghosts.
    """
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == domain and wanted(entity.unique_id):
            if disable_first and entity.disabled_by is None:
                registry.async_update_entity(
                    entity.entity_id, disabled_by=er.RegistryEntryDisabler.USER
                )
            registry.async_remove(entity.entity_id)


def forget_deleted_zones(
    entry: BobcatHollerConfigEntry, known: set[int], present: Collection[int]
) -> None:
    """Drop zones that are gone from a platform's set of zones it has already created entities for.

    With "remove deleted zones" on, the binary-sensor platform removes every entity of a deleted
    zone (all kinds, see ``_ZONE_ENTITIES`` there).  Each platform keeps its own set of zones it
    created entities for, so each must forget the zone too, or it would never create its entities
    again when the zone number comes back (found live: a re-added zone had its binary
    sensors but no sensors, bypass switch or event).  With the option off nothing is removed, the
    old entities simply turn available again, and the zone must stay known.
    """
    if entry.options.get(CONF_AUTO_REMOVE_ZONES, False) and present:
        known.intersection_update(present)  # (an empty list is a bad read, not "all deleted")


class ZonesSeen:
    """Tells a platform's ``sync`` whether the zones changed since it last looked.

    The client replaces its zones mapping only when the zones were read again; every status push
    (each countdown tick, every zone opening) leaves it as it is, and ``sync`` is called for all
    of them.  Identity is enough: a new scan is always a new mapping.
    """

    def __init__(self) -> None:
        self._last: object = None

    def changed(self, zones: object) -> bool:
        if zones is self._last:
            return False
        self._last = zones
        return True
