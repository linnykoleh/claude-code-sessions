"""The HTML report of `ccs stat html`: the screens of ccs stat on one page, which a browser opens from a file.

What it shows. The view models of the screens, built by commands.html from one archive as each command builds its
own: the overview, time, projects, sessions, code, tools, context, habits and limits. The numbers are theirs, so they
are those of each command's --json; render.fmt formats them, and the lines of numbers are the screens' own text
helpers, so the page and the terminal say the same. The overview's section leaves out its calendar, top projects,
limits line and verdict, which the sections of time, projects, limits and habits show whole.

What it loads: nothing. The charts are SVG drawn here, the style is one <style> element that the page's
Content-Security-Policy admits by its hash, and there is no script, font, image or style attribute. No URL either:
the links go to the page's own sections, and the docs pages of the habit checks are named, not linked. Every text
from the archive (project names, titles, ids, the names of models, tools, servers, skills and agent types) is
escaped as it is written, in the text, the attributes and the tooltips alike.

How it draws, by the dataviz skill's method:
- Colours are the themes' (render.theme), as CSS custom properties of a light and a dark scheme: the categorical
  slots in their fixed order (model families, kinds of token and kinds of agent each keep their slot), the blue heat
  ramp, the status colours beside their glyph and word, and the diff green and red. The scheme follows the
  browser's, or the one --theme names. The surfaces and inks are the skill's chart chrome, as the themes' greys are.
- Thin marks: columns at most 24 wide with 4-pixel rounded ends and 2-pixel gaps over hairline grids, the cost of
  the costliest day written over its column; small columns in the tiles; thin segmented bars, with a table of the
  parts' names and shares as their legend.
- Every mark has a <title> tooltip; a day of a chart is a group whose whole height shows it. A tooltip is never the
  only way to a number: the charts of days and weeks have a table of their numbers folded under them in a
  <details>, a segmented bar has its legend's table, and a bar in a table stands beside its number.
- No data is not zero: a day without data has no mark and no axis under it, while a day of zero has the axis; in a
  calendar, a day of zero has a cell in the zero step and a day without data none."""

from __future__ import annotations

import base64
import hashlib
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING, NamedTuple

from .. import __version__
from ..metrics.checks import _share  # the checks' rule for a share's text, as the habits screen gives usage
from ..metrics.context import BINS, NEAR_FULL
from ..metrics.overview import CAPTION, TREND_KEYS
from ..metrics.timeview import LATE_HOUR
from .fmt import (
    DASH,
    MONTHS,
    fmt_count,
    fmt_day,
    fmt_delta,
    fmt_duration,
    fmt_int,
    fmt_metric,
    fmt_pct,
    fmt_share,
    fmt_tokens,
    fmt_usd,
)
from .screens.code import KINDS
from .screens.context import _cache_hits, _compactions, _long_turns, _rebuilds, _turns
from .screens.context import _pct as _share_text
from .screens.habits import DOCS, _finding, _page
from .screens.limits import NO_PERCENTAGES, RECORD_HINT, _hits_parts, _window_parts
from .screens.limits import _pct as _window_pct
from .screens.overview import HOT_CONTEXT, TOKEN_SLOTS
from .screens.projects import cost_per_session
from .screens.sessions import ID_LENGTH, UNTITLED
from .screens.time import NAMES, _amount, _stats
from .screens.tools import _calls_parts, _mcp_parts
from .table import MINUS
from .theme import CATEGORICAL, DARK, LIGHT, Theme
from .widgets import BADGES, WEEKDAYS, _Levels, _nice_ceil

if TYPE_CHECKING:
    from ..metrics.checks import CheckResult, DimensionTrend, HabitsView
    from ..metrics.code import CodeView
    from ..metrics.context import ContextView
    from ..metrics.limits import LimitsView
    from ..metrics.overview import Kpi, Overview
    from ..metrics.period import Period
    from ..metrics.projects import ProjectRow
    from ..metrics.sessions import SessionRow
    from ..metrics.timeview import TimeView
    from ..metrics.tools import ToolRow, ToolsView

SECTIONS = (("overview", "Overview"), ("time", "Time"), ("projects", "Projects"), ("sessions", "Sessions"),
            ("code", "Code"), ("tools", "Tools"), ("context", "Context"), ("habits", "Habits"), ("limits", "Limits"))
THEMES = ("auto", "dark", "light")
BLOCKS = 10  # the newest 5-hour blocks the limits show, as the screen does
CODE_PROJECTS = 5  # the projects with the most lines changed, as the screen shows them
DOCS_SITE = DOCS.split("://", 1)[-1]  # the docs pages are named under it, never linked
TILE_METRICS = {"cost": "cost", "sessions": "sessions", "tokens": "tokens", "active_days": "prompts"}  # their days
# The wide charts, in the units of their viewBox, which the page scales to its width
WIDTH = 960
LEFT = 56  # the values of the scale
RIGHT = 8
TOP = 20  # room for the value of the largest column
PLOT = 140
BAND = 24  # the days under the plot
GAP = 2  # the surface between touching marks
BAR = 24  # the widest column
STRIP = 8  # the widest mark of a day in the strip of active days
RADIUS = 4  # the rounded end of a column or a bar


@dataclass(frozen=True)
class Report:
    """What the page shows: the screens' view models of one archive, and what the page says about itself."""

    period: Period  # of every section but the time's, which covers its own (TimeView.label)
    overview: Overview
    time: TimeView
    projects: list[ProjectRow]  # every project of the period, by cost
    sessions: list[SessionRow]  # the costliest sessions of the period
    sessions_held: int  # the sessions of the period, of which `sessions` are the costliest
    code: CodeView
    tools: ToolsView
    context: ContextView
    habits: HabitsView
    limits: LimitsView
    made: datetime  # when the page was made, aware, in the time zone of the days
    hint: str | None = None  # what a section without data suggests trying (commands._common.empty_hint)
    config_dir: str | None = None  # where ccs stat looked for Claude Code's data, which an empty archive's page names
    theme: str = "auto"  # 'auto' follows the browser's colour scheme; 'dark' or 'light' keeps to one


def render_html(report: Report) -> str:
    """The page of `report`: one HTML document that loads nothing."""
    if report.theme not in THEMES:
        raise ValueError(f"unknown theme: {report.theme} (expected {', '.join(THEMES)})")
    title = report.overview.title.removesuffix(f" · {CAPTION}")
    if report.overview.empty:
        sections, nav = [_no_data(report)], ""
    else:
        sections = [_overview(report), _time(report), _projects(report), _sessions(report), _code(report),
                    _tools(report), _context(report), _habits(report), _limits(report)]
        links = "".join(f'<a href="#{key}">{name}</a>' for key, name in SECTIONS)
        nav = f'<nav aria-label="Sections">{links}</nav>'
    style = _style()
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    policy = f"default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'"
    pinned = f' data-theme="{report.theme}"' if report.theme != "auto" else ""
    scheme = report.theme if report.theme != "auto" else "light dark"
    return "".join([
        f'<!doctype html>\n<html lang="en"{pinned}><head><meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta name="color-scheme" content="{scheme}"><meta name="referrer" content="no-referrer">',
        f'<meta name="generator" content="ccs stat {_esc(__version__)}">',
        f"<title>{_esc(title)}</title><style>{style}</style></head>",
        f'<body><main><header id="top"><h1 id="title">{_esc(title)}</h1>',
        f'<p id="caption" class="note">{_esc(CAPTION)}</p>{nav}</header>',
        *sections,
        _footer(report.made),
        "</main></body></html>\n",
    ])


# The sections


