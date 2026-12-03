"""What Claude changed and shipped, for `ccs stat code`: the lines added and removed on each day, in each project and by
each kind of agent, the files it created and edited, the web pages it fetched and the searches it ran, the commits,
pushes and pull requests, and the dollars per 100 lines changed.

- Lines and files come from the edits (spec §6.4); a failed edit changed nothing, so it has none. A day the
  transcripts do not cover has no lines (None), which is not zero.
- A file is created when an edit of the period made it; the other files changed are edited. A Write without its
  result, as workflow agents mostly leave it, counts as making its file: nothing tells a new file from a rewrite.
- A commit or a push is a Bash call with a git commit or push among the commands of its line whose result was no
  error, so `git commit && git push` counts as both. A call that got no result is not counted: nothing says it ran.
- A pull request is one that a session linked (Claude Code's pr-link); one linked in several sessions counts once.
- Web pages are the WebFetch calls and searches the WebSearch calls, whatever their outcome.
- The dollars per 100 lines are the cost of all the period's responses over its lines added and removed; a model
  without a price makes them a lower bound, as it makes the cost one.
- A project is named by its label, or with --anonymize as `ccs stat projects --anonymize` names it."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from ..ingest.bash import categories
from .aggregate import Money, total_cost
from .projects import NO_PROJECT
from .sessions import _hidden_projects  # the one rank behind every hidden project name

if TYPE_CHECKING:
    from .dataset import Dataset, Tool

AGENT_KINDS = ("main", "subagent", "workflow")
CREATED = "create"  # the op of an edit that made its file
WEB_FETCH = "WebFetch"
WEB_SEARCH = "WebSearch"


@dataclass(frozen=True)
class CodeView:
    """What `ccs stat code` shows, and what its --json carries, field by field."""

    label: str  # the period, e.g. 'last 30 days (Nov 3 – Dec 2)'
    empty: bool  # no line changed, no commit, push, pull request or web call: the screen says so
    lines_added: int
    lines_removed: int
    daily: list[tuple[date, int | None, int | None]]  # (day, added, removed) for every day; None: no data
    by_project: list[tuple[str, int, int, int]]  # (label, added, removed, files), most lines changed first
    by_agent_kind: dict[str, tuple[int, int]]  # main, subagent and workflow → (added, removed)
    files_created: int  # distinct files an edit of the period made
    files_edited: int  # distinct files changed but not made in the period
    web_fetches: int
    web_searches: int
    commits: int
    pushes: int
    prs: int  # distinct pull requests linked
    cost: Money  # of all the period's responses
    usd_per_100_lines: float | None  # cost per 100 lines added and removed; None when no line changed


def build_code(ds: Dataset, *, anonymize: bool = False) -> CodeView:
    """The code view of the period of `ds`. Reads the edits, tool calls, events and responses, and with `anonymize`
    the prompts too, so build it before the archive is closed."""
    edits, tools = ds.edits, ds.tools
    added = sum(e.added for e in edits)
    removed = sum(e.removed for e in edits)
    changed = {e.file_path for e in edits if e.file_path}
    created = {e.file_path for e in edits if e.file_path and e.op == CREATED}
    commits, pushes = _successful(tools, "git_commit"), _successful(tools, "git_push")
    fetches = sum(1 for t in tools if t.tool == WEB_FETCH)
    searches = sum(1 for t in tools if t.tool == WEB_SEARCH)
    prs = len({e.detail for e in ds.events if e.kind == "pr" and e.detail})
    cost = total_cost(ds.msgs)
    lines = added + removed
    return CodeView(
        label=ds.period.label,
        empty=not (edits or commits or pushes or prs or fetches or searches),
        lines_added=added,
        lines_removed=removed,
        daily=_daily(ds),
        by_project=_by_project(ds, anonymize),
        by_agent_kind=_by_agent_kind(ds),
        files_created=len(created),
        files_edited=len(changed - created),
        web_fetches=fetches,
        web_searches=searches,
        commits=commits,
        pushes=pushes,
        prs=prs,
        cost=cost,
        usd_per_100_lines=cost.usd / lines * 100 if lines else None,
    )


def _successful(tools: list[Tool], category: str) -> int:
    """Bash calls with a command of `category` (git_commit, git_push) in their line that ran without an error."""
    return sum(1 for t in tools if t.is_error is False and category in categories(t.bash_category))


def _daily(ds: Dataset) -> list[tuple[date, int | None, int | None]]:
    added: dict[date, int] = defaultdict(int)
    removed: dict[date, int] = defaultdict(int)
    for e in ds.edits:
        added[e.day] += e.added
        removed[e.day] += e.removed
    return [(day, added[day], removed[day]) if ds.coverage.covers(day) else (day, None, None)
            for day in ds.period.days()]


def _by_project(ds: Dataset, anonymize: bool) -> list[tuple[str, int, int, int]]:
    """(label, added, removed, files) of each project with an edit: the most lines changed first, then by label."""
    sums: dict[str | None, list[int]] = defaultdict(lambda: [0, 0])
    files: dict[str | None, set[str]] = defaultdict(set)
    for e in ds.edits:
        sums[e.project][0] += e.added
        sums[e.project][1] += e.removed
        if e.file_path:
            files[e.project].add(e.file_path)
    hidden = _hidden_projects(ds) if anonymize else {}

    def label(path: str | None) -> str:
        if anonymize:
            return hidden[path]
        return NO_PROJECT if path is None else ds.labels.get(path, path)

    rows = [(label(path), plus, minus, len(files[path])) for path, (plus, minus) in sums.items()]
    rows.sort(key=lambda row: (-(row[1] + row[2]), row[0].casefold(), row[0]))
    return rows


def _by_agent_kind(ds: Dataset) -> dict[str, tuple[int, int]]:
    """The lines that the main thread, subagents and workflow agents added and removed, each kind there even
    without lines."""
    sums = {kind: [0, 0] for kind in AGENT_KINDS}
    for e in ds.edits:
        pair = sums.setdefault(e.agent_kind, [0, 0])
        pair[0] += e.added
        pair[1] += e.removed
    return {kind: (plus, minus) for kind, (plus, minus) in sums.items()}
