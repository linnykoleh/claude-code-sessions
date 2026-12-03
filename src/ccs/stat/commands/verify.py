"""`ccs stat verify`: each session's cost and lines as ccs stat counts them against the totals Claude Code keeps itself
(its cost-state records), the spread of the ratios and the sessions that fall below the threshold the spread gives;
when ccusage is already installed, also a day-by-day check of the cost against it, run offline with its telemetry off.

--json prints the whole view, with every compared session; --csv prints those sessions as rows; --compact fits the
screen in 24 rows. Sessions that began before the period or go on after it are left out, and --model does not apply:
Claude Code's totals cover every model. --top sets how many flagged sessions the screen lists; --no-ccusage skips the
ccusage run, which can take a while; under --project it is skipped anyway, since ccusage covers every project.
ccusage counts its days in the system's time zone, so with another --tz the days it shares with ccs stat can differ at
their ends."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext
    from ..metrics.verify import VerifyView

NAME = "verify"
HELP = "ccs stat's cost and lines per session against Claude Code's own totals, and ccusage if installed"
ORDER = 60
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    from ..metrics.verify import COMPACT_TOP, DEFAULT_TOP

    parser.add_argument("--top", type=int, metavar="N",
                        help=f"list the first N flagged sessions (default: {DEFAULT_TOP}, "
                             f"{COMPACT_TOP} with --compact)")
    parser.add_argument("--no-ccusage", action="store_true", help="do not run ccusage, even if it is installed")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from ..metrics.verify import build_verify
    from ._common import (
        emit_csv,
        emit_json,
        empty_hint,
        load_dataset,
        load_store,
        period_summary,
        show,
        theme_for,
    )

    if args.model is not None:
        raise ValueError("verify compares whole sessions, so --model does not apply")
    if args.top is not None and args.top < 1:
        raise ValueError(f"--top needs a number from 1, got {args.top}")
    store = load_store(ctx)
    try:
        ds = load_dataset(ctx, args, store, with_previous=False)
        view = build_verify(ds, anonymize=args.anonymize, env=ctx.env, with_ccusage=not args.no_ccusage,
                            project_filtered=args.project is not None)
    finally:
        store.close()
    if args.json:
        emit_json({"period": period_summary(ds.period), **asdict(view)})
    elif args.csv:
        emit_csv(_csv_rows(view))
    else:
        from ..render.screens.verify import render_verify

        title = f"Verify · {ds.period.label}"
        show(ctx, render_verify(view, theme_for(ctx, args), width=ctx.console().width, compact=args.compact,
                                top=args.top, title=title, hint=empty_hint(args)))
    return 0


def _csv_rows(view: VerifyView) -> list[dict]:
    """The compared sessions as flat rows: Money and the pairs of lines become columns of their own."""
    return [{
        "session_id": row.session_id, "started": row.started, "project": row.project,
        "ours_usd": row.ours.usd, "ours_partial": row.ours.partial, "ledger": row.ledger, "ratio": row.ratio,
        "lines_ours_added": row.lines_ours[0], "lines_ours_removed": row.lines_ours[1],
        "lines_ledger_added": None if row.lines_ledger is None else row.lines_ledger[0],
        "lines_ledger_removed": None if row.lines_ledger is None else row.lines_ledger[1],
        "flag": row.flag,
    } for row in view.sessions]
