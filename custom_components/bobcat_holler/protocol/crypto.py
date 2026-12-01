"""Primitive crypto used by the panel protocol.

Everything here is AES-128-CBC with *manual* PKCS7 padding (the protocol pads by hand and
hands the cipher block-aligned data), plus the derivation of the discovery-phase key/IV.

The discovery key and IV come from fixed index formulas, then are perturbed by two
per-exchange values -- the last octet of the *client's own IPv4 address* (``client_octet``) and
a one-byte running value (``chain_byte``) taken from the previous packet.
"""

from __future__ import annotations

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import BLOCK, DISCOVERY_ADDRESS_MIX
from .errors import FramingError

BASE_KEY: bytes = bytes((((5 - i) * (2 * i + 7)) ^ (2 * i)) & 0xFF for i in range(16))
BASE_IV: bytes = bytes(((i * i) ^ (3 - i)) & 0xFF for i in range(16))


def discovery_key_iv(client_octet: int, chain_byte: int = 0) -> tuple[bytes, bytes]:
    """Return the discovery ``(key, iv)`` for a client whose IPv4 ends in ``client_octet``.

    ``client_octet`` of 0 applies no address perturbation (kept for completeness/tests).
    """
    key = bytearray(BASE_KEY)
    iv = bytearray(BASE_IV)
    client_octet &= 0xFF
    if client_octet:
        iv_idx, key_idx = DISCOVERY_ADDRESS_MIX[client_octet & 3]
        iv[iv_idx] = client_octet
        key[key_idx] ^= client_octet
    chain_byte &= 0xFF
    iv[0] ^= chain_byte
    key[13] ^= chain_byte
    return bytes(key), bytes(iv)


def aes_cbc_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    """AES-128-CBC encrypt block-aligned ``data`` (no padding added)."""
    if len(data) % BLOCK:
        raise ValueError("data must be block aligned")
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(data) + enc.finalize()


def aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    """AES-128-CBC decrypt block-aligned ``data`` (padding is *not* removed)."""
    if len(data) % BLOCK:
        raise ValueError("data must be block aligned")
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return dec.update(data) + dec.finalize()


def pkcs7_pad(data: bytes, block: int = BLOCK) -> bytes:
    """PKCS7-pad ``data`` (always adds 1..block bytes)."""
    n = block - (len(data) % block)
    return data + bytes([n]) * n


def pkcs7_unpad(data: bytes, block: int = BLOCK) -> bytes:
    """Strictly remove PKCS7 padding; raise :class:`FramingError` if it is invalid."""
    if not data or len(data) % block:
        raise FramingError("bad padded length")
    n = data[-1]
    if not 1 <= n <= block or data[-n:] != bytes([n]) * n:
        raise FramingError("bad PKCS7 padding")
    return data[:-n]
