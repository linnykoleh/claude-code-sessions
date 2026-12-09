"""Dataset: the facts of one period, read from the archive and ready for the screens.

Each response is priced at list price; one whose model has no price counts as unpriced, so totals become lower
bounds. Every fact gets its local day and its session's project (the session's first cwd). The --project filter
keeps the projects whose label is the given name or whose path contains it; --model keeps the responses of a
normalized model id or a family, and the other facts of the sessions that used it. A Dataset knows which days each
source covers, so a day without data is never shown as zero.

Loading reads what every screen needs: the coverage, the sessions open during the period and the project labels.
Each list of facts, the history prompts and the stats-cache days are read through the archive's time indexes the
first time they are asked for, and kept, so a screen pays only for what it shows. The previous period of equal
length, for trends, works the same way, and so do the 12 weeks of responses behind the weekly sparklines and the
turns that run past the period's end, for Claude's time. The archive must still be open by then; once it is
closed, asking for something not read yet raises RuntimeError.

Text that a transcript can carry from a repository or a web page is cleaned as it is read (ccs.stat.text.clean), so
no screen, --json or --csv prints a control character from it: session titles, project paths and so their labels,
branches, model ids, agent types, the names of tools, MCP servers, skills and commands, event details and the paths
of edited files. Each distinct text is cleaned once. Ids, which join the tables, and the fixed values that Claude
Code and ccs stat write (kinds, sources, categories) are kept as they are.

The records are named tuples: immutable like frozen dataclasses, which take several times as long to build, and
that time counts at 100K responses."""

from __future__ import annotations

import json
import sqlite3
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta, tzinfo
from functools import cached_property, lru_cache
from itertools import chain
from typing import TYPE_CHECKING, Any, NamedTuple

from ..text import clean
from .aggregate import project_labels
from .period import Period, day_start, local_day, safe_local_day

if TYPE_CHECKING:
    from ..ingest.store import Store
    from ..pricing import PriceTable

TRAIL_WEEKS = 12  # how far back the weekly sparklines go
SOURCES = ("transcripts", "history", "stats_cache", "snapshots")
_TRAIL_DAYS = 7 * TRAIL_WEEKS
_ONE_DAY = timedelta(days=1)
_SHORT_WINDOW = 200_000
_LONG_WINDOW = 1_000_000  # a session with a turn above 200K on a 200K model ran on that model's 1M variant


class Msg(NamedTuple):
    """One response of the model, or one extra iteration of it (is_extra), priced."""

    ts: float
    day: date
    session_id: str
    project: str | None
    agent_id: str | None
    agent_kind: str  # 'main' | 'subagent' | 'workflow'
    agent_type: str | None
    run_id: str | None
    model: str  # normalized id, e.g. 'claude-opus-5-5'
    family: str  # 'opus', 'sonnet', 'haiku', 'fable', 'mythos', 'legacy'; 'other' when not in the price table
    effort: str | None
    input: int
    output: int  # thinking included
    cw5: int
    cw1h: int
    read: int
    thinking: int
    web_search: int
    context: int | None  # input + cache writes + cache read; None on extra iterations
    window: int | None  # the model's context window; None when the model is not in the price table
    is_extra: bool
    cost: float  # USD at list price; 0 when not priced
    priced: bool
    speed: str | None  # 'fast' in fast mode, which a model id ending in -fast means too (PriceTable.is_fast)
    cache_ttl: int | None  # seconds: 3600 or 300


class Prompt(NamedTuple):
    ts: float
    day: date
    session_id: str
    project: str | None
    source: str  # typed, suggestion_accepted, queued, sdk or unknown


class Edit(NamedTuple):
    ts: float
    day: date
    session_id: str
    project: str | None
    file_path: str | None
    added: int
    removed: int
    agent_kind: str
    op: str  # create, update, edit or notebook
    method: str  # patch, content or difflib


