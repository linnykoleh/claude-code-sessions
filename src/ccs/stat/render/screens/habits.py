"""The screen of `ccs stat habits`: the verdict on the period's habits and its reasons. From the top: the title; the
verdict, a mark for each dimension; the strengths; the opportunities, each with the share of usage it is about and
its page of Claude Code's docs on a line under it; each dimension against the previous period, or why there is no
trend; every check in detail, a line for what it found against its target and lines under it for what to do and its
page; and the figures for information. --no-advice leaves out the strengths, the opportunities, and every advice and
page.

A status is a badge, its glyph in the status colour and its word in the text's colour (✓ GOOD, ▲ WATCH, ✗ FIX,
· N/A); a mark of the verdict is the glyph alone, as on the overview. The docs pages are named by their path under
DOCS, which the heading of the checks gives once, so that a line keeps to the width.

The verdict and a figure's parts go on to another line at a ' · ', and so do the muted lines under an opportunity, a
check and a figure, which go on at a space within a part longer than a line: their target, advice and page are never
cut from 60 columns up. A row too long for the width ends in '…': a check's title gives way before its value, which
is never cut from 60 columns up. --compact fits a 24-row terminal with the verdict, the strengths, the opportunities
without the lines under them, the trend, and a line that points to the details.

--insights adds, last, how Claude Code's /insights judged the period's sessions: how many of them it judged, then a
row for each of its enumerated fields, each value with its count, laid out as a figure's parts are; with --compact,
one line of it, the share fully or mostly achieved and how many sessions were judged."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.text import Text

from ...metrics.checks import DIMENSIONS, _share  # _share: the checks' rule for a share's text, as their values use
from ..fmt import fmt_count, fmt_int
from ..table import empty_screen
from ..theme import STATUS
from ..verdict import dimension_marks
from ..widgets import BADGES

if TYPE_CHECKING:
    from ...ingest.insights import InsightsView
    from ...metrics.checks import CheckResult, DimensionTrend, HabitsView, Info
    from ..theme import Theme

CAPTION = "cost = API-equivalent at list price"
DOCS = "https://code.claude.com/docs/en/"  # every link of checks.toml is a page under it
EMPTY = "No Claude Code sessions in this period."
LABEL = 12  # 'Verdict     '
BADGE = 7  # '▲ WATCH'
GAP = 2
ID = 2  # 'A3'
DIMENSION = max(map(cell_len, DIMENSIONS))  # 'autonomy'
FINDING = 36  # the most a strength's or an opportunity's finding takes, as in the overview's column
VALUE = 24  # the most a check's value takes in the details
MIN_TEXT = 12  # a target or an advice is left out of a line when fewer cells are left for it
INSIGHTS = (("outcome", "outcome"), ("helpfulness", "helpfulness"), ("satisfaction", "satisfaction"),
            ("session type", "session_type"), ("success", "primary_success"), ("friction", "friction"))  # row, field


def render_habits(view: HabitsView, theme: Theme, *, width: int, compact: bool = False, hint: str | None = None,
                  insights: InsightsView | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; for a period without a
    session, a message that says so and the `hint` of what to try. With `insights` (--insights), how /insights
    judged the period's sessions comes last, in one line when `compact`."""
    if view.empty:
        return empty_screen(f"Habits · {view.label}", EMPTY, hint, theme)
    title = _title(view, theme, width, compact)
    verdict = _verdict(view, theme, width)
    listed = [*view.strengths, *view.opportunities]
    dimension = max((cell_len(result.dimension) for result in listed), default=DIMENSION)
    finding = min(FINDING, max((cell_len(_finding(result)) for result in listed), default=0))
    strengths = _strengths(view, theme, width, dimension, finding)
    opportunities = _opportunities(view, theme, width, dimension, finding, below=not compact)
    trend = _trend(view, theme, width)
    if compact:
        pointer = Text(f"The {len(view.results)} checks in detail: ccs stat habits without --compact",
                       style=theme.muted, no_wrap=True, overflow="ellipsis")
        judged = [] if insights is None else [_insights_line(insights, theme, width)]
        return Group(*title, *verdict, *strengths, *opportunities, *trend, *judged, pointer)
    sections = [section for section in (strengths, opportunities, trend, _details(view, theme, width),
                                         _info(view, theme, width),
                                         [] if insights is None else _insights(insights, view, theme, width))
                if section]
    return Group(*title, *verdict, *(line for section in sections for line in (Text(), *section)))


