"""`ccs stat verify`: the sessions compared with Claude Code's own totals (cost-state) for cost and lines, the spread of
the ratios and the flags drawn from it, the optional ccusage cross-check, the screen at 60 to 120 columns and the
command with --json and --csv.

ccusage is on the developer's PATH on some machines, so every test starts with a PATH that holds no ccusage; the
ones that need it put a fake one first."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from demo.stat.make_demo import make_demo

from ccs.stat.cli import main
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics import verify as verify_module
from ccs.stat.metrics.aggregate import daily_metric
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.verify import VerifyRow, VerifyView, build_verify
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.verify import render_verify
from ccs.stat.render.theme import DARK

MINUS = "−"

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
NOW_ENV = "2026-12-02T12:00:00+00:00"
PRICES = PriceTable.load()
LEDGER = 10.0  # what Claude Code says each session of `ledgered` cost


def at(month, day, hour=10, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def period(name="30d"):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def opus(output):
    """Opus 5.5 costs $20 per million output tokens."""
    return output * 20 / 1e6


def escape(color):
    """The truecolor escape code that starts text in `color` ('#rrggbb')."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[38;2;{r};{g};{b}m"


def plain(renderable, width):
    console = make_console(color="never", width=width, record=True, file=io.StringIO())
    console.print(renderable)
    return console.export_text()


@pytest.fixture(autouse=True)
def no_ccusage_on_path(tmp_path, monkeypatch):
    """A PATH with nothing on it, so a ccusage of the machine never runs; the fake one goes into tmp_path/bin."""
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))


def fake_ccusage(tmp_path, monkeypatch, *, stdout="{}", exit_code=0, extra_path="", body=None):
    """A `ccusage` that writes its arguments and the telemetry variables to tmp_path/bin/log, prints `stdout` and
    exits with `exit_code`. It uses shell built-ins only, since PATH holds nothing else (`extra_path` adds folders).
    `body` replaces the output and exit lines."""
    script = tmp_path / "bin" / "ccusage"
    body = body or f"printf '%s\\n' '{stdout}'\nexit {exit_code}"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "args: $*" > "${{0%/*}}/log"\n'
        f'echo "DO_NOT_TRACK=$DO_NOT_TRACK CCUSAGE_TELEMETRY=$CCUSAGE_TELEMETRY" >> "${{0%/*}}/log"\n'
        f"{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", os.pathsep.join(filter(None, [str(tmp_path / "bin"), extra_path])))
    return tmp_path / "bin" / "log"


