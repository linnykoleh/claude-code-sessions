"""The screens of `ccstat project` and `ccstat session`: one project, or one session, in detail.

A project: the title (the project, the period and what the dollars are) and its folder; a line each for its cost
(its share of all projects, the change against the previous period and the cost per active day), sessions, tokens,
code and context; its cost of each day; its costliest sessions with the ids that `ccstat session` takes; the models'
shares of its cost; its tool calls; and the verdict of the habit checks on the project alone, with the results to act
on first.

A session: the title (its title and what the dollars are) and its id, project, branches and version of Claude Code;
a line each for its time, cost, tokens, context, code and its cost against Claude Code's own (cost-state); its cost
of each hour, with the first and last hour under the columns; its main thread, subagents and workflows apart, each
with a bar of its share of the cost; the split of its cost by kind of token; and its tool calls, with the most called
tools.

Nothing wraps. A line of figures that does not fit goes on to another line at a ' · ', under the figures; with
--compact, which fits a 24-row terminal, the parts that do not fit are left out instead, the charts are a row
shorter and the tables keep fewer rows. A chart keeps the newest days or hours that fit and says so; a table drops
columns by priority, and the project's sessions keep their ids to the last."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from operator import itemgetter
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.console import Group, RenderableType
from rich.constrain import Constrain
from rich.table import Table
from rich.text import Text

from ...text import clean
from ..fmt import DASH, fmt_count, fmt_day, fmt_delta, fmt_duration, fmt_int, fmt_pct, fmt_tokens, fmt_usd
from ..table import MINUS, Column, empty_screen, fit_columns, layout_table, lines_columns
from ..theme import STATUS
from ..widgets import BADGES, Badge, Bar, ColumnChart

if TYPE_CHECKING:
    from ...metrics.checks import Verdict
    from ...metrics.code import CodeView
    from ...metrics.detail import ProjectDetail, SessionDetail, ThreadRow
    from ...metrics.sessions import SessionRow
    from ...metrics.tools import ToolsView
    from ..theme import Theme

CAPTION = "cost = API-equivalent at list price"
LABEL = 12  # the labels in front of the lines of figures: 'Cost', 'Sessions', 'Cost-state'…
MIN_PART = 12  # --compact: the cells the title's last part needs to stay, cut short ('last 30 days')
CHART_ROWS = {False: 4, True: 3}  # the cost of each day or hour, by --compact
SESSIONS = {False: 8, True: 3}  # the project's sessions listed, by --compact
RESULTS = {False: 3, True: 2}  # the verdict's results listed, by --compact
TOOLS = 6  # the session's most called tools, without --compact
MOST_CALLED = 3  # the tools that the project's line of tool calls names
BAR_WIDTH = 8
ID_LENGTH = 8  # as `ccstat sessions` shows the ids
UNTITLED = "(untitled)"
THREADS = {"main": "main thread", "subagent": "subagents", "workflow": "workflows"}
BADGE_WIDTH = 7  # '▲ WATCH'
FINDING_WIDTH = 36  # at most, for what a check found
MIN_ADVICE = 12  # a result's advice is left out when fewer cells are left for it
NO_PROJECT_HINT = "ccstat projects --period all lists every project."
NO_SESSION_HINT = "ccstat project <name> lists a project's sessions with their ids."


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
        *_figures("Models", [f"{m.model.removeprefix('claude-')} {_share(m.share)}" for m in view.models] or ["none"],
                  width, wrap=wrap),
        *_figures("Tools", [*_calls(view.tools), *_most_called(view.tools, MOST_CALLED)], width, wrap=wrap),
        *_verdict(view.verdict, theme, width, wrap=wrap, rows=RESULTS[compact]),
    )


def render_session_detail(view: SessionDetail, theme: Theme, *, width: int, compact: bool = False,
                          hint: str | None = None) -> RenderableType:
    """The screen for a terminal `width` columns wide, in 24 rows at most when `compact`; when no session's id
    begins as asked, or the session has neither a response nor a prompt in the period, a message that says so and
    what to try (`hint`)."""
    if view.session_id is None:
        return empty_screen(f"Session · {view.label}", f"No session id begins with {view.query!r}.", NO_SESSION_HINT,
                            theme)
    row = view.row
    if view.empty or row is None:
        return empty_screen(f"Session {clean(view.session_id)} · {view.label}",
                            "No response or prompt of this session in this period.", hint, theme)
    wrap = not compact
    tokens = view.tokens
    facts = [view.session_id, row.project, *([f"branch {', '.join(view.branches)}"] if view.branches else []),
             *([] if view.version is None else [f"Claude Code {view.version}"])]
    delegated = any(thread.turns for thread in view.threads if thread.kind != "main")
    cost = [Text(fmt_usd(row.cost.usd, partial=row.cost.partial), style="bold"),
            *([f"{fmt_pct(row.delegated_share)} by agents"] if delegated and row.delegated_share is not None else [])]
    composition = [fmt_tokens(tokens.total), f"input {fmt_tokens(tokens.input)}", f"output {fmt_tokens(tokens.output)}",
                   f"cache write {fmt_tokens(tokens.cache_write)}", f"cache read {fmt_tokens(tokens.read)}"]
    mix = [f"{kind} {_share(share)}" for kind, share in view.spend_mix if share > 0]  # as the overview's line
    return Group(
        *_title(["Session", row.title or UNTITLED], theme, width, compact),
        *_flowed([Text(fact, style=theme.muted) for fact in facts], width, wrap=wrap),
        *_figures("Time", _time(row), width, wrap=wrap),
        *_figures("Cost", cost, width, wrap=wrap),
        *_figures("Tokens", composition, width, wrap=wrap),
        *_figures("Context", _context(view, row), width, wrap=wrap),
        *_figures("Code", _code(view.code, theme), width, wrap=wrap),
        *_figures("Cost-state", _ledger(view, theme), width, wrap=wrap),
        *_hours_chart(view.hourly_cost, row.cost.partial, theme, width, CHART_ROWS[compact]),
        _threads(view.threads, theme, width),
        *([] if compact or not view.tools.agent_types else _figures(
            "Subagents", [f"{name} {fmt_int(count)}" for name, count in view.tools.agent_types], width, wrap=wrap)),
        *(_figures("Spend by", mix, width, wrap=wrap) if mix else []),
        *_figures("Tools", [*_calls(view.tools), *(_most_called(view.tools) if compact else [])], width, wrap=wrap),
        *([] if compact else _tools_table(view.tools, theme, width)),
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
    as a table's cell is (ccstat.text.clean), one character for one, so that its styles stay where they were."""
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


