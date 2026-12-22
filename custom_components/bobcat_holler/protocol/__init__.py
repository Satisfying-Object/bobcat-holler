"""Async client for the panel protocol (no Home Assistant imports)."""

from __future__ import annotations

from . import commands
from .codec import (
    PartitionState,
    Push,
    Rejected,
    Response,
    Unknown,
    parse_partition_state,
    parse_payload,
    split_record,
)
from .commands import Command
from .discovery import Bind, DiscoveryCodec, handshake, run_handshake, scan
from .errors import (
    CommandTimeout,
    FramingError,
    HandshakeError,
    HandshakeTimeout,
    ProtocolError,
    QueryRejected,
    SessionError,
)
from .options import PartitionOptions, parse_partition_options
from .session import Session

__all__ = [
    "Bind",
    "Command",
    "CommandTimeout",
    "DiscoveryCodec",
    "FramingError",
    "HandshakeError",
    "HandshakeTimeout",
    "PartitionOptions",
    "PartitionState",
    "ProtocolError",
    "Push",
    "QueryRejected",
    "Rejected",
    "Response",
    "Session",
    "SessionError",
    "Unknown",
    "commands",
    "handshake",
    "parse_partition_options",
    "parse_partition_state",
    "parse_payload",
    "run_handshake",
    "scan",
    "split_record",
]