def _overview(report: Report) -> str:
    """Six tiles, the cost of each day, the models and the kinds of token the money went to, and fast mode."""
    ov = report.overview
    days = [day for day, _ in ov.daily_cost]
    previous = report.period.previous().label
    tiles = "".join(_kpi(kpi, days, previous) for kpi in ov.kpis)
    models = [(model.model, model.share, _family(model.family)) for model in ov.models]
    spend = [(kind, share, f"c{TOKEN_SLOTS[kind] + 1}") for kind, share in ov.spend_mix]
    parts = [f'<div class="tiles three">{tiles}</div>', _cost_per_day(ov),
             _split("models", "Models", "Model", models, "share of the cost"),
             _split("spend", "Spend by kind of token", "Kind of token", spend, "share of the cost")]
    if ov.fast is not None:
        cost = fmt_usd(ov.fast.usd, partial=ov.fast.partial)
        parts.append(_line("fast", "Fast mode", f"{cost} of the cost · billed separately on a subscription"))
    return _section("overview", "Overview", None, *parts)


def _time(report: Report) -> str:
    """Four tiles, a calendar of the time view's period in its metric, and the prompts by weekday and hour."""
    tv = report.time
    if tv.empty:
        return _section("time", "Time", tv.label, _empty("No Claude Code data for this period.", report.hint))
    tiles = "".join(_tile(f"time-{_slug(title)}", title, value.plain, note.plain)
                    for title, value, note in _stats(tv, DARK))  # the screen's tiles: their texts, not their colours
    days = sorted(tv.heatmap)
    name = NAMES[tv.metric]
    total = "no data" if tv.total is None else f"{fmt_metric(tv.metric, tv.total, partial=tv.partial)} in all"
    table = _table("calendar", f"{name} per day", [
        _text_column("Day", [day.isoformat() for day in days]),
        _text_column(name, [fmt_metric(tv.metric, tv.heatmap[day], partial=tv.partial) for day in days], num=True)])
    return _section("time", "Time", tv.label, f'<div class="tiles">{tiles}</div>', _heading(f"{name} per day", total),
                    _calendar(tv.heatmap, days[0], days[-1], tv.metric, tv.partial), _details(table), _hours(tv))


def _projects(report: Report) -> str:
    """Every project of the period, as `ccs stat projects` shows them."""
    rows = report.projects
    if not rows:
        return _section("projects", "Projects", report.period.label,
                        _empty("No projects with activity in this period.", report.hint))
    last = report.period.days()[-1]
    hot = [(row.ctx_p90 or 0.0) >= HOT_CONTEXT for row in rows]
    table = _table("projects-table", "Projects", [
        _text_column("Project", [row.label for row in rows]),
        _text_column("Cost", [fmt_usd(row.cost.usd, partial=row.cost.partial) for row in rows], num=True),
        _text_column("Share", [fmt_pct(row.share) for row in rows], num=True),
        _bars([row.share for row in rows], 1.0, [f"{row.label}: {fmt_share(row.share)} of the cost" for row in rows]),
        _text_column("Sessions", [fmt_int(row.sessions) for row in rows], num=True),
        _text_column("$/sess", [fmt_usd(cost_per_session(row), partial=row.cost.partial) for row in rows], num=True),
        _Column("Ctx p90", [_flagged(fmt_pct(row.ctx_p90), flag) for row, flag in zip(rows, hot, strict=True)],
                num=True),
        *_lines_columns([row.lines_added for row in rows], [row.lines_removed for row in rows]),
        _text_column("Files", [fmt_int(row.files) for row in rows], num=True),
        _Column("12 weeks", [_weeks(row, last) for row in rows]),
    ])
    notes = ["share: of all projects", "12 weeks: the cost of each week, no column where there is no data"]
    if any(hot):
        notes.append(f"! the sessions' peak context reached {fmt_pct(HOT_CONTEXT)} of the window")
    starts = _week_starts(len(rows[0].weekly), last)
    weeks = _table("projects-weeks", "Cost per week", [
        _text_column("Project", [row.label for row in rows]),
        *(_text_column(fmt_day(start), [fmt_usd(row.weekly[n]) for row in rows], num=True)
          for n, start in enumerate(starts))])
    return _section("projects", "Projects", report.period.label, table, _note(" · ".join(notes)), _details(weeks))


def _sessions(report: Report) -> str:
    """The costliest sessions of the period, as `ccs stat sessions` shows them."""
    rows = report.sessions
    if not rows:
        return _section("sessions", "Sessions", report.period.label,
                        _empty("No sessions in this period.", report.hint))
    ranking = f"top {len(rows)} by cost" if report.sessions_held > len(rows) else "by cost"
    untitled = f'<span class="note">{_esc(UNTITLED)}</span>'
    table = _table("sessions-table", "Sessions", [
        _text_column("Start", [_moment(row.started) for row in rows]),
        _text_column("Project", [row.project for row in rows]),
        _Column("Title", [_esc(row.title) if row.title else untitled for row in rows], wide=True),
        _text_column("Model", [row.model.removeprefix("claude-") if row.model else DASH for row in rows]),
        _text_column("Time", [fmt_duration(row.duration) for row in rows], num=True),
        _text_column("Prompts", [fmt_int(row.prompts) for row in rows], num=True),
        _text_column("Cost", [fmt_usd(row.cost.usd, partial=row.cost.partial) for row in rows], num=True),
        _text_column("Ctx", [fmt_pct(row.ctx_peak) for row in rows], num=True),
        *_lines_columns([row.lines_added for row in rows], [row.lines_removed for row in rows]),
        _text_column("Agents", [fmt_pct(row.delegated_share) for row in rows], num=True),
        _Column("ID", [f'<code title="{_esc(row.session_id)}">{_esc(row.session_id[:ID_LENGTH])}</code>'
                       for row in rows]),
    ])
    notes = ("ctx: the peak context as a share of the window · agents: the share of the cost that subagents and "
             "workflows spent · ccs stat session <ID> shows one in detail")
    return _section("sessions", f"Sessions · {ranking}", report.period.label, table, _note(notes))


def _code(report: Report) -> str:
    """The lines of each day, the kinds of agent that changed them, git, the web and the projects."""
    view = report.code
    if view.empty:
        return _section("code", "Code", view.label, _empty("No code changes in this period.", report.hint))
    files = view.files_created + view.files_edited
    per_100 = fmt_usd(view.usd_per_100_lines, partial=view.cost.partial)
    lines = (f"+{fmt_tokens(view.lines_added)} {MINUS}{fmt_tokens(view.lines_removed)} · {fmt_count(files, 'file')}"
             f" · {fmt_int(view.files_created)} new · {per_100} per 100 lines")
    days = _table("code-days", "Lines per day", [
        _text_column("Day", [day.isoformat() for day, _, _ in view.daily]),
        *_lines_columns([added for _, added, _ in view.daily], [removed for _, _, removed in view.daily])])
    parts = [_line("code-lines", "Lines", lines), _diverging(view.daily), _details(days)]
    kinds = [(KINDS.get(kind, kind), added + removed, f"c{n}")
             for n, (kind, (added, removed)) in enumerate(view.by_agent_kind.items(), 1)]
    changed = sum(lines for _, lines, _ in kinds)
    if changed:
        parts.append(_split("code-agents", "Lines by kind of agent", "Kind of agent",
                            [(name, lines / changed, css) for name, lines, css in kinds], "share of the lines changed"))
    parts += [_line("code-git", "Git", _git(view)), _line("code-web", "Web", _web(view))]
    rows = view.by_project[:CODE_PROJECTS]
    if rows:
        parts += [_heading("Projects", "the most lines changed"), _table("code-projects", "Lines by project", [
            _text_column("Project", [label for label, *_ in rows]),
            *_lines_columns([added for _, added, _, _ in rows], [removed for _, _, removed, _ in rows]),
            _text_column("Files", [fmt_int(files) for *_, files in rows], num=True)])]
    return _section("code", "Code", view.label, *parts)