class Tool(NamedTuple):
    ts: float
    day: date
    session_id: str
    project: str | None
    tool: str
    mcp_server: str | None
    detail: str | None  # the skill or subagent type
    bash_category: str | None  # comma-joined categories, e.g. 'test,git_commit': test with ingest.bash.categories()
    is_error: bool | None  # None: no result was seen
    error_kind: str | None
    denial_kind: str | None
    decision_source: str | None
    agent_kind: str


class Event(NamedTuple):
    ts: float
    day: date
    session_id: str
    project: str | None
    kind: str  # api_error, compaction, turn, interrupt, slash, hook_error, pr
    name: str | None
    value: float | None
    detail: str | None
    agent_kind: str


class Session(NamedTuple):
    session_id: str
    project: str | None
    title: str | None
    first_ts: float | None
    last_ts: float | None
    version: str | None
    branches: tuple[str, ...]


class Snapshot(NamedTuple):
    """The status line's limits at one moment; they describe the whole account."""

    ts: float
    day: date
    session_id: str | None
    model: str | None
    five_hour_pct: float | None
    five_hour_resets: float | None
    seven_day_pct: float | None
    seven_day_resets: float | None
    cost_usd: float | None
    context_pct: float | None


@dataclass(frozen=True)
class Coverage:
    """The first and last day each source covers; None when it has no data. Transcripts, history and snapshots
    are live, so they cover every day from their first one through the end of the period; the stats cache is a
    copy that covers its own days. Coverage describes the sources whatever the filters."""

    transcripts: tuple[date, date] | None
    history: tuple[date, date] | None
    stats_cache: tuple[date, date] | None
    snapshots: tuple[date, date] | None

    def covers(self, day: date, source: str = "transcripts") -> bool:
        span = self._span(source)
        return span is not None and span[0] <= day <= span[1]

    def covers_period(self, period: Period, source: str = "transcripts") -> bool:
        span = self._span(source)
        days = period.days()
        return span is not None and span[0] <= days[0] and days[-1] <= span[1]

    def _span(self, source: str) -> tuple[date, date] | None:
        if source not in SOURCES:
            raise ValueError(f"unknown source {source!r}: use {', '.join(SOURCES)}")
        return getattr(self, source)


class Dataset:
    """The facts of one period with the filters applied, each list in time order. Made by Dataset.load; each list
    is read from the archive the first time it is asked for (see the module's docstring)."""

    def __init__(self, period: Period, prices: PriceTable, coverage: Coverage, sessions: dict[str, Session],
                 labels: dict[str, str], *, loader: _Loader, keep: Callable[[str], bool]) -> None:
        self.period = period
        self.prices = prices
        self.coverage = coverage
        # The sessions open during the period (their first and last record bound it) that pass the filters, in
        # order of their start: look a fact's session up here, and count with active_session_ids().
        self.sessions = sessions
        self.labels = labels  # project path → label, for every project in the archive
        self.previous: Dataset | None = None  # the period of equal length just before, for trends
        self._loader = loader
        self._keep = keep  # the sessions whose prompts, edits, tool calls and events pass the filters

    @classmethod
    def load(cls, store: Store, period: Period, prices: PriceTable, *, project: str | None = None,
             model: str | None = None, with_previous: bool = True) -> Dataset:
        """Raises ValueError for a blank --project or --model, and for one that matches nothing in an archive that
        has projects or models; a fresh, empty archive gives an empty Dataset instead."""
        loader = _Loader(store, prices, period.tz, project=project, model=model)
        ds = loader.dataset(period)
        if with_previous:
            ds.previous = loader.dataset(period.previous())
        return ds

    @cached_property
    def msgs(self) -> list[Msg]:
        """The responses, each priced."""
        return self._loader.msgs(self._days)

    @cached_property
    def prompts(self) -> list[Prompt]:
        return self._loader.prompts(self._days, self._keep)

    @cached_property
    def edits(self) -> list[Edit]:
        return self._loader.edits(self._days, self._keep)

    @cached_property
    def tools(self) -> list[Tool]:
        return self._loader.tools(self._days, self._keep)

    @cached_property
    def events(self) -> list[Event]:
        return self._loader.events(self._days, self._keep)

    @cached_property
    def turns_past_end(self) -> list[Event]:
        """The turns that began before the period's end and ended after it. A turn's event comes at its end, so
        `events` leaves them out, though their part inside the period is Claude's time too (timeview.claude_time)."""
        return self._loader.turns_past_end(self.period, self.sessions)

    @cached_property
    def snapshots(self) -> list[Snapshot]:
        """Never filtered: the limits are the account's."""
        return self._loader.snapshots(self._days)

    @cached_property
    def history_prompts(self) -> dict[date, int]:
        """Prompts of history.jsonl per day, on the period's days that it covers and the transcripts do not."""
        return self._loader.history_prompts(self.period, self.coverage)

    @cached_property
    def stats_days(self) -> dict[date, dict]:
        """The stats_cache_days rows of the period; empty under a filter, since the cache has no projects or
        models."""
        return self._loader.stats_days(self.period)

    def active_session_ids(self) -> set[str]:
        """Sessions with at least one response or prompt in the period; a session of slash commands alone does not
        count."""
        return {m.session_id for m in self.msgs} | {p.session_id for p in self.prompts}

    def trail(self) -> list[Msg]:
        """The responses of the 12 weeks that end with the period, filters applied, for weekly sparklines. Those
        this Dataset and its previous one hold are reused; the older weeks are read on the first call."""
        return self._trail

    @cached_property
    def _trail(self) -> list[Msg]:
        return self._loader.trail(self)

    @cached_property
    def _days(self) -> _Days:
        return _local_days(self.period.days(), self.period.tz)

    def __repr__(self) -> str:
        return f"Dataset({self.period.label}: {len(self.sessions)} sessions)"  # never reads, never prints facts