def ledgered(fake_claude, ratios, *, project="/work/alpha", day=1, lines=(10, 2)):
    """A session for each ratio: ccs stat counts ratio × $10 of cost in it, and Claude Code $10. Returns the ids."""
    ids = []
    for n, ratio in enumerate(ratios):
        session = fake_claude.session(project, f"s{n:02d}")
        session.prompt(at(12, day, 8 + n // 60, n % 60))
        session.assistant(at(12, day, 8 + n // 60, n % 60), output=round(ratio * LEDGER * 1e6 / 20))
        session.cost_state(LEDGER, lines=lines)
        ids.append(session.session_id)
    return ids


@pytest.fixture
def archive(fake_claude, tmp_path):
    """The archive of fake_claude's folder, synced by each test after it has written its sessions."""
    opened = Store.open(tmp_path / "archive.db")
    yield lambda: (sync(opened, fake_claude.root), opened)[1]
    opened.close()


def view_of(archive, name="30d", **options):
    store = archive()
    return build_verify(Dataset.load(store, period(name), PRICES, with_previous=False), **options)


SPREAD = [0.40, 0.75, 0.88, 0.95, 0.96, 0.98, 0.99, 1.00, 1.01, 1.02, 1.10]


def test_ratio_distribution_and_flags(fake_claude, archive):
    ids = ledgered(fake_claude, SPREAD)

    view = view_of(archive)

    assert isinstance(view, VerifyView) and all(isinstance(row, VerifyRow) for row in view.sessions)
    assert [round(row.ratio, 2) for row in view.sessions] == SPREAD  # the lowest ratio first
    assert view.sessions[0].session_id == ids[0]
    first = view.sessions[0]
    assert (first.ledger, first.ours.partial) == (LEDGER, False)
    assert first.ours.usd == pytest.approx(opus(round(0.40 * LEDGER * 1e6 / 20)))
    assert (view.median, view.p10, view.p90) == (pytest.approx(0.98), pytest.approx(0.75), pytest.approx(1.02))
    assert view.total_ratio == pytest.approx(sum(SPREAD) / len(SPREAD))
    assert (view.total_ours, view.total_ledger) == (pytest.approx(LEDGER * sum(SPREAD)), LEDGER * len(SPREAD))
    assert view.flag_threshold == pytest.approx(0.75)  # p10, which is below 0.85
    assert [row.session_id for row in view.sessions if row.flag] == [ids[0]]  # below the threshold, not at it
    assert (view.compared, view.flagged, view.without_ledger, view.outside) == (11, 1, 0, 0)
    assert [(b.label, b.count) for b in view.histogram] == [
        ("under 0.70", 1), ("0.70–0.80", 1), ("0.80–0.90", 1), ("0.90–0.97", 2), ("0.97–1.03", 5),
        ("over 1.03", 1)]


def test_the_flag_threshold_is_p10_or_0_85_whichever_is_lower(fake_claude, archive):
    close = [0.84, 0.90, 0.92, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 1.00, 1.02]  # p10 is 0.90: 0.85 is lower
    ids = ledgered(fake_claude, close)

    view = view_of(archive)

    assert view.p10 == pytest.approx(0.90)
    assert view.flag_threshold == 0.85
    assert [row.session_id for row in view.sessions if row.flag] == [ids[0]]


def test_sessions_that_all_read_alike_flag_nothing(fake_claude, archive):
    ledgered(fake_claude, [1.0] * 5)

    view = view_of(archive)

    assert (view.p10, view.flag_threshold, view.flagged) == (1.0, 0.85, 0)


def test_a_session_with_a_model_without_a_price_has_no_ratio_and_no_place_in_the_distribution(fake_claude, archive):
    ledgered(fake_claude, [1.0, 0.9])
    odd = fake_claude.session("/work/alpha", "unpriced")
    odd.prompt(at(12, 1, 9))
    odd.assistant(at(12, 1, 9), model="claude-future-9", output=1000)
    odd.cost_state(LEDGER)

    view = view_of(archive)

    row = next(row for row in view.sessions if row.session_id == "unpriced")
    assert (row.ratio, row.ours.partial, row.flag, row.ledger) == (None, True, False, LEDGER)
    assert view.sessions[-1] is row  # the sessions without a ratio come last
    assert (view.compared, len(view.sessions)) == (2, 3)
    assert view.total_ratio == pytest.approx(0.95)  # the two sessions with a price


def test_a_screen_of_sessions_none_of_which_has_a_ratio_says_so(fake_claude, archive):
    odd = fake_claude.session("/work/alpha", "unpriced")
    odd.prompt(at(12, 1, 9))
    odd.assistant(at(12, 1, 9), model="claude-future-9", output=1000)
    odd.cost_state(LEDGER)

    text = screen(view_of(archive), 80)

    assert "none of the sessions has a ratio to compare" in text and "1 without a ratio" in text
    assert "Cost " not in text and "Flagged" not in text and "n/a" not in text
    assert max(len(line) for line in text.splitlines()) <= 80


def test_a_session_that_claude_code_could_not_price_has_no_ratio_either(fake_claude, archive):
    ledgered(fake_claude, [1.0])
    odd = fake_claude.session("/work/alpha", "unknown-to-claude")
    odd.prompt(at(12, 1, 9))
    odd.assistant(at(12, 1, 9), output=1000)
    odd.raw({"type": "cost-state", "sessionId": "unknown-to-claude", "totalCostUSD": 0.5, "totalLinesAdded": 0,
             "totalLinesRemoved": 0, "hasUnknownModelCost": True})

    view = view_of(archive)

    row = next(row for row in view.sessions if row.session_id == "unknown-to-claude")
    assert (row.ratio, row.ours.partial) == (None, False) and view.compared == 1


def test_only_sessions_wholly_inside_the_period_are_compared(fake_claude, archive):
    (inside,) = ledgered(fake_claude, [0.9])
    early = fake_claude.session("/work/alpha", "early")  # began before the period, so its cost is not whole here
    early.prompt(at(10, 1, 8))
    early.assistant(at(10, 1, 8), output=1000)
    early.assistant(at(12, 1, 9), output=1000)
    early.cost_state(LEDGER)
    running = fake_claude.session("/work/alpha", "running")  # goes on after the period's last day
    running.prompt(at(11, 20, 8))
    running.assistant(at(11, 20, 8), output=1000)
    running.assistant(at(12, 3, 9), output=1000)
    running.cost_state(LEDGER)

    view = view_of(archive)

    assert [row.session_id for row in view.sessions] == [inside]
    assert (view.outside, view.active, view.without_ledger) == (2, 3, 0)


def test_sessions_without_a_cost_state_are_counted_and_not_compared(fake_claude, archive):
    ledgered(fake_claude, [0.9, 1.0])
    bare = fake_claude.session("/work/alpha", "bare")
    bare.prompt(at(12, 1, 9))
    bare.assistant(at(12, 1, 9), output=1000)

    view = view_of(archive)

    assert [row.session_id for row in view.sessions if row.session_id == "bare"] == []
    assert (view.compared, view.without_ledger, view.active) == (2, 1, 3)


def test_lines_are_compared_with_the_last_cost_state_of_the_session(fake_claude, archive):
    def session(sid, ledger_lines):
        s = fake_claude.session("/work/alpha", sid)
        s.prompt(at(12, 1, 8))
        s.assistant(at(12, 1, 8), output=1000)
        if ledger_lines is None:
            s.raw({"type": "cost-state", "sessionId": sid, "totalCostUSD": 1.0})
        else:
            s.cost_state(1.0, lines=ledger_lines)

    session("same", (10, 2))
    session("close", (101, 0))  # 1 line more than ccs stat counted, 1%
    session("far", (50, 5))
    session("unknown", None)
    store = archive()
    store.upsert_rows("edits", [
        {"id": f"e{n}", "session_id": sid, "agent_kind": "main", "ts": at(12, 1, 8, 5).timestamp(), "tool": "Edit",
         "file_path": "/work/alpha/x.py", "op": "edit", "added": a, "removed": r, "method": "patch"}
        for n, (sid, a, r) in enumerate([("same", 10, 2), ("close", 100, 0), ("far", 5, 0), ("unknown", 3, 1)])])

    view = build_verify(Dataset.load(store, period(), PRICES, with_previous=False))

    rows = {row.session_id: row for row in view.sessions}
    assert (rows["same"].lines_ours, rows["same"].lines_ledger) == ((10, 2), (10, 2))
    assert (rows["far"].lines_ours, rows["far"].lines_ledger) == ((5, 0), (50, 5))
    assert (rows["unknown"].lines_ours, rows["unknown"].lines_ledger) == ((3, 1), None)  # no total is not zero
    assert (view.lines_same, view.lines_close) == (1, 1)


def test_verify_with_no_ledger_says_so(fake_claude, archive, golden):
    for n in range(2):
        s = fake_claude.session("/work/alpha", f"bare{n}")
        s.prompt(at(12, 1, 8, n))
        s.assistant(at(12, 1, 8, n), output=1000)

    view = view_of(archive)

    assert view.sessions == [] and (view.compared, view.without_ledger, view.active) == (0, 2, 2)
    assert (view.total_ratio, view.median, view.p10, view.p90, view.flag_threshold) == (None,) * 5
    text = screen(view, 80, hint="Try --period all.")
    assert "cost-state" in text and "2 sessions" in text
    assert "Ratio" not in text and "Try" not in text  # nothing to compare, and no flag would help
    golden("verify_no_ledger_80", text)


def test_ccusage_is_skipped_when_absent(fake_claude, archive):
    ledgered(fake_claude, SPREAD)

    view = view_of(archive)  # PATH holds no ccusage

    assert view.ccusage is None
    assert view.ccusage_note == "ccusage is not installed"
    assert "ccusage is not installed" in plain(render_verify(view, DARK, width=80), 80)


def test_ccusage_runs_offline_with_telemetry_off(fake_claude, archive, tmp_path, monkeypatch):
    ledgered(fake_claude, [1.0])
    monkeypatch.setenv("DO_NOT_TRACK", "0")  # whatever the shell says, the run is made with telemetry off
    monkeypatch.setenv("CCUSAGE_TELEMETRY", "1")
    log = fake_ccusage(tmp_path, monkeypatch, stdout='{"daily": []}')

    view = view_of(archive)

    assert log.read_text().splitlines() == ["args: daily --json --offline", "DO_NOT_TRACK=1 CCUSAGE_TELEMETRY=0"]
    assert view.ccusage is not None and view.ccusage_note is None


def test_ccusage_does_not_run_when_it_is_turned_off(fake_claude, archive, tmp_path, monkeypatch):
    ledgered(fake_claude, [1.0])
    log = fake_ccusage(tmp_path, monkeypatch, stdout='{"daily": []}')

    view = view_of(archive, with_ccusage=False)

    assert not log.exists() and (view.ccusage, view.ccusage_note) == (None, None)


def test_ccusage_is_skipped_under_a_project_filter_because_it_covers_every_project(fake_claude, archive, tmp_path,
                                                                                  monkeypatch):
    ledgered(fake_claude, [1.0])
    log = fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps({"daily": [{"date": "2026-12-01", "totalCost": 99.0}]}))

    view = view_of(archive, project_filtered=True)

    assert not log.exists() and view.ccusage is None
    assert view.ccusage_note == "ccusage covers every project, so --project skips it"
    assert view_of(archive, project_filtered=True, with_ccusage=False).ccusage_note is None  # turned off: no note
    for width in (80, 60):  # the note fits the narrowest screen whole
        assert plain(render_verify(view, DARK, width=width), width).splitlines()[-1] == view.ccusage_note


def test_ccusage_days_are_compared_with_the_days_of_the_transcripts(fake_claude, archive, tmp_path, monkeypatch):
    ledgered(fake_claude, [1.0, 1.0], day=1)  # $20 of ours on Dec 1
    other = fake_claude.session("/work/alpha", "nov30")
    other.prompt(at(11, 30, 8))
    other.assistant(at(11, 30, 8), output=500_000)  # $10 on Nov 30
    document = {"daily": [{"date": "2026-12-01", "totalCost": 20.2}, {"date": "2026-11-30", "totalCost": 12.5},
                          {"date": "2026-11-29", "totalCost": 3.0}, {"date": "bad"}, {"totalCost": 1}],
                "totals": {"totalCost": 35.7}}
    fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps(document))

    view = view_of(archive)

    result = view.ccusage  # Nov 29 is before the first transcript, so ccusage's $3 on it is not compared with a zero
    assert [(d["day"], d["ours"], d["ccusage"], d["partial"]) for d in result["days"]] == [
        (date(2026, 11, 30), pytest.approx(10.0), 12.5, False), (date(2026, 12, 1), pytest.approx(20.0), 20.2, False)]
    assert [d["ratio"] for d in result["days"]] == [pytest.approx(0.8), pytest.approx(20 / 20.2)]
    assert result["compared_days"] == 2
    assert result["total_ours"] == pytest.approx(30.0) and result["total_ccusage"] == pytest.approx(32.7)
    assert result["total_ratio"] == pytest.approx(30 / 32.7)
    assert result["close_days"] == 0  # none of the days is within half a percent


def test_ccusage_20_names_the_day_period_and_adds_up_other_agents_in_its_all_rows(fake_claude, archive, tmp_path,
                                                                                  monkeypatch):
    ledgered(fake_claude, [1.0], day=1)  # $10 on Dec 1
    other = fake_claude.session("/work/alpha", "nov30")
    other.prompt(at(11, 30, 8))
    other.assistant(at(11, 30, 8), output=500_000)  # $10 on Nov 30
    claude = {"agent": "all", "metadata": {"agents": ["claude"]}}
    document = {"daily": [
        {**claude, "period": "2026-12-01", "totalCost": 10.05},
        {"agent": "all", "metadata": {"agents": ["claude", "codex"]}, "period": "2026-11-30", "totalCost": 99.0},
        {"agent": "codex", "period": "2026-12-01", "totalCost": 50.0}]}
    fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps(document))

    view = view_of(archive)

    days = {d["day"]: d for d in view.ccusage["days"]}
    assert days[date(2026, 12, 1)]["ccusage"] == 10.05  # the row of codex alone is left out
    assert days[date(2026, 11, 30)]["ccusage"] == 0.0  # a day that adds up codex says nothing about Claude Code
    assert days[date(2026, 11, 30)]["ratio"] is None and view.ccusage["compared_days"] == 1


def test_a_failing_ccusage_is_skipped_with_a_note(fake_claude, archive, tmp_path, monkeypatch):
    ledgered(fake_claude, [1.0])

    def note(**options):
        fake_ccusage(tmp_path, monkeypatch, **options)
        view = view_of(archive)
        assert view.ccusage is None
        return view.ccusage_note

    assert note(stdout="boom", exit_code=1) == "ccusage failed (exit 1)"
    assert note(stdout="not json") == "ccusage printed something other than JSON"
    assert note(stdout='["a list"]') == "ccusage printed something other than JSON"
    assert note(stdout='{"monthly": []}') == "ccusage printed no daily table"

    monkeypatch.setattr(verify_module, "CCUSAGE_TIMEOUT", 0.3)
    assert note(body="exec sleep 5", extra_path="/bin:/usr/bin") == "ccusage took longer than 0.3 s"


def test_ccusage_that_cannot_be_run_is_skipped_with_a_note(fake_claude, archive, tmp_path, monkeypatch):
    ledgered(fake_claude, [1.0])
    script = tmp_path / "bin" / "ccusage"
    script.write_text("not a program")  # executable, and the system cannot run it
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    view = view_of(archive)

    assert view.ccusage is None and view.ccusage_note.startswith("ccusage could not be run")


# --- the screen ------------------------------------------------------------------------------------------------


# What ccs stat's cost is of Claude Code's in each demo session, in turn: like real data, mostly just below 1, with a
# few sessions far below. (The demo writes cost-state totals that have nothing to do with the cost of its responses.)
DEMO_RATIOS = [0.97, 0.96, 0.99, 0.93, 0.98, 0.91, 1.00, 0.95, 0.88, 0.97, 0.96, 0.82, 0.99, 0.94, 0.62, 0.98, 0.97,
               0.90, 1.01, 0.96, 0.95]


@pytest.fixture
def demo_store(tmp_path):
    make_demo(tmp_path / "demo", today=date(2026, 12, 2))
    opened = Store.open(tmp_path / "demo.db")
    sync(opened, tmp_path / "demo")
    spent = {}
    for m in Dataset.load(opened, period(), PRICES, with_previous=False).msgs:
        spent[m.session_id] = spent.get(m.session_id, 0.0) + m.cost
    opened.conn.executemany(
        "UPDATE cost_state SET total_cost = ? WHERE session_id = ?",
        [(usd / DEMO_RATIOS[n % len(DEMO_RATIOS)], sid) for n, (sid, usd) in enumerate(sorted(spent.items()))])
    opened.conn.commit()
    yield opened
    opened.close()


def demo_view(store, **options):
    return build_verify(Dataset.load(store, period(), PRICES, with_previous=False), **options)


TITLE = "Verify · last 30 days (Nov 3 – Dec 2)"


def screen(view, width, theme=DARK, **options):
    return plain(render_verify(view, theme, width=width, title=TITLE, **options), width)


def test_verify_screen_at_each_width_matches_its_golden_file(demo_store, golden):
    view = demo_view(demo_store)
    assert view.compared > 10 and view.flagged > 3

    for width in (120, 100, 80, 60):
        text = screen(view, width)
        golden(f"verify_{width}", text)
        assert max(len(line) for line in text.splitlines()) <= width
        assert len(text.splitlines()) <= 40


def test_verify_screen_with_ccusage_shows_its_days(demo_store, tmp_path, monkeypatch, golden):
    plain_view = demo_view(demo_store)
    days = daily_metric(Dataset.load(demo_store, period(), PRICES, with_previous=False), "cost")
    document = {"daily": [{"date": day.isoformat(), "totalCost": round(cost * 1.004, 4)}
                          for day, cost in days.items() if cost]}
    fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps(document))

    view = demo_view(demo_store)

    assert view.ccusage["compared_days"] == len([c for c in days.values() if c]) > 10
    assert view.ccusage["close_days"] == view.ccusage["compared_days"]  # 0.4% apart on every day
    assert view.sessions == plain_view.sessions
    for width in (100, 80, 60):
        text = screen(view, width)
        golden(f"verify_ccusage_{width}", text)
        assert max(len(line) for line in text.splitlines()) <= width
        assert "ccusage" in text


