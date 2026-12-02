"""Imports Claude Code's prompt history, `<config>/history.jsonl`, into the archive. It is the only record of
activity between the older transcripts that Claude Code cleans up and the ones that are still on disk.

An entry keeps its time, project and session, and its kind: a prompt, a slash command (with the command's name) or
a `!` shell command. The text of an entry is never stored, not even the arguments of a command: its id is only a
hash of it. A first word that is not shaped like a command name, such as a pasted path, makes the entry a prompt.

The file is only appended to, so the import resumes at the byte where the last one stopped
(`meta['history_offset']`, valid for the file `meta['history_inode']`). A file that was replaced or became shorter
is read from the start again; the ids make that harmless."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

from .reader import iter_records
from .store import Store

HISTORY_FILE = "history.jsonl"
_COMMAND_NAME = re.compile(r"/[\w.:-]{1,64}")
_MAX_EPOCH = 1e11  # seconds; a larger time is in the wrong unit or garbage, and no date can be made of it


def import_history(store: Store, config_dir: Path) -> int:
    """Stores the entries written to history.jsonl since the last import and returns how many there were. Updates
    the coverage of `history`: the first and last entry in the archive."""
    rows, position = _read_new_entries(store, config_dir / HISTORY_FILE)
    with store.transaction():
        written = store.upsert_rows("history_entries", rows)
        if position is not None:
            store.meta_set("history_inode", str(position[0]))
            store.meta_set("history_offset", str(position[1]))
        store.set_coverage("history", *store.conn.execute("SELECT MIN(ts), MAX(ts) FROM history_entries").fetchone())
    return written


def _read_new_entries(store: Store, path: Path) -> tuple[list[dict], tuple[int, int] | None]:
    """The new entries of the file and the (inode, offset) to resume from, or no position when it cannot be read."""
    try:
        stat = path.stat()
        start = _resume_offset(store, stat.st_ino, stat.st_size)
        records = list(iter_records(path, start))  # (the offset after the line, the record)
    except OSError:  # no history yet, or one that cannot be read
        return [], None
    rows = [row for _, record in records if (row := _entry(record)) is not None]
    return rows, (stat.st_ino, records[-1][0] if records else start)


def _resume_offset(store: Store, inode: int, size: int) -> int:
    try:
        offset = int(store.meta_get("history_offset") or "")
    except ValueError:
        return 0
    return offset if store.meta_get("history_inode") == str(inode) and 0 <= offset <= size else 0


def _entry(record: dict) -> dict | None:
    """The archive row of one history line, or None when it has no text or time."""
    display, stamp = record.get("display"), record.get("timestamp")
    ts = _epoch(stamp)
    if not isinstance(display, str) or ts is None:
        return None
    session_id, project = record.get("sessionId"), record.get("project")
    kind, name = _classify(display)
    digest = hashlib.sha1(f"{stamp}|{session_id}|{display}".encode(errors="surrogatepass")).hexdigest()
    return {
        "id": digest[:16],
        "ts": ts,
        "project": project if isinstance(project, str) else None,
        "session_id": session_id if isinstance(session_id, str) else None,
        "kind": kind,
        "name": name,
    }


def _classify(display: str) -> tuple[str, str | None]:
    text = display.lstrip()
    if text.startswith("/"):
        word = text.split(None, 1)[0]
        if _COMMAND_NAME.fullmatch(word):
            return "slash", word
    elif text.startswith("!"):
        return "bang", None
    return "prompt", None


def _epoch(milliseconds: object) -> float | None:
    """Epoch seconds from the epoch milliseconds of an entry; None for anything else."""
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, int | float):
        return None
    try:
        seconds = milliseconds / 1000
    except OverflowError:  # an int too large for a float
        return None
    return seconds if math.isfinite(seconds) and 0 <= seconds < _MAX_EPOCH else None
