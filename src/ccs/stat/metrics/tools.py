"""How Claude used its tools, for `ccs stat tools`: the calls of each tool with their errors and the calls refused
permission, the MCP servers, the skills it ran, the subagents by type and the workflow runs with their agents, tokens
and cost.

- A call's outcome is its result. A call whose result never came (it was still running, or was cut off) has none,
  so an error rate is the errors among the calls with a result, and None when no call has one.
- A call refused permission is a denial, of the kind Claude Code's toolDenialKind names (user-rejected,
  automode-blocked, permission-rule…). Claude Code reports it as an error too, so it counts among the errors.
- An MCP tool counts under its own name among the tools, and with the other tools of its server among the servers.
- Skills are the Skill calls by skill. Subagents are the agents that answered in the period, by their type; the
  agents of a workflow are counted in its run instead.
- A workflow run is the responses of one run id: its agents are the distinct agents that answered, its tokens the
  five kinds, its cost at list price, and it started at its first response in the period."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from .aggregate import Money, tokens_total, total_cost

if TYPE_CHECKING:
    from .dataset import Dataset, Msg, Tool

ALL = "all"  # the name of the row of every call
MCP = "MCP"  # the name of the row of every MCP call
SKILL = "Skill"
UNKNOWN = "(unknown)"  # a skill or agent type that the transcript does not name


@dataclass(frozen=True)
class ToolRow:
    name: str  # a tool, an MCP server, or ALL and MCP for the totals
    calls: int
    errors: int  # calls whose result was an error, denials among them
    error_rate: float | None  # errors of the calls with a result, 0–1; None when no call has a result
    denials: int  # calls refused permission


@dataclass(frozen=True)
class WorkflowRow:
    run_id: str  # 'wf_…'
    agents: int  # distinct agents that answered
    tokens: int  # input, output, cache writes and cache reads
    cost: Money
    started: datetime  # the run's first response in the period, aware, in the period's time zone


@dataclass(frozen=True)
class ToolsView:
    """What `ccs stat tools` shows, and what its --json carries, field by field."""

    label: str  # the period, e.g. 'last 30 days (Nov 3 – Dec 2)'
    empty: bool  # no tool call and no agent in the period: the screen says so
    total: ToolRow  # every call, MCP calls among them
    tools: list[ToolRow]  # by name, the most called first
    mcp_total: ToolRow  # every MCP call
    mcp_servers: list[ToolRow]  # by server, the most called first
    skills: list[tuple[str, int]]  # (skill, calls), the most called first
    agent_types: list[tuple[str, int]]  # (agent type, subagents), the most used first
    workflows: list[WorkflowRow]  # in the order they started
    denials_by_kind: dict[str, int]  # the most frequent first


def build_tools(ds: Dataset) -> ToolsView:
    """The tools view of the period of `ds`. Reads the tool calls and the responses, so build it before the archive is
    closed."""
    tools = ds.tools
    subagents = {(m.agent_type, m.agent_id) for m in ds.msgs if m.agent_kind == "subagent"}
    workflows = _workflows(ds)
    return ToolsView(
        label=ds.period.label,
        empty=not tools and not subagents and not workflows,
        total=_row(ALL, tools),
        tools=_rows(tools, lambda t: t.tool),
        mcp_total=_row(MCP, [t for t in tools if t.mcp_server is not None]),
        mcp_servers=_rows(tools, lambda t: t.mcp_server),
        skills=_ranked(t.detail or UNKNOWN for t in tools if t.tool == SKILL),
        agent_types=_ranked(agent_type or UNKNOWN for agent_type, _ in subagents),
        workflows=workflows,
        denials_by_kind=dict(_ranked(t.denial_kind for t in tools if t.denial_kind)),
    )


def _row(name: str, calls: list[Tool]) -> ToolRow:
    answered = [t for t in calls if t.is_error is not None]
    errors = sum(1 for t in answered if t.is_error)
    return ToolRow(name=name, calls=len(calls), errors=errors,
                   error_rate=errors / len(answered) if answered else None,
                   denials=sum(1 for t in calls if t.denial_kind))


def _rows(tools: list[Tool], key: Callable[[Tool], str | None]) -> list[ToolRow]:
    """A row for each value of key(call) but None, the most called first, then by name."""
    grouped: dict[str, list[Tool]] = defaultdict(list)
    for t in tools:
        name = key(t)
        if name is not None:
            grouped[name].append(t)
    rows = [_row(name, calls) for name, calls in grouped.items()]
    rows.sort(key=lambda row: (-row.calls, row.name.casefold(), row.name))
    return rows


def _ranked(names: Iterable[str]) -> list[tuple[str, int]]:
    """(name, count) of each name, the most frequent first, then by name."""
    return sorted(Counter(names).items(), key=lambda item: (-item[1], item[0].casefold(), item[0]))


def _workflows(ds: Dataset) -> list[WorkflowRow]:
    runs: dict[str, list[Msg]] = defaultdict(list)
    for m in ds.msgs:
        if m.agent_kind == "workflow" and m.run_id is not None:
            runs[m.run_id].append(m)
    rows = [WorkflowRow(run_id=run_id, agents=len({m.agent_id for m in own}), tokens=sum(map(tokens_total, own)),
                        cost=total_cost(own), started=datetime.fromtimestamp(own[0].ts, ds.period.tz))
            for run_id, own in runs.items()]  # a Dataset holds the responses in time order
    rows.sort(key=lambda row: (row.started, row.run_id))
    return rows
