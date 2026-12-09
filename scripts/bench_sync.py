"""Times the sync of the archive against the targets of spec §6.7: the first run (cold, into a new archive) within
15 s and a run with nothing new (warm) within 1 s. A run is what a command does before it draws: take the lock,
open the archive, sync the transcripts and import the other sources. The archive is new and lives in a temporary
folder, so ccs stat's own archive is never touched. Prints counts and times only.

    uv run python scripts/bench_sync.py              # reads $CLAUDE_CONFIG_DIR or ~/.claude
    uv run python scripts/bench_sync.py --serial     # also a cold sync parsed in one process, to compare
    uv run python scripts/bench_sync.py --keep       # keep the temporary folder with the archive

Exits with 1 when a target is missed.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ccs.stat import paths  # noqa: E402
from ccs.stat.context import AppContext  # noqa: E402
from ccs.stat.ingest.store import Store  # noqa: E402
from ccs.stat.ingest.sync import SyncReport, sync, sync_archive  # noqa: E402

COLD_TARGET = 15.0  # seconds
WARM_TARGET = 1.0


def timed_run(env: Mapping[str, str]) -> tuple[float, SyncReport]:
    ctx = AppContext.from_args(argparse.Namespace(no_sync=False, refresh=False), env=env)
    started = time.monotonic()
    store, report = sync_archive(ctx)
    store.close()
    if report is None:
        raise SystemExit("another ccs stat held the archive; nothing was timed")
    return time.monotonic() - started, report


def line(name: str, seconds: float, report: SyncReport, target: float) -> str:
    processes = f" by {report.workers} processes" if report.workers > 1 else ""
    verdict = "ok" if seconds <= target else "MISSED"
    return (f"{name}: {report.files_total:,} transcripts, {report.files_parsed:,} read{processes}, "
            f"{seconds:.2f} s (transcripts {report.seconds:.2f} s), target <= {target:g} s: {verdict}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--serial", action="store_true", help="also time a cold sync parsed in one process")
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder with the archive")
    args = parser.parse_args()

    folder = Path(tempfile.mkdtemp(prefix="ccstat-bench-"))
    env = {**os.environ, "CCSTAT_DATA_DIR": str(folder)}
    print(f"config: {paths.config_dir(env)}   archive folder: {folder}")
    try:
        cold, cold_report = timed_run(env)
        warm, warm_report = timed_run(env)
        print(line("cold", cold, cold_report, COLD_TARGET))
        print(line("warm", warm, warm_report, WARM_TARGET))
        if args.serial:
            store = Store.open(folder / "serial.db")
            try:
                serial = sync(store, paths.config_dir(env), workers=1)
            finally:
                store.close()
            print(f"serial cold: {serial.files_parsed:,} read in one process, transcripts {serial.seconds:.2f} s "
                  f"(the pool took {cold_report.seconds:.2f} s)")
    finally:
        if args.keep:
            print(f"kept {folder}")
        else:
            shutil.rmtree(folder, ignore_errors=True)
    return 0 if cold <= COLD_TARGET and warm <= WARM_TARGET else 1


if __name__ == "__main__":
    raise SystemExit(main())
