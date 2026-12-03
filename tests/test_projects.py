"""Project rows for the overview's top projects and `ccstat projects`: cost and share, active sessions, the 90th
percentile of the sessions' peak context, lines and files changed, the cost of each of the 12 weeks that end with
the period, the sort orders and --top, and labels hidden behind project-a, project-b… by cost."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ccstat.ingest.store import Store
from ccstat.ingest.sync import sync
from ccstat.metrics.dataset import Dataset
from ccstat.metrics.period import parse_period
from ccstat.metrics.projects import anonymized_label, build_projects
from ccstat.pricing import PriceTable

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()


def at(month, day, hour=10):
    return datetime(2026, month, day, hour, 0, tzinfo=UTC)


def period(name):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def opus(output=0, read=0):
    """Opus 5.5: $20 per million output tokens, $0.20 per million cache-read tokens."""
    return (output * 20 + read * 0.2) / 1e6


@pytest.fixture
def store(fake_claude, tmp_path):
    """Three projects. The transcripts begin on Oct 10; the last 7 days are Nov 26 – Dec 2."""
    alpha = fake_claude.session("/work/alpha", "a0")
    alpha.prompt(at(10, 10))
    alpha.assistant(at(10, 10), output=100_000)  # $2.00
    fake_claude.session("/work/alpha", "a0b").assistant(at(10, 20), model="claude-sonnet-5-5", output=150_000)
    a1 = fake_claude.session("/work/alpha", "a1")
    a1.prompt(at(12, 1))
    a1.assistant(at(12, 1), output=150_000, read=500_000)  # half of the 1M window
    a2 = fake_claude.session("/work/alpha", "a2")
    a2.prompt(at(11, 27))
    a2.assistant(at(11, 27), output=50_000, read=800_000)
    b1 = fake_claude.session("/work/beta", "b1")
    b1.prompt(at(12, 2, 9))
    b1.assistant(at(12, 2, 9), output=250_000, read=100_000)
    g1 = fake_claude.session("/srv/gamma", "g1")
    g1.prompt(at(11, 28))
    g1.assistant(at(11, 28), output=25_000, read=50_000)
    g1.assistant(at(11, 28, 11), model="claude-future-9", output=10)  # no price: gamma's cost is a lower bound
    archive = Store.open(tmp_path / "archive.db")
    sync(archive, fake_claude.root)

    def edit(n, session, when, path, added, removed):
        return {"id": f"e{n}", "session_id": session, "agent_kind": "main", "ts": when.timestamp(), "tool": "Edit",
                "file_path": path, "op": "edit", "added": added, "removed": removed, "method": "patch"}

    archive.upsert_rows("edits", [edit(1, "a1", at(12, 1, 11), "/work/alpha/x.py", 10, 2),
                                  edit(2, "a1", at(12, 1, 12), "/work/alpha/y.py", 5, 0),
                                  edit(3, "a2", at(11, 27, 11), "/work/alpha/x.py", 1, 1),
                                  edit(4, "g1", at(11, 28, 12), "/srv/gamma/z.py", 100, 50)])
    yield archive
    archive.close()


def test_project_rows_rank_by_cost_and_anonymize(store):
    ds = Dataset.load(store, period("7d"), PRICES)
    alpha_cost = opus(150_000, 500_000) + opus(50_000, 800_000)
    beta_cost, gamma_cost = opus(250_000, 100_000), opus(25_000, 50_000)
    total = alpha_cost + beta_cost + gamma_cost

    rows = build_projects(ds)

    beta, alpha, gamma = rows
    assert [(r.label, r.path, r.cost.partial, r.sessions) for r in rows] == [
        ("beta", "/work/beta", False, 1), ("alpha", "/work/alpha", False, 2), ("gamma", "/srv/gamma", True, 1)]
    assert [r.cost.usd for r in rows] == pytest.approx([beta_cost, alpha_cost, gamma_cost])
    assert [r.share for r in rows] == pytest.approx([beta_cost / total, alpha_cost / total, gamma_cost / total])
    assert (alpha.lines_added, alpha.lines_removed, alpha.files) == (16, 3, 2)
    assert (gamma.lines_added, gamma.lines_removed, gamma.files) == (100, 50, 1)
    assert (beta.lines_added, beta.lines_removed, beta.files) == (0, 0, 0)
    # The sessions' peak fills are 0.5 and 0.8 for alpha; the unpriced model of gamma has no known window.
    assert (alpha.ctx_p90, beta.ctx_p90, gamma.ctx_p90) == pytest.approx((0.5 + 0.9 * 0.3, 0.1, 0.05))

    def labels(**options):
        return [r.label for r in build_projects(ds, **options)]

    assert labels(sort="sessions") == ["alpha", "beta", "gamma"]  # a tie goes to the higher cost
    assert labels(sort="lines") == ["gamma", "alpha", "beta"]
    assert labels(sort="name") == ["alpha", "beta", "gamma"]
    top = build_projects(ds, top=2)
    assert [r.label for r in top] == ["beta", "alpha"]
    assert top[0].share == pytest.approx(beta_cost / total)  # a share of all projects, not of the shown ones

    hidden = build_projects(ds, anonymize=True)
    assert [(r.label, r.path) for r in hidden] == [("project-a", "project-a"), ("project-b", "project-b"),
                                                   ("project-c", "project-c")]
    assert [r.cost for r in hidden] == [r.cost for r in rows]
    assert labels(anonymize=True, sort="lines") == ["project-c", "project-b", "project-a"]  # ranks stay by cost
    assert labels(anonymize=True, sort="name") == ["project-a", "project-b", "project-c"]

    with pytest.raises(ValueError, match="unknown sort 'size': use cost, sessions, lines or name"):
        build_projects(ds, sort="size")
    with pytest.raises(ValueError, match="--top needs a number from 1, got 0"):
        build_projects(ds, top=0)


def test_weekly_cost_covers_the_12_weeks_that_end_with_the_period(store):
    # The weeks run Sep 10–16, …, Oct 1–7, Oct 8–14, …, Nov 26 – Dec 2. A week no day of which has data is None; a
    # week with data on some days, such as Oct 8–14 (the transcripts begin on Oct 10), has the spend of those days;
    # a covered week without spend is 0.
    before = [None] * 4
    alpha = [*before, 2.0, 1.5, 0.0, 0.0, 0.0, 0.0, 0.0, opus(150_000, 500_000) + opus(50_000, 800_000)]
    beta = [*before, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, opus(250_000, 100_000)]

    def weekly(ds):
        return {r.label: r.weekly for r in build_projects(ds)}

    week = weekly(Dataset.load(store, period("7d"), PRICES))
    assert (week["alpha"], week["beta"]) == (pytest.approx(alpha), pytest.approx(beta))
    assert weekly(Dataset.load(store, period("7d"), PRICES, with_previous=False)) == week
    assert weekly(Dataset.load(store, period("90d"), PRICES)) == week  # the weeks sit inside the period
    opus_only = weekly(Dataset.load(store, period("7d"), PRICES, model="opus"))
    assert opus_only["alpha"] == pytest.approx([*before, 2.0, 0.0, *alpha[6:]])  # the sonnet week is filtered out


def test_anonymized_names_sort_by_the_cost_rank_behind_them(fake_claude, tmp_path):
    for n in range(28):  # past project-z, where a sort by text would put project-aa before project-b
        fake_claude.session(f"/work/p{n:02d}", f"s{n:02d}").assistant(at(12, 1), output=1000 * (28 - n))
    archive = Store.open(tmp_path / "many.db")
    try:
        sync(archive, fake_claude.root)
        ds = Dataset.load(archive, period("7d"), PRICES)

        rows = build_projects(ds, anonymize=True, sort="name")

        assert [r.label for r in rows] == [anonymized_label(n) for n in range(28)]
        assert [r.cost.usd for r in rows] == sorted((r.cost.usd for r in rows), reverse=True)
        assert [r.label for r in build_projects(ds, sort="name")][:3] == ["p00", "p01", "p02"]
    finally:
        archive.close()


def test_anonymized_labels_continue_after_z():
    assert [anonymized_label(n) for n in (0, 1, 25, 26, 27, 701, 702)] == [
        "project-a", "project-b", "project-z", "project-aa", "project-ab", "project-zz", "project-aaa"]


def test_no_projects_without_data(tmp_path):
    store = Store.open(tmp_path / "empty.db")
    try:
        ds = Dataset.load(store, period("30d"), PRICES)
        assert (build_projects(ds), ds.trail()) == ([], [])  # the trail is read while the store is open
    finally:
        store.close()
