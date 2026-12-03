"""Project rows: for each project with activity in the period its cost and share of all projects, active sessions,
the 90th percentile of its sessions' peak context, lines added and removed, files changed, and its cost in each of
the 12 weeks that end with the period. The overview's top projects and `ccs stat projects` both draw these rows.

--anonymize replaces labels and paths with project-a, project-b… in order of cost, for screenshots. The weekly costs
need the weeks before the period, which the Dataset reads from the archive on the first call, so build the rows
before the store is closed."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import timedelta
from itertools import chain
from typing import TYPE_CHECKING, Any

from .aggregate import Money, percentile, session_peak_fill, total_cost
from .dataset import TRAIL_WEEKS

if TYPE_CHECKING:
    from .dataset import Dataset, Msg

SORTS = ("cost", "sessions", "lines", "name")
NO_PROJECT = "(no project)"  # the label of facts whose session has no cwd


@dataclass(frozen=True)
class ProjectRow:
    label: str
    path: str
    cost: Money
    share: float  # of the cost of all projects in the period, 0–1
    sessions: int  # with at least one response or prompt in the period
    ctx_p90: float | None  # 90th percentile of the sessions' peak context as a share of the window, 0–1
    lines_added: int
    lines_removed: int
    files: int  # distinct files created or changed
    weekly: list[float | None]  # $ in each of the 12 weeks that end with the period, oldest first; None: no data


def build_projects(ds: Dataset, *, sort: str = "cost", top: int | None = None,
                   anonymize: bool = False) -> list[ProjectRow]:
    """The rows sorted by `sort` (cost, sessions, lines added plus removed: highest first, ties by cost; name:
    A to Z), the first `top` of them when given. Hidden names sort by the cost rank behind them, so project-z comes
    before project-aa. Reads the weeks before the period from the archive (Dataset.trail), which must be open."""
    if sort not in SORTS:
        raise ValueError(f"unknown sort {sort!r}: use {', '.join(SORTS[:-1])} or {SORTS[-1]}")
    if top is not None and top < 1:
        raise ValueError(f"--top needs a number from 1, got {top}")
    msgs, prompts, edits = _by_project(ds.msgs), _by_project(ds.prompts), _by_project(ds.edits)
    paths = list(dict.fromkeys(chain(msgs, prompts, edits)))
    if not paths:
        return []
    total = total_cost(ds.msgs).usd
    fills = session_peak_fill(ds.msgs)
    weekly = _weekly(ds)
    rows = []
    for path in paths:
        cost = total_cost(msgs.get(path, ()))
        sessions = {fact.session_id for fact in chain(msgs.get(path, ()), prompts.get(path, ()))}
        changes = edits.get(path, [])
        rows.append(ProjectRow(
            label=NO_PROJECT if path is None else ds.labels.get(path, path),
            path=path or "",
            cost=cost,
            share=cost.usd / total if total else 0.0,
            sessions=len(sessions),
            ctx_p90=percentile([fills[sid] for sid in sessions if sid in fills], 90),
            lines_added=sum(e.added for e in changes),
            lines_removed=sum(e.removed for e in changes),
            files=len({e.file_path for e in changes if e.file_path}),
            weekly=weekly(path),
        ))
    rows.sort(key=lambda r: cost_rank(r.cost.usd, r.label, r.path))  # the rank that anonymized labels follow
    if anonymize:
        rows = [replace(row, label=anonymized_label(n), path=anonymized_label(n)) for n, row in enumerate(rows)]
    if sort == "sessions":
        rows.sort(key=lambda r: -r.sessions)  # stable: equal rows stay in order of cost
    elif sort == "lines":
        rows.sort(key=lambda r: -(r.lines_added + r.lines_removed))
    elif sort == "name" and not anonymize:  # hidden names already stand in the order of their rank
        rows.sort(key=lambda r: (r.label.casefold(), r.label))
    return rows if top is None else rows[:top]


def cost_rank(cost: float, label: str, path: str | None) -> tuple[float, str, str]:
    """The sort key of a project's rank in the period: its cost, highest first, then its label whatever the case,
    then its path. --anonymize names the projects after this rank (project-a the first), and every table that hides
    a project's name ranks with this key, so a project has the same name in `ccs stat projects` and in every other
    table."""
    return -cost, label.casefold(), path or ""


def hidden_projects(ds: Dataset) -> dict[str | None, str]:
    """Project path → 'project-a', 'project-b'…: the names `ccs stat projects --anonymize` gives the projects of the
    period (those with a response, prompt or edit in it), by the same rank (cost_rank), for every other view that
    hides a project's name."""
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


def _by_project(facts: Iterable[Any]) -> dict[str | None, list[Any]]:
    grouped: dict[str | None, list[Any]] = defaultdict(list)
    for fact in facts:
        grouped[fact.project].append(fact)
    return grouped


def _weekly(ds: Dataset) -> Callable[[str | None], list[float | None]]:
    """A project's cost per week over the 12 weeks (7-day blocks) that end with the period's last day: the spend
    of the days the transcripts cover. A week none of whose days they cover is None, so the weeks before the data
    begin never look like weeks without work."""
    last = ds.period.days()[-1]
    first = last - timedelta(days=7 * TRAIL_WEEKS - 1)
    starts = [first + timedelta(days=7 * n) for n in range(TRAIL_WEEKS)]
    covered = [any(ds.coverage.covers(start + timedelta(days=n)) for n in range(7)) for start in starts]
    sums: dict[str | None, list[float]] = defaultdict(lambda: [0.0] * TRAIL_WEEKS)
    for m in ds.trail():
        week = (m.day - first).days // 7
        if 0 <= week < TRAIL_WEEKS:
            sums[m.project][week] += m.cost

    def weekly(path: str | None) -> list[float | None]:
        costs = sums.get(path, [0.0] * TRAIL_WEEKS)
        return [cost if is_covered else None for cost, is_covered in zip(costs, covered, strict=True)]

    return weekly
