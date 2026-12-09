"""The archive: one SQLite database per Claude Code folder. It holds the facts read from transcripts (never their
text), an index of the files that were read, and the rows of ccs stat's other sources. The rows of a transcript
that disappears stay: once Claude Code cleans its transcripts up, the archive is the only copy.

So opening it is careful:
- an archive written by a newer ccs stat is refused (ArchiveTooNew) and left as it is;
- an older one is copied to <db>.bak-v<old> first, then brought up to date by the steps in MIGRATIONS;
- a damaged one, or one whose tables lack columns this version writes (an archive from before a release), is moved
  aside to <db>.corrupt-<epoch>, never deleted, with a warning on stderr, and a new one takes its place, but only by
  a ccs stat that holds the sync lock: without it, another ccs stat may be syncing into the archive;
- a busy one is only waited for: an error that does not show damage never sets an archive aside."""

from __future__ import annotations

import functools
import itertools
import json
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, fields
from operator import attrgetter
from pathlib import Path
from typing import Any, TypeVar

from .. import paths
from . import parse
from .discover import TranscriptFile
from .facts import CostStateFact, EditFact, EventFact, FileFacts, MessageFact, PromptFact, SessionFacts, ToolCallFact

_T = TypeVar("_T")

SCHEMA_VERSION: int = 1
BUSY_TIMEOUT_MS = 5000  # how long a statement waits for another connection's write to end

# MIGRATIONS[n] brings an archive of version n - 1 to version n. Store.open runs the steps an older archive needs in
# one transaction, after copying the archive to <db>.bak-v<old>; a step must not commit. The columns of a released
# version never change: a changed column needs SCHEMA_VERSION + 1 and a step here, or Store.open sets every archive
# aside as one of an unknown layout. LAYOUTS in tests/stat/test_archive_safety.py pins the columns of each version.
MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {}

_DAMAGED = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)  # the SQLite errors that mean the file itself is bad


class ArchiveTooNew(Exception):
    """The archive was written by a newer ccs stat, whose tables this one may not know. It is left as it is."""

    def __init__(self) -> None:
        super().__init__("the archive was written by a newer ccs stat; run: ccs stat update")


