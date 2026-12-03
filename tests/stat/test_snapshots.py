"""The status-line snapshots that `ccs stat record` appends, imported into the archive: once, only the new lines of
each monthly file, and nothing from the other files that sit in the same folder."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta

import pytest

from ccs.stat import paths
from ccs.stat.ingest.appended import HEAD_BYTES
from ccs.stat.ingest.snapshots import import_snapshots
from ccs.stat.record import snapshot_from_statusline, write_snapshot

NOV = datetime(2026, 11, 30, 23, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
COLUMNS = ("session_id, ts, model, five_hour_pct, five_hour_resets, seven_day_pct, seven_day_resets, cost_usd, "
           "context_pct")


@pytest.fixture
def folder():
    return paths.statusline_dir(paths.data_dir())


def count(store):
    return store.conn.execute("SELECT COUNT(*) FROM limit_snapshots").fetchone()[0]


def rows(store):
    return store.conn.execute(f"SELECT {COLUMNS} FROM limit_snapshots ORDER BY ts, session_id").fetchall()


def record(session, at, five=None, seven=None, *, cost=None, context=None, model="claude-opus-5-5"):
    """What the status line does on one update: `ccs stat record` appends the snapshot to the month's file."""
    payload = {"session_id": session, "model": {"id": model}, "version": "2.1.333",
               "workspace": {"current_dir": "/work/secret-project"},
               "cost": {"total_cost_usd": cost}, "context_window": {"used_percentage": context},
               "rate_limits": {"five_hour": {"used_percentage": five, "resets_at": at.timestamp() + 3600},
                               "seven_day": {"used_percentage": seven, "resets_at": at.timestamp() + 86400}}}
    assert write_snapshot(snapshot_from_statusline(payload, at.timestamp()), paths.data_dir(), min_interval=0)


def test_snapshots_are_imported_once(store, folder):
    record("s1", NOV, five=40, seven=10, cost=1.5, context=12.5)
    record("s1", NOV + 5 * MIN, five=45, seven=11, cost=2.0, context=20)
    record("s2", NOV + 90 * MIN, five=3, seven=12)  # December: another monthly file
    stray = json.dumps({"ts": NOV.timestamp(), "session_id": "stray", "five_hour_pct": 99}) + "\n"
    for name in ("2026-11.jsonl.tmp", "stray.tmp", "stray.json"):  # whole snapshot lines, in files that are not months
        (folder / name).write_text(stray)
    assert {p.name for p in folder.iterdir()} >= {".last.json", "2026-11.jsonl", "2026-12.jsonl", "stray.tmp"}

    assert import_snapshots(store, folder) == 3
    assert rows(store) == [
        ("s1", NOV.timestamp(), "claude-opus-5-5", 40, NOV.timestamp() + 3600, 10, NOV.timestamp() + 86400, 1.5, 12.5),
        ("s1", (NOV + 5 * MIN).timestamp(), "claude-opus-5-5", 45, (NOV + 5 * MIN).timestamp() + 3600, 11,
         (NOV + 5 * MIN).timestamp() + 86400, 2.0, 20),
        ("s2", (NOV + 90 * MIN).timestamp(), "claude-opus-5-5", 3, (NOV + 90 * MIN).timestamp() + 3600, 12,
         (NOV + 90 * MIN).timestamp() + 86400, None, None),
    ]
    assert "secret-project" not in "\n".join(store.conn.iterdump())

    assert import_snapshots(store, folder) == 0
    assert count(store) == 3

    store.conn.execute("DELETE FROM limit_snapshots")  # the old lines must not be read again
    record("s1", NOV + 10 * MIN, five=50)
    record("s3", NOV + 120 * MIN, five=1)
    assert import_snapshots(store, folder) == 2
    assert [row[:2] for row in rows(store)] == [("s1", (NOV + 10 * MIN).timestamp()),
                                                 ("s3", (NOV + 120 * MIN).timestamp())]


