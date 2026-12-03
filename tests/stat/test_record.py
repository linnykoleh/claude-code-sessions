"""Tests for `ccs stat record`: the status-line recorder that keeps numbers only and never fails the status line."""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ccs.stat import paths
from ccs.stat.record import main, snapshot_from_statusline, write_snapshot

SRC = Path(__file__).resolve().parents[2] / "src"
NOW = 1_796_000_000.0  # 2026-11-30 in UTC


def statusline_payload(**overrides) -> dict:
    """What Claude Code sends to a status line, with paths and text a recorder must not keep."""
    data = {
        "session_id": "11111111-aaaa-bbbb-cccc-222222222222",
        "transcript_path": "/Users/someone/.claude/projects/-Users-someone-secret-app/1111.jsonl",
        "cwd": "/Users/someone/secret-app",
        "model": {"id": "claude-opus-5-5", "display_name": "Opus 5.5"},
        "workspace": {"current_dir": "/Users/someone/secret-app", "project_dir": "/Users/someone/secret-app"},
        "version": "2.1.333",
        "cost": {
            "total_cost_usd": 1.2345,
            "total_duration_ms": 600_000,
            "total_api_duration_ms": 120_000,
            "total_lines_added": 40,
            "total_lines_removed": 7,
        },
        "context_window": {"context_window_size": 200_000, "used_percentage": 37.5},
        "rate_limits": {
            "five_hour": {"used_percentage": 21.0, "resets_at": 1_796_003_600},
            "seven_day": {"used_percentage": 64.0, "resets_at": 1_796_400_000},
        },
    }
    data.update(overrides)
    return data


def snapshot(session: str = "s1", ts: float = NOW, five_hour: float | None = 10.0, seven_day: float | None = 20.0):
    return {"ts": ts, "session_id": session, "five_hour_pct": five_hour, "seven_day_pct": seven_day}


def lines_of(data_dir: Path) -> list[dict]:
    rows = []
    for file in sorted(paths.statusline_dir(data_dir).glob("*.jsonl")):
        rows += [json.loads(line) for line in file.read_text().splitlines()]
    return rows


def test_snapshot_keeps_numbers_and_drops_paths():
    snap = snapshot_from_statusline(statusline_payload(), NOW)

    assert snap == {
        "ts": NOW,
        "session_id": "11111111-aaaa-bbbb-cccc-222222222222",
        "model": "claude-opus-5-5",
        "version": "2.1.333",
        "cost_usd": 1.2345,
        "duration_ms": 600_000,
        "api_duration_ms": 120_000,
        "lines_added": 40,
        "lines_removed": 7,
        "context_pct": 37.5,
        "context_size": 200_000,
        "five_hour_pct": 21.0,
        "five_hour_resets": 1_796_003_600.0,
        "seven_day_pct": 64.0,
        "seven_day_resets": 1_796_400_000.0,
    }
    text = json.dumps(snap)
    assert "secret-app" not in text and "/Users" not in text and ".jsonl" not in text


def test_missing_rate_limits_give_nulls():
    payload = statusline_payload()
    del payload["rate_limits"]
    snap = snapshot_from_statusline(payload, NOW)
    assert snap is not None
    for key in ("five_hour_pct", "five_hour_resets", "seven_day_pct", "seven_day_resets"):
        assert snap[key] is None
    assert snap["cost_usd"] == 1.2345

    bare = snapshot_from_statusline({"session_id": "s"}, NOW)
    assert bare is not None and bare["session_id"] == "s" and bare["ts"] == NOW
    assert [k for k, v in bare.items() if v is not None] == ["ts", "session_id"]
    assert len(bare) == 15


def test_a_status_line_without_a_session_gives_no_snapshot():
    assert snapshot_from_statusline({"cost": {"total_cost_usd": 1}}, NOW) is None
    assert snapshot_from_statusline({"session_id": ""}, NOW) is None
    assert snapshot_from_statusline({"session_id": 7}, NOW) is None


