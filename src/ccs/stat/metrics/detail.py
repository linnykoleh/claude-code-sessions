"""One project or one session in detail, for `ccs stat project` and `ccs stat session`: the numbers of the other screens
for that project or session alone.

- A project is found by its label, whole or in part, whatever the case (find_project): a whole label, or a whole
  path, wins over the labels that hold it, so 'api' finds api beside payments-api. Every project of the archive
  can be found, whether or not the period has its facts. A session is found by its id or the first characters of
  it (find_session), among the sessions open during the period. A name or a start of an id that several match
  raises ValueError, which names them; one that none matches is no error: the detail says so (project or
  session_id None), and so does the screen.
- The numbers come from the builders of the other screens, run on the Dataset narrowed to the project or the
  session (_Narrowed), so they are the numbers of the tables: the project's row of `ccs stat projects` (made from the
  whole period, which its share of all projects needs), the rows of `ccs stat sessions`, the views of `ccs stat code`,
  `ccs stat tools`, `ccs stat models` and `ccs stat context`, the verdict of the habit checks on the project alone, and
  a session's comparison with Claude Code's cost-state from `ccs stat verify`. Made here are only a session's cost per
  hour and its split between the main thread, subagents and workflows.
- With anonymize, the project is named project-a and a session's title session-a, as `--project … --anonymize`
  names them in every other command; the path, the name asked for and the branches are left out.

Each builder reads the tables it needs, so build the detail before the archive is closed."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from functools import cached_property
from typing import TYPE_CHECKING, Any

from ..text import clean
from . import checks
from .aggregate import Money, TokenTotals, daily_metric, delta_pct, token_totals, tokens_total, total_cost
from .code import CodeView, build_code
from .context import ContextView, build_context, turn_context
from .dataset import Dataset
from .models import AGENT_KINDS, ModelRow, build_models
from .overview import _spend_mix  # the one split of the cost by kind of token, as the overview's 'Spend by' line
from .projects import ProjectRow, anonymized_label, build_projects
from .sessions import SessionRow, build_sessions
from .tools import ToolsView, build_tools
from .verify import VerifyRow, build_verify

if TYPE_CHECKING:
    from pathlib import Path

    from .dataset import Edit, Event, Msg, Prompt, Session, Snapshot, Tool

LISTED = 10  # the matches an error names at most
HOUR = 3600
OUTSIDE = "the period holds only part of it"  # why a session is not compared with Claude Code's cost-state
NO_LEDGER = "Claude Code kept no cost-state for it"


@dataclass(frozen=True)
class ProjectDetail:
    """What `ccs stat project` shows, and what its --json carries, field by field."""

    label: str  # the period, e.g. 'last 30 days (Nov 3 – Dec 2)'
    query: str | None  # the name asked for; None with anonymize
    project: str | None  # the project's label (project-a with anonymize); None when no project matches the name
    path: str | None  # its folder; None when no project matches, and with anonymize
    empty: bool  # no response, prompt or edit of the project in the period: the screen says so
    row: ProjectRow | None  # its row of `ccs stat projects`, its share of all projects among it; None when empty
    cost_delta: float | None  # its cost against the previous period, in percent points; None: not comparable
    prompts: int
    active_days: int  # days with a prompt of the project
    cost_per_active_day: Money | None  # None without a prompt
    tokens: TokenTotals
    long_turns: float | None  # the share of the turns of every thread over 200K tokens; None without turns
    daily_cost: list[tuple[date, float | None]]  # USD on each day of the period; None: no data
    sessions: list[SessionRow]  # every session of the project in the period, costliest first
    models: list[ModelRow]  # costliest first
    code: CodeView
    tools: ToolsView
    verdict: checks.Verdict | None  # the checks on the project alone; None when none had data, or without advice


@dataclass(frozen=True)
class ThreadRow:
    """The responses of one kind of thread of a session: its main thread, its subagents or its workflow agents."""

    kind: str  # 'main', 'subagent' or 'workflow'
    agents: int  # the main thread is one; for the others, the agents that answered
    runs: int  # workflow runs; 0 for the other kinds
    turns: int  # responses, extra iterations left out
    tokens: int  # input, output, cache writes and cache reads
    cost: Money
    share: float | None  # of the session's cost, 0–1; None when nothing was spent, or a model without a price makes
    # the cost a lower bound, as the sessions' agents share is


@dataclass(frozen=True)
class SessionDetail:
    """What `ccs stat session` shows, and what its --json carries, field by field."""

    label: str  # the period, e.g. 'Dec 2'
    query: str  # the id or the first characters of it asked for
    session_id: str | None  # the whole id; None when no session matches
    empty: bool  # no response and no prompt of the session in the period: the screen says so
    row: SessionRow | None  # its row of `ccs stat sessions`: start, project, title, model, time, prompts, cost…
    version: str | None  # of Claude Code
    branches: list[str]  # the git branches it worked on; none with anonymize
    hourly_cost: list[tuple[datetime, float]]  # USD in each hour from its first response's to its last's, aware
    tokens: TokenTotals
    spend_mix: list[tuple[str, float]]  # (kind of token, share of the cost) as the overview splits it; [] unpriced
    threads: list[ThreadRow]  # the main thread, subagents and workflows, each there even without a response
    tools: ToolsView  # its tool calls, skills, subagent types and workflow runs
    code: CodeView  # its edits, files, commits, pushes and pull requests
    context: ContextView  # its turns, compactions, cache hits and the cache rebuilt after breaks
    ledger: VerifyRow | None  # its cost and lines against Claude Code's cost-state; None: see ledger_note
    ledger_note: str | None  # why there is no comparison; None when there is one, or the detail is empty


def find_project(ds: Dataset, name: str) -> str | None:
    """The path of the project that `name` names: the one whose label or path is `name`, whatever the case, else the
    one whose label holds it; None when no label holds it. ValueError when `name` is blank, and when several match,
    naming them."""
    wanted = name.strip().casefold()
    if not wanted:
        raise ValueError("the project's name is empty: give its name or part of it")
    whole = [path for path, label in ds.labels.items() if wanted in (label.casefold(), path.casefold())]
    found = whole or [path for path, label in ds.labels.items() if wanted in label.casefold()]
    if len(found) > 1:
        raise ValueError(_several(name, sorted((ds.labels[path] for path in found), key=_by_name), "project",
                                  "the name"))
    return found[0] if found else None


def find_session(ds: Dataset, prefix: str) -> Session | None:
    """The session open during the period of `ds` whose id is `prefix`, whatever the case, else the one whose id
    begins with it; None when no id does. ValueError when `prefix` is blank, and when several ids begin with it,
    naming them."""
    wanted = prefix.strip().casefold()
    if not wanted:
        raise ValueError("the session id is empty: give the id or its first characters")
    found = [s for sid, s in ds.sessions.items() if sid.casefold().startswith(wanted)]
    matches = [s for s in found if s.session_id.casefold() == wanted] or found
    if len(matches) > 1:
        raise ValueError(_several(prefix, sorted(s.session_id for s in matches), "session", "the id"))
    return matches[0] if matches else None


def build_project_detail(ds: Dataset, name: str, *, anonymize: bool = False, config_dir: Path | None = None,
                         no_advice: bool = False) -> ProjectDetail:
    """The detail of the project that `name` names (find_project) in the period of `ds`, which is loaded with its
    previous period for the trend of the cost. The checks read the files of `config_dir` as checks.run_checks does;
    `no_advice` leaves out the verdict."""
    path = find_project(ds, name)
    part = _Narrowed(ds, None if path is None else lambda fact: fact.project == path)
    empty = not (part.msgs or part.prompts or part.edits)
    sessions = build_sessions(part, top=max(1, len(part.active_session_ids())), anonymize=anonymize)
    row = None if empty else next((r for r in build_projects(ds) if r.path == path), None)
    label = None if path is None else anonymized_label(0) if anonymize else ds.labels.get(path, path)
    if anonymize and row is not None:
        row = replace(row, label=label, path=label)
    previous = part.previous
    comparable = previous is not None and previous.coverage.covers_period(previous.period)  # as the overview's
    return ProjectDetail(
        label=ds.period.label,
        query=None if anonymize else name.strip(),
        project=label,
        path=None if anonymize else path,
        empty=empty,
        row=row,
        cost_delta=delta_pct(total_cost(part.msgs).usd, total_cost(previous.msgs).usd) if comparable else None,
        prompts=len(part.prompts),
        active_days=len({p.day for p in part.prompts}),
        cost_per_active_day=checks.cost_per_active_day(part),
        tokens=token_totals(part.msgs),
        long_turns=turn_context(part.msgs).share_over_200k,
        daily_cost=list(daily_metric(part, "cost").items()),
        sessions=sessions,
        models=build_models(part),
        code=build_code(part, anonymize=anonymize),
        tools=build_tools(part),
        verdict=None if no_advice or empty else checks.verdict(part, config_dir=config_dir),
    )


def build_session_detail(ds: Dataset, prefix: str, *, anonymize: bool = False) -> SessionDetail:
    """The detail of the session whose id begins with `prefix` (find_session), in the period of `ds`: the facts of
    the period alone, as for every table, so give it a period that holds the whole session to see all of it."""
    session = find_session(ds, prefix)
    sid = None if session is None else session.session_id
    part = _Narrowed(ds, None if sid is None else lambda fact: fact.session_id == sid)
    rows = build_sessions(part, top=1, anonymize=anonymize)
    compared = build_verify(part, anonymize=anonymize, with_ccusage=False)
    ledger = compared.sessions[0] if compared.sessions else None
    note = None if ledger is not None or not rows else OUTSIDE if compared.outside else NO_LEDGER
    return SessionDetail(
        label=ds.period.label,
        query=prefix.strip(),
        session_id=sid,
        empty=not rows,
        row=rows[0] if rows else None,
        version=None if session is None else session.version,
        branches=[] if session is None or anonymize else list(session.branches),
        hourly_cost=_hourly(part),
        tokens=token_totals(part.msgs),
        spend_mix=_spend_mix(part),
        threads=_threads(part.msgs),
        tools=build_tools(part),
        code=build_code(part, anonymize=anonymize),
        context=build_context(part, anonymize=anonymize),
        ledger=ledger,
        ledger_note=note,
    )


class _Narrowed(Dataset):
    """The facts of a Dataset that `keep` takes, those of one project or of one session; none at all when `keep` is
    None, without reading anything. Each list is the parent's, filtered the first time it is asked for, so the facts
    are the parent's and in its order, and the archive is read only for what the parent has not read yet. The
    sessions are those of the parent that `keep` takes, and the previous period is narrowed alike. The snapshots
    stay the account's, as in every Dataset. The prompt history and the stats cache cannot be split by project or
    session, so a narrowed Dataset has none of them, as a Dataset under --project has no stats cache: a day before
    the transcripts has no data rather than the prompts of others."""

    def __init__(self, parent: Dataset, keep: Callable[[Any], bool] | None) -> None:
        sessions = {} if keep is None else {sid: s for sid, s in parent.sessions.items() if keep(s)}
        super().__init__(parent.period, parent.prices, parent.coverage, sessions, parent.labels,
                         loader=parent._loader, keep=sessions.__contains__)  # the loader: verify reads cost-state
        self._parent = parent
        self._take = keep
        self.previous = None if parent.previous is None else _Narrowed(parent.previous, keep)

    def _kept(self, facts: Callable[[], Sequence[Any]]) -> list[Any]:
        """The parent's facts that `keep` takes; none, without asking the parent for them, when it takes none."""
        take = self._take
        return [] if take is None else [fact for fact in facts() if take(fact)]

    @cached_property
    def msgs(self) -> list[Msg]:
        return self._kept(lambda: self._parent.msgs)

    @cached_property
    def prompts(self) -> list[Prompt]:
        return self._kept(lambda: self._parent.prompts)

    @cached_property
    def edits(self) -> list[Edit]:
        return self._kept(lambda: self._parent.edits)

    @cached_property
    def tools(self) -> list[Tool]:
        return self._kept(lambda: self._parent.tools)

    @cached_property
    def events(self) -> list[Event]:
        return self._kept(lambda: self._parent.events)

    @cached_property
    def turns_past_end(self) -> list[Event]:
        return self._kept(lambda: self._parent.turns_past_end)

    @cached_property
    def snapshots(self) -> list[Snapshot]:
        return self._parent.snapshots

    @cached_property
    def history_prompts(self) -> dict[date, int]:
        return {}

    @cached_property
    def stats_days(self) -> dict[date, dict]:
        return {}

    @cached_property
    def _trail(self) -> list[Msg]:
        return self._kept(self._parent.trail)


