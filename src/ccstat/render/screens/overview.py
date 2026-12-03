"""The overview screen, `ccstat`: a period on one screen.

From the top: the title (the period, the filters and what the dollars are); six tiles, three in a row from 92
columns and two below; the cost of each day, under the cost per active day; a calendar of the year's activity; the
top projects; the models and the kinds of token the money went to; then, when there are any, fast mode, the limits
and the verdict: a mark for each dimension, and under it the results to act on first.

Nothing wraps. A title too long for one line goes on at a ' · '; a tile drops its trend's 'vs prev', then the
trend, before its value is cut; the cost chart and the calendar keep the newest days and weeks that fit, and their
headings speak of those; the projects table drops columns by priority; a row of shares drops its bars, then goes on
to a second line; so does the verdict, and a result under it gives way. Below THREE_TILES columns, where the tiles
take a row more, the fast mode and limits lines take the place of results too. --compact fits a 24-row terminal: a
tile becomes one line, the calendar goes, and the optional parts after the tiles are left out, the least useful
first, until a row is left for the shell prompt."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.constrain import Constrain
from rich.measure import Measurement
from rich.segment import Segment
from rich.table import Table
from rich.text import Text

from ...metrics.checks import DIMENSIONS
from ...metrics.overview import CAPTION, TREND_KEYS
from ..fmt import DASH, fmt_count, fmt_day, fmt_delta, fmt_int, fmt_metric, fmt_pct, fmt_usd
from ..table import Column, fit_columns, layout_table, lines_columns
from ..theme import STATUS
from ..widgets import BADGES, ROW_LABEL, SQUARE, ZERO, Badge, Bar, CalendarHeatmap, ColumnChart, Sparkline, Tile

if TYPE_CHECKING:
    from pathlib import Path

    from ...metrics.aggregate import Money
    from ...metrics.checks import Verdict
    from ...metrics.limits import LimitsSummary
    from ...metrics.overview import Kpi, ModelShare, Overview
    from ...metrics.projects import ProjectRow
    from ..theme import Theme

MAX_WIDTH = 120  # a wider terminal gets the layout of 120 columns
LABEL = 12  # the labels in front of the one-line rows: 'Models', 'Spend by', 'Fast mode', 'Limits', 'Verdict'
TILE_WIDTH = 36  # three tiles span 110 columns, as a whole year's calendar does
THREE_TILES = 92  # the width from which three tiles stand in a row; two below it
STRIPS = ("active_days",)  # the tiles whose days are drawn as a strip of active days rather than a sparkline
CHART_ROWS = 4  # the cost of each day; one row less with --compact
COMPACT_ROWS = 23  # a 24-row terminal, less the row of the shell prompt
COMPACT_TEXT = 30  # a tile's texts in --compact, before its chart
COMPACT_PROJECTS = 3
VERDICT_LINES = 4  # the verdict and its results: three, or two when the verdict takes two lines (--compact: one);
# below THREE_TILES columns the lines of fast mode and the limits count among them
BAR_WIDTH = 8  # the projects' share bars, as `ccstat projects` draws them
TREND_WEEKS = 12
HOT_CONTEXT = 0.8  # a project whose p90 peak context reaches this share of the window gets a '!'
MIN_BARS = 12  # the cells a row of shares needs for its bars; with fewer, the shares stand alone
GAP = "   "  # between the parts of a row of shares
BADGE_WIDTH = 7  # '▲ WATCH'
FINDING_WIDTH = 36  # at most, for what a check found
MIN_ADVICE = 12  # a result's advice is left out when fewer cells are left for it
TOKEN_SLOTS = {"input": 0, "output": 1, "cache write": 2, "cache read": 3}  # each kind's categorical colour
PER_DAY = {"prompts": "prompts per day", "sessions": "sessions per day", "cost": "cost per day",
           "tokens": "tokens per day", "hours": "active hours per day", "lines": "lines changed per day"}


def render_overview(ov: Overview, theme: Theme, *, width: int, compact: bool = False,
                    config_dir: Path | str | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide (a wider one gets the layout of MAX_WIDTH); with `compact`,
    for 24 rows. An empty overview says that no data was found in `config_dir` and what to do."""
    if ov.empty:
        return _empty(config_dir, theme)
    width = min(width, MAX_WIDTH)
    days = len(ov.daily_cost)
    if compact:
        return _Fitted([  # (rank, part), in the order of the screen; the higher the rank, the more useful the part
            (None, _title(ov.title, theme, width)),
            (None, _tile_lines(ov.kpis, theme, width)),
            (3, _cost_chart(ov.daily_cost, ov.cost_per_active_day, theme, width, CHART_ROWS - 1)),
            (7, _projects(ov.top_projects[:COMPACT_PROJECTS], theme, width)),
            (4, _models(ov.models, theme, width)),
            (2, _spend(ov.spend_mix, theme, width)),
            (1, _fast(ov.fast, theme, width)),
            (6, _limits(ov.limits, days, theme, width)),
            (5, [*_verdict(ov.verdict, theme, width), *_results(ov.verdict, width, rows=1)]),
        ], COMPACT_ROWS)
    fast = _fast(ov.fast, theme, width)
    limits = _limits(ov.limits, days, theme, width)
    verdict = _verdict(ov.verdict, theme, width)
    results = VERDICT_LINES - len(verdict) - (len(fast) + len(limits) if width < THREE_TILES else 0)
    return Group(*_title(ov.title, theme, width), *_tiles(ov.kpis, theme, width),
                 *_cost_chart(ov.daily_cost, ov.cost_per_active_day, theme, width, CHART_ROWS),
                 _calendar(ov, theme, width), *_projects(ov.top_projects, theme, width),
                 *_models(ov.models, theme, width), *_spend(ov.spend_mix, theme, width), *fast, *limits, *verdict,
                 *_results(ov.verdict, width, rows=max(0, results)))


