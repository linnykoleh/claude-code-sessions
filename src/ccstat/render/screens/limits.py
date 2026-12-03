"""The screen of `ccstat limits`: how full the 5-hour and the weekly window ran on each day, the requests refused for a
full window, and the newest 5-hour blocks with their tokens, cost and burn rate. A period that no source covers gets
a short message instead; a period without snapshots says that it has no percentages, and shows the rest.

Each part opens with a line of its numbers (the peak and how often the window was full; the refusals by window; the
number of blocks), then draws its days as columns, the scale cut at the 95th percentile as on every screen, or its
blocks as a table, newest first, each with a bar of its cost against the costliest block of the period. --compact fits
a 24-row terminal: a line for each window and for the refusals, their days as sparklines, then the table. No line
ever wraps: a line too long for the width ends in '…', and the table drops its bars, then the burn rates."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ..fmt import fmt_day, fmt_int, fmt_tokens, fmt_usd
from ..widgets import Bar, ColumnChart, Sparkline
from .projects import Column, fit_columns, layout_table

if TYPE_CHECKING:
    from datetime import date

    from ...metrics.limits import Block, LimitsView
    from ..theme import Theme

CAPTION = "cost = API-equivalent at list price"
LABEL = 15  # --compact: the labels before the numbers, 'Weekly window ' the longest
COMPACT_TEXT = 36  # --compact: the numbers, before the sparkline of the days
WINDOW_ROWS = 4  # each window's chart of the days
HITS_ROWS = 3
BLOCK_ROWS = 10  # the newest blocks the table shows
BAR_WIDTH = 8
NO_PERCENTAGES = "no percentage data in this period"
RECORD_HINT = "pipe your status line's JSON to ccstat record to keep them"


def render_limits(view: LimitsView, theme: Theme, *, width: int, compact: bool = False) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; for a period no source
    covers, a message that says so."""
    if view.empty:
        return Group(_line(f"Limits · {view.label}", "bold"), _line("No Claude Code data for this period."),
                     _line("ccstat reads $CLAUDE_CONFIG_DIR, else ~/.claude.", theme.muted),
                     _line("Try --period 90d or --period all.", theme.muted))
    title = _title(view, theme, width, compact)
    if compact:
        return Group(*title, _summary(view, theme, width), *_blocks(view, theme, width))
    return Group(*title, *_windows(view, theme), *_hits(view, theme), *_blocks(view, theme, width))


def _title(view: LimitsView, theme: Theme, width: int, compact: bool) -> list[Text]:
    """'Limits · <period>' in bold and what the dollars are: on the same line when it fits, else on the next one;
    when `compact` has no row to spare, the period is cut short to make room."""
    title = Text.assemble((f"Limits · {view.label}", "bold"), no_wrap=True, overflow="ellipsis")
    caption = f" · {CAPTION}"
    if title.cell_len + len(caption) > width:
        if not compact:
            return [title, _line(CAPTION, theme.muted)]
        title.truncate(max(1, width - len(caption)), overflow="ellipsis")
    title.append(caption, style=theme.muted)
    return [title]


def _windows(view: LimitsView, theme: Theme) -> list[RenderableType]:
    """Each window's line of numbers and the highest use of each day; without snapshots, a line that says so and how
    to keep them."""
    if not view.has_snapshots:
        return [_heading("Window use", NO_PERCENTAGES, theme), _line(RECORD_HINT, theme.muted)]
    parts: list[RenderableType] = []
    for name, daily, text in _window_parts(view):
        parts.append(_heading(name, text, theme))
        if any(used is not None for _, used in daily):
            parts.append(ColumnChart(daily, height=WINDOW_ROWS, theme=theme, value_fmt=_pct))
    return parts


def _hits(view: LimitsView, theme: Theme) -> list[RenderableType]:
    """The refusals' line of numbers and the refusals of the 5-hour and weekly windows on each day."""
    heading = _heading("Limit hits", _hits_text(view), theme)
    if not view.hits:
        return [heading]
    return [heading, ColumnChart(_hits_per_day(view), height=HITS_ROWS, theme=theme, value_fmt=fmt_int)]


def _blocks(view: LimitsView, theme: Theme, width: int) -> list[RenderableType]:
    """How many blocks the period has, then the newest BLOCK_ROWS of them, newest first: the start, tokens, cost and
    a bar of it against the costliest block, the burn rate, and which one is still open."""
    blocks = view.blocks
    if not blocks:
        return [_heading("5-hour blocks", "none in this period" if view.hits_by_day else "no data", theme)]
    shown = blocks[::-1][:BLOCK_ROWS]
    count = f"{fmt_int(len(blocks))} in this period"
    if len(shown) < len(blocks):
        count += f" · the newest {len(shown)}"
    return [_heading("5-hour blocks", count, theme),
            _block_table(shown, max(b.cost.usd for b in blocks), theme, width)]


