"""Rich renderables for the charts: Sparkline, Bar, ColumnChart, CalendarHeatmap, PunchCard, SegmentedBar,
Badge and Tile.

- Block characters only: no braille, no emoji.
- Never wrap. Each widget fits the width it is given; when that is too narrow, it keeps the newest data.
- No data is never drawn as zero: a blank cell is no data, '·' (or '▁' in columns) is zero.
- Colour sits on the marks only. Labels and legends keep text colours, so the output reads the same without
  colour.
- The heat levels are the one thing colour would have to tell apart: in 16 colours the heat ramp's blues fall on one
  or two of the terminal's colours, and without colour there is no ramp at all, so there the heat levels are drawn by
  how much of the cell they fill, · ░ ▒ ▓ █, in the accent colour when there is one.
- Values are printed beside the marks (legends, axis labels, the peak), since a terminal has no tooltips."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import date, timedelta

from rich.cells import cell_len
from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.measure import Measurement
from rich.segment import Segment
from rich.text import Text

from .fmt import MONTHS, fmt_day, fmt_pct
from .theme import STATUS, Theme

UP = "▁▂▃▄▅▆▇█"  # 1 to 8 eighths of a cell, filled from the bottom
RIGHT = "▏▎▍▌▋▊▉█"  # 1 to 8 eighths of a cell, filled from the left
SQUARE = "■"
ZERO = "·"
DENSITY = "·░▒▓█"  # the heat levels in 16 colours or none, from zero to the top level, by how much of a cell they fill
SIXTEEN_COLORS = ("standard", "windows")  # rich's names for a terminal of the 16 standard colours
MARK = "▲"
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
ROW_LABEL = 5  # "Mon  " in front of the calendar and punch card rows
NICE = (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10)  # axis tops, times a power of ten
BADGES = {"good": ("✓", "GOOD"), "watch": ("▲", "WATCH"), "fix": ("✗", "FIX"), "na": ("·", "N/A")}


def _line(*parts: str | tuple[str, str] | Text) -> Text:
    """One line of output that is cropped, never wrapped, at the width it is drawn in."""
    return Text.assemble(*parts, no_wrap=True, overflow="crop", end="\n")


def _half_up(x: float) -> int:
    return math.floor(x + 0.5)


def _finite(value: float | None) -> float | None:
    """A value that is not a number (NaN, infinity) is no data."""
    return value if value is not None and math.isfinite(value) else None


def _share(value: float, whole: float) -> float:
    """value / whole, kept between 0 and 1; 0 when the whole is not positive."""
    share = value / whole if whole > 0 else 0.0
    return min(max(share, 0.0), 1.0) if math.isfinite(share) else 0.0


def _percentile(values: Sequence[float], p: float) -> float:
    """The p-th percentile, interpolating between the closest ranks (numpy's default); values must not be empty."""
    ordered = sorted(values)
    pos = (len(ordered) - 1) * p / 100
    low = math.floor(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _nice_ceil(x: float) -> float:
    """The smallest of 1, 1.5, 2, 2.5, 3, 4, 5, 6, 8 times a power of ten that is at least x, so the axis reads
    in round numbers and its half too."""
    base = 10.0 ** math.floor(math.log10(x))
    return next(m * base for m in NICE if m * base >= x * (1 - 1e-9))


class _Levels:
    """Four heat levels split at the quartiles of the values above zero, as GitHub does: costs and counts are
    heavy-tailed, so equal steps would put most days in the lowest level. Level 0 is zero."""

    def __init__(self, values: Iterable[float | None]) -> None:
        self.active = sorted(v for v in map(_finite, values) if v is not None and v > 0)
        self.cuts = [_percentile(self.active, p) for p in (25, 50, 75)] if self.active else []

    def level(self, value: float) -> int:
        if not value > 0:
            return 0
        return 1 + sum(value > cut for cut in self.cuts)

    def legend(self, fmt: Callable[[float], str]) -> list[tuple[int, str]]:
        """(level, text) for each level that has values: '≤2', '≤4', '≤6', '>6'. The bounds are the largest value
        in each level, so they are exact even when a quartile falls between two values."""
        largest = {self.level(v): v for v in self.active}  # ascending, so the last one per level wins
        entries = []
        below = 0.0
        for level in sorted(largest):
            entries.append((level, f">{fmt(below)}" if level == 4 else f"≤{fmt(largest[level])}"))
            below = largest[level]
        return entries


def _dense(console: Console) -> bool:
    """Whether the heat levels are drawn by density: in 16 colours, where the ramp cannot show them, and without
    colour (a pipe, NO_COLOR, --color never, a dumb terminal), where it is not drawn at all."""
    return console.no_color or console.color_system in (None, *SIXTEEN_COLORS)


def _heat_mark(level: int, theme: Theme, *, dense: bool) -> tuple[str, str]:
    """The mark of a heat level above zero: ■ in the ramp's colour, or in 16 colours or none its density in the
    accent."""
    return (DENSITY[level], theme.accent) if dense else (SQUARE, theme.heat[level])


def _heat_cell(levels: _Levels, value: float | None, theme: Theme, *, dense: bool) -> str | tuple[str, str]:
    value = _finite(value)
    if value is None:
        return " "
    level = levels.level(value)
    return (ZERO, theme.muted) if level == 0 else _heat_mark(level, theme, dense=dense)


class Sparkline:
    """One cell per value, ▁ to █ from zero up to the largest value shown. None is a blank cell and zero is ▁;
    anything above zero is at least ▂, so a quiet day never looks like an idle one. When the values do not fit,
    or there are more than `width`, the newest are kept. `last_style` marks the latest value."""

    def __init__(self, values: Sequence[float | None], *, width: int | None = None, style: str,
                 last_style: str | None = None) -> None:
        self.values = [_finite(v) for v in values]
        self.width = width
        self.style = style
        self.last_style = last_style

    def _size(self, max_width: int) -> int:
        size = len(self.values) if self.width is None else min(len(self.values), self.width)
        return max(0, min(size, max_width))

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        size = self._size(options.max_width)
        return Measurement(size, size)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        shown = self.values[len(self.values) - self._size(options.max_width):]
        top = max((v for v in shown if v is not None), default=0.0)
        glyphs = "".join(self._glyph(v, top) for v in shown)
        if self.last_style and glyphs:
            yield _line((glyphs[:-1], self.style), (glyphs[-1], self.last_style))
        else:
            yield _line((glyphs, self.style))

    @staticmethod
    def _glyph(value: float | None, top: float) -> str:
        if value is None:
            return " "
        if value <= 0 or top <= 0:
            return UP[0]
        return UP[min(7, max(1, _half_up(value / top * 7)))]


class Bar:
    """A horizontal bar `width` cells wide (narrower if the space is), filled to value / max_value in eighths of a
    cell; the rest is blank, so bars of one column line up. A value above zero shows at least ▏."""

    def __init__(self, value: float, max_value: float, width: int, *, style: str) -> None:
        self.value = value
        self.max_value = max_value
        self.width = width
        self.style = style

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        width = max(0, min(self.width, options.max_width))
        return Measurement(width, width)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        width = max(0, min(self.width, options.max_width))
        share = _share(self.value, self.max_value)
        eighths = _half_up(share * width * 8)
        if eighths == 0 and share > 0 and width > 0:
            eighths = 1
        full, rest = divmod(eighths, 8)
        bar = RIGHT[7] * full + (RIGHT[rest - 1] if rest else "")
        yield _line((bar, self.style), " " * (width - len(bar)))


class ColumnChart:
    """Columns over time, `height` rows of eighth blocks, with a Y axis labelled at the top, at zero (drawn ┼) and,
    for an even height of 4 or more, in the middle. A chart of one row is labelled at the top only.

    The axis tops out at a round number at or above the `cap_percentile` value, so one huge day does not flatten
    the rest. A column above it is drawn full, with ▲ in a row above. Only the peak, the largest clipped column,
    gets a value label there: its value and day beside its ▲, when they fit. The other clipped columns get only
    the ▲. None is a blank column and zero is ▁. When the points do not fit, the newest are kept."""

    def __init__(self, points: Sequence[tuple[date, float | None]], *, height: int = 6, theme: Theme,
                 value_fmt: Callable[[float], str], cap_percentile: float = 95.0) -> None:
        self.points = [(day, _finite(value)) for day, value in points]
        self.height = max(1, height)
        self.theme = theme
        self.value_fmt = value_fmt
        values = [v for _, v in self.points if v is not None]
        cap = _percentile(values, cap_percentile) if values else 0.0
        if cap <= 0:
            cap = max(values, default=0.0)
        self.top = _nice_ceil(cap) if cap > 0 else 1.0
        self.labels = {0: value_fmt(self.top)}  # row (0 is the top) → axis label
        if self.height >= 4 and self.height % 2 == 0:
            self.labels[self.height // 2] = value_fmt(self.top / 2)
        self.zero_row = self.height - 1 if self.height > 1 else None  # one row keeps its top label
        if self.zero_row is not None:
            self.labels[self.zero_row] = value_fmt(0.0)
        self.label_width = max(cell_len(label) for label in self.labels.values())

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        width = self.label_width + 2 + len(self.points)
        return Measurement(width, width)

    def kept(self, width: int) -> int:
        """How many of the points, the newest, the chart draws in `width` columns, beside its axis labels."""
        return min(len(self.points), max(0, width - self.label_width - 2))

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        theme = self.theme
        shown = self.points[len(self.points) - self.kept(options.max_width):]
        clipped = [v is not None and v > self.top for _, v in shown]
        if any(clipped):
            yield self._marks(shown, clipped)
        eighths = [self._eighths(v) for _, v in shown]
        for row in range(self.height):
            label = self.labels.get(row, "")
            axis = "┼" if row == self.zero_row else "┤" if label else "│"
            floor = 8 * (self.height - 1 - row)  # eighths below this row
            glyphs = "".join(self._glyph(e, floor) for e in eighths)
            yield _line((label.rjust(self.label_width) + " ", theme.muted), (axis, theme.grid), (glyphs, theme.accent))

    def _eighths(self, value: float | None) -> int | None:
        if value is None:
            return None
        if value <= 0:
            return 1  # zero is ▁
        if value > self.top:
            return 8 * self.height
        return max(2, _half_up(value / self.top * 8 * self.height))  # above zero is at least ▂

    @staticmethod
    def _glyph(eighths: int | None, floor: int) -> str:
        """The cell of a column `eighths` tall in a row with `floor` eighths below it."""
        if eighths is None or eighths <= floor:
            return " "
        return UP[min(eighths - floor, 8) - 1]

    def _marks(self, shown: list[tuple[date, float | None]], clipped: list[bool]) -> Text:
        """The row above the plot: ▲ over each clipped column, and the largest one's value and day beside its ▲
        (right if it fits, else left, else not at all)."""
        row = [MARK if c else " " for c in clipped]
        peak = max((i for i, c in enumerate(clipped) if c), key=lambda i: shown[i][1] or 0.0)
        day, value = shown[peak]
        note = f"{self.value_fmt(value or 0.0)} {fmt_day(day)}"
        start = None
        if peak + 2 + len(note) <= len(row) and not any(clipped[peak + 1:peak + 2 + len(note)]):
            start = peak + 2
        elif peak - 1 - len(note) >= 0 and not any(clipped[peak - 1 - len(note):peak]):
            start = peak - 1 - len(note)
        if start is not None:
            row[start:start + len(note)] = note
        indent = self.label_width + 2
        line = _line(" " * indent + "".join(row))
        for i, c in enumerate(clipped):
            if c:
                line.stylize(self.theme.accent, indent + i, indent + i + 1)
        if start is not None:
            line.stylize(self.theme.text, indent + start, indent + start + len(note))
        return line


class CalendarHeatmap:
    """A calendar of days: one column per week with Monday on top, rows labelled Mon, Wed and Fri, month names
    above, `label` on the first line and a legend with the level bounds on the last. A month's name needs two
    columns, so a span of a few days, which has no name to show, has no row of months either.

    A day with no data (None, or not in `days`) is blank and a zero day is '·'; the others are ■ in four levels
    at the quartiles of the active days in start..end, whatever part is shown (in 16 colours or none ░ ▒ ▓ █). When the
    weeks do not fit the width, the newest weeks are kept."""

    def __init__(self, days: Mapping[date, float | None], *, start: date, end: date, theme: Theme,
                 legend_fmt: Callable[[float], str], label: str) -> None:
        self.days = days
        self.start = start
        self.end = end
        self.theme = theme
        self.legend_fmt = legend_fmt
        self.label = label
        self.first_monday = start - timedelta(days=start.weekday())
        self.weeks = (end - self.first_monday).days // 7 + 1 if end >= start else 0
        self.levels = _Levels(v for d, v in days.items() if start <= d <= end and v is not None)

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        grid = ROW_LABEL + 2 * self.weeks - 1
        width = max(grid, cell_len(self.label), self._legend(math.inf).cell_len)
        return Measurement(width, width)

    def kept(self, width: int) -> int:
        """How many of the weeks, the newest, the calendar draws in `width` columns: a week in two cells after the
        row labels."""
        return min(self.weeks, max(1, (width - ROW_LABEL + 1) // 2))

    def drawn_from(self, width: int) -> date:
        """The first day the calendar draws in `width` columns: `start`, or the Monday of the oldest week it keeps."""
        return max(self.start, self.first_monday + timedelta(weeks=self.weeks - self.kept(width)))

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        theme = self.theme
        dense = _dense(console)
        weeks = self.kept(options.max_width)
        mondays = [self.first_monday + timedelta(weeks=w) for w in range(self.weeks - weeks, self.weeks)]
        yield Text(self.label, style=theme.text, no_wrap=True, overflow="ellipsis", end="\n")
        months = self._months(mondays)
        if months is not None:
            yield months
        for weekday in range(7):
            label = WEEKDAYS[weekday] if weekday in (0, 2, 4) else ""
            parts: list[str | tuple[str, str]] = [(label.ljust(ROW_LABEL), theme.muted)]
            for i, monday in enumerate(mondays):
                if i:
                    parts.append(" ")
                parts.append(_heat_cell(self.levels, self._value(monday + timedelta(days=weekday)), theme,
                                        dense=dense))
            yield _line(*parts)
        yield self._legend(options.max_width, dense=dense)

    def _value(self, day: date) -> float | None:
        return self.days.get(day) if self.start <= day <= self.end else None

    def _months(self, mondays: list[date]) -> Text | None:
        """Each month's name over its first column, when the month has two columns or more to hold it; None when
        no month has, rather than a blank row."""
        months = [max(monday, self.start).month for monday in mondays]
        row = [" "] * max(0, 2 * len(months) - 1)
        i = 0
        while i < len(months):
            j = i
            while j < len(months) and months[j] == months[i]:
                j += 1
            if j - i >= 2:
                row[2 * i:2 * i + 3] = MONTHS[months[i] - 1]
            i = j
        names = "".join(row)
        return _line((" " * ROW_LABEL + names, self.theme.muted)) if names.strip() else None

    def _legend(self, max_width: float, *, dense: bool = False) -> Text:
        """'· 0  ■ ≤2  ■ ≤4  ■ ≤6  ■ >6   blank = no data' (in 16 colours or none '· 0  ░ ≤2  ▒ ≤4  ▓ ≤6  █ >6 …'),
        without the last part when it does not fit."""
        theme = self.theme
        line = _line(" " * ROW_LABEL, (ZERO, theme.muted), (f" {self.legend_fmt(0.0)}", theme.muted))
        for level, text in self.levels.legend(self.legend_fmt):
            line.append("  ")
            line.append(*_heat_mark(level, theme, dense=dense))
            line.append(f" {text}", theme.muted)
        note = "   blank = no data"
        if line.cell_len + len(note) <= max_width:
            line.append(note, theme.muted)
        return line


class PunchCard:
    """Activity by weekday and hour: 7 rows (Mon to Sun) by 24 columns (0 to 23), the hours labelled every 3.
    The marks are the calendar's: '·' for zero, ■ in four levels at the quartiles of the non-zero cells (in 16
    colours or none ░ ▒ ▓ █). Below 52 columns the hours lose the spaces between them and are labelled every 6."""

    def __init__(self, grid: Mapping[tuple[int, int], float], *, theme: Theme) -> None:
        self.grid = grid
        self.theme = theme
        self.levels = _Levels(grid.values())

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        return Measurement(ROW_LABEL + 24, ROW_LABEL + 47)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        theme = self.theme
        dense = _dense(console)
        step = 2 if options.max_width >= ROW_LABEL + 47 else 1
        header = [" "] * (step * 23 + 1)
        for hour in range(0, 24, 6 // step):
            header[step * hour:step * hour + len(str(hour))] = str(hour)
        yield _line((" " * ROW_LABEL + "".join(header).rstrip(), theme.muted))
        for weekday, name in enumerate(WEEKDAYS):
            parts: list[str | tuple[str, str]] = [(name.ljust(ROW_LABEL), theme.muted)]
            for hour in range(24):
                if hour and step == 2:
                    parts.append(" ")
                parts.append(_heat_cell(self.levels, self.grid.get((weekday, hour), 0.0), theme, dense=dense))
            yield _line(*parts)


def _allocate(exact: Sequence[float], cells: int) -> list[int]:
    """Whole cells for each exact share, summing to `cells` (largest remainders first). When there are enough
    cells, every share gets at least one, taken from the share that loses least by giving it."""
    alloc = [math.floor(e) for e in exact]
    by_remainder = sorted(range(len(exact)), key=lambda i: exact[i] - alloc[i], reverse=True)
    for i in by_remainder[:cells - sum(alloc)]:
        alloc[i] += 1
    if cells >= len(exact):
        for i in range(len(exact)):
            if alloc[i] == 0:
                donor = max((j for j in range(len(exact)) if alloc[j] > 1), key=lambda j: alloc[j] - exact[j])
                alloc[donor] -= 1
                alloc[i] = 1
    return alloc


class SegmentedBar:
    """One whole split into parts: each part gets its share of `width` cells in its colour, with a blank cell
    between parts, and a legend of names and shares below, wrapped at the width without splitting an item. A
    part whose share is not a positive number (zero, NaN, infinity) is left out of the bar and the legend; a part
    too small for a cell draws ▏ so it is still seen."""

    def __init__(self, segments: Sequence[tuple[str, float, str]], width: int) -> None:
        self.segments = [(label, share, color) for label, share, color in segments
                         if math.isfinite(share) and share > 0]
        self.width = width

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        width = max(0, min(self.width, options.max_width))
        return Measurement(width, width)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        width = max(0, min(self.width, options.max_width))
        parts = self.segments
        if not parts or not width:
            return
        total = sum(share for _, share, _ in parts)
        gaps = len(parts) - 1 if width >= 2 * len(parts) - 1 else 0
        exact = [share / total * (width - gaps) for _, share, _ in parts]
        bar: list[str | tuple[str, str]] = []
        for i, ((_, _, color), cells, e) in enumerate(zip(parts, _allocate(exact, width - gaps), exact, strict=True)):
            if i and gaps:
                bar.append(" ")
            if cells:
                bar.append((RIGHT[0] if e < 0.5 else RIGHT[7] * cells, color))
        yield _line(*bar)
        yield from self._legend(total, width)

    def _legend(self, total: float, width: int) -> Iterator[Text]:
        line = _line()
        for label, share, color in self.segments:
            pct = fmt_pct(share / total)
            item = Text.assemble((SQUARE, color), f" {label} {'<1%' if pct == '0%' else pct}")
            if line.plain and line.cell_len + 2 + item.cell_len > width:
                yield line
                line = _line()
            if line.plain:
                line.append("  ")
            line.append_text(item)
        if line.plain:
            yield line


class Badge:
    """A check's status as a glyph and a word: ✓ GOOD, ▲ WATCH, ✗ FIX, · N/A. Only the glyph is coloured, in the
    fixed status colours, so the word reads the same without colour."""

    def __init__(self, status: str) -> None:
        if status not in BADGES:
            raise ValueError(f"unknown status: {status} (expected good, watch, fix or na)")
        self.status = status

    def _text(self) -> Text:
        glyph, word = BADGES[self.status]
        return _line((glyph, STATUS[self.status]), f" {word}")

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        width = self._text().cell_len
        return Measurement(width, width)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        yield self._text()


class Tile:
    """A stat tile: a rounded box with `title` in the top border and each of `lines` inside, one space of padding
    on both sides. Lines never wrap; a long one ends in '…'. Without `width` the tile fits its title and lines."""

    def __init__(self, title: str, lines: Sequence[RenderableType], *, width: int | None = None) -> None:
        self.title = title
        self.lines = list(lines)
        self.width = width

    def _width(self, console: Console, options: ConsoleOptions) -> int:
        width = self.width
        if width is None:
            inner = options.update_width(max(1, options.max_width - 4))
            content = max((Measurement.get(console, inner, line).maximum for line in self.lines), default=0)
            width = max(content + 4, cell_len(self.title) + 5)
        return max(5, min(width, options.max_width))

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        width = self._width(console, options)
        return Measurement(width, width)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        width = self._width(console, options)
        title = Text(self.title, no_wrap=True)
        title.truncate(width - 4, overflow="ellipsis")
        yield _line("╭ ", title, " " + "─" * (width - 4 - title.cell_len) + "╮")
        body = options.update(width=width - 4, no_wrap=True, overflow="ellipsis", height=None)
        for renderable in self.lines:
            for row in console.render_lines(renderable, body, pad=True):
                yield Segment("│ ")
                yield from row
                yield Segment(" │")
                yield Segment.line()
        yield _line("╰" + "─" * (width - 2) + "╯")