def data_start(store: Store, tz: tzinfo) -> float | None:
    """The first moment any source covers, where --period all begins; None for an empty archive. The stats cache
    counts whole local days, so it begins at the start of its first day in `tz`. A time no date can be made of
    counts as no data, as everywhere in the Dataset."""
    firsts = [first for source, (first, _) in store.coverage().items()
              if source != "stats_cache" and safe_local_day(first, tz) is not None]
    (first_day,) = store.conn.execute("SELECT MIN(day) FROM stats_cache_days").fetchone()
    if first_day is not None:
        firsts.append(day_start(date.fromisoformat(first_day), tz).timestamp())
    return min(firsts) if firsts else None


class _ModelInfo(NamedTuple):
    model: str  # normalized, then cleaned
    family: str
    window: int | None
    selected: bool  # passes the --model filter
    fast: bool  # the id names fast mode, as Foundry's '-fast' ids do: its responses ran in it whatever their speed


class _Cleaned(dict[str | None, str | None]):
    """Text read from the archive → the same text cleaned (ccs.stat.text.clean), each computed on its first lookup:
    names and paths repeat from row to row, and a lookup costs less than a check."""

    def __missing__(self, text: str | None) -> str | None:
        self[text] = cleaned = clean(text)
        return cleaned


# Equal times keep the archive's order (rowid), which the time indexes give without a sort.
_SESSIONS_SQL = ("SELECT session_id, project, title, first_ts, last_ts, version, branches FROM sessions "
                 "ORDER BY first_ts, session_id")
_HISTORY_PROJECTS_SQL = "SELECT DISTINCT project FROM history_entries WHERE project IS NOT NULL AND project != ''"
_MODELS_SQL = "SELECT DISTINCT model FROM messages"
_MODEL_SESSIONS_SQL = "SELECT DISTINCT session_id, model FROM messages WHERE ts >= ? AND ts < ?"
# The (session, model) pairs with a context above a size, of the sessions with a response in [start, end): all of
# their responses, also those outside the days read.
_LONG_CONTEXT_SQL = ("SELECT DISTINCT session_id, model FROM messages WHERE context > ? AND session_id IN "
                     "(SELECT session_id FROM messages WHERE ts >= ? AND ts < ?)")
