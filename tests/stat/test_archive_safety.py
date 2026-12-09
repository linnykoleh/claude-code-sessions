"""Once Claude Code cleans its transcripts up the archive is the only copy, so ccs stat is careful with it: an archive
from a newer ccs stat is refused and left as it is, a migration copies the archive first, the columns of each schema
version are pinned so that changing them takes a new version and a migration, a damaged archive or one from before a
release is moved aside (never deleted) and built anew, but only by a ccs stat that holds the sync lock, a busy archive
is never taken for a damaged one, and --refresh never drops the rows of vanished transcripts."""

from __future__ import annotations

import argparse
import fcntl
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ccs.stat import cli
from ccs.stat.context import AppContext
from ccs.stat.ingest import store as store_module
from ccs.stat.ingest import sync as sync_module
from ccs.stat.ingest.store import SCHEMA_VERSION, ArchiveTooNew, Store
from ccs.stat.ingest.sync import open_synced_store, sync
from ccs.stat.paths import archive_path

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
NEWER = "the archive was written by a newer ccs stat; run: ccs stat update"


def context(**flags) -> AppContext:
    return AppContext.from_args(argparse.Namespace(**{"no_sync": False, "refresh": False, **flags}))


def the_archive() -> Path:
    """The archive of the test's Claude Code folder, where the commands keep it."""
    ctx = context()
    return archive_path(ctx.config_dir, ctx.data_dir)


def count(store: Store, table: str) -> int:
    return store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def copies_set_aside(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.name}.corrupt-*"))


def synced_archive(fake_claude, path: Path) -> Path:
    """An archive of the current schema at `path` that holds one session: a prompt and a response."""
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    store = Store.open(path)
    try:
        sync(store, fake_claude.root)
    finally:
        store.close()
    return path


def test_newer_archive_is_refused_with_clear_message(fake_claude, capsys):
    fake_claude.session().assistant(T, output=5)
    path = the_archive()
    store = Store.open(path)
    store.meta_set("schema_version", str(SCHEMA_VERSION + 1))
    store.close()

    with pytest.raises(ArchiveTooNew) as refused:
        Store.open(path)
    assert str(refused.value) == NEWER
    assert cli.main(["sync"]) == 1
    assert capsys.readouterr().err == f"ccs stat: {NEWER}\n"

    conn = sqlite3.connect(path)
    try:  # left as it was: not synced into, not migrated, not set aside
        assert conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone() == (
            str(SCHEMA_VERSION + 1),)
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone() == (0,)
    finally:
        conn.close()
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name, f"{path.name}.lock"]