def test_snapshot_file_that_was_replaced_or_shortened_is_read_from_the_start(store, folder):
    record("s1", NOV, five=40)
    record("s1", NOV + MIN, five=41)
    path = folder / "2026-11.jsonl"
    assert import_snapshots(store, folder) == 2
    old = path.read_bytes()

    replacement = folder / "new.tmp"
    replacement.write_bytes(old)
    os.replace(replacement, path)  # a new inode
    record("s1", NOV + 2 * MIN, five=42)
    assert import_snapshots(store, folder) == 3
    assert count(store) == 3

    path.write_bytes(old.splitlines(keepends=True)[0])  # shorter than the saved offset
    assert import_snapshots(store, folder) == 1
    assert count(store) == 3


def test_snapshot_file_rewritten_in_place_and_grown_past_the_saved_offset_is_read_from_the_start(store, folder):
    def line(at, session="s1"):
        return json.dumps({"ts": at.timestamp(), "session_id": session, "five_hour_pct": 10}) + "\n"

    folder.mkdir(parents=True)
    path = folder / "2026-11.jsonl"
    path.write_text(line(NOV) + line(NOV + MIN))
    inode = path.stat().st_ino
    assert import_snapshots(store, folder) == 2

    # The file is rewritten in place, with another head and more lines than before.
    path.write_text(line(NOV + MIN) + "".join(line(NOV + (n + 2) * MIN) for n in range(5)))
    assert path.stat().st_ino == inode

    assert import_snapshots(store, folder) == 6
    assert count(store) == 7
    assert import_snapshots(store, folder) == 0


def test_snapshots_stay_incremental_when_a_file_grows_past_the_head_window(store, folder):
    record("s1", NOV, five=1)
    assert import_snapshots(store, folder) == 1
    store.conn.execute("DELETE FROM limit_snapshots")  # the old lines must not be read again

    for number in range(1, 41):
        record("s1", NOV + number * MIN, five=number)
    assert (folder / "2026-11.jsonl").stat().st_size > HEAD_BYTES

    assert import_snapshots(store, folder) == 40
    assert count(store) == 40
    store.conn.execute("DELETE FROM limit_snapshots")
    record("s1", NOV + 41 * MIN, five=41)
    assert import_snapshots(store, folder) == 1
    assert count(store) == 1


def test_snapshot_lines_without_a_session_keep_an_empty_id_and_broken_lines_are_skipped(store, folder):
    folder.mkdir(parents=True)
    ts = NOV.timestamp()
    (folder / "2026-11.jsonl").write_text("\n".join([
        json.dumps({"ts": ts, "five_hour_pct": 10, "model": None}),
        json.dumps({"ts": ts + 1, "session_id": "s1", "five_hour_pct": "x", "seven_day_pct": True,
                    "cost_usd": 1e999, "model": 5, "context_pct": 7}),
        json.dumps({"session_id": "s1", "five_hour_pct": 10}),  # no time
        json.dumps({"ts": "soon", "session_id": "s1"}),
        "garbage", "[1]", "",
    ]) + "\n")

    assert import_snapshots(store, folder) == 2
    assert rows(store) == [
        ("", ts, None, 10, None, None, None, None, None),
        ("s1", ts + 1, None, None, None, None, None, None, 7),
    ]


def test_snapshot_unfinished_last_line_is_read_once_it_is_complete(store, folder):
    record("s1", NOV, five=40)
    path = folder / "2026-11.jsonl"
    line = json.dumps({"ts": NOV.timestamp() + 60, "session_id": "s1", "five_hour_pct": 41})
    with path.open("a") as f:
        f.write(line[:20])

    assert import_snapshots(store, folder) == 1
    with path.open("a") as f:
        f.write(line[20:] + "\n")
    assert import_snapshots(store, folder) == 1
    assert count(store) == 2


def test_missing_statusline_folder_imports_nothing_and_records_empty_coverage(tmp_path, store):
    assert import_snapshots(store, tmp_path / "no-statusline") == 0
    assert store.coverage() == {"snapshots": (None, None)}


def test_snapshot_coverage_spans_the_imported_times(store, folder):
    record("s1", NOV + 5 * MIN, five=1)
    record("s2", NOV, five=1)
    import_snapshots(store, folder)
    assert store.coverage() == {"snapshots": (NOV.timestamp(), (NOV + 5 * MIN).timestamp())}