class _UnknownLayout(Exception):
    """The archive's tables are not the ones this version writes, such as an archive from before a release."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, kind TEXT, session_id TEXT, agent_id TEXT, agent_type TEXT,
    run_id TEXT, inode INTEGER, size INTEGER, mtime_ns INTEGER, head_hash TEXT, parser_version INTEGER,
    gone INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, project TEXT, cwd TEXT, title TEXT, title_source TEXT, agent_name TEXT,
    first_ts REAL, last_ts REAL, version TEXT, version_ts REAL, branches TEXT, entrypoint TEXT);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY, request_id TEXT, file_id INTEGER, session_id TEXT, agent_id TEXT, agent_kind TEXT,
    agent_type TEXT, run_id TEXT, model TEXT, ts REAL, input INTEGER, output INTEGER, cache_write_5m INTEGER,
    cache_write_1h INTEGER, cache_read INTEGER, thinking INTEGER, web_search INTEGER, web_fetch INTEGER,
    speed TEXT, geo TEXT, effort TEXT, cache_ttl INTEGER, context INTEGER, is_extra INTEGER, stop_reason TEXT);
CREATE TABLE IF NOT EXISTS prompts (
    uuid TEXT PRIMARY KEY, file_id INTEGER, session_id TEXT, ts REAL, source TEXT, permission_mode TEXT,
    has_image INTEGER);
CREATE TABLE IF NOT EXISTS tool_calls (
    id TEXT PRIMARY KEY, file_id INTEGER, session_id TEXT, agent_id TEXT, agent_kind TEXT, ts REAL, tool TEXT,
    mcp_server TEXT, detail TEXT, bash_category TEXT, is_error INTEGER, error_kind TEXT, denial_kind TEXT,
    decision TEXT, decision_source TEXT);
CREATE TABLE IF NOT EXISTS edits (
    id TEXT PRIMARY KEY, file_id INTEGER, session_id TEXT, agent_kind TEXT, ts REAL, tool TEXT, file_path TEXT,
    op TEXT, added INTEGER, removed INTEGER, method TEXT);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, file_id INTEGER, session_id TEXT, agent_kind TEXT, ts REAL, kind TEXT, name TEXT,
    value REAL, detail TEXT);
CREATE TABLE IF NOT EXISTS cost_state (
    session_id TEXT PRIMARY KEY, file_id INTEGER, start_time REAL, total_cost REAL, lines_added INTEGER,
    lines_removed INTEGER, duration_ms REAL, api_duration_ms REAL, unknown_model_cost INTEGER, model_usage TEXT);
CREATE TABLE IF NOT EXISTS limit_snapshots (
    session_id TEXT NOT NULL, ts REAL, model TEXT, five_hour_pct REAL, five_hour_resets REAL, seven_day_pct REAL,
    seven_day_resets REAL, cost_usd REAL, context_pct REAL, PRIMARY KEY (session_id, ts));
CREATE TABLE IF NOT EXISTS history_entries (
    id TEXT PRIMARY KEY, ts REAL, project TEXT, session_id TEXT, kind TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS stats_cache_days (
    day TEXT PRIMARY KEY, messages INTEGER, sessions INTEGER, tool_calls INTEGER, tokens INTEGER,
    tokens_by_model TEXT, tokens_version INTEGER);
CREATE TABLE IF NOT EXISTS coverage (source TEXT PRIMARY KEY, first_ts REAL, last_ts REAL);
CREATE INDEX IF NOT EXISTS messages_ts ON messages (ts);
CREATE INDEX IF NOT EXISTS messages_session ON messages (session_id);
CREATE INDEX IF NOT EXISTS prompts_ts ON prompts (ts);
CREATE INDEX IF NOT EXISTS tool_calls_ts ON tool_calls (ts);
CREATE INDEX IF NOT EXISTS edits_ts ON edits (ts);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
CREATE INDEX IF NOT EXISTS events_kind ON events (kind);
CREATE INDEX IF NOT EXISTS messages_file ON messages (file_id);
CREATE INDEX IF NOT EXISTS prompts_file ON prompts (file_id);
CREATE INDEX IF NOT EXISTS tool_calls_file ON tool_calls (file_id);
CREATE INDEX IF NOT EXISTS edits_file ON edits (file_id);
CREATE INDEX IF NOT EXISTS events_file ON events (file_id);
CREATE INDEX IF NOT EXISTS cost_state_file ON cost_state (file_id);
CREATE INDEX IF NOT EXISTS limit_snapshots_ts ON limit_snapshots (ts);
CREATE INDEX IF NOT EXISTS history_entries_ts ON history_entries (ts);
"""
_TABLES = frozenset({"meta", "files", "sessions", "messages", "prompts", "tool_calls", "edits", "events",
                     "cost_state", "limit_snapshots", "history_entries", "stats_cache_days", "coverage"})
_SESSION_COLUMNS = ("session_id", "project", "cwd", "title", "title_source", "agent_name", "first_ts", "last_ts",
                    "version", "version_ts", "branches", "entrypoint")
_TITLE_RANK = {"custom": 2, "ai": 1}


@dataclass(frozen=True, slots=True)
class FileRow:
    id: int
    inode: int
    size: int
    mtime_ns: int
    head_hash: str
    parser_version: int
    gone: bool


@dataclass(frozen=True, slots=True)
class _FactTable:
    sql: str
    values: Callable[[Any], tuple[Any, ...]]


def _fact_table(table: str, fact: type, key: str | None = None, keep_if: str | None = None) -> _FactTable:
    """How one kind of fact is written: INSERT OR REPLACE, or with `key` an upsert that replaces the row only when
    `keep_if` holds."""
    names = [f.name for f in fields(fact)]
    columns = ["file_id", *names]
    sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})"
    if key is None:
        sql = sql.replace("INSERT", "INSERT OR REPLACE", 1)
    else:
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c != key)
        sql += f" ON CONFLICT({key}) DO UPDATE SET {updates} WHERE {keep_if}"
    return _FactTable(sql, attrgetter(*names))


_MESSAGES = _fact_table("messages", MessageFact, "id", "excluded.output > messages.output")
_PROMPTS = _fact_table("prompts", PromptFact)
_TOOL_CALLS = _fact_table("tool_calls", ToolCallFact)
_EDITS = _fact_table("edits", EditFact)
_EVENTS = _fact_table("events", EventFact)
_COST_STATE = _fact_table("cost_state", CostStateFact, "session_id",
                          "excluded.total_cost > COALESCE(cost_state.total_cost, -1)")
