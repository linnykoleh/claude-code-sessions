"""When you work, for `ccstat time`: every day of a period in one metric for the calendar, prompts by local weekday
and hour, active days and streaks, the most active day, the busiest hour and the shares of late and weekend prompts.

- Active days and streaks count the days with a prompt, from the transcripts or, on the days before them, from the
  prompt history, whatever metric the calendar shows.
- The hours come from the prompts of the transcripts: the history reaches the Dataset as prompts per day, without
  their time. Days no transcript covers have no hours, which is not zero: `punch_from` says where the hours begin.
- Streaks stay inside the period. The current one runs up to its last day, or to the day before while the last day
  has no prompt yet, so for a past year it is the streak that year ended with.
- The year comes from the period's days, so the two cannot disagree: a period that begins on New Year's Day and ends
  in that year is that year, whole or through its last day (--year, --period ytd); any other period has none."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, fields
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from ..render.export import to_jsonable
from .aggregate import current_streak, daily_metric, longest_streak

if TYPE_CHECKING:
    from .dataset import Dataset

LATE_HOUR = 22  # prompts from 22:00 to midnight are late
WEEKEND = (5, 6)  # Saturday and Sunday, as date.weekday() numbers them


@dataclass(frozen=True)
class TimeView:
    """What `ccstat time` shows, and what its --json carries, field by field (time_to_json writes the punch card
    as rows)."""

    label: str  # the period: '2026', or 'last 12 months (Dec 3, 2025 – Dec 2, 2026)'
    year: int | None  # the calendar year the period is, whole or through its last day; None for any other period
    metric: str  # what the calendar shows: one of aggregate.METRICS
    empty: bool  # no source covers any day of the period: the screen says so instead of drawing
    total: float | None  # the metric over the period, distinct sessions for 'sessions'; None: no day has data
    partial: bool  # the metric is cost and a model without a price was used: the dollars are lower bounds
    active_days: int  # days with a prompt
    days_with_data: int  # days the transcripts or the prompt history cover
    current_streak: int  # active days in a row up to the period's last day (or the day before)
    longest_streak: int
    most_active_day: tuple[date, float] | None  # the day with the most of the metric; the first of equal days
    busiest_hour: int | None  # the local hour with the most prompts; None without prompts
    late_share: float | None  # prompts from LATE_HOUR to midnight, of all prompts with an hour
    weekend_share: float | None  # prompts on Saturday and Sunday, of all prompts with an hour
    punch_from: date | None  # the first day with hours: the transcripts cover it; None when they cover no day
    heatmap: dict[date, float | None]  # the metric on every day of the period; None: no data that day
    punch: dict[tuple[int, int], int]  # (weekday 0 = Monday, hour 0–23) → prompts, local time; {} without hours


def build_time(ds_year: Dataset, *, metric: str = "prompts") -> TimeView:
    """The time view of ds_year's period: a calendar year, the last 12 months or the period of the flags. Reads the
    prompts, the history's prompts per day and the tables `metric` needs; raises ValueError for a metric that is not
    one of aggregate.METRICS."""
    ds = ds_year
    heatmap = daily_metric(ds, metric)
    prompts = heatmap if metric == "prompts" else daily_metric(ds, "prompts")
    active = {day for day, count in prompts.items() if count}
    days_with_data = sum(count is not None for count in prompts.values())  # the metric's days are among them
    values = [(day, value) for day, value in heatmap.items() if value is not None]
    if not values:
        total = None
    elif metric == "sessions":  # a session that spans days counts on each of them, but once here
        total = float(len(ds.active_session_ids()))
    else:
        total = sum(value for _, value in values)
    top = max(values, key=lambda item: item[1], default=None)  # max keeps the first of equal days
    days = ds.period.days()
    punch_from = next((day for day in days if ds.coverage.covers(day)), None)
    punch = _punch(ds) if punch_from is not None else {}
    prompted = sum(punch.values())
    by_hour = [sum(punch[weekday, hour] for weekday in range(7)) for hour in range(24)] if punch else []
    weekend = sum(punch[weekday, hour] for weekday in WEEKEND for hour in range(24)) if punch else 0
    return TimeView(
        label=ds.period.label,
        year=_year(days),
        metric=metric,
        empty=days_with_data == 0,
        total=total,
        partial=metric == "cost" and not all(m.priced for m in ds.msgs),
        active_days=len(active),
        days_with_data=days_with_data,
        current_streak=current_streak(active, days[-1]),
        longest_streak=longest_streak(active),
        most_active_day=top if top is not None and top[1] > 0 else None,
        busiest_hour=max(range(24), key=by_hour.__getitem__) if prompted else None,
        late_share=sum(by_hour[LATE_HOUR:]) / prompted if prompted else None,
        weekend_share=weekend / prompted if prompted else None,
        punch_from=punch_from,
        heatmap=heatmap,
        punch=punch,
    )


def time_to_json(tv: TimeView) -> dict[str, Any]:
    """The --json document of the view, but for the schema version that the export adds: its fields, unrounded,
    with dates in ISO. The punch card is a row per cell, {"weekday": 0–6 (0 = Monday), "hour": 0–23, "prompts": n}
    in local time, from Monday 0:00 and zeros included; [] when no transcript covers the period: its hours are not
    known, which is not zero at every hour."""
    doc = {f.name: getattr(tv, f.name) for f in fields(tv)}
    doc["punch"] = [{"weekday": weekday, "hour": hour, "prompts": prompts}
                    for (weekday, hour), prompts in sorted(tv.punch.items())]
    return to_jsonable(doc)


def _year(days: list[date]) -> int | None:
    """The calendar year of a period's days: from New Year's Day through a day of that year; None for others."""
    first, last = days[0], days[-1]
    return first.year if first == date(first.year, 1, 1) and last.year == first.year else None


def _punch(ds: Dataset) -> dict[tuple[int, int], int]:
    """The prompts of the transcripts by local weekday and hour, every cell of the 7 × 24 grid. On the night the
    clocks go back, the repeated hour counts in that hour; on the night they go forward, the skipped one has none."""
    tz = ds.period.tz
    counts: Counter[tuple[int, int]] = Counter()
    for prompt in ds.prompts:
        moment = datetime.fromtimestamp(prompt.ts, tz)
        counts[moment.weekday(), moment.hour] += 1
    return {(weekday, hour): counts[weekday, hour] for weekday in range(7) for hour in range(24)}
