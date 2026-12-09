"""`ccs stat models`: the models of the last 30 days, or of the period the flags pick, as two tables, --json or --csv.
Each model has its cost and share of the cost, its tokens, and the shares of its cost that the main thread,
subagents and workflows spent and that each effort level took; the row of all models closes both tables.

--json prints the rows and the row of all models; --csv prints the rows, a column per field, the splits too.
--compact fits the screen in 24 rows."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "models"
HELP = "models: their cost and tokens, and their cost by kind of agent and by effort"
ORDER = 70
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """The common flags are all it takes."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..metrics.models import build_models, models_total
    from ._common import (
        emit_csv,
        emit_json,
        empty_hint,
        load_dataset,
        load_store,
        models_title,
        period_summary,
        show,
        theme_for,
    )

    store = load_store(ctx)
    try:
        ds = load_dataset(ctx, args, store, with_previous=False)
        rows, total = build_models(ds), models_total(ds)
    finally:
        store.close()
    if getattr(args, "json", False):
        emit_json({"period": period_summary(ds.period), "models": rows, "total": total})
    elif getattr(args, "csv", False):
        emit_csv(rows)
    else:
        from ..render.screens.models import render_models

        show(ctx, render_models(rows, total, theme_for(ctx, args), width=ctx.console().width,
                                title=models_title(ds), hint=empty_hint(args),
                                compact=bool(getattr(args, "compact", False))))
    return 0
