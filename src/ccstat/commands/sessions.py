"""`ccstat sessions`: the top sessions of the period by cost, peak context, time or start, as a table, --json or
--csv. Each row has the session's start, project, title, main model, duration, prompts, cost, peak context, lines
added and removed, and the share of its cost that subagents and workflows spent."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "sessions"
HELP = "table of the top sessions by cost, context, time or start"
ORDER = 30
NEEDS_DATA = True
SORT_NAMES = {"cost": "cost", "ctx": "peak context", "time": "time", "started": "start"}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    from ..metrics.sessions import DEFAULT_TOP, SORTS
    from ._common import COMPACT_TOP

    parser.add_argument("--sort", choices=SORTS, default="cost", help="order of the rows (default: cost)")
    parser.add_argument("--top", type=int, metavar="N",
                        help=f"only the first N sessions (default: {DEFAULT_TOP}; {COMPACT_TOP} with --compact)")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.sessions import DEFAULT_TOP, build_sessions
    from ._common import (
        COMPACT_TOP,
        emit_csv,
        emit_json,
        empty_hint,
        load_dataset,
        load_store,
        period_summary,
        show,
        theme_for,
    )

    top = args.top
    if top is None:
        top = COMPACT_TOP if args.compact and not (args.json or args.csv) else DEFAULT_TOP
    store = load_store(ctx)
    try:
        ds = load_dataset(ctx, args, store, with_previous=False)
        rows = build_sessions(ds, sort=args.sort, top=top, anonymize=args.anonymize)
        held = len(ds.active_session_ids())  # the sessions of the period: the rows are the first `top` of them
    finally:
        store.close()
    if args.json:
        emit_json({"period": period_summary(ds.period), "sort": args.sort, "top": top, "sessions": rows})
    elif args.csv:
        emit_csv(rows)
    else:
        from ..render.screens.sessions import render_sessions

        ranking = f"top {top} by" if held > top else "by"
        title = f"Sessions · {ds.period.label} · {ranking} {SORT_NAMES[args.sort]}"
        show(ctx, render_sessions(rows, theme_for(ctx, args), width=ctx.console().width, title=title,
                                  hint=empty_hint(args)))
    return 0
