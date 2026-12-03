"""The screen of `ccs stat tools`: the calls of the period with their errors and denials, the most called tools, the MCP
calls and their servers, the skills, the subagents by type, and the newest workflow runs with their agents, tokens and
cost. A period without tool calls or agents gets a short message instead, with what to try.

Each part opens with a line of its numbers, then lists its rows as a table: the tools and servers each with a bar of
their calls against the most called one, the runs newest first with a bar of their cost against the costliest one.
Skills and subagent types are listed on their line, the most used first. A line of numbers too long for the width goes
on to further lines at a ' · ', so no count is cut (render.table.flowed). --compact fits a 24-row terminal: fewer rows
in each table, no kinds of denial and no note of the runs left out, and each line of numbers on one line, which ends in
'· N more' when it leaves parts out. No line ever wraps: the tables drop their bars, then the denials and the
errors."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ...metrics.aggregate import Money
from ..fmt import fmt_count, fmt_day, fmt_int, fmt_pct, fmt_tokens, fmt_usd
from ..table import Column, empty_screen, fit_columns, flowed, layout_table
from ..widgets import Bar

if TYPE_CHECKING:
    from ...metrics.tools import ToolRow, ToolsView, WorkflowRow
    from ..theme import Theme

CAPTION = "cost = API-equivalent at list price"
NONE = "none in this period"
BAR_WIDTH = 8
ROWS = {False: (8, 5, 5), True: (5, 3, 3)}  # the tools, servers and runs a table shows, by --compact


def render_tools(view: ToolsView, theme: Theme, *, width: int, compact: bool = False,
                 hint: str | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; for a period without tool
    calls or agents, a message that says so and the `hint` of what to try."""
    if view.empty:
        return empty_screen(f"Tools · {view.label}", "No tool calls in this period.", hint, theme)
    tools, servers, runs = ROWS[compact]
    return Group(
        *_title(view, theme, width, compact),
        *_heading("Calls", _calls_parts(view, compact=compact), theme, width, compact),
        *_calls_table("Tool", view.tools[:tools], theme, width),
        *_heading("MCP", _mcp_parts(view), theme, width, compact),
        *_calls_table("Server", view.mcp_servers[:servers], theme, width),
        *_heading("Skills", _ranked(view.skills, "call"), theme, width, compact),
        *_heading("Subagents", _ranked(view.agent_types, "agent"), theme, width, compact),
        *_workflows(view.workflows, runs, theme, width, compact),
    )


def _title(view: ToolsView, theme: Theme, width: int, compact: bool) -> list[Text]:
    """'Tools · <period>' in bold and, when the runs show dollars, what they are: on the same line when it fits, else
    on the next one; when `compact` has no row to spare, the period is cut short to make room."""
    title = Text.assemble((f"Tools · {view.label}", "bold"), no_wrap=True, overflow="ellipsis")
    if not view.workflows:
        return [title]
    caption = f" · {CAPTION}"
    if title.cell_len + len(caption) > width:
        if not compact:
            return [title, Text(CAPTION, style=theme.muted, no_wrap=True, overflow="ellipsis")]
        title.truncate(max(1, width - len(caption)), overflow="ellipsis")
    title.append(caption, style=theme.muted)
    return [title]


def _calls_parts(view: ToolsView, *, compact: bool) -> list[str]:
    """'4,212 in 23 tools', '131 errors (3.1%)', '12 denied: user-rejected 9', 'automode-blocked 3': each kind of
    denial a part of its own, so that a line can go on between them; a single kind goes in brackets, without its
    count, which is the total. With `compact`, '12 denied' without the kinds."""
    total = view.total
    if not total.calls:
        return [NONE]
    parts = [f"{fmt_int(total.calls)} in {fmt_count(len(view.tools), 'tool')}", _errors(total)]
    if not total.denials:
        return [*parts, "none denied"]
    denied, kinds = f"{fmt_int(total.denials)} denied", view.denials_by_kind
    if compact:
        return [*parts, denied]
    if len(kinds) == 1:
        return [*parts, f"{denied} ({next(iter(kinds))})"]
    counts = [f"{kind} {fmt_int(count)}" for kind, count in kinds.items()]
    return [*parts, f"{denied}: {counts[0]}", *counts[1:]] if counts else [*parts, denied]


