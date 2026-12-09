"""Brings the archive up to date with the transcripts on disk. A file that has not changed since it was read is
skipped; a changed one is read again in full, and the rows it gave before are replaced when it was rewritten
rather than appended to. Files that disappear keep their rows, even with --refresh: the archive outlives Claude
Code's cleanup. The Claude Code folder is taken by its real path, so a symlinked spelling of it reads nothing twice.

When at least 8 files need reading, a pool of processes (one per CPU this process may use, at most 8) parses them
while this process writes what they found, file by file in the order of their paths, so the archive comes out the
same as when one process does it all. Where a pool cannot start or breaks down, this process parses what it did not.

A file whose facts hold a value SQLite refuses, which the parser did not foresee, is left out of the archive with a
line on stderr that names it, and the next sync tries it again; the other files of its batch are stored all the same.

One ccs stat syncs an archive at a time, holding `<db>.lock`; another one waits up to 30 s for it, then reads the
archive as it is and never sets it aside, as the first one may be syncing into it (`ccs stat sync`, a hook, waits 2 s
and does nothing). On a file system that cannot lock, the sync goes on without the lock.

Known limits of a rewrite:
- the file's rows are deleted before its new facts are stored, so a row that another, unchanged file also gives
  (a response both files hold, a session's cost-state) comes back only when that file is read again, or with
  `full`;
- the session's row is merged, not reset, so it keeps bounds, a title, a version or branches that only the old
  content of the file gave."""

from __future__ import annotations

import fcntl
import hashlib
import os
import signal
import sqlite3
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .. import paths
from . import parse
from .discover import TranscriptFile, discover
from .facts import FileFacts
from .history import import_history
from .snapshots import import_snapshots
from .stats_cache import import_stats_cache
from .store import FileRow, Store, retry_if_unusable

if TYPE_CHECKING:
    from ..context import AppContext
    from ..render.progress import ProgressLine

HEAD_BYTES = 4096  # a file whose first bytes changed was rewritten, not appended to
POOL_MIN_FILES = 8  # from this many files to read, a pool of processes parses them
POOL_MAX_WORKERS = 8
POOL_MAX_CHUNK = 32  # files sent to a parser process at once, at most
WRITE_BATCH = 64  # files written in one transaction
LOCK_WAIT = 30.0  # seconds a sync waits for another ccs stat's sync of the same archive
PROGRESS_MIN_FILES = 50  # a terminal shows a progress line when more files than this need reading
# A value SQLite refuses to store: a text UTF-8 cannot encode, an int beyond 64 bits, a type it has no column type
# for. Never a DatabaseError, which can show a damaged archive, and that must still set the archive aside.
_UNSTORABLE = (UnicodeEncodeError, OverflowError, sqlite3.InterfaceError)

Parsed = tuple[str, FileFacts]  # a file's head hash and its facts


@dataclass
class SyncReport:
    files_total: int
    files_parsed: int
    files_gone: int
    seconds: float
    workers: int = 1  # the processes that parsed the files; 1 is this one, also when a pool could not do it all


def sync(store: Store, config_dir: Path, *, full: bool = False,
         progress: Callable[[int, int], None] | None = None, workers: int | None = None) -> SyncReport:
    """Reads into the archive every transcript that changed since the last sync, or with `full` every one on disk;
    the rows of files that are gone stay either way. `workers` processes parse the files: by default min(8, the CPUs
    this process may use) when at least 8 need reading, else 1, which means this process. `progress(done, total)` is
    called after each file that needed reading."""
    started = time.monotonic()
    config_dir = config_dir.resolve()  # files are keyed, and record ids made, by path: one spelling per folder
    found = discover(config_dir)
    index = store.file_index()
    version = parse.PARSER_VERSION
    todo = [(tf, index.get(str(tf.path))) for tf in found]
    todo = [(tf, row) for tf, row in todo if full or _changed(tf, row, version)]
    workers = _worker_count(workers, len(todo))

    def parse_here() -> None:  # the pool could not start or broke down: this process parses the rest
        nonlocal workers
        workers = 1

    parsed = 0
    with closing(_parse_all([tf for tf, _ in todo], workers, parse_here)) as results:
        for start in range(0, len(todo), WRITE_BATCH):
            with store.transaction():  # a commit per file would cost about as much as parsing the file
                for done, (tf, row) in enumerate(todo[start:start + WRITE_BATCH], start + 1):
                    result = next(results)
                    if result is not None:  # None: gone or unreadable since it was found; the next sync will see
                        head_hash, facts = result
                        rewrite = full or (row is not None and (row.inode != tf.inode or tf.size < row.size
                                                                or row.head_hash != head_hash
                                                                or row.parser_version != version))
                        if _write_file(store, tf, facts, head_hash, rewrite=rewrite):
                            parsed += 1
                    if progress is not None:
                        progress(done, len(todo))
    on_disk = {str(tf.path) for tf in found}
    gone = [path for path, row in index.items() if not row.gone and path not in on_disk]
    store.mark_gone(gone)
    store.set_coverage("transcripts", *_transcript_bounds(store))
    return SyncReport(files_total=len(found), files_parsed=parsed, files_gone=len(gone),
                      seconds=time.monotonic() - started, workers=workers)


