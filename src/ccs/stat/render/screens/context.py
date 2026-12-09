"""The screen of `ccs stat context`: a line each for the turns of every thread, the long ones, the compactions, the
cache hit rate and the cache rebuilt after breaks; then the sessions' peak context in bins of a tenth of the window,
and the base context of the projects, the largest first. A period without a response gets a short message instead.

The bins are bars in one hue with their counts beside them; the bins from 80% of the window on (NEAR_FULL) that
hold a session are drawn in the watch colour and marked '!', and a note under the bars says what the mark means. A
share is written by the checks' own rule (checks._share: rounded first, then a decimal below 10%), so the rebuilds'
share reads as check A2's value and the cache hits as A1's.

--compact fits a 24-row terminal: the blank rows and the note go, the cost caption stays on the title line, which
then cuts the period short when it has to, and the base context keeps the rows that are left. No line ever wraps: a
line too long for the width ends in '…', and the table of the base context drops its bars first."""

from __future__ import annotations

from collections import Counter
from statistics import median
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ...metrics.checks import _share  # the checks' rule for a share's text, so A1 and A2 read the same here
from ...metrics.context import BINS, NEAR_FULL
from ..fmt import NA, fmt_count, fmt_int, fmt_pct, fmt_tokens, fmt_usd
from ..table import Column, empty_screen, fit_columns, layout_table
from ..widgets import Bar

if TYPE_CHECKING:
    from ...metrics.context import ContextView
    from ..theme import Theme

CAPTION = "cost = API-equivalent at list price"
LABEL = 14  # the summary's labels, 'After breaks  ' the longest
BIN_LABEL = 7  # '90–100%'
BIN_BAR = 40  # the widest bar of the bins
GAP = 2
MARK = "!"
BASE_ROWS = 8  # the projects the base context shows
BASE_BAR = 12
COMPACT_ROWS = 24
EMPTY = "No Claude Code responses in this period."


