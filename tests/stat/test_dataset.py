"""Dataset: the facts of a period read from the archive, each response priced, every row given its local day and
project, filtered by project and model, with the days each source covers and history prompts before the
transcripts. Each table is read the first time it is asked for, and a closed archive says so."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import daily_metric, session_peak_fill, total_cost
from ccs.stat.metrics.dataset import Coverage, Dataset, Edit, Event, Snapshot, Tool, data_start
from ccs.stat.metrics.period import local_day, parse_period
from ccs.stat.pricing import PriceTable

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
FACT_TABLES = ("messages", "prompts", "tool_calls", "edits", "events", "limit_snapshots", "history_entries",
               "stats_cache_days")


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
    with pytest.raises(AttributeError):  # the records are shared by the lists and the trail, so they never change
        opus.cost = 0.0

    money = total_cost(ds.msgs)
    assert money.partial and money.usd == pytest.approx(opus.cost + haiku.cost)
    assert not total_cost(ds.msgs[:2]).partial


def test_a_session_that_ran_on_the_1m_variant_gets_its_window_on_every_response(fake_claude, store):
    """Sonnet 4.5 has a 200K window and a 1M variant. A response with 600K of context shows that its session ran on
    the variant, so another of its responses on that model with 190K is 19% of the window, not 95%, also in a period
    that leaves the 600K out. A session that never passed 200K keeps the 200K window."""
    sonnet = "claude-sonnet-4-5-20250929"
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(T)
    s.assistant(T, model=sonnet, read=600_000)
    s.assistant(T + timedelta(days=1), model=sonnet, read=190_000)
    other = fake_claude.session("/work/alpha", "s2")
    other.prompt(T)
    other.assistant(T + timedelta(days=1), model=sonnet, read=190_000)
    sync(store, fake_claude.root)

    both = Dataset.load(store, days("2026-11-20", "2026-11-21"), PRICES)
    second = Dataset.load(store, days("2026-11-21", "2026-11-21"), PRICES)

    assert [(m.session_id, m.context, m.window) for m in both.msgs] == [
        ("s1", 600_000, 1_000_000), ("s1", 190_000, 1_000_000), ("s2", 190_000, 200_000)]
    assert session_peak_fill(both.msgs) == {"s1": 0.6, "s2": 0.95}
    assert session_peak_fill(second.msgs) == {"s1": 0.19, "s2": 0.95}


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


def test_tools_edits_and_events_follow_the_project_and_model_filters(fake_claude, store):
    for sid, project, model in (("a", "/work/alpha", "claude-opus-5-5"), ("b", "/work/beta", "claude-sonnet-5-5")):
        s = fake_claude.session(project, sid)
        s.prompt(T)
        s.assistant(T, model=model, output=10)
    sync(store, fake_claude.root)
    at = (T + MIN).timestamp()
    for n, sid in enumerate(("a", "b"), start=1):
        store.upsert_rows("tool_calls", [{"id": f"t-{sid}", "session_id": sid, "agent_kind": "main", "ts": at,
                                          "tool": "Bash", "is_error": 0}])
        store.upsert_rows("edits", [{"id": f"e-{sid}", "session_id": sid, "agent_kind": "main", "ts": at,
                                     "tool": "Edit", "file_path": f"/work/{sid}.py", "op": "edit", "added": n,
                                     "removed": 0, "method": "patch"}])
        store.upsert_rows("events", [{"id": f"v-{sid}", "session_id": sid, "agent_kind": "main", "ts": at,
                                      "kind": "turn", "value": 1.0}])
    period = days("2026-11-20", "2026-11-20")

    def sessions_of(**filters):
        ds = Dataset.load(store, period, PRICES, **filters)
        return ([t.session_id for t in ds.tools], [e.session_id for e in ds.edits],
                [v.session_id for v in ds.events], list(ds.sessions))

    assert sessions_of() == (["a", "b"], ["a", "b"], ["a", "b"], ["a", "b"])
    assert sessions_of(project="beta") == (["b"], ["b"], ["b"], ["b"])
    assert sessions_of(model="opus") == (["a"], ["a"], ["a"], ["a"])  # the facts of the sessions that used it
    assert sessions_of(project="beta", model="opus") == ([], [], [], [])
    assert daily_metric(Dataset.load(store, period, PRICES, project="beta"), "lines") == {nov(20): 2.0}
    assert daily_metric(Dataset.load(store, period, PRICES, model="opus"), "lines") == {nov(20): 1.0}


def test_blank_filters_are_refused_and_an_empty_archive_shows_its_empty_state(fake_claude, store):
    period = days("2026-11-20", "2026-11-20")
    for flags, message in (({"project": " "}, "--project is empty: give a project name or part of its path"),
                           ({"model": ""}, "--model is empty: give a model id or a family such as opus")):
        with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
            Dataset.load(store, period, PRICES, **flags)

    # A fresh archive knows no project or model yet: nothing matches, and that is the empty state, not an error.
    empty = Dataset.load(store, period, PRICES, project="alpha", model="opus")
    assert (empty.msgs, empty.prompts, empty.tools, empty.sessions, empty.history_prompts) == ([], [], [], {}, {})
    assert empty.previous is not None and empty.previous.msgs == []

    fake_claude.session("/work/alpha").assistant(T, output=5)
    sync(store, fake_claude.root)
    with pytest.raises(ValueError, match="no model matches 'gpt-5'"):  # once it knows some, a typo is an error
        Dataset.load(store, period, PRICES, model="gpt-5")
    with pytest.raises(ValueError, match="--project is empty"):
        Dataset.load(store, period, PRICES, project="")


def test_each_table_is_read_when_first_asked_for_and_only_once(fake_claude, store):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(T)
    s.assistant(T, output=5)
    sync(store, fake_claude.root)
    statements: list[str] = []
    store.conn.set_trace_callback(statements.append)

    def tables_read() -> set[str]:
        read = {table for sql in statements for table in FACT_TABLES if re.search(rf"\bFROM {table} WHERE", sql)}
        statements.clear()
        return read

    ds = Dataset.load(store, days("2026-11-20", "2026-11-20"), PRICES)
    assert tables_read() <= {"history_entries"}  # the project labels; no facts yet
    assert list(ds.sessions) == ["s1"] and ds.coverage.transcripts == (nov(20), nov(20))

    assert len(ds.prompts) == 1
    assert tables_read() == {"prompts"}  # a screen of prompts reads no responses
    assert ds.prompts is ds.prompts and tables_read() == set()
    assert len(ds.msgs) == 1 and tables_read() == {"messages"}
    assert ds.previous.msgs == [] and tables_read() == {"messages"}  # the previous period is read on its own
    assert ds.active_session_ids() == {"s1"} and tables_read() == set()


def test_a_closed_archive_says_so_for_the_tables_not_read_yet(fake_claude, store):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(T)
    s.assistant(T, output=5)
    sync(store, fake_claude.root)
    ds = Dataset.load(store, days("2026-11-20", "2026-11-20"), PRICES)
    msgs = ds.msgs
    store.close()

    assert ds.msgs is msgs and len(msgs) == 1  # what was read stays
    assert list(ds.sessions) == ["s1"] and ds.labels == {"/work/alpha": "alpha"}  # read with the Dataset
    for read in (lambda: ds.prompts, lambda: ds.tools, lambda: ds.snapshots, lambda: ds.stats_days,
                 lambda: ds.previous.msgs, ds.trail):
        with pytest.raises(RuntimeError, match="^the archive is closed$"):
            read()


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
    assert set(ds.sessions) == {"s-both", "s-reply", "s-asked", "s-slash"}  # open during the period
    assert list(ds.previous.sessions) == ["s-earlier"]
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
    assert data_start(store, UTC) is None
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T + MIN, output=5)
    sync(store, fake_claude.root)
    assert data_start(store, UTC) == T.timestamp()

    store.set_coverage("history", (T - timedelta(days=30)).timestamp(), T.timestamp())
    assert data_start(store, UTC) == (T - timedelta(days=30)).timestamp()
    store.set_coverage("snapshots", -1e300, T.timestamp())  # a time no date can be made of counts as no data
    assert data_start(store, UTC) == (T - timedelta(days=30)).timestamp()


def test_stats_cache_days_keep_their_dates_far_east_of_utc(store):
    kiritimati = ZoneInfo("Pacific/Kiritimati")  # UTC+14: noon UTC there is 02:00 of the next day
    store.upsert_rows("stats_cache_days", [{"day": day, "messages": 3, "sessions": 1, "tool_calls": 0, "tokens": 9,
                                            "tokens_version": 5} for day in ("2026-11-10", "2026-11-12")])
    noon = [datetime.combine(nov(day), time(12), UTC).timestamp() for day in (10, 12)]
    store.set_coverage("stats_cache", *noon)  # what the stats-cache importer writes

    start = data_start(store, kiritimati)
    assert start is not None and local_day(start, kiritimati) == nov(10)
    everything = parse_period(period="all", since=None, until=None, now=NOW, tz=kiritimati, data_start=start)
    assert everything.days()[0] == nov(10)
    ds = Dataset.load(store, everything, PRICES)
    assert ds.coverage.stats_cache == (nov(10), nov(12))
    assert list(ds.stats_days) == [nov(10), nov(12)]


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
    assert ds.tools[0].is_error is False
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
        entry(5, datetime(2026, 11, 19, 12, tzinfo=UTC), "", kind="slash"),  # a blank path is no project
        entry(6, T, "/work/alpha"),  # a day the transcripts have: counted once, from them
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


def test_titles_paths_and_names_from_transcripts_come_out_without_control_characters(fake_claude, store):
    """A repository or a web page can put text into a transcript; an escape in it must never reach a screen."""
    s = fake_claude.session("/work/\x1b]0;evil\x07app", "s1", branch="feat/\u202eexe")
    s.title("\x1b]0;evil\x07Fix the \x1b[2Jlogin\ttest", custom=True)
    s.prompt(T)
    s.slash(T, "/deploy\x1b[2J")
    s.pr_link(T, "org/re\u202epo", 7)
    s.assistant(T, model="claude-opus-5-5\x1b[31m", output=5)
    s.subagent("Explore\x1b[8m").assistant(T + MIN, output=3)
    sync(store, fake_claude.root)

    ds = Dataset.load(store, days("2026-11-20", "2026-11-20"), PRICES)

    path = "/work/\ufffd]0;evil\ufffdapp"
    session = ds.sessions["s1"]
    assert (session.project, session.title, session.branches) == (
        path, "\ufffd]0;evil\ufffdFix the \ufffd[2Jlogin test", ("feat/\ufffdexe",))
    assert ds.labels == {path: "\ufffd]0;evil\ufffdapp"}
    assert [(m.project, m.model, m.agent_type) for m in ds.msgs] == [
        (path, "claude-opus-5-5\ufffd[31m", None), (path, "claude-opus-5-5", "Explore\ufffd[8m")]
    assert [(e.kind, e.name, e.detail) for e in ds.events] == [
        ("slash", "/deploy\ufffd[2J", None), ("pr", None, "org/re\ufffdpo#7")]
    assert len(Dataset.load(store, ds.period, PRICES, project="evil").msgs) == 2  # --project finds the clean path


def test_names_paths_and_model_ids_of_every_table_come_out_cleaned(fake_claude, store):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(T)  # the transcripts begin on Nov 20
    s.assistant(T, output=5)
    sync(store, fake_claude.root)
    at, day_before = (T + MIN).timestamp(), (T - timedelta(days=1)).timestamp()
    store.upsert_rows("tool_calls", [{"id": "t1", "session_id": "s1", "agent_kind": "main", "ts": at,
                                      "tool": "mcp__ev\x1bil__run", "mcp_server": "ev\x1bil", "detail": "sk\x9b2Jill",
                                      "is_error": 0}])
    store.upsert_rows("edits", [{"id": "e1", "session_id": "s1", "agent_kind": "main", "ts": at, "tool": "Write",
                                 "file_path": "/work/alpha/\x1b]0;x\x07.py", "op": "create", "added": 1, "removed": 0,
                                 "method": "content"}])
    store.upsert_rows("limit_snapshots", [{"session_id": "", "ts": at, "model": "Opus\x1b[5m", "five_hour_pct": 1.0}])
    store.upsert_rows("history_entries", [{"id": "h1", "ts": day_before, "project": "/work/\x1bbeta",
                                           "session_id": None, "kind": "prompt", "name": None}])
    store.set_coverage("history", day_before, day_before)
    store.upsert_rows("stats_cache_days", [{"day": "2026-11-19", "messages": 1, "sessions": 1, "tool_calls": 0,
                                            "tokens": 9, "tokens_by_model": json.dumps({"claude-x\x1b[2J": 9}),
                                            "tokens_version": 5}])
    period = days("2026-11-19", "2026-11-20")

    ds = Dataset.load(store, period, PRICES)

    assert [(t.tool, t.mcp_server, t.detail) for t in ds.tools] == [
        ("mcp__ev\ufffdil__run", "ev\ufffdil", "sk\ufffd2Jill")]
    assert [e.file_path for e in ds.edits] == ["/work/alpha/\ufffd]0;x\ufffd.py"]
    assert [snapshot.model for snapshot in ds.snapshots] == ["Opus\ufffd[5m"]
    assert ds.stats_days[nov(19)]["tokens_by_model"] == {"claude-x\ufffd[2J": 9}
    assert ds.labels == {"/work/alpha": "alpha", "/work/\ufffdbeta": "\ufffdbeta"}  # a project only history knows
    # The history prompts of a chosen project are matched by its cleaned path, the one the filter chose.
    assert Dataset.load(store, period, PRICES, project="beta").history_prompts == {nov(19): 1}
