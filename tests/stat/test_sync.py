"""Bringing the archive up to date: only changed files are read again, the unfinished last line of a live file is
read once it is complete, vanished files keep their rows, rewritten or replaced files replace theirs, a
symlinked spelling of the Claude Code folder is the same folder, and opening the archive also imports the prompt
history, the stats cache and the status-line snapshots."""

from __future__ import annotations

import argparse
import os
import stat
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from builders import stats_cache_object
from ccs.stat import paths
from ccs.stat.context import AppContext
from ccs.stat.ingest import discover, parse
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import HEAD_BYTES, open_synced_store, sync
from ccs.stat.paths import archive_path
from ccs.stat.record import snapshot_from_statusline, write_snapshot

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def count(store, table):
    return store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_sync_reparses_only_changed_files(fake_claude, store):
    alpha = fake_claude.session("/work/alpha")
    alpha.prompt(T)
    alpha.assistant(T, output=5)
    beta = fake_claude.session("/work/beta")
    beta.prompt(T)
    beta.assistant(T, output=7)

    first = sync(store, fake_claude.root)
    assert (first.files_total, first.files_parsed, first.files_gone) == (2, 2, 0)
    assert (count(store, "messages"), count(store, "prompts"), count(store, "sessions")) == (2, 2, 2)

    beta.assistant(T + MIN, output=9)
    calls = []
    second = sync(store, fake_claude.root, progress=lambda done, total: calls.append((done, total)))
    assert (second.files_total, second.files_parsed, second.files_gone) == (2, 1, 0)
    assert calls == [(1, 1)]
    assert count(store, "messages") == 3
    assert second.seconds >= 0

    assert sync(store, fake_claude.root).files_parsed == 0


def test_partial_last_line_is_read_on_the_next_sync_once(fake_claude, store):
    s = fake_claude.session()
    s.assistant(T, output=5, message_id="msg_done")
    s.assistant(T + MIN, output=7, message_id="msg_live")
    done, live = s.path.read_bytes().splitlines(keepends=True)
    half = len(live) // 2
    s.path.write_bytes(done + live[:half])  # Claude Code is still writing the second response

    sync(store, fake_claude.root)
    assert store.conn.execute("SELECT id, output FROM messages").fetchall() == [("msg_done", 5)]

    s.raw_text(live[half:].decode())
    assert sync(store, fake_claude.root).files_parsed == 1
    assert sync(store, fake_claude.root).files_parsed == 0
    assert store.conn.execute("SELECT id, output FROM messages ORDER BY ts").fetchall() == [("msg_done", 5),
                                                                                             ("msg_live", 7)]


def test_partial_last_line_of_a_file_over_4_kib_is_read_on_the_next_sync_once(fake_claude, store, monkeypatch):
    rewrites = []
    write_file = Store.write_file

    def spy(self, tf, facts, head_hash, *, rewrite):
        rewrites.append(rewrite)
        return write_file(self, tf, facts, head_hash, rewrite=rewrite)

    monkeypatch.setattr(Store, "write_file", spy)
    s = fake_claude.session()
    s.prompt(T, "x" * HEAD_BYTES)  # the file's first 4 KiB never change, so it is appended to, not rewritten
    s.assistant(T, output=5, message_id="msg_done")
    s.assistant(T + MIN, output=7, message_id="msg_live")
    *written, live = s.path.read_bytes().splitlines(keepends=True)
    half = len(live) // 2
    s.path.write_bytes(b"".join(written) + live[:half])

    sync(store, fake_claude.root)
    assert store.conn.execute("SELECT id, output FROM messages").fetchall() == [("msg_done", 5)]

    s.raw_text(live[half:].decode())
    assert sync(store, fake_claude.root).files_parsed == 1
    assert sync(store, fake_claude.root).files_parsed == 0
    assert rewrites == [False, False]
    assert store.conn.execute("SELECT id, output FROM messages ORDER BY ts").fetchall() == [("msg_done", 5),
                                                                                             ("msg_live", 7)]
    assert (count(store, "prompts"), count(store, "sessions")) == (1, 1)


