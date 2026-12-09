"""Parsing session events: compactions, turn durations, interruptions, slash commands, hook errors and pull
requests (spec §6.4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ccs.stat.ingest.discover import discover
from ccs.stat.ingest.parse import parse_file

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def facts_of(fake, writer):
    tf = next(tf for tf in discover(fake.root) if tf.path == writer.path)
    return parse_file(tf)


def raw_user(s, at, content, **fields):
    record = s.base(at, "user")
    record["message"] = {"role": "user", "content": content}
    record.update(fields)
    return s.raw(record)


def test_events_compaction_turn_interrupt_slash_hook_and_pr(fake_claude):
    s = fake_claude.session()
    compact = s.system("compact_boundary", T, compactMetadata={"trigger": "manual", "preTokens": 750_231,
                                                               "postTokens": 20_000, "durationMs": 61_000})
    turn = s.system("turn_duration", T + MIN, durationMs=12_500, messageCount=7)
    stop = s.interrupt(T + 2 * MIN)
    tool_stop = s.interrupt(T + 3 * MIN, tool=True)
    plain_stop = raw_user(s, T + 4 * MIN, "[Request interrupted by user]")  # from a version without the id field
    slash = s.slash(T + 5 * MIN, "/model")
    hook = s.attachment(T + 6 * MIN, type="hook_non_blocking_error", hookName="PreToolUse:Bash",
                        hookEvent="PreToolUse", stderr="the lint output", exitCode=1, command="./check.sh")
    s.pr_link(T + 7 * MIN, "org/repo", 42)
    s.prompt(T + 8 * MIN, "an ordinary prompt")
    s.system("stop_hook_summary", T + 9 * MIN, hookCount=1)

    facts = facts_of(fake_claude, s)

    rows = [(e.id, e.kind, e.name, e.value, e.detail, e.ts) for e in facts.events]
    pr_id = rows[-1][0]
    assert rows == [
        (compact["uuid"], "compaction", "manual", 750_231, "20000", T.timestamp()),
        (turn["uuid"], "turn", None, 12.5, None, (T + MIN).timestamp()),
        (stop["uuid"], "interrupt", "prompt", None, None, (T + 2 * MIN).timestamp()),
        (tool_stop["uuid"], "interrupt", "tool", None, None, (T + 3 * MIN).timestamp()),
        (plain_stop["uuid"], "interrupt", "prompt", None, None, (T + 4 * MIN).timestamp()),
        (slash["uuid"], "slash", "/model", None, None, (T + 5 * MIN).timestamp()),
        (hook["uuid"], "hook_error", "PreToolUse", None, None, (T + 6 * MIN).timestamp()),
        (pr_id, "pr", None, None, "org/repo#42", (T + 7 * MIN).timestamp()),
    ]
    assert {(e.session_id, e.agent_kind) for e in facts.events} == {(s.session_id, "main")}
    # A pr-link record has no uuid, so its id comes from where it sits in the file: the same on every read.
    assert pr_id not in {compact["uuid"], turn["uuid"]}
    assert facts_of(fake_claude, s).events[-1].id == pr_id
    assert "the lint output" not in repr(facts)
    assert "check.sh" not in repr(facts)


def test_slash_command_keeps_only_the_name(fake_claude):
    s = fake_claude.session()
    s.slash(T, "/effort")
    raw_user(s, T + MIN, "<command-message>review is running…</command-message>\n"
                         "<command-name>/review</command-name>\n<command-args>look at secret-module</command-args>")
    raw_user(s, T + 2 * MIN, [{"type": "text", "text": "<command-name>plugin:deploy</command-name>"}])
    # A skill Claude ran by itself is a meta line, not a command the person typed.
    raw_user(s, T + 3 * MIN, "<command-message>tdd</command-message>\n<command-name>/tdd</command-name>",
             isMeta=True)
    # A prompt that quotes the tags is still a prompt.
    raw_user(s, T + 4 * MIN, "what does <command-name>/secret</command-name> mean?", origin={"kind": "human"})

    facts = facts_of(fake_claude, s)

    assert [(e.kind, e.name, e.detail) for e in facts.events] == [
        ("slash", "/effort", None), ("slash", "/review", None), ("slash", "/plugin:deploy", None)]
    assert "secret" not in repr(facts.events)


def test_a_pull_request_linked_again_is_one_event(fake_claude):
    s = fake_claude.session()
    for n in range(3):  # Claude Code writes the link again and again
        s.pr_link(T + n * MIN, "org/repo", 7)
    s.pr_link(T + 3 * MIN, "org/repo", 8)
    s.pr_link(T + 4 * MIN, "org/other", 7)

    events = facts_of(fake_claude, s).events

    assert [(e.kind, e.detail, e.ts) for e in events] == [
        ("pr", "org/repo#7", T.timestamp()), ("pr", "org/repo#8", (T + 3 * MIN).timestamp()),
        ("pr", "org/other#7", (T + 4 * MIN).timestamp())]


def test_a_line_with_both_marks_of_an_interrupt_is_one_interrupt(fake_claude):
    s = fake_claude.session()
    stop = raw_user(s, T, [{"type": "text", "text": "[Request interrupted by user for tool use]"},
                           {"type": "text", "text": "[Request interrupted by user]"}], interruptedMessageId="msg_1")

    events = facts_of(fake_claude, s).events

    assert [(e.id, e.kind, e.name) for e in events] == [(stop["uuid"], "interrupt", "tool")]


def test_agent_events_belong_to_the_parent_session(fake_claude):
    s = fake_claude.session()
    agent = s.subagent()
    stop = agent.interrupt(T, tool=True)

    [event] = facts_of(fake_claude, agent).events

    assert (event.id, event.kind, event.name, event.session_id, event.agent_kind) == (
        stop["uuid"], "interrupt", "tool", s.session_id, "subagent")


def test_event_records_with_odd_fields_keep_what_they_can(fake_claude):
    s = fake_claude.session()
    s.system("compact_boundary", T)
    s.system("turn_duration", T, durationMs="slow")
    s.system("compact_boundary", T, compactMetadata={"trigger": ["auto"], "preTokens": "many", "postTokens": 1.5})
    s.attachment(T, type="hook_non_blocking_error")
    s.raw({"type": "pr-link", "sessionId": s.session_id, "prNumber": "7", "prRepository": "org/repo"})
    s.raw({"type": "pr-link", "sessionId": s.session_id, "prNumber": 7})
    raw_user(s, T, {"text": "content of an odd shape"})
    raw_user(s, T, [{"type": "text", "text": 5}, "not a block", {"type": "text"}])
    s.raw({"type": "system", "subtype": ["turn_duration"], "durationMs": 5})

    facts = facts_of(fake_claude, s)

    assert [(e.kind, e.name, e.value, e.detail) for e in facts.events] == [
        ("compaction", None, None, None), ("turn", None, None, None), ("compaction", None, None, None),
        ("hook_error", None, None, None)]
