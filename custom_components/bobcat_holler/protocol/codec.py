"""Command encoding and panel-message parsing (the ASCII layer inside a frame).

Client -> panel payload::   <command text> [NUL]
Panel -> client payload::   ' ' <part> [';' <part> ...]      (leading space is part of the frame)

A *part* is one of:

* a response   ``='A``  or  ``='A,<sid>,<cid>,<field>,<field>...``
* a rejection  ``='A:0,"<E>@<P>"``  (the panel refuses a query whose reply would be over ~1 KB; it
  carries no sid/cid)
* a push       ``<partition>P=s,"<value>"``  /  ``<partition>S=s,"<value>"``

Fields are comma separated; a field in double quotes may itself contain commas,
semicolons and carriage returns.  Numeric unquoted fields are returned as ``int``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .errors import FramingError

_PUSH_RE = re.compile(r'^(\d)([A-Za-z])=s,"(.*)"$', re.DOTALL)
_REJECT_RE = re.compile(r'^=\'A:0,"(\d+)@(\d+)"$')
_SIDCID_RE = re.compile(r"#(\d+)#(\d+)")
_INT_RE = re.compile(r"^-?\d+$")

Field = int | str


def encode_command(text: str, *, terminate: bool = True) -> bytes:
    """ASCII-encode a command, optionally NUL-terminated (it is omitted on message 0)."""
    if not text.isascii() or "\x00" in text:
        raise ValueError("command must be NUL-free ASCII")
    return text.encode("ascii") + (b"\x00" if terminate else b"")


def command_ids(text: str) -> tuple[int, int] | None:
    """The ``(sid, cid)`` pair a command carries (``...#<sid>#<cid>...``), if any.

    The panel echoes this pair in its response; commands without one get a bare ack.
    """
    m = _SIDCID_RE.search(text)
    return (int(m.group(1)), int(m.group(2))) if m else None


@dataclass(frozen=True)
class Response:
    """A reply to a command.  ``sid``/``cid`` are ``None`` for a bare ack (``='A``)."""

    sid: int | None
    cid: int | None
    fields: tuple[Field, ...] = ()


@dataclass(frozen=True)
class Rejected:
    """``='A:0,"<E>@<P>"``: the panel refused a query (its reply would have been over ~1 KB).

    There is no sid/cid, so the reply cannot be matched to a request by id.  ``code`` is E and
    ``position`` is P, kept as the digit strings the panel sent.
    """

    code: str
    position: str


@dataclass(frozen=True)
class Push:
    """An unsolicited state push, e.g. ``0P=s,"1DR."`` -> kind ``P``, value ``1DR.``."""

    partition: int
    kind: str
    value: str


@dataclass(frozen=True)
class Unknown:
    """A part that matches no known shape (kept, never dropped silently)."""

    raw: str


Message = Response | Rejected | Push | Unknown


def split_top_level(text: str, sep: str) -> list[str]:
    """Split ``text`` on ``sep`` ignoring separators inside double quotes."""
    parts: list[str] = []
    start = 0
    in_quote = False
    for i, ch in enumerate(text):
        if ch == '"':
            in_quote = not in_quote
        elif ch == sep and not in_quote:
            parts.append(text[start:i])
            start = i + 1
    if in_quote:
        raise FramingError("unterminated quote in panel message")
    parts.append(text[start:])
    return parts


def _parse_field(token: str) -> Field:
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1]
    if _INT_RE.match(token):
        return int(token)
    return token


def _parse_part(part: str) -> Message:
    if part == "='A":
        return Response(None, None)
    m = _REJECT_RE.match(part)
    if m:
        return Rejected(m.group(1), m.group(2))
    if part.startswith("='A,"):
        tokens = [_parse_field(t) for t in split_top_level(part[4:], ",")]
        if len(tokens) >= 2 and isinstance(tokens[0], int) and isinstance(tokens[1], int):
            return Response(tokens[0], tokens[1], tuple(tokens[2:]))
        return Unknown(part)
    m = _PUSH_RE.match(part)
    if m:
        return Push(int(m.group(1)), m.group(2), m.group(3))
    return Unknown(part)


def parse_payload(payload: bytes) -> list[Message]:
    """Parse one decrypted panel->client payload (inner header already removed)."""
    text = payload.decode("latin-1")
    if text.startswith(" "):
        text = text[1:]
    if not text:
        raise FramingError("empty panel message")
    return [_parse_part(p) for p in split_top_level(text, ";") if p]


def split_record(value: str) -> list[str]:
    """Split a ``~``-delimited sub-record (e.g. a zone descriptor)."""
    return value.split("~")


@dataclass(frozen=True)
class PartitionState:
    """Decoded partition push value.

    Layout: ``<partition digit> [<marker><n>] <2-letter state> [<|><countdown>] [flag chars]``.
    Observed on a real panel: ``1DR.`` (ready), ``1$11ST>60`` (exit delay, 60 s left),
    ``1$14ST<30`` (entry delay, 30 s left), ``1&1ST@A`` (burglary alarm), ``1$9  DR.`` (disarmed
    by a key fob: the marker is followed by padding spaces), ``1DN.:@A`` (disarmed, alarm still in
    memory).  ``raw`` is always preserved; what the flags mean is for the
    interpretation layer.
    """

    partition: int
    state: str  # two letters, case preserved: DR, Dn, DN, ST, AW ...
    countdown: int | None  # seconds remaining in an exit or entry delay
    transient: int | None  # the number after the ``$``/``&`` marker
    flags: str  # trailing characters after state/countdown (e.g. ``.``, ``.!``, ``@A``)
    raw: str = field(compare=False)
    countdown_kind: str | None = None  # ``exit`` (``>``) or ``entry`` (``<``)
    marker: str | None = None  # ``$`` (event) or ``&`` (alarm)


# Flag characters can come before the countdown too: ``1&1AW=<30`~`` (an exit error: the ``=`` flag,
# then the 30 s countdown).  They are joined with the trailing ones.
_PART_STATE_RE = re.compile(
    r"^(\d)(?:([$&])(\d+)\s*)?([A-Za-z]{2})(?:([^<>\d\s]*?)([<>])(\d+))?(.*)$", re.DOTALL
)
_COUNTDOWN_KINDS = {">": "exit", "<": "entry"}


def parse_partition_state(value: str) -> PartitionState | None:
    """Decode the value of a ``P`` push; ``None`` if it has an unrecognised shape."""
    m = _PART_STATE_RE.match(value)
    if not m:
        return None
    return PartitionState(
        partition=int(m.group(1)),
        state=m.group(4),
        countdown=int(m.group(7)) if m.group(7) is not None else None,
        transient=int(m.group(3)) if m.group(3) is not None else None,
        flags=(m.group(5) or "") + m.group(8),
        raw=value,
        countdown_kind=_COUNTDOWN_KINDS.get(m.group(6) or ""),
        marker=m.group(2),
    )
