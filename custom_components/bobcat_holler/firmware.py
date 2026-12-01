"""The panel's firmware string: a hex product id and a version (no Home Assistant imports).

The panel answers the version query with ``"DE 06.00225"``.  It is split on the space:
the first part is read as a hexadecimal PRODUCT ID (here ``DE``) and the rest is the VERSION
(``06.00225``).  The id cannot be mapped to a model name yet, so it is only a fingerprint:
it is shown so that reports from other panels can build that mapping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PRODUCT_ID = re.compile(r"[0-9A-Fa-f]{1,4}")


@dataclass(frozen=True, slots=True)
class Firmware:
    """What the panel reported, split on the space."""

    raw: str
    product_id: str | None  # hex, upper case (``DE``); None when the string has no such part
    version: str  # ``06.00225``; the whole string when it could not be split


def parse_firmware(text: str | None) -> Firmware | None:
    """Split ``"DE 06.00225"``; ``None`` for a missing or empty string.

    A string that does not look like ``<hex id> <version>`` is kept whole as the version rather
    than guessed at.
    """
    if text is None or not text.strip():
        return None
    raw = text.strip()
    parts = raw.split()
    if len(parts) >= 2 and _PRODUCT_ID.fullmatch(parts[0]):
        return Firmware(raw=raw, product_id=parts[0].upper(), version=" ".join(parts[1:]))
    return Firmware(raw=raw, product_id=None, version=raw)
