"""Aggregates over the facts of a Dataset: money and token totals, values per day, project labels, streaks,
percentiles, the change against the previous period, active time with the moments and spans of each session that
make it, spans of time merged and split between local days, each session's peak context, and the daily metrics that
heatmaps and sparklines draw.

A day outside the coverage of the sources has no value (None), which is not zero: screens draw it as 'no data'."""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import chain, pairwise
from typing import TYPE_CHECKING, Any

from .period import Period, day_start

if TYPE_CHECKING:
    from .dataset import Dataset, Msg

METRICS = ("prompts", "sessions", "cost", "tokens", "hours", "lines")
ACTIVE_GAP_CAP = 300.0  # seconds: a longer pause between two events counts as this much active time
_SEPARATORS = re.compile(r"[\\/]+")


@dataclass(frozen=True)
class Money:
    usd: float  # API-equivalent at list price
    partial: bool  # a model without a price was used, so usd is a lower bound ('$X+')


@dataclass(frozen=True)
class TokenTotals:
    input: int
    output: int  # thinking included
    cw5: int
    cw1h: int
    read: int
    thinking: int

    @property
    def cache_write(self) -> int:
        return self.cw5 + self.cw1h

    @property
    def total(self) -> int:
        """The five kinds of tokens; thinking is inside output already."""
        return tokens_total(self)

    @property
    def cache_share(self) -> float | None:
        """Cache reads as a share of all input: read ÷ (input + cache writes + read); None without input."""
        prompt = self.input + self.cache_write + self.read
        return self.read / prompt if prompt else None


def tokens_total(tokens: Msg | TokenTotals) -> int:
    """All tokens of a response or of a total: input, output, both cache writes and cache reads. Thinking is inside
    output already, so it is not added again."""
    return tokens.input + tokens.output + tokens.cw5 + tokens.cw1h + tokens.read


def total_cost(msgs: Iterable[Msg]) -> Money:
    usd = 0.0
    partial = False
    for m in msgs:
        usd += m.cost
        partial = partial or not m.priced
    return Money(usd=usd, partial=partial)


def token_totals(msgs: Iterable[Msg]) -> TokenTotals:
    inp = out = cw5 = cw1h = read = thinking = 0
    for m in msgs:
        inp += m.input
        out += m.output
        cw5 += m.cw5
        cw1h += m.cw1h
        read += m.read
        thinking += m.thinking
    return TokenTotals(input=inp, output=out, cw5=cw5, cw1h=cw1h, read=read, thinking=thinking)


def by_day(items: Iterable[Any], period: Period, value: Callable[[Any], float],
           covered: Callable[[date], bool]) -> list[tuple[date, float | None]]:
    """value(item) summed per local day (`item.day`) for every day of the period, in order; None on the days that
    `covered` rejects. Items of other days are ignored."""
    sums: dict[date, float] = defaultdict(float)
    for item in items:
        sums[item.day] += value(item)
    return [(day, sums.get(day, 0.0) if covered(day) else None) for day in period.days()]


def project_labels(paths: Iterable[str]) -> dict[str, str]:
    """A short label for each project path: its folder name, with as many parent folders as it takes to tell
    paths that share a name apart ('work/alpha', 'srv/alpha'). Paths that nothing tells apart keep the whole
    path."""
    parts = {path: [part for part in _SEPARATORS.split(path) if part] for path in dict.fromkeys(paths)}
    depth = dict.fromkeys(parts, 1)

    def label(path: str) -> str:
        return "/".join(parts[path][-depth[path]:]) or path

    while True:
        groups: dict[str, list[str]] = defaultdict(list)
        for path in parts:
            groups[label(path)].append(path)
        clashing = [path for group in groups.values() if len(group) > 1 for path in group]
        longer = [path for path in clashing if depth[path] < len(parts[path])]
        if not longer:
            break
        for path in longer:
            depth[path] += 1
    still_same = set(clashing)
    return {path: path if path in still_same else label(path) for path in parts}


def current_streak(active: set[date], today: date) -> int:
    """Active days in a row up to today, or up to yesterday while today has no activity yet."""
    day = today if today in active else today - timedelta(days=1)
    streak = 0
    while day in active:
        streak += 1
        day -= timedelta(days=1)
    return streak


def longest_streak(active: set[date]) -> int:
    longest = run = 0
    previous: date | None = None
    for day in sorted(active):
        run = run + 1 if previous is not None and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day
    return longest


def percentile(values: Sequence[float], p: float) -> float | None:
    """The p-th percentile (0–100), interpolated linearly between the closest ranks; None without values."""
    if not 0 <= p <= 100:
        raise ValueError(f"percentile {p} is not between 0 and 100")
    ordered = sorted(values)
    if not ordered:
        return None
    rank = (len(ordered) - 1) * p / 100
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def delta_pct(cur: float, prev: float | None) -> float | None:
    """The change from the previous period in percent points (18.0 is +18 %), as render.fmt.fmt_delta takes it.
    None when there is no comparable previous period or it was zero and now is not."""
    if prev is None:
        return None
    if prev == 0:
        return 0.0 if cur == 0 else None
    return (cur - prev) / abs(prev) * 100