def _share(share: float | None) -> str:
    """'61%', '<1%' for a share that rounds to nothing, 'n/a' for none."""
    text = fmt_pct(share)
    return "<1%" if text == "0%" and share else text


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


def _time(row: SessionRow) -> list[str]:
    """'Dec 2 17:50 – 23:09 · 5h19 · 13 prompts · opus-5-5': from its first response or prompt in the period to its
    last, the day of the end only when it is another."""
    start = row.started
    end = datetime.fromtimestamp(start.timestamp() + row.duration, start.tzinfo)
    until = f"{end:%H:%M}" if end.date() == start.date() else f"{fmt_day(end.date())} {end:%H:%M}"
    return [f"{fmt_day(start.date())} {start:%H:%M} – {until}", fmt_duration(row.duration),
            fmt_count(row.prompts, "prompt"), *([] if row.model is None else [row.model.removeprefix("claude-")])]


def _context(view: SessionDetail, row: SessionRow) -> list[str]:
    """'peak 46% of window · 57 turns · median 148K · 2 compactions: auto at 612K, manual at 640K'."""
    context = view.context
    if not context.turns:
        return ["no turns in this period"]
    compactions = context.compactions
    text = fmt_count(len(compactions), "compaction") if compactions else "no compactions"
    if 0 < len(compactions) <= 3:
        text += ": " + ", ".join(trigger if tokens is None else f"{trigger} at {fmt_tokens(tokens)}"
                                 for _, trigger, tokens in compactions)
    return [f"peak {fmt_pct(row.ctx_peak)} of window", fmt_count(context.turns, "turn"),
            f"median {fmt_tokens(context.median_context)}", text]