def _tools(report: Report) -> str:
    """The calls of every tool, the MCP servers, the skills, the subagents by type and the workflow runs."""
    view = report.tools
    if view.empty:
        return _section("tools", "Tools", view.label, _empty("No tool calls in this period.", report.hint))
    return _section("tools", "Tools", view.label,
                    _line("tools-calls", "Calls", " · ".join(_calls_parts(view, compact=False))),
                    _calls("tools-table", "Tool", view.tools),
                    _line("tools-mcp", "MCP", " · ".join(_mcp_parts(view))),
                    _calls("mcp-table", "Server", view.mcp_servers),
                    _ranked("skills-table", "Skills", "Skill", "Calls", view.skills, "call"),
                    _ranked("agents-table", "Subagents", "Subagent type", "Agents", view.agent_types, "agent"),
                    _workflows(view))


def _context(report: Report) -> str:
    """The turns and the cache in a line each, the sessions' peak context and the base context of the projects."""
    view = report.context
    if view.empty:
        return _section("context", "Context", view.label,
                        _empty("No Claude Code responses in this period.", report.hint))
    lines = [_line("context-turns", "All threads", _turns(view)),
             _line("context-long", "Long turns", _long_turns(view)),
             _line("context-compactions", "Compactions", _compactions(view)),
             _line("context-cache", "Cache hits", _cache_hits(view)),
             _line("context-breaks", "After breaks", _rebuilds(view))]
    return _section("context", "Context", view.label, *lines, _bins(view), _base(view))


def _habits(report: Report) -> str:
    """The verdict with each dimension against the previous period, the strengths, the opportunities, every check
    and the figures for information."""
    view = report.habits
    if view.empty:
        return _section("habits", "Habits", view.label,
                        _empty("No Claude Code sessions in this period.", report.hint))
    trend = (f"against the {view.previous_label}" if view.covered
             else f"without a trend: the transcripts do not cover all of the {view.previous_label}")
    dims = "".join(_dimension(dim, view.covered) for dim in view.dimensions)
    parts = [_note(f"The verdict in four dimensions, {trend}"), f'<div class="tiles">{dims}</div>']
    if view.advice:
        parts += [_heading("Strengths", None if view.strengths else "none in this period"),
                  _results("strengths", "Strengths", view.strengths, usage=False),
                  _heading("Opportunities", None if view.opportunities else "none worth advising"),
                  _results("opportunities", "Opportunities", view.opportunities, usage=True)]
    return _section("habits", "Habits", view.label, *parts, _checks(view), _info(view))


def _limits(report: Report) -> str:
    """The 5-hour and weekly windows of each day, the requests refused and the newest 5-hour blocks."""
    view = report.limits
    if view.empty:
        return _section("limits", "Limits", view.label, _empty("No Claude Code data for this period.", report.hint))
    parts: list[str] = []
    if view.has_snapshots:
        for (name, daily, numbers), key in zip(_window_parts(view), ("limits-five", "limits-seven"), strict=True):
            parts.append(_line(key, name, " · ".join(numbers)))
            used = [value for _, value in daily if value is not None]
            if used:
                parts.append(_columns(daily, label=f"{name}: the highest use of each day", axis=_window_pct,
                                      tip=lambda day, value: _tip(day, value, _window_pct),
                                      top=100.0 if max(used) <= 100 else _nice_ceil(max(used))))
    else:
        parts += [_line("limits-windows", "Window use", NO_PERCENTAGES), _note(RECORD_HINT)]
    refused = {day: (five, seven) for day, five, seven in view.hits_by_day}
    days = [day for day, _ in view.daily_five_hour_max]
    parts.append(_line("limits-hits", "Limit hits", " · ".join(_hits_parts(view))))
    if view.hits:
        points = [(day, float(sum(refused[day])) if day in refused else None) for day in days]
        parts.append(_columns(points, label="Requests refused each day", axis=fmt_int,
                              tip=lambda day, n: _tip(day, n, lambda count: _refused(count, refused[day]))))
    seven = dict(view.daily_seven_day_max)
    parts.append(_details(_table("limits-days", "Limits per day", [
        _text_column("Day", [day.isoformat() for day in days]),
        _text_column("5-hour window", [DASH if used is None else _window_pct(used)
                                       for _, used in view.daily_five_hour_max], num=True),
        _text_column("Weekly window", [DASH if seven[day] is None else _window_pct(seven[day]) for day in days],
                     num=True),
        _text_column("Refused", [fmt_int(sum(refused[day])) if day in refused else DASH for day in days],
                     num=True)])))
    return _section("limits", "Limits", view.label, *parts, _blocks(view))


def _no_data(report: Report) -> str:
    """Where ccs stat looked for data and what to do about finding none, as the overview says it."""
    where = "" if report.config_dir is None else f" in {report.config_dir}"
    return _section("overview", f"No Claude Code data found{where}.", None,
                    "<p>ccs stat reads the transcripts that Claude Code keeps there under projects/: work with Claude "
                    "Code for a while, then run ccs stat html again.</p>",
                    _note("If Claude Code keeps its data in another folder, point CLAUDE_CONFIG_DIR at it, as in "
                          "CLAUDE_CONFIG_DIR=~/work/.claude ccs stat html"))


def _footer(made: datetime) -> str:
    zone = made.tzname()
    when = f"{fmt_day(made.date())}, {made.year} at {made:%H:%M}" + (f" {zone}" if zone else "")
    return (f"<footer><p>Made by ccs stat {_esc(__version__)} on {_esc(when)}, with the numbers of its screens and "
            "--json. The charts are drawn in this file, which loads nothing: your data stays on this machine.</p>"
            "</footer>")


# The parts of the sections


def _kpi(kpi: Kpi, days: Sequence[date], previous: str) -> str:
    """A tile of the overview: its title, value and trend or second fact, and the chart of its days."""
    if kpi.key in TREND_KEYS and kpi.value != DASH:
        against = _esc(f"against the {previous}")
        note = f'<p class="note"><span title="{against}">{_esc(fmt_delta(kpi.delta))} vs prev</span></p>'
    else:
        note = _note(kpi.line2) if kpi.line2 else ""
    chart = ""
    if kpi.spark:
        points = list(zip(days, kpi.spark, strict=True))
        if kpi.key == "active_days":
            chart = _strip(points, label=f"{kpi.title}: a mark for each day with a prompt")
        else:
            metric = TILE_METRICS.get(kpi.key, kpi.key)
            chart = _spark(points, lambda day, value: _tip(day, value, lambda v: _amount(metric, v)),
                           label=f"{kpi.title}: each day of the period")
    return (f'<div class="tile" id="kpi-{_esc(kpi.key)}"><p class="label">{_esc(kpi.title)}</p>'
            f'<p class="value">{_esc(kpi.value)}</p>{note}{chart}</div>')


def _cost_per_day(ov: Overview) -> str:
    """'Cost per day · $3.56 per active day · peak $14.80 on Dec 2', the columns of the days, and the table of the
    days: the cost the chart draws and what the tiles draw of each day."""
    daily = ov.daily_cost
    if all(usd is None for _, usd in daily):
        return _heading("Cost per day", "no data")
    per_day = ov.cost_per_active_day
    notes = [] if per_day is None else [f"{fmt_usd(per_day.usd, partial=per_day.partial)} per active day"]
    day, peak = max(((day, usd) for day, usd in daily if usd is not None), key=lambda item: item[1])
    notes.append(f"peak {fmt_usd(peak)} on {fmt_day(day)}" if peak > 0 else "nothing spent")
    chart = _columns(daily, label="Cost per day", axis=lambda usd: fmt_usd(usd, whole=True),
                     tip=lambda day, usd: _tip(day, usd, fmt_usd), peak=fmt_usd)
    columns = [_text_column("Day", [day.isoformat() for day, _ in daily]),
               _text_column("Cost", [fmt_usd(usd) for _, usd in daily], num=True)]
    for kpi in ov.kpis:
        metric = TILE_METRICS.get(kpi.key)
        if kpi.spark and metric is not None and metric != "cost":
            columns.append(_text_column(NAMES[metric], [fmt_metric(metric, value) for value in kpi.spark], num=True))
    return _heading("Cost per day", " · ".join(notes)) + chart + _details(_table("days", "Each day", columns))


