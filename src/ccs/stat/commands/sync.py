"""`ccs stat sync`: brings the archive up to date and prints nothing, for a Claude Code hook that keeps the archive
fresh between runs. `-v` prints what the sync did. --refresh reads every transcript again; the rows of transcripts
that are gone stay either way. When another ccs stat is syncing the archive, it waits LOCK_WAIT seconds at most and
then does nothing: a hook must not hold Claude Code up, and the other ccs stat reads the same files."""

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
LOCK_WAIT = 2.0  # seconds to wait for another ccs stat's sync of the archive


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-v", "--verbose", action="store_true", help="print what the sync did")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ..ingest.sync import try_sync_archive

    if getattr(args, "no_sync", False):
        done = "the archive was not synced"
    else:
        synced = try_sync_archive(ctx, LOCK_WAIT)
        if synced is None:
            done = "the archive was not synced: another ccs stat is updating it"
        else:
            store, report = synced
            store.close()
            done = describe(report)
    if args.verbose:
        print(done)
    return 0


def describe(report: SyncReport) -> str:
    """One line, such as 'synced 1,234 transcripts: 40 read by 8 processes, 2 gone, in 0.84 s'."""
    files = f"{report.files_total:,} transcript{'' if report.files_total == 1 else 's'}"
    read = f"{report.files_parsed:,} read" + (f" by {report.workers} processes" if report.workers > 1 else "")
    return f"synced {files}: {read}, {report.files_gone:,} gone, in {report.seconds:.2f} s"