def test_odd_values_become_nulls_instead_of_errors():
    payload = statusline_payload(
        model="claude-sonnet-5-5",
        cost={
            "total_cost_usd": "free",
            "total_duration_ms": True,
            "total_api_duration_ms": 10**400,  # an int too large for a float
            "total_lines_added": float("nan"),
        },
        context_window=[],
        rate_limits={"five_hour": "high", "seven_day": {"used_percentage": float("inf"), "resets_at": "soon"}},
    )
    snap = snapshot_from_statusline(payload, NOW)
    assert snap is not None
    assert snap["model"] == "claude-sonnet-5-5"
    for key in ("cost_usd", "duration_ms", "api_duration_ms", "lines_added", "context_pct", "five_hour_pct",
                "seven_day_pct", "seven_day_resets"):
        assert snap[key] is None
    json.dumps(snap, allow_nan=False)  # a snapshot is always valid JSON


def test_resets_at_accepts_iso_and_epoch_seconds_and_millis():
    instant = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
    expected = instant.timestamp()
    forms = [
        "2026-12-02T15:00:00Z",
        "2026-12-02T15:00:00+00:00",
        "2026-12-02T17:00:00+02:00",
        "2026-12-02T15:00:00.000Z",
        "2026-12-02T15:00:00",  # no zone: UTC
        expected,
        int(expected),
        str(int(expected)),
        str(int(expected * 1000)),  # epoch milliseconds as a numeric string
        int(expected * 1000),
        expected * 1000,
    ]
    for form in forms:
        payload = statusline_payload(rate_limits={"five_hour": {"used_percentage": 1, "resets_at": form}})
        snap = snapshot_from_statusline(payload, NOW)
        assert snap is not None and snap["five_hour_resets"] == pytest.approx(expected), form


@pytest.mark.parametrize(
    "resets_at",
    [
        "10000-01-01T00:00:00Z",
        "0000-01-01T00:00:00Z",
        "2026-13-45T00:00:00Z",
        10**400,
        "9" * 400,
        "1e400",
        float("inf"),
    ],
    ids=["year-10000", "year-0", "month-13", "huge-int", "huge-numeric-string", "overflowing-string", "infinity"],
)
def test_a_resets_at_out_of_range_becomes_null_instead_of_an_error(resets_at):
    payload = statusline_payload(rate_limits={"five_hour": {"used_percentage": 1, "resets_at": resets_at}})
    snap = snapshot_from_statusline(payload, NOW)
    assert snap is not None and snap["five_hour_pct"] == 1 and snap["five_hour_resets"] is None


def test_the_last_representable_iso_moment_is_kept():
    payload = statusline_payload(rate_limits={"five_hour": {"resets_at": "9999-12-31T23:59:59Z"}})
    snap = snapshot_from_statusline(payload, NOW)
    assert snap is not None and snap["five_hour_resets"] == 253_402_300_799.0


def test_a_number_too_large_for_a_float_costs_one_field_not_the_snapshot(tmp_path, monkeypatch, capsys):
    text = json.dumps(statusline_payload()).replace('"total_cost_usd": 1.2345', '"total_cost_usd": 1' + "0" * 400)
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    assert main([]) == 0

    rows = lines_of(tmp_path / "data")
    assert len(rows) == 1 and rows[0]["cost_usd"] is None and rows[0]["lines_added"] == 40
    assert capsys.readouterr() == ("", "")