_FILE_TABLES = ("messages", "prompts", "tool_calls", "edits", "events", "cost_state")


class Store:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    @classmethod
    def open(cls, path: Path, *, set_aside_unusable: bool = True) -> Store:
        """The archive at `path`, created with its tables when missing and migrated when older. One written by a
        newer ccs stat raises ArchiveTooNew and is left as it is. One that is damaged or of an unknown layout is set
        aside (see set_aside) and a new one is opened in its place; with `set_aside_unusable` False, which a ccs stat
        that does not hold the sync lock passes, it stays where it is and the error that showed the problem is
        raised: another ccs stat may be syncing into it."""
        paths.private_dir(path.parent)
        if not set_aside_unusable:
            return cls._open(path)
        return retry_if_unusable(path, lambda: cls._open(path))

    @classmethod
    def _open(cls, path: Path) -> Store:
        _create_private(path)
        conn = sqlite3.connect(path, isolation_level=None)  # autocommit; transaction() groups writes
        try:
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            version = _version(conn)  # before anything is written: a newer archive stays untouched
            if version is not None and version > SCHEMA_VERSION:
                raise ArchiveTooNew
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            if version is not None and version < SCHEMA_VERSION:
                _migrate(conn, path)
            missing = _missing_columns(conn)
            if missing:
                raise _UnknownLayout(f"no column {', '.join(missing)}")
            conn.executescript(f"BEGIN; {_SCHEMA} COMMIT;")
            store = cls(conn)
            if version is None:
                store.meta_set("schema_version", str(SCHEMA_VERSION))
        except BaseException:
            conn.close()
            raise
        return store

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Writes inside land together or not at all. A transaction inside another one joins it."""
        if self.conn.in_transaction:
            yield
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    @contextmanager
    def savepoint(self) -> Iterator[None]:
        """Writes inside land together or not at all: an error inside undoes the writes made since the savepoint and
        is raised as it is, while a transaction around them goes on."""
        self.conn.execute("SAVEPOINT part")
        try:
            yield
        except BaseException:
            with suppress(sqlite3.Error):  # an archive that fails here too is the caller's to handle, by the error
                self.conn.execute("ROLLBACK TO part")
                self.conn.execute("RELEASE part")
            raise
        self.conn.execute("RELEASE part")

    def file_index(self) -> dict[str, FileRow]:
        rows = self.conn.execute("SELECT path, id, inode, size, mtime_ns, head_hash, parser_version, gone FROM files")
        return {path: FileRow(file_id, inode, size, mtime_ns, head_hash, version, bool(gone))
                for path, file_id, inode, size, mtime_ns, head_hash, version, gone in rows}

    def write_file(self, tf: TranscriptFile, facts: FileFacts, head_hash: str, *, rewrite: bool) -> int:
        """Stores one parsed file and returns its id. With `rewrite` the facts the file gave before are dropped
        first: the file was replaced, not appended to."""
        with self.transaction():
            file_id = self._file_id(tf, head_hash)
            if rewrite:
                for table in _FILE_TABLES:
                    self.conn.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))
            for kind, items in ((_MESSAGES, facts.messages), (_PROMPTS, facts.prompts),
                                (_TOOL_CALLS, facts.tool_calls), (_EDITS, facts.edits), (_EVENTS, facts.events),
                                (_COST_STATE, facts.cost_states.values())):
                self.conn.executemany(kind.sql, [(file_id, *kind.values(item)) for item in items])
            for session in facts.sessions.values():
                self._merge_session(session, main=tf.kind == "main" and session.session_id == tf.session_id)
        return file_id

    def mark_gone(self, paths: Iterable[str]) -> None:
        """Flags files that are no longer on disk. Their rows stay."""
        with self.transaction():
            self.conn.executemany("UPDATE files SET gone = 1 WHERE path = ?", [(str(path),) for path in paths])

    def upsert_rows(self, table: str, rows: Iterable[Mapping[str, Any]]) -> int:
        """INSERT OR REPLACE each row, a mapping of column to value. Returns how many rows were written."""
        allowed = self._columns(table)
        written = 0
        with self.transaction():
            for columns, group in itertools.groupby(rows, key=tuple):
                unknown = set(columns) - allowed
                if unknown:
                    raise ValueError(f"no column {', '.join(sorted(unknown))} in {table}")
                batch = [tuple(row[c] for c in columns) for row in group]
                self.conn.executemany(f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) "
                                      f"VALUES ({', '.join('?' * len(columns))})", batch)
                written += len(batch)
        return written

    def meta_get(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]

    def meta_set(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def set_coverage(self, source: str, first_ts: float | None, last_ts: float | None) -> None:
        self.conn.execute("INSERT OR REPLACE INTO coverage (source, first_ts, last_ts) VALUES (?, ?, ?)",
                          (source, first_ts, last_ts))

    def coverage(self) -> dict[str, tuple[float | None, float | None]]:
        rows = self.conn.execute("SELECT source, first_ts, last_ts FROM coverage")
        return {source: (first_ts, last_ts) for source, first_ts, last_ts in rows}

    def _file_id(self, tf: TranscriptFile, head_hash: str) -> int:
        path = str(tf.path)
        values = (tf.kind, tf.session_id, tf.agent_id, tf.agent_type, tf.run_id, tf.inode, tf.size, tf.mtime_ns,
                  head_hash, parse.PARSER_VERSION)
        row = self.conn.execute("SELECT id FROM files WHERE path = ?", (path,)).fetchone()
        if row is not None:
            self.conn.execute("UPDATE files SET kind = ?, session_id = ?, agent_id = ?, agent_type = ?, run_id = ?, "
                              "inode = ?, size = ?, mtime_ns = ?, head_hash = ?, parser_version = ?, gone = 0 "
                              "WHERE id = ?", (*values, row[0]))
            return row[0]
        cursor = self.conn.execute("INSERT INTO files (kind, session_id, agent_id, agent_type, run_id, inode, size, "
                                   "mtime_ns, head_hash, parser_version, gone, path) "
                                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)", (*values, path))
        return int(cursor.lastrowid or 0)

    def _merge_session(self, new: SessionFacts, *, main: bool) -> None:
        columns = ", ".join(_SESSION_COLUMNS)
        marks = ", ".join("?" * len(_SESSION_COLUMNS))
        old = self.conn.execute(f"SELECT {columns} FROM sessions WHERE session_id = ?", (new.session_id,)).fetchone()
        self.conn.execute(f"INSERT OR REPLACE INTO sessions ({columns}) VALUES ({marks})", _merged(old, new, main=main))

    def _columns(self, table: str) -> set[str]:
        if table not in _TABLES:
            raise ValueError(f"no table {table!r} in the archive")
        return {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}


def retry_if_unusable(path: Path, attempt: Callable[[], _T]) -> _T:
    """attempt(), which opens the archive at `path` or works in it. When it fails with an error that shows the
    archive is unusable (see unusable), the archive is set aside (see set_aside) and attempt() runs once more, on a
    new archive. Any other error, and any error of the second attempt, is raised as it is. attempt() closes what it
    opened before it fails, so the archive can be moved."""
    try:
        return attempt()
    except (sqlite3.DatabaseError, _UnknownLayout) as exc:
        problem = unusable(exc)
        if problem is None:
            raise
    set_aside(path, problem)
    return attempt()


def unusable(exc: BaseException) -> str | None:
    """What makes the archive unusable as it is, judging by the error that showed it, worded to follow 'the archive':
    damage SQLite found, or an unknown layout. None for any other error, such as a busy or a full database."""
    if isinstance(exc, _UnknownLayout):
        return f"has an unknown layout ({exc})"
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(exc, sqlite3.DatabaseError) and code is not None and (code & 0xFF) in _DAMAGED:  # primary code
        return f"is damaged ({exc})"
    return None


def set_aside(path: Path, problem: str) -> Path:
    """Moves the unusable archive at `path`, with its -wal, -shm and -journal files, to <db>.corrupt-<epoch>, so
    nothing in it is lost, and says so on stderr; `problem` comes from unusable(). The connections to it must be
    closed. Returns where it went: the next open starts a new archive at `path`."""
    stamp = int(time.time())
    aside = path.with_name(f"{path.name}.corrupt-{stamp}")
    n = 1
    while aside.exists():  # never replace an archive set aside before
        n += 1
        aside = path.with_name(f"{path.name}.corrupt-{stamp}-{n}")
    for suffix in ("", "-wal", "-shm", "-journal"):  # a new archive must not pick up the old one's log
        try:
            os.replace(f"{path}{suffix}", f"{aside}{suffix}")
        except FileNotFoundError:
            pass
    print(f"ccs stat: the archive {problem}; moved it to {aside} and started a new one", file=sys.stderr)
    return aside


def _version(conn: sqlite3.Connection) -> int | None:
    """The schema version the archive was written with; None for a new archive."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone() is None:
        return None
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if row is None:
        return None
    try:
        version = int(row[0])
    except (TypeError, ValueError):
        version = 0
    if version < 1:
        raise _UnknownLayout(f"schema version {row[0]!r}")
    return version