class _Fitted:
    """Parts drawn one under the other in at most `rows` lines, in their order: those of rank None always, then the
    others from the highest rank down, each one when it still fits."""

    def __init__(self, parts: Sequence[tuple[int | None, Sequence[RenderableType]]], rows: int) -> None:
        self.parts = parts
        self.rows = rows

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        drawn = [(rank, [line for renderable in part for line in console.render_lines(renderable, options, pad=False)])
                 for rank, part in self.parts]
        left = self.rows - sum(len(lines) for rank, lines in drawn if rank is None)
        kept = {n for n, (rank, _) in enumerate(drawn) if rank is None}
        for _, n in sorted(((rank, n) for n, (rank, _) in enumerate(drawn) if rank is not None), reverse=True):
            if len(drawn[n][1]) <= left:
                kept.add(n)
                left -= len(drawn[n][1])
        for n, (_, lines) in enumerate(drawn):
            if n in kept:
                for line in lines:
                    yield from line
                    yield Segment.line()


class _DayStrip:
    """A cell per day: ■ for a day with prompts, · for a day without, blank for a day without data. When not all the
    days fit, the newest are kept."""

    def __init__(self, values: Sequence[float | None], theme: Theme) -> None:
        self.values = list(values)
        self.theme = theme

    def _shown(self, width: int) -> list[float | None]:
        return self.values[len(self.values) - max(0, min(len(self.values), width)):]

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        size = len(self._shown(options.max_width))
        return Measurement(size, size)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        theme = self.theme
        yield Text.assemble(*(" " if value is None else (SQUARE, theme.accent) if value > 0 else (ZERO, theme.muted)
                              for value in self._shown(options.max_width)), no_wrap=True, overflow="crop")