def test_same_session_within_a_minute_is_throttled_unless_limits_change(tmp_path):
    assert write_snapshot(snapshot(ts=NOW), tmp_path) is True
    assert write_snapshot(snapshot(ts=NOW + 30), tmp_path) is False  # same session, same percentages
    assert write_snapshot(snapshot(ts=NOW + 30, five_hour=11.0), tmp_path) is True  # the 5-hour figure moved
    assert write_snapshot(snapshot(ts=NOW + 31, five_hour=11.0, seven_day=21.0), tmp_path) is True  # the week moved
    assert write_snapshot(snapshot(ts=NOW + 32, five_hour=11.0, seven_day=21.0), tmp_path) is False
    assert write_snapshot(snapshot("s2", ts=NOW + 33, five_hour=11.0, seven_day=21.0), tmp_path) is True  # new session
    assert write_snapshot(snapshot(ts=NOW + 31 + 60, five_hour=11.0, seven_day=21.0), tmp_path) is True  # a minute on

    assert [(r["session_id"], r["ts"]) for r in lines_of(tmp_path)] == [
        ("s1", NOW), ("s1", NOW + 30), ("s1", NOW + 31), ("s2", NOW + 33), ("s1", NOW + 91),
    ]


def test_the_interval_is_a_parameter(tmp_path):
    assert write_snapshot(snapshot(ts=NOW), tmp_path, min_interval=5) is True
    assert write_snapshot(snapshot(ts=NOW + 4), tmp_path, min_interval=5) is False
    assert write_snapshot(snapshot(ts=NOW + 5), tmp_path, min_interval=5) is True


def test_a_clock_that_went_backwards_does_not_silence_a_session(tmp_path):
    assert write_snapshot(snapshot(ts=NOW), tmp_path) is True
    assert write_snapshot(snapshot(ts=NOW - 3600), tmp_path) is True


def test_a_session_without_limits_is_throttled_too(tmp_path):
    assert write_snapshot(snapshot(five_hour=None, seven_day=None), tmp_path) is True
    assert write_snapshot(snapshot(ts=NOW + 10, five_hour=None, seven_day=None), tmp_path) is False
    assert write_snapshot(snapshot(ts=NOW + 20, five_hour=3.0, seven_day=None), tmp_path) is True


def test_snapshots_go_to_the_file_of_their_utc_month(tmp_path):
    late = datetime(2026, 12, 31, 23, 30, tzinfo=UTC).timestamp()
    early = datetime(2027, 1, 1, 0, 30, tzinfo=UTC).timestamp()
    assert write_snapshot(snapshot("a", ts=late), tmp_path)
    assert write_snapshot(snapshot("b", ts=early), tmp_path)

    folder = paths.statusline_dir(tmp_path)
    assert sorted(p.name for p in folder.glob("*.jsonl")) == ["2026-12.jsonl", "2027-01.jsonl"]
    assert json.loads((folder / "2026-12.jsonl").read_text())["session_id"] == "a"
    assert json.loads((folder / "2027-01.jsonl").read_text())["session_id"] == "b"


def test_throttle_state_lives_next_to_the_snapshots_and_a_broken_one_is_ignored(tmp_path):
    assert write_snapshot(snapshot(), tmp_path)
    state = paths.statusline_dir(tmp_path) / ".last.json"
    assert state.is_file()
    assert "s1" in json.loads(state.read_text())

    state.write_text("{not json")
    assert write_snapshot(snapshot(ts=NOW + 1), tmp_path) is True  # state lost: write rather than drop
    assert write_snapshot(snapshot(ts=NOW + 2), tmp_path) is False  # and it is rebuilt


def test_throttle_state_forgets_sessions_that_have_been_quiet_for_a_day(tmp_path):
    assert write_snapshot(snapshot("old", ts=NOW), tmp_path)
    assert write_snapshot(snapshot("new", ts=NOW + 2 * 86400), tmp_path)
    state = json.loads((paths.statusline_dir(tmp_path) / ".last.json").read_text())
    assert list(state) == ["new"]


