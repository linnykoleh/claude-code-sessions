"""The archive: its schema, one row per response across files, sessions merged across files, the cost-state
policy, and the small tables other parts of ccstat write."""

from __future__ import annotations

import sqlite3
from dataclasses import fields
from datetime import UTC, datetime, timedelta

import pytest

from ccstat.ingest.discover import TranscriptFile, discover
from ccstat.ingest.facts import (
    CostStateFact,
    EditFact,
    EventFact,
    FileFacts,
    MessageFact,
    PromptFact,
    SessionFacts,
    ToolCallFact,
)
from ccstat.ingest.parse import parse_file
from ccstat.ingest.store import SCHEMA_VERSION, Store

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


@pytest.fixture
def store(tmp_path):
    archive = Store.open(tmp_path / "data" / "archive.db")
    yield archive
    archive.close()


def write_all(store, files):
    for tf in files:
        store.write_file(tf, parse_file(tf), "head", rewrite=False)


def transcript(path, session_id, kind="main"):
    return TranscriptFile(path=path, kind=kind, session_id=session_id, agent_id=None, agent_type=None, run_id=None,
                          inode=1, size=1, mtime_ns=1)


def cost(session_id, total):
    return CostStateFact(session_id=session_id, start_time=1.0, total_cost=total, lines_added=1, lines_removed=0,
                         duration_ms=10, api_duration_ms=5, unknown_model_cost=False, model_usage="{}")


