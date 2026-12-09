"""The time view and `ccs stat time`: the calendar of a year in each metric, prompts by local weekday and hour, active
days, streaks and the most active day, Claude's time beside your active time, the edges of a year and the nights the
clocks change, the year a period is, the empty state, the --json and --csv output and its flags, and the screen at
60 to 120 columns, in the units of each metric and over a leap year."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from builders import FakeClaude
from ccs.stat.cli import main
from ccs.stat.commands._common import load_dataset, load_store, year_period
from ccs.stat.context import AppContext
from ccs.stat.ingest.history import import_history
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import merge_spans, seconds_by_day
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.timeview import TimeView, build_time, claude_time
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.time import render_time
from ccs.stat.render.theme import get_theme

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)  # a Friday
MIN = timedelta(minutes=1)
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)  # Sunday, 14:00 in Kyiv
KYIV = ZoneInfo("Europe/Kyiv")
PRICES = PriceTable.load()
EDIT = {"file_path": "/work/alpha/a.py", "old_string": "a\nb\n", "new_string": "a\nc\nd\n"}
EDIT_RESULT = {"filePath": "/work/alpha/a.py", "oldString": "a\nb\n", "newString": "a\nc\nd\n", "originalFile": None,
               "structuredPatch": [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 3,
                                    "lines": [" a", "-b", "+c", "+d"]}],
               "userModified": False, "replaceAll": False}  # 2 lines added, 1 removed


def nov(day: int) -> date:
    return date(2026, 11, day)


def opus(**tokens: int) -> float:
    return PRICES.cost("claude-opus-5-5", **{"input": 0, "output": 0, "cache_write_5m": 0, "cache_write_1h": 0,
                                             "cache_read": 0, **tokens})


def dataset(store, since: str, until: str | None = None, *, tz=UTC, now: datetime = NOW,
            project: str | None = None) -> Dataset:
    """The facts of the days from `since` through `until` (or today), counted in `tz`, of `project` alone if given."""
    period = parse_period(period=None, since=since, until=until, now=now, tz=tz, data_start=None)
    return Dataset.load(store, period, PRICES, project=project, with_previous=False)


def view(store, since: str, until: str | None = None, *, tz=UTC, now: datetime = NOW,
         metric: str = "prompts") -> TimeView:
    """The time view of the days from `since` through `until` (or today), counted in `tz`."""
    return build_time(dataset(store, since, until, tz=tz, now=now), metric=metric)


def every_cell(cells: dict[tuple[int, int], int]) -> dict[tuple[int, int], int]:
    """A full punch card, 7 weekdays by 24 hours: these cells, and zero in all the others."""
    return {(weekday, hour): cells.get((weekday, hour), 0) for weekday in range(7) for hour in range(24)}


# The view


def test_year_heatmap_values_per_metric(fake_claude, store):
    for at in (datetime(2026, 11, 18, 9, tzinfo=UTC), datetime(2026, 11, 19, 9, tzinfo=UTC),
               datetime(2026, 11, 19, 10, tzinfo=UTC)):
        fake_claude.history(at, "fix the test", "/work/alpha")  # only the history remembers the days before Nov 20
    a = fake_claude.session("/work/alpha", "a")
    a.prompt(T)
    [edit] = a.assistant(T + MIN, input=1000, output=500, read=4000, tool_uses=[("Edit", EDIT)])
    a.tool_result(T + 2 * MIN, edit, tool_use_result=EDIT_RESULT)
    a.prompt(T + 3 * MIN)
    a.assistant(T + 23 * MIN, output=100)  # 20 minutes after the prompt: counts as 5
    b = fake_claude.session("/work/beta", "b")
    b.assistant(T + timedelta(days=1), output=50)  # Nov 21, a response alone
    late = datetime(2026, 11, 21, 23, 58, tzinfo=UTC)
    b.prompt(late)
    b.assistant(late + 4 * MIN, output=10)  # 00:02 on Nov 22: the 4 minutes are split between the days
    c = fake_claude.session("/work/beta", "c")
    c.assistant(T + timedelta(days=1, hours=2), model="claude-future-9", output=5)  # a model without a price
    sync(store, fake_claude.root)
    import_history(store, fake_claude.root)

    nov20 = opus(input=1000, output=500, cache_read=4000) + opus(output=100)
    want = {  # metric: (Nov 17 to Nov 22, the total, the most active day)
        "prompts": ([None, 1.0, 2.0, 2.0, 1.0, 0.0], 6.0, (nov(19), 2.0)),  # the first of the days with 2
        "sessions": ([None, None, None, 1.0, 2.0, 1.0], 3.0, (nov(21), 2.0)),  # 3 sessions, though the days add to 4
        "cost": ([None, None, None, nov20, opus(output=50), opus(output=10)],
                 nov20 + opus(output=50) + opus(output=10), (nov(20), nov20)),
        "tokens": ([None, None, None, 5600.0, 55.0, 10.0], 5665.0, (nov(20), 5600.0)),
        "hours": ([None, None, None, 480 / 3600, 420 / 3600, 120 / 3600], 1020 / 3600, (nov(20), 480 / 3600)),
        "lines": ([None, None, None, 3.0, 0.0, 0.0], 3.0, (nov(20), 3.0)),
    }
    for metric, (values, total, (top_day, top_value)) in want.items():
        tv = view(store, "2026-01-01", "2026-12-31", metric=metric)

        assert (tv.metric, tv.year, tv.empty) == (metric, 2026, False)  # the year is the period's
        assert (len(tv.heatmap), min(tv.heatmap), max(tv.heatmap)) == (326, date(2026, 1, 1), nov(22))  # to today
        assert tv.heatmap[date(2026, 1, 1)] is None, metric
        assert [tv.heatmap[nov(day)] for day in range(17, 23)] == pytest.approx(values), metric
        assert tv.total == pytest.approx(total), metric
        assert tv.most_active_day is not None and tv.most_active_day[0] == top_day, metric
        assert tv.most_active_day[1] == pytest.approx(top_value), metric
        assert tv.partial is (metric == "cost"), metric  # dollars are a lower bound when a model has no price
    with pytest.raises(ValueError, match="unknown metric 'words'"):
        view(store, "2026-01-01", "2026-12-31", metric="words")


def test_punch_card_counts_prompts_by_local_weekday_and_hour(fake_claude, store):
    def kyiv(day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2026, 11, day, hour, minute, tzinfo=KYIV)

    fake_claude.history(kyiv(14, 10), "plan the week", "/work/alpha")  # a day before the transcripts: no hour known
    s = fake_claude.session("/work/alpha")
    for at in (kyiv(16, 14), kyiv(20, 9, 15), kyiv(20, 9, 40), kyiv(20, 22, 30), kyiv(21, 23, 59), kyiv(22, 0, 10)):
        s.prompt(at)
        s.assistant(at + MIN, output=10)  # responses are not prompts
    agent = s.subagent()
    agent.task_prompt(kyiv(18, 3))  # a subagent's task is not a prompt either
    agent.assistant(kyiv(18, 3, 1), output=5)
    sync(store, fake_claude.root)
    import_history(store, fake_claude.root)

    tv = view(store, "2026-11-14", tz=KYIV)

    # Mon 14:00; Fri 09:15 and 09:40; Fri 22:30; Sat 23:59; Sun 00:10 (still Saturday in UTC)
    assert tv.punch == every_cell({(0, 14): 1, (4, 9): 2, (4, 22): 1, (5, 23): 1, (6, 0): 1})
    assert (tv.busiest_hour, tv.late_share, tv.weekend_share) == (9, 2 / 6, 2 / 6)
    assert (tv.punch_from, tv.heatmap[nov(14)], tv.total) == (nov(16), 1.0, 7.0)  # the calendar has the history too

    utc = view(store, "2026-11-14")
    assert utc.punch == every_cell({(0, 12): 1, (4, 7): 2, (4, 20): 1, (5, 21): 1, (5, 22): 1})
    assert (utc.busiest_hour, utc.late_share, utc.weekend_share) == (7, 1 / 6, 2 / 6)

    before = view(store, "2026-11-14", "2026-11-15", tz=KYIV)  # days the transcripts do not cover
    assert (before.punch, before.punch_from, before.busiest_hour, before.late_share, before.weekend_share) == (
        {}, None, None, None, None)  # no hours to count, which is not zero prompts at every hour
    assert before.active_days == 1


def test_streaks_and_most_active_day(fake_claude, store):
    for day in (30, 31):
        fake_claude.history(datetime(2026, 10, day, 9, tzinfo=UTC), "fix the test", "/work/alpha")  # history only
    s = fake_claude.session("/work/alpha")
    prompts = {nov(1): 1, nov(2): 1, nov(3): 2, nov(10): 3, nov(11): 1, nov(21): 1, nov(22): 3}
    for day, count in prompts.items():
        for n in range(count):
            at = datetime.combine(day, time(9 + n), tzinfo=UTC)
            s.prompt(at)
            s.assistant(at + MIN, output=50_000 if day == nov(2) else 10)  # Nov 2 costs the most
    sync(store, fake_claude.root)
    import_history(store, fake_claude.root)

    tv = view(store, "2026-10-01")  # Oct 1 to today, Nov 22

    assert (tv.active_days, tv.days_with_data) == (9, 24)  # the data begins with the history on Oct 30
    assert (tv.current_streak, tv.longest_streak) == (2, 5)  # Nov 21–22; Oct 30 – Nov 3 counts the history days
    assert tv.most_active_day == (nov(10), 3.0)  # Nov 22 has as many prompts: the first such day wins
    by_cost = view(store, "2026-10-01", metric="cost")
    assert by_cost.most_active_day is not None and by_cost.most_active_day[0] == nov(2)
    # Days and streaks count prompts, whatever the calendar shows.
    assert (by_cost.active_days, by_cost.current_streak, by_cost.longest_streak) == (9, 2, 5)
    # A day without a prompt yet does not end the streak until it is over.
    assert view(store, "2026-10-01", now=NOW + timedelta(days=1)).current_streak == 2
    assert view(store, "2026-10-01", now=NOW + timedelta(days=2)).current_streak == 0

    idle = view(store, "2026-11-04", "2026-11-09")  # the transcripts cover these days, but nothing happened
    assert (idle.empty, idle.active_days, idle.days_with_data, idle.total, idle.most_active_day) == (
        False, 0, 6, 0.0, None)  # zeros to draw, not a period without data
    quiet = view(store, "2025-01-01", "2025-12-31")  # before any data
    assert (quiet.active_days, quiet.days_with_data, quiet.current_streak, quiet.longest_streak) == (0, 0, 0, 0)
    assert (quiet.most_active_day, quiet.total, quiet.empty) == (None, None, True)


def test_year_boundary_and_dst(fake_claude, store):
    s = fake_claude.session("/work/alpha")
    for at in (
        datetime(2025, 12, 31, 21, 30, tzinfo=UTC),  # 23:30 on Wednesday, Dec 31 in Kyiv
        datetime(2025, 12, 31, 22, 30, tzinfo=UTC),  # 00:30 on Thursday, Jan 1 in Kyiv, still Dec 31 in UTC
        datetime(2026, 3, 29, 0, 30, tzinfo=UTC),  # 02:30 on Sunday, Mar 29, before the clocks go forward
        datetime(2026, 3, 29, 1, 30, tzinfo=UTC),  # 04:30: the hour from 03:00 never happens that night
        datetime(2026, 10, 25, 0, 30, tzinfo=UTC),  # 03:30 on Sunday, Oct 25, summer time
        datetime(2026, 10, 25, 1, 30, tzinfo=UTC),  # 03:30 again: the clocks went back an hour at 04:00
    ):
        s.prompt(at)
        s.assistant(at + MIN, output=10)
    sync(store, fake_claude.root)

    old = view(store, "2025-01-01", "2025-12-31", tz=KYIV)
    new = view(store, "2026-01-01", "2026-12-31", tz=KYIV)

    assert (old.year, new.year) == (2025, 2026)
    assert (len(old.heatmap), min(old.heatmap), max(old.heatmap)) == (365, date(2025, 1, 1), date(2025, 12, 31))
    assert (old.heatmap[date(2025, 12, 30)], old.heatmap[date(2025, 12, 31)], old.total) == (None, 1.0, 1.0)
    assert old.punch == every_cell({(2, 23): 1})
    assert (len(new.heatmap), new.heatmap[date(2026, 1, 1)], new.total) == (326, 1.0, 5.0)
    assert (new.heatmap[date(2026, 3, 29)], new.heatmap[date(2026, 10, 25)]) == (2.0, 2.0)
    assert new.punch == every_cell({(3, 0): 1, (6, 2): 1, (6, 3): 2, (6, 4): 1})
    # A streak over New Year is cut where the years meet; the last day of a past year is its 'today'.
    assert (old.current_streak, old.longest_streak, new.current_streak, new.longest_streak) == (1, 1, 0, 1)

    utc = view(store, "2025-01-01", "2025-12-31")
    assert (utc.heatmap[date(2025, 12, 31)], utc.punch[2, 21], utc.punch[2, 22]) == (2.0, 1, 1)


def test_the_year_of_the_view_comes_from_its_period(fake_claude, store):
    s = fake_claude.session("/work/alpha")
    s.prompt(T)
    s.assistant(T + MIN, output=10)
    sync(store, fake_claude.root)

    # A year, whole or through today (as --year and --period ytd give it), or begun on New Year's Day.
    for since, until, year in (("2025-01-01", "2025-12-31", 2025), ("2026-01-01", None, 2026),
                               ("2026-01-01", "2026-03-31", 2026), ("2026-01-01", "2026-01-01", 2026)):
        assert view(store, since, until).year == year, (since, until)
    # The last 12 months, a period that begins on another day, and one that runs into the next year are no year.
    for since, until in (("2025-11-23", None), ("2026-02-01", "2026-12-31"), ("2025-01-01", "2026-01-01")):
        assert view(store, since, until).year is None, (since, until)
    # The year follows the days of --tz: Jan 1 in Kyiv begins at 22:00 UTC on Dec 31.
    assert view(store, "2026-01-01", tz=KYIV).year == 2026


def test_both_times_merge_their_spans_and_split_them_between_the_local_days_of_the_period():
    assert merge_spans([(5.0, 9.0), (1.0, 3.0), (3.0, 4.0), (8.0, 12.0)]) == [(1.0, 4.0), (5.0, 12.0)]  # touching join
    assert merge_spans([]) == []
    period = parse_period(period=None, since="2026-10-24", until="2026-10-27", now=NOW, tz=KYIV, data_start=None)
    start, end = period.start.timestamp(), period.end.timestamp()
    long_day = datetime(2026, 10, 25, tzinfo=KYIV).timestamp(), datetime(2026, 10, 26, tzinfo=KYIV).timestamp()
    spans = [(start - 600, start + 600), long_day, (end - 60, end + 60)]
    # The parts outside the period are left out; Oct 25 is 25 hours long in Kyiv; a day without a span has zero.
    assert seconds_by_day(spans, period) == {date(2026, 10, 24): 600.0, date(2026, 10, 25): 25 * 3600.0,
                                             date(2026, 10, 26): 0.0, date(2026, 10, 27): 60.0}


def test_claude_time_merges_overlapping_turns_and_caps_at_24h(fake_claude, store):
    a = fake_claude.session("/work/alpha", "a")
    a.prompt(T)
    a.system("turn_duration", T + 10 * MIN, durationMs=10 * 60_000)  # 10:00–10:10
    a.prompt(T + 60 * MIN)
    a.system("turn_duration", T + 90 * MIN, durationMs=30 * 60_000)  # 11:00–11:30
    b = fake_claude.session("/work/beta", "b")
    b.prompt(T + 5 * MIN)
    b.system("turn_duration", T + 20 * MIN, durationMs=15 * 60_000)  # 10:05–10:20, beside a's first turn
    # Oct 25 in Kyiv is 25 hours long, as the clocks go back an hour; a turn runs through all of it.
    c = fake_claude.session("/work/gamma", "c")
    begun, ended = datetime(2026, 10, 24, 21, tzinfo=KYIV), datetime(2026, 10, 26, 2, tzinfo=KYIV)
    c.prompt(begun)
    c.system("turn_duration", ended, durationMs=(ended.timestamp() - begun.timestamp()) * 1000)  # 30 hours
    sync(store, fake_claude.root)

    # Parallel turns count once: 10:00–10:20 and 11:00–11:30.
    assert claude_time(dataset(store, "2026-11-20", "2026-11-20")) == {nov(20): 50 * 60.0}
    # 21:00 to midnight, the whole day but at most 24 hours of it, and midnight to 02:00.
    assert claude_time(dataset(store, "2026-10-24", "2026-10-26", tz=KYIV)) == {
        date(2026, 10, 24): 3 * 3600.0, date(2026, 10, 25): 24 * 3600.0, date(2026, 10, 26): 2 * 3600.0}


def test_claude_time_is_cut_to_its_session_and_split_at_local_midnight(fake_claude, store):
    d = fake_claude.session("/work/alpha", "d")
    d.prompt(T)  # 10:00, the session's first record
    d.system("turn_duration", T + 30 * MIN, durationMs=2 * 3600_000)  # says 08:30–10:30, before the session began
    d.system("turn_duration", T + 40 * MIN)  # without a duration: nothing to count
    e = fake_claude.session("/work/beta", "e")
    late = datetime(2026, 11, 21, 23, 50, tzinfo=KYIV)
    e.prompt(late)
    e.system("turn_duration", late + 30 * MIN, durationMs=30 * 60_000)  # 23:50–00:20 in Kyiv
    sync(store, fake_claude.root)

    assert claude_time(dataset(store, "2026-11-20", "2026-11-20")) == {nov(20): 30 * 60.0}
    assert claude_time(dataset(store, "2026-11-21", tz=KYIV)) == {nov(21): 10 * 60.0, nov(22): 20 * 60.0}
    assert claude_time(dataset(store, "2026-11-22", tz=KYIV)) == {nov(22): 20 * 60.0}  # the period's part of it
    assert claude_time(dataset(store, "2026-11-21", "2026-11-21", tz=KYIV)) == {nov(21): 10 * 60.0}  # at either end
    assert claude_time(dataset(store, "2026-11-21", "2026-11-21")) == {nov(21): 30 * 60.0}  # all of it in UTC
    assert claude_time(dataset(store, "2026-11-10", "2026-11-15")) == {}


def test_claude_time_of_a_period_keeps_the_part_of_a_turn_that_ends_after_it(fake_claude, store):
    f = fake_claude.session("/work/alpha", "f")
    late = datetime(2026, 11, 20, 23, 30, tzinfo=UTC)
    f.prompt(late)
    f.system("turn_duration", late + 60 * MIN, durationMs=2 * 3600_000)  # says 22:30–00:30; its session's: 23:30–00:30
    f.prompt(late + 90 * MIN)
    f.system("turn_duration", late + 100 * MIN, durationMs=10 * 60_000)  # 01:00–01:10, after the period
    g = fake_claude.session("/work/beta", "g")
    g.prompt(late - 30 * MIN)
    g.system("turn_duration", late + 45 * MIN, durationMs=75 * 60_000)  # 23:00–00:15, beside f's first turn
    sync(store, fake_claude.root)

    # The last day of a period counts what it does inside a longer one: 23:00 to midnight, the two turns once.
    assert claude_time(dataset(store, "2026-11-20", "2026-11-20")) == {nov(20): 60 * 60.0}
    assert claude_time(dataset(store, "2026-11-20", "2026-11-21")) == {nov(20): 60 * 60.0, nov(21): 40 * 60.0}
    assert view(store, "2026-11-20", "2026-11-20").claude_time == 60 * 60.0
    # The filters choose these turns as they choose the others.
    assert claude_time(dataset(store, "2026-11-20", "2026-11-20", project="alpha")) == {nov(20): 30 * 60.0}


# The command


@pytest.fixture
def run_time(monkeypatch, capsys):
    """run(*flags) → (exit code, stdout, stderr) of `ccs stat time` at 80 columns without colour, in UTC, at noon
    UTC on Sunday, Nov 22, 2026."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def run(*flags: str) -> tuple[int, str, str]:
        code = main(["time", "--tz", "UTC", "--color", "never", "--width", "80", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return run


def test_time_with_no_data_says_so(tmp_path, run_time, golden):
    code, screen, err = run_time()  # no Claude Code folder at all

    assert (code, err) == (0, "")
    assert screen.splitlines()[:2] == ["Time · last 12 months (Nov 23, 2025 – Nov 22, 2026)",
                                       "No Claude Code data for this period."]
    golden("time_empty_80", screen)
    (tmp_path / "claude" / "projects").mkdir(parents=True)  # a folder without transcripts
    assert run_time() == (0, screen, "")
    FakeClaude(tmp_path / "claude").session("/work/alpha").api_error(NOW - timedelta(hours=1))  # <synthetic> only
    assert run_time() == (0, screen, "")

    code, out, err = run_time("--json")
    doc = json.loads(out)
    assert (code, err, doc["empty"], doc["total"], doc["active_days"], doc["most_active_day"]) == (
        0, "", True, None, 0, None)
    assert (doc["active_time"], doc["claude_time"]) == (None, None)
    assert (len(doc["heatmap"]), set(doc["heatmap"].values()), doc["punch"]) == (365, {None}, [])  # no hours


def test_time_json_and_csv_carry_the_numbers_of_the_screen(fake_claude, run_time):
    s = fake_claude.session("/work/alpha")
    for at in (T, T + MIN, T + timedelta(days=1), datetime(2026, 11, 21, 22, 30, tzinfo=UTC)):  # Fri, Fri, Sat, Sat
        s.prompt(at)
        s.assistant(at + 2 * MIN, output=10)

    screen = run_time()[1]
    doc = json.loads(run_time("--json")[1])

    assert (doc["schema_version"], doc["metric"], doc["year"]) == (1, "prompts", None)
    assert doc["label"] == "last 12 months (Nov 23, 2025 – Nov 22, 2026)"
    assert sum(v for v in doc["heatmap"].values() if v is not None) == doc["total"] == 4.0
    assert (doc["heatmap"]["2026-11-19"], doc["heatmap"]["2026-11-20"], doc["heatmap"]["2026-11-22"]) == (None, 2, 0)
    # The punch card is a row per local weekday (0 = Monday) and hour, Monday 0:00 first, zeros included.
    punch = doc["punch"]
    assert [(row["weekday"], row["hour"]) for row in punch] == [(d, h) for d in range(7) for h in range(24)]
    assert punch[0] == {"weekday": 0, "hour": 0, "prompts": 0}
    assert [row for row in punch if row["prompts"]] == [{"weekday": 4, "hour": 10, "prompts": 2},
                                                         {"weekday": 5, "hour": 10, "prompts": 1},
                                                         {"weekday": 5, "hour": 22, "prompts": 1}]
    assert (doc["active_days"], doc["days_with_data"], doc["current_streak"], doc["longest_streak"]) == (2, 3, 2, 2)
    assert (doc["most_active_day"], doc["busiest_hour"], doc["late_share"], doc["weekend_share"]) == (
        ["2026-11-20", 2.0], 10, 0.25, 0.5)
    for shown in ("Prompts per day · 4 in all", "2 of 3", "2 days", "longest 2 days", "Fri, Nov 20", "2 prompts",
                  "busiest hour 10:00 · 25% after 22:00 · 50% on weekends"):
        assert shown in screen

    rows = run_time("--csv")[1].splitlines()
    assert (rows[0], rows[1], len(rows)) == ("day,prompts", "2025-11-23,", 366)  # blank: a day without data
    assert rows[-3:] == ["2026-11-20,2.0", "2026-11-21,2.0", "2026-11-22,0.0"]


def test_time_takes_a_year_a_period_and_a_metric(fake_claude, run_time):
    s = fake_claude.session("/work/alpha")
    for at in (datetime(2025, 6, 2, 9, tzinfo=UTC), T):
        s.prompt(at)
        s.assistant(at + MIN, output=10)
    s.assistant(T + 2 * MIN, model="claude-future-9", output=5)  # a model without a price

    def doc(*flags: str) -> dict:
        code, out, err = run_time("--json", *flags)
        assert (code, err) == (0, "")
        return json.loads(out)

    past = doc("--year", "2025")
    assert (past["label"], past["year"], len(past["heatmap"]), past["total"]) == ("2025", 2025, 365, 1.0)
    leap = doc("--year", "2024")
    assert (leap["year"], len(leap["heatmap"]), leap["heatmap"]["2024-02-29"]) == (2024, 366, None)
    week = doc("--period", "7d")
    assert (week["label"], len(week["heatmap"]), week["year"]) == ("last 7 days (Nov 16 – Nov 22)", 7, None)
    ytd = doc("--period", "ytd")  # the days of --year 2026, so its year too
    assert (ytd["label"], ytd["year"], len(ytd["heatmap"])) == ("year to date (Jan 1 – Nov 22)", 2026, 326)
    cost = doc("--metric", "cost")  # the last 12 months: June 2025 is before them
    assert (cost["metric"], cost["partial"], cost["total"]) == ("cost", True, pytest.approx(opus(output=10)))
    screen = run_time("--metric", "cost")[1]
    assert "cost = API-equivalent at list price" in screen and "Cost per day · $0.00+ in all" in screen

    assert run_time("--year", "2025", "--since", "2025-03-01") == (
        1, "", "ccs stat: --year cannot be combined with --since\n")
    assert run_time("--year", "2027") == (1, "", "ccs stat: --year needs a year from 1 to 2026, got 2027\n")


def test_claude_time_stands_beside_your_active_time(fake_claude, store, run_time):
    s = fake_claude.session("/work/alpha")
    s.prompt(T)
    s.assistant(T + MIN, output=10)
    s.assistant(T + 3 * MIN, output=10)
    s.system("turn_duration", T + 3 * MIN, durationMs=3 * 60_000)  # Claude worked 10:00–10:03
    s.prompt(T + 10 * MIN)  # 7 minutes later: 5 of them count as your active time
    s.assistant(T + 12 * MIN, output=10)
    s.system("turn_duration", T + 12 * MIN, durationMs=2 * 60_000)
    sync(store, fake_claude.root)

    tv = view(store, "2026-11-16")
    assert (tv.claude_time, tv.active_time) == (300.0, pytest.approx(600.0))  # 3 + 2 minutes; 1 + 2 + 5 + 2
    assert tv.active_time == pytest.approx(view(store, "2026-11-16", metric="hours").total * 3600)  # the calendar's
    idle = view(store, "2026-11-21", "2026-11-22")  # the transcripts cover these days: nothing is zero
    before = view(store, "2026-11-01", "2026-11-05")  # and not these: no data
    assert (idle.claude_time, idle.active_time, before.claude_time, before.active_time) == (0.0, 0.0, None, None)

    doc = json.loads(run_time("--json")[1])
    assert (doc["claude_time"], doc["active_time"]) == (300.0, pytest.approx(600.0))
    screen_text = run_time()[1]
    for shown in ("╭ Claude time", "│ 5m ", "│ you 10m active"):
        assert shown in screen_text


def test_time_compact_reaches_the_screen_and_no_line_wraps(fake_claude, run_time):
    fake_claude.history(datetime(2026, 11, 10, 9, tzinfo=UTC), "fix the test", "/work/alpha")  # hours since Nov 15
    s = fake_claude.session("/work/alpha")
    for at in (datetime(2026, 11, 15, 23, 10, tzinfo=UTC), datetime(2026, 11, 21, 22, 30, tzinfo=UTC)):  # Sun, Sat
        s.prompt(at)  # every prompt late on a weekend: 'busiest hour 22:00 · 100% after 22:00 · 100% on weekends'
        s.assistant(at + MIN, output=10)

    full = run_time("--width", "60", "--metric", "cost")[1].splitlines()
    code, out, err = run_time("--width", "60", "--metric", "cost", "--compact")
    lines = out.splitlines()

    # 2 + 8 + 1 + 10 + 1 + 10 rows: the title and the caption, two rows of two tiles, a blank row, the calendar, a
    # blank row and the hours; with --compact 1 + 3 + 10 + 10: the caption shares the title line, the stats take
    # three lines, the streak beside the active days, and there are no blank rows.
    assert (code, err, len(full), len(lines)) == (0, "", 32, 24)
    assert max(cell_len(line) for line in full + lines) <= 60
    assert lines[0] == "Time · last 12 months… · cost = API-equivalent at list price"  # the period gives way
    assert [line.split("  ")[0] for line in lines[1:4]] == ["Active days", "Most active day", "Claude time"]
    assert lines[1].rstrip().endswith("   streak 1 day, longest 1 day")  # the grid pads its last column
    for drawn in (full, lines):  # the hours' head and summary stay a line each around the punch card's 8 rows
        assert drawn[-10] == "Prompts by weekday and hour · since Nov 15"
        assert drawn[-1] == "     busiest hour 22:00 · 100% after 22:00 · 100% on weeken…"  # 61 wide, so cut
    # Days the transcripts do not cover have a note for the hours, which fits too.
    history_only = run_time("--width", "60", "--compact", "--since", "2026-11-10", "--until", "2026-11-12")[1]
    assert history_only.splitlines()[-2:] == ["Prompts by weekday and hour",
                                              "     no data: no transcript covers these days"]
    assert max(cell_len(line) for line in history_only.splitlines()) <= 60


def test_the_time_model_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.timeview, ccs.stat.commands.time; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The screen


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> dict[str, TimeView]:
    """The demo's 120 days through Dec 2, 2026, synced and loaded as `ccs stat time` does it, in UTC: the time view
    of the last 12 months by prompts and by cost."""
    root = tmp_path_factory.mktemp("demo")
    make_demo(root / "claude", today=date(2026, 12, 2))
    env = {"CLAUDE_CONFIG_DIR": str(root / "claude"), "CCSTAT_DATA_DIR": str(root / "data"),
           "XDG_CACHE_HOME": str(root / "cache"), "CCSTAT_NOW": "2026-12-02T12:00:00+00:00"}
    ctx = AppContext.from_args(argparse.Namespace(tz="UTC"), env)
    store = load_store(ctx)
    try:
        ds = load_dataset(ctx, ctx.args, store, year_period(ctx, store), with_previous=False)
        return {metric: build_time(ds, metric=metric) for metric in ("prompts", "cost")}
    finally:
        store.close()


def screen(tv: TimeView, width: int, *, compact: bool = False) -> str:
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_time(tv, get_theme("dark"), width=width, compact=compact))
    return console.export_text()


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_time_screen_renders_at_60_80_100_120_columns(demo, golden, width):
    text = screen(demo["prompts"], width)

    golden(f"time_{width}", text)
    assert max(cell_len(line) for line in text.splitlines()) <= width


def test_time_screen_of_cost_formats_dollars(demo, golden):
    text = screen(demo["cost"], 80)

    golden("time_cost_80", text)
    assert max(cell_len(line) for line in text.splitlines()) <= 80


@pytest.mark.parametrize("metric", ["prompts", "cost"])
def test_time_screen_with_compact_fits_a_24_row_terminal(demo, golden, metric):
    text = screen(demo[metric], 60, compact=True)

    golden("time_compact_cost_60" if metric == "cost" else "time_compact_60", text)
    lines = text.splitlines()
    assert len(lines) <= 24
    assert max(cell_len(line) for line in lines) <= 60
    for width in (60, 80, 100, 120):
        lines = screen(demo[metric], width, compact=True).splitlines()
        assert len(lines) <= 24, width
        assert max(cell_len(line) for line in lines) <= width, width
        # The dollars say what they are on the title line, which has room for the whole period from 100 columns.
        assert lines[0].endswith(" · cost = API-equivalent at list price") is (metric == "cost"), width
        assert lines[0].startswith("Time · last 12 months (Dec 3, 2025 – Dec 2, 2026)") is (
            metric == "prompts" or width >= 100), width


def test_a_calendar_narrower_than_the_period_says_it_draws_the_newest_weeks(demo):
    """A year is 53 weeks, 111 columns: narrower, the calendar keeps the newest weeks, and its label says how many,
    so that '629 in all', the whole period's, is not taken for what it draws."""
    for width, label in ((60, "Prompts per day · 629 in all · the newest 28 weeks"),
                         (80, "Prompts per day · 629 in all · the newest 38 weeks"),
                         (120, "Prompts per day · 629 in all")):
        for compact in (False, True):
            text = screen(demo["prompts"], width, compact=compact)
            assert next(line for line in text.splitlines() if line.startswith("Prompts per day")).rstrip() == label


def test_time_screen_with_little_data_keeps_no_data_apart_from_zero(fake_claude, store, golden):
    fake_claude.history(datetime(2026, 11, 10, 9, tzinfo=UTC), "fix the test", "/work/alpha")  # history from Nov 10
    s = fake_claude.session("/work/alpha")
    s.prompt(T)  # the transcripts begin on Nov 20
    s.assistant(T + MIN, output=10)
    sync(store, fake_claude.root)
    import_history(store, fake_claude.root)

    tv = view(store, "2025-11-23")
    text = screen(tv, 60)
    golden("time_little_data_60", text)
    # A response without a recorded turn: Claude's time is not known, which is not zero; yours is a minute.
    assert (tv.claude_time, tv.active_time) == (None, pytest.approx(60.0))
    assert max(cell_len(line) for line in text.splitlines()) <= 60

    history_only = screen(view(store, "2026-11-10", "2026-11-12", metric="cost"), 80)  # days without the hours
    for shown in ("1 of 3", "│ —", "│ no data", "Cost per day · no data", "no data: no transcript covers these days"):
        assert shown in history_only
    rows = history_only.splitlines()  # nor the time Claude worked or you were active
    top = next(i for i, line in enumerate(rows) if "╭ Claude time" in line)
    column = rows[top].index("╭ Claude time")
    assert (rows[top + 1][column:].split(), rows[top + 2][column:].split()) == (["│", "—", "│"],
                                                                                ["│", "no", "data", "│"])
    idle = screen(view(store, "2026-11-21", "2026-11-22"), 80)  # covered days without a prompt: zeros
    for shown in ("0 of 2", "longest 0 days", "0 prompts", "Prompts per day · 0 in all", "no prompts on these days"):
        assert shown in idle
    assert "Sat  · · ·" in idle  # the punch card draws the zeros


def test_time_screen_of_active_time_and_lines_shows_their_units(fake_claude, store):
    a = fake_claude.session("/work/alpha", "a")
    a.prompt(T)  # Friday, Nov 20: 3 minutes of work and 3 lines changed
    [edit] = a.assistant(T + MIN, output=10, tool_uses=[("Edit", EDIT)])
    a.tool_result(T + 2 * MIN, edit, tool_use_result=EDIT_RESULT)
    a.assistant(T + 3 * MIN, output=10)
    b = fake_claude.session("/work/alpha", "b")
    b.prompt(T + timedelta(days=1))  # Saturday: a minute of work, no lines
    b.assistant(T + timedelta(days=1, minutes=1), output=10)
    sync(store, fake_claude.root)

    hours, lines = view(store, "2026-11-16", metric="hours"), view(store, "2026-11-16", metric="lines")

    want = {  # the calendar's caption, the most active day's tile and the legend
        "hours": (hours, ["Active time per day · 4m in all", "│ Fri, Nov 20", "│ 3m active", "· 0s  ░ ≤1m  █ >1m"],
                  "Most active day  Fri, Nov 20  3m active"),
        "lines": (lines, ["Lines changed per day · 3 in all", "│ Fri, Nov 20", "│ 3 lines", "· 0  ░ ≤3"],
                  "Most active day  Fri, Nov 20  3 lines"),
    }
    for metric, (tv, shown, compact_line) in want.items():
        text = screen(tv, 80)
        for part in shown:
            assert part in text, (metric, part)
        assert "API-equivalent" not in text, metric  # the cost caption is for dollars only
        compact = [line.rstrip() for line in screen(tv, 60, compact=True).splitlines()]  # the grid pads its columns
        assert compact_line in compact, metric


@pytest.mark.parametrize("year", [2024, 2012])  # 2012 begins on a Sunday, so its days reach into a 54th week
def test_time_screen_draws_every_day_of_a_leap_year(fake_claude, store, year):
    leap_day = date(year, 2, 29)
    s = fake_claude.session("/work/alpha")
    for day in (date(year, 1, 1), leap_day, date(year, 12, 31)):
        at = datetime.combine(day, time(12), tzinfo=UTC)
        s.prompt(at)
        s.assistant(at + MIN, output=10)
    sync(store, fake_claude.root)

    tv = view(store, f"{year}-01-01", f"{year}-12-31")
    drawn = screen(tv, 120).splitlines()

    assert (tv.year, len(tv.heatmap), tv.days_with_data, tv.heatmap[leap_day], tv.total) == (year, 366, 366, 1.0, 3.0)
    assert max(cell_len(line) for line in drawn) <= 120
    top = next(i for i, line in enumerate(drawn) if line.startswith("Prompts per day")) + 2  # past the months
    grid = [row[5::2] for row in drawn[top:top + 7]]  # Monday to Sunday: a cell every other column
    assert sum(len(row.replace(" ", "")) for row in grid) == 366  # each day a '·' or a mark, none cut off
    first_monday = date(year, 1, 1) - timedelta(days=date(year, 1, 1).weekday())
    assert grid[leap_day.weekday()][(leap_day - first_monday).days // 7] == "░"  # its one level, by density
    assert len(grid[0]) == (54 if year == 2012 else 53)  # the weeks, through the Monday of Dec 31 or Dec 30
