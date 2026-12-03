"""The tables of the screens, and the lines around them. A Column is a header and one cell per row, and says when it
goes if the width is short and how far it may shrink; fit_columns keeps the columns that fit in a width and
layout_table draws them. heading, caption and empty_screen are the title above a table, the line under it and what
stands in its place without rows; lines_columns are the lines added and removed as two columns; flowed lays out a
line of numbers ('12 runs · 312 agents · …') on as many lines as the width asks for.

A table keeps to the width it is drawn in and never wraps: when the width is short its columns go in the order of
their `drop`, and the columns that may shrink end their cells in '…'. Every table keeps the columns it never drops
within 60 columns, so from 60 columns up a number is never cut; below that the columns that are left are squeezed,
and a number may be cut too. A cell is taken as it is written, never as markup, and with its control characters made
harmless by ccs.stat.text.clean, so a title from a transcript can neither break a row nor send the terminal a
sequence."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from rich import box
from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ..text import clean
from .fmt import fmt_int

if TYPE_CHECKING:
    from .theme import Theme

GAP = 2  # blank cells between columns
SEPARATOR = " · "  # between the parts of a line of numbers
MINUS = "\u2212"  # the minus sign, not the hyphen, before the lines removed
PRICE_LABEL = "API-equivalent at list price"  # every dollar figure is this, and says so


@dataclass(frozen=True)
class Column:
    """One column of a table: its header and one cell per row.

    `drop` says when the column goes if the width is short: 0 never, 1 first, 2 second…; columns that share a
    `drop` go together. `narrowest` lets a column shrink (its cells end in '…') down to that many cells, when the
    width asks for it."""

    header: str
    cells: Sequence[RenderableType]
    width: int  # the widest cell or header
    right: bool = False
    drop: int = 0
    narrowest: int | None = None

    @classmethod
    def of(cls, header: str, cells: Sequence[str | Text], *, right: bool = False, drop: int = 0,
           narrowest: int | None = None, cap: int | None = None) -> Column:
        """A column of text cells, taken as they are, never as markup, and cleaned (ccs.stat.text.clean); `cap`
        limits how wide it grows when there is room."""
        texts = [_cleaned(cell) for cell in cells]
        widest = max([cell_len(header), *(cell_len(text.plain) for text in texts)])
        return cls(header, texts, widest if cap is None else min(widest, cap), right, drop, narrowest)

    @property
    def least(self) -> int:
        return self.width if self.narrowest is None else min(self.width, self.narrowest)


def _cleaned(cell: str | Text) -> Text:
    """The cell with its text cleaned: one character for one, so its styles stay where they were and it measures
    as it prints."""
    if isinstance(cell, Text):
        cell = cell.copy()
        cell.plain = clean(cell.plain)
        return cell
    return Text(clean(cell))


def fit_columns(columns: Sequence[Column], width: int) -> list[Column]:
    """The columns that fit in `width`: those with the lowest `drop` go first, all of them at once, until the
    narrowest form of the rest fits (or only columns that never go are left)."""
    kept = list(columns)
    while _needed(kept) > width and any(column.drop for column in kept):
        lowest = min(column.drop for column in kept if column.drop)
        kept = [column for column in kept if column.drop != lowest]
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


def lines_columns(added: Sequence[int], removed: Sequence[int], theme: Theme, *, drop: int = 0) -> list[Column]:
    """'+Lines' and '−Lines': the lines added and removed of each row, in two right-aligned columns so that their
    digits line up, green and red ('+0' and '−0' muted). The two share `drop`, so they go together."""
    return [Column.of("+Lines", [_signed("+", n, theme.added, theme) for n in added], right=True, drop=drop),
            Column.of(f"{MINUS}Lines", [_signed(MINUS, n, theme.removed, theme) for n in removed], right=True,
                      drop=drop)]


def _signed(sign: str, n: int, style: str, theme: Theme) -> Text:
    return Text(f"{sign}{fmt_int(n)}", style=style if n else theme.muted)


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


def empty_screen(title: str | None, message: str, hint: str | None, theme: Theme) -> RenderableType:
    """What a table shows without rows: the title, what is missing and, when there is one, what to try."""
    return Group(*heading(title), Text(message), *([] if hint is None else [Text(hint, style=theme.muted)]))


def flowed(lead: Text, parts: Sequence[str | Text], width: int, *, indent: int, style: str = "",
           more: bool = False) -> list[Text]:
    """`lead`, then the parts joined by ' · ', on as many lines as they take: a part that does not fit on its line
    goes on to the next one, after `indent` blank cells, so that from 60 columns up no number in them is cut. With
    `more` they keep to one line, and the parts that do not fit give way to '· N more', N the parts left out. A part
    wider than a line is cut with '…'. Each part is cleaned as a cell is (ccs.stat.text.clean); a part given as a
    string, and each ' · ', take `style`."""
    texts = [_cleaned(part) if isinstance(part, Text) else Text(clean(part), style=style) for part in parts]
    if more:
        return [_one_line(lead, texts, width, style)]
    lines = [_line_from(lead)]
    started = False  # whether the last line holds a part
    for text in texts:
        if started and lines[-1].cell_len + len(SEPARATOR) + text.cell_len > width:
            lines.append(_line_from(Text(" " * indent)))
            started = False
        if started:
            lines[-1].append(SEPARATOR, style=style)
        lines[-1].append_text(text)
        started = True
    return lines


def _one_line(lead: Text, texts: Sequence[Text], width: int, style: str) -> Text:
    """`lead` and as many of the texts as fit in `width`, then '· N more' for the ones left out; the lead alone and
    '· N more' when none fits."""
    kept = len(texts)
    while True:
        left = len(texts) - kept
        line = _line_from(lead)
        for n, text in enumerate([*texts[:kept], *([Text(f"{left} more", style=style)] if left else [])]):
            if n:
                line.append(SEPARATOR, style=style)
            line.append_text(text)
        if line.cell_len <= width or not kept:
            return line
        kept -= 1


def _line_from(text: Text) -> Text:
    """A line that starts with `text` and is cut with '…' rather than wrapped."""
    line = text.copy()
    line.no_wrap, line.overflow = True, "ellipsis"
    return line