def _title(view: HabitsView, theme: Theme, width: int, compact: bool) -> list[Text]:
    """'Habits · <period>' in bold and what the dollars are: on the same line when it fits, else on the next one;
    when `compact` has no row to spare, the period is cut short to make room."""
    title = Text.assemble((f"Habits · {view.label}", "bold"), no_wrap=True, overflow="ellipsis")
    caption = f" · {CAPTION}"
    if title.cell_len + len(caption) > width:
        if not compact:
            return [title, Text(CAPTION, style=theme.muted, no_wrap=True, overflow="ellipsis")]
        title.truncate(max(1, width - len(caption)), overflow="ellipsis")
    title.append(caption, style=theme.muted)
    return [title]


def _verdict(view: HabitsView, theme: Theme, width: int) -> list[Text]:
    """'Verdict     limits ▲ · quality ✗ · autonomy ✓ · spend ▲': each dimension's mark, going on to a second line
    when the width is short."""
    marks = dimension_marks((dim.dimension, dim.status) for dim in view.dimensions)
    lines = [Text("Verdict".ljust(LABEL), no_wrap=True, overflow="ellipsis")]
    for mark in marks:
        line = lines[-1]
        if line.cell_len > LABEL and line.cell_len + 3 + mark.cell_len > width:
            line = Text(" " * LABEL, no_wrap=True, overflow="ellipsis")
            lines.append(line)
        elif line.cell_len > LABEL:
            line.append(" · ")
        line.append_text(mark)
    return lines


def _strengths(view: HabitsView, theme: Theme, width: int, dimension: int, finding: int) -> list[Text]:
    """'Strengths', then a row for each: its badge, dimension, finding and what it means, cut with '…' when the
    width is short. Nothing under --no-advice."""
    if not view.advice:
        return []
    if not view.strengths:
        return [_heading("Strengths", "none in this period", theme)]
    room = width - BADGE - dimension - finding - 3 * GAP
    return [_heading("Strengths", None, theme),
            *(_row(result, width, dimension, finding, room) for result in view.strengths)]


def _opportunities(view: HabitsView, theme: Theme, width: int, dimension: int, finding: int, *,
                   below: bool) -> list[Text]:
    """'Opportunities', then a row for each: its badge, dimension, finding and the one thing to do, when every one
    fits there whole. With `below`, the lines under it give the thing to do when its row did not, the share of
    usage it is about and its page of the docs, going on to another line at a ' · ' rather than being cut. Nothing
    under --no-advice."""
    if not view.advice:
        return []
    if not view.opportunities:
        return [_heading("Opportunities", "none worth advising", theme)]
    room = width - BADGE - dimension - finding - 3 * GAP
    inline = all(cell_len(result.advice) <= room for result in view.opportunities)
    lines = [_heading("Opportunities", None, theme)]
    for result in view.opportunities:
        lines.append(_row(result, width, dimension, finding, room if inline else 0))
        if below:
            parts = [*([] if inline else [result.advice]), f"{_share(result.impact)[1]} of usage"]
            lines += _flowed(parts, _page(result.link), BADGE + dimension + 2 * GAP, theme, width)
    return lines


def _row(result: CheckResult, width: int, dimension: int, finding: int, room: int) -> Text:
    """A result's badge, dimension and 'title: value', then its advice in `room` cells when that is MIN_TEXT or
    more."""
    cells: list[tuple[Text | str, int]] = [(_badge(result.status), BADGE), (result.dimension, dimension),
                                           (_finding(result), finding)]
    if room >= MIN_TEXT:
        cells.append((result.advice, room))
    return _cells(cells, width)


def _trend(view: HabitsView, theme: Theme, width: int) -> list[Text]:
    """Each dimension's badge, the one it had in the previous period and whether it is better, the same or worse;
    when the transcripts do not cover all of the previous period, a line that says so instead."""
    heading = _heading("Trend", f"against the {view.previous_label}", theme)
    if not view.covered:
        return [heading, Text("n/a: the transcripts do not cover all of it", style=theme.muted, no_wrap=True,
                              overflow="ellipsis")]
    return [heading, *(_trend_row(dim, width) for dim in view.dimensions)]


def _trend_row(dim: DimensionTrend, width: int) -> Text:
    """'limits    ✓ GOOD   was ✗ FIX    better'."""
    was = Text.assemble("was ", _badge(dim.previous or "na"))
    return _cells([(dim.dimension, DIMENSION), (_badge(dim.status), BADGE), (was, 4 + BADGE), (dim.trend or "n/a", 6)],
                  width)


