"""Imports the status-line snapshots that `ccstat record` appends to `<data>/statusline/YYYY-MM.jsonl` into the
archive. Claude Code shows the official 5-hour and 7-day limit percentages only to the status line, so these
snapshots are their only history.

Only the monthly `*.jsonl` files are read; the recorder's `.last.json` and its temporary files sit in the same
folder. Each file is only appended to, so the import resumes where it stopped (`meta['snapshots:<file>']` holds
`<inode>:<offset>`); a file that was replaced or became shorter is read from the start again, which an upsert by
(session, time) makes harmless. Of a snapshot only the columns of `limit_snapshots` are kept; a line without a
session id gets the empty one, and a line without a time is skipped."""

from __future__ import annotations

import math
from pathlib import Path

from .reader import iter_records
from .store import Store

_NUMBERS = ("five_hour_pct", "five_hour_resets", "seven_day_pct", "seven_day_resets", "cost_usd", "context_pct")


def import_snapshots(store: Store, statusline_dir: Path) -> int:
    """Upserts the snapshots written since the last import and returns how many were read. Updates the coverage of
    `snapshots`: the first and last snapshot in the archive."""
    try:
        files = sorted(statusline_dir.glob("*.jsonl"))
    except OSError:
        files = []
    rows: list[dict] = []
    positions: dict[str, str] = {}
    for path in files:
        try:
            stat = path.stat()
            start = _resume_offset(store, path, stat.st_ino, stat.st_size)
            records = list(iter_records(path, start))  # (the offset after the line, the record)
        except OSError:  # removed or unreadable since it was listed
            continue
        rows.extend(row for _, record in records if (row := _snapshot(record)) is not None)
        positions[_key(path)] = f"{stat.st_ino}:{records[-1][0] if records else start}"
    with store.transaction():
        written = store.upsert_rows("limit_snapshots", rows)
        for key, position in positions.items():
            store.meta_set(key, position)
        store.set_coverage("snapshots", *store.conn.execute("SELECT MIN(ts), MAX(ts) FROM limit_snapshots").fetchone())
    return written


def _key(path: Path) -> str:
    return f"snapshots:{path.name}"


def _resume_offset(store: Store, path: Path, inode: int, size: int) -> int:
    inode_text, _, offset_text = (store.meta_get(_key(path)) or "").partition(":")
    try:
        offset = int(offset_text)
    except ValueError:
        return 0
    return offset if inode_text == str(inode) and 0 <= offset <= size else 0


def _snapshot(record: dict) -> dict | None:
    ts = _number(record.get("ts"))
    if ts is None:
        return None
    session_id, model = record.get("session_id"), record.get("model")
    return {
        "session_id": session_id if isinstance(session_id, str) else "",
        "ts": ts,
        "model": model if isinstance(model, str) and model else None,
        **{column: _number(record.get(column)) for column in _NUMBERS},
    }


def _number(value: object) -> float | None:
    """A finite number, else None. Booleans, strings, NaN, infinity and an int too large for a float are not numbers
    here."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None
