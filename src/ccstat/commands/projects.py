"""`ccstat projects`: the projects of the period as a table, --json or --csv. Each row has the project's cost and
share of the cost, sessions, cost per session, 90th percentile of the peak context, lines added and removed, files
changed and its cost in each of the last 12 weeks."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..context import AppContext
    from ..metrics.period import Period
    from ..metrics.projects import ProjectRow

NAME = "projects"
HELP = "table of projects: cost, sessions, context, lines changed and a 12-week trend"
ORDER = 20
NEEDS_DATA = True
COMPACT_TOP = 18  # rows that leave room for the title, header and caption on a 24-row terminal


def add_arguments(parser: argparse.ArgumentParser) -> None:
    from ..metrics.projects import SORTS

    parser.add_argument("--sort", choices=SORTS, default="cost", help="order of the rows (default: cost)")
    parser.add_argument("--top", type=int, metavar="N",
                        help=f"only the first N projects (default: all; {COMPACT_TOP} with --compact)")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.projects import build_projects
    from ._common import emit_csv, emit_json, load_dataset, load_store, show, theme_for

    top = args.top
    if top is None and args.compact and not (args.json or args.csv):  # --json and --csv are not bound by the screen
        top = COMPACT_TOP
    store = load_store(ctx)
    try:  # the rows read the archive (the weekly costs, lazily), so build them before it is closed
        ds = load_dataset(ctx, args, store, with_previous=False)
        rows = build_projects(ds, sort=args.sort, top=top, anonymize=args.anonymize)
    finally:
        store.close()
    if args.json:
        emit_json({"period": period_summary(ds.period), "sort": args.sort, "projects": records(rows)})
    elif args.csv:
        emit_csv(records(rows))
    else:
        from ..render.screens.projects import render_projects

        show(ctx, render_projects(rows, theme_for(ctx, args), width=ctx.console().width,
                                  title=f"Projects · {ds.period.label}"))
    return 0


def period_summary(period: Period) -> dict[str, Any]:
    days = period.days()
    return {"label": period.label, "since": days[0], "until": days[-1]}


def records(rows: list[ProjectRow]) -> list[dict[str, Any]]:
    """What --json and --csv carry for each project: the fields of its row and the cost per session the screen
    shows, which is None for a project without sessions."""
    from ..render.screens.projects import cost_per_session

    return [{**asdict(row), "cost_per_session": cost_per_session(row)} for row in rows]
