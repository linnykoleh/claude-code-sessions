"""Dataset: the facts of one period, read from the archive and ready for the screens.

Each response is priced at list price; one whose model has no price counts as unpriced, so totals become lower
bounds. Every fact gets its local day and its session's project (the session's first cwd). The --project filter
keeps the projects whose label is the given name or whose path contains it; --model keeps the responses of a
normalized model id or a family, and the other facts of the sessions that used it. A Dataset knows which days each
source covers, so a day without data is never shown as zero.

Loading also brings the previous period of equal length, for trends. It reads only the rows of the two periods,
through the archive's time indexes, and prices each response once. The responses of the 12 weeks that end with the
period, which only the weekly sparklines need, are read when they are first asked for."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from itertools import chain
from typing import TYPE_CHECKING, Any, NamedTuple

from .aggregate import project_labels
from .period import Period, day_start, local_day

if TYPE_CHECKING:
    from ..ingest.store import Store
    from ..pricing import PriceTable

TRAIL_WEEKS = 12  # how far back the weekly sparklines go
SOURCES = ("transcripts", "history", "stats_cache", "snapshots")
_TRAIL_DAYS = 7 * TRAIL_WEEKS
_SHORT_WINDOW = 200_000
_LONG_WINDOW = 1_000_000  # a turn above 200K on a 200K model ran on its 1M variant


@dataclass(frozen=True, slots=True)
class Msg:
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
    speed: str | None
    cache_ttl: int | None  # seconds: 3600 or 300


@dataclass(frozen=True, slots=True)
class Prompt:
    ts: float
    day: date
    session_id: str
    project: str | None
    source: str  # typed, suggestion_accepted, queued, sdk or unknown


@dataclass(frozen=True, slots=True)
class Edit:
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


@dataclass(frozen=True, slots=True)
class Tool:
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


@dataclass(frozen=True, slots=True)
class Event:
    ts: float
    day: date
    session_id: str
    project: str | None
    kind: str  # api_error, compaction, turn, interrupt, slash, hook_error, pr
    name: str | None
    value: float | None
    detail: str | None
    agent_kind: str


@dataclass(frozen=True, slots=True)
class Session:
    session_id: str
    project: str | None
    title: str | None
    first_ts: float | None
    last_ts: float | None
    version: str | None
    branches: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Snapshot:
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


@dataclass(eq=False)
class Dataset:
    """The facts of one period with the filters applied, each list in time order."""

    period: Period
    prices: PriceTable
    coverage: Coverage
    msgs: list[Msg]
    prompts: list[Prompt]
    edits: list[Edit]
    tools: list[Tool]
    events: list[Event]
    snapshots: list[Snapshot]  # never filtered: limits are the account's
    sessions: dict[str, Session]  # the sessions the facts above belong to
    labels: dict[str, str]  # project path → label, for every project in the archive
    history_prompts: dict[date, int]  # prompts of history.jsonl on the period's days before the transcripts
    stats_days: dict[date, dict]  # stats_cache_days rows of the period; empty when filtered (it has no projects)
    previous: Dataset | None = None  # the period of equal length just before, for trends
    _loader: _Loader | None = field(default=None, init=False, repr=False)
    _trail: list[Msg] | None = field(default=None, init=False, repr=False)

    @classmethod
    def load(cls, store: Store, period: Period, prices: PriceTable, *, project: str | None = None,
             model: str | None = None, with_previous: bool = True) -> Dataset:
        """Raises ValueError when --project or --model matches nothing in the archive."""
        loader = _Loader(store, prices, period.tz, project=project, model=model)
        ds = loader.dataset(period)
        if with_previous:
            ds.previous = loader.dataset(period.previous())
        return ds

    def active_session_ids(self) -> set[str]:
        """Sessions with at least one response or prompt in the period; a session of slash commands alone does not
        count."""
        return {m.session_id for m in self.msgs} | {p.session_id for p in self.prompts}

    def trail(self) -> list[Msg]:
        """The responses of the 12 weeks that end with the period, filters applied, for weekly sparklines. The weeks
        before what this Dataset holds are read from the archive on the first call, so its store must still be
        open; most screens never ask."""
        if self._trail is None:
            if self._loader is None:
                raise RuntimeError("this Dataset was not loaded from an archive, so it has no trail")
            self._trail = self._loader.trail(self)
        return self._trail

    def __repr__(self) -> str:
        return (f"Dataset({self.period.label}: {len(self.msgs)} responses, {len(self.prompts)} prompts, "
                f"{len(self.sessions)} sessions)")


def data_start(store: Store) -> float | None:
    """The first moment any source covers, where --period all begins; None for an empty archive."""
    firsts = [first for first, _ in store.coverage().values() if first is not None]
    return min(firsts) if firsts else None


class _ModelInfo(NamedTuple):
    model: str
    family: str
    window: int | None
    selected: bool  # passes the --model filter


# Equal times keep the archive's order (rowid), which the time indexes give without a sort.
_SESSIONS_SQL = "SELECT session_id, project, title, first_ts, last_ts, version, branches FROM sessions"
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
_SNAPSHOTS_SQL = ("SELECT ts, session_id, model, five_hour_pct, five_hour_resets, seven_day_pct, seven_day_resets, "
                  "cost_usd, context_pct FROM limit_snapshots WHERE ts >= ? AND ts < ? ORDER BY ts, session_id")
_HISTORY_SQL = "SELECT ts, project FROM history_entries WHERE kind = 'prompt' AND ts >= ? AND ts < ?"
_STATS_SQL = ("SELECT day, messages, sessions, tool_calls, tokens, tokens_by_model, tokens_version "
              "FROM stats_cache_days WHERE day >= ? AND day <= ? ORDER BY day")


class _Loader:
    """Reads one archive with one set of filters. The sessions, labels and model lookups it gathers once serve
    every span it loads."""

    def __init__(self, store: Store, prices: PriceTable, tz: tzinfo, *, project: str | None,
                 model: str | None) -> None:
        self.conn = store.conn
        self.prices = prices
        self.tz = tz
        self.session_rows = {row[0]: row for row in self.conn.execute(_SESSIONS_SQL)}
        self.project_by_session = {sid: row[1] for sid, row in self.session_rows.items()}
        history_projects = self.conn.execute("SELECT DISTINCT project FROM history_entries WHERE project IS NOT NULL")
        self.labels = project_labels(chain((path for path in self.project_by_session.values() if path),
                                           (path for (path,) in history_projects)))
        self.projects = None if project is None else self._matching_projects(project)
        self.model_filter = model
        self._wanted = self._wanted_models(model)
        self._models: dict[str, _ModelInfo] = {}
        if model is not None and not any(self._model(raw).selected for (raw,) in
                                         self.conn.execute("SELECT DISTINCT model FROM messages")):
            raise ValueError(f"no model matches {model!r}")
        self.coverage_ts = store.coverage()
        first_day, last_day = self.conn.execute("SELECT MIN(day), MAX(day) FROM stats_cache_days").fetchone()
        self.stats_span = None if first_day is None else (date.fromisoformat(first_day), date.fromisoformat(last_day))

    def dataset(self, period: Period) -> Dataset:
        start, end = period.start.timestamp(), period.end.timestamp()
        msgs = self.msgs(start, end)
        keep = self._session_filter(msgs)
        moment, tz, project_of = datetime.fromtimestamp, self.tz, self.project_by_session.get
        prompts = [Prompt(ts, moment(ts, tz).date(), sid, project_of(sid), source)
                   for sid, ts, source in self._rows(_PROMPTS_SQL, start, end) if keep(sid)]
        edits = [Edit(ts, moment(ts, tz).date(), sid, project_of(sid), path, added or 0, removed or 0, kind, op,
                      method)
                 for sid, ts, path, added, removed, kind, op, method in self._rows(_EDITS_SQL, start, end)
                 if keep(sid)]
        tools = [Tool(ts, moment(ts, tz).date(), sid, project_of(sid), tool, server, detail, bash,
                      None if error is None else bool(error), error_kind, denial, source, kind)
                 for sid, ts, tool, server, detail, bash, error, error_kind, denial, source, kind
                 in self._rows(_TOOLS_SQL, start, end) if keep(sid)]
        events = [Event(ts, moment(ts, tz).date(), sid, project_of(sid), kind, name, value, detail, agent_kind)
                  for sid, ts, kind, name, value, detail, agent_kind in self._rows(_EVENTS_SQL, start, end)
                  if keep(sid)]
        snapshots = [Snapshot(ts, moment(ts, tz).date(), sid or None, *numbers)
                     for ts, sid, *numbers in self._rows(_SNAPSHOTS_SQL, start, end)]
        used = {fact.session_id for fact in chain(msgs, prompts, edits, tools, events)}
        coverage = self.coverage(period)
        ds = Dataset(
            period=period, prices=self.prices, coverage=coverage, msgs=msgs, prompts=prompts, edits=edits,
            tools=tools, events=events, snapshots=snapshots,
            sessions={sid: self.session(sid) for sid in sorted(used) if sid in self.session_rows},
            labels=self.labels, history_prompts=self.history_prompts(period, coverage),
            stats_days=self.stats_days(period),
        )
        ds._loader = self
        return ds

    def msgs(self, start: float, end: float) -> list[Msg]:
        """The responses in [start, end) that pass the filters, each priced."""
        found: list[Msg] = []
        add, cost, projects = found.append, self.prices.cost, self.projects
        moment, tz, project_of = datetime.fromtimestamp, self.tz, self.project_by_session.get
        models, model_of = self._models, self._model
        for (sid, agent_id, agent_kind, agent_type, run_id, raw, ts, inp, out, cw5, cw1h, read, thinking, web_search,
             speed, geo, effort, cache_ttl, context, is_extra) in self._rows(_MSGS_SQL, start, end):
            project = project_of(sid)
            model = models.get(raw) or model_of(raw)
            if not model.selected or (projects is not None and project not in projects):
                continue
            usd = cost(raw, input=inp, output=out, cache_write_5m=cw5, cache_write_1h=cw1h, cache_read=read,
                       speed=speed, geo=geo, web_search=web_search)
            window = model.window
            if window == _SHORT_WINDOW and context is not None and context > _SHORT_WINDOW:
                window = _LONG_WINDOW
            add(Msg(ts, moment(ts, tz).date(), sid, project, agent_id, agent_kind, agent_type, run_id, model.model,
                    model.family, effort, inp, out, cw5, cw1h, read, thinking, web_search, context, window,
                    bool(is_extra), usd or 0.0, usd is not None, speed, cache_ttl))
        return found

    def trail(self, ds: Dataset) -> list[Msg]:
        """The responses of the 12 weeks that end with ds's period: those ds (and its previous period) hold, and
        the older ones, read now."""
        first = ds.period.days()[-1] - timedelta(days=_TRAIL_DAYS - 1)
        earliest = ds.previous if ds.previous is not None else ds
        older: list[Msg] = []
        if first < earliest.period.start.date():
            older = self.msgs(day_start(first, self.tz).timestamp(), earliest.period.start.timestamp())
        held = chain(older, ds.previous.msgs if ds.previous is not None else (), ds.msgs)
        return [m for m in held if m.day >= first]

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
        end = day_start(days[-1] + timedelta(days=1), self.tz).timestamp()
        for ts, project in self._rows(_HISTORY_SQL, start, end):
            day = local_day(ts, self.tz)
            if day in counts and (self.projects is None or project in self.projects):
                counts[day] += 1
        return counts

    def stats_days(self, period: Period) -> dict[date, dict]:
        """The stats cache's days in the period; none under a filter, since it cannot be split by project or
        model."""
        if self.projects is not None or self.model_filter is not None:
            return {}
        days = period.days()
        rows = self.conn.execute(_STATS_SQL, (days[0].isoformat(), days[-1].isoformat()))
        return {date.fromisoformat(day): {"messages": messages, "sessions": sessions, "tool_calls": tool_calls,
                                          "tokens": tokens,
                                          "tokens_by_model": None if by_model is None else json.loads(by_model),
                                          "tokens_version": version}
                for day, messages, sessions, tool_calls, tokens, by_model, version in rows}

    def session(self, session_id: str) -> Session:
        sid, project, title, first_ts, last_ts, version, branches = self.session_rows[session_id]
        return Session(sid, project, title, first_ts, last_ts, version, tuple(json.loads(branches or "[]")))

    def _rows(self, sql: str, start: float, end: float) -> Iterator[Any]:
        return self.conn.execute(sql, (start, end))

    def _live(self, source: str, period_last: date) -> tuple[date, date] | None:
        """A live source covers its first day through its last one, or through the end of the period when that
        is later: a day it recorded nothing on had no activity."""
        first_ts, last_ts = self.coverage_ts.get(source, (None, None))
        first = self._safe_day(first_ts)
        if first is None:
            return None
        last = self._safe_day(last_ts) or first
        return first, max(last, period_last)

    def _safe_day(self, ts: float | None) -> date | None:
        if ts is None:
            return None
        try:
            return local_day(ts, self.tz)
        except (OverflowError, OSError, ValueError):  # a time no date can be made of
            return None

    def _matching_projects(self, needle: str) -> set[str]:
        wanted = needle.strip().casefold()
        found = {path for path, label in self.labels.items()
                 if label.casefold() == wanted or wanted in path.casefold()}
        if not found:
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
            info = self._models[raw] = _ModelInfo(normalized, family, self.prices.context_window(raw), selected)
        return info

    def _session_filter(self, msgs: list[Msg]) -> Callable[[str], bool]:
        """Which sessions the period's other facts may come from: with --model those whose responses passed the
        filter, else those of the selected projects."""
        if self.model_filter is not None:
            return {m.session_id for m in msgs}.__contains__
        if self.projects is not None:
            projects, project_of = self.projects, self.project_by_session.get
            return lambda sid: project_of(sid) in projects
        return lambda sid: True
