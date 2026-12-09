"""`ccs stat context`: the context and the cache over the last 30 days, or the period the flags pick. The turns of every
thread, how large their context was and how many passed 200K and 400K tokens; the compactions; the cache hit rate of
the main thread and of its agents; the cache rebuilt after a break and what that cost; the sessions' peak context as
a share of the window; and the context each project's sessions start with.

--json prints the whole view, the same numbers the screen shows; --csv prints the base context of each project;
--compact fits the screen in 24 rows; --anonymize hides the project names, as `ccs stat projects --anonymize` does."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "context"
HELP = "context and cache: peak context, long turns, compactions, cache hits and rebuilds after a break"
ORDER = 70
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The common flags are all it takes."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.context import base_context_rows, build_context, context_to_json
    from ._common import emit_csv, emit_json, empty_hint, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the view reads the tables it needs as it is built, so build it before the archive is closed
        view = build_context(load_dataset(ctx, args, store, with_previous=False),
                             anonymize=bool(getattr(args, "anonymize", False)))
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(context_to_json(view))
    elif getattr(args, "csv", False):
        emit_csv(base_context_rows(view))
    else:
        from ..render.screens.context import render_context

        show(ctx, render_context(view, theme_for(ctx, args), width=ctx.console().width,
                                 compact=bool(getattr(args, "compact", False)), hint=empty_hint(args)))
    return 0
