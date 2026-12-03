"""The rows of the sessions of a period (metrics.sessions), which a project in detail lists (test_detail): the facts of
each session in the period, the costliest first, and the names --anonymize gives them."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.projects import build_projects
from ccs.stat.metrics.sessions import SessionRow, build_sessions
from ccs.stat.pricing import PriceTable

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()


def at(month, day, hour=10, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def period(name):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def opus(output=0, read=0):
    """Opus 5.5: $20 per million output tokens, $0.20 per million cache-read tokens."""
    return (output * 20 + read * 0.2) / 1e6


def edit(n, session, when, path, added, removed):
    return {"id": f"e{n}", "session_id": session, "agent_kind": "main", "ts": when.timestamp(), "tool": "Edit",
            "file_path": path, "op": "edit", "added": added, "removed": removed, "method": "patch"}


@pytest.fixture
def store(fake_claude, tmp_path):
    """Four sessions in the week Nov 26 – Dec 2, by cost b, a, c, d:

    a: Dec 2 09:00–11:00, 2 prompts, context 0.2, +15 −2
    b: Dec 1 08:00–08:30, no title, context 0.9, its subagent spends $1
    c: Nov 30 07:00–12:00, context 0.5
    d: Dec 2 10:00, a model without a price
    """
    a = fake_claude.session("/work/alpha", "sa")
    a.title("Fix login")
    a.prompt(at(12, 2, 9))
    a.assistant(at(12, 2, 9), output=100_000, read=200_000)
    a.prompt(at(12, 2, 10))
    a.assistant(at(12, 2, 11), output=50_000, read=200_000)
    b = fake_claude.session("/work/beta", "sb")
    b.prompt(at(12, 1, 8))
    b.assistant(at(12, 1, 8), output=250_000, read=900_000)
    helper = b.subagent()
    helper.task_prompt(at(12, 1, 8, 10))
    helper.assistant(at(12, 1, 8, 10), output=50_000, read=100_000)
    b.assistant(at(12, 1, 8, 30), output=0)
    c = fake_claude.session("/work/gamma", "sc")
    c.title("Docs")
    c.prompt(at(11, 30, 7))
    c.assistant(at(11, 30, 7), output=20_000, read=500_000)
    c.assistant(at(11, 30, 12), output=20_000, read=100_000)
    d = fake_claude.session("/work/alpha", "sd")
    d.prompt(at(12, 2, 10))
    d.assistant(at(12, 2, 10), model="claude-future-9", output=10)
    archive = Store.open(tmp_path / "archive.db")
    sync(archive, fake_claude.root)
    archive.upsert_rows("edits", [edit(1, "sa", at(12, 2, 9, 30), "/work/alpha/x.py", 10, 2),
                                  edit(2, "sa", at(12, 2, 9, 40), "/work/alpha/y.py", 5, 0)])
    yield archive
    archive.close()


def ids(rows):
    return [row.session_id for row in rows]


def test_session_rows_hold_the_facts_of_each_session(store):
    ds = Dataset.load(store, period("7d"), PRICES)

    rows = {row.session_id: row for row in build_sessions(ds)}

    a, b, c, d = rows["sa"], rows["sb"], rows["sc"], rows["sd"]
    assert isinstance(a, SessionRow)
    assert (a.project, a.title, a.model, a.prompts) == ("alpha", "Fix login", "claude-opus-5-5", 2)
    assert a.started == at(12, 2, 9) and a.started.utcoffset().total_seconds() == 0
    assert a.duration == 2 * 3600
    assert a.cost.usd == pytest.approx(opus(100_000, 200_000) + opus(50_000, 200_000))
    assert a.cost.partial is False
    assert (a.ctx_peak, a.lines_added, a.lines_removed, a.delegated_share) == (pytest.approx(0.2), 15, 2, 0.0)
    helper_cost = opus(50_000, 100_000)
    main_cost = opus(250_000, 900_000)
    assert (b.project, b.title, b.prompts, b.duration) == ("beta", None, 1, 30 * 60)
    assert b.cost.usd == pytest.approx(main_cost + helper_cost)  # the subagent's spend is the session's
    assert b.ctx_peak == pytest.approx(0.9)  # the subagent's context is its own
    assert b.delegated_share == pytest.approx(helper_cost / (main_cost + helper_cost))
    assert (c.duration, c.ctx_peak, c.lines_added) == (5 * 3600, pytest.approx(0.5), 0)
    assert (d.model, d.cost.partial, d.cost.usd, d.ctx_peak, d.delegated_share) == (
        "claude-future-9", True, 0.0, None, None)  # nothing to take a share of, and no known window
    assert d.duration == 0


def test_the_rows_come_the_costliest_first(store):
    assert ids(build_sessions(Dataset.load(store, period("7d"), PRICES))) == ["sb", "sa", "sc", "sd"]


def test_every_session_of_the_period_is_a_row(fake_claude, tmp_path):
    for n in range(25):
        fake_claude.session("/work/alpha", f"s{n:02d}").assistant(at(12, 1, 8, n), output=1000 * (n + 1))
    archive = Store.open(tmp_path / "many.db")
    try:
        sync(archive, fake_claude.root)
        rows = build_sessions(Dataset.load(archive, period("7d"), PRICES))
    finally:
        archive.close()

    assert ids(rows) == [f"s{n:02d}" for n in range(24, -1, -1)]


def test_only_the_period_counts_for_a_session_that_began_before_it(fake_claude, tmp_path):
    s = fake_claude.session("/work/alpha", "long")
    s.prompt(at(11, 10))
    s.assistant(at(11, 10), output=100_000)
    s.prompt(at(12, 1, 9))
    s.assistant(at(12, 1, 9), output=10_000)
    s.assistant(at(12, 1, 9, 20), output=10_000)
    archive = Store.open(tmp_path / "long.db")
    try:
        sync(archive, fake_claude.root)
        (row,) = build_sessions(Dataset.load(archive, period("7d"), PRICES))
    finally:
        archive.close()

    assert (row.started, row.duration, row.prompts) == (at(12, 1, 9), 20 * 60, 1)
    assert row.cost.usd == pytest.approx(opus(20_000))


def test_a_sessions_model_is_the_costliest_one_of_its_main_thread(fake_claude, tmp_path):
    s = fake_claude.session("/work/alpha", "mixed")
    s.assistant(at(12, 1, 9), model="claude-sonnet-5-5", output=10_000)
    s.assistant(at(12, 1, 9, 5), model="claude-sonnet-5-5", output=10_000)
    s.assistant(at(12, 1, 9, 10), model="claude-haiku-5-5", output=100)
    helper = s.subagent()
    helper.task_prompt(at(12, 1, 9, 12))
    helper.assistant(at(12, 1, 9, 12), model="claude-opus-5-5", output=500_000)  # costliest, but not the main thread
    only_helper = fake_claude.session("/work/alpha", "delegating")
    agent = only_helper.workflow("wf_1")
    agent.task_prompt(at(12, 1, 10))
    agent.assistant(at(12, 1, 10), model="claude-haiku-5-5", output=1000)
    archive = Store.open(tmp_path / "mixed.db")
    try:
        sync(archive, fake_claude.root)
        rows = {row.session_id: row for row in build_sessions(Dataset.load(archive, period("7d"), PRICES))}
    finally:
        archive.close()

    assert rows["mixed"].model == "claude-sonnet-5-5"
    assert rows["delegating"].model == "claude-haiku-5-5"  # without a main thread, the agents' model
    assert rows["delegating"].delegated_share == 1.0


def test_agents_share_is_unknown_when_a_model_has_no_price(fake_claude, tmp_path):
    """A model without a price counts as $0 in the cost, so the share of the agents would read 100%."""
    s = fake_claude.session("/work/alpha", "unpriced")
    s.prompt(at(12, 1, 9))
    s.assistant(at(12, 1, 9), model="claude-future-9", output=100_000)  # the main thread
    helper = s.subagent()
    helper.task_prompt(at(12, 1, 9, 5))
    helper.assistant(at(12, 1, 9, 5), output=10_000)
    archive = Store.open(tmp_path / "unpriced.db")
    try:
        sync(archive, fake_claude.root)
        (row,) = build_sessions(Dataset.load(archive, period("7d"), PRICES))
    finally:
        archive.close()

    assert (row.cost.partial, row.cost.usd) == (True, pytest.approx(opus(10_000)))  # only the subagent has a price
    assert row.delegated_share is None


def test_hidden_project_names_follow_the_projects_tables_rank_on_ties(fake_claude, tmp_path):
    """Equal costs rank by label whatever its case, then by path: one ranking gives both tables their names."""
    for name in ("gamma", "Beta", "alpha"):
        fake_claude.session(f"/work/{name}", f"s-{name}").assistant(at(12, 1, 9), output=1000)
    archive = Store.open(tmp_path / "ties.db")
    try:
        sync(archive, fake_claude.root)
        ds = Dataset.load(archive, period("7d"), PRICES)
        real = [row.label for row in build_projects(ds)]
        hidden = dict(zip(real, (row.label for row in build_projects(ds, anonymize=True)), strict=True))
        sessions = {row.session_id: row.project for row in build_sessions(ds, anonymize=True)}
    finally:
        archive.close()

    assert real == ["alpha", "Beta", "gamma"]
    assert sessions == {f"s-{name}": hidden[name] for name in real}


def test_hidden_names_replace_titles_and_projects_by_cost_rank(store):
    ds = Dataset.load(store, period("7d"), PRICES)

    rows = build_sessions(ds, anonymize=True)

    assert [(r.session_id, r.title) for r in rows] == [
        ("sb", "session-a"), ("sa", "session-b"), ("sc", "session-c"), ("sd", "session-d")]
    # beta spends the most, then alpha (two sessions), then gamma: the ranks the projects table hides them behind
    assert {r.session_id: r.project for r in rows} == {"sa": "project-b", "sb": "project-a", "sc": "project-c",
                                                       "sd": "project-b"}
    assert [r.label for r in build_projects(ds, anonymize=True)] == ["project-a", "project-b", "project-c"]
    assert [r.cost for r in rows] == [r.cost for r in build_sessions(ds)]
