"""Brings the archive up to date with the transcripts on disk. A file that has not changed since it was read is
skipped; a changed one is read again in full, and the rows it gave before are replaced when it was rewritten
rather than appended to. Files that disappear keep their rows: the archive outlives Claude Code's cleanup. The
Claude Code folder is taken by its real path, so a symlinked spelling of it reads nothing twice.

Known limits of a rewrite:
- the file's rows are deleted before its new facts are stored, so a row that another, unchanged file also gives
  (a response both files hold, a session's cost-state) comes back only when that file is read again, or with
  `full`;
- the session's row is merged, not reset, so it keeps bounds, a title, a version or branches that only the old
  content of the file gave."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .. import paths
from . import parse
from .discover import TranscriptFile, discover
from .history import import_history
from .snapshots import import_snapshots
from .stats_cache import import_stats_cache
from .store import FileRow, Store

if TYPE_CHECKING:
    from ..context import AppContext

HEAD_BYTES = 4096  # a file whose first bytes changed was rewritten, not appended to


@dataclass
class SyncReport:
    files_total: int
    files_parsed: int
    files_gone: int
    seconds: float


def sync(store: Store, config_dir: Path, *, full: bool = False,
         progress: Callable[[int, int], None] | None = None) -> SyncReport:
    """Reads into the archive every transcript that changed since the last sync, or every one with `full`.
    `progress(done, total)` is called after each file that needed reading."""
    started = time.monotonic()
    config_dir = config_dir.resolve()  # files are keyed, and record ids made, by path: one spelling per folder
    found = discover(config_dir)
    index = store.file_index()
    version = parse.PARSER_VERSION
    todo = [(tf, index.get(str(tf.path))) for tf in found]
    todo = [(tf, row) for tf, row in todo if full or _changed(tf, row, version)]
    parsed = 0
    for done, (tf, row) in enumerate(todo, 1):
        try:
            head_hash = _head_hash(tf.path)
            facts = parse.parse_file(tf)
        except OSError:  # removed or unreadable since it was found: the next sync will see
            facts = None
        if facts is not None:
            rewrite = full or (row is not None and (row.inode != tf.inode or tf.size < row.size
                                                    or row.head_hash != head_hash or row.parser_version != version))
            store.write_file(tf, facts, head_hash, rewrite=rewrite)
            parsed += 1
        if progress is not None:
            progress(done, len(todo))
    on_disk = {str(tf.path) for tf in found}
    gone = [path for path, row in index.items() if not row.gone and path not in on_disk]
    store.mark_gone(gone)
    store.set_coverage("transcripts", *_transcript_bounds(store))
    return SyncReport(files_total=len(found), files_parsed=parsed, files_gone=len(gone),
                      seconds=time.monotonic() - started)


def open_synced_store(ctx: AppContext) -> Store:
    """The archive of ctx's Claude Code folder, brought up to date unless --no-sync; --refresh reads every file.
    Bringing it up to date also imports what is new in the prompt history, the stats cache (and the copies of it
    in the imports folder) and the status-line snapshots."""
    store = Store.open(paths.archive_path(ctx.config_dir, ctx.data_dir))
    if not getattr(ctx.args, "no_sync", False):
        try:
            sync(store, ctx.config_dir, full=bool(getattr(ctx.args, "refresh", False)))
            import_history(store, ctx.config_dir)
            import_stats_cache(store, ctx.config_dir, paths.imports_dir(ctx.data_dir))
            import_snapshots(store, paths.statusline_dir(ctx.data_dir))
        except BaseException:
            store.close()
            raise
    return store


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
