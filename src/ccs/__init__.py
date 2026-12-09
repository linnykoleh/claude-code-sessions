"""ccs (Claude Code Sessions): browse and resume every Claude Code session across all projects, and see the
statistics of your Claude Code usage with `ccs stat`."""

import sys

__version__ = "0.7.0"


def main(argv: list[str] | None = None) -> int:
    """The ccs command. `ccs stat …` runs the statistics (ccs.stat.cli) without loading the session list, which takes
    a while to import: the status line runs `ccs stat record` on every update. Anything else is the session list."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["stat"]:
        from ccs.stat.cli import main as stat_main

        return stat_main(argv[1:])
    from ccs.cli import main as sessions_main

    return sessions_main(argv)
