"""Imports the status-line snapshots that `ccs stat record` appended to `<data>/statusline/YYYY-MM.jsonl` until it was
removed, so an archive keeps the ones it has. Claude Code shows the official 5-hour and 7-day limit percentages only to
the status line, so these snapshots are their only history.

Only the monthly `*.jsonl` files are read; the recorder's `.last.json` and its temporary files sit in the same
folder. Each file is only appended to, so the import resumes where it stopped (the `meta` keys
`snapshots:<file>_inode`, `_offset` and `_head`, see appended.py); a file that was replaced, shortened or rewritten
is read from the start again, which an upsert by (session, time) makes harmless. Of a snapshot only the columns of
`limit_snapshots` are kept; a line without a session id gets the empty one, and a line without a time is skipped."""

from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path

from .appended import Appended, read_appended
from .fields import storable
from .store import Store

_NUMBERS = ("five_hour_pct", "five_hour_resets", "seven_day_pct", "seven_day_resets", "cost_usd", "context_pct")


def import_snapshots(store: Store, statusline_dir: Path) -> int:
    """Upserts the snapshots written since the last import and returns how many were read. Updates the coverage of
    `snapshots`: the first and last snapshot in the archive."""
    try:
        files = sorted(statusline_dir.glob("*.jsonl"))
    except OSError:
        files = []
    read = (read_appended(store, path, f"snapshots:{path.name}") for path in files)
    appended = [found for found in read if found is not None]
    with store.transaction():
        written = store.upsert_rows("limit_snapshots", _rows(appended))
        for found in appended:
            found.remember(store)
        store.set_coverage("snapshots", *store.conn.execute("SELECT MIN(ts), MAX(ts) FROM limit_snapshots").fetchone())
    return written


def _rows(appended: list[Appended]) -> Iterator[dict]:
    return (row for found in appended for record in found.records if (row := _snapshot(record)) is not None)


def _snapshot(record: dict) -> dict | None:
    ts = _number(record.get("ts"))
    if ts is None:
        return None
    session_id, model = record.get("session_id"), record.get("model")
    return {
        "session_id": storable(session_id) if isinstance(session_id, str) else "",
        "ts": ts,
        "model": storable(model) if isinstance(model, str) and model else None,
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