_MSGS_SQL = ("SELECT session_id, agent_id, agent_kind, agent_type, run_id, model, ts, input, output, cache_write_5m, "
             "cache_write_1h, cache_read, thinking, web_search, speed, geo, effort, cache_ttl, context, is_extra "
             "FROM messages WHERE ts >= ? AND ts < ? ORDER BY ts, rowid")
_PROMPTS_SQL = "SELECT session_id, ts, source FROM prompts WHERE ts >= ? AND ts < ? ORDER BY ts, rowid"
_EDITS_SQL = ("SELECT session_id, ts, file_path, added, removed, agent_kind, op, method FROM edits "
              "WHERE ts >= ? AND ts < ? ORDER BY ts, rowid")
_TOOLS_SQL = ("SELECT session_id, ts, tool, mcp_server, detail, bash_category, is_error, error_kind, denial_kind, "
              "decision_source, agent_kind FROM tool_calls WHERE ts >= ? AND ts < ? ORDER BY ts, rowid")
_EVENTS_SQL = ("SELECT session_id, ts, kind, name, value, detail, agent_kind FROM events "
               "WHERE ts >= ? AND ts < ? ORDER BY ts, rowid")
_TURNS_PAST_END_SQL = ("SELECT session_id, ts, kind, name, value, detail, agent_kind FROM events "
                       "WHERE ts >= ? AND ts <= ? AND kind = 'turn' AND ts - value < ? ORDER BY ts, rowid")
_SNAPSHOTS_SQL = ("SELECT ts, session_id, model, five_hour_pct, five_hour_resets, seven_day_pct, seven_day_resets, "
                  "cost_usd, context_pct FROM limit_snapshots WHERE ts >= ? AND ts < ? ORDER BY ts, session_id")
_HISTORY_SQL = "SELECT ts, project FROM history_entries WHERE kind = 'prompt' AND ts >= ? AND ts < ?"
_STATS_SPAN_SQL = "SELECT MIN(day), MAX(day) FROM stats_cache_days"
_STATS_SQL = ("SELECT day, messages, sessions, tool_calls, tokens, tokens_by_model, tokens_version "
              "FROM stats_cache_days WHERE day >= ? AND day <= ? ORDER BY day")


