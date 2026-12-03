"""The plan's limits and `ccs stat limits`: 5-hour blocks of the responses, anchored where they began also when that
is before the period, requests refused for each window, the windows' peaks from the status line's snapshots, the
screen that says so when there are no snapshots, the L2 check with its rule from checks.toml and its minimum sample,
the overview's limits line, --json and --csv with the screen's numbers, the empty state, and the screen from 60 to
120 columns and in 24 rows."""

from __future__ import annotations

import io
import json
import random
import re
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from builders import FakeClaude
from ccs.stat import paths
from ccs.stat.cli import main
from ccs.stat.ingest.history import import_history
from ccs.stat.ingest.snapshots import import_snapshots
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money
from ccs.stat.metrics.checks import load_rules, run_checks, verdict
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.limits import (
    LimitsSummary,
    LimitsView,
    build_limits,
    five_hour_blocks,
    limits_checks,
    limits_summary,
    window_of,
)
from ccs.stat.metrics.overview import build_overview
from ccs.stat.metrics.period import parse_period
from ccs.stat.pricing import PriceTable
from ccs.stat.record import snapshot_from_statusline, write_snapshot
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.limits import render_limits
from ccs.stat.render.theme import get_theme

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
DARK = get_theme("dark")
KOLKATA = ZoneInfo("Asia/Kolkata")  # UTC+05:30: its full hours are not UTC's


def at(month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def days(since: str, until: str | None = None):
    """The period from `since` through `until` (or today, Dec 2, 2026), in UTC."""
    return parse_period(period=None, since=since, until=until, now=NOW, tz=UTC, data_start=None)


def last(name: str):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def opus(**tokens: int) -> float:
    return PRICES.cost("claude-opus-5-5", **{"input": 0, "output": 0, "cache_write_5m": 0, "cache_write_1h": 0,
                                             "cache_read": 0, **tokens})


def snap(when: datetime, five: float | None = None, seven: float | None = None, *, five_resets: datetime | None = None,
         seven_resets: datetime | None = None, session: str = "s1") -> dict:
    """What `ccs stat record` keeps of one status-line update. Without percentages it is the update of a status line
    that gets no rate limits, as on a plan without them."""
    windows = {}
    for name, used, resets in (("five_hour", five, five_resets), ("seven_day", seven, seven_resets)):
        if used is not None:
            windows[name] = {"used_percentage": used, "resets_at": None if resets is None else resets.timestamp()}
    payload: dict = {"session_id": session, "model": {"id": "claude-opus-5-5"}}
    if windows:
        payload["rate_limits"] = windows
    snapshot = snapshot_from_statusline(payload, when.timestamp())
    assert snapshot is not None
    return snapshot


def record(data: Path, snapshots) -> None:
    """Appends the snapshots where `ccs stat record` would, under the data folder `data`."""
    for snapshot in snapshots:
        assert write_snapshot(snapshot, data, min_interval=0)


def draw(view: LimitsView, width: int, *, compact: bool = False) -> str:
    """What a pipe or a NO_COLOR terminal of `width` columns shows."""
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_limits(view, DARK, width=width, compact=compact))
    return console.export_text()


