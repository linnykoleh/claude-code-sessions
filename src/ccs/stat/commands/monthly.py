"""`ccs stat monthly`: the table of `ccs stat daily` by calendar month, over the last 12 months unless --period or
--since says otherwise; daily.run_periods draws it."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from . import daily

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "monthly"
HELP = "a table of each month: tokens by kind and cost (--breakdown: each model's cost)"
ORDER = 73
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    daily.add_arguments(parser)


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    return daily.run_periods(ctx, args, "month")