def test_compact_screen_fits_24_rows_at_every_width(demo_store, golden):
    view = demo_view(demo_store)

    for width in (120, 80, 60):
        text = screen(view, width, compact=True)
        golden(f"verify_compact_{width}", text)
        assert len(text.splitlines()) <= 24
        assert max(len(line) for line in text.splitlines()) <= width


def test_lines_of_numbers_go_on_to_further_lines_and_cut_no_number(demo_store):
    """With every part, 'Left out' is wider than 80 columns, and ccusage's line with five-digit costs over 120 days
    wider than 60: each goes on at a ' · ' to a line under the text column, so every count is there whole."""
    view = replace(demo_view(demo_store), outside=12, without_ledger=12, ccusage={
        "compared_days": 120, "total_ours": 12345.67, "total_ccusage": 12401.0, "total_ratio": 0.9955,
        "close_days": 118})
    view = replace(view, compared=len(view.sessions) - 12)

    for width, left_out, ccusage in (
            (80, ["Left out  12 reach outside the period · 12 without cost-state",
                  "          12 without a ratio"],
             ["ccusage   120 days · ccs stat $12,346 · ccusage $12,401 · 99.6%"]),
            (60, ["Left out  12 reach outside the period",
                  "          12 without cost-state · 12 without a ratio"],
             ["ccusage   120 days · ccs stat $12,346 · ccusage $12,401", "          99.6%"])):
        lines = [line.rstrip() for line in screen(view, width).splitlines()]
        assert max(len(line) for line in lines) <= width
        assert not any(re.search(r"[0-9]…", line) for line in lines), width
        start = lines.index(left_out[0])
        assert lines[start:start + len(left_out)] == left_out, width
        start = lines.index(ccusage[0])
        assert lines[start:start + len(ccusage) + 1] == [*ccusage, "          118 of 120 days within 0.5% of ccusage"]


