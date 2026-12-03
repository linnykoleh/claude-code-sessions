"""The prompt history of Claude Code (history.jsonl) in the archive: what each line becomes, that no text is ever
kept, and that only new lines are read."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta

from ccs.stat.ingest.appended import HEAD_BYTES
from ccs.stat.ingest.history import import_history

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def count(store, table):
    return store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def entries(store):
    return store.conn.execute("SELECT ts, project, session_id, kind, name FROM history_entries ORDER BY ts").fetchall()


def stamp(at):
    """A time as history.jsonl writes it: epoch milliseconds."""
    return int(at.timestamp() * 1000)


def history_path(fake_claude):
    return fake_claude.root / "history.jsonl"


def history_line(at, display, session_id="s1", project="/work/alpha"):
    return json.dumps({"display": display, "timestamp": stamp(at), "project": project, "sessionId": session_id}) + "\n"


def test_history_counts_prompts_and_slash_commands_without_text(fake_claude, store):
    fake_claude.history(T, "fix the flaky payment test in checkout", "/work/alpha", "s1")
    fake_claude.history(T + MIN, "/clear", "/work/alpha", "s1")
    fake_claude.history(T + 2 * MIN, "/model opus secret-argument", "/work/alpha", "s1")
    fake_claude.history(T + 3 * MIN, "!ls -la ~/private", "/work/beta", "s2")
    fake_claude.history(T + 4 * MIN, "/Users/me/private/notes.md what is in here", "/work/beta", "s2")
    fake_claude.history(T + 5 * MIN, "no session here", "/work/beta", None)
    fake_claude.history(T + 6 * MIN, "  /compact  ", "/work/beta", "s2")

    assert import_history(store, fake_claude.root) == 7

    def at(minutes):
        return (T + minutes * MIN).timestamp()

    assert entries(store) == [
        (at(0), "/work/alpha", "s1", "prompt", None),
        (at(1), "/work/alpha", "s1", "slash", "/clear"),
        (at(2), "/work/alpha", "s1", "slash", "/model"),
        (at(3), "/work/beta", "s2", "bang", None),
        (at(4), "/work/beta", "s2", "prompt", None),  # a path is not a command name
        (at(5), "/work/beta", None, "prompt", None),
        (at(6), "/work/beta", "s2", "slash", "/compact"),
    ]
    dump = "\n".join(store.conn.iterdump())
    for text in ("flaky", "payment", "secret", "private", "notes.md", "no session here"):
        assert text not in dump


def test_history_import_is_incremental_and_idempotent(fake_claude, store):
    fake_claude.history(T, "one", "/work/alpha", "s1")
    fake_claude.history(T + MIN, "/clear", "/work/alpha", "s1")
    path = history_path(fake_claude)

    assert import_history(store, fake_claude.root) == 2
    assert store.meta_get("history_offset") == str(path.stat().st_size)
    assert store.meta_get("history_inode") == str(path.stat().st_ino)

    assert import_history(store, fake_claude.root) == 0
    assert count(store, "history_entries") == 2

    store.conn.execute("DELETE FROM history_entries")  # the old lines must not be read again
    fake_claude.history(T + 2 * MIN, "three", "/work/alpha", "s1")
    assert import_history(store, fake_claude.root) == 1
    assert entries(store) == [((T + 2 * MIN).timestamp(), "/work/alpha", "s1", "prompt", None)]
    assert store.meta_get("history_offset") == str(path.stat().st_size)


def test_history_entry_that_repeats_is_stored_once(fake_claude, store):
    for _ in range(2):
        fake_claude.history(T, "same", "/work/alpha", "s1")
    fake_claude.history(T, "same", "/work/alpha", "s2")  # another session: another entry

    assert import_history(store, fake_claude.root) == 3
    assert count(store, "history_entries") == 2


def test_history_file_replaced_or_truncated_is_read_from_the_start_without_duplicates(fake_claude, store):
    fake_claude.history(T, "one", "/work/alpha", "s1")
    fake_claude.history(T + MIN, "two", "/work/alpha", "s1")
    path = history_path(fake_claude)
    assert import_history(store, fake_claude.root) == 2

    old = path.read_bytes()
    replacement = path.with_name("history.jsonl.new")
    replacement.write_bytes(old)
    os.replace(replacement, path)  # a new inode, as when Claude Code prunes the file
    fake_claude.history(T + 2 * MIN, "three", "/work/alpha", "s1")
    assert import_history(store, fake_claude.root) == 3
    assert count(store, "history_entries") == 3

    path.write_bytes(old.splitlines(keepends=True)[0])  # the same file made shorter than the saved offset
    assert import_history(store, fake_claude.root) == 1
    assert count(store, "history_entries") == 3
    assert store.meta_get("history_offset") == str(path.stat().st_size)


def test_history_slash_command_names_are_lower_case_and_command_shaped(fake_claude, store):
    displays = ["/clear", "/superpowers:brainstorming an idea", "/my_cmd.v2-x", "/a" + "b" * 63, "/a" + "b" * 64,
                "/Users/me/notes.md read this", "/Users", "/tmp/build.log", "/.hidden", "/-x", "/9lives", "/"]
    for number, display in enumerate(displays):
        fake_claude.history(T + number * MIN, display, "/work/alpha", "s1")

    assert import_history(store, fake_claude.root) == len(displays)
    assert [row[3:] for row in entries(store)] == [
        ("slash", "/clear"),
        ("slash", "/superpowers:brainstorming"),
        ("slash", "/my_cmd.v2-x"),
        ("slash", "/a" + "b" * 63),  # 64 characters after the slash: the longest name
        ("prompt", None),  # 65
        ("prompt", None),  # a path
        ("prompt", None),  # an upper-case start
        ("prompt", None),
        ("prompt", None),
        ("prompt", None),
        ("prompt", None),
        ("prompt", None),
    ]


def test_history_stays_incremental_when_the_file_grows_past_the_head_window(fake_claude, store):
    fake_claude.history(T, "one", "/work/alpha", "s1")
    assert import_history(store, fake_claude.root) == 1
    store.conn.execute("DELETE FROM history_entries")  # the old lines must not be read again

    for number in range(1, 101):
        fake_claude.history(T + number * MIN, f"line {number} " + "x" * 80, "/work/alpha", "s1")
    path = history_path(fake_claude)
    assert path.stat().st_size > HEAD_BYTES

    assert import_history(store, fake_claude.root) == 100
    assert count(store, "history_entries") == 100
    store.conn.execute("DELETE FROM history_entries")
    fake_claude.history(T + 101 * MIN, "last", "/work/alpha", "s1")
    assert import_history(store, fake_claude.root) == 1
    assert count(store, "history_entries") == 1


def test_history_file_rewritten_in_place_and_grown_past_the_saved_offset_is_read_from_the_start(fake_claude, store):
    path = history_path(fake_claude)
    path.write_text(history_line(T, "one") + history_line(T + MIN, "two"))
    inode = path.stat().st_ino
    assert import_history(store, fake_claude.root) == 2

    # The oldest line is pruned and many are added, in the same file: the saved offset now lies inside a line.
    path.write_text(history_line(T + MIN, "two") + "".join(history_line(T + (n + 2) * MIN, f"new {n}")
                                                          for n in range(5)))
    assert path.stat().st_ino == inode
    assert path.stat().st_size > int(store.meta_get("history_offset"))

    assert import_history(store, fake_claude.root) == 6
    assert count(store, "history_entries") == 7  # one, two and the five new ones
    assert store.meta_get("history_offset") == str(path.stat().st_size)


def test_history_unfinished_last_line_is_read_once_it_is_complete(fake_claude, store):
    fake_claude.history(T, "one", "/work/alpha", "s1")
    path = history_path(fake_claude)
    done = path.stat().st_size
    line = json.dumps({"display": "/exit", "timestamp": stamp(T + MIN), "project": "/work/alpha", "sessionId": "s1"})
    with path.open("a") as f:
        f.write(line[:30])

    assert import_history(store, fake_claude.root) == 1
    assert store.meta_get("history_offset") == str(done)

    with path.open("a") as f:
        f.write(line[30:] + "\n")
    assert import_history(store, fake_claude.root) == 1
    assert import_history(store, fake_claude.root) == 0
    assert [row[3:] for row in entries(store)] == [("prompt", None), ("slash", "/exit")]


def test_history_malformed_entries_are_skipped(fake_claude, store):
    def line(**entry):
        return json.dumps(entry)

    history_path(fake_claude).write_text("\n".join([
        "not json at all",
        "[1, 2]",
        line(timestamp=stamp(T)),  # no text
        line(display="no time"),
        line(display="text time", timestamp=str(stamp(T))),
        line(display="bool time", timestamp=True),
        line(display="microseconds", timestamp=stamp(T) * 1_000_000),
        line(display="ok", timestamp=stamp(T), project=5, sessionId=["x"]),
        "",
    ]))

    assert import_history(store, fake_claude.root) == 1
    assert entries(store) == [(T.timestamp(), None, None, "prompt", None)]


def test_history_entry_with_an_unpaired_surrogate_is_kept(fake_claude, store):
    entry = {"display": "/clear \ud83d", "timestamp": stamp(T), "project": "/work/alpha", "sessionId": "s1"}
    history_path(fake_claude).write_text(json.dumps(entry) + "\n")  # json escapes the lone surrogate, as in real files

    assert import_history(store, fake_claude.root) == 1
    assert entries(store)[0][3:] == ("slash", "/clear")


def test_history_without_a_file_imports_nothing_and_records_empty_coverage(tmp_path, store):
    assert import_history(store, tmp_path / "no-such-claude") == 0
    assert store.coverage() == {"history": (None, None)}
    assert store.meta_get("history_offset") is None
