"""The projects table of `ccstat projects`: one row per project with its cost, share of the cost (a bar and a
percentage), sessions, cost per session, 90th percentile of the peak context, lines added and removed, files and the
cost of each of the last 12 weeks as a sparkline.

The table keeps to the width it is drawn in (render.table): when it is short, columns go in a fixed order (files
first, then the cost per session, the context, the lines, the share bar and the sessions) and the project name is
cut with '…'."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType

from ...metrics.projects import ProjectRow
from ..fmt import fmt_int, fmt_pct, fmt_usd
from ..table import Column, caption, empty_screen, fit_columns, heading, layout_table, lines_columns
from ..table import lines_text as lines_text  # re-exported: the overview still imports it from this screen
from ..widgets import Bar, Sparkline

if TYPE_CHECKING:
    from ..theme import Theme

BAR_WIDTH = 8
TREND_WEEKS = 12
NOTES = [("Share", "share of all projects"), ("Trend", "trend: cost per week, blank where there is no data")]


def cost_per_session(row: ProjectRow) -> float | None:
    """What an active session of the project costs on average; None without sessions."""
    return row.cost.usd / row.sessions if row.sessions else None


def render_projects(rows: Sequence[ProjectRow], theme: Theme, *, width: int, title: str | None = None,
                    hint: str | None = None) -> RenderableType:
    """The table of `rows` in their order, for a terminal `width` columns wide, under a bold `title` and above a
    caption that names the price basis. No rows gives a message that says so, and the `hint` of what to try."""
    if not rows:
        return empty_screen(title, "No projects with activity in this period.", hint, theme)
    per_session = [cost_per_session(row) for row in rows]
    columns = [
        Column.of("Project", [row.label for row in rows], narrowest=10),
        Column.of("Cost", [fmt_usd(row.cost.usd, partial=row.cost.partial) for row in rows], right=True),
        Column.of("Share", [fmt_pct(row.share) for row in rows], right=True),
        Column("", [Bar(row.share, 1.0, BAR_WIDTH, style=theme.accent) for row in rows], BAR_WIDTH, drop=5),
        Column.of("Sessions", [fmt_int(row.sessions) for row in rows], right=True, drop=6),
        Column.of("$/sess", [fmt_usd(cost, partial=row.cost.partial)
                             for cost, row in zip(per_session, rows, strict=True)], right=True, drop=2),
        Column.of("Ctx p90", [fmt_pct(row.ctx_p90) for row in rows], right=True, drop=3),
        *lines_columns([row.lines_added for row in rows], [row.lines_removed for row in rows], theme, drop=4),
        Column.of("Files", [fmt_int(row.files) for row in rows], right=True, drop=1),
        Column("Trend", [Sparkline(row.weekly, width=TREND_WEEKS, style=theme.muted, last_style=theme.accent)
                         for row in rows], TREND_WEEKS),
    ]
    shown = fit_columns(columns, width)
    return Group(*heading(title), layout_table(shown, width, theme), caption(NOTES, shown, width, theme))
