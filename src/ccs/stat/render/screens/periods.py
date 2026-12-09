"""The table of `ccs stat daily`, `weekly` and `monthly`: a row per day, week or month with a response, oldest first,
with its input, output, cache writes, cache reads, all its tokens and its cost; with the breakdown each model's cost
on a line of its own under the row, indented; and the total of the period on the last row, bold.

A day reads 'Wed, Dec 2', a week 'Nov 30 – Dec 6' (the days of the week that the row counts, so a week the period
cuts says so) and a month 'Dec 2026'; days and weeks get their year when the period spans two years. The table keeps
to the width it is drawn in (render.table): when it is short, the input goes first, then the cache writes, the output
and the cache reads; all the tokens and the cost stay, and only a model's name is ever cut. --compact keeps the newest
rows whose lines fit in COMPACT_TOP and the total without its models, and the caption says how many rows it left out,
so the screen fits a 24-row terminal with a row to spare for the shell prompt."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.text import Text

from ...metrics.aggregate import Money, TokenTotals
from ...metrics.periods import PeriodRow
from ..fmt import MONTHS, fmt_count, fmt_day, fmt_tokens, fmt_usd
from ..table import Column, caption, empty_screen, fit_columns, heading, layout_table
from ..widgets import WEEKDAYS

if TYPE_CHECKING:
    from ..theme import Theme

COMPACT_TOP = 18  # the lines of rows and models that --compact keeps, as many as the rows of the other tables
HEADERS = {"day": "Day", "week": "Week", "month": "Month"}
INDENT = "  "  # in front of a model's name, under its row
_Line = tuple[Text, PeriodRow | None, Money]  # the label, the row (None on a model's line) and the cost of a line


def render_periods(rows: Sequence[PeriodRow], total: PeriodRow | None, theme: Theme, *, unit: str, width: int,
                   title: str | None = None, hint: str | None = None, compact: bool = False,
                   years: bool = False) -> RenderableType:
    """The table of `rows` (of `unit`: day, week or month) and their `total` (metrics.periods.periods_total), for a
    terminal `width` columns wide, under a bold `title` and above a caption that names the price basis; `years` adds
    the year to days and weeks. No rows gives a message that says so, and the `hint` of what to try."""
    if not rows or total is None:
        return empty_screen(title, "No usage in this period.", hint, theme)
    shown = _newest(rows) if compact else list(rows)
    lines = [line for row in shown for line in _lines(Text(_label(row, unit, years)), row, theme)]
    if compact:  # the total, without its models
        lines.append((Text("Total", style="bold"), total, total.cost))
    else:
        lines += _lines(Text("Total", style="bold"), total, theme)
    labels = [label for label, row, _ in lines if row is not None]

    def tokens(header: str, count: Callable[[TokenTotals], int], *, drop: int) -> Column:
        cells = [Text() if row is None else Text(fmt_tokens(count(row.tokens)), style=_style(row, total, theme))
                 for _, row, _ in lines]
        return Column.of(header, cells, right=True, drop=drop)

    columns = [
        Column.of(HEADERS[unit], [label for label, _, _ in lines],
                  narrowest=max(cell_len(label.plain) for label in labels)),  # only a model's name may be cut
        tokens("Input", lambda counts: counts.input, drop=1),
        tokens("Output", lambda counts: counts.output, drop=3),
        tokens("Cache write", lambda counts: counts.cache_write, drop=2),
        tokens("Cache read", lambda counts: counts.read, drop=4),
        tokens("Tokens", lambda counts: counts.total, drop=0),
        Column.of("Cost", [Text(fmt_usd(cost.usd, partial=cost.partial), style=_style(row, total, theme))
                           for _, row, cost in lines], right=True),
    ]
    hidden = len(rows) - len(shown)
    notes = [(HEADERS[unit], f"{fmt_count(hidden, f'earlier {unit}')} not shown")] if hidden else []
    fitted = fit_columns(columns, width)
    return Group(*heading(title), layout_table(fitted, width, theme), caption(notes, fitted, width, theme))


def _newest(rows: Sequence[PeriodRow]) -> list[PeriodRow]:
    """The newest rows whose lines, each row's and its models', fit in COMPACT_TOP; at least the newest row, with as
    many of its models as fit."""
    kept: list[PeriodRow] = []
    left = COMPACT_TOP
    for row in reversed(rows):
        needed = 1 + len(row.by_model or ())
        if needed > left:
            break
        kept.append(row)
        left -= needed
    if not kept:
        newest = rows[-1]
        models = dict(list((newest.by_model or {}).items())[:COMPACT_TOP - 1])
        return [PeriodRow(newest.start, newest.end, newest.tokens, newest.cost, models)]
    return kept[::-1]


def _lines(label: Text, row: PeriodRow, theme: Theme) -> list[_Line]:
    """The line of `row`, then a line with each model's cost when it has them, the name indented and muted."""
    models: list[_Line] = [(Text(INDENT + model.removeprefix("claude-"), style=theme.muted), None, money)
                           for model, money in (row.by_model or {}).items()]
    return [(label, row, row.cost), *models]


def _style(row: PeriodRow | None, total: PeriodRow, theme: Theme) -> str:
    """Bold on the total, muted on a model's line."""
    return theme.muted if row is None else "bold" if row is total else ""


def _label(row: PeriodRow, unit: str, years: bool) -> str:
    """'Wed, Dec 2', 'Nov 30 – Dec 6' or 'Dec 2026'; with `years`, 'Wed, Dec 2, 2026' and 'Nov 30 – Dec 6, 2026'
    ('Dec 28, 2026 – Jan 3, 2027' across New Year)."""
    start, end = row.start, row.end
    if unit == "month":
        return f"{MONTHS[start.month - 1]} {start.year}"
    if unit == "day":
        return f"{WEEKDAYS[start.weekday()]}, {fmt_day(start)}{f', {start.year}' if years else ''}"
    if not years:
        return f"{fmt_day(start)} – {fmt_day(end)}"
    first = fmt_day(start) if start.year == end.year else f"{fmt_day(start)}, {start.year}"
    return f"{first} – {fmt_day(end)}, {end.year}"
