"""The data of the board that `ccs stat` opens in the browser: every day the transcripts cover, each project's agent
time, cost and tokens per day (and per hour of the last day, today), and each session's project, first and last day,
start, agent time and cost, with the figures the pages of usage and insights add up, without its title: the page
lists no sessions, `ccs` does. A session counts in every period it was active in. The page filters and sums them
itself (render/board.html).

Agent time is a session's active time (aggregate.active_spans): the gaps between its prompts, responses and tool
calls, each cut to five minutes. Sessions that run at once each count theirs, so the sessions add up to the total,
which can run past the hours of the overview, where time two sessions share counts once.

A project's colour follows its rank by agent time over the whole archive, so a filter never repaints it: the first
six take the categorical slots, each one after them a hue of its own (project_colour), on the chart as in the list.

A session's figures, under short keys and left out when zero (the page reads a missing one as 0):

    p, d, e, m, ts      its project's rank, first and last day (indexes of `days`), start minute of the day, start
    time, cost          agent time in seconds, dollars at list price
    dy                  each of its days: [[day, prompts, lines added, lines removed, pull requests linked, input,
                        output, cache writes, cache reads]…], so that a period adds up only its own days
    fam                 dollars by day and model family: [[day, "opus", 1.2]…]
    hw                  prompts by day and local hour: [[day, hour, prompts]…]
    tm, ta              tokens of its main thread and of its agents: [input, cache writes, cache reads, responses]
    cm, cl              dollars of the main thread, and of its turns whose context ran over LONG_TURN tokens
    cx, ce              dollars of the replies at max effort, and of the replies that say their effort
    ca, ct              dollars of its agents (subagents and workflow agents), and of those on TOP_TIER models
    cb, nb              dollars paid to write the cache again after a break longer than its lifetime, and how often
    ed, ck              1 when it edited code, 1 when a test, lint or build ran after its last edit of code
    nc, ne, fe          tool calls, edits that ran and edits that failed
    ps                  tool calls that waited for the person's permission or that auto mode blocked
    ir, lm, hk, cp      interruptions of its main thread, requests refused at a plan limit, hook errors, compactions

The habits (tm and ta, and cm to cp) are the whole session's, counted in every period it was active in; the
thresholds the page judges them by are those of ccs stat's former habit checks: Claude Code's docs, and guesses
where the docs say nothing."""

from __future__ import annotations

import colorsys
from collections import Counter, defaultdict
from datetime import date, datetime, time
from itertools import chain
from operator import attrgetter
from pathlib import PurePath
from typing import TYPE_CHECKING, Any

from ..ingest.bash import categories
from ..ingest.tools import EDIT_TOOLS
from .aggregate import active_spans, seconds_by_day, tokens_total
from .projects import NO_PROJECT, hidden_projects

if TYPE_CHECKING:
    from collections.abc import Iterable

    from ..pricing import PriceTable
    from .dataset import Dataset, Msg

# Apple's system blue, orange, teal, purple, pink and green, as ccs's list takes Apple's system blue
CATEGORICAL = ("#0a84ff", "#ff9f0a", "#30b0c7", "#bf5af2", "#ff375f", "#34c759")

LONG_TURN = 400_000  # tokens of context: a turn of the main thread over it is long
TOP_TIER = frozenset({"opus", "fable", "mythos"})  # the families an agent rarely needs
CODE = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".java", ".kt", ".rb", ".rs", ".c", ".cc", ".cpp",
                  ".h", ".cs", ".php", ".swift", ".scala", ".sh", ".sql", ".vue", ".svelte"})
CHECKS = frozenset({"test", "lint", "build"})  # the Bash commands that check an edit
ASKED = frozenset({"user_temporary", "user_permanent", "user_reject"})  # the person allowed or refused it by hand
BLOCKED = frozenset({"automode-blocked"})
REFUSED = 429  # the status of a request refused because a window of the plan was full
CACHE_TTL, AGENT_TTL = 3600, 300  # seconds a cache lives when a request does not say: main thread, agents
COLD = 0.5  # a request after a break that read less of its input from the cache than this rebuilt it
# A row of a session's day (dy) after its day: prompts, lines added and removed, pull requests, then tokens
DAY_ROW = ("prompts", "added", "removed", "pulls", "input", "output", "cache writes", "cache reads")
DY_PROMPTS, DY_ADDED, DY_REMOVED, DY_PULLS, DY_INPUT, DY_OUTPUT, DY_WRITE, DY_READ = range(len(DAY_ROW))


