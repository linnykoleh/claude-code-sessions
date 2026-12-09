"""`ccs stat tools`: how Claude used its tools over the last 30 days, or the period the flags pick. The calls with their
errors and the calls refused permission, the most called tools, the MCP servers, the skills, the subagents by type,
and the workflow runs with their agents, tokens and cost.

--json prints the whole view, the same numbers the screen shows; --csv prints every tool, the MCP tools among them;
--compact fits the screen in 24 rows."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "tools"
HELP = "tool calls, errors and denials, MCP servers, skills, subagent types and workflow runs"
ORDER = 70
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The common flags are all it takes."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.tools import build_tools
    from ._common import emit_csv, emit_json, empty_hint, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the view reads the tables it needs as it is built, so build it before the archive is closed
        view = build_tools(load_dataset(ctx, args, store, with_previous=False))
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(view)
    elif getattr(args, "csv", False):
        emit_csv(view.tools)
    else:
        from ..render.screens.tools import render_tools

        show(ctx, render_tools(view, theme_for(ctx, args), width=ctx.console().width,
                               compact=bool(getattr(args, "compact", False)), hint=empty_hint(args)))
    return 0