def _split(key: str, title: str, header: str, parts: Sequence[tuple[str, float, str]], whole: str) -> str:
    """A whole split into named parts: a thin segmented bar and a table of the parts' names and shares, which is its
    legend. A part of no share is left out, and the whole when none is left."""
    shown = [(name, share, css) for name, share, css in parts if share > 0]
    if not shown:
        return ""
    table = _table(key, title, [_Column(header, [_swatch(css) + _esc(name) for name, _, css in shown]),
                                _text_column("Share", [fmt_share(share) for _, share, _ in shown], num=True)])
    return _heading(title, whole) + _segmented(shown, label=title) + table


def _hours(tv: TimeView) -> str:
    """The punch card under its heading, the line of the hours and its table; only a note when no transcript covers
    the period, since the hours come from the transcripts."""
    head = "Prompts by weekday and hour"
    if tv.punch_from is None:
        return _heading(head, "no data: no transcript covers these days")
    since = f"since {fmt_day(tv.punch_from)}" if tv.punch_from > min(tv.heatmap) else None
    summary = "no prompts on these days" if tv.busiest_hour is None else (
        f"busiest hour {tv.busiest_hour:02d}:00 · {fmt_pct(tv.late_share)} after {LATE_HOUR}:00 · "
        f"{fmt_pct(tv.weekend_share)} on weekends")
    table = _table("punch", head, [
        _text_column("Weekday", WEEKDAYS),
        *(_text_column(str(hour), [fmt_int(tv.punch.get((weekday, hour), 0)) for weekday in range(7)], num=True)
          for hour in range(24))])
    return (_heading(head, since) + _punch(tv.punch) + f'<p id="hours" class="note">{_esc(summary)}</p>'
            + _details(table))


def _calls(key: str, header: str, rows: Sequence[ToolRow]) -> str:
    """The tools or the servers with their calls and a bar of them against the most called, their errors, error
    rate and denials; nothing without a row."""
    if not rows:
        return ""
    return _table(key, header, [
        _text_column(header, [row.name for row in rows]),
        _text_column("Calls", [fmt_int(row.calls) for row in rows], num=True),
        _bars([row.calls for row in rows], max(row.calls for row in rows),
              [f"{row.name}: {fmt_count(row.calls, 'call')}" for row in rows]),
        _text_column("Errors", [fmt_int(row.errors) for row in rows], num=True),
        _text_column("Error rate", [fmt_pct(row.error_rate, 1) for row in rows], num=True),
        _text_column("Denied", [fmt_int(row.denials) for row in rows], num=True)])


def _ranked(key: str, title: str, header: str, count: str, items: Sequence[tuple[str, int]], unit: str) -> str:
    """Skills or subagent types, the most used first, under a heading with their total."""
    if not items:
        return _heading(title, "none in this period")
    return _heading(title, fmt_count(sum(n for _, n in items), unit)) + _table(key, title, [
        _text_column(header, [name for name, _ in items]),
        _text_column(count, [fmt_int(n) for _, n in items], num=True)])


def _workflows(view: ToolsView) -> str:
    """The runs' numbers, then every run, newest first, with a bar of its cost against the costliest one."""
    runs = view.workflows
    if not runs:
        return _heading("Workflows", "none in this period")
    usd, partial = sum(run.cost.usd for run in runs), any(run.cost.partial for run in runs)
    text = (f"{fmt_count(len(runs), 'run')} · {fmt_count(sum(run.agents for run in runs), 'agent')} · "
            f"{fmt_tokens(sum(run.tokens for run in runs))} tokens · {fmt_usd(usd, partial=partial)}")
    newest = runs[::-1]
    costs = [fmt_usd(run.cost.usd, partial=run.cost.partial) for run in newest]
    return _heading("Workflows", text) + _table("workflows-table", "Workflows", [
        _text_column("Started", [_moment(run.started) for run in newest]),
        _Column("Run", [f"<code>{_esc(run.run_id)}</code>" for run in newest]),
        _text_column("Agents", [fmt_int(run.agents) for run in newest], num=True),
        _text_column("Tokens", [fmt_tokens(run.tokens) for run in newest], num=True),
        _text_column("Cost", costs, num=True),
        _bars([run.cost.usd for run in newest], max(run.cost.usd for run in runs),
              [f"{run.run_id}: {cost}" for run, cost in zip(newest, costs, strict=True)])])


def _bins(view: ContextView) -> str:
    """The sessions' peak context in bins of a tenth of the window, a bar each: from NEAR_FULL of the window on, a
    bin that holds a session is in the watch colour and marked '!', and a note says what the mark means."""
    if not view.sessions:
        return _heading("Peak context", "no main-thread turn with a known window")
    bins = view.peak_bins
    near = [count > 0 and n / BINS >= NEAR_FULL for n, (_, count) in enumerate(bins)]
    table = _table("peak-bins", "Peak context", [
        _text_column("Peak context", [label for label, _ in bins], num=True),
        _Column("Sessions", [_flagged(fmt_int(count), hot) for (_, count), hot in zip(bins, near, strict=True)],
                num=True),
        _bars([count for _, count in bins], max(count for _, count in bins),
              [f"{label} of the window: {fmt_count(count, 'session')}" for label, count in bins],
              classes=["near" if hot else "bar" for hot in near], width=240)])
    about = f"{fmt_count(view.sessions, 'session')} · p90 {_share_text(view.peak_p90)} of the window"
    mark = _note(f"! {fmt_pct(NEAR_FULL)} of the window or more") if any(near) else ""
    return _heading("Peak context", about) + table + mark


def _base(view: ContextView) -> str:
    """The context each project's sessions start with, the largest first, with a bar of it against the largest."""
    rows = view.base_context
    if not rows:
        return _heading("Base context", "no session began in this period")
    return _heading("Base context", "median first request") + _table("base-context", "Base context", [
        _text_column("Project", [project for project, _ in rows]),
        _text_column("Median", [fmt_tokens(tokens) for _, tokens in rows], num=True),
        _bars([tokens for _, tokens in rows], max(tokens for _, tokens in rows),
              [f"{project}: {fmt_tokens(tokens)}" for project, tokens in rows])])


def _dimension(dim: DimensionTrend, covered: bool) -> str:
    """A dimension's tile: its status and, when the previous period is covered, the one it had and the trend."""
    note = f'<p class="note">was {_badge(dim.previous or "na")} · {_esc(dim.trend or "n/a")}</p>' if covered else ""
    return (f'<div class="tile" id="dim-{_esc(dim.dimension)}"><p class="label">{_esc(dim.dimension)}</p>'
            f'<p class="value">{_badge(dim.status)}</p>{note}</div>')


def _results(key: str, title: str, results: Sequence[CheckResult], *, usage: bool) -> str:
    """Strengths or opportunities: the badge, dimension, finding and advice of each, and for an opportunity the share
    of usage it is about and its page of the docs."""
    if not results:
        return ""
    columns = [_Column("Status", [_badge(result.status) for result in results]),
               _text_column("Dimension", [result.dimension for result in results]),
               _text_column("Finding", [_finding(result) for result in results]),
               _Column("Advice", [_esc(result.advice) for result in results], wide=True)]
    if usage:
        columns += [_text_column("Usage", [f"{_share(result.impact)[1]} of usage" for result in results], num=True),
                    _text_column("Docs", [_docs(result.link) for result in results])]
    return _table(key, title, columns)