def test_deleted_transcript_keeps_its_rows_and_is_marked_gone(fake_claude, store):
    kept = fake_claude.session("/work/alpha")
    kept.prompt(T)
    kept.assistant(T, output=5)
    deleted = fake_claude.session("/work/beta")
    deleted.prompt(T)
    deleted.assistant(T, output=7)
    sync(store, fake_claude.root)

    deleted.path.unlink()
    report = sync(store, fake_claude.root)

    assert (report.files_total, report.files_parsed, report.files_gone) == (1, 0, 1)
    index = store.file_index()
    assert (index[str(deleted.path)].gone, index[str(kept.path)].gone) == (True, False)
    assert (count(store, "messages"), count(store, "prompts"), count(store, "sessions")) == (2, 2, 2)
    assert sync(store, fake_claude.root).files_gone == 0
    sync(store, fake_claude.root, full=True)
    assert (count(store, "messages"), count(store, "prompts"), count(store, "sessions")) == (2, 2, 2)


def test_rewritten_file_replaces_its_rows(fake_claude, store):
    s = fake_claude.session()
    s.prompt(T, "first")
    s.assistant(T, output=5, message_id="msg_old")
    s.api_error(T)
    sync(store, fake_claude.root)

    s.path.write_text("")
    second = s.prompt(T + MIN, "second")
    s.assistant(T + MIN, output=8, message_id="msg_new")
    report = sync(store, fake_claude.root)

    assert report.files_parsed == 1
    assert store.conn.execute("SELECT id FROM messages").fetchall() == [("msg_new",)]
    assert store.conn.execute("SELECT uuid FROM prompts").fetchall() == [(second["uuid"],)]
    assert count(store, "events") == 0


def test_replaced_file_with_a_new_inode_replaces_its_rows(fake_claude, store, tmp_path):
    s = fake_claude.session()
    s.prompt(T, "x" * HEAD_BYTES)  # the replacement starts with the same 4 KiB
    s.assistant(T, output=5, message_id="msg_old")
    sync(store, fake_claude.root)
    first_line = s.path.read_bytes().splitlines(keepends=True)[0]
    old = s.path.stat()
    s.path.rename(tmp_path / "old.jsonl")  # kept, so the new file cannot reuse its inode

    s.raw_text(first_line.decode())  # a new file in its place, longer than the old one
    s.assistant(T + MIN, output=7, message_id="msg_new")
    s.assistant(T + 2 * MIN, output=8, message_id="msg_newer")
    new = s.path.stat()
    assert new.st_ino != old.st_ino and new.st_size > old.st_size  # only the inode tells it was replaced

    report = sync(store, fake_claude.root)

    assert report.files_parsed == 1
    assert store.conn.execute("SELECT id FROM messages ORDER BY ts").fetchall() == [("msg_new",), ("msg_newer",)]
    assert count(store, "prompts") == 1
    assert sync(store, fake_claude.root).files_parsed == 0


def test_parser_version_bump_reparses_everything(fake_claude, store, monkeypatch):
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    agent = s.subagent()
    agent.assistant(T, output=3)
    assert sync(store, fake_claude.root).files_parsed == 2
    assert sync(store, fake_claude.root).files_parsed == 0

    monkeypatch.setattr(parse, "PARSER_VERSION", parse.PARSER_VERSION + 1)

    assert sync(store, fake_claude.root).files_parsed == 2
    assert {row.parser_version for row in store.file_index().values()} == {parse.PARSER_VERSION}
    assert count(store, "messages") == 2
    assert sync(store, fake_claude.root).files_parsed == 0


def test_symlinked_agent_files_are_not_double_counted(fake_claude, store):
    first = fake_claude.session()
    first.prompt(T)
    agent = first.subagent()
    agent.assistant(T, output=11, read=500)
    resumed = fake_claude.session()
    resumed.prompt(T + MIN)
    fake_claude.symlink_agent(agent, resumed)

    report = sync(store, fake_claude.root)

    assert report.files_total == 3
    assert store.conn.execute("SELECT COUNT(*), SUM(output), SUM(cache_read) FROM messages").fetchone() == (1, 11,
                                                                                                           500)
    assert store.conn.execute("SELECT session_id FROM messages").fetchall() == [(first.session_id,)]


def test_a_symlinked_spelling_of_the_config_folder_reads_nothing_twice(fake_claude, store, tmp_path):
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    agent = s.subagent()
    agent.assistant(T, output=3)
    link = tmp_path / "linked-claude"
    link.symlink_to(fake_claude.root, target_is_directory=True)
    assert sync(store, link).files_parsed == 2

    report = sync(store, fake_claude.root)

    assert (report.files_total, report.files_parsed, report.files_gone) == (2, 0, 0)
    assert set(store.file_index()) == {str(s.path), str(agent.path)}
    assert count(store, "messages") == 2


