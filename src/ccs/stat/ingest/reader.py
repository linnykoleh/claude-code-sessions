"""Reads a JSONL transcript as records, fast. Lines are read as bytes, and the kinds of lines ccs stat never uses are
skipped by their first bytes before any JSON is decoded: request bodies, file snapshots, and the lines that hold
prompt text or account ids (last-prompt, session-owner), which are therefore never parsed at all."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

# Claude Code writes compact JSON, and these record kinds start their line with their type.
SKIP_PREFIXES: tuple[bytes, ...] = (
    b'{"type":"api-request',  # api-request, api-request-blob, api-request-shape
    b'{"type":"file-history',  # file-history-snapshot, file-history-delta
    b'{"type":"session-owner"',
    b'{"type":"last-prompt"',
    b'{"type":"queue-operation"',
    b'{"type":"atis-latch"',
    b'{"type":"isolation-latch"',
    b'{"type":"tools-used"',
    b'{"type":"mode"',
)

_ATTACHMENT = b'"type":"attachment"'
_HOOK_ERROR = b"hook_non_blocking_error"
# Attachment lines are kept only for hook errors. Their top-level type sits before or after the payload, so only
# the ends of a line are searched before decoding: searching whole lines costs about as much as decoding the lines
# it saves. An attachment whose type sits elsewhere is decoded and then dropped.
_END = 1024


def iter_records(path: Path, start: int = 0) -> Iterator[tuple[int, dict]]:
    """(offset just after the line, record) for each JSON object line from byte `start` on. Broken lines, the kinds
    above and attachments other than hook errors are skipped. A last line without its newline is still being
    written, so reading stops before it."""
    loads = json.loads
    offset = start
    with open(path, "rb") as f:
        if start:
            f.seek(start)
        for line in f:
            if not line.endswith(b"\n"):
                return
            offset += len(line)
            if line.startswith(SKIP_PREFIXES) or _is_plain_attachment(line):
                continue
            try:
                record = loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(record, dict) and (record.get("type") != "attachment" or _HOOK_ERROR in line):
                yield offset, record


def _is_plain_attachment(line: bytes) -> bool:
    if line.find(_ATTACHMENT, 0, _END) < 0 and line.find(_ATTACHMENT, -_END) < 0:
        return False
    return _HOOK_ERROR not in line
