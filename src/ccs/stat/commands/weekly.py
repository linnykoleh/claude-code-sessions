"""`ccs stat weekly`: the table of `ccs stat daily` by week, Monday to Sunday, over the last 12 weeks unless --period or
--since says otherwise; daily.run_periods draws it."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from . import daily

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "weekly"
HELP = "a table of each week: tokens by kind and cost (--breakdown: each model's cost)"
ORDER = 72
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    daily.add_arguments(parser)


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    return daily.run_periods(ctx, args, "week")
