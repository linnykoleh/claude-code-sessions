"""The names --anonymize gives the projects: project-a, project-b… by cost, highest first, then by label whatever its
case, then by path; past project-z they go on with two letters."""

from __future__ import annotations

from datetime import UTC, datetime

from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.projects import anonymized_label, hidden_projects
from ccs.stat.pricing import PriceTable

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()


def week():
    return parse_period(period="7d", since=None, until=None, now=NOW, tz=UTC, data_start=None)


def hidden(fake_claude, tmp_path) -> dict[str | None, str]:
    archive = Store.open(tmp_path / "archive.db")
    try:
        sync(archive, fake_claude.root)
        return hidden_projects(Dataset.load(archive, week(), PRICES))
    finally:
        archive.close()


def test_hidden_names_follow_the_cost_rank_past_z(fake_claude, tmp_path):
    for n in range(28):  # past project-z, where a sort by text would put project-aa before project-b
        fake_claude.session(f"/work/p{n:02d}", f"s{n:02d}").assistant(datetime(2026, 12, 1, 10, tzinfo=UTC),
                                                                       output=1000 * (28 - n))

    names = hidden(fake_claude, tmp_path)

    assert [names[f"/work/p{n:02d}"] for n in range(28)] == [anonymized_label(n) for n in range(28)]


def test_equal_costs_rank_by_label_whatever_its_case_then_by_path(fake_claude, tmp_path):
    for name in ("gamma", "Beta", "alpha"):
        fake_claude.session(f"/work/{name}", f"s-{name}").assistant(datetime(2026, 12, 1, 10, tzinfo=UTC), output=1000)

    names = hidden(fake_claude, tmp_path)

    assert [names[f"/work/{name}"] for name in ("alpha", "Beta", "gamma")] == ["project-a", "project-b", "project-c"]


def test_anonymized_labels_continue_after_z():
    assert [anonymized_label(n) for n in (0, 1, 25, 26, 27, 701, 702)] == [
        "project-a", "project-b", "project-z", "project-aa", "project-ab", "project-zz", "project-aaa"]
