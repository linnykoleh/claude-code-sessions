"""Dataset: the facts of a period read from the archive, each response priced, every row given its local day and
project, filtered by project and model, with the days each source covers and history prompts before the
transcripts."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from ccstat.ingest.store import Store
from ccstat.ingest.sync import sync
from ccstat.metrics.aggregate import daily_metric, total_cost
from ccstat.metrics.dataset import Coverage, Dataset, Edit, Event, Snapshot, Tool, data_start
from ccstat.metrics.period import parse_period
from ccstat.pricing import PriceTable

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()


@pytest.fixture
def store(tmp_path):
    archive = Store.open(tmp_path / "data" / "archive.db")
    yield archive
    archive.close()


def days(since, until):
    return parse_period(period=None, since=since, until=until, now=NOW, tz=UTC, data_start=None)


def nov(day):
    return date(2026, 11, day)


def test_dataset_costs_each_message_and_flags_unknown_models(fake_claude, store):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(T)
    s.assistant(T, model="claude-opus-5-5-20261101", input=1000, output=200, cw1h=2000, read=300_000)
    s.assistant(T + MIN, model="claude-haiku-4-5", input=10, output=20, read=250_000)
    s.assistant(T + 2 * MIN, model="claude-future-9", input=100, output=100)
    sync(store, fake_claude.root)

    ds = Dataset.load(store, days("2026-11-20", "2026-11-20"), PRICES)

    opus, haiku, future = ds.msgs
    # Opus 5.5: $4 input, $20 output, $8 for a 1-hour cache write and $0.20 for a cache read, per million tokens.
    assert opus.cost == pytest.approx((1000 * 4 + 200 * 20 + 2000 * 8 + 300_000 * 0.2) / 1e6)
    assert (opus.model, opus.family, opus.priced, opus.context, opus.window) == (
        "claude-opus-5-5", "opus", True, 303_000, 1_000_000)
    assert (opus.ts, opus.day, opus.session_id, opus.project) == (T.timestamp(), nov(20), "s1", "/work/alpha")
    assert (opus.agent_kind, opus.effort, opus.speed, opus.cache_ttl, opus.is_extra) == (
        "main", "high", "standard", 3600, False)
    assert (opus.input, opus.output, opus.cw5, opus.cw1h, opus.read) == (1000, 200, 0, 2000, 300_000)
    # Haiku 4.5 has a 200K window, so a turn above 200K ran on its 1M variant.
    assert haiku.cost == pytest.approx((10 * 1 + 20 * 5 + 250_000 * 0.1) / 1e6)
    assert (haiku.context, haiku.window) == (250_010, 1_000_000)
    assert (future.cost, future.priced, future.family, future.window) == (0.0, False, "other", None)

    money = total_cost(ds.msgs)
    assert money.partial and money.usd == pytest.approx(opus.cost + haiku.cost)
    assert not total_cost(ds.msgs[:2]).partial


def test_dataset_filters_by_project_label_and_model_family(fake_claude, store):
    alpha = fake_claude.session("/work/alpha")
    alpha.prompt(T)
    alpha.assistant(T, model="claude-opus-5-5", output=10)
    other_alpha = fake_claude.session("/srv/alpha")
    other_alpha.prompt(T)
    other_alpha.assistant(T, model="claude-opus-5-5", output=20)
    beta = fake_claude.session("/home/me/Beta", "beta")
    beta.prompt(T)
    beta.assistant(T, model="claude-sonnet-5-5", output=30)
    beta.subagent("Explore").assistant(T + MIN, model="claude-haiku-5-5", output=40)
    sync(store, fake_claude.root)
    period = days("2026-11-20", "2026-11-20")

    def load(**filters):
        ds = Dataset.load(store, period, PRICES, **filters)
        return sorted(m.output for m in ds.msgs), len(ds.prompts)

    everything = Dataset.load(store, period, PRICES)
    assert everything.labels == {"/work/alpha": "work/alpha", "/srv/alpha": "srv/alpha", "/home/me/Beta": "Beta"}
    agent = everything.msgs[-1]
    assert (agent.agent_kind, agent.agent_type, agent.session_id, agent.project) == (
        "subagent", "Explore", "beta", "/home/me/Beta")

    assert load() == ([10, 20, 30, 40], 3)
    assert load(project="beta") == ([30, 40], 1)  # a label, in any case; the subagent belongs to its session
    assert load(project="work/alpha") == ([10], 1)
    assert load(project="ALPHA") == ([10, 20], 2)  # part of a path
    assert load(model="haiku") == ([40], 1)  # a family; the prompts of the sessions that used it
    assert load(model="sonnet-5-5") == ([30], 1)  # an id without 'claude-'
    assert load(model="claude-opus-5-5-20261101") == ([10, 20], 2)  # normalized like the responses' ids
    assert load(project="alpha", model="opus") == ([10, 20], 2)
    assert load(project="beta", model="opus") == ([], 0)
    with pytest.raises(ValueError, match="no project matches 'gamma'"):
        Dataset.load(store, period, PRICES, project="gamma")
    with pytest.raises(ValueError, match="no model matches 'gpt-5'"):  # a typo must not look like a quiet period
        Dataset.load(store, period, PRICES, model="gpt-5")


def test_active_sessions_are_those_with_activity_in_period(fake_claude, store):
    both = fake_claude.session("/work/alpha", "s-both")
    both.prompt(T)
    both.assistant(T + MIN, output=5)
    reply = fake_claude.session("/work/alpha", "s-reply")  # a response only
    reply.assistant(T, output=5)
    asked = fake_claude.session("/work/alpha", "s-asked")  # a prompt that has no response yet
    asked.prompt(T)
    slash = fake_claude.session("/work/alpha", "s-slash")  # only a slash command: no use of the model
    slash.slash(T, "/clear")
    earlier = fake_claude.session("/work/alpha", "s-earlier")  # active the day before the period
    earlier.prompt(T - timedelta(days=1))
    earlier.assistant(T - timedelta(days=1), output=5)
    sync(store, fake_claude.root)

    ds = Dataset.load(store, days("2026-11-20", "2026-11-20"), PRICES)

    assert ds.active_session_ids() == {"s-both", "s-reply", "s-asked"}
    assert ds.previous.period.days() == [nov(19)]
    assert ds.previous.active_session_ids() == {"s-earlier"}
    assert ds.previous.previous is None
    session = ds.sessions["s-both"]
    assert (session.project, session.first_ts, session.last_ts, session.version, session.branches) == (
        "/work/alpha", T.timestamp(), (T + MIN).timestamp(), "2.1.333", ("main",))
    assert "s-earlier" not in ds.sessions
    assert Dataset.load(store, days("2026-11-20", "2026-11-20"), PRICES, with_previous=False).previous is None
    assert len(repr(ds)) < 200  # a failing assert must not print every fact


def test_coverage_answers_for_a_day_and_for_a_whole_period():
    coverage = Coverage(transcripts=(nov(20), nov(30)), history=None, stats_cache=(nov(1), nov(5)), snapshots=None)

    assert (coverage.covers(nov(19)), coverage.covers(nov(20)), coverage.covers(nov(30))) == (False, True, True)
    assert coverage.covers(nov(3), "stats_cache") and not coverage.covers(nov(20), "history")
    assert coverage.covers_period(days("2026-11-20", "2026-11-22"))
    assert not coverage.covers_period(days("2026-11-19", "2026-11-22"))  # one day without data is enough
    assert not coverage.covers_period(days("2026-11-20", "2026-11-22"), "snapshots")
    with pytest.raises(ValueError, match="unknown source 'transcript'"):
        coverage.covers(nov(20), "transcript")


def test_trail_holds_the_responses_of_the_12_weeks_that_end_with_the_period(fake_claude, store):
    alpha = fake_claude.session("/work/alpha", "s1")
    for back in (90, 83, 40, 3, 0):  # days before today, Nov 22
        alpha.assistant(NOW - timedelta(days=back), output=back + 1)
    fake_claude.session("/work/beta", "s2").assistant(NOW - timedelta(days=10), model="claude-sonnet-5-5", output=7)
    sync(store, fake_claude.root)
    week = days("2026-11-16", "2026-11-22")  # its 12 weeks begin on Aug 31

    ds = Dataset.load(store, week, PRICES)

    assert ([m.output for m in ds.msgs], [m.output for m in ds.previous.msgs]) == ([4, 1], [7])
    assert [m.output for m in ds.trail()] == [84, 41, 7, 4, 1]  # the older weeks are read on this first call
    assert ds.trail() is ds.trail()
    assert ds.trail()[-1] is ds.msgs[-1]  # what the Dataset holds is not read or priced again
    assert [m.output for m in ds.previous.trail()] == [91, 84, 41, 7]  # its own 12 weeks begin on Aug 24
    assert [m.output for m in Dataset.load(store, week, PRICES, with_previous=False).trail()] == [84, 41, 7, 4, 1]
    assert [m.output for m in Dataset.load(store, week, PRICES, project="alpha").trail()] == [84, 41, 4, 1]
    assert [m.output for m in Dataset.load(store, week, PRICES, model="sonnet").trail()] == [7]
    quarter = Dataset.load(store, days("2026-08-25", "2026-11-22"), PRICES)  # longer than 12 weeks
    assert [m.output for m in quarter.trail()] == [84, 41, 7, 4, 1]


def test_data_start_is_the_first_moment_any_source_covers(fake_claude, store):
    assert data_start(store) is None
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T + MIN, output=5)
    sync(store, fake_claude.root)
    assert data_start(store) == T.timestamp()

    store.set_coverage("history", (T - timedelta(days=30)).timestamp(), T.timestamp())
    assert data_start(store) == (T - timedelta(days=30)).timestamp()


def test_tools_edits_events_snapshots_and_stats_days_are_read_for_the_period(fake_claude, store):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(T)
    s.assistant(T, output=5)
    sync(store, fake_claude.root)
    at = (T + MIN).timestamp()
    before = (T - timedelta(days=5)).timestamp()  # outside the period
    store.upsert_rows("tool_calls", [
        {"id": "t1", "session_id": "s1", "agent_kind": "main", "ts": at, "tool": "Bash", "bash_category": "test",
         "is_error": 0, "decision_source": "config"},
        {"id": "t2", "session_id": "s1", "agent_kind": "subagent", "ts": at + 1, "tool": "mcp__github__search",
         "mcp_server": "github", "is_error": None},
        {"id": "t3", "session_id": "s1", "agent_kind": "main", "ts": before, "tool": "Read", "is_error": 0},
    ])
    store.upsert_rows("edits", [{"id": "e1", "session_id": "s1", "agent_kind": "main", "ts": at, "tool": "Edit",
                                 "file_path": "/work/alpha/a.py", "op": "edit", "added": 3, "removed": 1,
                                 "method": "patch"}])
    store.upsert_rows("events", [{"id": "v1", "session_id": "s1", "agent_kind": "main", "ts": at,
                                  "kind": "compaction", "name": "auto", "value": 150_000.0, "detail": "20000"}])
    store.upsert_rows("limit_snapshots", [
        {"session_id": "", "ts": at, "model": "claude-opus-5-5", "five_hour_pct": 42.0, "five_hour_resets": at + 60,
         "seven_day_pct": 12.5, "seven_day_resets": at + 600, "cost_usd": 1.5, "context_pct": 30.0},
        {"session_id": "s1", "ts": before, "five_hour_pct": 99.0},
    ])
    store.set_coverage("snapshots", before, at)
    store.upsert_rows("stats_cache_days", [
        {"day": day, "messages": 10, "sessions": 2, "tool_calls": 4, "tokens": 1000,
         "tokens_by_model": json.dumps({"claude-opus-5-5": 1000}), "tokens_version": 5}
        for day in ("2026-11-10", "2026-11-19")])

    ds = Dataset.load(store, days("2026-11-19", "2026-11-21"), PRICES)

    assert ds.tools == [
        Tool(ts=at, day=nov(20), session_id="s1", project="/work/alpha", tool="Bash", mcp_server=None, detail=None,
             bash_category="test", is_error=False, error_kind=None, denial_kind=None, decision_source="config",
             agent_kind="main"),
        Tool(ts=at + 1, day=nov(20), session_id="s1", project="/work/alpha", tool="mcp__github__search",
             mcp_server="github", detail=None, bash_category=None, is_error=None, error_kind=None, denial_kind=None,
             decision_source=None, agent_kind="subagent"),
    ]
    assert ds.edits == [Edit(ts=at, day=nov(20), session_id="s1", project="/work/alpha",
                             file_path="/work/alpha/a.py", added=3, removed=1, agent_kind="main", op="edit",
                             method="patch")]
    assert ds.events == [Event(ts=at, day=nov(20), session_id="s1", project="/work/alpha", kind="compaction",
                               name="auto", value=150_000.0, detail="20000", agent_kind="main")]
    assert ds.snapshots == [Snapshot(ts=at, day=nov(20), session_id=None, model="claude-opus-5-5",
                                     five_hour_pct=42.0, five_hour_resets=at + 60, seven_day_pct=12.5,
                                     seven_day_resets=at + 600, cost_usd=1.5, context_pct=30.0)]
    assert ds.stats_days == {nov(19): {"messages": 10, "sessions": 2, "tool_calls": 4, "tokens": 1000,
                                       "tokens_by_model": {"claude-opus-5-5": 1000}, "tokens_version": 5}}
    # Live sources are covered from their first day through the end of the period; the stats cache is a copy.
    assert (ds.coverage.transcripts, ds.coverage.snapshots) == ((nov(20), nov(21)), (nov(15), nov(21)))
    assert (ds.coverage.stats_cache, ds.coverage.history) == ((nov(10), nov(19)), None)
    # Limit snapshots describe the whole account; the stats cache cannot be split by project or model.
    filtered = Dataset.load(store, days("2026-11-19", "2026-11-21"), PRICES, project="alpha")
    assert (len(filtered.snapshots), filtered.stats_days) == (1, {})


def test_history_prompts_fill_only_days_before_transcripts(fake_claude, store):
    s = fake_claude.session("/work/alpha")
    s.prompt(T)  # the transcripts begin on Nov 20
    s.assistant(T, output=5)
    sync(store, fake_claude.root)

    def entry(n, at, project, kind="prompt"):
        return {"id": f"h{n}", "ts": at.timestamp(), "project": project, "session_id": None, "kind": kind,
                "name": "/clear" if kind == "slash" else None}

    history = [
        entry(1, datetime(2026, 11, 18, 9, tzinfo=UTC), "/work/alpha"),
        entry(2, datetime(2026, 11, 19, 9, tzinfo=UTC), "/work/alpha"),
        entry(3, datetime(2026, 11, 19, 10, tzinfo=UTC), "/work/beta"),
        entry(4, datetime(2026, 11, 19, 11, tzinfo=UTC), "/work/alpha", kind="slash"),
        entry(5, T, "/work/alpha"),  # a day the transcripts have: counted once, from them
    ]
    store.upsert_rows("history_entries", history)
    store.set_coverage("history", history[0]["ts"], history[-1]["ts"])
    period = days("2026-11-17", "2026-11-21")

    ds = Dataset.load(store, period, PRICES)

    assert ds.history_prompts == {nov(18): 1, nov(19): 2}
    assert daily_metric(ds, "prompts") == {nov(17): None, nov(18): 1.0, nov(19): 2.0, nov(20): 1.0, nov(21): 0.0}
    assert Dataset.load(store, period, PRICES, project="beta").history_prompts == {nov(18): 0, nov(19): 1}
    assert Dataset.load(store, period, PRICES, model="opus").history_prompts == {}  # history has no models
    assert ds.labels == {"/work/alpha": "alpha", "/work/beta": "beta"}
