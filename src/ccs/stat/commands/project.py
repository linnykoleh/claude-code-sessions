"""`ccs stat project <name>`: one project over the last 30 days, or the period the flags pick. Its cost with its share
of all projects and the change against the previous period, sessions, tokens, code and context; its cost of each day;
its costliest sessions with their ids, for `ccs stat session`; the models' shares of its cost; its tool calls; and the
verdict of the habit checks on the project alone, with the results to act on first.

The name is the project's label as `ccs stat projects` shows it, whole or in part, whatever the case; a name that
several labels hold is an error that names them, and one that none holds gets a message. --json prints the whole
view, the numbers of the other commands' tables for this project; --csv prints its sessions as `ccs stat sessions`
does; --compact fits the screen in 24 rows; --anonymize hides the project's name and folder and the sessions'
titles; --no-advice leaves out the verdict."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "project"
HELP = "one project in detail: cost, sessions, models, code, tools and the habit checks on it alone"
ORDER = 21
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", help="the project's name as ccs stat projects shows it, or part of it")
    # Without a default, so that `ccs stat --no-advice project …` keeps the flag the main parser took.
    parser.add_argument("--no-advice", action="store_true", default=argparse.SUPPRESS,
                        help="leave out the verdict of the habit checks and its advice")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.detail import build_project_detail
    from ._common import emit_csv, emit_json, empty_hint, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the detail reads the tables it needs, this period's and the previous one's, before the archive closes
        detail = build_project_detail(load_dataset(ctx, args, store), args.name,
                                      anonymize=bool(getattr(args, "anonymize", False)), config_dir=ctx.config_dir,
                                      no_advice=bool(getattr(args, "no_advice", False)))
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(detail)
    elif getattr(args, "csv", False):
        emit_csv(detail.sessions)
    else:
        from ..render.screens.detail import render_project_detail

        show(ctx, render_project_detail(detail, theme_for(ctx, args), width=ctx.console().width,
                                        compact=bool(getattr(args, "compact", False)), hint=empty_hint(args)))
    return 0
