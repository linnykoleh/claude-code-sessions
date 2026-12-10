"""`ccs stat board`, which `ccs stat` runs without a command in a terminal: the board of every day the transcripts
cover, written to ccs stat's cache folder and opened in your default browser; --no-open only writes it. The page
picks the period (today, 7, 30 or 90 days, or all), the projects (a click on each in the list) and the metric itself,
so --period, --since and --until do not narrow it; --project and --model do, and --anonymize hides the names of the
projects. It lists no sessions: ccs does."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "board"
HELP = "the board in your browser: projects, agent time, cost, tokens and activity by day; it loads nothing"
ORDER = 79
NEEDS_DATA = True
FILE = "ccstat-board.html"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-open", action="store_true", help="write the page without opening it in your browser")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    import sys
    import webbrowser

    from .. import paths
    from ..metrics.board import build_board
    from ..metrics.period import parse_period
    from ..render.board import render_board
    from ._common import load_dataset, load_store

    if getattr(args, "json", False) or getattr(args, "csv", False):
        raise ValueError("ccs stat board writes a page: --json and --csv go with the other commands")
    store = load_store(ctx)
    try:
        first, _ = store.coverage().get("transcripts", (None, None))
        period = parse_period(period="all", since=None, until=None, now=ctx.now, tz=ctx.tz, data_start=first)
        ds = load_dataset(ctx, args, store, period, with_previous=False)
        data = build_board(ds, made=ctx.now.astimezone(ctx.tz), anonymize=bool(getattr(args, "anonymize", False)))
    finally:
        store.close()
    path = (ctx.cache_dir / FILE).absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", opener=paths.private_opener) as out:  # it holds names and titles
        out.write(render_board(data))
    print(f"Wrote {path}")
    if not getattr(args, "no_open", False) and not webbrowser.open(path.as_uri()):
        print("ccs stat: found no browser to open the page in", file=sys.stderr)
    return 0