def test_transcript_coverage_spans_messages_and_prompts(fake_claude, store):
    sync(store, fake_claude.root)
    assert store.coverage() == {"transcripts": (None, None)}

    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T + 5 * MIN, output=1)
    other = fake_claude.session()
    other.assistant(T + MIN, output=1)
    other.prompt(T + 9 * MIN)
    sync(store, fake_claude.root)

    assert store.coverage() == {"transcripts": (T.timestamp(), (T + 9 * MIN).timestamp())}


def context(**flags):
    return AppContext.from_args(argparse.Namespace(**{"no_sync": False, "refresh": False, **flags}))


def test_open_synced_store_honours_no_sync_and_refresh(fake_claude):
    s = fake_claude.session()
    s.assistant(T, output=5)

    store = open_synced_store(context(no_sync=True))
    try:
        assert count(store, "messages") == 0
    finally:
        store.close()
    ctx = context()
    assert archive_path(ctx.config_dir, ctx.data_dir).exists()

    store = open_synced_store(ctx)
    try:
        assert count(store, "messages") == 1
        store.conn.execute("DELETE FROM messages")
    finally:
        store.close()

    store = open_synced_store(context())  # the file has not changed, so it is not read again
    try:
        assert count(store, "messages") == 0
    finally:
        store.close()

    store = open_synced_store(context(refresh=True))
    try:
        assert count(store, "messages") == 1
    finally:
        store.close()


def noon(year, month, day):
    return datetime(year, month, day, 12, tzinfo=UTC).timestamp()


def test_coverage_is_recorded_per_source(fake_claude):
    fake_claude.history(T, "a", "/work/alpha", "s1")
    fake_claude.history(T + 2 * MIN, "/clear", "/work/alpha", "s1")
    fake_claude.stats_cache(stats_cache_object({
        "2026-03-12": (4, 1, 2, None),
        "2026-03-06": (5, 1, 3, {"claude-sonnet-4-5": 10}),
    }))
    first, last = T - 3 * MIN, T + 5 * MIN
    for at in (last, first):
        snapshot = snapshot_from_statusline({"session_id": "s1", "rate_limits": {"five_hour": {"used_percentage": 1}}},
                                            at.timestamp())
        write_snapshot(snapshot, paths.data_dir(), min_interval=0)

    store = open_synced_store(context())
    try:
        assert store.coverage() == {
            "transcripts": (None, None),
            "history": (T.timestamp(), (T + 2 * MIN).timestamp()),
            "stats_cache": (noon(2026, 3, 6), noon(2026, 3, 12)),
            "snapshots": (first.timestamp(), last.timestamp()),
        }
        assert (count(store, "history_entries"), count(store, "stats_cache_days"),
                count(store, "limit_snapshots")) == (2, 2, 2)
    finally:
        store.close()


def test_open_synced_store_imports_each_source_once_and_not_with_no_sync(fake_claude):
    fake_claude.history(T, "a", "/work/alpha", "s1")

    store = open_synced_store(context(no_sync=True))
    try:
        assert (count(store, "history_entries"), store.coverage()) == (0, {})
    finally:
        store.close()

    for _ in range(2):
        store = open_synced_store(context())
        try:
            assert count(store, "history_entries") == 1
        finally:
            store.close()


def test_text_that_utf8_cannot_encode_is_stored_with_a_question_mark(fake_claude):
    """Claude Code is JavaScript, so a text cut inside an emoji keeps half of its surrogate pair, which JSON writes as
    \\ud83c and SQLite, which keeps text as UTF-8, refuses. Wherever a text is stored, that half becomes '?': a title,
    a slash command, an agent type, the project of a history entry, the session and model of a snapshot."""
    half = "\ud83c"
    s = fake_claude.session()
    s.title(f"Fix the party {half}")
    s.prompt(T)
    s.slash(T + MIN, f"/party{half}")
    agent = s.subagent(f"reviewer{half}")
    agent.assistant(T, output=5)
    fake_claude.history(T, "a", f"/work/party{half}", s.session_id)
    snapshot = snapshot_from_statusline({"session_id": f"s1{half}", "model": {"id": f"opus{half}"}}, T.timestamp())
    write_snapshot(snapshot, paths.data_dir())

    store = open_synced_store(context())
    try:
        rows = store.conn.execute(
            "SELECT (SELECT title FROM sessions), (SELECT name FROM events WHERE kind = 'slash'), "
            "(SELECT agent_type FROM messages), (SELECT project FROM history_entries), "
            "(SELECT session_id || ' ' || model FROM limit_snapshots)").fetchone()
        assert rows == ("Fix the party ?", "/party?", "reviewer?", "/work/party?", "s1? opus?")
    finally:
        store.close()


