"""The sessions table of `ccs stat sessions`: one row per session with its start, project, title, main model, time,
prompts, cost, peak context, lines added and removed, the share of the cost that agents spent, and a short id.

Like the projects table it keeps to the width it is drawn in (render.table): when that is short, the id goes first,
then the agents' share, the model, prompts, lines, context, time and the project, and the project and the title are
cut with '…'."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.text import Text

from ...metrics.sessions import SessionRow
from ..fmt import DASH, fmt_day, fmt_duration, fmt_int, fmt_pct, fmt_usd
from ..table import Column, caption, empty_screen, fit_columns, heading, layout_table, lines_columns

if TYPE_CHECKING:
    from ..theme import Theme

UNTITLED = "(untitled)"
ID_LENGTH = 8
NOTES = [("Ctx", "ctx: peak share of the window"), ("Agents", "agents: share of cost by subagents and workflows")]


def render_sessions(rows: Sequence[SessionRow], theme: Theme, *, width: int, title: str | None = None,
                    hint: str | None = None) -> RenderableType:
    """The table of `rows` in their order, for a terminal `width` columns wide, under a bold `title` and above a
    caption that names the price basis. No rows gives a message that says so, and the `hint` of what to try."""
    if not rows:
        return empty_screen(title, "No sessions in this period.", hint, theme)
    titles = [Text(row.title) if row.title else Text(UNTITLED, style=theme.muted) for row in rows]
    columns = [
        Column.of("Start", [_start(row) for row in rows]),
        Column.of("Project", [row.project for row in rows], narrowest=8, cap=22, drop=8),
        Column.of("Title", titles, narrowest=24, cap=40),
        Column.of("Model", [row.model.removeprefix("claude-") if row.model else DASH for row in rows], drop=3),
        Column.of("Time", [fmt_duration(row.duration) for row in rows], right=True, drop=7),
        Column.of("Prompts", [fmt_int(row.prompts) for row in rows], right=True, drop=4),
        Column.of("Cost", [fmt_usd(row.cost.usd, partial=row.cost.partial) for row in rows], right=True),
        Column.of("Ctx", [fmt_pct(row.ctx_peak) for row in rows], right=True, drop=6),
        *lines_columns([row.lines_added for row in rows], [row.lines_removed for row in rows], theme, drop=5),
        Column.of("Agents", [fmt_pct(row.delegated_share) for row in rows], right=True, drop=2),
        Column.of("ID", [row.session_id[:ID_LENGTH] for row in rows], drop=1),
    ]
    shown = fit_columns(columns, width)
    return Group(*heading(title), layout_table(shown, width, theme), caption(NOTES, shown, width, theme))


def _start(row: SessionRow) -> str:
    """'Dec 1 08:00', in the time zone of the period."""
    return f"{fmt_day(row.started.date())} {row.started:%H:%M}"