def test_the_snapshots_and_the_folders_made_for_them_are_the_persons_alone(tmp_path):
    """Under the usual umask, which lets every user read, a data folder and a statusline folder that ccs stat makes are
    0700 and the snapshots and the throttle state 0600; a data folder that is there keeps its mode."""
    def mode(path: Path) -> int:
        return stat.S_IMODE(path.stat().st_mode)

    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    umask = os.umask(0o022)
    try:
        assert write_snapshot(snapshot(), tmp_path / "data")
        assert write_snapshot(snapshot(), shared)
    finally:
        os.umask(umask)

    for data, kept in ((tmp_path / "data", 0o700), (shared, 0o755)):
        folder = paths.statusline_dir(data)
        assert (mode(data), mode(folder)) == (kept, 0o700)
        assert {path.name: mode(path) for path in folder.iterdir()} == {"2026-11.jsonl": 0o600, ".last.json": 0o600}


def test_write_snapshot_lets_an_os_error_through_for_main_to_swallow(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the data folder should be")
    with pytest.raises(OSError):
        write_snapshot(snapshot(), blocker / "data")


def test_record_main_reads_stdin_and_appends_a_snapshot(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(statusline_payload())))
    assert main([]) == 0

    rows = lines_of(tmp_path / "data")
    assert len(rows) == 1
    assert rows[0]["session_id"] == "11111111-aaaa-bbbb-cccc-222222222222"
    assert rows[0]["five_hour_pct"] == 21.0
    assert rows[0]["ts"] == pytest.approx(datetime.now(UTC).timestamp(), abs=60)
    assert capsys.readouterr() == ("", "")  # the status line must not get anything from the recorder


@pytest.mark.parametrize(
    "stdin",
    [
        io.StringIO(""),
        io.StringIO("not json at all"),
        io.StringIO('{"session_id": "s", "cost": '),  # cut off
        io.StringIO("[1, 2, 3]"),
        io.StringIO("null"),
        io.StringIO('{"cost": {"total_cost_usd": 1}}'),  # no session
        io.TextIOWrapper(io.BytesIO(b'{"session_id": "\xff\xfe"}'), encoding="utf-8"),  # not even UTF-8
    ],
    ids=["empty", "text", "truncated", "list", "null", "no-session", "bad-bytes"],
)
def test_garbage_stdin_exits_zero_and_writes_nothing(tmp_path, monkeypatch, capsys, stdin):
    monkeypatch.setattr(sys, "stdin", stdin)
    assert main([]) == 0
    assert not (tmp_path / "data").exists() or lines_of(tmp_path / "data") == []
    assert capsys.readouterr() == ("", "")


def test_an_unwritable_data_folder_still_exits_zero(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the data folder should be")
    monkeypatch.setenv("CCSTAT_DATA_DIR", str(blocker / "data"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(statusline_payload())))
    assert main([]) == 0
    assert capsys.readouterr() == ("", "")


def test_debug_mode_says_why_nothing_was_recorded_but_still_exits_zero(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the data folder should be")
    monkeypatch.setenv("CCSTAT_DATA_DIR", str(blocker / "data"))
    monkeypatch.setenv("CCSTAT_DEBUG", "1")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(statusline_payload())))
    assert main([]) == 0
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("ccs stat record: ")


def test_record_does_not_import_rich_nor_the_session_list(tmp_path):
    data_dir = tmp_path / "subprocess-data"
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")])),
        "CCSTAT_DATA_DIR": str(data_dir),
    }
    result = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "ccs", "stat", "record"],
        input=json.dumps(statusline_payload()), capture_output=True, text=True, env=env, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stderr

    imported = [line.split("|")[-1].strip() for line in result.stderr.splitlines() if line.startswith("import time:")]
    assert "ccs.stat.record" in imported  # the recorder really ran
    forbidden = ("rich", "ccs.stat.render", "ccs.stat.metrics", "ccs.stat.ingest", "ccs.stat.commands", "ccs.cli")
    leaked = [m for m in imported if m.split(".")[0] == "rich" or m in forbidden]
    assert leaked == []

    rows = lines_of(data_dir)
    assert [r["session_id"] for r in rows] == ["11111111-aaaa-bbbb-cccc-222222222222"]
