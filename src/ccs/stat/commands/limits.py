"""`ccs stat limits`: the plan's 5-hour and weekly windows over the last 30 days, or the period the flags pick. How full
each window ran on each day and how often it was full, from the status line's snapshots that `ccs stat record` keeps;
the requests refused because a window was full, by day and window; and the 5-hour blocks of the responses with their
tokens, cost and burn rate.

--json prints the whole view, the same numbers the screen shows; --csv prints every block of the period; --compact
fits the screen in 24 rows. Without snapshots the screen says it has no percentages and shows the rest."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "limits"
HELP = "the 5-hour and weekly windows: their use per day, refused requests and 5-hour blocks"
ORDER = 50
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The common flags are all it takes."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.limits import build_limits
    from ._common import emit_csv, emit_json, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the view reads the tables it needs as it is built, so build it before the archive is closed; the
        # previous period's responses tell where a block that reaches into the period began
        view = build_limits(load_dataset(ctx, args, store), now=ctx.now)
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(view)
    elif getattr(args, "csv", False):
        emit_csv(view.blocks)
    else:
        from ..render.screens.limits import render_limits

        show(ctx, render_limits(view, theme_for(ctx, args), width=ctx.console().width,
                                compact=bool(getattr(args, "compact", False))))
    return 0