def test_store_opens_with_wal_and_every_table(store):
    assert store.conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    assert store.conn.execute("PRAGMA busy_timeout").fetchone() == (5000,)
    assert store.meta_get("schema_version") == str(SCHEMA_VERSION)
    tables = {name for (name,) in store.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert tables == {"meta", "files", "sessions", "messages", "prompts", "tool_calls", "edits", "events",
                      "cost_state", "limit_snapshots", "history_entries", "stats_cache_days", "coverage"}
    for table, fact in (("messages", MessageFact), ("prompts", PromptFact), ("tool_calls", ToolCallFact),
                        ("edits", EditFact), ("events", EventFact), ("cost_state", CostStateFact)):
        columns = {row[1] for row in store.conn.execute(f"PRAGMA table_info({table})")}
        assert columns == {"file_id"} | {f.name for f in fields(fact)}, table


def test_store_keeps_the_record_with_more_output_tokens(fake_claude, tmp_path):
    s = fake_claude.session()
    s.assistant(T, output=5, message_id="msg_x")
    agent = s.subagent()
    agent.assistant(T + MIN, output=10, message_id="msg_x")
    files = discover(fake_claude.root)

    for name, order in (("forward.db", files), ("backward.db", files[::-1])):
        archive = Store.open(tmp_path / name)
        try:
            write_all(archive, order)
            rows = archive.conn.execute("SELECT id, output, agent_kind FROM messages").fetchall()
        finally:
            archive.close()
        assert rows == [("msg_x", 10, "subagent")], name


def test_duplicate_response_across_files_is_counted_once(fake_claude, store):
    s = fake_claude.session()
    s.assistant(T, output=9, read=100, message_id="msg_dup")
    agent = s.subagent()
    agent.assistant(T, output=9, read=100, message_id="msg_dup")

    write_all(store, discover(fake_claude.root))
    write_all(store, discover(fake_claude.root))  # reading the files again adds nothing

    assert store.conn.execute("SELECT COUNT(*), SUM(output), SUM(cache_read) FROM messages").fetchone() == (1, 9, 100)


def test_session_rows_merge_files_and_prefer_the_main_cwd(fake_claude, tmp_path):
    s = fake_claude.session("/work/alpha")
    s.prompt(T + MIN)
    s.title("ai title")
    agent = s.subagent()
    agent.branch = "feature"
    agent.prompt(T, cwd="/work/alpha/worktree")  # earlier than anything in the main file
    agent.assistant(T + 9 * MIN, output=1)
    files = discover(fake_claude.root)

    for name, order in (("forward.db", files), ("backward.db", files[::-1])):
        archive = Store.open(tmp_path / name)
        try:
            write_all(archive, order)
            rows = archive.conn.execute("SELECT session_id, project, cwd, title, title_source, first_ts, last_ts, "
                                        "version, branches, entrypoint FROM sessions").fetchall()
        finally:
            archive.close()
        assert rows == [(s.session_id, "/work/alpha", "/work/alpha", "ai title", "ai", T.timestamp(),
                         (T + 9 * MIN).timestamp(), "2.1.333", '["feature", "main"]', "cli")], name


def test_session_version_is_the_latest_by_its_own_time_across_files(fake_claude, tmp_path):
    s = fake_claude.session(version="2.1.1")
    s.prompt(T + 5 * MIN)
    s.pr_link(T + 20 * MIN, "org/repo", 7)  # the session's last record has no version
    agent = s.subagent()
    agent.version = "2.1.2"
    agent.assistant(T + 10 * MIN, output=1)
    files = discover(fake_claude.root)

    for name, order in (("forward.db", files), ("backward.db", files[::-1])):
        archive = Store.open(tmp_path / name)
        try:
            write_all(archive, order)
            row = archive.conn.execute("SELECT version, version_ts, last_ts FROM sessions").fetchone()
        finally:
            archive.close()
        assert row == ("2.1.2", (T + 10 * MIN).timestamp(), (T + 20 * MIN).timestamp()), name


def test_session_titles_merge_custom_first_then_the_fresher(store, tmp_path):
    tf = transcript(tmp_path / "s1.jsonl", "s1")

    def write_title(title, source):
        session = SessionFacts("s1", title=title, title_source=source)
        store.write_file(tf, FileFacts(sessions={"s1": session}), "head", rewrite=False)
        return store.conn.execute("SELECT title, title_source FROM sessions").fetchone()

    assert write_title("first", "ai") == ("first", "ai")
    assert write_title("named", "custom") == ("named", "custom")
    assert write_title("later ai", "ai") == ("named", "custom")
    assert write_title("renamed", "custom") == ("renamed", "custom")
    assert write_title(None, None) == ("renamed", "custom")


def test_cost_state_keeps_the_larger_total(store, tmp_path):
    first, second = transcript(tmp_path / "a.jsonl", "s1"), transcript(tmp_path / "b.jsonl", "s2")

    store.write_file(first, FileFacts(cost_states={"s1": cost("s1", 2.0)}), "head", rewrite=False)
    store.write_file(second, FileFacts(cost_states={"s1": cost("s1", 1.0)}), "head", rewrite=False)
    assert store.conn.execute("SELECT total_cost, file_id FROM cost_state").fetchall() == [(2.0, 1)]

    store.write_file(second, FileFacts(cost_states={"s1": cost("s1", 3.0)}), "head", rewrite=False)
    assert store.conn.execute("SELECT total_cost, file_id FROM cost_state").fetchall() == [(3.0, 2)]


def test_meta_coverage_and_upsert_rows_round_trip(store):
    assert store.meta_get("history_offset") is None
    store.meta_set("history_offset", "120")
    assert store.meta_get("history_offset") == "120"

    store.set_coverage("history", 1.0, 5.0)
    store.set_coverage("history", 0.5, 6.0)
    assert store.coverage() == {"history": (0.5, 6.0)}

    rows = [{"id": "h1", "ts": 1.0, "kind": "prompt"}, {"id": "h2", "ts": 2.0, "kind": "slash", "name": "/clear"}]
    assert store.upsert_rows("history_entries", rows) == 2
    assert store.upsert_rows("history_entries", [{"id": "h1", "ts": 1.5, "kind": "prompt"}]) == 1
    assert store.conn.execute("SELECT id, ts, kind, name FROM history_entries ORDER BY id").fetchall() == [
        ("h1", 1.5, "prompt", None), ("h2", 2.0, "slash", "/clear")]
    with pytest.raises(ValueError, match="table"):
        store.upsert_rows("no_such_table", rows)
    with pytest.raises(ValueError, match="column"):
        store.upsert_rows("history_entries", [{"id": "h3", "text": "a prompt"}])


def test_a_limit_snapshot_needs_a_session_id_so_a_repeat_replaces_it(store):
    snapshot = {"session_id": "", "ts": 1.0, "five_hour_pct": 10.0}  # '' stands for a snapshot without a session
    store.upsert_rows("limit_snapshots", [snapshot, {**snapshot, "five_hour_pct": 12.0}])
    assert store.conn.execute("SELECT session_id, ts, five_hour_pct FROM limit_snapshots").fetchall() == [
        ("", 1.0, 12.0)]

    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        store.upsert_rows("limit_snapshots", [{**snapshot, "session_id": None}])