def test_migration_makes_a_backup_first(fake_claude, tmp_path, monkeypatch):
    path = synced_archive(fake_claude, tmp_path / "archive.db")
    backup = tmp_path / "archive.db.bak-v1"
    seen = []

    def add_a_column(conn: sqlite3.Connection) -> None:
        copy = sqlite3.connect(backup)  # the copy is there before the step changes anything
        try:
            seen.append((copy.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                         copy.execute("SELECT COUNT(*) FROM messages").fetchone()[0]))
        finally:
            copy.close()
        conn.execute("ALTER TABLE messages ADD COLUMN note TEXT")

    monkeypatch.setattr(store_module, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(store_module, "MIGRATIONS", {2: add_a_column})
    store = Store.open(path)
    try:
        assert seen == [("1", 1)]
        assert store.meta_get("schema_version") == "2"
        assert count(store, "messages") == 1  # the rows stay
        assert "note" in columns(store.conn, "messages")
    finally:
        store.close()

    backup.unlink()
    Store.open(path).close()  # already migrated: no second step, no second copy
    assert seen == [("1", 1)] and not backup.exists()


def test_a_failed_migration_leaves_the_archive_as_it_was(fake_claude, tmp_path, monkeypatch):
    path = synced_archive(fake_claude, tmp_path / "archive.db")

    def broken(conn: sqlite3.Connection) -> None:
        conn.execute("ALTER TABLE messages ADD COLUMN note TEXT")
        raise RuntimeError("the step failed")

    monkeypatch.setattr(store_module, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(store_module, "MIGRATIONS", {2: broken})
    with pytest.raises(RuntimeError, match="the step failed"):
        Store.open(path)

    monkeypatch.setattr(store_module, "SCHEMA_VERSION", 1)
    monkeypatch.setattr(store_module, "MIGRATIONS", {})
    store = Store.open(path)
    try:
        assert store.meta_get("schema_version") == "1"
        assert count(store, "messages") == 1
        assert "note" not in columns(store.conn, "messages")
    finally:
        store.close()
    assert (tmp_path / "archive.db.bak-v1").exists()


def test_every_schema_version_after_the_first_has_a_migration():
    assert sorted(store_module.MIGRATIONS) == list(range(2, SCHEMA_VERSION + 1))


# The columns of each table, pinned for each schema version. Store.open sets aside, as one of an unknown layout, an
# archive whose tables lack a column of SCHEMA_VERSION, so a column changed in the schema without a new version would
# move every user's archive aside. Before the first release, edit LAYOUTS[1] along with the schema. After it, never
# edit a released layout: add a new version here, raise SCHEMA_VERSION and add its step to MIGRATIONS. The tables
# are in alphabetical order, as _expected_columns lists them, so that a failing diff shows only what changed.
LAYOUTS: dict[int, dict[str, tuple[str, ...]]] = {
    1: {
        "cost_state": ("session_id", "file_id", "start_time", "total_cost", "lines_added", "lines_removed",
                       "duration_ms", "api_duration_ms", "unknown_model_cost", "model_usage"),
        "coverage": ("source", "first_ts", "last_ts"),
        "edits": ("id", "file_id", "session_id", "agent_kind", "ts", "tool", "file_path", "op", "added", "removed",
                  "method"),
        "events": ("id", "file_id", "session_id", "agent_kind", "ts", "kind", "name", "value", "detail"),
        "files": ("id", "path", "kind", "session_id", "agent_id", "agent_type", "run_id", "inode", "size", "mtime_ns",
                  "head_hash", "parser_version", "gone"),
        "history_entries": ("id", "ts", "project", "session_id", "kind", "name"),
        "limit_snapshots": ("session_id", "ts", "model", "five_hour_pct", "five_hour_resets", "seven_day_pct",
                            "seven_day_resets", "cost_usd", "context_pct"),
        "messages": ("id", "request_id", "file_id", "session_id", "agent_id", "agent_kind", "agent_type", "run_id",
                     "model", "ts", "input", "output", "cache_write_5m", "cache_write_1h", "cache_read", "thinking",
                     "web_search", "web_fetch", "speed", "geo", "effort", "cache_ttl", "context", "is_extra",
                     "stop_reason"),
        "meta": ("key", "value"),
        "prompts": ("uuid", "file_id", "session_id", "ts", "source", "permission_mode", "has_image"),
        "sessions": ("session_id", "project", "cwd", "title", "title_source", "agent_name", "first_ts", "last_ts",
                     "version", "version_ts", "branches", "entrypoint"),
        "stats_cache_days": ("day", "messages", "sessions", "tool_calls", "tokens", "tokens_by_model",
                             "tokens_version"),
        "tool_calls": ("id", "file_id", "session_id", "agent_id", "agent_kind", "ts", "tool", "mcp_server", "detail",
                       "bash_category", "is_error", "error_kind", "denial_kind", "decision", "decision_source"),
    },
}


def test_the_tables_have_the_columns_pinned_for_this_schema_version():
    assert store_module._expected_columns() == LAYOUTS[SCHEMA_VERSION]


def test_corrupt_archive_is_set_aside_and_rebuilt(fake_claude, capsys):
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    path = the_archive()
    path.parent.mkdir(parents=True)
    junk = b"not an archive, " * 512
    path.write_bytes(junk)

    store = open_synced_store(context())
    try:
        assert (count(store, "messages"), count(store, "prompts")) == (1, 1)
    finally:
        store.close()

    [aside] = copies_set_aside(path)
    assert aside.read_bytes() == junk
    assert capsys.readouterr().err == (f"ccs stat: the archive is damaged (file is not a database); moved it to "
                                       f"{aside} and started a new one\n")


def test_an_archive_is_set_aside_with_its_log_and_never_over_another(tmp_path, monkeypatch, capsys):
    path = tmp_path / "archive.db"
    monkeypatch.setattr(store_module.time, "time", lambda: 1_800_000_000.5)
    for n in (1, 2):
        for suffix, content in (("", b"db"), ("-wal", b"log"), ("-shm", b"index"), ("-journal", b"journal")):
            Path(f"{path}{suffix}").write_bytes(content * n)
        store_module.set_aside(path, "is damaged (test)")

    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        f"archive.db.corrupt-1800000000{n}{suffix}" for n in ("", "-2") for suffix in ("", "-wal", "-shm", "-journal"))
    assert Path(f"{path}.corrupt-1800000000-wal").read_bytes() == b"log"  # the first one is still there
    assert Path(f"{path}.corrupt-1800000000-2-wal").read_bytes() == b"loglog"
    assert capsys.readouterr().err.count("ccs stat: the archive is damaged (test); moved it to ") == 2


def damage_every_table_but_meta(path: Path) -> None:
    """Overwrites the root page of every table and index of a closed archive but meta's with junk: the archive
    still opens, but no other table can be read."""
    conn = sqlite3.connect(path)
    try:
        size = conn.execute("PRAGMA page_size").fetchone()[0]
        roots = [root for (root,) in conn.execute("SELECT rootpage FROM sqlite_master "
                                                  "WHERE tbl_name != 'meta' AND rootpage > 0")]
    finally:
        conn.close()
    with path.open("r+b") as f:
        for root in roots:
            f.seek((root - 1) * size)
            f.write(b"\xff" * size)


def test_damage_found_while_syncing_also_sets_the_archive_aside(fake_claude, capsys):
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    path = the_archive()
    open_synced_store(context()).close()
    damage_every_table_but_meta(path)
    Store.open(path).close()  # the damage does not show when the archive is opened
    assert copies_set_aside(path) == []

    store = open_synced_store(context())
    try:
        assert (count(store, "messages"), count(store, "prompts")) == (1, 1)
    finally:
        store.close()

    assert len(copies_set_aside(path)) == 1
    assert "the archive is damaged (database disk image is malformed)" in capsys.readouterr().err


@pytest.mark.parametrize(("spoil", "reason"), [
    ("ALTER TABLE sessions DROP COLUMN version_ts", "no column sessions.version_ts"),  # before version_ts came
    ("UPDATE meta SET value = 'one' WHERE key = 'schema_version'", "schema version 'one'"),
])
def test_an_archive_of_an_unknown_layout_is_set_aside_and_rebuilt(fake_claude, capsys, spoil, reason):
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    path = the_archive()
    Store.open(path).close()
    conn = sqlite3.connect(path)
    conn.execute(spoil)
    conn.commit()
    conn.close()

    store = open_synced_store(context())
    try:
        assert count(store, "messages") == 1
        assert "version_ts" in columns(store.conn, "sessions")
        assert store.meta_get("schema_version") == str(SCHEMA_VERSION)
    finally:
        store.close()

    assert len(copies_set_aside(path)) == 1
    assert f"ccs stat: the archive has an unknown layout ({reason}); moved it to " in capsys.readouterr().err


def count_tables(path: Path) -> int:
    """How many tables and indexes the archive at `path` has, read through a connection that is closed either way."""
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
    finally:
        conn.close()


def test_an_unusable_archive_is_set_aside_once_and_the_work_tried_again_on_a_new_one(tmp_path, capsys):
    path = tmp_path / "archive.db"
    junk = b"not an archive, " * 512
    path.write_bytes(junk)

    assert store_module.retry_if_unusable(path, lambda: count_tables(path)) == 0  # a new, empty archive

    [aside] = copies_set_aside(path)
    assert aside.read_bytes() == junk
    assert capsys.readouterr().err.startswith("ccs stat: the archive is damaged (file is not a database); moved it to ")

    attempts = []

    def damaged_every_time() -> int:
        attempts.append(1)
        path.write_bytes(junk)
        return count_tables(path)

    with pytest.raises(sqlite3.DatabaseError, match="file is not a database"):  # the second error is raised
        store_module.retry_if_unusable(path, damaged_every_time)
    assert len(attempts) == 2 and len(copies_set_aside(path)) == 2

    def busy() -> int:
        attempts.append(1)
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError, match="locked"):  # not a sign of damage: raised at once
        store_module.retry_if_unusable(path, busy)
    assert len(attempts) == 3 and len(copies_set_aside(path)) == 2