def _checks(view: HabitsView) -> str:
    """Every check: its badge, id, title, what it found and its target, and with advice what to do and its page."""
    results = view.results
    if not results:
        return ""
    columns = [_Column("Status", [_badge(result.status) for result in results]),
               _text_column("Check", [result.id for result in results]),
               _text_column("Title", [result.title for result in results]),
               _text_column("Found", [result.value_text for result in results]),
               _text_column("Target", [result.target_text for result in results])]
    if view.advice:
        columns += [_Column("Advice", [_esc(result.advice) for result in results], wide=True),
                    _text_column("Docs", [_docs(result.link) for result in results])]
    note = f"docs pages under {DOCS_SITE}" if view.advice else None
    return _heading("Checks", note) + _table("checks", "Checks", columns)


def _info(view: HabitsView) -> str:
    """The figures for information, F1 and F2, which have no status."""
    figures = view.info
    if not figures:
        return ""
    columns = [_text_column("Figure", [figure.id for figure in figures]),
               _text_column("Title", [figure.title for figure in figures]),
               _Column("Value", [_esc(figure.value_text) for figure in figures], wide=True)]
    if view.advice:
        columns += [_Column("Note", [_esc(figure.advice) for figure in figures], wide=True),
                    _text_column("Docs", [_docs(figure.link) for figure in figures])]
    return _heading("Info", "figures without a status") + _table("info", "Info", columns)


def _blocks(view: LimitsView) -> str:
    """The newest BLOCKS 5-hour blocks, newest first: their start, tokens, cost with a bar against the costliest
    block of the period, burn rate, and which one is still open."""
    blocks = view.blocks
    if not blocks:
        return _line("limits-blocks", "5-hour blocks", "none in this period" if view.hits_by_day else "no data")
    shown = blocks[::-1][:BLOCKS]
    count = f"{fmt_int(len(blocks))} in this period"
    if len(shown) < len(blocks):
        count += f" · the newest {len(shown)}"
    costs = [fmt_usd(block.cost.usd, partial=block.cost.partial) for block in shown]
    return _line("limits-blocks", "5-hour blocks", count) + _table("blocks", "5-hour blocks", [
        _text_column("Start", [_moment(block.start) for block in shown]),
        _text_column("Tokens", [fmt_tokens(block.tokens) for block in shown], num=True),
        _text_column("Cost", costs, num=True),
        _bars([block.cost.usd for block in shown], max(block.cost.usd for block in blocks),
              [f"{_moment(block.start)}: {cost}" for block, cost in zip(shown, costs, strict=True)]),
        _text_column("$/hour", [fmt_usd(block.burn_usd_per_hour, partial=block.cost.partial) for block in shown],
                     num=True),
        _text_column("State", ["active" if block.active else "" for block in shown])])


# Charts


def _columns(points: Sequence[tuple[date, float | None]], *, label: str, tip: Callable[[date, float | None], str],
             axis: Callable[[float], str], top: float | None = None, peak: Callable[[float], str] | None = None) -> str:
    """A column for each day, on a scale from zero to a round number at or above the largest value (or to `top`),
    with hairlines at its top and middle; the axis under the days with data, and the days under the plot. Each day
    is a group whose whole height shows its tooltip. With `peak`, the largest column has its value over it."""
    x0, x1, base = LEFT, WIDTH - RIGHT, TOP + PLOT
    slot = (x1 - x0) / len(points)
    width = min(BAR, slot - GAP) if slot > 2 * GAP else slot
    largest = max((value for _, value in points if value is not None), default=0.0)
    top = top or (_nice_ceil(largest) if largest > 0 else 1.0)
    parts = [_scale(x0, x1, base, top, axis), _axis(points, x0, slot, base)]
    for i, (day, value) in enumerate(points):
        x = x0 + i * slot
        mark = ""
        if value is not None and value > 0:
            height = min(PLOT, max(GAP, value / top * PLOT))
            mark = f'<path class="bar" d="{_up(x + (slot - width) / 2, base, width, height)}"></path>'
        parts.append(_group(tip(day, value), _rect(x, TOP, slot, PLOT, "hit"), mark))
    if peak is not None and largest > 0:
        i = next(i for i, (_, value) in enumerate(points) if value == largest)  # the first day of the peak
        x = min(max(x0 + (i + 0.5) * slot, x0 + 30), x1 - 30)
        parts.append(_text(x, base - min(PLOT, largest / top * PLOT) - 6, peak(largest), anchor="middle", css="peak"))
    parts.append(_days(points, x0, slot, base))
    return _chart(WIDTH, base + BAND, "".join(parts), label=label)


def _diverging(daily: Sequence[tuple[date, int | None, int | None]]) -> str:
    """The lines of each day on one scale: the lines added grow up from the axis and the lines removed down, so the
    axis stands where zero falls between the most added and the most removed in a day."""
    known = [(added, removed) for _, added, removed in daily if added is not None and removed is not None]
    most_added = max((added for added, _ in known), default=0)
    most_removed = max((removed for _, removed in known), default=0)
    up = _nice_ceil(most_added) if most_added else 0.0
    down = _nice_ceil(most_removed) if most_removed else 0.0
    if not up and not down:
        up = 1.0
    scale = PLOT / (up + down)  # pixels to a line, on both sides
    x0, x1 = LEFT, WIDTH - RIGHT
    zero = TOP + up * scale
    slot = (x1 - x0) / len(daily)
    width = min(BAR, slot - GAP) if slot > 2 * GAP else slot
    sides = ((up, TOP, "+"), (down, TOP + PLOT, MINUS))
    ends = [(y, f"{sign}{fmt_tokens(value)}") for value, y, sign in sides if value]
    parts = [_hline(x0, x1, y, "grid") + _text(x0 - 8, y + 4, text, anchor="end") for y, text in ends]
    if all(abs(zero - y) >= 14 for y, _ in ends):  # the zero's value, unless it would run into an end's
        parts.append(_text(x0 - 8, zero + 4, "0", anchor="end"))
    points = [(day, None if added is None else float(added)) for day, added, _ in daily]
    parts.append(_axis(points, x0, slot, zero))
    for i, (day, added, removed) in enumerate(daily):
        x = x0 + i * slot
        left = x + (slot - width) / 2
        marks = [_rect(x, TOP, slot, PLOT, "hit")]
        if added:
            marks.append(f'<path class="added" d="{_up(left, zero, width, max(GAP, added * scale))}"></path>')
        if removed:
            marks.append(f'<path class="removed" d="{_down(left, zero, width, max(GAP, removed * scale))}"></path>')
        known_day = added is not None and removed is not None
        text = f"+{fmt_int(added)} {MINUS}{fmt_int(removed)} lines" if known_day else "no data"
        parts.append(_group(f"{_long_day(day)}: {text}", *marks))
    parts.append(_days(points, x0, slot, TOP + PLOT))
    return _chart(WIDTH, TOP + PLOT + BAND, "".join(parts), label="Lines added and removed per day")


def _spark(points: Sequence[tuple[date, float | None]], tip: Callable[[date, float | None], str], *, label: str,
           width: float = 240, height: float = 40) -> str:
    """Small columns, one for each point, from zero to the largest value: muted, the last one in the accent; the
    axis under the points with data, so a point without data has neither column nor axis."""
    slot = width / len(points)
    column = min(BAR, slot - GAP) if slot > 2 * GAP else slot
    top = max((value for _, value in points if value is not None), default=0.0)
    base = height - 1
    parts = [_axis(points, 0, slot, base)]
    for i, (day, value) in enumerate(points):
        mark = ""
        if value is not None and value > 0 and top > 0:
            tall = max(GAP, value / top * (height - 4))
            css = "spark last" if i == len(points) - 1 else "spark"
            mark = _rect(i * slot + (slot - column) / 2, base - tall, column, tall, css)
        parts.append(_group(tip(day, value), _rect(i * slot, 0, slot, height, "hit"), mark))
    return _chart(width, height, "".join(parts), label=label, css="spark")