class _Loader:
    """Reads one archive with one set of filters. The sessions, labels, model lookups and cleaned texts it gathers
    once serve every period it reads, and every table its Datasets ask for later. Records are built with _make from
    one tuple, half the cost of a call with as many arguments."""

    def __init__(self, store: Store, prices: PriceTable, tz: tzinfo, *, project: str | None,
                 model: str | None) -> None:
        _check_not_blank("--project", project, "a project name or part of its path")
        _check_not_blank("--model", model, "a model id or a family such as opus")
        self.conn = store.conn
        self.prices = prices
        self.tz = tz
        self.cleaned = _Cleaned()
        self.sessions = [_session(row, self.cleaned) for row in self._rows(_SESSIONS_SQL)]
        self.project_by_session = {s.session_id: s.project for s in self.sessions}
        history_projects = (self.cleaned[path] for (path,) in self._rows(_HISTORY_PROJECTS_SQL))
        self.labels = project_labels(chain((path for path in self.project_by_session.values() if path),
                                           history_projects))
        self.projects = None if project is None else self._matching_projects(project)
        self.model_filter = model
        self._wanted = self._wanted_models(model)
        self._models: dict[str, _ModelInfo] = {}
        if model is not None:
            known = [raw for (raw,) in self._rows(_MODELS_SQL)]
            if known and not any(self._model(raw).selected for raw in known):
                raise ValueError(f"no model matches {model!r}")
        self.coverage_ts = store.coverage()
        first_day, last_day = self._rows(_STATS_SPAN_SQL).fetchone()
        self.stats_span = None if first_day is None else (date.fromisoformat(first_day), date.fromisoformat(last_day))

    def dataset(self, period: Period) -> Dataset:
        start, end = period.start.timestamp(), period.end.timestamp()
        keep = self._session_filter(start, end)
        sessions = {s.session_id: s for s in self.sessions
                    if s.first_ts is not None and s.last_ts is not None and s.first_ts < end and s.last_ts >= start
                    and keep(s.session_id)}
        return Dataset(period, self.prices, self.coverage(period), sessions, self.labels, loader=self, keep=keep)

    def msgs(self, days: _Days) -> list[Msg]:
        """The responses of these days that pass the filters, each priced. A response gets its model's window, or the
        1M of its variant when its session went past 200K on that model in any response: the session ran on it."""
        start, end, day_of = days
        found: list[Msg] = []
        add, make, cost, projects = found.append, Msg._make, self.prices.cost, self.projects
        project_of, models, model_of, cleaned = self.project_by_session.get, self._models, self._model, self.cleaned
        long_context = set(self._rows(_LONG_CONTEXT_SQL, _SHORT_WINDOW, start, end))
        for (sid, agent_id, agent_kind, agent_type, run_id, raw, ts, inp, out, cw5, cw1h, read, thinking, web_search,
             speed, geo, effort, cache_ttl, context, is_extra) in self._rows(_MSGS_SQL, start, end):
            project = project_of(sid)
            model = models.get(raw) or model_of(raw)
            if not model.selected or (projects is not None and project not in projects):
                continue
            usd = cost(raw, input=inp, output=out, cache_write_5m=cw5, cache_write_1h=cw1h, cache_read=read,
                       speed=speed, geo=geo, web_search=web_search)
            window = model.window
            if window == _SHORT_WINDOW and (sid, raw) in long_context:
                window = _LONG_WINDOW
            add(make((ts, day_of(ts), sid, project, agent_id, agent_kind, cleaned[agent_type], run_id, model.model,
                      model.family, effort, inp, out, cw5, cw1h, read, thinking, web_search, context, window,
                      bool(is_extra), usd or 0.0, usd is not None, "fast" if model.fast else speed, cache_ttl)))
        return found

    def prompts(self, days: _Days, keep: Callable[[str], bool]) -> list[Prompt]:
        start, end, day_of = days
        project_of = self.project_by_session.get
        return [Prompt._make((ts, day_of(ts), sid, project_of(sid), source))
                for sid, ts, source in self._rows(_PROMPTS_SQL, start, end) if keep(sid)]

    def edits(self, days: _Days, keep: Callable[[str], bool]) -> list[Edit]:
        start, end, day_of = days
        project_of, cleaned = self.project_by_session.get, self.cleaned
        return [Edit._make((ts, day_of(ts), sid, project_of(sid), cleaned[path], added or 0, removed or 0, kind, op,
                            method))
                for sid, ts, path, added, removed, kind, op, method in self._rows(_EDITS_SQL, start, end)
                if keep(sid)]

    def tools(self, days: _Days, keep: Callable[[str], bool]) -> list[Tool]:
        start, end, day_of = days
        project_of, cleaned = self.project_by_session.get, self.cleaned
        return [Tool._make((ts, day_of(ts), sid, project_of(sid), cleaned[tool], cleaned[server], cleaned[detail],
                            bash, None if error is None else bool(error), error_kind, denial, source, kind))
                for sid, ts, tool, server, detail, bash, error, error_kind, denial, source, kind
                in self._rows(_TOOLS_SQL, start, end) if keep(sid)]

    def events(self, days: _Days, keep: Callable[[str], bool]) -> list[Event]:
        start, end, day_of = days
        project_of, cleaned = self.project_by_session.get, self.cleaned
        return [Event._make((ts, day_of(ts), sid, project_of(sid), kind, cleaned[name], value, cleaned[detail],
                             agent_kind))
                for sid, ts, kind, name, value, detail, agent_kind in self._rows(_EVENTS_SQL, start, end)
                if keep(sid)]

    def turns_past_end(self, period: Period, sessions: dict[str, Session]) -> list[Event]:
        """The turns of these sessions (a Dataset's: open during the period, filters applied) that began before the
        period's end and whose event comes after it. That event is a record of its session, so it is no later than
        the session's last record: when no session went on past the end, as when the period ends today, nothing is
        read. Each has the local day it ended on; one that no date can be made of is left out."""
        end = period.end.timestamp()
        last = max((s.last_ts for s in sessions.values() if s.last_ts >= end), default=None)
        if last is None:
            return []
        found: list[Event] = []
        project_of, cleaned = self.project_by_session.get, self.cleaned
        for sid, ts, kind, name, value, detail, agent_kind in self._rows(_TURNS_PAST_END_SQL, end, last, end):
            day = safe_local_day(ts, self.tz)
            if sid in sessions and day is not None:
                found.append(Event._make((ts, day, sid, project_of(sid), kind, cleaned[name], value, cleaned[detail],
                                          agent_kind)))
        return found

    def snapshots(self, days: _Days) -> list[Snapshot]:
        start, end, day_of = days
        cleaned = self.cleaned
        return [Snapshot._make((ts, day_of(ts), sid or None, cleaned[model], *numbers))
                for ts, sid, model, *numbers in self._rows(_SNAPSHOTS_SQL, start, end)]

    def trail(self, ds: Dataset) -> list[Msg]:
        """The responses of the 12 weeks that end with ds's period: those of ds, and of its previous period when
        the weeks reach into it, then the older ones, read now."""
        first = ds.period.days()[-1] - timedelta(days=_TRAIL_DAYS - 1)
        held = [ds.previous, ds] if ds.previous is not None and first < ds.period.start.date() else [ds]
        older_days = [first + timedelta(days=n) for n in range((held[0].period.start.date() - first).days)]
        older = self.msgs(_local_days(older_days, self.tz)) if older_days else []
        return [m for m in chain(older, *(part.msgs for part in held)) if m.day >= first]

    def coverage(self, period: Period) -> Coverage:
        last = period.days()[-1]
        return Coverage(transcripts=self._live("transcripts", last), history=self._live("history", last),
                        stats_cache=self.stats_span, snapshots=self._live("snapshots", last))

    def history_prompts(self, period: Period, coverage: Coverage) -> dict[date, int]:
        """Prompts per day from history.jsonl, for the days of the period it covers and the transcripts do not.
        History has no models, so with --model there are none."""
        if self.model_filter is not None:
            return {}
        days = [d for d in period.days() if coverage.covers(d, "history") and not coverage.covers(d, "transcripts")]
        if not days:
            return {}
        counts = dict.fromkeys(days, 0)
        start = day_start(days[0], self.tz).timestamp()
        end = day_start(days[-1] + _ONE_DAY, self.tz).timestamp()
        projects, cleaned = self.projects, self.cleaned  # the chosen projects' paths are cleaned ones
        for ts, project in self._rows(_HISTORY_SQL, start, end):
            day = local_day(ts, self.tz)
            if day in counts and (projects is None or cleaned[project] in projects):
                counts[day] += 1
        return counts

    def stats_days(self, period: Period) -> dict[date, dict]:
        """The stats cache's days in the period; none under a filter, since it cannot be split by project or
        model."""
        if self.projects is not None or self.model_filter is not None:
            return {}
        days = period.days()
        rows = self._rows(_STATS_SQL, days[0].isoformat(), days[-1].isoformat())
        return {date.fromisoformat(day): {"messages": messages, "sessions": sessions, "tool_calls": tool_calls,
                                          "tokens": tokens, "tokens_by_model": self._by_model(by_model),
                                          "tokens_version": version}
                for day, messages, sessions, tool_calls, tokens, by_model, version in rows}

    def _by_model(self, text: str | None) -> dict[str, int] | None:
        """A stats-cache day's tokens per model from their JSON, with the model ids cleaned."""
        if text is None:
            return None
        cleaned = self.cleaned
        return {cleaned[model]: count for model, count in json.loads(text).items()}

    def _rows(self, sql: str, *params: Any) -> sqlite3.Cursor:
        """Runs a query. The tables are read after loading, so a store closed since then gets its own message."""
        try:
            return self.conn.execute(sql, params)
        except sqlite3.ProgrammingError:
            if _is_open(self.conn):
                raise
            raise RuntimeError("the archive is closed") from None

    def _live(self, source: str, period_last: date) -> tuple[date, date] | None:
        """A live source covers its first day through its last one, or through the end of the period when that
        is later: a day it recorded nothing on had no activity."""
        first_ts, last_ts = self.coverage_ts.get(source, (None, None))
        first = safe_local_day(first_ts, self.tz)
        if first is None:
            return None
        last = safe_local_day(last_ts, self.tz) or first
        return first, max(last, period_last)

    def _matching_projects(self, needle: str) -> set[str]:
        wanted = needle.strip().casefold()
        found = {path for path, label in self.labels.items()
                 if label.casefold() == wanted or wanted in path.casefold()}
        if not found and self.labels:  # an archive that knows no project yet shows its empty state instead
            raise ValueError(f"no project matches {needle!r}")
        return found

    def _wanted_models(self, model: str | None) -> tuple[str, set[str]] | None:
        """(family, normalized ids) that --model selects: 'opus', 'opus-5-5' or 'claude-opus-5-5-20261101'."""
        if model is None:
            return None
        needle = model.strip().lower()
        normalized = self.prices.normalize(needle)
        return needle, {normalized, f"claude-{normalized}"}

    def _model(self, raw: str) -> _ModelInfo:
        info = self._models.get(raw)
        if info is None:
            normalized, family = self.prices.normalize(raw), self.prices.family(raw)
            selected = self._wanted is None or family == self._wanted[0] or normalized in self._wanted[1]
            info = self._models[raw] = _ModelInfo(clean(normalized), family, self.prices.context_window(raw), selected,
                                                  self.prices.is_fast(raw))
        return info

    def _session_filter(self, start: float, end: float) -> Callable[[str], bool]:
        """Which sessions a period's facts other than responses may come from: under --model those with a response
        in [start, end) that passes the filters, under --project those of the chosen projects, else all."""
        projects, project_of = self.projects, self.project_by_session.get
        if self.model_filter is not None:
            return {sid for sid, raw in self._rows(_MODEL_SESSIONS_SQL, start, end)
                    if self._model(raw).selected and (projects is None or project_of(sid) in projects)}.__contains__
        if projects is not None:
            return lambda sid: project_of(sid) in projects
        return lambda sid: True