def open_synced_store(ctx: AppContext) -> Store:
    """The archive of ctx's Claude Code folder, brought up to date unless --no-sync (see sync_archive)."""
    return sync_archive(ctx)[0]


def sync_archive(ctx: AppContext) -> tuple[Store, SyncReport | None]:
    """Opens the archive of ctx's Claude Code folder and brings it up to date (see try_sync_archive). Returns the
    archive and the report of its transcripts' sync, which is None when nothing was synced: with --no-sync, or when
    another ccs stat held the archive for LOCK_WAIT seconds, after which the archive is read as it is. Opened so,
    without the lock, an archive that is damaged or of an unknown layout is not set aside, as another ccs stat may be
    syncing into it: the error that showed the problem is raised."""
    if not getattr(ctx.args, "no_sync", False):
        synced = try_sync_archive(ctx, LOCK_WAIT)
        if synced is not None:
            return synced
        print("ccs stat: another ccs stat is updating the archive; reading it as it is", file=sys.stderr)
    return Store.open(paths.archive_path(ctx.config_dir, ctx.data_dir), set_aside_unusable=False), None


def try_sync_archive(ctx: AppContext, wait: float) -> tuple[Store, SyncReport] | None:
    """Opens the archive of ctx's Claude Code folder and brings it up to date while holding its sync lock: the
    transcripts (every one again with --refresh), then what is new in the prompt history, the stats cache (and the
    copies of it in the imports folder) and the status-line snapshots. Returns the archive and the report of its
    transcripts' sync; None, having opened nothing, when another ccs stat held the lock for `wait` seconds. Damage that
    shows only while syncing sets the archive aside, as opening does, and the sync starts over in a new one."""
    path = paths.archive_path(ctx.config_dir, ctx.data_dir)
    with _sync_lock(path, wait) as free:
        if not free:
            return None
        return retry_if_unusable(path, lambda: _open_and_sync(path, ctx))


def _open_and_sync(path: Path, ctx: AppContext) -> tuple[Store, SyncReport]:
    """Opens the archive at `path` and syncs every source into it; closes it again when that fails."""
    store = Store.open(path)
    try:
        with closing(_TerminalProgress()) as progress:
            report = sync(store, ctx.config_dir, full=bool(getattr(ctx.args, "refresh", False)), progress=progress)
        import_history(store, ctx.config_dir)
        import_stats_cache(store, ctx.config_dir, paths.imports_dir(ctx.data_dir))
        import_snapshots(store, paths.statusline_dir(ctx.data_dir))
    except BaseException:
        store.close()
        raise
    return store, report


@contextmanager
def _sync_lock(archive: Path, wait: float) -> Iterator[bool]:
    """Holds `<db>.lock`, an advisory lock beside the archive, while the archive is synced. Yields whether this
    process may sync it (see _acquire): False when another process held the lock for `wait` seconds."""
    paths.private_dir(archive.parent)
    fd = os.open(f"{archive}.lock", os.O_RDWR | os.O_CREAT, paths.PRIVATE_FILE)
    try:
        yield _acquire(fd, wait)
    finally:
        os.close(fd)  # releases the lock


def _acquire(fd: int, wait: float) -> bool:
    """Takes the lock on `fd`, trying again every 50 ms for `wait` seconds; False when it stayed taken. Where the
    file system cannot lock, such as some network ones (ENOLCK, EOPNOTSUPP), it says so on stderr and returns True:
    the sync goes on without the lock."""
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        except OSError as exc:
            print(f"ccs stat: cannot lock the archive ({exc.strerror or exc}); syncing it without the lock",
                  file=sys.stderr)
            return True