def build_board(ds: Dataset, *, made: datetime, anonymize: bool = False) -> dict[str, Any]:
    days = ds.period.days()
    index = {day: i for i, day in enumerate(days)}
    hidden = hidden_projects(ds) if anonymize else {}

    def label(path: str | None) -> str:
        if path in hidden:
            return hidden[path]
        return NO_PROJECT if path is None else ds.labels.get(path, path)

    times: dict[str, list[float]] = defaultdict(list)
    project_of: dict[str, str | None] = {}
    for fact in chain(ds.msgs, ds.prompts, ds.tools):
        times[fact.session_id].append(fact.ts)
        project_of[fact.session_id] = fact.project
    spans = {sid: active_spans(ts) for sid, ts in times.items()}

    cost: Counter[str] = Counter()
    zeros = [0.0] * len(days)
    by_project: dict[str | None, dict[str, list[float]]] = defaultdict(
        lambda: {"time": zeros.copy(), "cost": zeros.copy(), "tokens": zeros.copy()})
    for m in ds.msgs:
        cost[m.session_id] += m.cost
        row = by_project[m.project]
        row["cost"][index[m.day]] += m.cost
        row["tokens"][index[m.day]] += tokens_total(m)
    project_spans: dict[str | None, list[tuple[float, float]]] = defaultdict(list)
    for sid, session_spans in spans.items():
        project_spans[project_of[sid]].extend(session_spans)
    for path, its_spans in project_spans.items():
        seconds = seconds_by_day(its_spans, ds.period)  # not merged: each session counts its own time
        by_project[path]["time"] = [seconds[day] for day in days]
    hours = _today_by_hour(ds, days[-1], project_spans)

    ranked = sorted(by_project, key=lambda path: (-sum(by_project[path]["time"]), label(path).casefold()))
    slot = {path: n for n, path in enumerate(ranked)}
    prompted = {p.session_id for p in ds.prompts}
    figures = _session_figures(ds, index)
    sessions = []
    for sid, ts in times.items():
        if not cost[sid] and sid not in prompted:
            continue  # tool calls alone: nothing asked, nothing answered
        start, end = (datetime.fromtimestamp(t, ds.period.tz) for t in (min(ts), max(ts)))
        sessions.append({
            "p": slot[project_of[sid]], "d": index.get(start.date(), 0), "e": index.get(end.date(), len(days) - 1),
            "m": start.hour * 60 + start.minute,
            "ts": round(min(ts)), "time": round(sum(end - begin for begin, end in spans[sid])),
            "cost": round(cost[sid], 4), **figures.get(sid, {})})
    sessions.sort(key=lambda s: -s["ts"])  # the newest first
    count = Counter(s["p"] for s in sessions)
    projects = []
    for n, path in enumerate(ranked):
        project = {
            "name": label(path), "color": project_colour(n),
            "sessions": count[n],
            "time": [round(v) for v in by_project[path]["time"]],
            "cost": [round(v, 4) for v in by_project[path]["cost"]],
            "tokens": [round(v) for v in by_project[path]["tokens"]],
        }
        if path in hours:
            project["hours"] = hours[path]
        projects.append(project)
    return {"made": made.date().isoformat(), "days": [day.isoformat() for day in days], "projects": projects,
            "sessions": sessions}


def project_colour(rank: int) -> str:
    """Apple's six categorical colours for the first six projects, then a hue each, a golden angle (137.5°) from the
    one before so that neighbours differ, at one lightness and saturation that read on light and dark backgrounds."""
    if rank < len(CATEGORICAL):
        return CATEGORICAL[rank]
    hue = (60 + (rank - len(CATEGORICAL)) * 137.508) % 360 / 360  # from yellow, which the six do not take
    return "#" + "".join(f"{round(c * 255):02x}" for c in colorsys.hls_to_rgb(hue, 0.62, 0.7))


