"""Reads the fields of transcript records for the parser (parse.py, tools.py, events.py). Records come from many
Claude Code versions, so every value is checked before it is used: a value of another type counts as missing, and so
does an integer that SQLite cannot store. Text keeps what UTF-8 can encode (storable)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from .discover import TranscriptFile


_INT_LIMIT = 2**63  # SQLite stores an integer in 64 bits, signed


def storable(text: str) -> str:
    """`text` with '?' for what UTF-8 cannot encode, which SQLite, keeping text as UTF-8, refuses: half of a surrogate
    pair, as JavaScript's JSON writes when a string was cut inside an emoji."""
    return text if text.isascii() else text.encode("utf-8", "replace").decode("utf-8")


def as_text(value: object) -> str | None:
    """A string that is not empty, else None; see storable."""
    return storable(value) if type(value) is str and value else None


def as_int(value: object) -> int | None:
    """An int that SQLite can store, else None; a bool is not one."""
    return value if type(value) is int and -_INT_LIMIT <= value < _INT_LIMIT else None


def as_number(value: object) -> int | float | None:
    """A float, or an int as as_int takes it, else None; a bool is not one."""
    return value if type(value) is float else as_int(value)


def as_dict(value: object) -> dict:
    """A dict, else an empty one, so that a lookup can follow."""
    return value if type(value) is dict else {}


def text_of(content: object) -> str:
    """The text of a message's or a tool_result's content: a string as it is, a list of blocks as its text blocks
    joined by line ends, anything else as ''."""
    if type(content) is str:
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(block["text"] for block in content
                     if isinstance(block, dict) and block.get("type") == "text" and type(block.get("text")) is str)


def session_of(record: dict, tf: TranscriptFile) -> str:
    """The session of a record: its own sessionId, else the one of its file."""
    return as_text(record.get("sessionId")) or tf.session_id


def parse_ts(value: object) -> float | None:
    """Claude Code's timestamp ('2026-11-20T10:00:00.000Z') as UTC epoch seconds; None when there is none."""
    if type(value) is not str:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def record_id(record: dict, path: Path, offset: int) -> str:
    """The record's uuid, else an id made from where the record sits in its file, the same on every read."""
    return as_text(record.get("uuid")) or hashlib.sha1(f"{path}:{offset}".encode()).hexdigest()[:16]
