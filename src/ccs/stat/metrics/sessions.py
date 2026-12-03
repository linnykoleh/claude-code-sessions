"""Session rows: for each session with at least one response or prompt in the period its start, project, title, main
model, duration, prompts, cost, peak context, lines added and removed, and the share of its cost that subagents and
workflows spent. `ccs stat sessions` draws the top of these rows.

Everything counts the facts of the period only, as the project rows do: a session that began before the period
starts, for these rows, at its first response or prompt in it, and its duration runs from there to its last one.
The duration is wall-clock time, so a session left open overnight is long. A session's project is the project of
its first fact in the period; every fact of a session carries the project the archive gives the session (the
working directory of its earliest record), so it is the same whatever the period. --anonymize replaces titles with
session-a, session-b… in order of cost, and project names with the labels `ccs stat projects --anonymize` gives."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import chain
from operator import attrgetter
from typing import TYPE_CHECKING, Any

from .aggregate import Money, session_peak_fill, total_cost
from .projects import NO_PROJECT, anonymized_label, cost_rank

if TYPE_CHECKING:
    from .dataset import Dataset, Msg

SORTS = ("cost", "ctx", "time", "started")
DEFAULT_TOP = 20
_ts = attrgetter("ts")


@dataclass(frozen=True)
class SessionRow:
    session_id: str
    started: datetime  # the first response or prompt in the period, aware, in the period's time zone
    project: str  # the project's label; NO_PROJECT when the session has no cwd
    title: str | None  # the custom title, else the generated one; None when the session has neither
    model: str | None  # normalized id of the main thread's costliest model; None without a response
    duration: float  # seconds from the first response or prompt in the period to the last
    prompts: int
    cost: Money  # of the whole session: main thread, subagents and workflows
    ctx_peak: float | None  # the peak context of the main thread as a share of the window, 0–1; None: unknown
    lines_added: int
    lines_removed: int
    # Of the cost, spent by subagents and workflows, 0–1; None when there is no cost, or when a model without a
    # price makes the cost a lower bound (it would count as $0 and tip the share).
    delegated_share: float | None


def build_sessions(ds: Dataset, *, sort: str = "cost", top: int = DEFAULT_TOP,
                   anonymize: bool = False) -> list[SessionRow]:
    """The first `top` sessions by `sort`: cost (highest first), ctx (peak context, highest first, unknown last),
    time (duration, longest first) or started (newest first). Ties go to the higher cost, then the session id, so
    the order never changes between runs."""
    if sort not in SORTS:
        raise ValueError(f"unknown sort {sort!r}: use {', '.join(SORTS[:-1])} or {SORTS[-1]}")
    if top < 1:
        raise ValueError(f"--top needs a number from 1, got {top}")
    msgs, prompts, edits = _by_session(ds.msgs), _by_session(ds.prompts), _by_session(ds.edits)
    fills = session_peak_fill(ds.msgs)
    rows: dict[str, SessionRow] = {}
    paths: dict[str, str | None] = {}
    for sid in msgs.keys() | prompts.keys():  # the Dataset's active_session_ids()
        own, said, changes = msgs.get(sid, []), prompts.get(sid, []), edits.get(sid, [])
        first, last = min(chain(own, said), key=_ts), max(chain(own, said), key=_ts)
        cost = total_cost(own)
        delegated = sum(m.cost for m in own if m.agent_kind != "main")
        known = ds.sessions.get(sid)
        paths[sid] = first.project
        rows[sid] = SessionRow(
            session_id=sid,
            started=datetime.fromtimestamp(first.ts, ds.period.tz),
            project=NO_PROJECT if paths[sid] is None else ds.labels.get(paths[sid], paths[sid]),
            title=known.title if known else None,
            model=_main_model(own),
            duration=last.ts - first.ts,
            prompts=len(said),
            cost=cost,
            ctx_peak=fills.get(sid),
            lines_added=sum(e.added for e in changes),
            lines_removed=sum(e.removed for e in changes),
            delegated_share=None if cost.partial or not cost.usd else delegated / cost.usd,
        )
    ordered = sorted(rows.values(), key=_KEYS["cost"])
    if anonymize:
        hidden = _hidden_projects(ds)
        ordered = [replace(row, title=f"session-{anonymized_label(n).removeprefix('project-')}",
                           project=hidden[paths[row.session_id]]) for n, row in enumerate(ordered)]
    ordered.sort(key=_KEYS[sort])
    return ordered[:top]


def _cost_first(row: SessionRow) -> tuple[float, float, str]:
    return -row.cost.usd, -row.started.timestamp(), row.session_id


_KEYS: dict[str, Callable[[SessionRow], tuple[Any, ...]]] = {
    "cost": _cost_first,
    "ctx": lambda r: (r.ctx_peak is None, -(r.ctx_peak or 0.0), *_cost_first(r)),
    "time": lambda r: (-r.duration, *_cost_first(r)),
    "started": lambda r: (-r.started.timestamp(), *_cost_first(r)),
}


def _by_session(facts: Iterable[Any]) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = defaultdict(list)
    for fact in facts:
        grouped[fact.session_id].append(fact)
    return grouped


def _main_model(msgs: list[Msg]) -> str | None:
    """The model that cost most in the main thread (most responses, then its name, among models without a price);
    when the period holds no main-thread response, the same among all the session's responses."""
    pool = [m for m in msgs if m.agent_kind == "main"] or msgs
    totals: dict[str, list[float]] = {}
    for m in pool:
        entry = totals.setdefault(m.model, [0.0, 0])
        entry[0] += m.cost
        entry[1] += 1
    return max(totals, key=lambda model: (*totals[model], model), default=None)


def _hidden_projects(ds: Dataset) -> dict[str | None, str]:
    """Project path → 'project-a', 'project-b'…: the names `ccs stat projects --anonymize` gives the projects of the
    period (those with a response, prompt or edit in it), by the same rank (projects.cost_rank)."""
    spent: dict[str | None, list[Msg]] = defaultdict(list)
    for m in ds.msgs:
        spent[m.project].append(m)
    paths = dict.fromkeys(chain(spent, (p.project for p in ds.prompts), (e.project for e in ds.edits)))

    def rank(path: str | None) -> tuple[float, str, str]:
        label = NO_PROJECT if path is None else ds.labels.get(path, path)
        return cost_rank(total_cost(spent.get(path, ())).usd, label, path)

    return {path: anonymized_label(n) for n, path in enumerate(sorted(paths, key=rank))}
