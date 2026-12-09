"""`ccs stat daily`: the tokens of each kind and the cost of each day of the last 30 days, or of the period the flags
pick, as a table that ends with the period's total, --json or --csv; --breakdown adds each model's cost. `ccs stat
weekly` and `ccs stat monthly` draw the same table by week (Monday to Sunday) and by calendar month, over the last 12
weeks and the last 12 months unless --period or --since says otherwise; this module holds what the three share.

--json prints the rows and their total, --csv the rows; --compact fits the screen in 24 rows with the newest rows."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..context import AppContext
    from ..ingest.store import Store
    from ..metrics.period import Period
    from ..metrics.periods import PeriodRow

NAME = "daily"
HELP = "a table of each day: tokens by kind and cost (--breakdown: each model's cost)"
ORDER = 71
NEEDS_DATA = True
DEFAULT_UNITS = 12  # the weeks or months that weekly and monthly show without --period or --since
TITLES = {"day": "Daily", "week": "Weekly", "month": "Monthly"}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--breakdown", action="store_true", help="each model's cost on a line under its row")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    return run_periods(ctx, args, "day")


def run_periods(ctx: AppContext, args: argparse.Namespace, unit: str) -> int:
    """`ccs stat daily`, `weekly` or `monthly`: the table of `unit` (day, week or month)."""
    from ..metrics.periods import build_periods, periods_total
    from ._common import emit_csv, emit_json, empty_hint, load_dataset, load_store, period_summary, show, theme_for

    breakdown = bool(getattr(args, "breakdown", False))
    store = load_store(ctx)
    try:
        ds = load_dataset(ctx, args, store, _period(ctx, args, store, unit), with_previous=False)
        rows = build_periods(ds, unit, breakdown=breakdown)
    finally:
        store.close()
    total = periods_total(rows)
    if getattr(args, "json", False):
        emit_json({"period": period_summary(ds.period), "unit": unit, "breakdown": breakdown,
                   "rows": [_record(row) for row in rows], "total": None if total is None else _record(total)})
    elif getattr(args, "csv", False):
        emit_csv([_record(row, models=breakdown) for row in rows])
    else:
        from ..render.screens.periods import render_periods

        days = ds.period.days()
        show(ctx, render_periods(rows, total, theme_for(ctx, args), unit=unit, width=ctx.console().width,
                                 title=f"{TITLES[unit]} · {ds.period.label}", hint=empty_hint(args),
                                 compact=bool(getattr(args, "compact", False)), years=days[0].year != days[-1].year))
    return 0


def _period(ctx: AppContext, args: argparse.Namespace, store: Store, unit: str) -> Period:
    """The period of --period or --since, as for every command, and for daily the last 30 days without them. Weekly
    and monthly take the last DEFAULT_UNITS weeks or months instead: from the Monday or the 1st that many units
    before, through --until's day, today by default."""
    from ._common import period_for

    if unit == "day" or any(getattr(args, flag, None) is not None for flag in ("period", "since")):
        return period_for(ctx, args, store)
    from dataclasses import replace

    from ..metrics.period import parse_period
    from ..metrics.periods import units_back

    def span(since: str | None, until: str | None) -> Period:
        return parse_period(period=None if since else "1d", since=since, until=until, now=ctx.now, tz=ctx.tz,
                            data_start=None)

    last = span(None, getattr(args, "until", None)).days()[-1]  # --until, checked and never after today
    period = span(units_back(last, unit, DEFAULT_UNITS).isoformat(), last.isoformat())
    return replace(period, label=f"last {DEFAULT_UNITS} {unit}s ({period.label})")


def _record(row: PeriodRow, *, models: bool = True) -> dict[str, Any]:
    """What --json and --csv carry for a row: its fields and all its tokens, as the table shows them. Without the
    breakdown --csv leaves out the models, which would be an empty column."""
    record: dict[str, Any] = {"start": row.start, "end": row.end, "tokens": row.tokens,
                              "total_tokens": row.tokens.total, "cost": row.cost}
    if models:
        record["by_model"] = row.by_model
    return record
