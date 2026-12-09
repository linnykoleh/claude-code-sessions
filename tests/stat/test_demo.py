"""demo/stat/make_demo.py, the made-up data behind the screens of docs/stat.md and the golden tests: session ids that
scripts/privacy_check.py takes for placeholders, and, with priced_cost_state, cost-state records that hold what
Claude Code would keep, and nothing else changed."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from demo.stat.make_demo import make_demo, placeholder_id

TODAY = date(2026, 12, 2)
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
