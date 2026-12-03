"""The screen of `ccs stat project`, and of Enter on a project in the window: one project in detail.

The title (the project, the period and what the dollars are) and its folder; a line each for its cost (its share of
all projects, the change against the previous period and the cost per active day), sessions, tokens, code and
context; its cost of each day; its costliest sessions with their ids; the models' shares of its cost; its tool calls;
and the verdict of the habit checks on the project alone, with the results to act on first.

Nothing wraps. A line of figures that does not fit goes on to another line at a ' · ', under the figures; with
--compact, which fits a 24-row terminal, the parts that do not fit are left out instead, the chart is a row shorter
and the tables keep fewer rows. The chart keeps the newest days that fit and says so; a table drops columns by
priority, and the project's sessions keep their ids to the last."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from operator import itemgetter
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.constrain import Constrain
from rich.text import Text

from ...text import clean
from ..fmt import DASH, fmt_count, fmt_day, fmt_delta, fmt_duration, fmt_int, fmt_pct, fmt_share, fmt_tokens, fmt_usd
from ..table import MINUS, Column, empty_screen, fit_columns, layout_table, lines_columns
from ..verdict import dimension_marks, results_table
from ..widgets import ColumnChart

if TYPE_CHECKING:
    from ...metrics.checks import Verdict
    from ...metrics.code import CodeView
    from ...metrics.detail import ProjectDetail
    from ...metrics.sessions import SessionRow
    from ...metrics.tools import ToolsView
    from ..theme import Theme

CAPTION = "cost = API-equivalent at list price"
LABEL = 12  # the labels in front of the lines of figures: 'Cost', 'Sessions', 'Tokens'…
MIN_PART = 12  # --compact: the cells the title's last part needs to stay, cut short ('last 30 days')
CHART_ROWS = {False: 4, True: 3}  # the cost of each day, by --compact
SESSIONS = {False: 8, True: 3}  # the project's sessions listed, by --compact
RESULTS = {False: 3, True: 2}  # the verdict's results listed, by --compact
MOST_CALLED = 3  # the tools that the project's line of tool calls names
ID_LENGTH = 8  # the first characters of a session's id
UNTITLED = "(untitled)"
NO_PROJECT_HINT = "ccs stat projects --period all lists every project."


def render_project_detail(view: ProjectDetail, theme: Theme, *, width: int, compact: bool = False,
                          hint: str | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; when no project matches
    the name, or the project has no activity in the period, a message that says so and what to try (`hint`)."""
    if view.project is None:
        asked = "the name given" if view.query is None else repr(view.query)
        return empty_screen(f"Project · {view.label}", f"No project matches {asked}.", NO_PROJECT_HINT, theme)
    row = view.row
    if view.empty or row is None:
        return empty_screen(f"Project · {view.project} · {view.label}", "No activity in this project in this period.",
                            hint, theme)
    wrap = not compact
    tokens = view.tokens
    per_day = view.cost_per_active_day
    cost = [Text(fmt_usd(row.cost.usd, partial=row.cost.partial), style="bold"),
            f"{fmt_pct(row.share)} of all projects", f"{fmt_delta(view.cost_delta)} vs prev",
            *([] if per_day is None else [f"{fmt_usd(per_day.usd, partial=per_day.partial)} per active day"])]
    sessions = [fmt_int(row.sessions), fmt_count(view.prompts, "prompt"), fmt_count(view.active_days, "active day")]
    context = ["p90 peak n/a" if row.ctx_p90 is None else f"p90 peak {fmt_pct(row.ctx_p90)} of window",
               *([] if view.long_turns is None else [f"{fmt_pct(view.long_turns)} of turns over 200K"])]
    models = [f"{m.model.removeprefix('claude-')} {fmt_share(m.share)}" for m in view.models] or ["none"]
    return Group(
        *_title(["Project", view.project, view.label], theme, width, compact),
        *([] if compact or view.path is None else [_muted(view.path, theme)]),
        *_figures("Cost", cost, width, wrap=wrap),
        *_figures("Sessions", sessions, width, wrap=wrap),
        *_figures("Tokens", [fmt_tokens(tokens.total), f"{fmt_pct(tokens.cache_share)} from cache"], width, wrap=wrap),
        *_figures("Code", _code(view.code, theme), width, wrap=wrap),
        *_figures("Context", context, width, wrap=wrap),
        *_days_chart(view.daily_cost, row.cost.partial, theme, width, CHART_ROWS[compact]),
        *_sessions(view.sessions, theme, width, SESSIONS[compact]),
        *_figures("Models", models, width, wrap=wrap),
        *_figures("Tools", [*_calls(view.tools), *_most_called(view.tools, MOST_CALLED)], width, wrap=wrap),
        *_verdict(view.verdict, theme, width, wrap=wrap, rows=RESULTS[compact]),
    )


