"""The plan's usage limits: how full the 5-hour and weekly windows ran, from the status line's snapshots; the requests
refused with 429 because a window was full, from the transcripts; and the 5-hour blocks of the responses with their
tokens, cost and burn rate. `ccstat limits` shows all of it, the overview one line of it, and L2 judges the peaks.

- A snapshot holds the account's windows at one moment, so the snapshots are never filtered by project or model. A
  window's use on a day is the highest any snapshot of the day gives; a day without such a snapshot has no value
  (None), which is not zero: the status line sees the windows only while it runs.
- A window is full at 100%. The windows that got there are told apart by the time they reset.
- A refusal counts on the days the transcripts cover: for the 5-hour window, for a weekly one (any 'seven_day' kind)
  or, when it names neither, in the total alone. checks.py counts L1's refusals with REFUSED and window_of too.
- A block starts on the full hour of the first response after the previous block and lasts five hours. The hour is
  UTC's, as ccusage and cc-statusline count it, so where the clocks are a half hour off UTC it starts on a half hour.
  Its burn rate is its cost per hour from its first response to its last. Where a block starts depends on the
  responses before it back to a pause of five hours, so the blocks of a period are found from the responses of the
  previous period on: a block that began before the period keeps its start and its responses.
- L2's thresholds, texts and link are in checks.toml, with the other checks'."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, tzinfo
from operator import attrgetter, itemgetter
from typing import TYPE_CHECKING, NamedTuple

from .aggregate import Money, tokens_total, total_cost

if TYPE_CHECKING:
    from .checks import CheckResult  # only for typing: checks imports this module
    from .dataset import Dataset, Msg, Snapshot

FULL = 100.0  # percent: a window this full refuses requests
REFUSED = 429  # the status of a request refused because a window was full
FIVE_HOUR = "five_hour"  # the 5-hour window, by the name Claude Code gives it
SEVEN_DAY = "seven_day"  # the weekly window; one model's weekly window is 'seven_day_opus' and the like
HOUR = 3600  # seconds
BLOCK_SECONDS = 5 * HOUR
MIN_BURN_SECONDS = 60  # a block whose responses span less has no burn rate: a burst is no rate
NO_SNAPSHOTS = "no snapshots"  # L2's text when no snapshot of the period gives a window's use


@dataclass(frozen=True)
class LimitsSummary:
    five_hour_peak: float | None  # the highest 5-hour window use, in percent (0–100) as the status line reports it
    five_hour_peak_day: date | None  # the local day of that peak
    seven_day_peak: float | None  # the highest weekly window use, in percent (0–100)
    hits: int  # requests refused because a window was full (429)
    hits_five_hour: int
    hits_seven_day: int
    has_snapshots: bool  # the status line recorded the windows during the period


@dataclass(frozen=True)
class Block:
    """Five hours of responses, as the plan's 5-hour window counts them."""

    start: datetime  # the full hour (UTC's) of its first response, aware, in the period's time zone
    end: datetime  # five hours later
    tokens: int  # input, output, cache writes and cache reads of its responses, agents' included
    cost: Money
    burn_usd_per_hour: float | None  # the cost per hour from the first response to the last; None under a minute
    active: bool  # the moment the view was built falls inside it


@dataclass(frozen=True)
class LimitsView:
    """What `ccstat limits` shows, and what its --json carries, field by field."""

    label: str  # the period, e.g. 'last 30 days (Nov 3 – Dec 2)'
    empty: bool  # neither the transcripts nor a snapshot cover a day of the period: the screen says so
    has_snapshots: bool  # a snapshot of the period gives a window's use; without one there are no percentages
    five_hour_peak: float | None  # percent; None without snapshots
    five_hour_peak_day: date | None  # the first day of that peak
    five_hour_full: int  # 5-hour windows that reached 100%
    seven_day_peak: float | None
    seven_day_peak_day: date | None
    seven_day_full: int  # weekly windows that reached 100%
    hits: int  # requests refused (429) on the days the transcripts cover, those that name no window among them
    hits_five_hour: int
    hits_seven_day: int
    daily_five_hour_max: list[tuple[date, float | None]]  # every day of the period; None: no snapshot gives it
    daily_seven_day_max: list[tuple[date, float | None]]
    hits_by_day: list[tuple[date, int, int]]  # (day, 5-hour, weekly) for each day the transcripts cover
    blocks: list[Block]  # in time order