@pytest.mark.parametrize("unlocked", ["--no-sync", "another ccs stat holds the lock"])
def test_an_archive_is_never_set_aside_without_the_sync_lock(fake_claude, monkeypatch, unlocked):
    fake_claude.session().assistant(T, output=5)
    path = the_archive()
    path.parent.mkdir(parents=True)
    junk = b"not an archive, " * 512
    path.write_bytes(junk)
    monkeypatch.setattr(sync_module, "LOCK_WAIT", 0.1)
    held = os.open(f"{path}.lock", os.O_RDWR | os.O_CREAT)
    try:
        if unlocked != "--no-sync":
            fcntl.flock(held, fcntl.LOCK_EX)  # it may be syncing into this very archive
        with pytest.raises(sqlite3.DatabaseError, match="file is not a database"):
            open_synced_store(context(no_sync=unlocked == "--no-sync"))
    finally:
        os.close(held)
    assert copies_set_aside(path) == [] and path.read_bytes() == junk

    store = open_synced_store(context())  # a sync holds the lock: it sets the archive aside
    try:
        assert count(store, "messages") == 1
    finally:
        store.close()
    assert len(copies_set_aside(path)) == 1


def test_a_busy_archive_is_not_taken_for_a_damaged_one(fake_claude, monkeypatch):
    path = synced_archive(fake_claude, the_archive())
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("PRAGMA journal_mode = DELETE")  # without a WAL, a writer locks readers out
    holder.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr(store_module, "BUSY_TIMEOUT_MS", 50)
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            Store.open(path)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert copies_set_aside(path) == []
    store = Store.open(path)
    try:
        assert count(store, "messages") == 1
    finally:
        store.close()


