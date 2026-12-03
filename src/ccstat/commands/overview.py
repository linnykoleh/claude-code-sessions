"""`ccstat`, or `ccstat overview`: the main screen. The last 30 days, or the period the flags pick, in six tiles,
the cost of each day, a calendar of the last 12 months, the top projects, the models and the spend by kind of token.

--metric picks what the calendar counts; --json prints the same numbers; --compact fits a 24-row terminal;
--anonymize hides the project names; --no-advice leaves out the verdict of the habit checks. An archive without data
gets a message that says where ccstat looked."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "overview"
HELP = "the main screen: the period at a glance and a year of activity (the default)"
ORDER = 10
NEEDS_DATA = True
DEFAULT_METRIC = "prompts"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    from ..metrics.aggregate import METRICS

    # Without defaults, so that a value given before the subcommand (`ccstat --metric cost overview`) is kept.
    parser.add_argument("--metric", choices=METRICS, default=argparse.SUPPRESS,
                        help=f"what the calendar counts per day (default: {DEFAULT_METRIC})")
    parser.add_argument("--no-advice", action="store_true", default=argparse.SUPPRESS,
                        help="leave out the verdict of the habit checks and its advice")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.overview import build_overview, overview_to_json
    from ._common import emit_json, load_dataset, load_store, show, theme_for, year_period

    if getattr(args, "csv", False):
        raise ValueError("the overview has no table to print as CSV: use --json, or --csv with ccstat projects")
    store = load_store(ctx)
    try:  # the overview reads the tables it needs as it is built, so build it before the archive is closed
        ds = load_dataset(ctx, args, store)
        year = load_dataset(ctx, args, store, year_period(ctx, store), with_previous=False)
        ov = build_overview(ds, year, metric=getattr(args, "metric", None) or DEFAULT_METRIC,
                            anonymize=bool(getattr(args, "anonymize", False)), scope=_scope(args),
                            no_advice=bool(getattr(args, "no_advice", False)))
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(overview_to_json(ov))
        return 0
    from ..render.screens.overview import render_overview

    show(ctx, render_overview(ov, theme_for(ctx, args), width=ctx.console().width,
                              compact=bool(getattr(args, "compact", False)), config_dir=ctx.config_dir))
    return 0


def _scope(args: argparse.Namespace) -> str:
    """What the filters keep, for the title: 'all projects', 'project alpha', 'model opus'…; with --anonymize the
    project is not named."""
    parts = []
    project, model = getattr(args, "project", None), getattr(args, "model", None)
    if project is not None:
        parts.append("selected projects" if getattr(args, "anonymize", False) else f"project {project.strip()}")
    if model is not None:
        parts.append(f"model {model.strip()}")
    return " · ".join(parts) or "all projects"