def _check_not_blank(flag: str, value: str | None, wanted: str) -> None:
    if value is not None and not value.strip():
        raise ValueError(f"{flag} is empty: give {wanted}")


def _session(row: tuple[Any, ...], cleaned: _Cleaned) -> Session:
    session_id, project, title, first_ts, last_ts, version, branches = row
    return Session(session_id, cleaned[project], cleaned[title], first_ts, last_ts, version, _branches(branches))


@lru_cache(maxsize=4096)
def _branches(text: str | None) -> tuple[str, ...]:
    """A session's branches from their JSON list, cleaned; sessions share a few lists ('["main"]'), so each is
    parsed once."""
    return tuple(map(clean, json.loads(text or "[]")))


class _Days(NamedTuple):
    """[start, end) of consecutive local days, and the day of a moment inside."""

    start: float
    end: float
    day_of: Callable[[float], date]


def _local_days(days: Sequence[date], tz: tzinfo) -> _Days:
    """The bounds of consecutive local days. The day of a moment is a search among the days' first moments: what
    local_day gives, clock changes included, without converting each moment."""
    starts = [day_start(day, tz).timestamp() for day in days]

    def day_of(ts: float) -> date:
        return days[bisect_right(starts, ts) - 1]

    return _Days(starts[0], day_start(days[-1] + _ONE_DAY, tz).timestamp(), day_of)


def _is_open(conn: sqlite3.Connection) -> bool:
    try:
        return conn.total_changes >= 0
    except sqlite3.ProgrammingError:  # sqlite3 refuses any use of a closed connection
        return False
