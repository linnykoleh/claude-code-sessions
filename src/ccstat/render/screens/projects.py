"""The projects table of `ccstat projects`: one row per project with its cost, share of the cost (a bar and a
percentage), sessions, cost per session, 90th percentile of the peak context, lines added and removed, files and the
cost of each of the last 12 weeks as a sparkline.

Rows keep to the width they are drawn in. When it is short, columns go in a fixed order (files first, then cost per
session…) and the project name is cut with '…', so a number is never cut and nothing wraps. The helpers at the top
(clean, Column, fit_columns, layout_table, heading, caption, empty_screen, lines_text) serve the sessions table
too."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from rich import box
from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ...metrics.projects import ProjectRow
from ..fmt import fmt_int, fmt_pct, fmt_usd
from ..widgets import Bar, Sparkline

if TYPE_CHECKING:
    from ..theme import Theme

GAP = 2  # blank cells between columns
BAR_WIDTH = 8
TREND_WEEKS = 12
PRICE_LABEL = "API-equivalent at list price"  # every dollar figure is this, and says so
EMPTY_HINT = "Try --period 90d or --period all."
NOTES = [("Share", "share of all projects"), ("Trend", "trend: cost per week, blank where there is no data")]
_CONTROLS = {code: " " for code in (*range(0x20), *range(0x7F, 0xA0))}  # C0, DEL and C1


def clean(text: str) -> str:
    """`text` with every control character (C0, DEL and C1: newline, tab and escape among them) replaced by a space.
    Titles and project paths come from transcripts, so a newline in one would wrap a row and an escape would send
    the terminal a sequence. The length stays the same, so cells measure as they print."""
    return text.translate(_CONTROLS)


@dataclass(frozen=True)
class Column:
    """One column of a table: its header and one cell per row.

    `drop` says when the column goes if the width is short: 0 never, 1 first, 2 second… `narrowest` lets a column
    shrink (its cells end in '…') down to that many cells, when the width asks for it."""

    header: str
    cells: Sequence[RenderableType]
    width: int  # the widest cell or header
    right: bool = False
    drop: int = 0
    narrowest: int | None = None

    @classmethod
    def of(cls, header: str, cells: Sequence[str | Text], *, right: bool = False, drop: int = 0,
           narrowest: int | None = None, cap: int | None = None) -> Column:
        """A column of text cells (taken as they are, never as markup, but with control characters as spaces: see
        clean); `cap` limits how wide it grows when there is room."""
        texts = [_cleaned(cell) for cell in cells]
        widest = max([cell_len(header), *(cell_len(text.plain) for text in texts)])
        return cls(header, texts, widest if cap is None else min(widest, cap), right, drop, narrowest)

    @property
    def least(self) -> int:
        return self.width if self.narrowest is None else min(self.width, self.narrowest)


def _cleaned(cell: str | Text) -> Text:
    if isinstance(cell, Text):
        cell = cell.copy()
        cell.plain = clean(cell.plain)  # same length: the styles stay where they were
        return cell
    return Text(clean(cell))


def fit_columns(columns: Sequence[Column], width: int) -> list[Column]:
    """The columns that fit in `width`: those with the lowest `drop` go first, until the narrowest form of the
    rest fits (or only columns that never go are left)."""
    kept = list(columns)
    while _needed(kept) > width and any(column.drop for column in kept):
        kept.remove(min((column for column in kept if column.drop), key=lambda column: column.drop))
    return kept


def layout_table(columns: Sequence[Column], width: int, theme: Theme) -> Table:
    """A table of the columns (from fit_columns). Those that can shrink get what the others leave, from the first
    one on, up to their own widest cell."""
    sizes = {id(column): column.least for column in columns}
    spare = width - _needed(columns)
    for column in columns:
        grow = max(0, min(column.width - column.least, spare))
        sizes[id(column)] += grow
        spare -= grow
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, padding=(0, GAP - 1, 0, 0),
                  header_style="bold", border_style=theme.grid)
    for column in columns:
        table.add_column(column.header, width=sizes[id(column)], justify="right" if column.right else "left",
                         no_wrap=True, overflow="ellipsis")
    for cells in zip(*(column.cells for column in columns), strict=True):
        table.add_row(*cells)
    return table


def _needed(columns: Sequence[Column]) -> int:
    return sum(column.least for column in columns) + GAP * max(0, len(columns) - 1)


def heading(title: str | None) -> list[Text]:
    """The title line, bold and cut with '…' rather than wrapped; no line without a title."""
    return [] if title is None else [Text(title, style="bold", no_wrap=True, overflow="ellipsis")]


def caption(notes: Sequence[tuple[str, str]], shown: Sequence[Column], width: int, theme: Theme) -> Text:
    """The price label, then the notes whose column is in `shown`, as long as the line fits in `width`: a note is
    a (header of its column, text) pair."""
    headers = {column.header for column in shown}
    parts = [PRICE_LABEL]
    for header, note in notes:
        if header in headers and cell_len(" · ".join([*parts, note])) <= width:
            parts.append(note)
    return Text(" · ".join(parts), style=theme.muted, no_wrap=True, overflow="ellipsis")


def empty_screen(title: str | None, message: str, theme: Theme) -> RenderableType:
    """What a table shows without rows: the title, what is missing and what to try."""
    return Group(*heading(title), Text(message), Text(EMPTY_HINT, style=theme.muted))


def lines_text(added: int, removed: int, theme: Theme) -> Text:
    """'+120 -30', green and red, or muted when nothing changed."""
    if not added and not removed:
        return Text("+0 -0", style=theme.muted)
    return Text.assemble((f"+{fmt_int(added)}", theme.added), " ", (f"-{fmt_int(removed)}", theme.removed))


def cost_per_session(row: ProjectRow) -> float | None:
    """What an active session of the project costs on average; None without sessions."""
    return row.cost.usd / row.sessions if row.sessions else None


def render_projects(rows: Sequence[ProjectRow], theme: Theme, *, width: int,
                    title: str | None = None) -> RenderableType:
    """The table of `rows` in their order, for a terminal `width` columns wide, under a bold `title` and above a
    caption that names the price basis. No rows gives a message that says so."""
    if not rows:
        return empty_screen(title, "No projects with activity in this period.", theme)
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
        Column.of("Lines", [lines_text(row.lines_added, row.lines_removed, theme) for row in rows], right=True,
                  drop=4),
        Column.of("Files", [fmt_int(row.files) for row in rows], right=True, drop=1),
        Column("Trend", [Sparkline(row.weekly, width=TREND_WEEKS, style=theme.muted, last_style=theme.accent)
                         for row in rows], TREND_WEEKS),
    ]
    shown = fit_columns(columns, width)
    return Group(*heading(title), layout_table(shown, width, theme), caption(NOTES, shown, width, theme))