def _mcp_parts(view: ToolsView) -> list[str]:
    """'210 calls', '2 servers', '25 errors (11.9%)'."""
    mcp = view.mcp_total
    if not mcp.calls:
        return [NONE]
    return [fmt_count(mcp.calls, "call"), fmt_count(len(view.mcp_servers), "server"), _errors(mcp)]


def _errors(row: ToolRow) -> str:
    """'131 errors (3.1%)': the rate is of the calls with a result."""
    return f"{fmt_count(row.errors, 'error')} ({fmt_pct(row.error_rate, 1)})"


def _ranked(items: Sequence[tuple[str, int]], unit: str) -> list[str]:
    """'108 calls', 'writing-plans 40', 'tdd 30'…: the total, then each item, the most used first."""
    if not items:
        return [NONE]
    total = sum(count for _, count in items)
    return [fmt_count(total, unit), *(f"{name} {fmt_int(count)}" for name, count in items)]


def _calls_table(header: str, rows: Sequence[ToolRow], theme: Theme, width: int) -> list[Table]:
    """The rows with their calls and a bar of them against the most called, errors, error rate and denials."""
    if not rows:
        return []
    most = max(row.calls for row in rows)
    columns = [
        Column.of(header, [row.name for row in rows], narrowest=10),
        Column.of("Calls", [fmt_int(row.calls) for row in rows], right=True),
        Column("", [Bar(row.calls, most, BAR_WIDTH, style=theme.accent) for row in rows], BAR_WIDTH, drop=1),
        Column.of("Errors", [fmt_int(row.errors) for row in rows], right=True, drop=3),
        Column.of("Error rate", [fmt_pct(row.error_rate, 1) for row in rows], right=True),
        Column.of("Denied", [fmt_int(row.denials) for row in rows], right=True, drop=2),
    ]
    return [layout_table(fit_columns(columns, width), width, theme)]


def _workflows(runs: Sequence[WorkflowRow], top: int, theme: Theme, width: int,
               compact: bool) -> list[RenderableType]:
    """The runs' line of numbers, then the newest `top` of them, newest first: the start, the run, its agents,
    tokens, cost and a bar of the cost against the costliest run of the period. The line says when the table leaves
    runs out ('the newest 5'), but with `compact`, whose tables all keep fewer rows."""
    if not runs:
        return _heading("Workflows", [NONE], theme, width, compact)
    cost = Money(sum(run.cost.usd for run in runs), any(run.cost.partial for run in runs))
    parts = [fmt_count(len(runs), "run"), fmt_count(sum(run.agents for run in runs), "agent"),
             f"{fmt_tokens(sum(run.tokens for run in runs))} tokens", fmt_usd(cost.usd, partial=cost.partial)]
    shown = runs[::-1][:top]
    if len(shown) < len(runs) and not compact:
        parts.append(f"the newest {len(shown)}")
    costliest = max(run.cost.usd for run in runs)
    columns = [
        Column.of("Started", [f"{fmt_day(run.started.date())} {run.started:%H:%M}" for run in shown]),
        Column.of("Run", [run.run_id for run in shown], narrowest=12),
        Column.of("Agents", [fmt_int(run.agents) for run in shown], right=True),
        Column.of("Tokens", [fmt_tokens(run.tokens) for run in shown], right=True, drop=2),
        Column.of("Cost", [fmt_usd(run.cost.usd, partial=run.cost.partial) for run in shown], right=True),
        Column("", [Bar(run.cost.usd, costliest, BAR_WIDTH, style=theme.accent) for run in shown], BAR_WIDTH,
               drop=1),
    ]
    return [*_heading("Workflows", parts, theme, width, compact),
            layout_table(fit_columns(columns, width), width, theme)]


def _heading(name: str, parts: Sequence[str], theme: Theme, width: int, compact: bool) -> list[Text]:
    """'<name> · <part> · <part>', the parts muted, going on to further lines under the first part when the width is
    short; with `compact` on one line, which ends in '· N more' when it leaves parts out. The parts name skills, agent
    types and kinds of denial outside a table's cells, so they are cleaned as a cell is (render.table.flowed)."""
    lead = Text.assemble(name, (" · ", theme.muted))
    return flowed(lead, parts, width, indent=lead.cell_len, style=theme.muted, more=compact)
