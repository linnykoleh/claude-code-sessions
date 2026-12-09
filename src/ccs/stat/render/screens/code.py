"""The screen of `ccs stat code`: the lines Claude added and removed with the files, the dollars per 100 lines and the
lines of each day as two-sided bars, the share of the lines by each kind of agent, the commits, pushes and pull
requests, the web pages it fetched and the projects with the most lines changed. A period without code changes gets a
short message instead, with what to try.

Each day is a row: the lines removed grow left of an axis, the lines added right of it, and the signed numbers stand
beside them. Both sides share one scale, which runs from the most lines removed on a day to the most added, so the
axis stands where zero falls on it: far to the left when little is removed, as is usual. Block characters fill the
right part of a cell for an eighth and a half only, so the removed bar ends in reverse video: the left part of a cell
in the background's colour on the removed colour (DivergingBar). A day the transcripts do not cover is blank, without
the axis; a day without changes is the axis alone. The newest 31 days at most are drawn.

--compact fits a 24-row terminal: the days become a sparkline of the lines added and one of the lines removed, as
`ccs stat limits --compact` draws its windows: the newest days that fit, a cell each, each line with the peak among
them.

The line of the totals says when the chart leaves days out ('the newest 31 days') and when its blanks are days without
data; these notes take a line of their own when they do not fit beside the totals. No line ever wraps: a line too
long for the width ends in '…', and the projects' table drops its files first."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.measure import Measurement
from rich.table import Table
from rich.text import Text

from ..fmt import fmt_count, fmt_day, fmt_int, fmt_pct, fmt_tokens, fmt_usd
from ..table import MINUS, Column, empty_screen, fit_columns, layout_table, lines_columns
from ..widgets import RIGHT, Sparkline

if TYPE_CHECKING:
    from ...metrics.code import CodeView
    from ..theme import Theme

CAPTION = "cost = API-equivalent at list price"
MAX_DAYS = 31  # the newest days the bars draw
MAX_BARS = 60  # the cells of both sides of the axis together, at most
DAY = 6  # 'Nov 30'
TOP_PROJECTS = 5
LABEL = 7  # --compact: '+Lines ' before the numbers
COMPACT_TEXT = 26  # --compact: the numbers, before the sparkline of the days
KINDS = {"main": "main", "subagent": "subagents", "workflow": "workflows"}
FULL = RIGHT[-1]
# Without colour there is no reverse video either: the part of a cell filled from the right, in eighths, drawn as
# the nearest of the blocks that fill a cell from the right (an eighth, a half, the whole).
FROM_RIGHT = {1: "▕", 2: "▕", 3: "▐", 4: "▐", 5: "▐", 6: FULL, 7: FULL}


class DivergingBar:
    """One day's lines: the lines removed on `left` cells to the left of an axis and the lines added on `right` cells
    to its right, `scale` lines to a cell on both sides, in eighths of a cell. A value above zero shows at least an
    eighth, and one beyond its side fills it. None is no data: blank, without the axis. Zero is no bar.

    The removed bar fills its cells from the axis outwards, so its outer cell is filled from the right, which block
    characters do for an eighth and a half only: the cell is drawn in reverse video, the block filled from the left
    in the background's colour on the removed colour. Without colour, where reverse video is not drawn either, the
    cell is the nearest block filled from the right (FROM_RIGHT)."""

    def __init__(self, added: int | None, removed: int | None, *, scale: float, left: int, right: int,
                 theme: Theme) -> None:
        self.added = added
        self.removed = removed
        self.scale = scale
        self.left = max(0, left)
        self.right = max(0, right)
        self.theme = theme

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        width = min(self.left + 1 + self.right, options.max_width)
        return Measurement(width, width)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        theme = self.theme
        if self.added is None or self.removed is None:
            yield _line(" " * (self.left + 1 + self.right))
            return
        full, rest = divmod(self._eighths(self.removed, self.left), 8)
        if not rest:
            edge: tuple[str, str] = ("", "")
        elif console.no_color or console.color_system is None:
            edge = (FROM_RIGHT[rest], theme.removed)
        else:
            edge = (RIGHT[7 - rest], f"reverse {theme.removed}")
        removed = (" " * (self.left - full - (1 if rest else 0)), edge, (FULL * full, theme.removed))
        full, rest = divmod(self._eighths(self.added, self.right), 8)
        added = FULL * full + (RIGHT[rest - 1] if rest else "")
        yield _line(*removed, ("│", theme.grid), (added, theme.added), " " * (self.right - len(added)))

    def _eighths(self, value: int, cells: int) -> int:
        """The eighths of a cell that `value` lines take on a side of `cells` cells."""
        eighths = math.floor(value / self.scale * 8 + 0.5) if self.scale > 0 else 0
        eighths = min(eighths, 8 * cells)
        return 1 if eighths == 0 and value > 0 and cells else eighths


def render_code(view: CodeView, theme: Theme, *, width: int, compact: bool = False,
                hint: str | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; for a period without code
    changes, a message that says so and the `hint` of what to try."""
    if view.empty:
        return empty_screen(f"Code · {view.label}", "No code changes in this period.", hint, theme)
    if compact:
        text, chart = _compact_widths(width)
        shown = view.daily[-chart:]  # the newest days, a cell each: what the sparklines draw
        days = _sparklines(shown, theme, text, chart)
    else:
        shown = view.daily[-MAX_DAYS:]
        days = _days(shown, theme, width)
    return Group(*_title(view, theme, width, compact), *_lines_heading(view, shown, theme, width), days,
                 _heading("Agents", _agents_text(view), theme), _heading("Git", _git_text(view), theme),
                 _heading("Web", _web_text(view), theme), _projects(view, theme, width))


