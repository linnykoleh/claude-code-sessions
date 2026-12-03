"""`ccstat session <id>`: one session in detail. Its time, cost, tokens, context and code; its cost against the total
Claude Code keeps itself (its cost-state); its cost of each hour; its main thread, subagents and workflows apart; the
split of its cost by kind of token; and its tool calls.

The id may be cut short to its first characters, whatever the case; a start that several ids share is an error that
names them, and one that none has gets a message. Without --period, --since or --until the whole archive is searched,
so a session of any day is found; the flags narrow the search, and the facts, to their period. Only the days the
session was open on are read. --json prints the whole view; --csv prints its cost of each hour; --compact fits the
screen in 24 rows; --anonymize hides its project, title and branches."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext
    from ..metrics.dataset import Session
    from ..metrics.period import Period

NAME = "session"
HELP = "one session in detail: cost per hour, tokens, threads and agents, tools, edits and Claude Code's own cost"
ORDER = 31
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", help="the session's id, or its first characters")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.dataset import data_start
    from ..metrics.detail import build_session_detail, find_session
    from ..metrics.period import parse_period
    from ._common import emit_csv, emit_json, empty_hint, load_dataset, load_store, show, theme_for

    store = load_store(ctx)
    try:  # the detail reads the tables it needs before the archive closes
        period = parse_period(period=getattr(args, "period", None), since=getattr(args, "since", None),
                              until=getattr(args, "until", None), now=ctx.now, tz=ctx.tz,
                              data_start=data_start(store, ctx.tz), default="all")
        ds = load_dataset(ctx, args, store, period, with_previous=False)
        session = find_session(ds, args.id)
        if session is not None:  # read the days it was open on, not the whole archive: no other session it holds
            ds = load_dataset(ctx, args, store, _open_on(session, period, ctx), with_previous=False)  # matches too
        detail = build_session_detail(ds, args.id, anonymize=bool(getattr(args, "anonymize", False)))
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json(detail)
    elif getattr(args, "csv", False):
        emit_csv([{"hour": hour, "cost_usd": usd} for hour, usd in detail.hourly_cost])
    else:
        from ..render.screens.detail import render_session_detail

        searched = argparse.Namespace(**{**vars(args), "period": getattr(args, "period", None) or "all"})
        show(ctx, render_session_detail(detail, theme_for(ctx, args), width=ctx.console().width,
                                        compact=bool(getattr(args, "compact", False)), hint=empty_hint(searched)))
    return 0


def _open_on(session: Session, period: Period, ctx: AppContext) -> Period:
    """The days of `period` that `session` was open on, from the day of its first record to that of its last."""
    from ..metrics.period import parse_period, safe_local_day

    days = period.days()
    first = max(safe_local_day(session.first_ts, ctx.tz) or days[0], days[0])
    last = min(safe_local_day(session.last_ts, ctx.tz) or days[-1], days[-1])
    return parse_period(period=None, since=first.isoformat(), until=last.isoformat(), now=ctx.now, tz=ctx.tz,
                        data_start=None)