def render_context(view: ContextView, theme: Theme, *, width: int, compact: bool = False,
                   hint: str | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; for a period without a
    response, a message that says so and the `hint` of what to try."""
    if view.empty:
        return empty_screen(f"Context · {view.label}", EMPTY, hint, theme)
    title = _title(view, theme, width, compact)
    summary = _summary(view, width)
    bins = _bins(view, theme, width, explain=not compact)
    if compact:  # the title, the summary, the bins with their heading, then the base context's heading and header
        used = len(title) + summary.row_count + 1 + (BINS if view.sessions else 0) + 3
        return Group(*title, summary, *bins, *_base(view, theme, width, min(BASE_ROWS, COMPACT_ROWS - used)))
    return Group(*title, summary, Text(), *bins, Text(), *_base(view, theme, width, BASE_ROWS))


def _title(view: ContextView, theme: Theme, width: int, compact: bool) -> list[Text]:
    """'Context · <period>' in bold and what the dollars are: on the same line when it fits, else on the next one;
    when `compact` has no row to spare, the period is cut short to make room."""
    title = Text.assemble((f"Context · {view.label}", "bold"), no_wrap=True, overflow="ellipsis")
    caption = f" · {CAPTION}"
    if title.cell_len + len(caption) > width:
        if not compact:
            return [title, _line(CAPTION, theme.muted)]
        title.truncate(max(1, width - len(caption)), overflow="ellipsis")
    title.append(caption, style=theme.muted)
    return [title]


def _summary(view: ContextView, width: int) -> Table:
    """A line each: the turns of every thread, the long ones, the compactions, the cache hits and the rebuilds."""
    grid = Table.grid()
    grid.add_column(width=LABEL, no_wrap=True)
    grid.add_column(width=max(1, width - LABEL), no_wrap=True, overflow="ellipsis")
    for label, text in (("All threads", _turns(view)), ("Long turns", _long_turns(view)),
                        ("Compactions", _compactions(view)), ("Cache hits", _cache_hits(view)),
                        ("After breaks", _rebuilds(view))):
        grid.add_row(label, text)
    return grid


def _turns(view: ContextView) -> str:
    """'1,234 turns · median context 148K · p90 299K'."""
    if not view.turns:
        return "no turns in this period"
    return (f"{fmt_count(view.turns, 'turn')} · median context {fmt_tokens(view.median_context)} · "
            f"p90 {fmt_tokens(view.p90_context)}")


def _long_turns(view: ContextView) -> str:
    """'29% of them over 200K · 4.1% over 400K'."""
    if view.share_over_200k is None:
        return NA
    return f"{_pct(view.share_over_200k)} of them over 200K · {_pct(view.share_over_400k)} over 400K"


def _compactions(view: ContextView) -> str:
    """'2 auto, 1 manual · median 612K before': the compactions by trigger, the most frequent first, and the median
    context they had before, of those that give it."""
    if not view.compactions:
        return "none in this period"
    triggers = Counter(trigger for _, trigger, _ in view.compactions)
    text = ", ".join(f"{fmt_int(n)} {trigger}" for trigger, n in sorted(triggers.items(), key=lambda t: (-t[1], t[0])))
    before = [tokens for *_, tokens in view.compactions if tokens is not None]
    if before:
        text += f" · {'median ' if len(before) > 1 else ''}{fmt_tokens(median(before))} before"
    return text


def _cache_hits(view: ContextView) -> str:
    """'main thread 96% · agents 91%': cache reads over all input."""
    return f"main thread {_pct(view.cache_hit_main)} · agents {_pct(view.cache_hit_delegated)}"


def _rebuilds(view: ContextView) -> str:
    """'7 rebuilds · $3.12 · 4.4% of main-thread cost': the cache rebuilt after a pause longer than its lifetime."""
    if not view.rebuilds:
        return "no cache rebuilt"
    cost = view.rebuild_cost
    text = f"{fmt_count(view.rebuilds, 'rebuild')} · {fmt_usd(cost.usd, partial=cost.partial)}"
    if view.rebuild_share is not None:
        text += f" · {_pct(view.rebuild_share)} of main-thread cost"
    return text


def _bins(view: ContextView, theme: Theme, width: int, *, explain: bool) -> list[RenderableType]:
    """The heading, then a bar for each bin with its count: those from NEAR_FULL of the window on that hold a session
    in the watch colour and marked, and with `explain` a line that says what the mark means. A period whose sessions
    have no known window has the heading alone."""
    if not view.sessions:
        return [_heading("Peak context", "no main-thread turn with a known window", theme)]
    about = f"{fmt_count(view.sessions, 'session')} · p90 {_pct(view.peak_p90)} of the window"
    counts = [fmt_int(count) for _, count in view.peak_bins]
    digits = max(len(count) for count in counts)
    count_width = digits + 1 + len(MARK)  # the count, right-aligned, then ' !' on a marked bin
    bar = max(1, min(BIN_BAR, width - BIN_LABEL - count_width - 2 * GAP))
    top = max(count for _, count in view.peak_bins)
    grid = Table.grid(padding=(0, GAP, 0, 0), pad_edge=False)
    grid.add_column(width=BIN_LABEL, justify="right", no_wrap=True)
    grid.add_column(width=bar, no_wrap=True)
    grid.add_column(width=count_width, no_wrap=True)
    marked = False
    for n, ((label, count), text) in enumerate(zip(view.peak_bins, counts, strict=True)):
        near = count > 0 and n / BINS >= NEAR_FULL
        marked = marked or near
        grid.add_row(Text(label, style=theme.muted), Bar(count, top, bar, style=theme.watch if near else theme.accent),
                     Text.assemble(text.rjust(digits), (f" {MARK}", theme.watch) if near else ""))
    lines: list[RenderableType] = [_heading("Peak context", about, theme), grid]
    if explain and marked:
        lines.append(Text.assemble(" " * (BIN_LABEL + GAP), (MARK, theme.watch),
                                   (f" {fmt_pct(NEAR_FULL)} of the window or more", theme.muted),
                                   no_wrap=True, overflow="ellipsis"))
    return lines


def _base(view: ContextView, theme: Theme, width: int, rows: int) -> list[RenderableType]:
    """The heading and the first `rows` projects (one at least) by their base context: its median and a bar of it
    against the largest."""
    if not view.base_context:
        return [_heading("Base context", "no session began in this period", theme)]
    shown = view.base_context[:max(1, rows)]
    note = "median first request"
    if len(shown) < len(view.base_context):
        note += f" · top {len(shown)} of {len(view.base_context)} projects"
    heading = _heading("Base context", note, theme)
    top = max(tokens for _, tokens in view.base_context)
    columns = [Column.of("Project", [project for project, _ in shown], narrowest=8, cap=24),
               Column.of("Median", [fmt_tokens(tokens) for _, tokens in shown], right=True),
               Column("", [Bar(tokens, top, BASE_BAR, style=theme.accent) for _, tokens in shown], BASE_BAR, drop=1)]
    return [heading, layout_table(fit_columns(columns, width), width, theme)]


def _pct(share: float | None) -> str:
    """A share as the checks write theirs, by their own rule: '0%', '4.1%' below 10%, '29%' from there; 'n/a' for
    none."""
    return NA if share is None else _share(share)[1]


def _heading(name: str, note: str, theme: Theme) -> Text:
    """'<name> · <note>', the note muted, cut with '…' rather than wrapped."""
    return Text.assemble(name, (f" · {note}", theme.muted), no_wrap=True, overflow="ellipsis")


def _line(text: str, style: str = "") -> Text:
    return Text(text, style=style, no_wrap=True, overflow="ellipsis")