def _migrate(conn: sqlite3.Connection, path: Path) -> None:
    """Brings the archive at `path` to SCHEMA_VERSION in one transaction, after a copy of it to <db>.bak-v<old>.
    The version is read again once the write lock is held, as another ccs stat may have migrated it meanwhile."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        old = _version(conn)
        if old is not None and old > SCHEMA_VERSION:
            raise ArchiveTooNew
        if old is not None and old < SCHEMA_VERSION:
            _backup(path, path.with_name(f"{path.name}.bak-v{old}"))
            for version in range(old + 1, SCHEMA_VERSION + 1):
                MIGRATIONS[version](conn)
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                         (str(SCHEMA_VERSION),))
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _backup(path: Path, target: Path) -> None:
    """A copy of the whole archive at `target`, in place of an older copy there. It reads through a connection of
    its own: SQLite cannot copy through one that is in a write transaction, and a reader sees the archive as it
    was before that transaction."""
    partial = target.with_name(f"{target.name}.partial")
    partial.unlink(missing_ok=True)
    _create_private(partial)
    source, copy = sqlite3.connect(path), sqlite3.connect(partial)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    os.replace(partial, target)


def _create_private(path: Path) -> None:
    """An empty file at `path` for the person alone (paths.PRIVATE_FILE), unless one is there: SQLite takes an empty
    file for a new database and gives its -wal and -shm files the database's mode."""
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, paths.PRIVATE_FILE))
    except FileExistsError:
        pass


