"""What the command modules share: the synced archive and the Dataset of a period under --project and --model.

The leading '_' keeps this module out of the command list. Like the commands, it imports the metrics and the archive
only inside its functions, so `ccs stat --help` stays fast."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext
    from ..ingest.store import Store
    from ..metrics.dataset import Dataset
    from ..metrics.period import Period


def load_store(ctx: AppContext) -> Store:
    """The archive, brought up to date unless --no-sync. The context keeps it open for the rest of the command,
    which the Dataset needs: it reads each table when it is first asked for."""
    return ctx.open_store()


def load_dataset(ctx: AppContext, args: argparse.Namespace, store: Store, period: Period, *,
                 with_previous: bool = True) -> Dataset:
    """The facts of `period` under --project and --model, with the previous period of equal length for trends unless
    `with_previous` is False."""
    from ..metrics.dataset import Dataset

    return Dataset.load(store, period, ctx.prices(), project=getattr(args, "project", None),
                        model=getattr(args, "model", None), with_previous=with_previous)