def line_of(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


@pytest.fixture
def archive(tmp_path):
    """archive(build, snapshots) → an archive synced from a fake Claude Code folder that build(fake) filled, with
    these status-line snapshots imported; closed after the test."""
    opened: list[Store] = []

    def make(build=None, snapshots=()) -> Store:
        n = len(opened)
        fake = FakeClaude(tmp_path / f"claude-{n}")
        if build is not None:
            build(fake)
        data = tmp_path / f"data-{n}"
        record(data, snapshots)
        store = Store.open(tmp_path / f"archive-{n}.db")
        opened.append(store)
        sync(store, fake.root, workers=1)
        import_snapshots(store, paths.statusline_dir(data))
        return store

    yield make
    for store in opened:
        store.close()


# 5-hour blocks


def test_five_hour_blocks_start_on_the_hour_and_split_after_5h(archive):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 9, 20))
        s.assistant(at(12, 1, 9, 20), output=100_000)  # the first response: a block from 09:00 to 14:00
        s.assistant(at(12, 1, 10, 50), output=50_000, read=1_000_000)
        s.subagent().assistant(at(12, 1, 11), output=5_000)  # an agent's response counts in the block too
        s.assistant(at(12, 1, 14), output=10_000)  # 14:00 sharp is past the end: a block from 14:00
        s.assistant(at(12, 1, 15), model="claude-future-9", output=5_000)  # no price: the cost is a lower bound
        s.assistant(at(12, 1, 18, 59, 59), output=10_000)
        s.assistant(at(12, 2, 8, 5), output=20_000)  # a block from 08:00, still open at noon

    ds = Dataset.load(archive(build), days("2026-12-01"), PRICES, with_previous=False)
    blocks = five_hour_blocks(ds.msgs, now=NOW)

    first = opus(output=100_000) + opus(output=50_000, cache_read=1_000_000) + opus(output=5_000)
    assert [(b.start, b.end) for b in blocks] == [(at(12, 1, 9), at(12, 1, 14)), (at(12, 1, 14), at(12, 1, 19)),
                                                  (at(12, 2, 8), at(12, 2, 13))]
    assert [b.tokens for b in blocks] == [1_155_000, 25_000, 20_000]
    assert [b.cost for b in blocks] == [Money(pytest.approx(first), False), Money(pytest.approx(0.4), True),
                                        Money(pytest.approx(0.4), False)]
    # The cost per hour from the first response to the last; a block of one response has no rate.
    assert [b.burn_usd_per_hour for b in blocks] == [pytest.approx(first / (100 / 60)),
                                                     pytest.approx(0.4 / 17_999 * 3600), None]
    assert [b.active for b in blocks] == [False, False, True]
    assert not any(b.active for b in five_hour_blocks(ds.msgs))  # no moment to be open at
    assert build_limits(ds, now=NOW).blocks == blocks
    # The hour is UTC's, as ccusage and your status line count it: 14:30 where the clocks are 5½ hours ahead.
    assert five_hour_blocks(ds.msgs, tz=KOLKATA)[0].start.isoformat() == "2026-12-01T14:30:00+05:30"


def test_burn_rate_spans_half_an_hour_at_least_and_the_open_block_runs_until_now(archive):
    """On real data a block with a minute of activity burned "$248 an hour". The rate is the cost over the block's
    active span, its first response to its last (to now in the open block), counted as half an hour at least."""
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 1))
        s.assistant(at(12, 1, 1), output=100_000)  # $2.00, and $2.00 a minute later: a block from 01:00
        s.assistant(at(12, 1, 1, 1), output=100_000)
        s.assistant(at(12, 1, 6, 30), output=50_000)  # alone in a block from 06:00
        s.assistant(at(12, 1, 13), output=100_000)  # $2.00 at 13:00 and at 15:00: two hours
        s.assistant(at(12, 1, 15), output=100_000)
        s.assistant(at(12, 2, 11), output=100_000)  # $2.00 at 11:00 and at 11:05 in the block open at noon
        s.assistant(at(12, 2, 11, 5), output=100_000)

    ds = Dataset.load(archive(build), days("2026-12-01"), PRICES, with_previous=False)
    blocks = build_limits(ds, now=NOW).blocks

    assert [(b.start, b.active) for b in blocks] == [(at(12, 1, 1), False), (at(12, 1, 6), False),
                                                     (at(12, 1, 13), False), (at(12, 2, 11), True)]
    assert [b.burn_usd_per_hour for b in blocks] == [
        pytest.approx(4.0 / 0.5),  # a minute counts as half an hour
        None,  # one response is no rate
        pytest.approx(4.0 / 2),
        pytest.approx(4.0 / 1),  # from 11:00 until noon, not the five minutes between its responses
    ]