def test_a_count_beyond_64_bits_counts_as_missing(fake_claude, store):
    """SQLite stores an integer in 64 bits: a larger one in a transcript counts as missing, as a value of another
    type does."""
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, input=10, output=2**70)
    s.cost_state(2**70, lines=(2**70, 3))
    s.system("compact_boundary", T + MIN, compactMetadata={"trigger": "auto", "preTokens": 2**70})

    sync(store, fake_claude.root)

    assert store.conn.execute("SELECT input, output, context FROM messages").fetchall() == [(10, 0, 10)]
    assert store.conn.execute("SELECT total_cost, lines_added, lines_removed FROM cost_state").fetchall() == [
        (None, None, 3)]
    assert store.conn.execute("SELECT kind, value FROM events").fetchall() == [("compaction", None)]


def test_an_inode_beyond_63_bits_is_stored_and_the_file_is_not_read_again(fake_claude, store, monkeypatch):
    """SMB, CIFS and some FUSE file systems number inodes from 2**63 up, past what SQLite stores: the inode is kept
    in 63 bits, so such a file is stored and, while it does not change, not read again."""
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    entries = discover._entries

    class FarInode:
        def __init__(self, entry):
            self.entry = entry

        def __getattr__(self, name):
            return getattr(self.entry, name)

        def stat(self, *, follow_symlinks=True):
            st = self.entry.stat(follow_symlinks=follow_symlinks)
            return SimpleNamespace(st_ino=2**63 + 1, st_size=st.st_size, st_mtime_ns=st.st_mtime_ns)

    monkeypatch.setattr(discover, "_entries", lambda folder: [FarInode(entry) for entry in entries(folder)])

    assert sync(store, fake_claude.root).files_parsed == 1
    assert sync(store, fake_claude.root).files_parsed == 0
    assert count(store, "messages") == 1


def test_a_file_with_a_value_the_archive_cannot_store_is_skipped_and_named(fake_claude, store, monkeypatch,
                                                                           capsys):
    """A value SQLite refuses that the parser let through costs its own file alone: the other files of the batch are
    stored, a line on stderr names the file, and the next sync tries it again."""
    good = fake_claude.session("/work/alpha")
    good.prompt(T)
    good.assistant(T, output=5)
    bad = fake_claude.session("/work/beta")
    bad.prompt(T)
    bad.assistant(T, output=7)
    parse_file = parse.parse_file

    def unstorable(tf):
        facts = parse_file(tf)
        if tf.path == bad.path:
            facts.sessions[bad.session_id].title = "half a pair \ud83c"  # past what the parser cleans
        return facts

    monkeypatch.setattr(parse, "parse_file", unstorable)

    for _ in range(2):
        report = sync(store, fake_claude.root)
        err = capsys.readouterr().err
        assert err.startswith(f"ccs stat: skipped {bad.path}: ") and err.count("\n") == 1
    assert report.files_parsed == 0  # the good file is stored and unchanged, the bad one tried and skipped again
    assert set(store.file_index()) == {str(good.path)}
    assert store.conn.execute("SELECT session_id FROM messages").fetchall() == [(good.session_id,)]
    assert store.conn.execute("SELECT session_id FROM sessions").fetchall() == [(good.session_id,)]


def test_the_data_folder_and_the_archive_are_the_persons_alone(fake_claude):
    """The archive holds session titles, project folders, the paths of changed files, branches and PR numbers. Under
    the usual umask, which lets every user read, the data folder ccs stat makes is still 0700, and the archive, its log
    and its lock are 0600."""
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    umask = os.umask(0o022)
    try:
        store = open_synced_store(context())
    finally:
        os.umask(umask)
    try:
        data = paths.data_dir()
        archive = archive_path(paths.config_dir(), data).name
        modes = {path.name.removeprefix(archive): stat.S_IMODE(path.stat().st_mode) for path in data.iterdir()}
        assert stat.S_IMODE(data.stat().st_mode) == 0o700
        assert modes == {"": 0o600, ".lock": 0o600, "-wal": 0o600, "-shm": 0o600}
    finally:
        store.close()