def _today_by_hour(ds: Dataset, today: date, project_spans: dict[str | None, list[tuple[float, float]]],
                   ) -> dict[str | None, dict[str, list[float]]]:
    """Each project's agent time, cost and tokens in each local hour of `today`, the last day of the period, for the
    projects that have any: the board draws today by the hour."""
    tz = ds.period.tz
    bounds = [datetime.combine(today, time(hour), tzinfo=tz).timestamp() for hour in range(24)]
    bounds.append(ds.period.end.timestamp())
    out: dict[str | None, dict[str, list[float]]] = defaultdict(
        lambda: {"time": [0] * 24, "cost": [0.0] * 24, "tokens": [0] * 24})
    for m in ds.msgs:
        if m.day == today:
            hour = datetime.fromtimestamp(m.ts, tz).hour
            out[m.project]["cost"][hour] += m.cost
            out[m.project]["tokens"][hour] += tokens_total(m)
    for path, spans in project_spans.items():
        for start, end in spans:
            if end <= bounds[0] or start >= bounds[-1]:
                continue
            for hour in range(24):
                overlap = min(end, bounds[hour + 1]) - max(start, bounds[hour])
                if overlap > 0:
                    out[path]["time"][hour] += overlap
    return {path: {"time": [round(v) for v in row["time"]], "cost": [round(v, 4) for v in row["cost"]],
                   "tokens": row["tokens"]}
            for path, row in out.items() if any(row["time"]) or any(row["cost"]) or any(row["tokens"])}


