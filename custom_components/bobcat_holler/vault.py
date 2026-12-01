"""Encrypted storage for the alarm code.

The panel checks the user code on every disarm, so unattended automations need the integration
to be able to recover it.  Storing it in plain text in the config entry would copy it into every
copy of ``core.config_entries`` (diagnostics, support pastes, backups).  Instead the entry holds a
Fernet token (AES-128-CBC + HMAC-SHA256, authenticated) and the key lives in its own file in
``.storage`` (created with private 0600 permissions).

What this does and does not protect -- stated plainly because it is easy to overclaim:

* It protects against the common leaks: the config entry file/diagnostics being shared.
* It does NOT protect against someone who has the whole Home Assistant host or a *full* backup
  that includes ``.storage/bobcat_holler.key``: the key has to be readable by this process for
  unattended operation, so anything that can read the process's files can read the code.  Use
  host disk encryption and protect backups.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import CONF_CODE, DOMAIN

_LOGGER = logging.getLogger(__name__)

KEY_STORAGE_KEY = "bobcat_holler.key"
STORAGE_VERSION = 1
_TOKEN_PREFIX = "f1:"

_VAULT: HassKey[CodeVault] = HassKey("bobcat_holler_vault")
_LOCK: HassKey[asyncio.Lock] = HassKey("bobcat_holler_vault_lock")


class CodeDecryptError(Exception):
    """The stored code cannot be decrypted (key lost, replaced, or token tampered with)."""


class CodeVault:
    """Encrypts/decrypts the alarm code with a locally-held key."""

    def __init__(self, store: Store[dict[str, Any]], key: bytes) -> None:
        self._store = store
        self._fernet = Fernet(key)

    @classmethod
    async def async_load(cls, hass: HomeAssistant) -> CodeVault:
        """Load the key, creating (and persisting) one on first use."""
        store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, KEY_STORAGE_KEY, private=True, atomic_writes=True
        )
        data = await store.async_load()
        if data and isinstance(data.get("key"), str):
            try:
                return cls(store, data["key"].encode())
            except ValueError:
                _LOGGER.warning(
                    "The stored encryption key is unreadable; a new one is being created. "
                    "Stored alarm codes will have to be re-entered."
                )
        key = Fernet.generate_key()
        await store.async_save({"key": key.decode()})
        return cls(store, key)

    def encrypt(self, code: str) -> str:
        """Return a self-describing token for ``code``."""
        return _TOKEN_PREFIX + self._fernet.encrypt(code.encode()).decode()

    def decrypt(self, token: str) -> str:
        """Return the code for ``token`` or raise :class:`CodeDecryptError`."""
        if not isinstance(token, str) or not token.startswith(_TOKEN_PREFIX):
            raise CodeDecryptError("unrecognised code format")
        try:
            return self._fernet.decrypt(token[len(_TOKEN_PREFIX) :].encode()).decode()
        except (InvalidToken, ValueError) as err:
            raise CodeDecryptError("cannot decrypt the stored code") from err

    async def async_remove_key(self) -> None:
        """Delete the key file (used when the last config entry is removed)."""
        await self._store.async_remove()


async def async_get_vault(hass: HomeAssistant) -> CodeVault:
    """Return the shared vault, loading it once."""
    lock = hass.data.setdefault(_LOCK, asyncio.Lock())
    async with lock:
        if (vault := hass.data.get(_VAULT)) is None:
            vault = hass.data[_VAULT] = await CodeVault.async_load(hass)
        return vault


def forget_vault(hass: HomeAssistant) -> None:
    """Drop the cached vault (after the key file was removed)."""
    hass.data.pop(_VAULT, None)


async def async_drop_key_if_unused(hass: HomeAssistant) -> bool:
    """Delete the encryption key when no config entry holds a stored code any more.

    This is what lets a user who suspects a compromise switch to "ask each time": the stored code
    and the key that protected it are both gone, and storing a code again starts from a new key.
    The key file is removed without being created or read first.  Returns whether it was removed.
    """
    entries = hass.config_entries.async_entries(DOMAIN, include_ignore=True)
    if any(CONF_CODE in entry.data for entry in entries):
        return False
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):
        forget_vault(hass)
        store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, KEY_STORAGE_KEY, private=True, atomic_writes=True
        )
        await store.async_remove()
    return True