def _block_table(blocks: Sequence[Block], top: float, theme: Theme, width: int) -> Table:
    columns = [
        Column.of("Start", [f"{fmt_day(b.start.date())} {b.start:%H:%M}" for b in blocks]),
        Column.of("Tokens", [fmt_tokens(b.tokens) for b in blocks], right=True),
        Column.of("Cost", [fmt_usd(b.cost.usd, partial=b.cost.partial) for b in blocks], right=True),
        Column("", [Bar(b.cost.usd, top, BAR_WIDTH, style=theme.accent) for b in blocks], BAR_WIDTH, drop=1),
        Column.of("$/hour", [fmt_usd(b.burn_usd_per_hour, partial=b.cost.partial) for b in blocks], right=True,
                  drop=2),
    ]
    if any(b.active for b in blocks):
        columns.append(Column.of("", ["active" if b.active else "" for b in blocks]))
    return layout_table(fit_columns(columns, width), width, theme)


def _summary(view: LimitsView, theme: Theme, width: int) -> Table:
    """--compact: a line for each window and one for the refusals, each with its days as a sparkline."""
    text = min(COMPACT_TEXT, max(1, width - LABEL - 1))
    chart = max(1, width - LABEL - text)  # every column has its width, so a row never takes more than `width`
    grid = Table.grid()
    grid.add_column(width=LABEL, no_wrap=True)
    grid.add_column(width=text, no_wrap=True, overflow="ellipsis")
    grid.add_column(width=chart, no_wrap=True)
    if view.has_snapshots:
        for name, daily, numbers in _window_parts(view):
            grid.add_row(name, Text(numbers, style=theme.muted), _sparkline(daily, theme))
    else:
        grid.add_row("Window use", Text(NO_PERCENTAGES, style=theme.muted), "")
    grid.add_row("Limit hits", Text(_hits_text(view), style=theme.muted),
                 _sparkline(_hits_per_day(view), theme) if view.hits else "")
    return grid


def _window_parts(view: LimitsView) -> list[tuple[str, list[tuple[date, float | None]], str]]:
    """(name, the highest use of each day, the numbers) of the 5-hour and the weekly window."""
    return [("5-hour window", view.daily_five_hour_max,
             _window_text(view.five_hour_peak, view.five_hour_peak_day, view.five_hour_full)),
            ("Weekly window", view.daily_seven_day_max,
             _window_text(view.seven_day_peak, view.seven_day_peak_day, view.seven_day_full))]


def _window_text(peak: float | None, day: date | None, full: int) -> str:
    """'peak 92% on Nov 28 · full 3 times'; 'no data' when no snapshot gave the window's use."""
    if peak is None or day is None:
        return "no data"
    times = "never full" if not full else "full once" if full == 1 else f"full {fmt_int(full)} times"
    return f"peak {_pct(peak)} on {fmt_day(day)} · {times}"


def _hits_text(view: LimitsView) -> str:
    """'9 refused · 5h 7 · weekly 2', with the refusals that name no window when there are any."""
    if not view.hits_by_day:
        return "no data"
    if not view.hits:
        return "none in this period"
    text = f"{fmt_int(view.hits)} refused · 5h {fmt_int(view.hits_five_hour)} · weekly {fmt_int(view.hits_seven_day)}"
    other = view.hits - view.hits_five_hour - view.hits_seven_day
    return f"{text} · other {fmt_int(other)}" if other else text


def _hits_per_day(view: LimitsView) -> list[tuple[date, float | None]]:
    """The refusals of both windows on each day of the period; None on a day the transcripts do not cover."""
    per_day = {day: float(five + seven) for day, five, seven in view.hits_by_day}
    return [(day, per_day.get(day)) for day, _ in view.daily_five_hour_max]


def _sparkline(points: Sequence[tuple[date, float | None]], theme: Theme) -> Sparkline:
    return Sparkline([value for _, value in points], style=theme.muted, last_style=theme.accent)


def _heading(name: str, note: str, theme: Theme) -> Text:
    """'<name> · <note>', the note muted, cut with '…' rather than wrapped."""
    return Text.assemble(name, (f" · {note}", theme.muted), no_wrap=True, overflow="ellipsis")


def _line(text: str, style: str = "") -> Text:
    return Text(text, style=style, no_wrap=True, overflow="ellipsis")


def _pct(value: float) -> str:
    """A window's use in whole percents, as the overview's limits line gives it: '92%'."""
    return f"{value:.0f}%"
