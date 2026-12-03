"""The screen of `ccs stat time`: tiles for the active days, the streak, the most active day and the time Claude
worked beside your active time, a calendar of the period in the chosen metric, and the prompts by weekday and hour
with the busiest hour and the shares of late and weekend prompts. A period that no source covers gets a short message
instead.

The four tiles stand in a row from FOUR_TILES columns, within the 110 columns a whole year's calendar takes, and in
two rows of two below; the calendar keeps its newest weeks when the year does not fit, and its label then says how
many it draws. Days without data stay blank and hours without data are not drawn as zero.

--compact fits a 24-row terminal: the tiles become three lines, the streak on the line of the active days, the blank
rows between the parts go, and the cost caption stays on the title line, which then cuts the period short when it
has to. No line ever wraps."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ...metrics.timeview import LATE_HOUR
from ..fmt import DASH, fmt_count, fmt_day, fmt_duration, fmt_int, fmt_metric, fmt_pct
from ..widgets import ROW_LABEL, WEEKDAYS, CalendarHeatmap, PunchCard, Tile

if TYPE_CHECKING:
    from ...metrics.timeview import TimeView
    from ..theme import Theme

TILE_WIDTH = 26  # four tiles in a row span 107 columns, within the 110 of a whole year's calendar
FOUR_TILES = 92  # the width from which the four tiles stand in a row; two rows of two below it
PAIR_WIDTH = 36  # a tile in a row of two
COST_CAPTION = "cost = API-equivalent at list price"
NAMES = {"prompts": "Prompts", "sessions": "Sessions", "cost": "Cost", "tokens": "Tokens", "hours": "Active time",
         "lines": "Lines changed"}
_UNITS = {"prompts": "prompt", "sessions": "session", "tokens": "token", "lines": "line"}


def render_time(tv: TimeView, theme: Theme, *, width: int, compact: bool = False) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; for a period no source
    covers, a message that says so."""
    title = _title(tv, theme, width, compact)
    if tv.empty:
        return Group(*title, Text("No Claude Code data for this period."),
                     Text("ccs stat reads $CLAUDE_CONFIG_DIR, else ~/.claude.", style=theme.muted),
                     Text("Try another --year, or --period all.", style=theme.muted))
    if compact:  # 1 + 3 + 10 + 10 rows
        return Group(*title, _stat_lines(tv, theme), _calendar(tv, theme, width), *_hours(tv, theme))
    return Group(*title, *_tiles(tv, theme, width), Text(), _calendar(tv, theme, width), Text(), *_hours(tv, theme))


def _title(tv: TimeView, theme: Theme, width: int, compact: bool) -> list[Text]:
    """'Time · <period>' in bold, cut rather than wrapped, and for cost what the dollars are: on the same line when
    it fits, else on the next one; when `compact` has no row to spare, the period is cut short to make room."""
    title = Text.assemble((f"Time · {tv.label}", "bold"), no_wrap=True, overflow="ellipsis")
    if tv.metric != "cost":
        return [title]
    caption = f" · {COST_CAPTION}"
    if title.cell_len + len(caption) > width:
        if not compact:
            return [title, Text(COST_CAPTION, style=theme.muted, no_wrap=True, overflow="ellipsis")]
        title.truncate(max(1, width - len(caption)), overflow="ellipsis")
    title.append(caption, style=theme.muted)
    return [title]


def _stats(tv: TimeView, theme: Theme) -> list[tuple[str, Text, Text]]:
    """The title, the value in bold and a muted note of the active days, the streak, the most active day and the time
    Claude worked, whose note is your active time."""
    top = tv.most_active_day
    if top is None:
        day, amount = DASH, "no data" if tv.total is None else _amount(tv.metric, 0.0)
    else:
        day, amount = f"{WEEKDAYS[top[0].weekday()]}, {fmt_day(top[0])}", _amount(tv.metric, top[1], tv.partial)
    claude = DASH if tv.claude_time is None else fmt_duration(tv.claude_time)
    yours = "no data" if tv.active_time is None else f"you {fmt_duration(tv.active_time)} active"
    return [
        ("Active days", Text.assemble((fmt_int(tv.active_days), "bold"), f" of {fmt_int(tv.days_with_data)}"),
         Text("days with data", style=theme.muted)),
        ("Streak", Text(fmt_count(tv.current_streak, "day"), style="bold"),
         Text(f"longest {fmt_count(tv.longest_streak, 'day')}", style=theme.muted)),
        ("Most active day", Text(day, style="bold"), Text(amount, style=theme.muted)),
        ("Claude time", Text(claude, style="bold"), Text(yours, style=theme.muted)),
    ]