def _title(view: CodeView, theme: Theme, width: int, compact: bool) -> list[Text]:
    """'Code · <period>' in bold and what the dollars are: on the same line when it fits, else on the next one; when
    `compact` has no row to spare, the period is cut short to make room."""
    title = Text.assemble((f"Code · {view.label}", "bold"), no_wrap=True, overflow="ellipsis")
    caption = f" · {CAPTION}"
    if title.cell_len + len(caption) > width:
        if not compact:
            return [title, Text(CAPTION, style=theme.muted, no_wrap=True, overflow="ellipsis")]
        title.truncate(max(1, width - len(caption)), overflow="ellipsis")
    title.append(caption, style=theme.muted)
    return [title]


def _lines_heading(view: CodeView, shown: Sequence[tuple[date, int | None, int | None]], theme: Theme,
                   width: int) -> list[Text]:
    """'Lines · +48.2K −9.1K · 412 files · 120 new · $5.90 per 100 lines', then what the chart of the `shown` days
    leaves out: the older days of a long period, the days without data. The notes stand on the same line when they
    fit, else on the next one, so they are never cut."""
    per_100 = fmt_usd(view.usd_per_100_lines, partial=view.cost.partial)
    line = _heading("Lines", f"+{fmt_tokens(view.lines_added)} {MINUS}{fmt_tokens(view.lines_removed)} · "
                    f"{fmt_count(view.files_created + view.files_edited, 'file')} · "
                    f"{fmt_int(view.files_created)} new · {per_100} per 100 lines", theme)
    notes = []
    if len(shown) < len(view.daily):
        notes.append(f"the newest {fmt_count(len(shown), 'day')}")
    if any(added is None for _, added, _ in shown):
        notes.append("blank = no data")
    if not notes:
        return [line]
    note = " · ".join(notes)
    if line.cell_len + 3 + cell_len(note) > width:
        return [line, Text(note, style=theme.muted, no_wrap=True, overflow="ellipsis")]
    line.append(f" · {note}", style=theme.muted)
    return [line]


def _days(shown: Sequence[tuple[date, int | None, int | None]], theme: Theme, width: int) -> Table:
    """A row for each day: its date, the lines removed, the two-sided bar and the lines added, the numbers in
    columns as wide as their widest. The bars take what is left, MAX_BARS cells at most, shared between the sides
    in proportion to the most lines each has on a day, so both have one scale."""
    minus = [_signed(MINUS, removed, theme.removed, theme) for _, _, removed in shown]
    plus = [_signed("+", added, theme.added, theme) for _, added, _ in shown]
    minus_width = max([1, *(cell_len(text.plain) for text in minus)])
    plus_width = max([1, *(cell_len(text.plain) for text in plus)])
    cells = max(2, min(MAX_BARS, width - DAY - minus_width - plus_width - 4))  # 3 gaps and the axis
    known = [(added, removed) for _, added, removed in shown if added is not None and removed is not None]
    most_added = max((added for added, _ in known), default=0)
    most_removed = max((removed for _, removed in known), default=0)
    if most_added + most_removed:
        left = round(cells * most_removed / (most_added + most_removed))
        left = min(max(left, 1 if most_removed else 0), cells - 1 if most_added else cells)
    else:
        left = cells // 2
    right = cells - left
    scale = max(most_removed / left if left else 0.0, most_added / right if right else 0.0)  # lines to a cell
    grid = Table.grid(padding=(0, 1, 0, 0))
    grid.add_column(width=DAY, no_wrap=True)
    grid.add_column(width=minus_width, justify="right", no_wrap=True)
    grid.add_column(width=cells + 1, no_wrap=True)
    grid.add_column(width=plus_width, justify="right", no_wrap=True)
    for (day, added, removed), minus_text, plus_text in zip(shown, minus, plus, strict=True):
        bar = DivergingBar(added, removed, scale=scale, left=left, right=right, theme=theme)
        grid.add_row(fmt_day(day), minus_text, bar, plus_text)
    return grid