def _ledger(view: SessionDetail, theme: Theme) -> list[str | Text]:
    """'Claude Code $7.80 · ccstat $7.44 · ratio 0.95 · lines the same': the session's cost and lines as ccstat
    counts them against Claude Code's last cost-state; why there is no comparison when there is none."""
    ledger = view.ledger
    if ledger is None:
        return [f"not compared: {view.ledger_note}"]
    parts: list[str | Text] = [f"Claude Code {fmt_usd(ledger.ledger)}",
                               f"ccstat {fmt_usd(ledger.ours.usd, partial=ledger.ours.partial)}",
                               f"ratio {DASH if ledger.ratio is None else f'{ledger.ratio:.2f}'}"]
    if ledger.lines_ledger is not None:
        if ledger.lines_ledger == ledger.lines_ours:
            parts.append("lines the same")
        else:
            added, removed = ledger.lines_ledger
            parts.append(Text.assemble("Claude Code's lines ", (f"+{fmt_int(added)}", theme.added), " ",
                                       (f"{MINUS}{fmt_int(removed)}", theme.removed)))
    return parts


# The charts


def _days_chart(daily: Sequence[tuple[date, float | None]], partial: bool, theme: Theme, width: int,
                rows: int) -> list[RenderableType]:
    """'Cost per day · peak $5.10 on Nov 22', then a column per day, the scale cut at the 95th percentile. The chart
    keeps the newest days that fit, and the heading speaks of those. `partial`: a model without a price was used, so
    the peak is a lower bound."""
    if all(usd is None for _, usd in daily):
        return [_heading("Cost per day", ["no data"], theme, width)]
    chart = ColumnChart(daily, height=rows, theme=theme, value_fmt=lambda usd: fmt_usd(usd, whole=True))
    drawn = daily[len(daily) - min(len(daily), max(0, width - chart.label_width - 2)):]  # as ColumnChart keeps them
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


def _hours_chart(hourly: Sequence[tuple[datetime, float]], partial: bool, theme: Theme, width: int,
                 rows: int) -> list[RenderableType]:
    """'Cost per hour · peak $2.10 at Dec 2 18:00', a column per hour on a scale up to the peak, and the first and
    last hour drawn under the columns. The chart keeps the newest hours that fit, and the heading says so.
    `partial`: a model without a price was used, so the peak is a lower bound."""
    if not hourly:
        return [_heading("Cost per hour", ["no responses"], theme, width)]
    chart = ColumnChart(hourly, height=rows, theme=theme, value_fmt=lambda usd: fmt_usd(usd, whole=True),
                        cap_percentile=100.0)  # a handful of hours: the peak is the scale, no column is cut
    drawn = hourly[len(hourly) - min(len(hourly), max(0, width - chart.label_width - 2)):]
    hour, peak = max(drawn, key=itemgetter(1))
    notes = [f"peak {fmt_usd(peak, partial=partial)} at {fmt_day(hour.date())} {hour:%H:%M}" if peak > 0
             else _nothing(partial)]
    if len(drawn) < len(hourly):
        notes.append(f"the newest {fmt_count(len(drawn), 'hour')}")
    return [_heading("Cost per hour", notes, theme, width), Constrain(chart, width),
            _hour_axis(drawn, chart.label_width + 2, theme)]


def _nothing(partial: bool) -> str:
    """What a chart without a cost above zero says: that nothing was spent, or that its model has no price."""
    return "no price for its model" if partial else "nothing spent"


