"""Exceptions raised by the protocol layer."""

from __future__ import annotations


class ProtocolError(Exception):
    """Base class for all protocol-layer errors."""


class FramingError(ProtocolError):
    """The byte stream is malformed or out of sync; the session must be dropped."""


class HandshakeError(ProtocolError):
    """The discovery/enrollment handshake failed."""


class HandshakeTimeout(HandshakeError):
    """No (valid) reply from a panel before the deadline."""


class SessionError(ProtocolError):
    """The TCP session failed or was closed by the panel."""


class CommandTimeout(SessionError):
    """A command received no response in time."""
