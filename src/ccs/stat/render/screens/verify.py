"""The screen of `ccs stat verify`: ccs stat's cost and lines against Claude Code's own totals for the sessions of the
period, the spread of the cost ratios (a bar for each of six bins, with its count and share), the sessions that fall
below the flag threshold, and, when ccusage is installed, its day-by-day check.

The table keeps to the width it is drawn in (render.table): when that is short, the four line columns go first,
then the start and the project; what tells a flagged session apart (id, both costs, the ratio) stays. With
`compact` the screen drops its blank lines and its explanation and shows fewer flagged sessions, to fit 24 rows.
The price label sits under the flagged table; with no flagged session there is no table, so it gets a line of its own
wherever the screen shows a dollar figure. A line of the summary too long for the width goes on at a ' · ' to a line
under its text, so no count is cut (render.table.flowed). Without sessions, or without totals of Claude Code's to
compare with, it says so."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text

from ...metrics.verify import COMPACT_TOP, DEFAULT_TOP, VerifyRow, VerifyView
from ..fmt import DASH, NA, fmt_count, fmt_day, fmt_int, fmt_pct, fmt_usd
from ..table import MINUS, PRICE_LABEL, Column, caption, empty_screen, fit_columns, flowed, heading, layout_table
from ..widgets import Bar

if TYPE_CHECKING:
    from ..theme import Theme

ID_LENGTH = 8
BAR_WIDTH = 30
NOTES = [("Ratio", "ratio: ccs stat ÷ Claude Code"), ("+ccs", "lines: ccs stat's count, then Claude Code's")]
EXPLANATION = ("Claude Code bills some calls that never reach the transcripts, such as background calls on a small "
               "model, so ccs stat reads lower than Claude Code and a ratio under 1 is normal. A session is flagged "
               "when it falls below the lowest tenth of the spread, or below 0.85 when that is lower.")
_LABEL = 10  # the width of the summary's labels


def fmt_ratio(ratio: float | None) -> str:
    return NA if ratio is None else f"{ratio:.3f}"


def render_verify(view: VerifyView, theme: Theme, *, width: int, compact: bool = False, top: int | None = None,
                  title: str | None = None, hint: str | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide, under a bold `title`. The first `top` flagged sessions are
    listed (DEFAULT_TOP, or COMPACT_TOP with `compact`). Without sessions it shows a message that says so, and the
    `hint` of what to try."""
    if not view.sessions:
        return empty_screen(title, _nothing_to_compare(view), hint if not view.without_ledger else None, theme)
    shown_top = top if top is not None else COMPACT_TOP if compact else DEFAULT_TOP
    gap = [] if compact else [Text("")]
    parts: list[RenderableType] = [*heading(title), *gap, *_summary(view, theme, width)]
    if view.compared:
        parts += [*gap, *_spread(view, theme, width), *gap, *_flagged(view, theme, width, shown_top)]
    if not view.flagged and _shows_dollars(view):  # the flagged table's caption would have said it
        parts.append(Text(PRICE_LABEL, style=theme.muted, no_wrap=True, overflow="ellipsis"))
    if not compact:
        parts += [Text(""), Text(EXPLANATION, style=theme.muted)]
    parts += _ccusage(view, theme, width, compact)
    return Group(*parts)


def _nothing_to_compare(view: VerifyView) -> str:
    if not view.active:
        return "No sessions in this period."
    if view.without_ledger:
        return (f"{fmt_count(view.without_ledger, 'session')} of this period "
                f"{'has' if view.without_ledger == 1 else 'have'} no cost-state record from Claude Code, "
                "so there is nothing to compare with.")
    return "No session lies wholly inside this period: those that began before it or go on after it are left out."


def _shows_dollars(view: VerifyView) -> bool:
    """Whether the screen has a dollar figure: the cost line, or a day of ccusage's that was compared."""
    return bool(view.compared or (view.ccusage and view.ccusage["compared_days"]))


def _summary(view: VerifyView, theme: Theme, width: int) -> list[Text]:
    """What the sessions add up to, the shape of their ratios, how many are flagged and how many were left out."""
    lines = _lines("Compared", ["none of the sessions has a ratio to compare"], theme, width)
    if view.compared:
        lines = [
            *_lines("Cost", [f"ccs stat {fmt_usd(view.total_ours)} of Claude Code's {fmt_usd(view.total_ledger)} "
                             f"({fmt_pct(view.total_ratio, 1)})"], theme, width),
            *_lines("Ratio", [f"median {fmt_ratio(view.median)}", f"p10 {fmt_ratio(view.p10)}",
                              f"p90 {fmt_ratio(view.p90)}"], theme, width),
            *_lines("Compared", [fmt_count(view.compared, "session"),
                                 f"{view.flagged} flagged below {fmt_ratio(view.flag_threshold)}"], theme, width),
        ]
    counted = sum(row.lines_ledger is not None for row in view.sessions)
    if counted:
        differ = counted - view.lines_same - view.lines_close
        lines += _lines("Lines", [f"{view.lines_same} match exactly", f"{view.lines_close} within 2%",
                                  f"{differ} differ"], theme, width)
    left = [f"{n} {what}" for n, what in ((view.outside, "reach outside the period"),
                                          (view.without_ledger, "without cost-state"),
                                          (len(view.sessions) - view.compared, "without a ratio")) if n]
    if left:
        lines += _lines("Left out", left, theme, width)
    return lines


