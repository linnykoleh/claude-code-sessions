"""One project in detail, for `ccs stat project` and Enter on a project in the window: the numbers of the other
screens for that project alone.

- A project is found by its label, whole or in part, whatever the case (find_project): a whole label, or a whole
  path, wins over the labels that hold it, so 'api' finds api beside payments-api. Every project of the archive
  can be found, whether or not the period has its facts. A name that several match raises ValueError, which names
  them; one that none matches is no error: the detail says so (project None), and so does the screen.
- The numbers come from the builders of the other screens, run on the Dataset narrowed to the project (_Narrowed),
  so they are the numbers of the tables: the project's row of `ccs stat projects` (made from the whole period, which
  its share of all projects needs), its sessions' rows (metrics.sessions), the views of `ccs stat code`,
  `ccs stat tools` and `ccs stat models`, and the verdict of the habit checks on the project alone.
- With anonymize, the project is named project-a and its sessions' titles session-a…, as `--project … --anonymize`
  names them in every other command; the path and the name asked for are left out.

Each builder reads the tables it needs, so build the detail before the archive is closed."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property
from typing import TYPE_CHECKING, Any

from ..text import clean
from . import checks
from .aggregate import Money, TokenTotals, daily_metric, delta_pct, token_totals, total_cost
from .code import CodeView, build_code
from .context import turn_context
from .dataset import Dataset
from .models import ModelRow, build_models
from .projects import ProjectRow, anonymized_label, build_projects
from .sessions import SessionRow, build_sessions
from .tools import ToolsView, build_tools

if TYPE_CHECKING:
    from pathlib import Path

    from .dataset import Edit, Event, Msg, Prompt, Snapshot, Tool

LISTED = 10  # the matches an error names at most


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


def build_project_detail(ds: Dataset, name: str, *, anonymize: bool = False, config_dir: Path | None = None,
                         no_advice: bool = False) -> ProjectDetail:
    """The detail of the project that `name` names (find_project) in the period of `ds`, which is loaded with its
    previous period for the trend of the cost. The checks read the files of `config_dir` as checks.run_checks does;
    `no_advice` leaves out the verdict."""
    path = find_project(ds, name)
    part = _Narrowed(ds, None if path is None else lambda fact: fact.project == path)
    empty = not (part.msgs or part.prompts or part.edits)
    sessions = build_sessions(part, anonymize=anonymize)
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


class _Narrowed(Dataset):
    """The facts of a Dataset that `keep` takes, those of one project; none at all when `keep` is None, without
    reading anything. Each list is the parent's, filtered the first time it is asked for, so the facts
    are the parent's and in its order, and the archive is read only for what the parent has not read yet. The
    sessions are those of the parent that `keep` takes, and the previous period is narrowed alike. The snapshots
    stay the account's, as in every Dataset. The prompt history and the stats cache cannot be split by project, so
    a narrowed Dataset has none of them, as a Dataset under --project has no stats cache: a day before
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


def _several(asked: str, names: list[str], kind: str, more_of: str) -> str:
    """"'alp' matches 2 projects: alpha, alphabet. Give more of the name.", naming LISTED at most. The message reaches
    the terminal, and a label comes from a folder's name, so the names are cleaned."""
    shown = ", ".join(map(clean, names[:LISTED])) + (f" and {len(names) - LISTED} more" if len(names) > LISTED else "")
    return f"{asked.strip()!r} matches {len(names)} {kind}s: {shown}. Give more of {more_of}."


def _by_name(label: str) -> tuple[str, str]:
    return label.casefold(), label
