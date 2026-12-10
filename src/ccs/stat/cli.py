"""Command line: parses the flags, finds the command and runs it; without a command it opens the board in the browser
(commands.board). An error becomes one line on stderr, never a traceback (set CCSTAT_DEBUG=1 to see it)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from types import ModuleType

from . import __version__

DEFAULT_COMMAND = "board"


def _common(suppress: bool) -> argparse.ArgumentParser:
    """Flags every command takes. The copy given to subcommands has no defaults, so a flag given before the
    subcommand (`ccs stat --tz UTC board`) is not reset by the subcommand's own default."""

    def d(value: object) -> object:
        return argparse.SUPPRESS if suppress else value

    parser = argparse.ArgumentParser(add_help=False)
    group = parser.add_argument_group("common options")
    group.add_argument("--project", default=d(None), help="only this project: its name or part of its path")
    group.add_argument("--model", default=d(None), help="only this model: an id or a family (opus, sonnet…)")
    group.add_argument("--tz", default=d(None), metavar="ZONE", help="count days in this time zone")
    group.add_argument("--anonymize", action="store_true", default=d(False),
                       help="hide the names of the projects (for screenshots)")
    group.add_argument("--refresh", action="store_true", default=d(False), help="read every transcript again")
    group.add_argument("--no-sync", action="store_true", default=d(False), help=argparse.SUPPRESS)
    return parser


def build_parser(commands: Sequence[ModuleType]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ccs stat",
        description="Statistics of your Claude Code usage on a board in your browser: projects, agent time, cost, "
        "tokens and activity by day. Without a command it opens the board.",
        parents=[_common(suppress=False)],
    )
    parser.add_argument("--version", action="version", version=f"ccs stat {__version__}")
    for module in commands:
        if module.NAME == DEFAULT_COMMAND:
            module.add_arguments(parser)  # `ccs stat --no-open` works without naming the board
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    for module in commands:
        p = sub.add_parser(module.NAME, help=module.HELP, description=module.HELP, parents=[_common(suppress=True)])
        module.add_arguments(p)
    return parser



def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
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