class _TerminalProgress:
    """The progress callback of a sync for a person: a progress line on stderr when stderr is a terminal and more
    than PROGRESS_MIN_FILES files need reading. The code that draws it is imported only then."""

    def __init__(self) -> None:
        self._terminal = _is_terminal(sys.stderr)
        self._line: ProgressLine | None = None

    def __call__(self, done: int, total: int) -> None:
        if self._line is None:
            if not self._terminal or total <= PROGRESS_MIN_FILES:
                return
            from ..render.progress import ProgressLine

            self._line = ProgressLine(sys.stderr)
        self._line(done, total)

    def close(self) -> None:
        if self._line is not None:
            self._line.close()


def _is_terminal(stream: object) -> bool:
    isatty = getattr(stream, "isatty", None)
    try:
        return bool(isatty and isatty())
    except ValueError:  # a closed stream
        return False


def _worker_count(requested: int | None, files: int) -> int:
    """How many processes parse `files` files; 1 means this one."""
    if requested is None:
        requested = min(POOL_MAX_WORKERS, _cpu_count()) if files >= POOL_MIN_FILES else 1
    return max(1, min(requested, files))


def _cpu_count() -> int:
    """The CPUs this process may run on, which a container or a CPU affinity can make fewer than the machine's; 1
    when that is unknown."""
    if hasattr(os, "process_cpu_count"):  # Python 3.13+
        return os.process_cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):  # Linux
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


def _parse_all(files: list[TranscriptFile], workers: int,
               fallback: Callable[[], None]) -> Iterator[Parsed | None]:
    """The parse of each file, in the order of `files`: in this process when `workers` is 1, else in a pool of that
    many processes. Where the pool cannot start or breaks down, it calls fallback() and this process parses the files
    the pool did not. Closing the iterator early stops the pool."""
    given = 0  # parses the pool gave
    if workers > 1:
        import concurrent.futures as futures  # only a sync of many files needs it

        # Sending files in chunks saves messages between the processes; four chunks a worker keep the work even.
        chunk = max(1, min(POOL_MAX_CHUNK, len(files) // (workers * 4)))
        try:
            pool = futures.ProcessPoolExecutor(workers, initializer=_ignore_interrupts)
            try:
                for parsed in pool.map(_parse, files, chunksize=chunk):
                    yield parsed
                    given += 1
            finally:
                pool.shutdown(cancel_futures=True)
        except (OSError, NotImplementedError, ImportError, futures.BrokenExecutor):
            # No working multiprocessing or semaphores here, as in some sandboxes and containers, or a worker process
            # that could not start or was killed (BrokenProcessPool).
            fallback()
    yield from map(_parse, files[given:])


def _parse(tf: TranscriptFile) -> Parsed | None:
    """The head hash and facts of one file; None when it was removed or became unreadable since it was found."""
    try:
        return _head_hash(tf.path), parse.parse_file(tf)
    except OSError:
        return None


def _ignore_interrupts() -> None:
    """Run in each parser process: Ctrl-C is left to the main process, which stops the pool."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def _write_file(store: Store, tf: TranscriptFile, facts: FileFacts, head_hash: str, *, rewrite: bool) -> bool:
    """Stores one file's facts in the open transaction. False, having stored nothing of the file, when they hold a
    value SQLite refuses (_UNSTORABLE), which a line on stderr says; the transaction goes on."""
    try:
        with store.savepoint():
            store.write_file(tf, facts, head_hash, rewrite=rewrite)
    except _UNSTORABLE as exc:
        print(f"ccs stat: skipped {tf.path}: it holds a value the archive cannot store ({exc})", file=sys.stderr)
        return False
    return True


def _changed(tf: TranscriptFile, row: FileRow | None, version: int) -> bool:
    if row is None or row.gone:
        return True
    return (row.inode, row.size, row.mtime_ns, row.parser_version) != (tf.inode, tf.size, tf.mtime_ns, version)


def _head_hash(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.sha1(f.read(HEAD_BYTES)).hexdigest()


def _transcript_bounds(store: Store) -> tuple[float | None, float | None]:
    """The first and last moment the archive's transcripts cover: its responses and prompts."""
    row = store.conn.execute("SELECT (SELECT MIN(ts) FROM messages), (SELECT MAX(ts) FROM messages), "
                             "(SELECT MIN(ts) FROM prompts), (SELECT MAX(ts) FROM prompts)").fetchone()
    firsts = [ts for ts in row[0::2] if ts is not None]
    lasts = [ts for ts in row[1::2] if ts is not None]
    return (min(firsts) if firsts else None, max(lasts) if lasts else None)