# The lines


def _title(parts: Sequence[str], theme: Theme, width: int, compact: bool) -> list[Text]:
    """The parts in bold and what the dollars are, muted, joined by ' · ': going on to another line at a ' · ' when
    the next part does not fit. With `compact`, on one line: the last part is cut short to leave room for the
    caption, or left out when fewer than MIN_PART cells would be left of it, but for the first two (the screen and
    what it shows)."""
    if compact:
        caption = f" · {CAPTION}"
        kept = list(parts)
        while len(kept) > 2 and cell_len(" · ".join(kept[:-1])) + 3 + MIN_PART + len(caption) > width:
            kept.pop()
        title = Text(clean(" · ".join(kept)), style="bold", no_wrap=True, overflow="ellipsis")
        title.truncate(max(1, width - len(caption)), overflow="ellipsis")
        title.append(caption, style=theme.muted)
        return [title]
    return _flowed([*(Text(part, style="bold") for part in parts), Text(CAPTION, style=theme.muted)], width,
                   wrap=True)


def _flowed(parts: Sequence[Text], width: int, *, wrap: bool, indent: int = 0) -> list[Text]:
    """The parts joined by ' · ' after `indent` blank cells, the first part on the first line. A part that does not
    fit goes on to another line, indented as far, with `wrap`; without, it is left out, and the parts after it too.
    A part wider than a line is cut with '…'. Ids, versions and names come from transcripts, so each part is cleaned
    as a table's cell is (ccs.stat.text.clean), one character for one, so that its styles stay where they were."""
    lines = [Text(" " * indent, no_wrap=True, overflow="ellipsis")]
    for part in parts:
        part = part.copy()
        part.plain = clean(part.plain)
        line = lines[-1]
        started = line.cell_len > indent
        if started and line.cell_len + 3 + part.cell_len > width:
            if not wrap:
                break
            line = Text(" " * indent, no_wrap=True, overflow="ellipsis")
            lines.append(line)
        elif started:
            line.append(" · ")
        line.append_text(part)
    return lines


def _figures(label: str, parts: Sequence[str | Text], width: int, *, wrap: bool) -> list[Text]:
    """'Cost        $26.88 · 38% of all projects · …': the label in LABEL cells, then the parts as _flowed lays them
    out, a line that goes on indented under the figures."""
    lines = _flowed([part if isinstance(part, Text) else Text(part) for part in parts], width, wrap=wrap,
                    indent=LABEL)
    lines[0] = Text(label.ljust(LABEL), no_wrap=True, overflow="ellipsis") + lines[0][LABEL:]
    return lines


def _heading(name: str, notes: Sequence[str], theme: Theme, width: int) -> Text:
    """'<name> · <note> · <note>', the notes muted: those that fit, in their order."""
    line = Text(name, no_wrap=True, overflow="ellipsis")
    for note in notes:
        if line.cell_len + 3 + cell_len(note) > width:
            break
        line.append(f" · {note}", style=theme.muted)
    return line


def _muted(text: str, theme: Theme) -> Text:
    return Text(text, style=theme.muted, no_wrap=True, overflow="ellipsis")


def _code(code: CodeView, theme: Theme) -> list[str | Text]:
    """'+523 −55 lines · 31 files (12 new) · 4 commits · 3 pushes · 1 PR', the lines in their colours."""
    lines = Text.assemble((f"+{fmt_tokens(code.lines_added)}", theme.added), " ",
                          (f"{MINUS}{fmt_tokens(code.lines_removed)}", theme.removed), " lines")
    files = f"{fmt_count(code.files_created + code.files_edited, 'file')} ({fmt_int(code.files_created)} new)"
    pushes = f"{fmt_int(code.pushes)} push{'' if code.pushes == 1 else 'es'}"
    prs = f"{fmt_int(code.prs)} PR{'' if code.prs == 1 else 's'}"
    return [lines, files, fmt_count(code.commits, "commit"), pushes, prs]