def test_the_flagged_table_drops_columns_in_order_and_never_wraps(demo_store):
    view = demo_view(demo_store)
    headers = {}

    for width in (120, 100, 80, 60):
        lines = screen(view, width, top=3).splitlines()
        header = next(n for n, line in enumerate(lines) if {"ID", "Ratio"} <= set(line.split()))
        headers[width] = set(lines[header].split())
        rows = lines[header + 2:header + 5]  # under the rule: the 3 rows, one line each
        assert all(len(row.split()) >= 3 and "$" in row for row in rows)
        assert lines[header + 5].startswith("API-equivalent") and lines[header + 6] == (
            "1 more flagged, not shown (--top 4 shows all)")
        assert all(len(line) <= width for line in lines)
    assert headers[60] <= headers[80] < headers[100] <= headers[120]  # a narrower screen only loses columns
    assert {"ID", "ccs", "Claude", "Ratio", "Start", "Project"} <= headers[80]
    assert {"+ccs", "−Claude"} <= headers[100] and not {"+ccs", "−Claude"} & headers[80]
    assert {"ID", "ccs", "Claude", "Ratio"} <= headers[60]  # what tells a flagged session apart stays


def test_the_screen_colours_the_changed_lines_and_names_the_price_basis(demo_store):
    view = demo_view(demo_store)
    out = io.StringIO()
    console = make_console(color="always", width=120, file=out, env={"TERM": "xterm", "COLORTERM": "truecolor"})
    console.print(render_verify(view, DARK, width=120, title=TITLE))

    assert escape(DARK.added) in out.getvalue() and escape(DARK.removed) in out.getvalue()
    assert "API-equivalent at list price" in screen(view, 100)


