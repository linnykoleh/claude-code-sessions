"""demo/stat/make_demo.py, the made-up data behind the screens of docs/stat.md and the golden tests: session ids that
scripts/privacy_check.py takes for placeholders, and, with priced_cost_state, cost-state records that hold what
Claude Code would keep, so that `ccs stat verify` and `ccs stat session` show on the demo what they show on real
data."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from demo.stat.make_demo import make_demo, placeholder_id

from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.verify import build_verify
from ccs.stat.pricing import PriceTable

PRICES = PriceTable.load()
TODAY = date(2026, 12, 2)
# from before the first transcript (Oct 22) to the day after the last, so every session lies wholly inside it
EVERY_SESSION = parse_period(period=None, since="2026-10-01", until=None, now=datetime(2026, 12, 4, tzinfo=UTC),
                             tz=UTC, data_start=None)
COST_STATE = b'{"type":"cost-state"'


def placeholder(session_id: str) -> bool:
    """What the privacy check lets through: a UUID whose groups each repeat one character."""
    return [len(group) for group in session_id.split("-")] == [8, 4, 4, 4, 12] and all(
        len(set(group)) == 1 for group in session_id.split("-"))


def test_placeholder_ids_sort_as_their_numbers_do():
    numbers = [1, 9, 10, 15, 16, 255, 256, 0x1855, 0xFFFF, 0x10000, 0xFFFFF]

    ids = [placeholder_id(number) for number in numbers]

    assert placeholder_id(0x1855) == "00000000-1111-8888-5555-555555555555"
    assert sorted(ids) == ids and all(placeholder(sid) for sid in ids)
    with pytest.raises(ValueError):
        placeholder_id(16 ** 5)  # five hex digits, one for each group


def test_every_demo_session_has_a_placeholder_id_whose_first_group_is_zeros(tmp_path):
    root = make_demo(tmp_path / "claude", today=TODAY)

    ids = [path.stem for path in root.glob("projects/*/*.jsonl")]

    assert len(ids) == len(set(ids)) > 50
    assert all(placeholder(sid) for sid in ids)
    assert {sid[:8] for sid in ids} == {"00000000"}  # what the tables show of an id


def test_a_priced_cost_state_holds_the_cost_of_the_session_and_its_agents_and_their_lines(tmp_path):
    root = make_demo(tmp_path / "claude", today=TODAY, priced_cost_state=True)
    store = Store.open(tmp_path / "demo.db")
    sync(store, root)

    view = build_verify(Dataset.load(store, EVERY_SESSION, PRICES, with_previous=False), with_ccusage=False)
    store.close()

    assert view.compared == view.active > 50 and view.outside == view.without_ledger == 0
    ratios = [row.ratio for row in view.sessions]
    assert all(0.6 <= ratio <= 1.001 for ratio in ratios)  # Claude Code bills calls the transcripts never hold
    assert 0.9 < view.median < 1  # most sessions just below 1, as on real data
    assert 0 < view.flagged < view.compared / 5  # and a few far below
    assert view.lines_same == view.compared  # lines counted as Claude Code counts them, the agents' included
    assert any(row.lines_ours != (0, 0) for row in view.sessions)


def test_the_choice_of_cost_state_changes_nothing_else(tmp_path):
    made_up = make_demo(tmp_path / "made-up", today=TODAY)
    priced = make_demo(tmp_path / "priced", today=TODAY, priced_cost_state=True)

    files = sorted(path.relative_to(made_up) for path in made_up.rglob("*") if path.is_file())

    assert files == sorted(path.relative_to(priced) for path in priced.rglob("*") if path.is_file())
    changed = []
    for name in files:
        before, after = (_lines(root / name) for root in (made_up, priced))
        assert [line for line in before if not line.startswith(COST_STATE)] == [
            line for line in after if not line.startswith(COST_STATE)], name
        changed += [name] if before != after else []
    assert len(changed) > 50  # a cost-state in each session's main file


def _lines(path: Path) -> list[bytes]:
    return path.read_bytes().splitlines()
