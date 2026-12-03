"""The plan's usage limits: how full the 5-hour and weekly windows ran, from the status line's snapshots; the requests
refused with 429 because a window was full, from the transcripts; and the 5-hour blocks of the responses with their
tokens, cost and burn rate. `ccstat limits` shows all of it, the overview one line of it, and L2 judges the peaks.

- A snapshot holds the account's windows at one moment, so the snapshots are never filtered by project or model. A
  window's use on a day is the highest any snapshot of the day gives; a day without such a snapshot has no value
  (None), which is not zero: the status line sees the windows only while it runs.
- A window is full at 100%. The windows that got there are told apart by the time they reset.
- A refusal counts on the days the transcripts cover: for the 5-hour window, for a weekly one (any 'seven_day' kind)
  or, when it names neither, in the total alone.
- A block starts on the full hour of the first response after the previous block and lasts five hours. The hour is
  UTC's, as ccusage and cc-statusline count it, so where the clocks are a half hour off UTC it starts on a half hour.
  Its burn rate is its cost per hour from its first response to its last."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, tzinfo
from operator import attrgetter, itemgetter
from typing import TYPE_CHECKING, NamedTuple

from .aggregate import Money, tokens_total, total_cost

if TYPE_CHECKING:
    from .checks import CheckResult  # only for typing: checks imports this module
    from .dataset import Dataset, Msg, Snapshot

FULL = 100.0  # percent: a window this full refuses requests
REFUSED = 429  # the status of a request refused because a window was full
HOUR = 3600  # seconds
BLOCK_SECONDS = 5 * HOUR
MIN_BURN_SECONDS = 60  # a block whose responses span less has no burn rate: a burst is no rate

# L2, the window peaks (spec §6.6): a day on which the 5-hour window reached PEAK_FIVE_HOUR or the weekly one
# PEAK_SEVEN_DAY is a peak day. None is good, fewer than one a week is watch, one a week or more is fix. Its rule lives
# here rather than in checks.toml, which describes the checks that checks.py runs itself.
PEAK_FIVE_HOUR = 90.0  # percent (g)
PEAK_SEVEN_DAY = 80.0  # percent (g)
L2_TITLE = "window peaks"
L2_TARGET = f"no day at {PEAK_FIVE_HOUR:.0f}% (5h) or {PEAK_SEVEN_DAY:.0f}% (weekly)"
L2_ADVICE = "spread heavy runs out; check /usage"
L2_STRENGTH = "the windows stay clear of their limits"
L2_LINK = "https://code.claude.com/docs/en/costs#plan-usage-breakdown"
NO_SNAPSHOTS = "no snapshots"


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
    five, seven, hits = _window(ds, _FIVE_HOUR), _window(ds, _SEVEN_DAY), _hits(ds)
    recorded = five.peak is not None or seven.peak is not None
    if not recorded and not hits.total:
        return None
    return LimitsSummary(five_hour_peak=five.peak, five_hour_peak_day=five.peak_day, seven_day_peak=seven.peak,
                         hits=hits.total, hits_five_hour=hits.five_hour, hits_seven_day=hits.seven_day,
                         has_snapshots=recorded)


def build_limits(ds: Dataset, *, now: datetime | None = None) -> LimitsView:
    """The limits view of the period of `ds`. Reads the snapshots, the events and the responses. A block that `now`
    (aware) falls inside is the active one; without `now`, none is."""
    five, seven, hits = _window(ds, _FIVE_HOUR), _window(ds, _SEVEN_DAY), _hits(ds)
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
        blocks=five_hour_blocks(ds.msgs, tz=ds.period.tz, now=now),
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


# The windows


class _Kind(NamedTuple):
    """Where a snapshot keeps one window's use and the time the window resets."""

    used: Callable[[Snapshot], float | None]
    resets: Callable[[Snapshot], float | None]


_FIVE_HOUR = _Kind(attrgetter("five_hour_pct"), attrgetter("five_hour_resets"))
_SEVEN_DAY = _Kind(attrgetter("seven_day_pct"), attrgetter("seven_day_resets"))


class _Window(NamedTuple):
    """One window over the days of a period."""

    daily: list[tuple[date, float | None]]  # the highest use on each day; None: no snapshot gives it
    peak: float | None  # the highest use of all; None: no snapshot gives it
    peak_day: date | None  # the first day of the peak
    full: int  # windows that reached FULL


def _window(ds: Dataset, kind: _Kind) -> _Window:
    """A window's use on each day of the period and how often it was full. A window is known by its reset time, to
    the minute; a full snapshot without one counts as a window of its day."""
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
    days = {day: [0, 0] for day in ds.period.days() if ds.coverage.covers(day)}
    total = 0
    if days:
        for e in ds.events:
            if e.kind != "api_error" or e.value != REFUSED or e.day not in days:
                continue
            total += 1
            window = _window_of(e.detail)
            if window is not None:
                days[e.day][window] += 1
    by_day = [(day, five, seven) for day, (five, seven) in days.items()]
    return _Hits(total, sum(five for _, five, _ in by_day), sum(seven for *_, seven in by_day), by_day)


def _window_of(detail: str | None) -> int | None:
    """0 for a refusal of the 5-hour window, 1 for one of a weekly window ('seven_day', 'seven_day_opus'…), None for
    one that names neither."""
    if detail == "five_hour":
        return 0
    return 1 if (detail or "").startswith("seven_day") else None


# The blocks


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
    """L2: the days on which the 5-hour window reached PEAK_FIVE_HOUR or the weekly one PEAK_SEVEN_DAY, per week of
    the period's days that the snapshots cover; N/A when no snapshot of the period gives a window's use. The rate is
    judged as shown, so a status never disagrees with its text. Impact: the cost of the peak days on a watch or fix,
    of the days judged on a good result."""
    from .checks import CheckResult  # checks imports this module, so not at the top

    five, seven = _window(ds, _FIVE_HOUR), _window(ds, _SEVEN_DAY)
    judged = {day for day in ds.period.days() if ds.coverage.covers(day, "snapshots")}
    if (five.peak is None and seven.peak is None) or not judged:
        return CheckResult(id="L2", dimension="limits", title=L2_TITLE, status="na", value_text=NO_SNAPSHOTS,
                           target_text=L2_TARGET, advice="", impact=0.0, link=L2_LINK)
    peaks = ({day for day, used in five.daily if used is not None and used >= PEAK_FIVE_HOUR}
             | {day for day, used in seven.daily if used is not None and used >= PEAK_SEVEN_DAY})
    shown, text = _per_week(len(peaks) / (len(judged) / 7))
    status = "good" if not peaks else "watch" if shown < 1 else "fix"
    spent: dict[date, float] = defaultdict(float)
    for m in ds.msgs:
        spent[m.day] += m.cost
    whole = sum(spent.values())
    about = judged if status == "good" else peaks
    return CheckResult(id="L2", dimension="limits", title=L2_TITLE, status=status,
                       value_text="none" if status == "good" else f"{text} days a week", target_text=L2_TARGET,
                       advice=L2_STRENGTH if status == "good" else L2_ADVICE,
                       impact=min(1.0, sum(spent[day] for day in about) / whole) if whole > 0 else 0.0, link=L2_LINK)


def _per_week(rate: float) -> tuple[float, str]:
    """(the rate as shown, its text): one decimal, and '<0.1' for a rate above zero that would show as none."""
    if 0 < rate < 0.05:
        return rate, "<0.1"
    shown = round(rate, 1)
    return shown, f"{shown:.1f}"