def test_a_screen_with_no_flagged_session_still_names_the_price_basis(fake_claude, archive, golden):
    ledgered(fake_claude, [0.90, 0.91, 0.92, 0.93, 0.94])  # healthy: every ratio is at least 0.85
    view = view_of(archive)
    assert (view.compared, view.flagged) == (5, 0)

    for width, compact in ((120, False), (100, False), (80, False), (60, False), (120, True), (80, True), (60, True)):
        text = screen(view, width, compact=compact)
        lines = text.splitlines()
        assert "$" in text and "Flagged" not in text
        assert lines.count("API-equivalent at list price") == 1, (width, compact)
        assert lines[lines.index("API-equivalent at list price") - 1].startswith("No session is below 0.850")
        assert max(len(line) for line in lines) <= width and len(lines) <= (24 if compact else 40)
        if (width, compact) == (80, False):
            golden("verify_no_flag_80", text)
        if (width, compact) == (60, True):
            golden("verify_no_flag_compact_60", text)


def test_the_price_basis_is_named_once_when_the_only_dollars_are_ccusages(fake_claude, archive, tmp_path,
                                                                        monkeypatch):
    odd = fake_claude.session("/work/alpha", "unpriced")  # no ratio, so no cost line, and nothing to flag
    odd.prompt(at(12, 1, 9))
    odd.assistant(at(12, 1, 9), model="claude-future-9", output=1000)
    odd.cost_state(LEDGER)
    other = fake_claude.session("/work/alpha", "no-ledger")  # priced, but Claude Code keeps no total for it
    other.prompt(at(12, 2, 9))
    other.assistant(at(12, 2, 9), output=500_000)
    fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps({"daily": [{"date": "2026-12-02", "totalCost": 10.0}]}))

    view = view_of(archive)

    assert (view.compared, view.ccusage["compared_days"]) == (0, 1)
    for compact in (False, True):
        lines = screen(view, 80, compact=compact).splitlines()
        money = next(n for n, line in enumerate(lines) if line.startswith("ccusage") and "$10.00" in line)
        assert lines.count("API-equivalent at list price") == 1
        assert lines.index("API-equivalent at list price") < money  # the label comes before the first dollar figure


