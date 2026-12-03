"""Renders the screenshots of docs/stat.md, demo/stat/*.svg, from made-up data only:

    uv run python demo/stat/render_svg.py               # writes demo/stat/<screen>.svg for each screen in SCREENS
    uv run python demo/stat/render_svg.py --out /tmp/x  # somewhere else

It builds the demo's Claude Code folder with make_demo (120 days to Dec 2, 2026, with the cost-state totals Claude
Code would keep) and a month of status-line snapshots in a temporary folder (make_data), then runs each screen as
its command does, at 23:30 UTC on Dec 2, 2026 (late enough that the demo's last sessions have ended), in UTC, 110
columns wide, in the dark theme and in 24-bit colour, through a console that records what it prints, and saves that
with rich's save_svg. `ccs stat session` shows the session `ccs stat sessions` lists first, and `ccs stat verify` leaves
ccusage out, whether or not it is installed. The same code gives the same files. Nothing is read from the real
~/.claude. demo/stat/record_gif.py records the animated demo from the same data; draw both again together."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import random
import sys
import tempfile
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from make_demo import make_demo  # demo/ is the script's folder, so it is on sys.path
from rich.console import Console

from ccs.stat import cli, commands
from ccs.stat.context import AppContext
from ccs.stat.record import snapshot_from_statusline, write_snapshot
from ccs.stat.render.console import make_console

HERE = Path(__file__).resolve().parent
TODAY = date(2026, 12, 2)
NOW = datetime(2026, 12, 2, 23, 30, tzinfo=UTC)
WIDTH = 110
# file name → the command line after `ccs stat`; each also gets the flags in COMMON
SCREENS = {
    "overview": [],
    "habits": ["habits"],
    "projects": ["projects"],
    "project": ["project", "payments"],
    "sessions": ["sessions"],
    "session": ["session"],  # and the id of the session `ccs stat sessions` lists first: see main()
    "code": ["code"],
    "context": ["context"],
    "tools": ["tools"],
    "models": ["models"],
    "daily": ["daily"],
    "time": ["time"],
    "limits": ["limits"],
    "verify": ["verify", "--no-ccusage"],
}
COMMON = ["--tz", "UTC", "--width", str(WIDTH), "--theme", "dark", "--color", "always"]
# what ccs stat reads from the environment, set here so a developer's own settings never reach the pictures
CLEARED = ("NO_COLOR", "FORCE_COLOR", "COLORFGBG", "COLUMNS", "CCSTAT_MUTE", "CCSTAT_DEBUG", "TZ")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=HERE, help="folder to write the SVG files to (default: demo/)")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ccstat-demo-") as folder:
        root = Path(folder)
        make_data(root)
        for name in CLEARED:  # in os.environ itself, which some parts of ccs stat read
            os.environ.pop(name, None)
        os.environ.update({"CLAUDE_CONFIG_DIR": str(root / "claude"), "CCSTAT_DATA_DIR": str(root / "data"),
                           "XDG_CACHE_HOME": str(root / "cache"), "CCSTAT_NOW": NOW.isoformat()})
        session = costliest_session()
        for name, flags in SCREENS.items():
            flags = [*flags, session] if name == "session" else flags
            path = args.out / f"{name}.svg"
            render(flags + COMMON, path, title=" ".join(["ccs", "stat", *flags]))
            print(path)


def make_data(root: Path) -> None:
    """The demo's Claude Code folder, root/claude, with the cost-state totals Claude Code would keep, and its
    status-line snapshots, root/data: what the screenshots and the animation show."""
    make_demo(root / "claude", today=TODAY, priced_cost_state=True)
    write_snapshots(root / "data", until=NOW)


def costliest_session() -> str:
    """The id of the session `ccs stat sessions` lists first: the costliest of the last 30 days."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):  # --json prints the document on stdout, not on the console
        run(["sessions", "--top", "1", "--json", *COMMON], make_console(color="never", file=io.StringIO()))
    return json.loads(printed.getvalue())["sessions"][0]["session_id"]


def render(argv: list[str], path: Path, *, title: str) -> None:
    """Runs `ccs stat <argv>` with a console that records it, and saves what it printed as an SVG."""
    console = make_console(color="always", width=WIDTH, file=io.StringIO(), record=True,
                           env={"COLORTERM": "truecolor"})
    run(argv, console)
    console.save_svg(str(path), title=title)


def run(argv: list[str], console: Console) -> None:
    """Runs `ccs stat <argv>` as its command does, printing the screen on `console`."""
    modules = commands.discover()
    args = cli.build_parser(modules).parse_args(argv)
    module = {m.NAME: m for m in modules}[args.command or cli.DEFAULT_COMMAND]
    ctx = AppContext.from_args(args)
    ctx._console = console
    try:
        if module.run(ctx, args) != 0:
            sys.exit(f"ccs stat {' '.join(argv)} failed")
    finally:
        if ctx._store is not None:
            ctx._store.close()


def write_snapshots(data: Path, *, until: datetime, days: int = 30, seed: int = 7) -> None:
    """Status-line snapshots of the `days` days to `until`, as `ccs stat record` writes them for a subscriber: every
    two hours from 09:00 to 21:00 on three days in four. The 5-hour window fills within its windows (from 09:00,
    14:00 and 19:00), on a busy morning to 100 %; the weekly one fills through the week from Monday."""
    rng = random.Random(seed)
    weekly = 0.0
    for n in range(days):
        day = until.date() - timedelta(days=days - 1 - n)
        if day.weekday() == 0:
            weekly = 0.0
        if rng.random() < 0.25:
            continue  # no Claude Code that day, so no status line
        load = rng.uniform(0.35, 1.5)
        week_end = datetime.combine(day + timedelta(days=7 - day.weekday()), time(), UTC)
        window, five = None, 0.0
        for hour in range(9, 22, 2):
            when = datetime.combine(day, time(hour), UTC)
            if when > until:
                return
            index = (hour - 9) // 5
            if index != window:
                window, five = index, 0.0
            five = min(100.0, five + round(rng.randint(3, 40) * load))
            weekly = min(100.0, round(weekly + rng.uniform(0.4, 3.4) * load, 1))
            resets = when.replace(hour=9) + timedelta(hours=5 * (index + 1))
            update = {"session_id": f"demo-{n}", "model": {"id": "claude-opus-5-5"}, "rate_limits": {
                "five_hour": {"used_percentage": five, "resets_at": resets.timestamp()},
                "seven_day": {"used_percentage": weekly, "resets_at": week_end.timestamp()}}}
            write_snapshot(snapshot_from_statusline(update, when.timestamp()), data, min_interval=0)


if __name__ == "__main__":
    main()