def active_time(ts_by_stream: Mapping[str, Sequence[float]], cap: float = ACTIVE_GAP_CAP) -> float:
    """Seconds of activity: in each stream (a session) the gaps between neighbouring events, each cut to `cap`;
    time that parallel streams share counts once."""
    return sum(end - start for start, end in _active_spans(ts_by_stream, cap))


def session_streams(ds: Dataset) -> dict[str, list[float]]:
    """The moments of each session of `ds` that its active time is made of, by session id: its prompts, responses
    and tool calls, those of its agents among them."""
    streams: dict[str, list[float]] = defaultdict(list)
    for fact in chain(ds.msgs, ds.prompts, ds.tools):
        streams[fact.session_id].append(fact.ts)
    return dict(streams)


def active_spans(times: Iterable[float], cap: float = ACTIVE_GAP_CAP) -> list[tuple[float, float]]:
    """When one stream of events (a session) was active, as sorted, disjoint (start, end) spans: the gaps between
    its neighbouring events, in any order, each cut to `cap`."""
    return merge_spans((a, min(b, a + cap)) for a, b in pairwise(sorted(times)) if b > a)


def merge_spans(spans: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """The moments that any of the (start, end) spans covers, as sorted spans that do not overlap: spans that
    overlap or touch become one."""
    merged: list[list[float]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def seconds_by_day(spans: Iterable[tuple[float, float]], period: Period) -> dict[date, float]:
    """The seconds of the (start, end) spans on each local day of the period, 0.0 on a day they miss: a span over
    midnight is split between its days, and its parts outside the period are left out. A moment that two spans
    share counts twice, so merge them first (merge_spans)."""
    days = period.days()
    bounds = [day_start(day, period.tz).timestamp() for day in days] + [period.end.timestamp()]
    seconds = dict.fromkeys(days, 0.0)
    for start, end in spans:
        i = max(bisect_right(bounds, start) - 1, 0)
        while i < len(days) and bounds[i] < end:
            overlap = min(end, bounds[i + 1]) - max(start, bounds[i])
            if overlap > 0:
                seconds[days[i]] += overlap
            i += 1
    return seconds


def session_peak_fill(msgs: Iterable[Msg]) -> dict[str, float]:
    """Each session's peak context as a share of its model's window, from its main-thread responses: a subagent
    works in a context of its own. Responses without a context or a known window are left out."""
    peaks: dict[str, float] = {}
    for m in msgs:
        if m.agent_kind != "main" or m.context is None or not m.window:
            continue
        fill = m.context / m.window
        if fill > peaks.get(m.session_id, -1.0):
            peaks[m.session_id] = fill
    return peaks


def daily_metric(ds: Dataset, metric: str) -> dict[date, float | None]:
    """One value per day of the period, None for a day without data. prompts: prompts of the transcripts, and of
    history.jsonl on the days before them; sessions: sessions with a response or prompt that day; cost: dollars;
    tokens: the five kinds; hours: active time; lines: lines added plus removed."""
    def transcripts(day: date) -> bool:
        return ds.coverage.covers(day, "transcripts")

    period = ds.period
    if metric == "prompts":
        counts = Counter(p.day for p in ds.prompts)
        history = ds.history_prompts
        return {day: float(counts[day] + history.get(day, 0)) if transcripts(day) or day in history else None
                for day in period.days()}
    if metric == "sessions":
        one_per_session_day = {(f.day, f.session_id): f for f in chain(ds.msgs, ds.prompts)}.values()
        return dict(by_day(one_per_session_day, period, lambda _: 1.0, transcripts))
    if metric == "cost":
        return dict(by_day(ds.msgs, period, lambda m: m.cost, transcripts))
    if metric == "tokens":
        return dict(by_day(ds.msgs, period, tokens_total, transcripts))
    if metric == "hours":
        seconds = _active_seconds_by_day(ds)
        return {day: seconds[day] / 3600 if transcripts(day) else None for day in period.days()}
    if metric == "lines":
        return dict(by_day(ds.edits, period, lambda e: float(e.added + e.removed), transcripts))
    raise ValueError(f"unknown metric {metric!r}: use {', '.join(METRICS[:-1])} or {METRICS[-1]}")


def _active_spans(ts_by_stream: Mapping[str, Sequence[float]], cap: float) -> list[tuple[float, float]]:
    """The moments that any stream was active, as sorted, disjoint (start, end) spans."""
    return merge_spans(span for times in ts_by_stream.values() for span in active_spans(times, cap))


def _active_seconds_by_day(ds: Dataset) -> dict[date, float]:
    """Active time of the period's sessions per local day (session_streams); a span over midnight is split between
    the days."""
    return seconds_by_day(_active_spans(session_streams(ds), ACTIVE_GAP_CAP), ds.period)