def test_a_screen_without_sessions_in_the_period_says_so(archive, golden):
    view = view_of(archive)

    text = screen(view, 80, hint="Try --period all.")

    assert text.splitlines() == [TITLE, "No sessions in this period.", "Try --period all."]
    golden("verify_empty_80", text)


def test_every_session_outside_the_period_gets_its_own_message(fake_claude, archive):
    early = fake_claude.session("/work/alpha", "early")
    early.prompt(at(11, 1, 8))
    early.assistant(at(11, 1, 8), output=1000)
    early.assistant(at(12, 1, 9), output=1000)
    early.cost_state(LEDGER)

    view = view_of(archive, "7d")

    text = screen(view, 80)
    assert (view.compared, view.outside, view.active) == (0, 1, 1)
    assert "wholly inside" in text and "No sessions in this period" not in text


# --- the command -----------------------------------------------------------------------------------------------


def run_cli(capsys, monkeypatch, *argv):
    monkeypatch.setenv("CCSTAT_NOW", NOW_ENV)
    code = main(["--tz", "UTC", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.fixture
def demo_cli(tmp_path):
    """The demo as the Claude Code folder `ccs stat` reads."""
    return make_demo(tmp_path / "claude", today=date(2026, 12, 2))


def test_verify_command_without_a_claude_folder_says_so_and_exits_zero(capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "verify")
    assert (code, err) == (0, "")
    assert out.splitlines()[0].startswith("Verify · last 30 days") and "No sessions" in out
    assert out.splitlines()[-1] == "Try --period all."

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json")
    document = json.loads(out)
    assert (code, err, document["sessions"], document["schema_version"]) == (0, "", [], 1)
    assert document["compared"] == 0 and document["median"] is None

    assert run_cli(capsys, monkeypatch, "verify", "--csv") == (0, "", "")


def test_verify_command_prints_the_screen(fake_claude, capsys, monkeypatch):
    ledgered(fake_claude, SPREAD)

    code, out, err = run_cli(capsys, monkeypatch, "verify")

    assert (code, err) == (0, "")
    assert out.splitlines()[0].startswith("Verify · last 30 days")
    assert "Ratio" in out and "API-equivalent at list price" in out and "ccusage is not installed" in out
    assert max(len(line) for line in out.splitlines()) <= 80  # a pipe is 80 columns


def test_verify_json_and_csv_carry_the_numbers_of_the_view(fake_claude, archive, capsys, monkeypatch):
    ledgered(fake_claude, SPREAD)
    expected = view_of(archive)

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json")
    document = json.loads(out)
    assert (code, err) == (0, "")
    assert document["period"]["label"].startswith("last 30 days")
    assert [s["session_id"] for s in document["sessions"]] == [r.session_id for r in expected.sessions]
    assert [s["ratio"] for s in document["sessions"]] == pytest.approx([r.ratio for r in expected.sessions])
    assert document["sessions"][0]["ours"] == {"usd": pytest.approx(expected.sessions[0].ours.usd), "partial": False}
    assert document["sessions"][0]["lines_ledger"] == [10, 2] and document["sessions"][0]["flag"] is True
    for name in ("total_ratio", "median", "p10", "p90", "flag_threshold"):
        assert document[name] == pytest.approx(getattr(expected, name))
    assert document["ccusage"] is None and document["ccusage_note"] == "ccusage is not installed"
    assert [b["count"] for b in document["histogram"]] == [1, 1, 1, 2, 5, 1]

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--csv")
    table = list(csv.DictReader(io.StringIO(out)))
    assert (code, err) == (0, "")
    assert [r["session_id"] for r in table] == [r.session_id for r in expected.sessions]
    assert list(table[0]) == ["session_id", "started", "project", "ours_usd", "ours_partial", "ledger", "ratio",
                              "lines_ours_added", "lines_ours_removed", "lines_ledger_added",
                              "lines_ledger_removed", "flag"]
    assert float(table[0]["ratio"]) == pytest.approx(expected.sessions[0].ratio)
    assert (table[0]["lines_ledger_added"], table[0]["flag"], table[1]["flag"]) == ("10", "true", "false")


def test_verify_csv_leaves_a_missing_ratio_and_lines_blank(fake_claude, capsys, monkeypatch):
    odd = fake_claude.session("/work/alpha", "unpriced")
    odd.prompt(at(12, 1, 9))
    odd.assistant(at(12, 1, 9), model="claude-future-9", output=1000)
    odd.raw({"type": "cost-state", "sessionId": "unpriced", "totalCostUSD": 1.0})

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--csv")

    (row,) = csv.DictReader(io.StringIO(out))
    assert (code, err) == (0, "")
    assert (row["ratio"], row["lines_ledger_added"], row["lines_ledger_removed"], row["ours_partial"]) == (
        "", "", "", "true")


def test_verify_top_limits_the_flagged_rows_and_not_the_data(fake_claude, capsys, monkeypatch):
    ledgered(fake_claude, [0.1, 0.2, 0.3, 0.4, 0.5] + [1.0] * 45)  # 5 of 50 sessions are below 0.85

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--top", "2")
    assert (code, err) == (0, "")
    assert "0.100" in out and "0.200" in out and "0.300" not in out
    assert "3 more" in out  # the flagged sessions the table leaves out

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json", "--top", "2")
    assert len(json.loads(out)["sessions"]) == 50

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--top", "0")
    assert (code, out, err) == (1, "", "ccs stat: --top needs a number from 1, got 0\n")


def test_verify_hides_project_names_with_anonymize(fake_claude, capsys, monkeypatch):
    ledgered(fake_claude, SPREAD)

    for flag in ([], ["--json"], ["--csv"]):
        code, out, err = run_cli(capsys, monkeypatch, "verify", "--anonymize", *flag)
        assert (code, err) == (0, "")
        assert "project-a" in out and "alpha" not in out and "/work" not in out, flag


def test_verify_refuses_a_model_filter_that_would_compare_part_of_a_session(fake_claude, capsys, monkeypatch):
    ledgered(fake_claude, SPREAD)

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--model", "opus")

    assert (code, out) == (1, "")
    assert err == "ccs stat: verify compares whole sessions, so --model does not apply\n"


def test_verify_project_filter_compares_only_that_projects_sessions(fake_claude, capsys, monkeypatch):
    ledgered(fake_claude, [1.0, 0.9], project="/work/alpha")
    ledgered(fake_claude, [0.5], project="/work/beta", day=2)

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json", "--project", "beta")

    document = json.loads(out)
    assert (code, err, document["compared"]) == (0, "", 1)
    assert document["sessions"][0]["project"] == "beta"


def test_verify_under_project_does_not_compare_one_project_with_ccusage_of_every_project(fake_claude, capsys,
                                                                                         monkeypatch, tmp_path):
    ledgered(fake_claude, [1.0, 0.9], project="/work/alpha")
    ledgered(fake_claude, [0.5], project="/work/beta", day=2)
    log = fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps(
        {"daily": [{"date": "2026-12-01", "totalCost": 19.0}, {"date": "2026-12-02", "totalCost": 5.0}]}))
    note = "ccusage covers every project, so --project skips it"

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--project", "beta")
    assert (code, err, log.exists()) == (0, "", False)
    assert out.splitlines()[-1] == note and "days within" not in out

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--project", "beta", "--json")
    document = json.loads(out)
    assert (code, err, document["ccusage"], document["ccusage_note"]) == (0, "", None, note)

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json")  # without the filter it runs
    assert (code, err, log.exists(), json.loads(out)["ccusage"] is not None) == (0, "", True, True)


def test_verify_no_ccusage_flag_leaves_ccusage_alone(fake_claude, capsys, monkeypatch, tmp_path):
    ledgered(fake_claude, SPREAD)
    log = fake_ccusage(tmp_path, monkeypatch, stdout='{"daily": []}')

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--no-ccusage", "--json")
    assert (code, err, log.exists()) == (0, "", False)
    assert (json.loads(out)["ccusage"], json.loads(out)["ccusage_note"]) == (None, None)

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json")
    assert (code, err, log.exists()) == (0, "", True)
    result = json.loads(out)["ccusage"]  # ccusage knows no day, and ccs stat has one with cost: nothing to divide by
    assert (result["compared_days"], [d["ratio"] for d in result["days"]]) == (0, [None])


def test_verify_compact_command_fits_24_rows_and_data_outputs_ignore_it(demo_cli, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "verify", "--compact")
    assert (code, err) == (0, "") and len(out.splitlines()) <= 24

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json")
    compared = json.loads(out)["compared"]
    code, out, err = run_cli(capsys, monkeypatch, "verify", "--compact", "--json")
    assert (code, err, len(json.loads(out)["sessions"])) == (0, "", compared) and compared > 20


def test_the_compact_screen_fits_24_rows_even_when_it_shows_every_line(fake_claude, capsys, monkeypatch, tmp_path):
    ledgered(fake_claude, [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7] + [1.0] * 93)  # 7 flagged: 5 shown, and "2 more"
    early = fake_claude.session("/work/alpha", "early")
    early.prompt(at(10, 1, 8))
    early.assistant(at(12, 1, 9), output=1000)
    early.cost_state(LEDGER)  # began before the period: the "left out" line
    fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps({"daily": [{"date": "2026-12-01", "totalCost": 700.0}]}))

    for width in ("60", "80", "120"):
        code, out, err = run_cli(capsys, monkeypatch, "verify", "--compact", "--width", width)
        assert (code, err) == (0, "")
        assert len(out.splitlines()) == 24
        assert max(len(line) for line in out.splitlines()) <= int(width)
    assert "2 more flagged" in out and "Left out" in out and "ccusage   1 day" in out


