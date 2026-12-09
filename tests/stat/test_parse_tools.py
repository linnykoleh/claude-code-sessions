"""Parsing tool calls and file edits: outcomes, errors, permission decisions, MCP servers, Bash categories and lines
added and removed (spec §6.4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ccs.stat.ingest import parse
from ccs.stat.ingest.discover import discover
from ccs.stat.ingest.parse import parse_file
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
SEC = timedelta(seconds=1)
EDIT = {"file_path": "/work/alpha/a.py", "old_string": "x", "new_string": "y"}


def facts_of(fake, writer):
    tf = next(tf for tf in discover(fake.root) if tf.path == writer.path)
    return parse_file(tf)


def patch(*lines: str) -> list[dict]:
    """A structuredPatch with one hunk of these lines."""
    return [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 1, "lines": list(lines)}]


def test_parser_version_is_3():
    assert parse.PARSER_VERSION == 3


def test_edit_lines_come_from_the_patch_of_its_result(fake_claude):
    s = fake_claude.session("/work/alpha")
    [tid] = s.assistant(T, tool_uses=[("Edit", EDIT)])
    # The person changed the edit before accepting it, so only the patch says what was written.
    s.tool_result(T + SEC, tid, tool_use_result={
        "filePath": "/work/alpha/a.py", "oldString": "x", "newString": "y", "originalFile": None,
        "structuredPatch": patch(" keep", "-x", "+y", "+z", "\\ No newline at end of file"),
        "userModified": True, "replaceAll": False})

    facts = facts_of(fake_claude, s)

    [edit] = facts.edits
    assert (edit.id, edit.session_id, edit.agent_kind, edit.ts, edit.tool) == (
        tid, s.session_id, "main", T.timestamp(), "Edit")
    assert (edit.file_path, edit.op, edit.added, edit.removed, edit.method) == (
        "/work/alpha/a.py", "edit", 2, 1, "patch")
    [call] = facts.tool_calls
    assert (call.id, call.session_id, call.agent_id, call.agent_kind, call.ts) == (
        tid, s.session_id, None, "main", T.timestamp())  # the time of the call, not of its result
    assert (call.tool, call.mcp_server, call.detail, call.bash_category) == ("Edit", None, None, None)
    assert (call.is_error, call.error_kind, call.denial_kind, call.decision, call.decision_source) == (
        False, None, None, "accept", "config")


def test_write_create_counts_content_lines(fake_claude):
    s = fake_claude.session("/work/alpha")
    new, old = s.assistant(T, tool_uses=[("Write", {"file_path": "/work/alpha/new.py", "content": "a\nb\n"}),
                                         ("Write", {"file_path": "/work/alpha/old.py", "content": "one\nTWO\n"})])
    # The result holds what was written; here the person added a line before accepting.
    s.tool_result(T + SEC, new, tool_use_result={"type": "create", "filePath": "/work/alpha/new.py",
                                                 "content": "a\nb\nc\n", "structuredPatch": [],
                                                 "originalFile": None})
    s.tool_result(T + SEC, old, tool_use_result={"type": "update", "filePath": "/work/alpha/old.py",
                                                 "content": "one\nTWO\n", "originalFile": "one\ntwo\n",
                                                 "structuredPatch": patch(" one", "-two", "+TWO")})

    facts = facts_of(fake_claude, s)

    # Three lines and a final newline count as 4, as Claude Code counts them.
    assert [(e.id, e.file_path, e.op, e.added, e.removed, e.method) for e in facts.edits] == [
        (new, "/work/alpha/new.py", "create", 4, 0, "content"),
        (old, "/work/alpha/old.py", "update", 1, 1, "patch"),
    ]


def test_write_create_without_text_in_its_result_counts_the_input(fake_claude):
    s = fake_claude.session("/work/alpha")
    [tid] = s.assistant(T, tool_uses=[("Write", {"file_path": "/work/alpha/new.py", "content": "a\nb\n"})])
    s.tool_result(T + SEC, tid, tool_use_result={"type": "create", "filePath": "/work/alpha/new.py",
                                                 "structuredPatch": []})

    [edit] = facts_of(fake_claude, s).edits

    assert (edit.op, edit.added, edit.removed, edit.method) == ("create", 3, 0, "content")


def test_a_write_whose_result_says_update_is_an_update_without_a_patch_too(fake_claude):
    s = fake_claude.session("/work/alpha")
    [tid] = s.assistant(T, tool_uses=[("Write", {"file_path": "/work/alpha/old.py", "content": "one\ntwo"})])
    s.tool_result(T + SEC, tid, tool_use_result={"type": "update", "filePath": "/work/alpha/old.py",
                                                 "content": "one\ntwo"})

    [edit] = facts_of(fake_claude, s).edits

    # With no patch to count every line counts as added, but the result says the file was there before.
    assert (edit.op, edit.added, edit.removed, edit.method) == ("update", 2, 0, "content")


def test_edit_without_tool_use_result_uses_difflib_on_input(fake_claude):
    s = fake_claude.session("/work/alpha")
    flow = s.workflow("wf_run1")
    edit, multi = flow.assistant(T, tool_uses=[
        ("Edit", {"file_path": "/work/alpha/a.py", "old_string": "a\nb\nc\n", "new_string": "a\nB\nc\nd\n"}),
        ("MultiEdit", {"file_path": "/work/alpha/m.py", "edits": [
            {"old_string": "x", "new_string": "y\nz"}, {"old_string": "p\nq\n", "new_string": ""}, "not an edit"]}),
    ])
    for tid in (edit, multi):  # most results in workflow agents carry no toolUseResult
        flow.tool_result(T + SEC, tid, decision=None)

    facts = facts_of(fake_claude, flow)

    assert [(e.id, e.tool, e.file_path, e.op, e.added, e.removed, e.method) for e in facts.edits] == [
        (edit, "Edit", "/work/alpha/a.py", "edit", 2, 1, "difflib"),
        (multi, "MultiEdit", "/work/alpha/m.py", "edit", 2, 3, "difflib"),
    ]
    assert {(e.session_id, e.agent_kind) for e in facts.edits} == {(s.session_id, "workflow")}
    assert {(c.session_id, c.agent_id, c.agent_kind, c.is_error) for c in facts.tool_calls} == {
        (s.session_id, flow.agent_id, "workflow", False)}


def test_write_without_tool_use_result_counts_all_lines_added(fake_claude):
    s = fake_claude.session("/work/alpha")
    flow = s.workflow()
    [tid] = flow.assistant(T, tool_uses=[("Write", {"file_path": "/work/alpha/b.py", "content": "1\n2\n\n4\n"})])
    flow.tool_result(T + SEC, tid, decision=None)

    [edit] = facts_of(fake_claude, flow).edits

    # Without the result a new file and a rewrite look the same, so every line counts as added.
    assert (edit.file_path, edit.op, edit.added, edit.removed, edit.method) == (
        "/work/alpha/b.py", "create", 5, 0, "content")


def test_failed_edit_is_not_counted_and_gets_error_kind(fake_claude):
    s = fake_claude.session()
    ids = s.assistant(T, tool_uses=[("Edit", EDIT), ("Edit", EDIT), ("Edit", EDIT),
                                    ("Write", {"file_path": "/work/alpha/w.py", "content": "z\n"}),
                                    ("Edit", EDIT), ("Bash", {"command": "false"})])
    messages = [
        "Error: File has not been read yet. Read it first before writing to it.",
        "Error: String to replace not found in file.\nString: has not been read",  # the rest quotes the file
        "Error: Found 2 matches of the string to replace, but replace_all is false.\nString: x",
        "Error: File has been modified since read, either by the user or by a linter.",
    ]
    for tid, message in zip(ids[:4], messages, strict=True):
        s.tool_result(T + SEC, tid, is_error=True, tool_use_result=message,
                      content=f"<tool_use_error>{message}</tool_use_error>")
    # Without a toolUseResult the message is read from the tool_result itself.
    s.tool_result(T + SEC, ids[4], is_error=True,
                  content="<tool_use_error>String to replace not found in file.\nString: q</tool_use_error>")
    s.tool_result(T + SEC, ids[5], is_error=True, tool_use_result="Error: Exit code 1", content="Exit code 1")

    facts = facts_of(fake_claude, s)

    assert facts.edits == []
    assert [(c.tool, c.is_error, c.error_kind) for c in facts.tool_calls] == [
        ("Edit", True, "not_read"), ("Edit", True, "not_found"), ("Edit", True, "multiple"),
        ("Write", True, "other"), ("Edit", True, "not_found"), ("Bash", True, None)]


def test_an_edit_error_given_as_text_blocks_is_read_from_their_text(fake_claude):
    s = fake_claude.session()
    ids = s.assistant(T, tool_uses=[("Edit", EDIT), ("Edit", EDIT)])
    error = [{"type": "text", "text": "<tool_use_error>Found 2 matches of the string to replace."},
             {"type": "text", "text": "String: x</tool_use_error>"}]
    for tid, fields in zip(ids, ({}, {"toolUseResult": ""}), strict=True):  # an empty toolUseResult says nothing
        record = s.base(T + SEC, "user")
        record["message"] = {"role": "user", "content": [
            {"tool_use_id": tid, "type": "tool_result", "content": error, "is_error": True}]}
        s.raw({**record, **fields})

    facts = facts_of(fake_claude, s)

    assert [(c.tool, c.is_error, c.error_kind) for c in facts.tool_calls] == [("Edit", True, "multiple")] * 2


def test_files_come_from_result_path_or_input_path(fake_claude):
    s = fake_claude.session("/work/alpha")
    edit, write, notebook = s.assistant(T, tool_uses=[
        ("Edit", {"file_path": "/work/alpha/input.py", "old_string": "x", "new_string": "y"}),
        ("Write", {"file_path": "/work/alpha/w.py", "content": "z\n"}),
        ("NotebookEdit", {"notebook_path": "/work/alpha/n.ipynb", "new_source": "print(1)", "cell_id": "c1"}),
    ])
    s.tool_result(T + SEC, edit, tool_use_result={"filePath": "/work/alpha/resolved.py",
                                                  "structuredPatch": patch("-x", "+y")})
    s.tool_result(T + SEC, write)
    s.tool_result(T + SEC, notebook, tool_use_result={"new_source": "print(1)", "cell_type": "code",
                                                      "language": "python", "edit_mode": "replace"})

    facts = facts_of(fake_claude, s)

    assert [(e.tool, e.file_path, e.op, e.added, e.removed, e.method) for e in facts.edits] == [
        ("Edit", "/work/alpha/resolved.py", "edit", 1, 1, "patch"),
        ("Write", "/work/alpha/w.py", "create", 2, 0, "content"),
        ("NotebookEdit", "/work/alpha/n.ipynb", "notebook", 1, 0, "content"),
    ]


def test_a_notebook_edit_without_a_patch_counts_the_lines_of_its_new_source(fake_claude):
    s = fake_claude.session("/work/alpha")
    cell = {"notebook_path": "/work/alpha/n.ipynb", "new_source": "a = 1\nprint(a)\n", "edit_mode": "insert"}
    with_result, without = s.assistant(T, tool_uses=[("NotebookEdit", cell), ("NotebookEdit", cell)])
    # A notebook result has no patch; a workflow agent's result has no details at all.
    s.tool_result(T + SEC, with_result, tool_use_result={"new_source": "a = 1\nprint(a)\n", "cell_type": "code",
                                                         "language": "python", "edit_mode": "insert"})
    s.tool_result(T + SEC, without, decision=None)

    facts = facts_of(fake_claude, s)

    assert [(e.id, e.op, e.added, e.removed, e.method) for e in facts.edits] == [
        (with_result, "notebook", 3, 0, "content"), (without, "notebook", 3, 0, "content")]
    assert "print(a)" not in repr(facts)


def test_mcp_server_is_taken_from_tool_name(fake_claude):
    s = fake_claude.session()
    names = ["mcp__claude_ai_Jira__jira_search", "mcp__github__search_code", "mcp__", "Read", "WebFetch"]
    for tid in s.assistant(T, tool_uses=[(name, {"query": "q"}) for name in names]):
        s.tool_result(T + SEC, tid)

    facts = facts_of(fake_claude, s)

    assert [(c.tool, c.mcp_server) for c in facts.tool_calls] == [
        ("mcp__claude_ai_Jira__jira_search", "claude_ai_Jira"), ("mcp__github__search_code", "github"),
        ("mcp__", None), ("Read", None), ("WebFetch", None)]


def test_skill_and_agent_type_are_the_detail(fake_claude):
    s = fake_claude.session()
    calls = [("Skill", {"skill": "superpowers:brainstorming", "args": "my plan"}),
             ("Agent", {"subagent_type": "Explore", "prompt": "find it"}),
             ("Task", {"subagent_type": "general-purpose", "prompt": "do it"}),
             ("Agent", {"prompt": "no type"}), ("Read", {"file_path": "/work/alpha/a.py"})]
    for tid in s.assistant(T, tool_uses=calls):
        s.tool_result(T + SEC, tid)

    facts = facts_of(fake_claude, s)

    assert [(c.tool, c.detail) for c in facts.tool_calls] == [
        ("Skill", "superpowers:brainstorming"), ("Agent", "Explore"), ("Task", "general-purpose"),
        ("Agent", None), ("Read", None)]


def test_permission_denial_kind_and_decision_are_recorded(fake_claude):
    s = fake_claude.session()
    bash, edit, read, agent = s.assistant(T, tool_uses=[("Bash", {"command": "rm -rf build"}), ("Edit", EDIT),
                                                        ("Read", {"file_path": "/a"}), ("Agent", {})])
    s.tool_result(T + SEC, bash, is_error=True, denial="user-rejected", decision=("reject", "user_reject"),
                  tool_use_result="User rejected tool use")
    s.tool_result(T + SEC, edit, is_error=True, denial="automode-blocked", decision=None,
                  tool_use_result="Error: Permission to use Edit has been denied.")
    s.tool_result(T + SEC, read, decision=("accept", "user_temporary"))
    s.tool_result(T + SEC, agent)

    facts = facts_of(fake_claude, s)

    assert [(c.id, c.is_error, c.denial_kind, c.decision, c.decision_source) for c in facts.tool_calls] == [
        (bash, True, "user-rejected", "reject", "user_reject"),
        (edit, True, "automode-blocked", None, None),
        (read, False, None, "accept", "user_temporary"),
        (agent, False, None, "accept", "config"),
    ]
    assert facts.edits == []


def test_bash_commands_are_classified_without_storing_text(fake_claude):
    s = fake_claude.session()
    secret = "the-secret-branch"
    commands = [f"uv run pytest -k {secret}", f"git commit -m '{secret}'", f"git push origin {secret}",
                f"ls {secret}", f"git commit -m '{secret}' && git push origin {secret}",
                f"uv run pytest -k {secret} && git commit -m '{secret}' && git push"]
    ids = s.assistant(T, tool_uses=[*(("Bash", {"command": c}) for c in commands), ("Bash", {}),
                                    ("Read", {"file_path": "/work/alpha/a.py"})])
    for tid in ids:
        s.tool_result(T + SEC, tid, tool_use_result={"stdout": secret, "stderr": "", "interrupted": False},
                      content=secret)

    facts = facts_of(fake_claude, s)

    # A chained command line keeps every category, first the one with the highest priority.
    assert [(c.tool, c.bash_category) for c in facts.tool_calls] == [
        ("Bash", "test"), ("Bash", "git_commit"), ("Bash", "git_push"), ("Bash", "other"),
        ("Bash", "git_commit,git_push"), ("Bash", "test,git_commit,git_push"), ("Bash", None), ("Read", None)]
    assert secret not in repr(facts)


def test_tool_use_without_result_has_unknown_error_state(fake_claude):
    s = fake_claude.session()
    done, running = s.assistant(T, tool_uses=[("Read", {"file_path": "/a"}), ("Bash", {"command": "pytest"})])
    s.tool_result(T + SEC, done)
    [edit] = s.assistant(T + 2 * SEC, tool_uses=[("Edit", EDIT)])  # cut off before its result

    facts = facts_of(fake_claude, s)

    calls = {c.id: c for c in facts.tool_calls}
    assert {tid: c.is_error for tid, c in calls.items()} == {done: False, running: None, edit: None}
    pending = (calls[running], calls[edit])
    assert [(c.tool, c.bash_category, c.ts, c.session_id) for c in pending] == [
        ("Bash", "test", T.timestamp(), s.session_id), ("Edit", None, (T + 2 * SEC).timestamp(), s.session_id)]
    assert {(c.error_kind, c.denial_kind, c.decision, c.decision_source) for c in pending} == {(None,) * 4}
    assert facts.edits == []  # an edit with no known outcome changes no lines


def test_a_line_with_several_results_gives_each_call_its_own_outcome(fake_claude):
    s = fake_claude.session()
    edit, bash = s.assistant(T, tool_uses=[("Edit", {**EDIT, "new_string": "y\nz"}), ("Bash", {"command": "ls"})])
    record = s.base(T + SEC, "user")
    record["message"] = {"role": "user", "content": [
        {"tool_use_id": edit, "type": "tool_result", "content": "ok"},
        {"tool_use_id": bash, "type": "tool_result", "content": "boom", "is_error": True},
        {"tool_use_id": "toolu_from_elsewhere", "type": "tool_result", "content": "ok"}]}
    # Fields of the line cannot say which result they belong to, so none of them is used.
    record.update(toolUseResult={"structuredPatch": patch("+1", "+2", "+3")}, toolDenialKind="user-rejected",
                  permissionDecision={"decision": "accept", "source": "config"})
    s.raw(record)

    facts = facts_of(fake_claude, s)

    assert [(c.id, c.is_error, c.denial_kind, c.decision) for c in facts.tool_calls] == [
        (edit, False, None, None), (bash, True, None, None)]
    assert [(e.id, e.added, e.removed, e.method) for e in facts.edits] == [(edit, 2, 1, "difflib")]


def test_a_result_whose_call_is_in_another_file_is_dropped(fake_claude):
    first = fake_claude.session()
    [tid] = first.assistant(T, tool_uses=[("Edit", EDIT)])
    second = fake_claude.session()
    second.tool_result(T + SEC, tid, tool_use_result={"filePath": "/work/alpha/a.py",
                                                      "structuredPatch": patch("-x", "+y")})

    answered, asked = facts_of(fake_claude, second), facts_of(fake_claude, first)

    # Each file is parsed on its own: the result finds no call, and the call never learns its outcome.
    assert (answered.tool_calls, answered.edits) == ([], [])
    assert [(c.id, c.is_error) for c in asked.tool_calls] == [(tid, None)]


def test_a_call_still_running_gets_its_outcome_on_the_next_sync(fake_claude, tmp_path):
    s = fake_claude.session()
    [tid] = s.assistant(T, tool_uses=[("Edit", EDIT)])
    store = Store.open(tmp_path / "archive.db")
    try:
        sync(store, fake_claude.root)
        assert store.conn.execute("SELECT id, is_error FROM tool_calls").fetchall() == [(tid, None)]
        assert store.conn.execute("SELECT COUNT(*) FROM edits").fetchone() == (0,)

        s.tool_result(T + SEC, tid, tool_use_result={"filePath": "/work/alpha/a.py",
                                                     "structuredPatch": patch("-x", "+y")})
        sync(store, fake_claude.root)

        assert store.conn.execute("SELECT id, is_error FROM tool_calls").fetchall() == [(tid, 0)]
        assert store.conn.execute("SELECT id, file_path, added, removed, method FROM edits").fetchall() == [
            (tid, "/work/alpha/a.py", 1, 1, "patch")]
    finally:
        store.close()