def _hour_axis(drawn: Sequence[tuple[datetime, float]], indent: int, theme: Theme) -> Text:
    """The first hour drawn under the first column and the last under the last; when the columns are too few for
    both, the two as a range from the first column ('17:00 – 23:00'), and a single hour alone. A span over midnight
    names the days."""
    first, last = drawn[0][0], drawn[-1][0]
    days = first.date() != last.date()
    left, right = (f"{fmt_day(hour.date())} {hour:%H:%M}" if days else f"{hour:%H:%M}" for hour in (first, last))
    if len(drawn) == 1:
        return _muted(" " * indent + left, theme)
    if len(drawn) >= len(left) + 1 + len(right):
        return _muted(" " * indent + left + right.rjust(len(drawn) - len(left)), theme)
    return _muted(f"{' ' * indent}{left} – {right}", theme)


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


def _threads(threads: Sequence[ThreadRow], theme: Theme, width: int) -> Table:
    """The main thread and each kind of agent that answered: its agents, turns, tokens, cost and share of the cost
    with a bar of it. When the width is short, the bar goes first, then the tokens, the turns and the agents."""
    shown = [thread for thread in threads if thread.turns or thread.kind == "main"]
    columns = [
        Column.of("Thread", [_thread(thread) for thread in shown]),
        Column.of("Agents", [DASH if t.kind == "main" else fmt_int(t.agents) for t in shown], right=True, drop=4),
        Column.of("Turns", [fmt_int(t.turns) for t in shown], right=True, drop=3),
        Column.of("Tokens", [fmt_tokens(t.tokens) for t in shown], right=True, drop=2),
        Column.of("Cost", [fmt_usd(t.cost.usd, partial=t.cost.partial) for t in shown], right=True),
        Column.of("Share", [_share(t.share) for t in shown], right=True),
        Column("", [Bar(t.share or 0.0, 1.0, BAR_WIDTH, style=theme.accent) for t in shown], BAR_WIDTH, drop=1),
    ]
    return layout_table(fit_columns(columns, width), width, theme)


def _thread(thread: ThreadRow) -> str:
    name = THREADS.get(thread.kind, thread.kind)
    return f"{name} · {fmt_count(thread.runs, 'run')}" if thread.runs else name


def _tools_table(tools: ToolsView, theme: Theme, width: int) -> list[Table]:
    """The most called tools, TOOLS at most: their calls, errors, error rate and denials. When the width is short,
    the denials go first, then the errors."""
    rows = tools.tools[:TOOLS]
    if not rows:
        return []
    columns = [
        Column.of("Tool", [row.name for row in rows], narrowest=10),
        Column.of("Calls", [fmt_int(row.calls) for row in rows], right=True),
        Column.of("Errors", [fmt_int(row.errors) for row in rows], right=True, drop=2),
        Column.of("Error rate", [fmt_pct(row.error_rate, 1) for row in rows], right=True),
        Column.of("Denied", [fmt_int(row.denials) for row in rows], right=True, drop=1),
    ]
    return [layout_table(fit_columns(columns, width), width, theme)]


# The verdict


def _verdict(verdict: Verdict | None, theme: Theme, width: int, *, wrap: bool, rows: int) -> list[RenderableType]:
    """'Verdict     limits ✗ · quality ▲ · autonomy ✓ · spend ▲', then the first `rows` results to act on, a row
    each: the badge, the dimension, what was found and, when there is room, what to do. Nothing without a verdict."""
    if verdict is None:
        return []
    marks = [Text.assemble(f"{dimension} ", (BADGES[status][0], STATUS[status]))
             for dimension, status in verdict.dims.items()]
    lines: list[RenderableType] = [*_figures("Verdict", marks, width, wrap=wrap)]
    results = verdict.top[:rows]
    if not results:
        return lines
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
    return [*lines, table]
