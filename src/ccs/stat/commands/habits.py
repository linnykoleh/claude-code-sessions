"""`ccs stat habits`: how the habits of the last 30 days, or of the period the flags pick, measure up against the checks
of spec §6.6, in four dimensions: limits, quality, autonomy and spend. The verdict, the strengths, up to three
opportunities with the share of usage each is about, each dimension against the previous period when the
transcripts cover all of it, every check in detail with its target, advice and page of Claude Code's docs, and the
rhythm of the work and the parallel sessions for information.

--json prints the whole view, the results the screen shows; --csv prints every check; --compact fits the verdict,
the strengths, the opportunities and the trend in 24 rows; --no-advice leaves out the strengths, the opportunities
and every advice; CCSTAT_MUTE=A3,D1 turns checks off by id. Check B3 counts the lines of the CLAUDE.md and AGENTS.md
files in the projects' folders and in Claude Code's folder, and keeps nothing else of them.

--insights adds how Claude Code's /insights judged the period's sessions, from the enumerated fields of its facets
(ccs.stat.ingest.insights) and never their free text: how many of the sessions it judged, and the count of each
outcome, level of helpfulness and satisfaction, kind of session, success and friction; --json carries it as
"insights", and --csv leaves it out."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "habits"
HELP = "the habit checks in four dimensions: verdict, strengths, opportunities, trend and every check"
ORDER = 70
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    # Without a default, so that `ccs stat --no-advice habits` keeps the flag the main parser took.
    parser.add_argument("--no-advice", action="store_true", default=argparse.SUPPRESS,
                        help="leave out the strengths, the opportunities and the advice of each check")
    parser.add_argument("--insights", action="store_true",
                        help="add how Claude Code's /insights judged the period's sessions (its enumerated fields)")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.checks import build_habits
    from ._common import emit_csv, emit_json, empty_hint, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the checks read the tables they need, this period's and the previous one's, before the archive closes
        ds = load_dataset(ctx, args, store)
        view = build_habits(ds, config_dir=ctx.config_dir, no_advice=bool(getattr(args, "no_advice", False)))
        insights = None
        if getattr(args, "insights", False):
            from ..ingest.insights import build_insights, read_facets

            insights = build_insights(read_facets(ctx.config_dir), ds.active_session_ids())
    finally:
        store.close()
    if getattr(args, "json", False):
        from ..render.export import to_jsonable

        emit_json(view if insights is None else {**to_jsonable(view), "insights": insights})
    elif getattr(args, "csv", False):
        emit_csv(view.results)
    else:
        from ..render.screens.habits import render_habits

        show(ctx, render_habits(view, theme_for(ctx, args), width=ctx.console().width,
                                compact=bool(getattr(args, "compact", False)), hint=empty_hint(args),
                                insights=insights))
    return 0