def _compact_widths(width: int) -> tuple[int, int]:
    """--compact: the cells of the numbers and of the sparklines, a day to a cell, after the label. Every column has
    its width, so a row never takes more than `width`."""
    text = min(COMPACT_TEXT, max(1, width - LABEL - 1))
    return text, max(1, width - LABEL - text)


def _sparklines(shown: Sequence[tuple[date, int | None, int | None]], theme: Theme, text: int, chart: int) -> Table:
    """--compact: a line for the lines added and one for the lines removed, each with the peak of the `shown` days
    in `text` cells and those days as a sparkline in `chart` cells, which has a cell for each of them."""
    grid = Table.grid()
    grid.add_column(width=LABEL, no_wrap=True)
    grid.add_column(width=text, no_wrap=True, overflow="ellipsis")
    grid.add_column(width=chart, no_wrap=True)
    for sign, index, style in (("+", 1, theme.added), (MINUS, 2, theme.removed)):
        grid.add_row(f"{sign}Lines", Text(_peak(sign, shown, index), style=theme.muted),
                     Sparkline([row[index] for row in shown], style=style))
    return grid


def _peak(sign: str, daily: Sequence[tuple[date, int | None, int | None]], index: int) -> str:
    """'peak +3,402 on Nov 21': the first of the days with the most; 'none' when no day has any."""
    known = [(row[0], row[index]) for row in daily if row[index] is not None]
    if not known:
        return "no data"
    day, most = max(known, key=lambda item: item[1])  # max keeps the first of equal days
    return f"peak {sign}{fmt_int(most)} on {fmt_day(day)}" if most else "none"


def _agents_text(view: CodeView) -> str:
    """'main 62% · subagents 9% · workflows 29% of lines': each kind's share of the lines added and removed, in a
    fixed order, the kinds without lines left out."""
    changed = {kind: added + removed for kind, (added, removed) in view.by_agent_kind.items()}
    total = sum(changed.values())
    if not total:
        return "no lines changed"
    shares = [f"{KINDS.get(kind, kind)} {fmt_pct(lines / total)}" for kind, lines in changed.items() if lines]
    return f"{' · '.join(shares)} of lines"


def _git_text(view: CodeView) -> str:
    pushes = f"{fmt_int(view.pushes)} push{'' if view.pushes == 1 else 'es'}"
    return f"{fmt_count(view.commits, 'commit')} · {pushes} · {fmt_count(view.prs, 'pull request')}"


def _web_text(view: CodeView) -> str:
    searches = f"{fmt_int(view.web_searches)} search{'' if view.web_searches == 1 else 'es'}"
    return f"{fmt_count(view.web_fetches, 'page')} fetched · {searches}"


def _projects(view: CodeView, theme: Theme, width: int) -> RenderableType:
    """The projects with the most lines changed, with their files; a line that says so when no line changed."""
    rows = view.by_project[:TOP_PROJECTS]
    if not rows:
        return _heading("Projects", "no lines changed", theme)
    columns = [Column.of("Project", [label for label, *_ in rows], narrowest=10),
               *lines_columns([added for _, added, _, _ in rows], [removed for _, _, removed, _ in rows], theme),
               Column.of("Files", [fmt_int(files) for *_, files in rows], right=True, drop=1)]
    return layout_table(fit_columns(columns, width), width, theme)


def _signed(sign: str, n: int | None, style: str, theme: Theme) -> Text:
    """'+1,034' or '−120' in the colour of its side, a zero muted, and no data blank."""
    if n is None:
        return Text("")
    return Text(f"{sign}{fmt_int(n)}", style=style if n else theme.muted)


def _heading(name: str, note: str, theme: Theme) -> Text:
    """'<name> · <note>', the note muted, cut with '…' rather than wrapped."""
    return Text.assemble(name, (f" · {note}", theme.muted), no_wrap=True, overflow="ellipsis")


def _line(*parts: str | tuple[str, str]) -> Text:
    """One line that is cropped, never wrapped, at the width it is drawn in."""
    return Text.assemble(*parts, no_wrap=True, overflow="crop", end="\n")
