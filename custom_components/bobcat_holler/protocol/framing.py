"""Session framing: wire header, IV ratchet, stream reassembly.

Wire frame (both directions)::

    [4-byte header] [AES-128-CBC body, 16-byte blocks]

    header = [checksum, panel_count, client_count, block_count]  (then scrambled)
    block_count = number of 16-byte *body* blocks (frame length = 4 + 16 * block_count)
    checksum = (panel_count + client_count + block_count + last_body_byte) & 0xff

The header bytes are scrambled with other bytes of the frame (see :func:`scramble_header`).
The scramble reads only bytes *outside* the first four, so applying it twice restores the
original.  ``panel_count`` and ``client_count`` are the panel's and the client's running
message counters.

The client->panel direction uses a *ratcheting* IV (see :class:`TxIvRatchet`).  The
panel->client direction uses one constant IV (the ``next_iv`` from the handshake bind).
"""

from __future__ import annotations

from dataclasses import dataclass

from .const import BLOCK, MAX_FRAME_BLOCKS
from .crypto import aes_cbc_decrypt, pkcs7_unpad
from .errors import FramingError

HEADER_LEN = 4
MIN_FRAME = HEADER_LEN + BLOCK  # also the bytes needed before the header can be unscrambled
INNER_HEADER_LEN = 4


def scramble_header(frame: bytearray) -> None:
    """Scramble/unscramble the 4 header bytes of ``frame`` in place (self-inverse)."""
    if len(frame) < MIN_FRAME:  # the scramble reads indices up to 19
        raise FramingError("frame too short for header")
    for i in range(4):
        frame[i] ^= frame[3 * i + 6] ^ frame[14 - 2 * i] ^ frame[19 - 5 * i]


def build_frame(body: bytes, panel_count: int, client_count: int) -> bytes:
    """Assemble a wire frame around an encrypted ``body``."""
    if not body or len(body) % BLOCK:
        raise ValueError("body must be a non-empty multiple of the block size")
    frame = bytearray(HEADER_LEN) + body
    blocks = len(frame) // BLOCK
    if blocks > MAX_FRAME_BLOCKS:
        raise ValueError("frame too large")
    frame[1] = panel_count & 0xFF
    frame[2] = client_count & 0xFF
    frame[3] = blocks
    frame[0] = (frame[1] + frame[2] + frame[3] + frame[-1]) & 0xFF
    scramble_header(frame)
    return bytes(frame)


def _ratchet_step(iv: bytes, offset: int, inner_header: bytes) -> bytes:
    b = bytearray(iv)
    offset &= 0xF
    for j in range(4):
        b[(offset + j) & 0xF] ^= inner_header[j]
    b[(15 - offset) & 0xF] = (b[(15 - offset) & 0xF] + 1) & 0xFF
    return bytes(b)


class TxIvRatchet:
    """The client->panel IV sequence.

    Message 0 is sent under the handshake IV and message 1 reuses it; from then on, after
    message ``n`` (n >= 1) the IV advances by XOR-ing that message's 4 inner-header bytes
    into the IV ring starting at ``(n + 1) mod 16`` and adding one to the byte at the opposite
    end of the ring.
    """

    def __init__(self, initial_iv: bytes) -> None:
        if len(initial_iv) != BLOCK:
            raise ValueError("iv must be 16 bytes")
        self._iv = initial_iv
        self._sent = 0

    @property
    def iv(self) -> bytes:
        """IV to use for the next message."""
        return self._iv

    @property
    def sent(self) -> int:
        """Number of messages sent so far (the next message's index)."""
        return self._sent

    def advance(self, inner_header: bytes) -> None:
        """Call once after sending a message whose inner header was ``inner_header``."""
        if len(inner_header) != INNER_HEADER_LEN:
            raise ValueError("inner header must be 4 bytes")
        n = self._sent
        if n >= 1:
            self._iv = _ratchet_step(self._iv, (n + 1) & 0xF, inner_header)
        self._sent = n + 1


@dataclass(frozen=True)
class Frame:
    """One validated frame off the wire (still encrypted)."""

    panel_count: int
    client_count: int
    raw: bytes

    @property
    def body(self) -> bytes:
        return self.raw[HEADER_LEN:]


class FrameParser:
    """Reassembles frames from an arbitrary TCP byte stream.

    Any structural problem (zero block count, bad checksum) raises :class:`FramingError`:
    the stream cannot be resynchronised, so the caller must drop the connection.
    """

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self._buf += data
        frames: list[Frame] = []
        while len(self._buf) >= MIN_FRAME:
            hdr = bytearray(self._buf[:MIN_FRAME])
            scramble_header(hdr)
            blocks = hdr[3]
            if blocks == 0:
                raise FramingError("zero block count")
            length = HEADER_LEN + blocks * BLOCK  # block_count counts body blocks only
            if len(self._buf) < length:
                break
            raw = bytes(self._buf[:length])
            del self._buf[:length]
            check = (hdr[1] + hdr[2] + hdr[3] + raw[-1]) & 0xFF
            if check != hdr[0]:
                raise FramingError("header checksum mismatch")
            frames.append(Frame(hdr[1], hdr[2], raw))
        return frames

    @property
    def buffered(self) -> int:
        return len(self._buf)


def decode_panel_frame(frame: Frame, key: bytes, iv: bytes) -> bytes:
    """Decrypt a panel->client frame and return its payload (inner header removed)."""
    plain = pkcs7_unpad(aes_cbc_decrypt(key, iv, frame.body))
    if len(plain) < INNER_HEADER_LEN:
        raise FramingError("payload shorter than inner header")
    return plain[INNER_HEADER_LEN:]
