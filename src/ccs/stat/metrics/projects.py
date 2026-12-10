"""The names of projects: the label of facts without one, and the names --anonymize gives them in place of their
own, for screenshots."""

from __future__ import annotations

from collections import defaultdict
from itertools import chain
from typing import TYPE_CHECKING

from .aggregate import total_cost

if TYPE_CHECKING:
    from .dataset import Dataset, Msg

NO_PROJECT = "(no project)"  # the label of facts whose session has no cwd


def cost_rank(cost: float, label: str, path: str | None) -> tuple[float, str, str]:
    """The sort key of a project's rank in the period: its cost, highest first, then its label whatever the case,
    then its path. --anonymize names the projects after this rank (project-a the first)."""
    return -cost, label.casefold(), path or ""


def hidden_projects(ds: Dataset) -> dict[str | None, str]:
    """Project path → 'project-a', 'project-b'…: the names --anonymize gives the projects of the period (those with a
    response, prompt or edit in it), by their rank (cost_rank)."""
    spent: dict[str | None, list[Msg]] = defaultdict(list)
    for m in ds.msgs:
        spent[m.project].append(m)
    paths = dict.fromkeys(chain(spent, (p.project for p in ds.prompts), (e.project for e in ds.edits)))

    def rank(path: str | None) -> tuple[float, str, str]:
        label = NO_PROJECT if path is None else ds.labels.get(path, path)
        return cost_rank(total_cost(spent.get(path, ())).usd, label, path)

    return {path: anonymized_label(n) for n, path in enumerate(sorted(paths, key=rank))}


def anonymized_label(index: int) -> str:
    """'project-a' for index 0, …, 'project-z', 'project-aa', 'project-ab'…"""
    letters = ""
    n = index + 1
    while n:
        n, rest = divmod(n - 1, 26)
        letters = chr(ord("a") + rest) + letters
    return f"project-{letters}"