def test_a_block_that_began_before_the_period_keeps_its_start_and_its_responses(archive, fake_claude, run_limits):
    """Nov 3's blocks as ccusage and your status line count them: the period's first response falls in the block that a
    response just before midnight began, so the blocks are 22:00 to 03:00 and 03:00 to 08:00, not one from 01:00."""

    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(11, 2, 9, 10))
        s.assistant(at(11, 2, 9, 10), output=10_000)  # a block from 09:00 to 14:00, over before the period
        s.assistant(at(11, 2, 22, 30), output=20_000)  # over 5 hours later: a block from 22:00 to 03:00
        s.assistant(at(11, 3, 1), output=30_000)  # the period's first response, in that block
        s.assistant(at(11, 3, 3, 30), output=40_000)  # past 03:00: a block from 03:00

    nov3 = days("2026-11-03", "2026-11-03")  # its previous period, Nov 2, holds the start of the first block
    blocks = build_limits(Dataset.load(archive(build), nov3, PRICES), now=NOW).blocks

    assert [(b.start, b.end, b.tokens) for b in blocks] == [(at(11, 2, 22), at(11, 3, 3), 50_000),
                                                           (at(11, 3, 3), at(11, 3, 8), 40_000)]
    assert blocks[0].cost == Money(pytest.approx(opus(output=50_000)), False)  # its response of Nov 2 counts
    assert blocks[0].burn_usd_per_hour == pytest.approx(opus(output=50_000) / 2.5)  # from 22:30 to 01:00
    build(fake_claude)  # the same responses for the command, which reads the previous period too
    rows = run_limits("--since", "2026-11-03", "--until", "2026-11-03", "--csv")[1].splitlines()
    assert [row.split(",")[:3] for row in rows[1:]] == [
        ["2026-11-02T22:00:00+00:00", "2026-11-03T03:00:00+00:00", "50000"],
        ["2026-11-03T03:00:00+00:00", "2026-11-03T08:00:00+00:00", "40000"]]


# Refusals


def test_limit_hits_split_by_window(archive):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(11, 30))  # the transcripts begin on Nov 30
        s.assistant(at(11, 30), output=1_000)
        s.api_error(at(11, 30, 11), window="five_hour")
        s.api_error(at(11, 30, 12), window="five_hour")
        s.api_error(at(12, 1, 9), window="seven_day")
        s.api_error(at(12, 1, 10), window="seven_day_opus")  # the weekly window of one model is a weekly window
        s.api_error(at(12, 1, 11), window=None)  # a refusal that names no window: in the total, in neither window
        s.api_error(at(12, 1, 12), status=529, window=None)  # overloaded: not a limit
        fake.session("/work/beta", "s2").prompt(at(12, 1, 13))

    store = archive(build)
    ds = Dataset.load(store, last("7d"), PRICES, with_previous=False)
    view = build_limits(ds)

    assert [window_of(detail) for detail in ("five_hour", "seven_day", "seven_day_opus", None, "", "other")] == [
        "five_hour", "seven_day", "seven_day", None, None, None]  # the windows as L1 counts them too
    assert limits_summary(ds) == LimitsSummary(five_hour_peak=None, five_hour_peak_day=None, seven_day_peak=None,
                                               hits=5, hits_five_hour=2, hits_seven_day=2, has_snapshots=False)
    assert (view.hits, view.hits_five_hour, view.hits_seven_day) == (5, 2, 2)
    # Only the days the transcripts cover: before Nov 30 there is no data, which is not zero.
    assert view.hits_by_day == [(date(2026, 11, 30), 2, 0), (date(2026, 12, 1), 0, 2), (date(2026, 12, 2), 0, 0)]
    assert line_of(draw(view, 80), "Limit hits") == "Limit hits · 5 refused · 5h 2 · weekly 2 · other 1"
    beta = Dataset.load(store, last("7d"), PRICES, project="beta", with_previous=False)
    assert (build_limits(beta).hits, limits_summary(beta)) == (0, None)  # the refusals of the projects kept
    assert limits_summary(Dataset.load(store, days("2026-12-02"), PRICES, with_previous=False)) is None  # none today


# Snapshots


def test_peaks_from_snapshots(archive):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(11, 29))
        s.assistant(at(11, 29), output=1_000)
        fake.session("/work/beta", "s2").prompt(at(11, 29, 11))

    week_end = at(12, 4, 0)
    store = archive(build, [
        snap(at(11, 29, 10), 40, 20, five_resets=at(11, 29, 14), seven_resets=week_end),
        snap(at(11, 29, 13), 100, 30, five_resets=at(11, 29, 14), seven_resets=week_end),  # full
        snap(at(11, 29, 13, 30), 100, 31, five_resets=at(11, 29, 14), seven_resets=week_end, session="s2"),  # same
        snap(at(11, 30, 9), 100, 55, five_resets=at(11, 30, 12), seven_resets=week_end),  # full: another window
        snap(at(12, 1, 10), 92, 71, five_resets=at(12, 1, 13), seven_resets=week_end),
        snap(at(12, 2, 9)),  # no rate limits in this update: no percentages that day
    ])
    ds = Dataset.load(store, last("7d"), PRICES, with_previous=False)
    view = build_limits(ds)

    nov26 = date(2026, 11, 26)
    assert [day for day, _ in view.daily_five_hour_max] == [nov26 + timedelta(days=n) for n in range(7)]
    assert [used for _, used in view.daily_five_hour_max] == [None, None, None, 100, 100, 92, None]
    assert [used for _, used in view.daily_seven_day_max] == [None, None, None, 31, 55, 71, None]
    assert (view.five_hour_peak, view.five_hour_peak_day, view.five_hour_full) == (100, date(2026, 11, 29), 2)
    assert (view.seven_day_peak, view.seven_day_peak_day, view.seven_day_full) == (71, date(2026, 12, 1), 0)
    assert (view.has_snapshots, view.empty, view.hits, view.hits_by_day[0]) == (True, False, 0,
                                                                                (date(2026, 11, 29), 0, 0))
    assert limits_summary(ds) == LimitsSummary(five_hour_peak=100, five_hour_peak_day=date(2026, 11, 29),
                                               seven_day_peak=71, hits=0, hits_five_hour=0, hits_seven_day=0,
                                               has_snapshots=True)
    beta = Dataset.load(store, last("7d"), PRICES, project="beta", with_previous=False)
    assert build_limits(beta).daily_seven_day_max == view.daily_seven_day_max  # the account's: never filtered