def _details(view: HabitsView, theme: Theme, width: int) -> list[Text]:
    """'Checks' and the docs the pages are under, then each check: its badge, id, title and value, and its target
    when every target fits on that line whole; then, muted and laid out as _flowed does, the target when it did not,
    the advice and the page of the docs. Under --no-advice there is neither advice nor page."""
    if not view.results:
        return []
    value = min(VALUE, max(cell_len(result.value_text) for result in view.results))
    title = max(cell_len(result.title) for result in view.results)
    title = max(1, min(title, width - BADGE - ID - value - 3 * GAP))  # a title gives way before a value
    room = width - BADGE - ID - title - value - 4 * GAP
    inline = all(cell_len(_target(result)) <= room for result in view.results)
    lines = [_heading("Checks", f"docs pages under {DOCS}" if view.advice else None, theme)]
    for result in view.results:
        cells: list[tuple[Text | str, int]] = [(_badge(result.status), BADGE), (result.id, ID),
                                               (result.title, title), (result.value_text, value)]
        if inline:
            cells.append((_target(result), room))
        lines.append(_cells(cells, width))
        parts = [*([] if inline else [_target(result)]), *([result.advice] if view.advice else [])]
        lines += _flowed(parts, _page(result.link) if view.advice else None, BADGE + ID + 2 * GAP, theme, width)
    return lines


def _info(view: HabitsView, theme: Theme, width: int) -> list[Text]:
    """'Info', then each figure: its id, title and value, whose parts go on to another line at a ' · ' when the
    width is short; then its pointer and page, muted and laid out as _flowed does (but under --no-advice)."""
    if not view.info:
        return []
    title = max(cell_len(figure.title) for figure in view.info)
    lines = [_heading("Info", "figures without a status", theme)]
    for figure in view.info:
        lines += _figure(figure, title, width)
        if view.advice:
            lines += _flowed([figure.advice], _page(figure.link), ID + GAP, theme, width)
    return lines


def _figure(figure: Info, title: int, width: int) -> list[Text]:
    """'F1  work rhythm        20 of 30 days · longest streak 6 · …', the value's parts going on to lines indented
    under the value when the next does not fit; a part wider than a line is cut with '…'."""
    gap = " " * GAP
    return _parts(f"{figure.id.ljust(ID)}{gap}{figure.title.ljust(title)}{gap}", figure.value_text.split(" · "),
                  ID + title + 2 * GAP, width)


def _insights(insights: InsightsView, view: HabitsView, theme: Theme, width: int) -> list[Text]:
    """'Insights · /insights judged 120 of 180 sessions', then a row for each field with a value: its name, then each
    value and its count ('wrong approach 30'), the outcome's share fully or mostly achieved first, laid out as a
    figure's parts are; then, muted and laid out as _flowed does, that these are a model's estimates and, while
    /insights has not judged every session, how to judge the rest (but under --no-advice)."""
    lines = [_heading("Insights", f"/insights judged {_judged(insights)}", theme)]
    if not insights.judged:
        return lines + (_flowed(["run /insights in Claude Code to judge them"], None, 0, theme, width)
                        if view.advice else [])
    label = max(cell_len(row) for row, _ in INSIGHTS)
    for row, field in INSIGHTS:
        counts: dict[str, int] = getattr(insights, field)
        parts = [f"{value.replace('_', ' ')} {fmt_int(times)}" for value, times in counts.items()]
        if field == "outcome" and insights.achieved is not None:
            parts.insert(0, f"{_share(insights.achieved)[1]} fully or mostly achieved")
        if parts:
            lines += _parts(f"{row.ljust(label)}{' ' * GAP}", parts, label + GAP, width)
    notes = ["a model's estimates, of the sessions /insights analysed"]
    if view.advice and insights.judged < insights.sessions:
        notes.append("run /insights in Claude Code to judge the newer ones")
    return lines + _flowed(notes, None, 0, theme, width)


def _insights_line(insights: InsightsView, theme: Theme, width: int) -> Text:
    """'Insights · 86% fully or mostly achieved · /insights judged 120 of 180 sessions': the section in one line for
    --compact. When the width is short, the end says '120 of 180 judged' instead, and so keeps its numbers from 60
    columns up; below that, the line is cut with '…'."""
    achieved = "" if insights.achieved is None else f" · {_share(insights.achieved)[1]} fully or mostly achieved"
    judged = f" · /insights judged {_judged(insights)}"
    if cell_len(f"Insights{achieved}{judged}") > width:
        judged = f" · {_judged(insights, short=True)} judged"
    line = Text.assemble(("Insights", "bold"), achieved, (judged, theme.muted), no_wrap=True, overflow="ellipsis")
    line.truncate(width, overflow="ellipsis")
    return line