def _calls(tools: ToolsView) -> list[str]:
    """'412 calls in 9 tools · 13 errors (3.1%) · 2 denied': the error rate is of the calls with a result."""
    total = tools.total
    if not total.calls:
        return ["no tool calls"]
    return [f"{fmt_count(total.calls, 'call')} in {fmt_count(len(tools.tools), 'tool')}",
            f"{fmt_count(total.errors, 'error')} ({fmt_pct(total.error_rate, 1)})",
            f"{fmt_int(total.denials)} denied" if total.denials else "none denied"]


def _most_called(tools: ToolsView, top: int | None = None) -> list[str]:
    """'Bash 120', 'Edit 98'…: the first `top` tools (all without it), the most called first."""
    return [f"{row.name} {fmt_int(row.calls)}" for row in tools.tools[:top]]


# The charts


def _days_chart(daily: Sequence[tuple[date, float | None]], partial: bool, theme: Theme, width: int,
                rows: int) -> list[RenderableType]:
    """'Cost per day · peak $5.10 on Nov 22', then a column per day, the scale cut at the 95th percentile. The chart
    keeps the newest days that fit, and the heading speaks of those. `partial`: a model without a price was used, so
    the peak is a lower bound."""
    if all(usd is None for _, usd in daily):
        return [_heading("Cost per day", ["no data"], theme, width)]
    chart = ColumnChart(daily, height=rows, theme=theme, value_fmt=lambda usd: fmt_usd(usd, whole=True))
    drawn = daily[len(daily) - chart.kept(width):]
    known = [(day, usd) for day, usd in drawn if usd is not None]
    notes = []
    if known:
        day, peak = max(known, key=itemgetter(1))  # the first day of the peak
        notes.append(f"peak {fmt_usd(peak, partial=partial)} on {fmt_day(day)}" if peak > 0 else _nothing(partial))
    if len(drawn) < len(daily):
        notes.append(f"the newest {fmt_count(len(drawn), 'day')}")
    if len(known) < len(drawn):
        notes.append("blank = no data")
    return [_heading("Cost per day", notes, theme, width), Constrain(chart, width)]


def _nothing(partial: bool) -> str:
    """What the chart says without a cost above zero: that nothing was spent, or that its model has no price."""
    return "no price for its model" if partial else "nothing spent"


# The tables


def _sessions(rows: Sequence[SessionRow], theme: Theme, width: int, top: int) -> list[RenderableType]:
    """The heading and the costliest `top` sessions: start, title, model, time, prompts, cost, peak context, lines
    and the id. When the width is short, the model goes first, then the prompts, the context, the lines and the
    time, so that the title keeps 20 cells; the id stays."""
    shown = rows[:top]
    notes = [fmt_int(len(rows)) if len(shown) == len(rows) else f"the costliest {len(shown)} of {fmt_int(len(rows))}"]
    columns = [
        Column.of("Start", [f"{fmt_day(r.started.date())} {r.started:%H:%M}" for r in shown]),
        Column.of("Title", [Text(r.title) if r.title else Text(UNTITLED, style=theme.muted) for r in shown],
                  narrowest=20, cap=32),
        Column.of("Model", [r.model.removeprefix("claude-") if r.model else DASH for r in shown], drop=1),
        Column.of("Time", [fmt_duration(r.duration) for r in shown], right=True, drop=5),
        Column.of("Prompts", [fmt_int(r.prompts) for r in shown], right=True, drop=2),
        Column.of("Cost", [fmt_usd(r.cost.usd, partial=r.cost.partial) for r in shown], right=True),
        Column.of("Ctx", [fmt_pct(r.ctx_peak) for r in shown], right=True, drop=3),
        *lines_columns([r.lines_added for r in shown], [r.lines_removed for r in shown], theme, drop=4),
        Column.of("ID", [r.session_id[:ID_LENGTH] for r in shown]),
    ]
    return [_heading("Sessions", notes, theme, width), layout_table(fit_columns(columns, width), width, theme)]


# The verdict


def _verdict(verdict: Verdict | None, theme: Theme, width: int, *, wrap: bool, rows: int) -> list[RenderableType]:
    """'Verdict     limits ✗ · quality ▲ · autonomy ✓ · spend ▲', then the first `rows` results to act on as the
    overview draws them (render.verdict.results_table). Nothing without a verdict."""
    if verdict is None:
        return []
    marks = dimension_marks(verdict.dims.items())
    return [*_figures("Verdict", marks, width, wrap=wrap), *results_table(verdict, width, rows=rows)]
