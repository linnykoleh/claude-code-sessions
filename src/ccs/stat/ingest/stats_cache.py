"""Imports the daily totals of Claude Code's `stats-cache.json` (what `/usage` shows) into the archive. Claude Code
rewrites the file from its current transcripts, so days whose transcripts were cleaned up can vanish from it; the
archive keeps them. Copies saved by hand into the imports folder (`stats-cache*.json`) are read like the live
file, which brings back days that a rewrite has already dropped.

Only versions 4 and 5 are understood; any other file is skipped. A day's numbers are merged from every source and
from what the archive already holds, taking the larger value of each (per model for the tokens), so a day is never
lost and a count never lowered. A day or a value that no source gives stays empty (NULL), which is not zero.

What `tokens` counts depends on `tokens_version` (`dailyModelTokensVersion` of the file, 4 when it has none): in 4
it is input plus output, from 5 on cache tokens too. When two sources give a day's tokens in different versions,
the higher version's `tokens_by_model` is kept whole (the numbers are not comparable per model); within one version
the larger value per model is taken."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

from .store import Store

STATS_FILE = "stats-cache.json"
SUPPORTED_VERSIONS = (4, 5)
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_ACTIVITY_FIELDS = {"messages": "messageCount", "sessions": "sessionCount", "tool_calls": "toolCallCount"}

# A day as the numbers of one source: the three counts, {model: tokens} and the token version; None when unknown.
Day = dict[str, Any]


def import_stats_cache(store: Store, config_dir: Path, imports_dir: Path) -> int:
    """Merges the days of the live file and of the copies in `imports_dir` into the archive and returns how many
    days were added or changed. Updates the coverage of `stats_cache`: from the first to the last day it has, each
    represented by noon UTC so that it falls on the same date in nearly every time zone."""
    known = _archived_days(store)
    merged = {day: dict(values) for day, values in known.items()}
    for path in _sources(config_dir, imports_dir):
        for day, values in _days(path):
            _merge(merged.setdefault(day, _empty()), values)
    changed = [day for day in sorted(merged) if merged[day] != known.get(day)]
    with store.transaction():
        store.upsert_rows("stats_cache_days", (_row(day, merged[day]) for day in changed))
        first, last = store.conn.execute("SELECT MIN(day), MAX(day) FROM stats_cache_days").fetchone()
        store.set_coverage("stats_cache", _noon(first), _noon(last))
    return len(changed)


def _sources(config_dir: Path, imports_dir: Path) -> list[Path]:
    try:
        copies = sorted(imports_dir.glob("stats-cache*.json"))
    except OSError:
        copies = []
    return [config_dir / STATS_FILE, *copies]


def _days(path: Path) -> Iterator[tuple[str, Day]]:
    """The days of one file that gives at least one number, from a version that is understood."""
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):  # missing, unreadable or not JSON
        return
    if not isinstance(data, dict) or data.get("version") not in SUPPORTED_VERSIONS:
        return
    token_version = data.get("dailyModelTokensVersion")
    token_version = token_version if _is_count(token_version) and token_version > 0 else 4
    for entry in _entries(data, "dailyActivity"):
        counts = {column: _count(entry.get(field)) for column, field in _ACTIVITY_FIELDS.items()}
        if any(value is not None for value in counts.values()):
            yield entry["date"], {**_empty(), **counts}
    for entry in _entries(data, "dailyModelTokens"):
        by_model = _by_model(entry.get("tokensByModel"))
        if by_model:  # no valid model count means no number, and no number must not be stored as zero
            yield entry["date"], {**_empty(), "tokens_by_model": by_model, "tokens_version": token_version}


def _entries(data: dict, key: str) -> Iterator[dict]:
    """The dicts of a list in the file that name a day in the form 2026-03-06."""
    entries = data.get(key)
    for entry in entries if isinstance(entries, list) else ():
        if isinstance(entry, dict) and isinstance(entry.get("date"), str) and _is_day(entry["date"]):
            yield entry


def _is_day(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return bool(_DAY.fullmatch(text))


def _is_count(value: object) -> bool:
    """A whole number from zero up that SQLite can store (below 2**63); a bool is not one."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**63


def _count(value: object) -> int | None:
    return value if _is_count(value) else None


def _by_model(value: object) -> dict[str, int] | None:
    """{model: tokens} without the entries that are not a model with a count; None when it is not a mapping (it can
    be empty when no entry is valid)."""
    if not isinstance(value, dict):
        return None
    return {model: tokens for model, tokens in value.items() if model and _is_count(tokens)}


def _empty() -> Day:
    return {"messages": None, "sessions": None, "tool_calls": None, "tokens_by_model": None, "tokens_version": None}


def _merge(into: Day, new: Day) -> None:
    """Merges the numbers of one source into a day. Counts take the larger value. Tokens of one version take the
    larger value per model; tokens of two versions count different things, so the higher version's are kept whole
    and the lower version's are dropped, never mixed per model."""
    for key in ("messages", "sessions", "tool_calls"):
        into[key] = _larger(into[key], new[key])
    if new["tokens_by_model"] is None:
        return
    have, got = into["tokens_version"] or 0, new["tokens_version"] or 0
    if into["tokens_by_model"] is None or got > have:
        into["tokens_by_model"], into["tokens_version"] = dict(new["tokens_by_model"]), new["tokens_version"]
    elif got == have:
        models = into["tokens_by_model"]
        into["tokens_by_model"] = {model: _larger(models.get(model), new["tokens_by_model"].get(model))
                                   for model in models.keys() | new["tokens_by_model"].keys()}


def _larger(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else max(a, b)


def _archived_days(store: Store) -> dict[str, Day]:
    rows = store.conn.execute("SELECT day, messages, sessions, tool_calls, tokens_by_model, tokens_version "
                              "FROM stats_cache_days")
    return {day: {"messages": messages, "sessions": sessions, "tool_calls": tool_calls,
                  "tokens_by_model": None if by_model is None else json.loads(by_model),
                  "tokens_version": version}
            for day, messages, sessions, tool_calls, by_model, version in rows}


def _row(day: str, values: Day) -> dict:
    by_model = values["tokens_by_model"]
    return {
        "day": day,
        "messages": values["messages"],
        "sessions": values["sessions"],
        "tool_calls": values["tool_calls"],
        "tokens": None if by_model is None else sum(by_model.values()),
        "tokens_by_model": None if by_model is None else json.dumps(by_model, sort_keys=True, separators=(",", ":")),
        "tokens_version": values["tokens_version"],
    }


def _noon(day: str | None) -> float | None:
    if day is None:
        return None
    return datetime.combine(date.fromisoformat(day), time(12), UTC).timestamp()
