"""Period rows for `ccs stat daily`, `weekly` and `monthly`: the tokens of each kind and the cost of each local day,
week (Monday to Sunday) or calendar month of the period that has a response, oldest first; with the breakdown, each
model's cost in it; and the total of the rows, which is the period's, since every response falls in one row.

A row counts the days of the period inside its unit, so the first and last week or month may count only part of
theirs: a row's start and end are the first and last day it counts. A unit without a response has no row, as in
ccusage: it either had none or lies before the transcripts. The days are the Dataset's, local days in the period's
time zone, so a unit follows the clock changes. These are the transcripts' responses only: the prompt history and
the stats cache have no cost and no tokens by kind."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, fields
from datetime import date, timedelta
from typing import TYPE_CHECKING

from .aggregate import Money, TokenTotals, token_totals, total_cost

if TYPE_CHECKING:
    from .dataset import Dataset, Msg

UNITS = ("day", "week", "month")


@dataclass(frozen=True)
class PeriodRow:
    start: date  # the first day the row counts: its day, its week's Monday or its month's 1st, or the period's first
    end: date  # the last day the row counts: its day, its week's Sunday or its month's last day, or the period's last
    tokens: TokenTotals
    cost: Money
    by_model: dict[str, Money] | None  # with the breakdown, each model's cost (normalized id), costliest first


def build_periods(ds: Dataset, unit: str, *, breakdown: bool = False) -> list[PeriodRow]:
    """A row per `unit` (day, week or month) of ds's period with a response, oldest first; `breakdown` fills each
    row's by_model. Raises ValueError for another unit."""
    if unit not in UNITS:
        raise ValueError(f"unknown unit {unit!r}: use {', '.join(UNITS[:-1])} or {UNITS[-1]}")
    days = ds.period.days()
    groups: dict[date, list[Msg]] = defaultdict(list)
    for m in ds.msgs:
        groups[unit_start(m.day, unit)].append(m)
    return [PeriodRow(start=max(start, days[0]), end=min(_unit_end(start, unit), days[-1]),
                      tokens=token_totals(msgs), cost=total_cost(msgs),
                      by_model=_by_model((m.model, m.cost, not m.priced) for m in msgs) if breakdown else None)
            for start, msgs in sorted(groups.items())]


def periods_total(rows: Sequence[PeriodRow]) -> PeriodRow | None:
    """The rows as one, from the first one's start to the last one's end, with each model's cost added up when the
    rows have theirs; None without rows."""
    if not rows:
        return None
    tokens = TokenTotals(*(sum(getattr(row.tokens, f.name) for row in rows) for f in fields(TokenTotals)))
    cost = Money(sum(row.cost.usd for row in rows), any(row.cost.partial for row in rows))
    by_model = None
    if all(row.by_model is not None for row in rows):
        by_model = _by_model((model, money.usd, money.partial)
                             for row in rows for model, money in row.by_model.items())
    return PeriodRow(start=rows[0].start, end=rows[-1].end, tokens=tokens, cost=cost, by_model=by_model)


def unit_start(day: date, unit: str) -> date:
    """The first day of the unit that `day` falls in: the day, the Monday of its week or the 1st of its month."""
    if unit == "week":
        return day - timedelta(days=day.weekday())
    if unit == "month":
        return day.replace(day=1)
    return day


def units_back(day: date, unit: str, n: int) -> date:
    """The first day of the `n` units that end with the one `day` falls in: for 12 weeks, the Monday 11 weeks before
    the Monday of day's week; for 12 months, the 1st 11 months before the 1st of day's month."""
    start = unit_start(day, unit)
    if unit == "week":
        return start - timedelta(weeks=n - 1)
    if unit == "month":
        months = start.year * 12 + start.month - 1 - (n - 1)
        return date(months // 12, months % 12 + 1, 1)
    return start - timedelta(days=n - 1)


def _unit_end(start: date, unit: str) -> date:
    """The last day of the unit that begins on `start`."""
    if unit == "week":
        return start + timedelta(days=6)
    if unit == "month":
        return (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return start


def _by_model(costs: Iterable[tuple[str, float, bool]]) -> dict[str, Money]:
    """(model, USD, whether it is a lower bound) added up by model; costliest first, then by id."""
    usd: dict[str, float] = defaultdict(float)
    partial: dict[str, bool] = defaultdict(bool)
    for model, amount, lower_bound in costs:
        usd[model] += amount
        partial[model] = partial[model] or lower_bound
    ranked = sorted(usd, key=lambda model: (-usd[model], model))
    return {model: Money(usd[model], partial[model]) for model in ranked}