def test_a_full_window_counts_once_across_midnight_and_a_reset_that_jitters(archive):
    """A window is known by the minute it resets in. The status line may give that moment a little apart from one
    update to the next, so a reset within a minute of another is the same window: this one was full at 23:30 and
    again at 00:10 and 00:40, past midnight, until it reset at 02:00."""
    resets = at(12, 1, 2).timestamp()

    def near(seconds: float) -> datetime:
        return datetime.fromtimestamp(resets + seconds, UTC)

    store = archive(None, [
        snap(at(11, 30, 23, 30), 100, five_resets=near(29.8)),
        snap(at(12, 1, 0, 10), 100, five_resets=near(30.3)),  # across the half minute: rounding told them apart
        snap(at(12, 1, 0, 40), 100, five_resets=near(-0.2)),  # across the full minute: a neighbour
        snap(at(12, 1, 5), 100, five_resets=at(12, 1, 7)),  # the next window, full too
    ])
    view = build_limits(Dataset.load(store, last("7d"), PRICES, with_previous=False))

    assert [used for day, used in view.daily_five_hour_max if used is not None] == [100, 100]  # Nov 30 and Dec 1
    assert view.five_hour_full == 2


def test_limits_without_snapshots_say_no_percent_data(archive):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 9))
        s.assistant(at(12, 1, 9), output=100_000)
        s.api_error(at(12, 1, 9, 30), window="five_hour")

    store = archive(build, [snap(at(12, 1, 9))])  # a status line without rate limits records no percentages
    ds = Dataset.load(store, last("7d"), PRICES, with_previous=False)
    view = build_limits(ds, now=NOW)
    text = draw(view, 80)

    assert (view.has_snapshots, view.empty, view.five_hour_peak, view.seven_day_peak) == (False, False, None, None)
    assert (view.five_hour_full, view.seven_day_full) == (0, 0)
    assert {used for _, used in view.daily_five_hour_max + view.daily_seven_day_max} == {None}
    assert line_of(text, "Window use") == "Window use · no percentage data in this period"
    assert "ccs stat record" in text
    assert line_of(text, "Limit hits") == "Limit hits · 1 refused · 5h 1 · weekly 0"  # the rest is still shown
    assert line_of(text, "5-hour blocks") == "5-hour blocks · 1 in this period"
    assert "Dec 1 09:00" in text and "%" not in text
    assert [(r.id, r.status, r.value_text) for r in limits_checks(ds)] == [("L2", "na", "no snapshots")]


# L2