def _lines(label: str, parts: Sequence[str], theme: Theme, width: int) -> list[Text]:
    """The label, muted, in _LABEL cells, then the parts joined by ' · ', going on to lines indented as far when the
    width is short."""
    return flowed(Text.assemble((label.ljust(_LABEL), theme.muted)), parts, width, indent=_LABEL)


def _spread(view: VerifyView, theme: Theme, width: int) -> list[RenderableType]:
    """A bar for each bin of the ratios, with its count and share of the compared sessions; the bin of ratios within
    3% of Claude Code's is named."""
    labels = [f"  {b.label}" for b in view.histogram]
    counts = [fmt_int(b.count) for b in view.histogram]
    shares = [fmt_pct(b.count / view.compared) for b in view.histogram]
    most = max(b.count for b in view.histogram)
    room = width - max(map(len, labels)) - max(map(len, counts)) - max(map(len, shares)) - 3 * 2 - len("within 3%") - 2
    bar = max(4, min(BAR_WIDTH, room))
    grid = Table.grid(padding=(0, 2, 0, 0))
    for justify in ("left", "left", "right", "right", "left"):
        grid.add_column(justify=justify, no_wrap=True)
    for b, label, count, share in zip(view.histogram, labels, counts, shares, strict=True):
        grid.add_row(label, Bar(b.count, most, bar, style=theme.accent), count, share,
                     Text("within 3%" if (b.low, b.high) == (0.97, 1.03) else "", style=theme.muted))
    return [Text("Cost ratio per session, ccs stat ÷ Claude Code", style="bold", no_wrap=True, overflow="ellipsis"),
            grid]


def _flagged(view: VerifyView, theme: Theme, width: int, top: int) -> list[RenderableType]:
    flagged = [row for row in view.sessions if row.flag]
    if not flagged:
        return [Text(f"No session is below {fmt_ratio(view.flag_threshold)}, so none is flagged.")]
    rows = flagged[:top]
    columns = [
        Column.of("Start", [_start(row) for row in rows], drop=2),
        Column.of("Project", [row.project for row in rows], narrowest=8, cap=20, drop=3),
        Column.of("ID", [row.session_id[:ID_LENGTH] for row in rows]),
        Column.of("ccs", [fmt_usd(row.ours.usd, partial=row.ours.partial) for row in rows], right=True),
        Column.of("Claude Code", [fmt_usd(row.ledger) for row in rows], right=True),
        Column.of("Ratio", [fmt_ratio(row.ratio) for row in rows], right=True),
        *_lines_columns(rows, theme, drop=1),
    ]
    shown = fit_columns(columns, width)
    parts: list[RenderableType] = [
        Text(f"Flagged: ratio below {fmt_ratio(view.flag_threshold)}, lowest first", style="bold", no_wrap=True,
             overflow="ellipsis"),
        layout_table(shown, width, theme), caption(NOTES, shown, width, theme)]
    if len(flagged) > top:
        parts.append(Text(f"{len(flagged) - top} more flagged, not shown (--top {len(flagged)} shows all)",
                          style=theme.muted, no_wrap=True, overflow="ellipsis"))
    return parts


def _lines_columns(rows: Sequence[VerifyRow], theme: Theme, *, drop: int) -> list[Column]:
    """Lines added and removed as ccs stat counts them, then as Claude Code does: four right-aligned columns whose
    digits line up. Totals that Claude Code did not give show '—' on its side."""
    ours = [row.lines_ours for row in rows]
    ledger = [row.lines_ledger for row in rows]

    def column(header: str, sign: str, style: str, values: list[int | None]) -> Column:
        return Column.of(header, [_count(sign, n, style, theme) for n in values], right=True, drop=drop)

    return [
        column("+ccs", "+", theme.added, [added for added, _ in ours]),
        column(f"{MINUS}ccs", MINUS, theme.removed, [removed for _, removed in ours]),
        column("+Claude", "+", theme.added, [None if given is None else given[0] for given in ledger]),
        column(f"{MINUS}Claude", MINUS, theme.removed, [None if given is None else given[1] for given in ledger]),
    ]


def _count(sign: str, n: int | None, style: str, theme: Theme) -> Text:
    if n is None:
        return Text(DASH, style=theme.muted)
    return Text(f"{sign}{fmt_int(n)}", style=style if n else theme.muted)


def _start(row: VerifyRow) -> str:
    """'Dec 1 08:00', in the time zone of the period."""
    return f"{fmt_day(row.started.date())} {row.started:%H:%M}"


def _ccusage(view: VerifyView, theme: Theme, width: int, compact: bool) -> list[Text]:
    if view.ccusage is None:
        return [] if view.ccusage_note is None else [Text(view.ccusage_note, style=theme.muted, no_wrap=True,
                                                          overflow="ellipsis")]
    found = view.ccusage
    if not found["compared_days"]:
        return _lines("ccusage", ["no day to compare: it has no cost on the days ccs stat has"], theme, width)
    lines = _lines("ccusage", [fmt_count(found["compared_days"], "day"), f"ccs stat {fmt_usd(found['total_ours'])}",
                               f"ccusage {fmt_usd(found['total_ccusage'])}", fmt_pct(found["total_ratio"], 1)],
                   theme, width)
    if not compact:
        lines += _lines("", [f"{found['close_days']} of {found['compared_days']} days within 0.5% of ccusage"],
                        theme, width)
    return lines