def _judged(insights: InsightsView, *, short: bool = False) -> str:
    """'120 of 180 sessions', or 'none of 180 sessions'; '120 of 180' when `short`."""
    judged = fmt_int(insights.judged) if insights.judged else "none"
    return f"{judged} of {fmt_int(insights.sessions) if short else fmt_count(insights.sessions, 'session')}"


def _parts(head: str, parts: Sequence[str], indent: int, width: int) -> list[Text]:
    """`head`, then the parts apart by ' · ', each going on to a line of its own, indented by `indent` cells, when it
    does not fit on the line before; a part wider than a line is cut with '…'."""
    lines = [Text(head, no_wrap=True, overflow="ellipsis")]
    for part in parts:
        line = lines[-1]
        if line.cell_len > indent and line.cell_len + 3 + cell_len(part) > width:
            line = Text(" " * indent, no_wrap=True, overflow="ellipsis")
            lines.append(line)
        elif line.cell_len > indent:
            line.append(" · ")
        line.append(part)
    return lines


def _cells(cells: Sequence[tuple[Text | str, int]], width: int) -> Text:
    """One line of cells, GAP apart, each cut ('…') or padded to its width, and the line cut at `width`. A cell is
    taken as it is written, never as markup."""
    line = Text(no_wrap=True, overflow="ellipsis")
    for n, (cell, size) in enumerate(cells):
        text = cell.copy() if isinstance(cell, Text) else Text(cell)
        text.truncate(size, overflow="ellipsis", pad=True)
        line.append(" " * GAP if n else "")
        line.append_text(text)
    line.rstrip()
    line.truncate(width, overflow="ellipsis")
    return line


def _flowed(parts: Sequence[str], page: str | None, indent: int, theme: Theme, width: int) -> list[Text]:
    """The parts that are not empty, then `page`, muted, after `indent` cells, joined by ' · ' and going on to
    another line so indented when the next does not fit whole; a part longer than a line goes on at a space. Only a
    word longer than a line is cut with '…'; the page is left out rather than cut, as one cut short leads nowhere."""
    room = width - indent
    lines: list[str] = []
    for part in (part for part in parts if part):
        if lines and cell_len(lines[-1]) + 3 + cell_len(part) <= room:
            lines[-1] += f" · {part}"
        else:
            lines += _words(part, room)
    if page and lines and cell_len(lines[-1]) + 3 + cell_len(page) <= room:
        lines[-1] += f" · {page}"
    elif page and cell_len(page) <= room:
        lines.append(page)
    flowed = [Text(" " * indent + line, style=theme.muted, no_wrap=True, overflow="ellipsis") for line in lines]
    for line in flowed:
        line.truncate(width, overflow="ellipsis")
    return flowed


def _words(text: str, room: int) -> list[str]:
    """`text` in lines of `room` cells at most, broken at spaces; a word longer than that has a line of its own."""
    lines: list[str] = []
    for word in text.split():
        if lines and cell_len(lines[-1]) + 1 + cell_len(word) <= room:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def _heading(name: str, note: str | None, theme: Theme) -> Text:
    """'<name>' in bold, then ' · <note>' muted when there is one; cut with '…' rather than wrapped."""
    return Text.assemble((name, "bold"), (f" · {note}" if note else "", theme.muted), no_wrap=True,
                         overflow="ellipsis")


def _badge(status: str) -> Text:
    """'▲ WATCH': the glyph in the status colour, the word in the text's."""
    glyph, word = BADGES[status]
    return Text.assemble((glyph, STATUS[status]), f" {word}")


def _finding(result: CheckResult) -> str:
    """What a check found, as the overview writes it: 'max effort: 72% of usage'."""
    return f"{result.title}: {result.value_text}"


def _target(result: CheckResult) -> str:
    """'target under 10% of usage'."""
    return f"target {result.target_text}"


def _page(link: str | None) -> str | None:
    """A link's page under DOCS, such as 'costs#plan-usage-breakdown'; a link elsewhere whole; None for none."""
    return None if link is None else link.removeprefix(DOCS)
