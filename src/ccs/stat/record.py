"""`ccs stat record`: keeps one numbers-only snapshot of Claude Code's status-line JSON.

Claude Code hands the official 5-hour and 7-day limit percentages (and its own cost figure) only to the status
line and stores them nowhere, so a snapshot is the only history of them. The status line runs this on every
update, so the module imports only the standard library and `ccs.stat.paths` (never rich, the archive or the
metrics), appends a single line to `<data>/statusline/YYYY-MM.jsonl` and always exits 0: any failure, from
garbage on stdin to a full disk, is swallowed so the status line never notices it.

`CCSTAT_DEBUG` works differently here than in the other commands: `ccs.stat.cli.main` re-raises the exception for
a debugger, but this command only prints one line `ccs stat record: <error>` to stderr and still exits 0, because
a status line that breaks or prints a traceback is worse than a snapshot that is lost.

A snapshot holds ids, times and numbers. The status line also sends paths and a transcript location; they are
dropped on purpose, so nothing here can leak a project name."""

from __future__ import annotations

import json
import math
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from . import paths

STATE_FILE = ".last.json"
MIN_INTERVAL = 60.0  # seconds between snapshots of one session while its limit percentages stay the same
_KEEP_STATE_FOR = 86400.0  # a session quiet for a day is forgotten by the throttle
_MAX_STDIN = 1 << 20  # characters; a real status-line payload is a few KB
_MILLIS_FROM = 1e11  # epoch seconds pass 1e11 only in the year 5138; epoch milliseconds passed it in 1973
_LIMIT_KEYS = ("five_hour_pct", "seven_day_pct")


def _get(data: object, *path: str) -> object:
    """data[path[0]][path[1]]… where anything that is not an object on the way gives None."""
    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _number(value: object) -> int | float | None:
    """A finite number, else None. Booleans, strings, NaN, infinity and an int too large for a float are not numbers
    here."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:  # math.isfinite converts an int to a float first
        return None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _epoch(value: object) -> float | None:
    """UTC epoch seconds from an ISO 8601 string (no zone means UTC), epoch seconds or epoch milliseconds."""
    if isinstance(value, str):
        text = value.strip()
        try:
            value = float(text)
        except ValueError:
            try:
                moment = datetime.fromisoformat(text)
                return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()
            except (ValueError, OverflowError, OSError):
                return None
    number = _number(value)
    if number is None:
        return None
    return float(number / 1000 if number >= _MILLIS_FROM else number)


def snapshot_from_statusline(data: dict, now: float) -> dict | None:
    """The numbers of one status-line update, or None when it names no session. Missing values are None."""
    session_id = _text(data.get("session_id"))
    if session_id is None:
        return None
    model = _get(data, "model")
    model_id = model if isinstance(model, str) else _get(model, "id") or _get(model, "display_name")
    return {
        "ts": now,
        "session_id": session_id,
        "model": _text(model_id),
        "version": _text(data.get("version")),
        "cost_usd": _number(_get(data, "cost", "total_cost_usd")),
        "duration_ms": _number(_get(data, "cost", "total_duration_ms")),
        "api_duration_ms": _number(_get(data, "cost", "total_api_duration_ms")),
        "lines_added": _number(_get(data, "cost", "total_lines_added")),
        "lines_removed": _number(_get(data, "cost", "total_lines_removed")),
        "context_pct": _number(_get(data, "context_window", "used_percentage")),
        "context_size": _number(_get(data, "context_window", "context_window_size")),
        "five_hour_pct": _number(_get(data, "rate_limits", "five_hour", "used_percentage")),
        "five_hour_resets": _epoch(_get(data, "rate_limits", "five_hour", "resets_at")),
        "seven_day_pct": _number(_get(data, "rate_limits", "seven_day", "used_percentage")),
        "seven_day_resets": _epoch(_get(data, "rate_limits", "seven_day", "resets_at")),
    }


def _read_state(path: Path) -> dict:
    """What each session last wrote: {session_id: {ts, five_hour_pct, seven_day_pct}}. A broken file is empty."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _is_throttled(last: object, snapshot: dict, min_interval: float) -> bool:
    """True when the session wrote less than min_interval seconds ago and its limit percentages are unchanged.
    A clock that went backwards never throttles."""
    if not isinstance(last, dict):
        return False
    last_ts = _number(last.get("ts"))
    if last_ts is None or not 0 <= snapshot["ts"] - last_ts < min_interval:
        return False
    return all(last.get(key) == snapshot[key] for key in _LIMIT_KEYS)


def _remember(state_path: Path, state: dict, snapshot: dict) -> None:
    """Best effort: if this fails, the worst case is one extra snapshot later. Two sessions writing at the same
    instant can drop each other's entry, with the same worst case."""
    cutoff = snapshot["ts"] - _KEEP_STATE_FOR
    state = {
        session: last for session, last in state.items()
        if isinstance(last, dict) and (_number(last.get("ts")) or 0) >= cutoff
    }
    state[snapshot["session_id"]] = {"ts": snapshot["ts"], **{key: snapshot[key] for key in _LIMIT_KEYS}}
    temp = state_path.with_name(f"{state_path.name}.{os.getpid()}.tmp")
    try:
        with open(temp, "w", encoding="utf-8", opener=paths.private_opener) as out:
            out.write(json.dumps(state, separators=(",", ":")))
        os.replace(temp, state_path)
    except OSError:
        temp.unlink(missing_ok=True)


def write_snapshot(snapshot: dict, data_dir: Path, *, min_interval: float = MIN_INTERVAL) -> bool:
    """Append the snapshot to `<data>/statusline/YYYY-MM.jsonl` (the month of its UTC `ts`) and return True, or
    skip it and return False when the same session wrote less than `min_interval` seconds ago and neither limit
    percentage changed since. The throttle remembers each session in `<data>/statusline/.last.json`. The folders it
    makes and the files it writes are the person's alone (paths.private_dir, paths.private_opener).

    An OSError from creating the folder or appending the line propagates (nothing was recorded): `main` swallows
    it, a caller that wants to know must catch it. Only the throttle state is best effort and never raises."""
    folder = paths.statusline_dir(data_dir)
    state_path = folder / STATE_FILE
    state = _read_state(state_path)
    if _is_throttled(state.get(snapshot["session_id"]), snapshot, min_interval):
        return False
    line = json.dumps(snapshot, separators=(",", ":"), allow_nan=False) + "\n"
    month = datetime.fromtimestamp(snapshot["ts"], UTC).strftime("%Y-%m")
    paths.private_dir(data_dir)
    paths.private_dir(folder)
    with open(folder / f"{month}.jsonl", "a", encoding="utf-8", opener=paths.private_opener) as out:
        out.write(line)  # one short write on an O_APPEND file: lines of parallel sessions never interleave
    _remember(state_path, state, snapshot)
    return True


def main(argv: list[str]) -> int:
    """Read the status-line JSON from stdin and record it. No flags. Always returns 0 and prints nothing; with
    CCSTAT_DEBUG set, a failure is reported on stderr (still with exit code 0)."""
    try:
        data = json.loads(sys.stdin.read(_MAX_STDIN))
        snapshot = snapshot_from_statusline(data, time.time()) if isinstance(data, dict) else None
        if snapshot is not None:
            write_snapshot(snapshot, paths.data_dir())
    except Exception as error:  # the status line must never notice a failure here
        if os.environ.get("CCSTAT_DEBUG"):
            print(f"ccs stat record: {error}", file=sys.stderr)
    return 0
