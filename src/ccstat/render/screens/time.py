"""The screen of `ccstat time`: tiles for the active days, the streak and the most active day, a calendar of the
period in the chosen metric, and the prompts by weekday and hour with the busiest hour and the shares of late and
weekend prompts. A period that no source covers gets a short message instead.

The three tiles share the width, up to the 110 columns a whole year's calendar takes; the calendar keeps its newest
weeks when the year does not fit. Days without data stay blank and hours without data are not drawn as zero."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ...metrics.timeview import LATE_HOUR
from ..fmt import DASH, fmt_day, fmt_duration, fmt_int, fmt_pct, fmt_tokens, fmt_usd
from ..widgets import ROW_LABEL, WEEKDAYS, CalendarHeatmap, PunchCard, Tile

if TYPE_CHECKING:
    from ...metrics.timeview import TimeView
    from ..theme import Theme

TILE_WIDTH = 36  # three tiles in a row span 110 columns, as the calendar of a whole year does
COST_CAPTION = "cost = API-equivalent at list price"
NAMES = {"prompts": "Prompts", "sessions": "Sessions", "cost": "Cost", "tokens": "Tokens", "hours": "Active time",
         "lines": "Lines changed"}
_UNITS = {"prompts": "prompt", "sessions": "session", "tokens": "token", "lines": "line"}


def render_time(tv: TimeView, theme: Theme, *, width: int) -> RenderableType:
    """The screen for a terminal `width` columns wide; for a period no source covers, a message that says so."""
    title = _title(tv, theme, width)
    if tv.empty:
        return Group(*title, Text("No Claude Code data for this period."),
                     Text("ccstat reads $CLAUDE_CONFIG_DIR, else ~/.claude.", style=theme.muted),
                     Text("Try another --year, or --period all.", style=theme.muted))
    return Group(*title, _tiles(tv, theme, width), Text(), _calendar(tv, theme), Text(), *_hours(tv, theme))


def _title(tv: TimeView, theme: Theme, width: int) -> list[Text]:
    """'Time · <period>' in bold, cut rather than wrapped, and for cost what the dollars are: on the same line when
    it fits, else on the next one."""
    title = Text.assemble((f"Time · {tv.label}", "bold"), no_wrap=True, overflow="ellipsis")
    if tv.metric != "cost":
        return [title]
    caption = f" · {COST_CAPTION}"
    if title.cell_len + len(caption) <= width:
        title.append(caption, style=theme.muted)
        return [title]
    return [title, Text(COST_CAPTION, style=theme.muted, no_wrap=True, overflow="ellipsis")]


def _tiles(tv: TimeView, theme: Theme, width: int) -> Table:
    size = min(TILE_WIDTH, (width - 2) // 3)
    top = tv.most_active_day
    if top is None:
        day, amount = DASH, "no data" if tv.total is None else _amount(tv.metric, 0.0)
    else:
        day, amount = f"{WEEKDAYS[top[0].weekday()]}, {fmt_day(top[0])}", _amount(tv.metric, top[1], tv.partial)
    tiles = (
        Tile("Active days", [Text.assemble((fmt_int(tv.active_days), "bold"), f" of {fmt_int(tv.days_with_data)}"),
                             Text("days with data", style=theme.muted)], width=size),
        Tile("Streak", [Text(_days(tv.current_streak), style="bold"),
                        Text(f"longest {_days(tv.longest_streak)}", style=theme.muted)], width=size),
        Tile("Most active day", [Text(day, style="bold"), Text(amount, style=theme.muted)], width=size),
    )
    row = Table.grid(padding=(0, 1, 0, 0))
    for _ in tiles:
        row.add_column(no_wrap=True)
    row.add_row(*tiles)
    return row


def _calendar(tv: TimeView, theme: Theme) -> CalendarHeatmap:
    total = "no data" if tv.total is None else f"{_number(tv.metric, tv.total, tv.partial)} in all"
    return CalendarHeatmap(tv.heatmap, start=min(tv.heatmap), end=max(tv.heatmap), theme=theme,
                           legend_fmt=lambda value: _number(tv.metric, value),
                           label=f"{NAMES[tv.metric]} per day · {total}")


def _hours(tv: TimeView, theme: Theme) -> list[RenderableType]:
    """The punch card with its title and a line of the hours; only a note when no transcript covers the period."""
    head = Text("Prompts by weekday and hour")
    indent = " " * ROW_LABEL
    if tv.punch_from is None:
        return [head, Text(f"{indent}no data: no transcript covers these days", style=theme.muted)]
    if tv.punch_from > min(tv.heatmap):  # the history before the transcripts has no hours
        head.append(f" · since {fmt_day(tv.punch_from)}")
    if tv.busiest_hour is None:
        summary = "no prompts on these days"
    else:
        summary = (f"busiest hour {tv.busiest_hour:02d}:00 · {fmt_pct(tv.late_share)} after {LATE_HOUR}:00 · "
                   f"{fmt_pct(tv.weekend_share)} on weekends")
    return [head, PunchCard(tv.punch, theme=theme), Text(indent + summary, style=theme.muted)]


def _number(metric: str, value: float, partial: bool = False) -> str:
    """A value of the metric as the legend shows it: '84', '$12.40', '6.6M', '1h30'."""
    if metric == "cost":
        return fmt_usd(value, partial=partial)
    if metric == "hours":
        return fmt_duration(value * 3600)
    return fmt_tokens(value) if metric in ("tokens", "lines") else fmt_int(value)


def _amount(metric: str, value: float, partial: bool = False) -> str:
    """A value of the metric with its unit: '84 prompts', '$12.40', '6.6M tokens', '1h30 active'."""
    number = _number(metric, value, partial)
    if metric == "cost":
        return number
    if metric == "hours":
        return f"{number} active"
    unit = _UNITS[metric]
    return f"{number} {unit}" if number == "1" else f"{number} {unit}s"


def _days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"
