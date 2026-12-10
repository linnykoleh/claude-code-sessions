"""The data of the board that `ccs stat` opens in the browser: every day the transcripts cover, each project's agent
time, cost and tokens per day, and each session's project, first and last day, start, agent time and cost, without
its title: the page lists no sessions, `ccs` does. A session counts in every period it was active in. The page
filters and sums them itself (render/board.html).

Agent time is a session's active time (aggregate.active_spans): the gaps between its prompts, responses and tool
calls, each cut to five minutes. Sessions that run at once each count theirs, so the sessions add up to the total,
which can run past the hours of the overview, where time two sessions share counts once.

A project's colour follows its rank by agent time over the whole archive, so a filter never repaints it: the first
six take the categorical slots, each one after them a hue of its own (project_colour), on the chart as in the list."""

from __future__ import annotations

import colorsys
from collections import Counter, defaultdict
from datetime import datetime
from itertools import chain
from typing import TYPE_CHECKING, Any

from .aggregate import active_spans, seconds_by_day, tokens_total
from .projects import NO_PROJECT, hidden_projects

if TYPE_CHECKING:
    from .dataset import Dataset

# Apple's system blue, orange, teal, purple, pink and green, as ccs's list takes Apple's system blue
CATEGORICAL = ("#0a84ff", "#ff9f0a", "#30b0c7", "#bf5af2", "#ff375f", "#34c759")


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

    ranked = sorted(by_project, key=lambda path: (-sum(by_project[path]["time"]), label(path).casefold()))
    slot = {path: n for n, path in enumerate(ranked)}
    prompted = {p.session_id for p in ds.prompts}
    sessions = []
    for sid, ts in times.items():
        if not cost[sid] and sid not in prompted:
            continue  # tool calls alone: nothing asked, nothing answered
        start, end = (datetime.fromtimestamp(t, ds.period.tz) for t in (min(ts), max(ts)))
        sessions.append({
            "p": slot[project_of[sid]], "d": index.get(start.date(), 0), "e": index.get(end.date(), len(days) - 1),
            "m": start.hour * 60 + start.minute,
            "ts": round(min(ts)), "time": round(sum(end - begin for begin, end in spans[sid])),
            "cost": round(cost[sid], 4)})
    sessions.sort(key=lambda s: -s["ts"])  # the newest first
    count = Counter(s["p"] for s in sessions)
    return {
        "made": made.date().isoformat(),
        "days": [day.isoformat() for day in days],
        "projects": [{
            "name": label(path), "color": project_colour(n),
            "sessions": count[n],
            "time": [round(v) for v in by_project[path]["time"]],
            "cost": [round(v, 4) for v in by_project[path]["cost"]],
            "tokens": [round(v) for v in by_project[path]["tokens"]],
        } for n, path in enumerate(ranked)],
        "sessions": sessions,
    }


def project_colour(rank: int) -> str:
    """Apple's six categorical colours for the first six projects, then a hue each, a golden angle (137.5°) from the
    one before so that neighbours differ, at one lightness and saturation that read on the board's dark background."""
    if rank < len(CATEGORICAL):
        return CATEGORICAL[rank]
    hue = (60 + (rank - len(CATEGORICAL)) * 137.508) % 360 / 360  # from yellow, which the six do not take
    return "#" + "".join(f"{round(c * 255):02x}" for c in colorsys.hls_to_rgb(hue, 0.62, 0.7))