def test_l2_check_statuses(archive, monkeypatch):
    def usage(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        for when in (at(11, 19), at(11, 25), at(12, 2)):
            s.prompt(when)
            s.assistant(when, output=100_000)  # $2.00 on each of three days

    calm = [snap(at(11, 19), 89.9, 79.9), snap(at(12, 2), 10, 20)]  # just under both lines; from Nov 19 on

    def dataset(*snapshots: dict) -> Dataset:
        return Dataset.load(archive(usage, snapshots), days("2026-11-19"), PRICES, with_previous=False)  # 2 weeks

    def l2(*snapshots: dict):
        (result,) = limits_checks(dataset(*snapshots))
        return result

    rule = load_rules()["checks"]["L2"]
    good = l2(*calm)
    watch = l2(*calm, snap(at(11, 25), 95, 85))  # both windows on one day: one day in two weeks
    fix = l2(*calm, snap(at(11, 25), 90, None), snap(at(11, 28), None, 80))  # 90% and 80% count: two days
    na = l2()

    assert (rule["peak"], rule["min_days"]) == ({"five_hour": 90, "seven_day": 80}, 7)  # the lines drawn above
    assert (good.id, good.dimension, good.title, good.target_text, good.link) == (
        "L2", rule["dimension"], rule["title"], rule["target"], rule["link"])
    assert (good.status, good.value_text, good.impact) == ("good", "none", pytest.approx(1.0))  # every day judged
    assert (watch.status, watch.value_text, watch.impact) == ("watch", "0.5 days a week", pytest.approx(1 / 3))
    assert (fix.status, fix.value_text, fix.impact) == ("fix", "1.0 days a week", pytest.approx(1 / 3))
    assert (good.advice, watch.advice, fix.advice) == (rule["strength"], rule["advice"], rule["advice"])
    assert (na.status, na.value_text, na.impact, na.advice) == ("na", "no snapshots", 0.0, "")
    assert l2(snap(at(11, 19))).status == "na"  # snapshots without percentages
    # Below a week of snapshots a rate per week says too little: N/A, however full the windows ran.
    for first in (at(12, 2), at(11, 27)):  # one day, six days
        young = l2(snap(first, 100, 100))
        assert (young.status, young.value_text, young.advice, young.impact) == ("na", "not enough data", "", 0.0)
    week = l2(snap(at(11, 26), 95, None))  # seven days, one of them a peak
    assert (week.status, week.value_text) == ("fix", "1.0 days a week")

    ds = dataset(*calm, snap(at(11, 25), 90, None), snap(at(11, 28), None, 80))
    found = verdict(ds)  # three sessions: too few for the other checks, so the limits are L2's
    assert found is not None and found.dims == {"limits": "fix", "quality": "na", "autonomy": "na", "spend": "na"}
    assert [(r.id, r.status) for r in found.top] == [("L2", "fix")]
    monkeypatch.setenv("CCSTAT_MUTE", "l2")
    assert "L2" not in [r.id for r in run_checks(ds)]


# The overview


def test_overview_shows_the_limits_line_when_there_is_data(archive):
    def refused(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1))
        s.assistant(at(12, 1), output=1_000)
        s.api_error(at(12, 1, 11), window="seven_day")

    def quiet(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1))
        s.assistant(at(12, 1), output=1_000)

    year = days("2025-12-03")
    shown = []
    for store in (archive(refused), archive(quiet), archive(quiet, [snap(at(12, 1, 11), 64, 40)])):
        ds = Dataset.load(store, last("7d"), PRICES)
        shown.append(build_overview(ds, Dataset.load(store, year, PRICES, with_previous=False)).limits)

    assert shown == [
        LimitsSummary(None, None, None, hits=1, hits_five_hour=0, hits_seven_day=1, has_snapshots=False),
        None,  # neither refusals nor snapshots: the overview has no limits line
        LimitsSummary(64, date(2026, 12, 1), 40, hits=0, hits_five_hour=0, hits_seven_day=0, has_snapshots=True),
    ]


# The command


