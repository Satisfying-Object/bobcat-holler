"""Finding the panel's hardware (MAC) address (no Home Assistant imports).

The panel's protocol never reports its own MAC address, so it is read from the host's
neighbor (ARP) table.  That only works when the panel is on the same network segment, which
the integration needs anyway, and on a Linux host; anywhere else the lookup quietly finds
nothing and the MAC is simply not shown.
"""

from __future__ import annotations

import re
from pathlib import Path

ARP_TABLE = Path("/proc/net/arp")
_MAC = re.compile(r"^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$")
_ARP_COMPLETE = 0x2  # the kernel's "entry is complete" flag


def parse_arp(table: str, host: str) -> str | None:
    """The MAC address ``table`` (the text of ``/proc/net/arp``) has for ``host``, if complete."""
    for line in table.splitlines()[1:]:  # the first line is the header
        fields = line.split()
        if len(fields) < 4 or fields[0] != host:
            continue
        try:
            complete = int(fields[2], 16) & _ARP_COMPLETE
        except ValueError:
            continue
        mac = fields[3].lower()
        if complete and _MAC.match(mac) and mac != "00:00:00:00:00:00":
            return mac
    return None


def arp_lookup(host: str, path: Path = ARP_TABLE) -> str | None:
    """Blocking: the MAC address of ``host`` from the neighbor table, or ``None``."""
    try:
        return parse_arp(path.read_text(), host)
    except OSError:
        return None
