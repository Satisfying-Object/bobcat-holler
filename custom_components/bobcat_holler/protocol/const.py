"""Wire constants for the panel protocol."""

from __future__ import annotations

DISCOVERY_GROUP = "239.255.255.250"
DISCOVERY_PORT = 2562
SESSION_PORT = 55000

IDENTITY_LEN = 6
BLOCK = 16

# Discovery key/IV perturbation table, indexed by ``client_octet & 3``.
# Each entry is ``(iv_index, key_index)``: the octet is *set* into ``iv[iv_index]``
# and *XORed* into ``key[key_index]``.
DISCOVERY_ADDRESS_MIX: tuple[tuple[int, int], ...] = ((3, 7), (6, 3), (12, 9), (14, 11))

# Discovery packet markers (first two plaintext bytes).
MARKER_CHALLENGE = b"\x1f\x00"
MARKER_BIND = b"\x1f\x01"

# Session limits.
MAX_FRAME_BLOCKS = 255  # the wire header carries the block count in a single byte