@pytest.fixture
def run_limits(monkeypatch, capsys):
    """run(*flags) → (exit code, stdout, stderr) of `ccs stat limits` at 80 columns without colour, in UTC, at noon
    UTC on Wednesday, Dec 2, 2026."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def run(*flags: str) -> tuple[int, str, str]:
        code = main(["limits", "--tz", "UTC", "--color", "never", "--width", "80", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return run


def test_limits_json_and_csv_carry_the_numbers_of_the_screen(fake_claude, run_limits):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(at(12, 1, 9, 20))
    s.assistant(at(12, 1, 9, 20), output=100_000)
    s.assistant(at(12, 1, 10, 50), output=50_000)
    s.api_error(at(12, 1, 11), window="five_hour")
    s.api_error(at(12, 2, 9), window="seven_day")
    s.prompt(at(12, 2, 11, 30))
    s.assistant(at(12, 2, 11, 30), output=10_000)  # a block from 11:00, open at noon
    record(paths.data_dir(), [snap(at(12, 1, 10), 64, 40, five_resets=at(12, 1, 14)),
                              snap(at(12, 1, 11), 100, 41, five_resets=at(12, 1, 14)),
                              snap(at(12, 2, 9), 30, 47, five_resets=at(12, 2, 13))])

    code, screen, err = run_limits()
    doc = json.loads(run_limits("--json")[1])

    assert (code, err) == (0, "")
    assert (doc["schema_version"], doc["label"], doc["empty"], doc["has_snapshots"]) == (
        1, "last 30 days (Nov 3 – Dec 2)", False, True)
    assert (doc["five_hour_peak"], doc["five_hour_peak_day"], doc["five_hour_full"]) == (100, "2026-12-01", 1)
    assert (doc["seven_day_peak"], doc["seven_day_peak_day"], doc["seven_day_full"]) == (47, "2026-12-02", 0)
    assert (doc["hits"], doc["hits_five_hour"], doc["hits_seven_day"]) == (2, 1, 1)
    assert doc["hits_by_day"] == [["2026-12-01", 1, 0], ["2026-12-02", 0, 1]]
    assert (len(doc["daily_five_hour_max"]), doc["daily_five_hour_max"][-2:]) == (30, [["2026-12-01", 100],
                                                                                      ["2026-12-02", 30]])
    first, second = doc["blocks"]
    assert (first["start"], first["end"], first["tokens"], first["active"]) == (
        "2026-12-01T09:00:00+00:00", "2026-12-01T14:00:00+00:00", 150_000, False)
    assert first["cost"] == {"usd": pytest.approx(3.0), "partial": False}
    assert first["burn_usd_per_hour"] == pytest.approx(3.0 / 1.5)
    assert (second["start"], second["burn_usd_per_hour"], second["active"]) == ("2026-12-02T11:00:00+00:00", None,
                                                                                True)
    assert screen.splitlines()[0] == "Limits · last 30 days (Nov 3 – Dec 2) · cost = API-equivalent at list price"
    for shown in ("5-hour window · peak 100% on Dec 1 · full once", "Weekly window · peak 47% on Dec 2 · never full",
                  "Limit hits · 2 refused · 5h 1 · weekly 1", "5-hour blocks · 2 in this period"):
        assert shown in screen, shown
    assert line_of(screen, "Dec 2 11:00").split() == ["Dec", "2", "11:00", "10.0K", "$0.20", "▌", "—", "active"]
    assert line_of(screen, "Dec 1 09:00").split() == ["Dec", "1", "09:00", "150K", "$3.00", "████████", "$2.00"]

    rows = run_limits("--csv")[1].splitlines()
    assert rows == ["start,end,tokens,cost_usd,cost_partial,burn_usd_per_hour,active",
                    "2026-12-01T09:00:00+00:00,2026-12-01T14:00:00+00:00,150000,3.0,false,2.0,false",
                    "2026-12-02T11:00:00+00:00,2026-12-02T16:00:00+00:00,10000,0.2,false,,true"]


def test_limits_with_no_data_says_so(tmp_path, run_limits, golden):
    code, screen, err = run_limits()  # no Claude Code folder at all

    assert (code, err) == (0, "")
    assert screen.splitlines()[:2] == ["Limits · last 30 days (Nov 3 – Dec 2)", "No Claude Code data for this period."]
    golden("limits_empty_80", screen)
    (tmp_path / "claude" / "projects").mkdir(parents=True)  # a folder without transcripts
    assert run_limits() == (0, screen, "")
    FakeClaude(tmp_path / "claude").session("/work/alpha").api_error(NOW - timedelta(hours=1))  # <synthetic> only
    assert run_limits() == (0, screen, "")

    code, out, err = run_limits("--json")
    doc = json.loads(out)
    assert (code, err, doc["empty"], doc["hits"], doc["blocks"], doc["has_snapshots"]) == (0, "", True, 0, [], False)
    assert run_limits("--csv") == (0, "", "")  # no blocks, no rows


def test_the_limits_model_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.limits, ccs.stat.commands.limits; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The screen


def demo_snapshots(data: Path, today: date, *, days: int = 30, seed: int = 7) -> None:
    """Status-line snapshots of the last `days` days to `today`, as `ccs stat record` writes them: every two hours from
    09:00 to 21:00 on three days in four, some days busier than others. The 5-hour window fills within its windows
    (from 09:00, 14:00 and 19:00), on a busy morning to 100%; the weekly one fills through the week from Monday."""
    rng = random.Random(seed)
    weekly = 0.0
    for n in range(days):
        day = today - timedelta(days=days - 1 - n)
        if day.weekday() == 0:
            weekly = 0.0
        if rng.random() < 0.25:
            continue  # no Claude Code that day, so no status line
        load = rng.uniform(0.35, 1.5)
        week_end = datetime.combine(day + timedelta(days=7 - day.weekday()), time(), UTC)
        window, five = None, 0.0
        for hour in range(9, 22, 2):
            when = datetime.combine(day, time(hour), UTC)
            index = (hour - 9) // 5
            if index != window:
                window, five = index, 0.0
            five = min(100.0, five + round(rng.randint(3, 40) * load))
            weekly = min(100.0, round(weekly + rng.uniform(0.4, 3.4) * load, 1))
            resets = when.replace(hour=9) + timedelta(hours=5 * (index + 1))
            record(data, [snap(when, five, weekly, five_resets=resets, seven_resets=week_end, session=f"demo-{n}")])


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> dict[str, LimitsView]:
    """The demo's last 30 days to Dec 2, 2026, in UTC, late in the evening of its last day, whose sessions run into
    the night: the limits view without snapshots, then with a month of them. Each is read with the previous period,
    as the command reads it. The folders are the fixture's own, never the environment's."""
    late = NOW.replace(hour=23, minute=30)
    root = tmp_path_factory.mktemp("limits-demo")
    make_demo(root / "claude", today=NOW.date())
    store = Store.open(root / "archive.db")
    try:
        sync(store, root / "claude", workers=1)
        import_history(store, root / "claude")
        bare = build_limits(Dataset.load(store, last("30d"), PRICES), now=late)
        demo_snapshots(root / "data", NOW.date())
        import_snapshots(store, paths.statusline_dir(root / "data"))
        full = build_limits(Dataset.load(store, last("30d"), PRICES), now=late)
    finally:
        store.close()
    return {"bare": bare, "full": full}


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_limits_screen_renders_at_60_80_100_120_columns(demo, golden, width):
    text = draw(demo["full"], width)

    golden(f"limits_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width  # golden() ignores trailing spaces, so check the width
    assert len(lines) <= 40
    assert "API-equivalent at list price" in text


def test_charts_that_keep_only_the_newest_days_say_so(demo):
    """Over 90 days, a chart at 60 columns keeps the newest days that fit beside its axis, and the line above it says
    how many, its numbers, which are the whole period's, staying whole on lines of their own. At 120 columns every
    day is drawn and nothing is said."""
    view = demo["full"]
    first = view.daily_five_hour_max[0][0]
    earlier = [(first - timedelta(days=n), None) for n in range(60, 0, -1)]
    longer = replace(view, daily_five_hour_max=earlier + view.daily_five_hour_max,
                     daily_seven_day_max=earlier + view.daily_seven_day_max)

    narrow, wide = draw(longer, 60), draw(longer, 120)

    for name in ("5-hour window", "Weekly window", "Limit hits"):
        lines = narrow.splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith(name))
        end = next(i for i in range(start, len(lines)) if any(mark in lines[i] for mark in "▲┤┼│"))
        zero = next(line for line in lines[end:] if "┼" in line).index("┼")  # the axis, after its labels and a space
        kept = 60 - zero - 1  # the cells after the axis, a day each
        assert kept < 90 and lines[end - 1].rstrip().endswith(f"the newest {kept} days"), name
        assert "the newest" not in line_of(wide, name)
    assert max(cell_len(line) for line in narrow.splitlines()) <= 60
    assert not re.search(r"[0-9]…", narrow)


def test_limits_screen_without_snapshots_shows_the_rest(demo, golden):
    text = draw(demo["bare"], 80)

    golden("limits_no_snapshots_80", text)
    assert max(cell_len(line) for line in text.splitlines()) <= 80
    assert demo["bare"].blocks == demo["full"].blocks and demo["bare"].hits == demo["full"].hits


def test_limits_screen_with_compact_fits_a_24_row_terminal(demo, golden):
    golden("limits_compact_80", draw(demo["full"], 80, compact=True))
    for view in demo.values():
        for width in (60, 80, 100, 120):
            lines = draw(view, width, compact=True).splitlines()
            assert len(lines) <= 24, width
            assert max(cell_len(line) for line in lines) <= width, width
            assert lines[0].startswith("Limits · ") and lines[0].endswith(" · cost = API-equivalent at list price")
