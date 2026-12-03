"""Aggregates over a Dataset's facts: money and token totals, values per day that keep days without data apart from
zero, project labels, streaks, percentiles, changes against the previous period, active time, the peak context of
each session and the daily metrics behind the heatmaps and sparklines."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import (
    METRICS,
    Money,
    TokenTotals,
    active_time,
    by_day,
    current_streak,
    daily_metric,
    delta_pct,
    longest_streak,
    percentile,
    project_labels,
    session_peak_fill,
    token_totals,
    tokens_total,
    total_cost,
)
from ccs.stat.metrics.dataset import Dataset, Msg
from ccs.stat.metrics.period import parse_period
from ccs.stat.pricing import PriceTable

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
BASE = Msg(ts=T.timestamp(), day=date(2026, 11, 20), session_id="s1", project="/work/alpha", agent_id=None,
           agent_kind="main", agent_type=None, run_id=None, model="claude-opus-5-5", family="opus", effort="high",
           input=0, output=0, cw5=0, cw1h=0, read=0, thinking=0, web_search=0, context=None, window=1_000_000,
           is_extra=False, cost=0.0, priced=True, speed="standard", cache_ttl=3600)


def nov(day):
    return date(2026, 11, day)


def days(since, until):
    return parse_period(period=None, since=since, until=until, now=NOW, tz=UTC, data_start=None)


def test_money_and_token_totals_add_up_and_flag_unpriced_models():
    msgs = [BASE._replace(cost=1.25, input=100, output=50, cw5=10, cw1h=20, read=820, thinking=30),
            BASE._replace(cost=0.5, output=10, read=90),
            BASE._replace(model="claude-future-9", cost=0.0, priced=False, input=5, output=5)]

    assert total_cost(msgs) == Money(usd=1.75, partial=True)  # a lower bound: one model has no price
    assert total_cost(msgs[:2]) == Money(usd=1.75, partial=False)
    assert total_cost([]) == Money(usd=0.0, partial=False)

    totals = token_totals(msgs)
    assert totals == TokenTotals(input=105, output=65, cw5=10, cw1h=20, read=910, thinking=30)
    assert (totals.cache_write, totals.total) == (30, 105 + 65 + 30 + 910)  # thinking is inside output already
    assert totals.cache_share == pytest.approx(910 / (105 + 30 + 910))
    assert token_totals([]) == TokenTotals(0, 0, 0, 0, 0, 0)
    assert token_totals([]).cache_share is None


def test_a_response_and_a_total_count_their_tokens_the_same_way():
    msg = BASE._replace(input=100, output=50, cw5=10, cw1h=20, read=820, thinking=30)

    assert tokens_total(msg) == 100 + 50 + 10 + 20 + 820  # thinking is inside output already
    assert tokens_total(token_totals([msg, msg])) == token_totals([msg, msg]).total == 2 * tokens_total(msg)


def test_by_day_returns_none_for_days_outside_coverage():
    items = [SimpleNamespace(day=nov(19), value=2.0), SimpleNamespace(day=nov(19), value=0.5),
             SimpleNamespace(day=nov(21), value=1.0), SimpleNamespace(day=nov(25), value=9.0)]  # the last is later

    values = by_day(items, days("2026-11-18", "2026-11-22"), lambda item: item.value, lambda day: day >= nov(19))

    assert values == [(nov(18), None), (nov(19), 2.5), (nov(20), 0.0), (nov(21), 1.0), (nov(22), 0.0)]


def test_project_labels_disambiguate_same_basename():
    paths = ["/work/alpha", "/srv/alpha", "/home/me/Beta", "/a/x/api", "/b/x/api", "/work/alpha", "/x/api"]

    assert project_labels(paths) == {"/work/alpha": "work/alpha", "/srv/alpha": "srv/alpha", "/home/me/Beta": "Beta",
                                     "/a/x/api": "a/x/api", "/b/x/api": "b/x/api", "/x/api": "x/api"}
    assert project_labels(["/work/tool/", "C:\\Users\\me\\game", "/"]) == {
        "/work/tool/": "tool", "C:\\Users\\me\\game": "game", "/": "/"}
    assert project_labels(["/a/b", "/a/b/"]) == {"/a/b": "/a/b", "/a/b/": "/a/b/"}  # nothing tells them apart
    assert project_labels([]) == {}


def test_streaks():
    active = {nov(1), nov(2), nov(3), nov(10), nov(11), nov(20), nov(21), nov(22), nov(23)}

    assert current_streak(active, nov(23)) == 4  # ends today
    assert current_streak(active, nov(24)) == 4  # ends yesterday: today is not over yet
    assert current_streak(active, nov(25)) == 0
    assert current_streak(active, nov(11)) == 2
    assert current_streak(set(), nov(1)) == 0
    assert longest_streak(active) == 4
    assert longest_streak({date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 1), nov(5)}) == 3  # over New Year
    assert longest_streak(set()) == 0


def test_percentile_interpolates_and_delta_is_in_percent_points():
    assert percentile([], 90) is None
    assert percentile([0.4], 90) == 0.4
    assert percentile([5, 1, 4, 2, 3], 50) == 3
    assert percentile([5, 1, 4, 2, 3], 90) == pytest.approx(4.6)  # linear between the ranks
    assert (percentile([5, 1, 4, 2, 3], 0), percentile([5, 1, 4, 2, 3], 100)) == (1, 5)
    with pytest.raises(ValueError, match="percentile 101 is not between 0 and 100"):
        percentile([1.0], 101)

    assert delta_pct(118.0, 100.0) == pytest.approx(18.0)  # what render.fmt.fmt_delta takes
    assert delta_pct(97.0, 100.0) == pytest.approx(-3.0)
    assert delta_pct(5.0, None) is None  # no comparable previous period
    assert delta_pct(5.0, 0.0) is None  # growth from nothing has no percentage
    assert delta_pct(0.0, 0.0) == 0.0


def test_active_time_caps_gaps_and_merges_parallel_streams():
    t = 1_800_000_000.0

    assert active_time({"a": [t, t + 60, t + 180, t + 1380]}) == 60 + 120 + 300  # a 20-minute gap counts 5
    assert active_time({"a": [t + 60, t, t + 60]}) == 60  # any order; a repeated moment adds nothing
    assert active_time({"a": [t]}) == 0 and active_time({}) == 0
    assert active_time({"a": [t, t + 100], "b": [t + 50, t + 200]}) == 200  # parallel sessions count once
    assert active_time({"a": [t, t + 100], "b": [t + 1000, t + 1100]}) == 200
    assert active_time({"a": [t, t + 600]}, cap=60) == 60


def test_session_peak_fill_uses_main_thread_turns():
    msgs = [BASE._replace(context=500_000), BASE._replace(context=800_000),
            BASE._replace(agent_kind="subagent", context=950_000),  # a subagent has a context of its own
            BASE._replace(context=None, is_extra=True),
            BASE._replace(session_id="s2", context=150_000, window=200_000),
            BASE._replace(session_id="s3", context=10_000, window=None)]  # a model with no known window

    assert session_peak_fill(msgs) == {"s1": 0.8, "s2": 0.75}


def test_daily_metric_values_and_none_outside_coverage(fake_claude, tmp_path):
    a = fake_claude.session("/work/alpha", "a")
    a.prompt(T)  # the transcripts begin on Nov 20
    a.assistant(T + MIN, input=1000, output=500, read=4000)
    a.prompt(T + 3 * MIN)
    a.assistant(T + 23 * MIN, output=100)  # 20 minutes later: counts as 5
    b = fake_claude.session("/work/beta", "b")
    b.assistant(T + timedelta(days=1), output=50)  # Nov 21, a response only
    late = datetime(2026, 11, 21, 23, 58, tzinfo=UTC)
    b.prompt(late)
    b.assistant(late + 4 * MIN, output=10)  # 00:02 on Nov 22: the 4 minutes are split between the days
    store = Store.open(tmp_path / "archive.db")
    sync(store, fake_claude.root)
    at = (T + 2 * MIN).timestamp()
    store.upsert_rows("tool_calls", [{"id": "t1", "session_id": "a", "agent_kind": "main", "ts": at,
                                      "tool": "Edit", "is_error": 0}])
    store.upsert_rows("edits", [{"id": "t1", "session_id": "a", "agent_kind": "main", "ts": at, "tool": "Edit",
                                 "file_path": "/work/alpha/x.py", "op": "edit", "added": 7, "removed": 2,
                                 "method": "patch"}])
    ds = Dataset.load(store, days("2026-11-19", "2026-11-22"), PRICES)
    values = {name: daily_metric(ds, name) for name in METRICS}
    store.close()  # each metric read the tables it needs while the archive was open

    def opus(**tokens):
        return PRICES.cost("claude-opus-5-5", **{"input": 0, "output": 0, "cache_write_5m": 0, "cache_write_1h": 0,
                                                 "cache_read": 0, **tokens})

    def metric(name):
        return values[name]

    assert metric("prompts") == {nov(19): None, nov(20): 2.0, nov(21): 1.0, nov(22): 0.0}
    assert metric("sessions") == {nov(19): None, nov(20): 1.0, nov(21): 1.0, nov(22): 1.0}
    assert metric("cost") == pytest.approx({
        nov(19): None, nov(20): opus(input=1000, output=500, cache_read=4000) + opus(output=100),
        nov(21): opus(output=50), nov(22): opus(output=10)})
    assert metric("tokens") == {nov(19): None, nov(20): 5600.0, nov(21): 50.0, nov(22): 10.0}
    # Nov 20: prompt, response, tool result, prompt one minute apart, then 5 of the 20 minutes before the response.
    # Nov 21: 5 minutes after the lone response, and 2 of the 4 minutes around midnight; Nov 22 the other 2.
    assert metric("hours") == pytest.approx({nov(19): None, nov(20): 480 / 3600, nov(21): 420 / 3600,
                                             nov(22): 120 / 3600})
    assert metric("lines") == {nov(19): None, nov(20): 9.0, nov(21): 0.0, nov(22): 0.0}
    with pytest.raises(ValueError, match="unknown metric 'words': use prompts, sessions, cost, tokens, hours or lines"):
        daily_metric(ds, "words")