def _missing_columns(conn: sqlite3.Connection) -> list[str]:
    """`table.column` for each column this version writes that a table of the archive lacks. A table that is not
    there yet is not missing anything: the schema creates it whole."""
    missing = []
    for table, expected in _expected_columns().items():
        present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if present:
            missing += [f"{table}.{column}" for column in expected if column not in present]
    return missing


@functools.cache
def _expected_columns() -> dict[str, tuple[str, ...]]:
    """The columns of each table as the schema creates them."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(_SCHEMA)
        return {table: tuple(row[1] for row in conn.execute(f"PRAGMA table_info({table})"))
                for table in sorted(_TABLES)}
    finally:
        conn.close()


def _merged(old: Sequence[Any] | None, new: SessionFacts, *, main: bool) -> tuple[Any, ...]:
    """A session's row after one more file: the cwd of the session's own main file first, the widest bounds, a
    custom title over an AI one and otherwise the fresher, the version whose own record is the newest, every
    branch."""
    if old is None:
        old = (new.session_id, None, None, None, None, None, None, None, None, None, "[]", None)
    _, _, cwd, title, title_source, agent_name, first_ts, last_ts, version, version_ts, branches, entrypoint = old
    if new.cwd and (main or not cwd):
        cwd = new.cwd
    if new.entrypoint and (main or not entrypoint):
        entrypoint = new.entrypoint
    if new.title and _TITLE_RANK.get(new.title_source or "", 0) >= _TITLE_RANK.get(title_source or "", 0):
        title, title_source = new.title, new.title_source
    # The version whose own record is newer wins; one without a time loses to one with a time; on a tie the later
    # file wins.
    if new.version and (version_ts is None or (new.version_ts is not None and new.version_ts >= version_ts)):
        version, version_ts = new.version, new.version_ts
    merged_branches = json.dumps(sorted(set(json.loads(branches or "[]")) | new.branches))
    return (new.session_id, cwd, cwd, title, title_source, new.agent_name or agent_name,
            _either(min, first_ts, new.first_ts), _either(max, last_ts, new.last_ts), version, version_ts,
            merged_branches, entrypoint)


def _either(pick: Callable[[float, float], float], a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return pick(a, b)
