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


class QueryRejected(CommandTimeout):
    """The panel refused a query instead of answering it (``='A:0,"<E>@<P>"``).

    Seen when the reply would be larger than about 1 KB.  ``code`` is E (always 17 so far) and
    ``position`` is P, a number that changes from reply to reply and means nothing.  The session is
    fine and stays usable; asking for less data in one query works.

    A :class:`CommandTimeout` on purpose: every handler written for an unanswered query treats a
    refusal the same way, only sooner.  Code that can do better (split the query) catches this
    class first.  It is set on the request's future, so it never goes through the ghost logic that
    a real timeout does.
    """

    def __init__(self, code: str, position: str, command: str = "") -> None:
        self.code = code
        self.position = position
        suffix = f" to {command}" if command else ""
        super().__init__(f"panel rejected the query{suffix} (A:0,{code}@{position})")
