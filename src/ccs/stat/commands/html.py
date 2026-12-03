"""`ccs stat html`: the screens on one HTML page, written to a file and, with --open, opened in the browser.

The page holds the overview, time, projects, sessions, code, tools, context, habits and limits of the period the flags
pick, each built as its own command builds it and with the same flags, so its numbers are those of each command's
--json; the time section covers what `ccs stat time` covers, the last 12 months unless --period, --since or --until
says otherwise. Its charts are drawn in the page itself, which loads nothing, so the data never leaves the machine
(render.html).

-o names the file, or a folder to write ccstat-report.html in; by default it goes to ccs stat's cache folder. A folder
that is missing is made, and the command prints where the page went. --theme dark or light keeps the page in one
colour scheme, which otherwise follows the browser's; --anonymize hides the project names and titles as the other
commands do; --project and --model narrow every section. The page is no table: --json and --csv belong to the other
commands."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from ..context import AppContext

NAME = "html"
HELP = "the screens on one HTML page with charts and tooltips; the page loads nothing, so your data stays here"
ORDER = 80
NEEDS_DATA = True
FILE = "ccstat-report.html"
PERIOD_FLAGS = ("period", "since", "until")  # the flags that give `ccs stat time` a period other than 12 months


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-o", "--output", metavar="FILE",
                        help=f"write the page to FILE, or to {FILE} in the folder FILE names "
                             f"(default: {FILE} in ccs stat's cache folder)")
    parser.add_argument("--open", action="store_true", help="open the page in your browser")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    import sys
    import webbrowser

    from .. import paths
    from ..metrics.checks import build_habits
    from ..metrics.code import build_code
    from ..metrics.context import build_context
    from ..metrics.limits import build_limits
    from ..metrics.overview import build_overview
    from ..metrics.projects import build_projects
    from ..metrics.sessions import build_sessions
    from ..metrics.timeview import build_time
    from ..metrics.tools import build_tools
    from ..render.html import Report, render_html
    from ._common import empty_hint, load_dataset, load_store, year_period
    from .overview import _scope  # the overview's title names the filters, so the page's does too

    if getattr(args, "json", False) or getattr(args, "csv", False):
        raise ValueError("ccs stat html writes a page: --json and --csv go with the other commands")
    path = _target(ctx, getattr(args, "output", None))
    anonymize = bool(getattr(args, "anonymize", False))
    store = load_store(ctx)
    try:  # the views read the tables they need as they are built, so build them before the archive is closed
        ds = load_dataset(ctx, args, store)
        year = load_dataset(ctx, args, store, year_period(ctx, store), with_previous=False)
        period_given = any(getattr(args, flag, None) is not None for flag in PERIOD_FLAGS)
        report = Report(
            period=ds.period,
            # no_advice: the habits section holds the verdict, so the overview need not judge the checks twice
            overview=build_overview(ds, year, anonymize=anonymize, scope=_scope(args), no_advice=True),
            time=build_time(ds if period_given else year),
            projects=build_projects(ds, anonymize=anonymize),
            sessions=build_sessions(ds, anonymize=anonymize),
            sessions_held=len(ds.active_session_ids()),
            code=build_code(ds, anonymize=anonymize),
            tools=build_tools(ds),
            context=build_context(ds, anonymize=anonymize),
            habits=build_habits(ds, config_dir=ctx.config_dir),
            limits=build_limits(ds, now=ctx.now),
            made=ctx.now.astimezone(ctx.tz),
            hint=empty_hint(args),
            config_dir=str(ctx.config_dir),
            theme=getattr(args, "theme", None) or "auto",  # 'auto' leaves the scheme to the browser: ask no terminal
        )
    finally:
        store.close()
    page = render_html(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", opener=paths.private_opener) as out:  # it holds names and titles
        out.write(page)
    print(f"Wrote {path}")
    if getattr(args, "open", False) and not webbrowser.open(path.as_uri()):
        print("ccs stat: found no browser to open the page in", file=sys.stderr)
    return 0


def _target(ctx: AppContext, output: str | None) -> Path:
    """Where the page goes: the file -o names, or FILE in the folder it names; by default FILE in the cache folder.
    The path is absolute, so it can be opened from anywhere."""
    from pathlib import Path

    if output is None:
        return (ctx.cache_dir / FILE).absolute()
    path = Path(output).expanduser()
    return (path / FILE if path.is_dir() else path).absolute()