def limits_summary(ds: Dataset) -> LimitsSummary | None:
    """The peaks and the refusals of the period of `ds`, for the overview's line; None when the status line recorded
    no window and no request was refused, so there is nothing to tell."""
    five, seven, hits = _window(ds, FIVE_HOUR), _window(ds, SEVEN_DAY), _hits(ds)
    recorded = five.peak is not None or seven.peak is not None
    if not recorded and not hits.total:
        return None
    return LimitsSummary(five_hour_peak=five.peak, five_hour_peak_day=five.peak_day, seven_day_peak=seven.peak,
                         hits=hits.total, hits_five_hour=hits.five_hour, hits_seven_day=hits.seven_day,
                         has_snapshots=recorded)


def build_limits(ds: Dataset, *, now: datetime | None = None) -> LimitsView:
    """The limits view of the period of `ds`. Reads the snapshots, the events and the responses, those of the
    previous period too when `ds` has it, to find where the blocks begin. A block that `now` (aware) falls inside is
    the active one; without `now`, none is."""
    five, seven, hits = _window(ds, FIVE_HOUR), _window(ds, SEVEN_DAY), _hits(ds)
    recorded = five.peak is not None or seven.peak is not None
    transcripts = bool(hits.by_day)  # it has a row for each day the transcripts cover
    return LimitsView(
        label=ds.period.label,
        empty=not transcripts and not recorded,
        has_snapshots=recorded,
        five_hour_peak=five.peak,
        five_hour_peak_day=five.peak_day,
        five_hour_full=five.full,
        seven_day_peak=seven.peak,
        seven_day_peak_day=seven.peak_day,
        seven_day_full=seven.full,
        hits=hits.total,
        hits_five_hour=hits.five_hour,
        hits_seven_day=hits.seven_day,
        daily_five_hour_max=five.daily,
        daily_seven_day_max=seven.daily,
        hits_by_day=hits.by_day,
        blocks=_period_blocks(ds, now),
    )


def five_hour_blocks(msgs: Sequence[Msg], *, tz: tzinfo = UTC, now: datetime | None = None) -> list[Block]:
    """The 5-hour blocks of the responses, in time order. A block starts on the full hour (UTC's) of its first
    response and lasts five hours; the first response at or after its end opens the next one. Times are given in
    `tz`; the block that `now` (aware) falls inside is active."""
    blocks: list[Block] = []
    group: list[Msg] = []
    start = 0.0
    for m in sorted(msgs, key=attrgetter("ts")):  # a Dataset holds them in order already, which sorts in one pass
        if group and m.ts >= start + BLOCK_SECONDS:
            blocks.append(_block(group, start, tz, now))
            group = []
        if not group:
            start = m.ts - m.ts % HOUR
        group.append(m)
    if group:
        blocks.append(_block(group, start, tz, now))
    return blocks


def limits_checks(ds: Dataset) -> list[CheckResult]:
    """The checks of the limits dimension that need the snapshots: L2, how often a window ran close to full."""
    return [_window_peaks(ds)]


def window_of(detail: str | None) -> str | None:
    """The window a refusal names in its detail: FIVE_HOUR, SEVEN_DAY for any weekly one ('seven_day',
    'seven_day_opus'…), or None when it names neither."""
    if detail == FIVE_HOUR:
        return FIVE_HOUR
    return SEVEN_DAY if (detail or "").startswith(SEVEN_DAY) else None


# The windows


class _Kind(NamedTuple):
    """Where a snapshot keeps one window's use and the time the window resets."""

    used: Callable[[Snapshot], float | None]
    resets: Callable[[Snapshot], float | None]


_KINDS = {FIVE_HOUR: _Kind(attrgetter("five_hour_pct"), attrgetter("five_hour_resets")),
          SEVEN_DAY: _Kind(attrgetter("seven_day_pct"), attrgetter("seven_day_resets"))}


class _Window(NamedTuple):
    """One window over the days of a period."""

    daily: list[tuple[date, float | None]]  # the highest use on each day; None: no snapshot gives it
    peak: float | None  # the highest use of all; None: no snapshot gives it
    peak_day: date | None  # the first day of the peak
    full: int  # windows that reached FULL


