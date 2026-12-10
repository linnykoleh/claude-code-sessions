"""Reads what was appended to a JSONL file since the last import, for the files that are only appended to (Claude
Code's prompt history, and the status-line snapshots that `ccs stat record` wrote until it was removed).

The archive remembers where the last import stopped in three `meta` keys named after a prefix the caller picks:
`<prefix>_inode`, `<prefix>_offset` and `<prefix>_head`. The import resumes at the offset only when the file still
is the one it stopped in: the same inode, at least as long as the offset, and with the same first bytes. A file
that was replaced, made shorter or rewritten in place (even when it grew past the offset) is read from its start;
the importers' ids and upserts make that harmless."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .reader import iter_records
from .store import Store

HEAD_BYTES = 4096  # as in sync.py; the bytes before the offset are all that is compared, up to this many


@dataclass(frozen=True)
class Appended:
    """The records a file gained, and the position to resume from once the importer has stored them."""

    prefix: str
    records: list[dict]
    inode: int
    offset: int
    head: str

    def remember(self, store: Store) -> None:
        """Saves the position; call it in the transaction that stores `records`."""
        store.meta_set(f"{self.prefix}_inode", str(self.inode))
        store.meta_set(f"{self.prefix}_offset", str(self.offset))
        store.meta_set(f"{self.prefix}_head", self.head)


def read_appended(store: Store, path: Path, prefix: str) -> Appended | None:
    """The records written to `path` after the position saved under `prefix`, from its start when that position no
    longer fits the file. None when the file cannot be read (missing, or removed since it was listed)."""
    try:
        stat = path.stat()
        start = _resume_offset(store, path, prefix, stat.st_ino, stat.st_size)
        found = list(iter_records(path, start))  # (the offset after the line, the record)
        offset = found[-1][0] if found else start
        return Appended(prefix, [record for _, record in found], stat.st_ino, offset, _head(path, offset))
    except OSError:
        return None


def _resume_offset(store: Store, path: Path, prefix: str, inode: int, size: int) -> int:
    try:
        offset = int(store.meta_get(f"{prefix}_offset") or "")
    except ValueError:
        return 0
    same_file = store.meta_get(f"{prefix}_inode") == str(inode) and 0 <= offset <= size
    return offset if same_file and store.meta_get(f"{prefix}_head") == _head(path, offset) else 0


def _head(path: Path, offset: int) -> str:
    """A hash of the first bytes of the file that were read: up to HEAD_BYTES, and never more than `offset`, so that
    lines appended later do not change it."""
    with open(path, "rb") as f:
        return hashlib.sha1(f.read(min(offset, HEAD_BYTES))).hexdigest()