def _strip(points: Sequence[tuple[date, float | None]], *, label: str) -> str:
    """A mark for each day: in the accent on a day with a prompt, in the zero step on a day without one, none on a
    day without data."""
    width, height = 240, 12
    slot = width / len(points)
    mark_width = min(STRIP, slot - GAP) if slot > 2 * GAP else slot
    parts = []
    for i, (day, value) in enumerate(points):
        mark = "" if value is None else _rect(i * slot + (slot - mark_width) / 2, 0, mark_width, height,
                                              "bar" if value > 0 else "h0", rx=2)
        parts.append(_group(_tip(day, value, lambda v: _amount("prompts", v)),
                            _rect(i * slot, 0, slot, height, "hit"), mark))
    return _chart(width, height, "".join(parts), label=label, css="spark")


def _weeks(row: ProjectRow, last: date) -> str:
    """A project's cost in each of the 12 weeks that end with the period, as small columns."""
    points = list(zip(_week_starts(len(row.weekly), last), row.weekly, strict=True))

    def tip(start: date, usd: float | None) -> str:
        week = f"{fmt_day(start)} – {fmt_day(start + timedelta(days=6))}"
        return f"{row.label}, {week}: {'no data' if usd is None else fmt_usd(usd)}"

    return _spark(points, tip, label=f"{row.label}: the cost of each week", width=8 * len(points), height=18)


def _calendar(days: Mapping[date, float | None], start: date, end: date, metric: str, partial: bool) -> str:
    """A calendar of the days from `start` to `end`: a column for each week with Monday on top, the months above,
    and a cell for each day with data in five steps, zero and the quartiles of the days above zero, as the terminal's
    calendar steps them; then the legend of the steps. A day without data has no cell."""
    levels = _Levels(value for day, value in days.items() if start <= day <= end and value is not None)
    cell, pitch, left, top = 11, 13, 30, 16
    monday = start - timedelta(days=start.weekday())
    weeks = (end - monday).days // 7 + 1
    parts = [_text(0, top + weekday * pitch + 9, WEEKDAYS[weekday]) for weekday in (0, 2, 4)]
    months = [max(monday + timedelta(weeks=week), start).month for week in range(weeks)]
    week = 0
    while week < weeks:
        run = week
        while run < weeks and months[run] == months[week]:
            run += 1
        if run - week >= 2:  # a month's name needs two columns
            parts.append(_text(left + week * pitch, 11, MONTHS[months[week] - 1]))
        week = run
    for week in range(weeks):
        for weekday in range(7):
            day = monday + timedelta(weeks=week, days=weekday)
            value = days.get(day) if start <= day <= end else None
            if value is not None:
                parts.append(_rect(left + week * pitch, top + weekday * pitch, cell, cell,
                                   f"cell h{levels.level(value)}", rx=2,
                                   title=f"{_long_day(day)}: {_amount(metric, value, partial)}"))
    legend = [_swatch("h0") + _esc(fmt_metric(metric, 0.0))]
    legend += [_swatch(f"h{level}") + _esc(text) for level, text in levels.legend(lambda v: fmt_metric(metric, v))]
    legend.append("blank = no data")
    label = f"{NAMES[metric]} per day, {fmt_day(start)}, {start.year} to {fmt_day(end)}, {end.year}"
    return (_chart(left + weeks * pitch, top + 7 * pitch, "".join(parts), label=label, css="fixed")
            + '<p class="legend">' + "".join(f"<span>{item}</span>" for item in legend) + "</p>")


def _punch(punch: Mapping[tuple[int, int], int]) -> str:
    """The prompts by weekday and hour: a row for each weekday, a cell for each hour, in the calendar's steps."""
    levels = _Levels(punch.values())
    cell, pitch, left, top = 15, 17, 34, 16
    parts = [_text(left + hour * pitch + cell / 2, 11, str(hour), anchor="middle") for hour in range(0, 24, 3)]
    for weekday, name in enumerate(WEEKDAYS):
        parts.append(_text(0, top + weekday * pitch + 11, name))
        for hour in range(24):
            count = punch.get((weekday, hour), 0)
            title = f"{name} {hour:02d}:00–{(hour + 1) % 24:02d}:00: {fmt_count(count, 'prompt')}"
            parts.append(_rect(left + hour * pitch, top + weekday * pitch, cell, cell, f"cell h{levels.level(count)}",
                               rx=2, title=title))
    return _chart(left + 24 * pitch, top + 7 * pitch, "".join(parts), label="Prompts by weekday and hour", css="fixed")


def _segmented(parts: Sequence[tuple[str, float, str]], *, label: str) -> str:
    """One whole split into its parts: a thin bar, each part as long as its share, GAP apart, its ends round."""
    width, height = 1000, 8
    total = sum(share for _, share, _ in parts)
    room = width - GAP * (len(parts) - 1)
    marks, x = [], 0.0
    for i, (name, share, css) in enumerate(parts):
        length = share / total * room
        path = _segment(x, length, height, left=i == 0, right=i == len(parts) - 1)
        tip = _esc(f"{name}: {fmt_share(share)}")
        marks.append(f'<path class="{css} mark" d="{path}"><title>{tip}</title></path>')
        x += length + GAP
    return _chart(width, height, "".join(marks), label=label, css="seg")


def _meter(value: float, top: float, title: str, *, css: str = "bar", width: float = 80) -> str:
    """A bar in a cell of a table, as long as value / top of `width`; a value above zero shows a sliver at least."""
    height = 8
    share = min(max(value / top, 0.0), 1.0) if top > 0 and math.isfinite(value) else 0.0
    mark = ""
    if share > 0:
        path = _right(0, 0, max(1.0, share * width), height)
        mark = f'<path class="{css} mark" d="{path}"><title>{_esc(title)}</title></path>'
    return (f'<svg class="meter" viewBox="0 0 {_n(width)} {height}" width="{_n(width)}" height="{height}" role="img" '
            f'aria-label="{_esc(title)}">{mark}</svg>')


def _bars(values: Sequence[float], top: float, titles: Sequence[str], *, classes: Sequence[str] | None = None,
          width: float = 80) -> _Column:
    """The bars of the numbers in the column before, each against `top`, in a column of their own: it has no header,
    as on the screens, and no text."""
    css = classes or ["bar"] * len(values)
    return _Column("", [_meter(value, top, title, css=name, width=width)
                        for value, title, name in zip(values, titles, css, strict=True)])


# SVG pieces


def _chart(width: float, height: float, content: str, *, label: str, css: str = "wide") -> str:
    """An SVG of `content`, named for screen readers by `label` (the table of its numbers comes with it). A wide one
    takes the width of the page and a fixed one its own, each in a box that scrolls when the page is too narrow;
    a sparkline or a segmented bar takes the width of what holds it."""
    svg = (f'<svg class="{css}" viewBox="0 0 {_n(width)} {_n(height)}" width="{_n(width)}" height="{_n(height)}" '
           f'role="img" aria-label="{_esc(label)}">{content}</svg>')
    return svg if css in ("spark", "seg") else f'<div class="chart">{svg}</div>'


def _scale(x0: float, x1: float, base: float, top: float, axis: Callable[[float], str]) -> str:
    """The hairlines at the top and the middle of a scale, with its values there and at zero. The middle goes when
    its value would read as another's: a scale of counts up to 1 has no half."""
    texts = {share: axis(top * share) for share in (1.0, 0.5, 0.0)}
    shares = [share for share in texts if share != 0.5 or texts[0.5] not in (texts[1.0], texts[0.0])]
    lines = [_hline(x0, x1, base - share * PLOT, "grid") for share in shares if share]
    labels = [_text(x0 - 8, base - share * PLOT + 4, texts[share], anchor="end") for share in shares]
    return "".join(lines + labels)


