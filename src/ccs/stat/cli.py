"""Command line: parses the flags, finds the command and runs it. Without a command, in a terminal, it opens the
window with a tab for each screen (ccs.stat.tui); in a pipe, inside Claude Code (/ccstat) or with --json or --csv
it prints the overview, and a named command always prints. An error becomes one line on stderr, never a traceback
(set CCSTAT_DEBUG=1 to see it). `ccs stat record` skips all of this: the status line calls it on every update, so it
starts without argparse, rich or the archive."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from types import ModuleType

from . import __version__

DEFAULT_COMMAND = "overview"


def _common(suppress: bool) -> argparse.ArgumentParser:
    """Flags every command takes. The copy given to subcommands has no defaults, so a flag given before the
    subcommand (`ccs stat --json projects`) is not reset by the subcommand's own default."""

    def d(value: object) -> object:
        return argparse.SUPPRESS if suppress else value

    parser = argparse.ArgumentParser(add_help=False)
    group = parser.add_argument_group("common options")
    group.add_argument("--period", default=d(None), help="7d, 30d (default), 90d, ytd or all")
    group.add_argument("--since", default=d(None), metavar="YYYY-MM-DD", help="first day, inclusive")
    group.add_argument("--until", default=d(None), metavar="YYYY-MM-DD", help="last day, inclusive")
    group.add_argument("--project", default=d(None), help="only this project: its name or part of its path")
    group.add_argument("--model", default=d(None), help="only this model: an id or a family (opus, sonnet…)")
    group.add_argument("--json", action="store_true", default=d(False), help="print JSON instead of a screen")
    group.add_argument("--csv", action="store_true", default=d(False), help="print the table as CSV")
    group.add_argument("--color", choices=("auto", "always", "never"), default=d("auto"))
    group.add_argument("--theme", choices=("auto", "dark", "light"), default=d("auto"))
    group.add_argument("--width", type=int, default=d(None), help="draw for this many columns")
    group.add_argument("--compact", action="store_true", default=d(False), help="fit a 24-row terminal")
    group.add_argument("--tz", default=d(None), metavar="ZONE", help="count days in this time zone")
    group.add_argument("--anonymize", action="store_true", default=d(False),
                       help="hide project names, titles and paths (for screenshots)")
    group.add_argument("--refresh", action="store_true", default=d(False), help="read every transcript again")
    group.add_argument("--no-sync", action="store_true", default=d(False), help=argparse.SUPPRESS)
    return parser


def build_parser(commands: Sequence[ModuleType]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ccs stat",
        description="Statistics of your Claude Code usage: projects, tokens, cost, context, code, limits and "
        "habits. Without a command, in a terminal, it opens a window with a tab for each screen; in a pipe it prints "
        "the overview. A command prints one screen, for scripts (--json, --csv) and /ccstat.",
        parents=[_common(suppress=False)],
    )
    parser.add_argument("--version", action="version", version=f"ccs stat {__version__}")
    for module in commands:
        if module.NAME == DEFAULT_COMMAND:
            module.add_arguments(parser)  # `ccs stat --metric cost` works without naming the overview
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    for module in commands:
        p = sub.add_parser(module.NAME, help=module.HELP, description=module.HELP, parents=[_common(suppress=True)])
        module.add_arguments(p)
    return parser


def opens_window(args: argparse.Namespace) -> bool:
    """Whether `ccs stat` without a command opens the window: in a terminal, unless --json or --csv asks for text."""
    return not (args.json or args.csv) and sys.stdin.isatty() and sys.stdout.isatty()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["record"]:
        from .record import main as record_main

        return record_main(argv[1:])

    from . import commands
    from .context import AppContext

    modules = commands.discover()
    parser = build_parser(modules)
    args = parser.parse_args(argv)
    by_name = {m.NAME: m for m in modules}
    module = by_name.get(args.command or DEFAULT_COMMAND)
    if module is None:
        parser.print_help()
        return 0
    run = module.run
    if args.command is None and opens_window(args):
        from .tui import run
    try:
        ctx = AppContext.from_args(args)
        return int(run(ctx, args) or 0)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:  # `ccs stat | head`: stop quietly
        try:
            sys.stdout = open(os.devnull, "w")  # noqa: SIM115 - flushing at exit must not fail again
        except OSError:
            pass
        return 0
    except Exception as exc:
        if os.environ.get("CCSTAT_DEBUG"):
            raise
        message = str(exc) or exc.__class__.__name__
        print(f"ccs stat: {message}", file=sys.stderr)
        return 1
