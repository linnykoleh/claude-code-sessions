"""`ccs stat tui`: the screens of ccs stat in one window of the terminal. A tab each for the overview, projects,
sessions, time, code, tools, context, habits and limits shows what its command prints, drawn for the width of the
window. Enter on a project opens it as `ccs stat project` does, and Enter on a session, in the sessions tab or in a
project, opens it as `ccs stat session` does; Esc goes back and q quits; left and right, or 1 to 9, change the tab.

It takes the common flags (the period, --project, --model, --tz, --theme, --compact and --anonymize among them), and
--metric and --no-advice as the overview does. --json and --csv belong to the other commands, and the screens are
drawn for the width of the window, whatever --width says.

The window needs Textual, which the tui extra brings: without it the command says how to install it and exits 1,
before it reads anything. It runs in a terminal only. Textual is imported only when the command runs (ccs.stat.tui.app),
so the other commands start without it."""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

from .overview import DEFAULT_METRIC
from .update import ARCHIVE, PACKAGE

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "tui"
HELP = "the screens in one interactive window: Enter on a project or a session opens it (needs the tui extra)"
ORDER = 80
NEEDS_DATA = True
INSTALL = f"uv tool install --force '{PACKAGE}[tui] @ {ARCHIVE}'"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    from ..metrics.aggregate import METRICS

    # Without defaults, so that a value given before the subcommand (`ccs stat --no-advice tui`) is kept.
    parser.add_argument("--metric", choices=METRICS, default=argparse.SUPPRESS,
                        help=f"what the calendars of the overview and time count per day (default: {DEFAULT_METRIC})")
    parser.add_argument("--no-advice", action="store_true", default=argparse.SUPPRESS,
                        help="leave out the verdict of the habit checks and its advice")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    if getattr(args, "json", False) or getattr(args, "csv", False):
        raise ValueError("the TUI has no --json or --csv: the other commands print them")
    try:
        from ..tui.app import CcstatApp, Pages
    except ModuleNotFoundError as missing:
        if (missing.name or "").partition(".")[0] != "textual":
            raise
        raise RuntimeError(f"the TUI needs Textual, which comes with the tui extra; install with: {INSTALL}") from None
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise ValueError("the TUI needs a terminal; in a pipe, use the other commands")
    from ._common import load_store, theme_for

    theme = theme_for(ctx, args)  # before the window takes the terminal: --theme auto may ask it for its background
    store = load_store(ctx)
    try:
        app = CcstatApp(Pages(ctx, args, store, theme))
        app.run()
        return app.return_code or 0
    finally:
        store.close()
