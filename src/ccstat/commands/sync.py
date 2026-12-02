"""`ccstat sync`: brings the archive up to date and prints nothing, for a Claude Code hook that keeps the archive
fresh between runs. `-v` prints what the sync did. --refresh reads every transcript again; the rows of transcripts
that are gone stay either way."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext
    from ..ingest.sync import SyncReport

NAME = "sync"
HELP = "update the archive without printing anything (for a hook)"
ORDER = 95
NEEDS_DATA = True


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-v", "--verbose", action="store_true", help="print what the sync did")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..ingest.sync import sync_archive

    store, report = sync_archive(ctx)
    store.close()
    if args.verbose:
        print("the archive was not synced" if report is None else describe(report))
    return 0


def describe(report: SyncReport) -> str:
    """One line, such as 'synced 1,234 transcripts: 40 read by 8 processes, 2 gone, in 0.84 s'."""
    files = f"{report.files_total:,} transcript{'' if report.files_total == 1 else 's'}"
    read = f"{report.files_parsed:,} read" + (f" by {report.workers} processes" if report.workers > 1 else "")
    return f"synced {files}: {read}, {report.files_gone:,} gone, in {report.seconds:.2f} s"
