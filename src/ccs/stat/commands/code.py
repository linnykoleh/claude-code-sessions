"""`ccs stat code`: what Claude changed and shipped over the last 30 days, or the period the flags pick. The lines added
and removed with the files and the dollars per 100 lines, the lines of each day as two-sided bars, the share of the
lines by the main thread, subagents and workflows, the commits, pushes and pull requests, the web pages fetched and
the projects with the most lines changed.

--json prints the whole view, the same numbers the screen shows; --csv prints the lines of each day; --compact fits the
screen in 24 rows; --anonymize hides the project names."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "code"
HELP = "lines added and removed by day and project, files, commits, pushes, pull requests and web pages"
ORDER = 60
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The common flags are all it takes."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.code import build_code
    from ._common import emit_csv, emit_json, empty_hint, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the view reads the tables it needs as it is built, so build it before the archive is closed
        view = build_code(load_dataset(ctx, args, store, with_previous=False),
                          anonymize=bool(getattr(args, "anonymize", False)))
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(view)
    elif getattr(args, "csv", False):
        emit_csv([{"day": day, "lines_added": added, "lines_removed": removed}
                  for day, added, removed in view.daily])
    else:
        from ..render.screens.code import render_code

        show(ctx, render_code(view, theme_for(ctx, args), width=ctx.console().width,
                              compact=bool(getattr(args, "compact", False)), hint=empty_hint(args)))
    return 0