def _title(title: str, theme: Theme, width: int) -> list[Text]:
    """The title in bold, with the cost caption muted, going on to another line at a ' · ' when it does not fit."""
    lines: list[Text] = []
    for part in title.split(" · "):
        style = theme.muted if part == CAPTION else "bold"
        if lines and lines[-1].cell_len + 3 + cell_len(part) <= width:
            lines[-1].append(f" · {part}", style=style)
        else:
            lines.append(Text(no_wrap=True, overflow="ellipsis"))
            lines[-1].append(part, style=style)
    return lines


def _tiles(kpis: Sequence[Kpi], theme: Theme, width: int) -> list[Table]:
    """The tiles, three in a row from THREE_TILES columns and two below, at most TILE_WIDTH wide."""
    per_row = 3 if width >= THREE_TILES else 2
    size = min(TILE_WIDTH, (width - per_row + 1) // per_row)
    rows = []
    for start in range(0, len(kpis), per_row):
        row = Table.grid(padding=(0, 1, 0, 0))
        tiles = [Tile(kpi.title, [_head(kpi, theme, size - 4), _second(kpi, theme)], width=size)
                 for kpi in kpis[start:start + per_row]]
        for _ in tiles:
            row.add_column(no_wrap=True)
        row.add_row(*tiles)
        rows.append(row)
    return rows


def _tile_lines(kpis: Sequence[Kpi], theme: Theme, width: int) -> list[RenderableType]:
    """--compact: a line per tile, its title and then its texts and the chart of its days (the newest days that
    fit), or its two facts."""
    text = min(COMPACT_TEXT, max(1, width - LABEL - 1))
    chart = max(1, width - LABEL - text)  # every column has its width, so the row never takes more than `width`
    lines: list[RenderableType] = []
    for kpi in kpis:
        if kpi.spark:
            row = Table.grid()
            row.add_column(width=LABEL, no_wrap=True)
            row.add_column(width=text, no_wrap=True)
            row.add_column(width=chart, no_wrap=True)
            row.add_row(Text(kpi.title), _head(kpi, theme, text - 1), _second(kpi, theme))
            lines.append(row)
            continue
        line = Text(kpi.title.ljust(LABEL), no_wrap=True, overflow="ellipsis")
        line.append(kpi.value, style="bold")
        if kpi.line2:
            line.append(f" · {kpi.line2}", style=theme.muted)
        lines.append(line)
    return lines


def _head(kpi: Kpi, theme: Theme, width: int) -> Text:
    """A tile's value in bold and, right-aligned when it fits in `width`, its trend ('▲ 18% vs prev', else
    '▲ 18%') or, on a tile whose second line is a chart, its second fact. A tile without data has no trend."""
    if kpi.key in TREND_KEYS and kpi.value != DASH:
        trend = fmt_delta(kpi.delta)
        notes = [f"{trend} vs prev", trend]
    else:
        notes = [kpi.line2] if kpi.spark and kpi.line2 else []
    line = Text(no_wrap=True, overflow="ellipsis")
    line.append(kpi.value, style="bold")
    for note in notes:
        room = width - line.cell_len - cell_len(note)
        if room >= 1:
            line.append(" " * room)
            line.append(note, style=theme.muted)
            break
    return line


def _second(kpi: Kpi, theme: Theme) -> RenderableType:
    """A tile's second line: the chart of its days, or its second fact."""
    if not kpi.spark:
        return Text(kpi.line2, style=theme.muted, no_wrap=True, overflow="ellipsis")
    if kpi.key in STRIPS:
        return _DayStrip(kpi.spark, theme)
    return Sparkline(kpi.spark, style=theme.muted, last_style=theme.accent)


def _cost_chart(daily: Sequence[tuple[date, float | None]], per_day: Money | None, theme: Theme, width: int,
                rows: int) -> list[RenderableType]:
    """'Cost per day · $3.56 per active day · peak $14.80 on Dec 2', then a column per day, the scale cut at the
    95th percentile. The chart keeps the newest days that fit in `width`, also in a wider terminal, and the peak is
    the highest of those. A note that does not fit on the line is left out, the peak first: the chart marks a peak
    above its scale itself."""
    if all(usd is None for _, usd in daily):
        return [Text.assemble("Cost per day", (" · no data", theme.muted), no_wrap=True, overflow="ellipsis")]
    chart = ColumnChart(daily, height=rows, theme=theme, value_fmt=lambda usd: fmt_metric("cost", usd, whole=True))
    drawn = daily[len(daily) - min(len(daily), max(0, width - chart.label_width - 2)):]  # as ColumnChart keeps them
    notes = [] if per_day is None else [f"{fmt_usd(per_day.usd, partial=per_day.partial)} per active day"]
    known = [(day, usd) for day, usd in drawn if usd is not None]
    if known:
        day, peak = max(known, key=lambda item: item[1])  # the first day of the peak
        notes.append(f"peak {fmt_usd(peak)} on {fmt_day(day)}" if peak > 0 else "nothing spent")
    line = Text("Cost per day", no_wrap=True, overflow="ellipsis")
    for note in notes:
        if line.cell_len + 3 + cell_len(note) > width:
            break
        line.append(f" · {note}", style=theme.muted)
    return [line, Constrain(chart, width)]


def _calendar(ov: Overview, theme: Theme, width: int) -> CalendarHeatmap:
    """The year's calendar, its legend in the format of `ccstat time`'s for the same metric, and its label naming
    the days it draws in `width` columns."""
    first, last = _drawn_from(ov.heatmap_start, ov.heatmap_end, width), ov.heatmap_end
    days = f"{fmt_day(first)} – {fmt_day(last)}, {last.year}" if first.year == last.year else (
        f"{fmt_day(first)}, {first.year} – {fmt_day(last)}, {last.year}")
    return CalendarHeatmap(ov.heatmap, start=ov.heatmap_start, end=last, theme=theme,
                           legend_fmt=lambda value: fmt_metric(ov.heatmap_metric, value),
                           label=f"Activity · {PER_DAY[ov.heatmap_metric]} · {days}")


def _drawn_from(start: date, end: date, width: int) -> date:
    """The first day that a calendar of start..end draws in `width` columns. CalendarHeatmap keeps the newest
    weeks that fit, a week in two cells after the row labels, from the Monday of `start`'s week."""
    monday = start - timedelta(days=start.weekday())
    weeks = (end - monday).days // 7 + 1
    shown = min(weeks, max(1, (width - ROW_LABEL + 1) // 2))
    return max(start, monday + timedelta(weeks=weeks - shown))


def _projects(rows: Sequence[ProjectRow], theme: Theme, width: int) -> list[RenderableType]:
    """The top projects as `ccstat projects` draws them, without the cost per session. When the width is short,
    columns go in this order: files, the context, the lines, the share bar and the sessions."""
    if not rows:
        return [Text.assemble("Top projects", (" · no activity in this period", theme.muted))]
    columns = [
        Column.of("Top projects", [row.label for row in rows], narrowest=12),
        Column.of("Cost", [fmt_usd(row.cost.usd, partial=row.cost.partial) for row in rows], right=True),
        Column.of("Share", [fmt_pct(row.share) for row in rows], right=True),
        Column("", [Bar(row.share, 1.0, BAR_WIDTH, style=theme.accent) for row in rows], BAR_WIDTH, drop=4),
        Column.of("Sessions", [fmt_int(row.sessions) for row in rows], right=True, drop=5),
        Column.of("Ctx p90", [_context(row.ctx_p90, theme) for row in rows], right=True, drop=2),
        *lines_columns([row.lines_added for row in rows], [row.lines_removed for row in rows], theme, drop=3),
        Column.of("Files", [fmt_int(row.files) for row in rows], right=True, drop=1),
        Column("12 weeks", [Sparkline(row.weekly, width=TREND_WEEKS, style=theme.muted, last_style=theme.accent)
                            for row in rows], TREND_WEEKS),
    ]
    return [layout_table(fit_columns(columns, width), width, theme)]


def _context(p90: float | None, theme: Theme) -> Text:
    """'71%  ', or '88% !' from HOT_CONTEXT up, so the percentages line up."""
    if p90 is not None and p90 >= HOT_CONTEXT:
        return Text.assemble(fmt_pct(p90), " ", ("!", theme.watch))
    return Text(f"{fmt_pct(p90)}  ")


def _models(models: Sequence[ModelShare], theme: Theme, width: int) -> list[RenderableType]:
    """The models' shares of the cost, each bar in the colour of the model's family in the price table."""
    other = theme.family["other"]
    return _shares("Models", [(m.model, m.share, theme.family.get(m.family, other)) for m in models], width)


def _spend(mix: Sequence[tuple[str, float]], theme: Theme, width: int) -> list[RenderableType]:
    return _shares("Spend by", [(kind, share, theme.categorical[TOKEN_SLOTS[kind]]) for kind, share in mix], width)


def _shares(label: str, parts: Sequence[tuple[str, float, str]], width: int) -> list[RenderableType]:
    """A whole split into named parts: 'Models      opus-5-5 ██████████ 61%   fable-5-2 ███ 20%', each bar's length
    its share of the cells that the texts leave. With fewer than MIN_BARS cells for the bars, the shares stand alone
    ('opus-5-5 61% · fable-5-2 20%') and go on to another line when they do not fit. A part of no share is left
    out."""
    shown = [(name, share, color, _share(share)) for name, share, color in parts if share > 0]
    if not shown:
        return []
    texts = sum(cell_len(name) + cell_len(share) + 2 for name, _, _, share in shown) + len(GAP) * (len(shown) - 1)
    cells = width - LABEL - texts - len(shown)  # a bar rounds up by less than a cell
    if cells < MIN_BARS:
        return _wrapped(label, [Text(f"{name} {share}") for name, _, _, share in shown], width)
    row: list[RenderableType] = [Text(label.ljust(LABEL))]
    for n, (name, share, color, text) in enumerate(shown):
        length = share * cells
        size = math.ceil(length)
        row += [Text(f"{GAP if n else ''}{name} "), Bar(length, size, size, style=color), Text(f" {text}")]
    grid = Table.grid()
    for _ in row:
        grid.add_column(no_wrap=True)
    grid.add_row(*row)
    return [grid]


def _wrapped(label: str, items: Sequence[Text], width: int) -> list[Text]:
    """`label` in a column of LABEL cells, then the items joined by ' · ', going on to lines indented as far when
    the next item does not fit; an item wider than a line is cut with '…'."""
    lines = [Text(label.ljust(LABEL), no_wrap=True, overflow="ellipsis")]
    for item in items:
        line = lines[-1]
        if line.cell_len > LABEL and line.cell_len + 3 + item.cell_len > width:
            line = Text(" " * LABEL, no_wrap=True, overflow="ellipsis")
            lines.append(line)
        elif line.cell_len > LABEL:
            line.append(" · ")
        line.append_text(item)
    return lines


def _fast(fast: Money | None, theme: Theme, width: int) -> list[Text]:
    """One line: what fast mode cost and, when it fits, that a subscription bills it apart from the plan; nothing
    when it was not used."""
    if fast is None:
        return []
    line = Text.assemble("Fast mode".ljust(LABEL), (fmt_usd(fast.usd, partial=fast.partial), "bold"), " of the cost",
                         no_wrap=True, overflow="ellipsis")
    note = " · billed separately on a subscription"
    if line.cell_len + cell_len(note) <= width:
        line.append(note, style=theme.muted)
    return [line]


def _limits(limits: LimitsSummary | None, days: int, theme: Theme, width: int) -> list[Text]:
    """The peaks of the 5-hour and weekly windows and the requests refused for a full window, when the status line
    recorded the windows or a request was refused; nothing otherwise."""
    if limits is None or not (limits.has_snapshots or limits.hits):
        return []
    parts = []
    if limits.five_hour_peak is not None:
        day = "" if limits.five_hour_peak_day is None else f" ({fmt_day(limits.five_hour_peak_day)})"
        parts.append(f"5h peak {limits.five_hour_peak:.0f}%{day}")
    if limits.seven_day_peak is not None:
        parts.append(f"weekly peak {limits.seven_day_peak:.0f}%")
    parts.append(f"{fmt_count(limits.hits, 'limit hit')} in {fmt_count(days, 'day')}")
    lines = _wrapped("Limits", [Text(part) for part in parts], width)
    return [*lines[:-1], _pointer(lines[-1], "see ccstat limits", theme, width)]


def _verdict(verdict: Verdict | None, theme: Theme, width: int) -> list[Text]:
    """'Verdict     limits ✗ · quality ▲ · autonomy ✓ · spend ▲': each dimension's status and nothing else, so no
    figure beside a mark reads as its reason (the cost per active day heads the cost chart); nothing without a
    verdict."""
    if verdict is None:
        return []
    marks = []
    for dimension in (d for d in DIMENSIONS if d in verdict.dims):
        status = verdict.dims[dimension]
        marks.append(Text.assemble(f"{dimension} ", (BADGES[status][0], STATUS[status])))
    return _wrapped("Verdict", marks, width)


def _results(verdict: Verdict | None, width: int, *, rows: int) -> list[Table]:
    """The verdict's first `rows` results to act on, a row each: the badge, the dimension, what was found and, when
    there is room, what to do."""
    results = [] if verdict is None else verdict.top[:rows]
    if not results:
        return []
    findings = [f"{result.title}: {result.value_text}" for result in results]
    dimension = max(cell_len(result.dimension) for result in results)
    finding = min(FINDING_WIDTH, max(cell_len(text) for text in findings))
    advice = width - BADGE_WIDTH - dimension - finding - 3 * 2
    table = Table.grid(padding=(0, 2, 0, 0))
    table.add_column(width=BADGE_WIDTH, no_wrap=True)
    table.add_column(width=dimension, no_wrap=True)
    table.add_column(width=finding, no_wrap=True, overflow="ellipsis")
    if advice >= MIN_ADVICE:
        table.add_column(width=advice, no_wrap=True, overflow="ellipsis")
    for result, text in zip(results, findings, strict=True):
        cells: list[RenderableType] = [Badge(result.status), Text(result.dimension), Text(text)]
        if advice >= MIN_ADVICE:
            cells.append(Text(result.advice))
        table.add_row(*cells)
    return [table]


def _empty(config_dir: Path | str | None, theme: Theme) -> RenderableType:
    """Where ccstat looked for data and what to do about finding none."""
    where = "" if config_dir is None else f" in {config_dir}"
    return Group(
        Text(f"No Claude Code data found{where}.", style="bold"),
        Text("ccstat reads the transcripts that Claude Code keeps there under projects/: work with Claude Code for "
             "a while, then run ccstat again."),
        Text("If Claude Code keeps its data in another folder, point CLAUDE_CONFIG_DIR at it, as in "
             "CLAUDE_CONFIG_DIR=~/work/.claude ccstat", style=theme.muted),
    )


def _pointer(line: Text, pointer: str, theme: Theme, width: int) -> Text:
    """`line` with `pointer` (another command) right-aligned in `width`, when it fits."""
    room = width - line.cell_len - cell_len(pointer)
    if room >= 3:
        line.append(" " * room)
        line.append(pointer, style=theme.muted)
    return line


def _share(share: float) -> str:
    text = fmt_pct(share)
    return "<1%" if text == "0%" else text