def _axis(points: Sequence[tuple[date, float | None]], x0: float, slot: float, y: float) -> str:
    """The axis under the points with data: a line under each run of them, none under a point without data."""
    lines, start = [], None
    for i, (_, value) in enumerate([*points, (None, None)]):
        if value is not None and start is None:
            start = i
        elif value is None and start is not None:
            lines.append(_hline(x0 + start * slot, x0 + i * slot, y, "axis"))
            start = None
    return "".join(lines)


def _days(points: Sequence[tuple[date, float | None]], x0: float, slot: float, base: float) -> str:
    """The days under a plot: the last one and every so many before it, eight at most."""
    step = max(1, math.ceil(len(points) / 8))
    return "".join(_text(x0 + (i + 0.5) * slot, base + 16, fmt_day(points[i][0]), anchor="middle")
                   for i in range(len(points) - 1, -1, -step))


def _group(tip: str, *marks: str) -> str:
    """A day of a chart: its marks under one tooltip."""
    return f'<g class="day"><title>{_esc(tip)}</title>{"".join(marks)}</g>'


def _rect(x: float, y: float, width: float, height: float, css: str, *, rx: float | None = None,
          title: str | None = None) -> str:
    rounded = "" if rx is None else f' rx="{_n(rx)}"'
    inside = "" if title is None else f"<title>{_esc(title)}</title>"
    return (f'<rect class="{css}" x="{_n(x)}" y="{_n(y)}" width="{_n(width)}" height="{_n(height)}"{rounded}>'
            f"{inside}</rect>")


def _hline(x0: float, x1: float, y: float, css: str) -> str:
    return f'<line class="{css}" x1="{_n(x0)}" x2="{_n(x1)}" y1="{_n(y)}" y2="{_n(y)}"></line>'


def _text(x: float, y: float, text: str, *, anchor: str = "start", css: str | None = None) -> str:
    classes = "" if css is None else f' class="{css}"'
    return f'<text x="{_n(x)}" y="{_n(y)}" text-anchor="{anchor}"{classes}>{_esc(text)}</text>'


def _up(x: float, base: float, width: float, height: float) -> str:
    """A column from `base` up, its top corners round."""
    r = min(RADIUS, width / 2, height)
    top = base - height
    return (f"M{_n(x)} {_n(base)}V{_n(top + r)}A{_n(r)} {_n(r)} 0 0 1 {_n(x + r)} {_n(top)}H{_n(x + width - r)}"
            f"A{_n(r)} {_n(r)} 0 0 1 {_n(x + width)} {_n(top + r)}V{_n(base)}Z")


def _down(x: float, base: float, width: float, height: float) -> str:
    """A column from `base` down, its bottom corners round."""
    r = min(RADIUS, width / 2, height)
    bottom = base + height
    return (f"M{_n(x)} {_n(base)}V{_n(bottom - r)}A{_n(r)} {_n(r)} 0 0 0 {_n(x + r)} {_n(bottom)}"
            f"H{_n(x + width - r)}A{_n(r)} {_n(r)} 0 0 0 {_n(x + width)} {_n(bottom - r)}V{_n(base)}Z")


def _right(x: float, y: float, length: float, height: float) -> str:
    """A bar from `x` to the right, its right corners round."""
    r = min(RADIUS, height / 2, length)
    end = x + length
    return (f"M{_n(x)} {_n(y)}H{_n(end - r)}A{_n(r)} {_n(r)} 0 0 1 {_n(end)} {_n(y + r)}V{_n(y + height - r)}"
            f"A{_n(r)} {_n(r)} 0 0 1 {_n(end - r)} {_n(y + height)}H{_n(x)}Z")


def _segment(x: float, length: float, height: float, *, left: bool, right: bool) -> str:
    """A part of a thin bar, its outer ends half an ellipse as wide as the part allows."""
    rx, ry = min(height / 2, length / 2), height / 2
    a, b = (x + rx if left else x), (x + length - rx if right else x + length)
    path = f"M{_n(a)} 0H{_n(b)}"
    path += f"A{_n(rx)} {_n(ry)} 0 0 1 {_n(b)} {_n(height)}" if right else f"V{_n(height)}"
    path += f"H{_n(a)}"
    path += f"A{_n(rx)} {_n(ry)} 0 0 1 {_n(a)} 0Z" if left else "V0Z"
    return path


def _swatch(css: str) -> str:
    """The colour of a part, beside its name."""
    return (f'<svg class="swatch" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">'
            f'<rect class="{css}" width="10" height="10" rx="2"></rect></svg>')


def _n(x: float) -> str:
    """A length in an SVG: at most one decimal, none for a whole number."""
    return f"{round(x, 1) or 0.0:.1f}".removesuffix(".0")


# HTML pieces


class _Column(NamedTuple):
    header: str
    cells: Sequence[str]  # markup: the text in it is escaped already
    num: bool = False  # right-aligned, as numbers are
    wide: bool = False  # text that may take a few lines


def _text_column(header: str, texts: Iterable[str], *, num: bool = False) -> _Column:
    """A column of text cells, each escaped."""
    return _Column(header, [_esc(text) for text in texts], num)


def _lines_columns(added: Sequence[int | None], removed: Sequence[int | None]) -> list[_Column]:
    """'+Lines' and '−Lines', as the tables of the screens write them; no data is '—'."""
    return [_text_column("+Lines", [DASH if n is None else f"+{fmt_int(n)}" for n in added], num=True),
            _text_column(f"{MINUS}Lines", [DASH if n is None else f"{MINUS}{fmt_int(n)}" for n in removed], num=True)]


def _table(key: str, label: str, columns: Sequence[_Column]) -> str:
    """A table of the columns, a row for each of their cells, in a box that scrolls when the page is too narrow."""
    def classes(column: _Column) -> str:
        names = [name for name, on in (("num", column.num), ("wide", column.wide)) if on]
        return f' class="{" ".join(names)}"' if names else ""

    head = "".join(f'<th scope="col"{classes(column)}>{_esc(column.header)}</th>' for column in columns)
    rows = "".join("<tr>" + "".join(f"<td{classes(column)}>{content}</td>"
                                    for column, content in zip(columns, row, strict=True)) + "</tr>"
                   for row in zip(*(column.cells for column in columns), strict=True))
    return (f'<div class="scroll"><table id="{_esc(key)}" aria-label="{_esc(label)}"><thead><tr>{head}</tr></thead>'
            f"<tbody>{rows}</tbody></table></div>")


def _section(key: str, title: str, note: str | None, *parts: str) -> str:
    extra = f' <span class="note">· {_esc(note)}</span>' if note else ""
    return f'<section id="{key}"><h2>{_esc(title)}{extra}</h2>{"".join(parts)}</section>'


def _heading(title: str, note: str | None) -> str:
    extra = f' <span class="note">· {_esc(note)}</span>' if note else ""
    return f"<h3>{_esc(title)}{extra}</h3>"


def _line(key: str, name: str, text: str) -> str:
    """'<name> · <text>', the name strong and the text muted: a line of numbers, as the screens print theirs."""
    return f'<p id="{key}"><strong>{_esc(name)}</strong> <span class="note">· {_esc(text)}</span></p>'


def _tile(key: str, title: str, value: str, note: str) -> str:
    return (f'<div class="tile" id="{key}"><p class="label">{_esc(title)}</p><p class="value">{_esc(value)}</p>'
            f"{_note(note)}</div>")


def _note(text: str) -> str:
    return f'<p class="note">{_esc(text)}</p>'


def _empty(message: str, hint: str | None) -> str:
    """What a section without data says, and what to try."""
    return f"<p>{_esc(message)}</p>" + (_note(hint) if hint else "")


def _details(table: str) -> str:
    """A chart's table of numbers, folded under it."""
    return f"<details><summary>Numbers</summary>{table}</details>"


def _badge(status: str) -> str:
    """'✓ GOOD': the glyph in the status colour, the word in the text's."""
    glyph, word = BADGES[status]
    return f'<span class="badge"><span class="glyph {_esc(status)}">{glyph}</span> {word}</span>'