def _session_figures(ds: Dataset, index: dict[date, int]) -> dict[str, dict[str, Any]]:
    """Each session's figures for the pages of usage and insights (the keys of the module's docstring), without the
    zeros. What the page adds up by period comes by day (dy, fam, hw); the habits are the whole session's."""
    tz = ds.period.tz
    f: dict[str, Counter[str]] = defaultdict(Counter)
    by_day: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(lambda: [0] * len(DAY_ROW)))
    families: dict[str, Counter[tuple[int, str]]] = defaultdict(Counter)
    hours: dict[str, Counter[tuple[int, int]]] = defaultdict(Counter)
    threads: dict[str, dict[str, list[int]]] = defaultdict(lambda: {"tm": [0, 0, 0, 0], "ta": [0, 0, 0, 0]})

    long_turn: dict[str, bool] = {}  # session → whether its main thread's last turn was long
    for m in ds.msgs:  # in time order
        s, d = f[m.session_id], index[m.day]
        row = by_day[m.session_id][d]
        row[DY_INPUT] += m.input
        row[DY_OUTPUT] += m.output
        row[DY_WRITE] += m.cw5 + m.cw1h
        row[DY_READ] += m.read
        families[m.session_id][d, m.family] += m.cost
        thread = threads[m.session_id]["tm" if m.agent_kind == "main" else "ta"]
        thread[0] += m.input
        thread[1] += m.cw5 + m.cw1h
        thread[2] += m.read
        thread[3] += 0 if m.is_extra else 1
        if m.agent_kind == "main":
            if not m.is_extra:
                long_turn[m.session_id] = m.context is not None and m.context > LONG_TURN
            s["cm"] += m.cost
            s["cl"] += m.cost if long_turn.get(m.session_id, False) else 0.0
        else:
            s["ca"] += m.cost
            s["ct"] += m.cost if m.family in TOP_TIER else 0.0
        if m.effort is not None:
            s["ce"] += m.cost
            s["cx"] += m.cost if m.effort == "max" else 0.0
    for sid, usd in _cache_rebuilds(ds.msgs, ds.prices):
        f[sid]["cb"] += usd
        f[sid]["nb"] += 1

    for p in ds.prompts:
        d = index[p.day]
        by_day[p.session_id][d][DY_PROMPTS] += 1
        hours[p.session_id][d, datetime.fromtimestamp(p.ts, tz).hour] += 1

    last_edit: dict[str, float] = {}
    for e in ds.edits:  # in time order, so the last one stays
        row = by_day[e.session_id][index[e.day]]
        row[DY_ADDED] += e.added
        row[DY_REMOVED] += e.removed
        if e.file_path and PurePath(e.file_path).suffix.lower() in CODE:
            last_edit[e.session_id] = e.ts
    for sid in last_edit:
        f[sid]["ed"] = 1

    for t in ds.tools:
        s = f[t.session_id]
        s["nc"] += 1
        ran = t.is_error is not None and t.denial_kind is None
        if ran and t.tool in EDIT_TOOLS:
            s["ne"] += 1
            s["fe"] += 1 if t.is_error else 0
        if t.decision_source in ASKED or t.denial_kind in BLOCKED:
            s["ps"] += 1
        if (t.denial_kind is None and t.session_id in last_edit and t.ts >= last_edit[t.session_id]
                and CHECKS & categories(t.bash_category)):
            s["ck"] = 1

    pulls: dict[str, set[str | None]] = defaultdict(set)
    for e in ds.events:  # in time order: a pull request counts on the day it was first linked
        s = f[e.session_id]
        if e.kind == "interrupt" and e.agent_kind == "main":
            s["ir"] += 1
        elif e.kind == "api_error" and e.value == REFUSED:
            s["lm"] += 1
        elif e.kind == "hook_error":
            s["hk"] += 1
        elif e.kind == "compaction":
            s["cp"] += 1
        elif e.kind == "pr" and e.detail not in pulls[e.session_id]:
            pulls[e.session_id].add(e.detail)
            by_day[e.session_id][index[e.day]][DY_PULLS] += 1

    out: dict[str, dict[str, Any]] = {}
    for sid in f.keys() | by_day.keys() | threads.keys():
        figures: dict[str, Any] = {key: round(value, 4) if isinstance(value, float) else value
                                   for key, value in f[sid].items() if value}
        rows = [[d, *row] for d, row in sorted(by_day[sid].items()) if any(row)]
        if rows:
            figures["dy"] = rows
        spent = [[d, family, round(usd, 4)] for (d, family), usd in sorted(families[sid].items()) if usd]
        if spent:
            figures["fam"] = spent
        if hours[sid]:
            figures["hw"] = sorted([d, hour, n] for (d, hour), n in hours[sid].items())
        for key, thread in threads[sid].items():
            if any(thread):
                figures[key] = thread
        out[sid] = figures
    return out


def _cache_rebuilds(msgs: Iterable[Msg], prices: PriceTable) -> Iterable[tuple[str, float]]:
    """(session, dollars) for each request that wrote its cache again after a break: each thread, a session's main
    thread or one of its agents, timed on its own. A request after a pause longer than the lifetime it asked its
    cache for (CACHE_TTL in the main thread and AGENT_TTL in an agent when it says none) that read less than COLD of
    its input from the cache rebuilt it, and paid the cache writes less a read of them, at its model's rates (0 for a
    model without a price, which still counts as a rebuild); an extra iteration belongs to the request before it."""
    last: dict[tuple[str, str | None], float] = {}
    for m in sorted(msgs, key=attrgetter("ts")):
        if m.is_extra:
            continue
        thread = (m.session_id, m.agent_id)
        before, last[thread] = last.get(thread), m.ts
        prompt = m.input + m.cw5 + m.cw1h + m.read
        lifetime = m.cache_ttl or (CACHE_TTL if m.agent_kind == "main" else AGENT_TTL)
        if before is None or not prompt or m.ts - before <= lifetime or m.read / prompt >= COLD:
            continue
        rates = prices.rates_for(m.model, speed=m.speed, prompt_tokens=prompt)
        usd = 0.0 if rates is None else (m.cw5 * (rates.cache_write_5m - rates.cache_read)
                                         + m.cw1h * (rates.cache_write_1h - rates.cache_read)) / 1_000_000
        yield m.session_id, usd