def _window(ds: Dataset, name: str) -> _Window:
    """The use of the window `name` (FIVE_HOUR or SEVEN_DAY) on each day of the period and how often it was full. A
    window is known by its reset time, to the minute; a full snapshot without one counts as a window of its day."""
    kind = _KINDS[name]
    highest: dict[date, float] = {}
    full: set[tuple[str, object]] = set()
    for s in ds.snapshots:
        used = kind.used(s)
        if used is None:
            continue
        if used > highest.get(s.day, -math.inf):
            highest[s.day] = used
        if used >= FULL:
            resets = kind.resets(s)
            full.add(("day", s.day) if resets is None else ("resets", round(resets / 60)))
    daily = [(day, highest.get(day)) for day in ds.period.days()]
    peak = max(((day, used) for day, used in daily if used is not None), key=itemgetter(1), default=None)
    return _Window(daily, None if peak is None else peak[1], None if peak is None else peak[0], len(full))


# The refusals


class _Hits(NamedTuple):
    total: int
    five_hour: int
    seven_day: int
    by_day: list[tuple[date, int, int]]  # (day, 5-hour, weekly) for each day the transcripts cover


def _hits(ds: Dataset) -> _Hits:
    """The requests refused because a window was full, on the days the transcripts cover: in all, for each window,
    and for each window on each day."""
    days: dict[date, Counter[str | None]] = {day: Counter() for day in ds.period.days() if ds.coverage.covers(day)}
    total = 0
    if days:
        for e in ds.events:
            if e.kind != "api_error" or e.value != REFUSED or e.day not in days:
                continue
            total += 1
            days[e.day][window_of(e.detail)] += 1
    by_day = [(day, refused[FIVE_HOUR], refused[SEVEN_DAY]) for day, refused in days.items()]
    return _Hits(total, sum(five for _, five, _ in by_day), sum(seven for *_, seven in by_day), by_day)


# The blocks


def _period_blocks(ds: Dataset, now: datetime | None) -> list[Block]:
    """The blocks that reach into the period, each anchored where it began. The scan starts with the responses of
    the previous period, where a pause of five hours or more begins a block afresh, as it does for the plan: so a
    block that began before the period keeps its start and its responses from then, and one that ended before the
    period is left out. A run of responses without such a pause through the whole previous period is taken to begin
    with its first response; without the previous period (a Dataset loaded without it), with the period's first."""
    before = [] if ds.previous is None else ds.previous.msgs
    return [b for b in five_hour_blocks([*before, *ds.msgs], tz=ds.period.tz, now=now) if b.end > ds.period.start]


def _block(msgs: list[Msg], start: float, tz: tzinfo, now: datetime | None) -> Block:
    cost = total_cost(msgs)
    span = msgs[-1].ts - msgs[0].ts
    end = start + BLOCK_SECONDS
    return Block(start=datetime.fromtimestamp(start, tz), end=datetime.fromtimestamp(end, tz),
                 tokens=sum(tokens_total(m) for m in msgs), cost=cost,
                 burn_usd_per_hour=cost.usd * HOUR / span if span >= MIN_BURN_SECONDS else None,
                 active=now is not None and start <= now.timestamp() < end)


# L2


def _window_peaks(ds: Dataset) -> CheckResult:
    """L2: the days on which the 5-hour window or a weekly one reached its line of checks.toml (rule['peak']), per
    week of the period's days that the snapshots cover; N/A when no snapshot of the period gives a window's use, and
    below rule['min_days'] days covered. The rate is judged as shown, by the rule's bounds, as checks.py judges the
    others. Impact: the cost of the peak days on a watch or fix, of the days judged on a good result."""
    from .checks import _judged, _not_enough, _rate, _status, load_rules  # checks imports this module: not at the top

    rule = load_rules()["checks"]["L2"]
    windows = {name: _window(ds, name) for name in _KINDS}
    if all(window.peak is None for window in windows.values()):
        return replace(_not_enough("L2", rule).result, value_text=NO_SNAPSHOTS)
    judged = [day for day in ds.period.days() if ds.coverage.covers(day, "snapshots")]
    if len(judged) < rule["min_days"]:
        return _not_enough("L2", rule).result
    peaks = {day for name, window in windows.items() for day, used in window.daily
             if used is not None and used >= rule["peak"][name]}
    found = len(peaks) / (len(judged) / 7)
    shown, text = _rate(found)
    spent: dict[date, float] = defaultdict(float)
    for m in ds.msgs:
        spent[m.day] += m.cost
    whole = sum(spent.values())

    def share(days: Iterable[date]) -> float:
        """The cost of these days as a share of the period's cost; 0 when nothing was spent."""
        return min(1.0, sum(spent[day] for day in days) / whole) if whole > 0 else 0.0

    status = _status(shown, rule)
    return _judged("L2", rule, status, "none" if status == "good" else f"{text} days a week", value=found,
                   short=share(peaks), scope=share(judged)).result