def _tiles(tv: TimeView, theme: Theme, width: int) -> list[Table]:
    """The stats as tiles that share the width: four in a row from FOUR_TILES columns, two rows of two below."""
    per_row = 4 if width >= FOUR_TILES else 2
    size = min(TILE_WIDTH if per_row == 4 else PAIR_WIDTH, (width - per_row + 1) // per_row)
    stats = _stats(tv, theme)
    rows = []
    for start in range(0, len(stats), per_row):
        row = Table.grid(padding=(0, 1, 0, 0))
        tiles = [Tile(title, [value, note], width=size) for title, value, note in stats[start:start + per_row]]
        for _ in tiles:
            row.add_column(no_wrap=True)
        row.add_row(*tiles)
        rows.append(row)
    return rows


def _stat_lines(tv: TimeView, theme: Theme) -> Table:
    """The stats for --compact, a line each, the title, the value and the note in columns; the streak and the longest
    one take the note of the active days, so the four fit in three lines."""
    (title, value, _), _, *others = _stats(tv, theme)
    streak = Text(f"streak {fmt_count(tv.current_streak, 'day')}, longest {fmt_count(tv.longest_streak, 'day')}",
                  style=theme.muted)
    grid = Table.grid(padding=(0, 2, 0, 0))
    for _ in range(3):
        grid.add_column(no_wrap=True, overflow="ellipsis")
    for name, amount, note in [(title, value, streak), *others]:
        grid.add_row(name, amount, note)
    return grid


def _calendar(tv: TimeView, theme: Theme, width: int) -> CalendarHeatmap:
    """The period's calendar under '<metric> per day · <the period's total>', which goes on with 'the newest N weeks'
    when the period has more weeks than `width` columns hold: the calendar draws those alone."""
    total = "no data" if tv.total is None else f"{fmt_metric(tv.metric, tv.total, partial=tv.partial)} in all"
    calendar = CalendarHeatmap(tv.heatmap, start=min(tv.heatmap), end=max(tv.heatmap), theme=theme,
                               legend_fmt=lambda value: fmt_metric(tv.metric, value),
                               label=f"{NAMES[tv.metric]} per day · {total}")
    if calendar.kept(width) < calendar.weeks:
        calendar.label += f" · the newest {fmt_count(calendar.kept(width), 'week')}"
    return calendar


def _hours(tv: TimeView, theme: Theme) -> list[RenderableType]:
    """The punch card with its title and a line of the hours; only a note when no transcript covers the period."""
    head = _line("Prompts by weekday and hour")
    indent = " " * ROW_LABEL
    if tv.punch_from is None:
        return [head, _line(f"{indent}no data: no transcript covers these days", style=theme.muted)]
    if tv.punch_from > min(tv.heatmap):  # the history before the transcripts has no hours
        head.append(f" · since {fmt_day(tv.punch_from)}")
    if tv.busiest_hour is None:
        summary = "no prompts on these days"
    else:
        summary = (f"busiest hour {tv.busiest_hour:02d}:00 · {fmt_pct(tv.late_share)} after {LATE_HOUR}:00 · "
                   f"{fmt_pct(tv.weekend_share)} on weekends")
    return [head, PunchCard(tv.punch, theme=theme), _line(indent + summary, style=theme.muted)]


def _line(text: str, style: str = "") -> Text:
    """A line of the screen that is cut with '…' rather than wrapped: at 60 columns the hours' summary can be 61
    wide, and a wrapped row would push the screen past 24 rows."""
    return Text(text, style=style, no_wrap=True, overflow="ellipsis")


def _amount(metric: str, value: float, partial: bool = False) -> str:
    """A value of the metric with its unit: '84 prompts', '$12.40', '6.6M tokens', '1h30 active'."""
    number = fmt_metric(metric, value, partial=partial)
    if metric == "cost":
        return number
    if metric == "hours":
        return f"{number} active"
    unit = _UNITS[metric]
    return f"{number} {unit}" if number == "1" else f"{number} {unit}s"