def test_a_ccusage_with_no_day_in_common_says_so(fake_claude, capsys, monkeypatch, tmp_path):
    ledgered(fake_claude, [1.0])
    fake_ccusage(tmp_path, monkeypatch, stdout='{"daily": []}')

    code, out, err = run_cli(capsys, monkeypatch, "verify")

    assert (code, err) == (0, "")
    assert out.splitlines()[-1] == "ccusage   no day to compare: it has no cost on the days ccs stat has"


def test_the_verify_model_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.verify, ccs.stat.commands.verify; "
            "import argparse; ccs.stat.commands.verify.add_arguments(argparse.ArgumentParser()); "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


def test_verify_json_with_a_ccusage_run_is_plain_json(fake_claude, capsys, monkeypatch, tmp_path):
    ledgered(fake_claude, [1.0])
    fake_ccusage(tmp_path, monkeypatch, stdout=json.dumps({"daily": [{"date": "2026-12-01", "totalCost": 10.0}]}))

    code, out, err = run_cli(capsys, monkeypatch, "verify", "--json")

    result = json.loads(out)["ccusage"]
    assert (code, err) == (0, "")
    assert result["days"] == [{"day": "2026-12-01", "ours": pytest.approx(10.0), "ccusage": 10.0,
                               "ratio": pytest.approx(1.0), "partial": False}]
    assert Path(tmp_path / "bin" / "log").exists()
