"""Typed runtime data for a config entry."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry

from .panel import PanelClient


class StoredCode:
    """Holds the decrypted alarm code in memory and never reveals it by accident."""

    __slots__ = ("_code",)

    def __init__(self, code: str) -> None:
        self._code = code

    def reveal(self) -> str:
        return self._code

    def __repr__(self) -> str:
        return "StoredCode(<redacted>)"

    __str__ = __repr__


@dataclass
class BobcatHollerData:
    """Per-entry runtime state."""

    client: PanelClient
    code: StoredCode | None  # None when the user chose to enter the code each time
    mac: str | None = None  # the panel's hardware address, when it could be found


type BobcatHollerConfigEntry = ConfigEntry[BobcatHollerData]