def indexed(conn: sqlite3.Connection, table: str) -> set[tuple[str, ...]]:
    """The columns of each index on `table`."""
    found = set()
    for row in conn.execute(f"PRAGMA index_list({table})").fetchall():
        found.add(tuple(info[2] for info in conn.execute(f"PRAGMA index_info({row[1]})")))
    return found


def test_snapshot_and_history_times_are_indexed_in_new_and_existing_archives(tmp_path):
    path = tmp_path / "archive.db"
    store = Store.open(path)
    try:
        assert ("ts",) in indexed(store.conn, "limit_snapshots")
        assert ("ts",) in indexed(store.conn, "history_entries")
        for (name,) in store.conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL "
                                          "AND tbl_name IN ('limit_snapshots', 'history_entries')").fetchall():
            store.conn.execute(f"DROP INDEX {name}")  # an archive from before these indexes
    finally:
        store.close()

    store = Store.open(path)
    try:
        assert ("ts",) in indexed(store.conn, "limit_snapshots")
        assert ("ts",) in indexed(store.conn, "history_entries")
    finally:
        store.close()


def test_refresh_keeps_rows_of_vanished_files(fake_claude):
    kept = fake_claude.session("/work/alpha")
    kept.prompt(T)
    kept.assistant(T, output=5)
    kept.subagent().assistant(T, output=2)
    vanished = fake_claude.session("/work/beta")
    vanished.prompt(T)
    vanished.assistant(T, output=11)
    vanished.cost_state(1.5)
    assert cli.main(["sync"]) == 0

    vanished.path.unlink()
    store = Store.open(the_archive())
    store.conn.execute("DELETE FROM messages WHERE session_id = ?", (kept.session_id,))  # a re-read brings them back
    store.close()
    assert cli.main(["sync", "--refresh"]) == 0

    store = Store.open(the_archive())
    try:
        assert store.conn.execute("SELECT session_id, SUM(output) FROM messages GROUP BY session_id "
                                  "ORDER BY 2").fetchall() == [(kept.session_id, 7), (vanished.session_id, 11)]
        assert (count(store, "prompts"), count(store, "sessions"), count(store, "cost_state")) == (2, 2, 1)
        index = store.file_index()
        assert len(index) == 3
        assert index[str(vanished.path)].gone and not index[str(kept.path)].gone
    finally:
        store.close()