def _hourly(ds: Dataset) -> list[tuple[datetime, float]]:
    """The cost of each hour from the hour of the first response to that of the last, in the period's time zone; an
    hour without a response is zero. The hours count from the local start of the first one, an hour apart, so a
    clock change shows as an hour of the same name twice, or one skipped."""
    msgs = ds.msgs  # in time order
    if not msgs:
        return []
    tz = ds.period.tz
    first = datetime.fromtimestamp(msgs[0].ts, tz).replace(minute=0, second=0, microsecond=0).timestamp()
    spent = [0.0] * (int((msgs[-1].ts - first) // HOUR) + 1)
    for m in msgs:
        spent[int((m.ts - first) // HOUR)] += m.cost
    return [(datetime.fromtimestamp(first + HOUR * n, tz), usd) for n, usd in enumerate(spent)]


def _threads(msgs: Sequence[Msg]) -> list[ThreadRow]:
    """A row for the main thread, the subagents and the workflows, in that order and each there even without a
    response, then any other kind of agent by name."""
    by_kind: dict[str, list[Msg]] = defaultdict(list)
    for m in msgs:
        by_kind[m.agent_kind].append(m)
    whole = total_cost(msgs)
    rows = []
    for kind in [*AGENT_KINDS, *sorted(set(by_kind) - set(AGENT_KINDS))]:
        own = by_kind.get(kind, [])
        cost = total_cost(own)
        rows.append(ThreadRow(
            kind=kind,
            agents=len({m.agent_id for m in own}),  # the main thread's responses have no agent id: one thread
            runs=len({m.run_id for m in own if m.run_id is not None}),
            turns=sum(1 for m in own if not m.is_extra),
            tokens=sum(map(tokens_total, own)),
            cost=cost,
            share=None if whole.partial or not whole.usd else cost.usd / whole.usd,
        ))
    return rows


def _several(asked: str, names: list[str], kind: str, more_of: str) -> str:
    """"'alp' matches 2 projects: alpha, alphabet. Give more of the name.", naming LISTED at most. The message reaches
    the terminal, and a session's id is kept as the transcript wrote it, so the names are cleaned."""
    shown = ", ".join(map(clean, names[:LISTED])) + (f" and {len(names) - LISTED} more" if len(names) > LISTED else "")
    return f"{asked.strip()!r} matches {len(names)} {kind}s: {shown}. Give more of {more_of}."


def _by_name(label: str) -> tuple[str, str]:
    return label.casefold(), label