def _flagged(text: str, flag: bool) -> str:
    """`text`, and a '!' in the watch colour when `flag`."""
    return _esc(text) + (' <span class="flag">!</span>' if flag else "")


def _docs(link: str | None) -> str:
    """A check's page of the docs, named under DOCS_SITE; a page elsewhere is named whole, without its scheme."""
    return "" if link is None else (_page(link) or "").split("://", 1)[-1]


def _esc(text: object) -> str:
    """Text as HTML: <, >, &, " and ' as character references, so nothing from the archive is read as markup, in an
    element or in an attribute."""
    return escape(str(text), quote=True)


# Texts


def _tip(day: date, value: float | None, fmt: Callable[[float], str]) -> str:
    """'Tue, Nov 21, 2026: $12.40', or '…: no data'."""
    return f"{_long_day(day)}: {'no data' if value is None else fmt(value)}"


def _long_day(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {fmt_day(day)}, {day.year}"


def _week_starts(weeks: int, last: date) -> list[date]:
    """The first days of the `weeks` blocks of 7 days that end on `last`, as the projects' weekly costs count them."""
    first = last - timedelta(days=7 * weeks - 1)
    return [first + timedelta(weeks=n) for n in range(weeks)]


def _moment(moment: datetime) -> str:
    """'Dec 1 08:00', as the tables of the screens write a start."""
    return f"{fmt_day(moment.date())} {moment:%H:%M}"


def _slug(title: str) -> str:
    return "-".join(title.lower().split())


def _refused(count: float, windows: tuple[int, int]) -> str:
    return f"{fmt_int(count)} refused (5-hour {fmt_int(windows[0])}, weekly {fmt_int(windows[1])})"


def _git(view: CodeView) -> str:
    pushes = f"{fmt_int(view.pushes)} push{'' if view.pushes == 1 else 'es'}"
    return f"{fmt_count(view.commits, 'commit')} · {pushes} · {fmt_count(view.prs, 'pull request')}"


def _web(view: CodeView) -> str:
    searches = f"{fmt_int(view.web_searches)} search{'' if view.web_searches == 1 else 'es'}"
    return f"{fmt_count(view.web_fetches, 'page')} fetched · {searches}"


def _family(family: str) -> str:
    """The class of a model family's colour: its categorical slot, as the themes give families theirs, or 'other'."""
    color = DARK.family.get(family)
    return f"c{CATEGORICAL.index(color) + 1}" if color in CATEGORICAL else "other"


# The style sheet


@dataclass(frozen=True)
class _Chrome:
    """A scheme's surfaces and inks: the dataviz skill's chart chrome, beside the theme's colours."""

    page: str
    surface: str
    text: str
    gridline: str
    border: str


_CHROME = {"light": _Chrome("#f9f9f9", "#ffffff", "#191919", "#e7e7e7", "rgba(11, 11, 11, 0.1)"),
           "dark": _Chrome("#0b0b0b", "#191919", "#efefef", "#303030", "rgba(255, 255, 255, 0.1)")}

_RULES = """
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--text);
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1120px; margin: 0 auto; padding: 24px 16px 40px; }
h1 { font-size: 20px; line-height: 1.3; margin: 0; }
h2 { font-size: 17px; margin: 0 0 14px; }
h3 { font-size: 14px; margin: 24px 0 8px; }
h2 .note, h3 .note { font-weight: 400; }
p { margin: 6px 0; }
.note { color: var(--muted); }
nav { display: flex; flex-wrap: wrap; gap: 4px 16px; margin-top: 12px; }
nav a { color: var(--muted); text-decoration: none; }
nav a:hover, nav a:focus-visible { color: var(--text); text-decoration: underline; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
section { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 20px;
  margin-top: 16px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(200px, 100%), 1fr)); gap: 12px; }
.tiles.three { grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr)); }
.tile { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; min-width: 0; }
.tile .label { color: var(--muted); font-size: 12px; margin: 0; }
.tile .value { font-size: 22px; font-weight: 600; line-height: 1.25; margin: 2px 0; overflow-wrap: anywhere; }
.tile .note { font-size: 12px; margin: 0; }
svg.spark { display: block; width: 100%; height: auto; margin-top: 8px; }
td svg.spark { width: 96px; margin: 0; }
.chart { overflow-x: auto; margin: 4px 0; }
.chart svg { display: block; }
.chart svg.wide { width: 100%; height: auto; min-width: 560px; }
svg.seg { display: block; width: 100%; max-width: 640px; height: auto; margin: 4px 0 8px; }
svg.meter { display: block; }
.scroll { overflow-x: auto; margin-bottom: 10px; }
table { border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: 4px 16px 4px 0; text-align: left; vertical-align: middle; }
th { color: var(--muted); font-size: 12px; font-weight: 500; border-bottom: 1px solid var(--axis);
  white-space: nowrap; }
td { border-bottom: 1px solid var(--gridline); }
.num { text-align: right; white-space: nowrap; }
.wide { min-width: 16em; }
details { margin-top: 6px; }
summary { color: var(--muted); cursor: pointer; font-size: 12px; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 14px; color: var(--muted); font-size: 12px; }
.swatch { display: inline-block; margin-right: 6px; vertical-align: -1px; }
code { font: 12px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
svg text { fill: var(--muted); font-size: 11px; }
svg text.peak { fill: var(--text); }
.grid { stroke: var(--gridline); }
.axis { stroke: var(--axis); }
.grid, .axis { stroke-width: 1; shape-rendering: crispEdges; }
.hit { fill: transparent; }
.day:hover .hit { fill: var(--gridline); }
.bar { fill: var(--accent); }
.spark { fill: var(--muted); }
.spark.last { fill: var(--accent); }
.near { fill: var(--watch); }
.added { fill: var(--added); }
.removed { fill: var(--removed); }
.other { fill: var(--other); }
.cell:hover, .mark:hover { stroke: var(--text); stroke-width: 1; }
.badge { white-space: nowrap; }
.glyph { font-weight: 700; }
.flag { color: var(--watch); font-weight: 700; }
footer { color: var(--muted); font-size: 12px; margin-top: 24px; }
"""


def _style() -> str:
    """The style sheet: the colours of the light scheme, of the dark one when the browser asks for it (unless
    --theme says light) or when --theme says dark, and the rules, which take the colours by name."""
    light, dark = _palette(LIGHT, _CHROME["light"]), _palette(DARK, _CHROME["dark"])
    schemes = (f"\n:root {{ color-scheme: light; {light} }}\n"
               "@media (prefers-color-scheme: dark) {\n"
               f'  :root:not([data-theme="light"]) {{ color-scheme: dark; {dark} }}\n}}\n'
               f':root[data-theme="dark"] {{ color-scheme: dark; {dark} }}')
    fills = [f".c{n} {{ fill: var(--c{n}); }}" for n in range(1, len(CATEGORICAL) + 1)]
    fills += [f".h{n} {{ fill: var(--h{n}); }}" for n in range(len(LIGHT.heat))]
    fills += [f".glyph.{status} {{ color: var(--{status}); }}" for status in BADGES]
    return schemes + _RULES + "\n".join(fills) + "\n"


def _palette(theme: Theme, chrome: _Chrome) -> str:
    """The colours of one scheme, as CSS custom properties."""
    colors = {"page": chrome.page, "surface": chrome.surface, "text": chrome.text, "muted": theme.muted,
              "gridline": chrome.gridline, "axis": theme.grid, "border": chrome.border, "accent": theme.accent,
              **{f"c{n}": color for n, color in enumerate(theme.categorical, 1)}, "other": theme.family["other"],
              **{f"h{n}": color for n, color in enumerate(theme.heat)}, "good": theme.good, "watch": theme.watch,
              "fix": theme.fix, "na": theme.na, "added": theme.added, "removed": theme.removed}
    return " ".join(f"--{name}: {color};" for name, color in colors.items())
