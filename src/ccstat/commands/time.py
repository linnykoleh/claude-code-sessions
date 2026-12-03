"""`ccstat time`: when you work. A calendar of the last 12 months in the metric --metric picks (prompts by default),
the active days, the streak and the most active day, and the prompts by weekday and hour.

--year shows a calendar year instead; --period, --since and --until a period of their own. --compact fits the
screen in 24 rows. --json prints the whole view, the same numbers the screen shows, with the prompts by weekday and
hour as rows of "weekday" (0 = Monday), "hour" (0–23) and "prompts"; --csv prints the calendar's days."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext
    from ..ingest.store import Store
    from ..metrics.period import Period

NAME = "time"
HELP = "when you work: a calendar of the year, prompts by weekday and hour, streaks"
ORDER = 40
NEEDS_DATA = True
DEFAULT_METRIC = "prompts"
_PERIOD_FLAGS = ("period", "since", "until")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    from ..metrics.aggregate import METRICS

    # Without defaults, so that a value given before the subcommand (`ccstat --metric cost time`) is kept.
    parser.add_argument("--metric", choices=METRICS, default=argparse.SUPPRESS,
                        help=f"what the calendar shows (default: {DEFAULT_METRIC})")
    parser.add_argument("--year", type=int, default=argparse.SUPPRESS, metavar="YYYY",
                        help="a calendar year instead of the last 12 months")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.timeview import build_time, time_to_json
    from ._common import emit_csv, emit_json, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the view reads the tables it needs as it is built, so build it before the archive is closed
        ds = load_dataset(ctx, args, store, _period(ctx, args, store), with_previous=False)
        view = build_time(ds, metric=getattr(args, "metric", None) or DEFAULT_METRIC)  # the year is the period's
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(time_to_json(view))
    elif getattr(args, "csv", False):
        emit_csv([{"day": day, view.metric: value} for day, value in view.heatmap.items()])
    else:
        from ..render.screens.time import render_time

        show(ctx, render_time(view, theme_for(ctx, args), width=ctx.console().width,
                              compact=getattr(args, "compact", False)))
    return 0


def _period(ctx: AppContext, args: argparse.Namespace, store: Store) -> Period:
    """The year --year names, else the period of --period, --since and --until, else the last 12 months."""
    from ._common import period_for, year_period

    year = getattr(args, "year", None)
    given = [f"--{flag}" for flag in _PERIOD_FLAGS if getattr(args, flag, None) is not None]
    if year is not None and given:
        raise ValueError(f"--year cannot be combined with {' or '.join(given)}")
    return period_for(ctx, args, store) if given else year_period(ctx, store, year)
