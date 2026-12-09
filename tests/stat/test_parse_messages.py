"""Parsing one transcript into facts: responses, 429s, prompts, sessions and cost-state (spec §6.4)."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta

from builders import usage
from ccs.stat.ingest import parse
from ccs.stat.ingest.discover import discover
from ccs.stat.ingest.parse import parse_file

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def facts_of(fake, writer):
    tf = next(tf for tf in discover(fake.root) if tf.path == writer.path)
    return parse_file(tf)


def raw_assistant(s, at, mid, u, *, model="claude-opus-5-5", **fields):
    record = s.base(at, "assistant")
    record["message"] = {"model": model, "id": mid, "type": "message", "role": "assistant",
                         "content": [{"type": "text", "text": "Done."}], "stop_reason": "end_turn", "usage": u}
    record.update(fields)
    return s.raw(record)


def raw_user(s, at, content, **fields):
    record = s.base(at, "user")
    record["message"] = {"role": "user", "content": content}
    record.update(fields)
    return s.raw(record)


def test_one_response_split_into_blocks_counts_once(fake_claude):
    s = fake_claude.session("/work/alpha")
    s.assistant(T, model="claude-opus-5-5", input=5, output=100, cw5=10, cw1h=20, read=1000, thinking=40,
                blocks=("thinking", "text"), tool_uses=[("Bash", {"command": "ls"})], effort="max",
                cache_ttl="1h", message_id="msg_one", request_id="req_one")

    facts = facts_of(fake_claude, s)

    assert len(facts.messages) == 1
    m = facts.messages[0]
    assert (m.id, m.request_id, m.session_id, m.model, m.ts) == ("msg_one", "req_one", s.session_id,
                                                                 "claude-opus-5-5", T.timestamp())
    assert (m.input, m.output, m.cache_write_5m, m.cache_write_1h, m.cache_read, m.thinking) == (5, 100, 10, 20,
                                                                                                 1000, 40)
    assert (m.agent_kind, m.agent_id, m.agent_type, m.run_id, m.is_extra) == ("main", None, None, None, 0)
    assert (m.speed, m.geo, m.effort, m.cache_ttl, m.stop_reason) == ("standard", "global", "max", 3600, "tool_use")
    assert (m.web_search, m.web_fetch, m.context) == (0, 0, 5 + 30 + 1000)
    assert facts.end_offset == s.path.stat().st_size


def test_streamed_copies_of_a_response_keep_the_line_with_more_output(fake_claude):
    s = fake_claude.session()
    for output in (3, 50, 10):
        s.assistant(T, output=output, message_id="msg_stream")

    facts = facts_of(fake_claude, s)

    assert [(m.id, m.output) for m in facts.messages] == [("msg_stream", 50)]


def test_cache_writes_split_into_5m_and_1h(fake_claude):
    s = fake_claude.session()
    s.assistant(T, input=3, output=7, cw5=100, cw1h=40, read=1000, message_id="msg_both", cache_ttl="5m")
    capped = usage(input=2, cw1h=500)
    capped["cache_creation_input_tokens"] = 200  # 1h writes never exceed all writes
    raw_assistant(s, T, "msg_capped", capped)
    legacy = usage(input=1, cw5=60)
    del legacy["cache_creation"]  # no split: every write is a 5-minute write
    raw_assistant(s, T, "msg_legacy", legacy)

    facts = facts_of(fake_claude, s)

    rows = {m.id: (m.cache_write_5m, m.cache_write_1h, m.context, m.cache_ttl) for m in facts.messages}
    assert rows == {
        "msg_both": (100, 40, 3 + 140 + 1000, 300),
        "msg_capped": (0, 200, 2 + 200, None),
        "msg_legacy": (60, 0, 1 + 60, None),
    }


def test_synthetic_messages_are_not_counted(fake_claude):
    s = fake_claude.session()
    s.assistant(T, model="<synthetic>", output=0)
    raw_assistant(s, T, None, usage(output=5))
    s.assistant(T, output=4, message_id="msg_real")

    facts = facts_of(fake_claude, s)

    assert [m.id for m in facts.messages] == ["msg_real"]
    assert facts.events == []


def test_rate_limit_error_becomes_api_error_event_with_window(fake_claude):
    s = fake_claude.session()
    five = s.api_error(T, window="five_hour")
    week = s.api_error(T + MIN, window="seven_day")
    server = s.api_error(T + 2 * MIN, status=500, window=None)
    record = s.base(T + 3 * MIN, "assistant")
    record["message"] = {"id": "e1", "model": "<synthetic>", "role": "assistant", "type": "message",
                         "usage": usage(), "content": [{"type": "text", "text": "API Error"}]}
    record.update(isApiErrorMessage=True, apiErrorStatus=429, error="rate_limit",
                  apiErrorParams={"rate_limit_info": {"rateLimitType": "seven_day"}})
    params = s.raw(record)
    agent = s.subagent()
    agent.api_error(T + 4 * MIN)

    facts = facts_of(fake_claude, s)

    assert facts.messages == []
    assert [(e.id, e.kind, e.name, e.value, e.detail) for e in facts.events] == [
        (five["uuid"], "api_error", "429", 429, "five_hour"),
        (week["uuid"], "api_error", "429", 429, "seven_day"),
        (server["uuid"], "api_error", "500", 500, "server_error"),
        (params["uuid"], "api_error", "429", 429, "seven_day"),
    ]
    first = facts.events[0]
    assert (first.session_id, first.agent_kind, first.ts) == (s.session_id, "main", T.timestamp())
    [from_agent] = facts_of(fake_claude, agent).events
    assert (from_agent.session_id, from_agent.agent_kind, from_agent.detail) == (s.session_id, "subagent",
                                                                                 "five_hour")


def test_human_prompts_are_detected_by_origin_and_fallback(fake_claude):
    s = fake_claude.session()
    typed = s.prompt(T, "fix the bug", permission_mode="plan")
    accepted = s.prompt(T + MIN, source="suggestion_accepted")
    pasted = s.prompt(T + 2 * MIN, image=True)
    no_origin = s.prompt(T + 3 * MIN, "a prompt from a version that wrote no origin", origin=False)
    s.prompt(T + 4 * MIN, "<local-command-stdout>ok</local-command-stdout>", origin=False)
    raw_user(s, T + 5 * MIN, "plain text, but meta", isMeta=True)
    raw_user(s, T + 6 * MIN, "a notification", origin={"kind": "task-notification"})
    raw_user(s, T + 7 * MIN, [{"type": "text", "text": "blocks without origin"}])
    s.tool_result(T + 8 * MIN, "toolu_1")
    raw_user(s, T + 9 * MIN, [{"type": "tool_result", "tool_use_id": "toolu_2", "content": "ok"}],
             origin={"kind": "human"})
    raw_user(s, T + 10 * MIN, "a task in an old main file that held its sidechains", isSidechain=True)
    raw_user(s, T + 11 * MIN, "This session is being continued from a previous conversation", isCompactSummary=True)

    facts = facts_of(fake_claude, s)

    assert [(p.uuid, p.source, p.permission_mode, p.has_image) for p in facts.prompts] == [
        (typed["uuid"], "typed", "plan", False),
        (accepted["uuid"], "suggestion_accepted", "default", False),
        (pasted["uuid"], "typed", "default", True),
        (no_origin["uuid"], "unknown", None, False),
    ]
    assert [p.ts for p in facts.prompts] == [(T + n * MIN).timestamp() for n in range(4)]
    assert {p.session_id for p in facts.prompts} == {s.session_id}


def test_subagent_task_prompt_is_not_a_human_prompt(fake_claude):
    s = fake_claude.session()
    s.prompt(T)
    agent = s.subagent()
    agent.task_prompt(T, "do the task")
    agent.prompt(T, "even a line marked human")
    raw_user(agent, T, "and one that is not marked a sidechain", origin={"kind": "human"}, isSidechain=False)
    flow = s.workflow()
    flow.task_prompt(T)

    assert len(facts_of(fake_claude, s).prompts) == 1
    assert facts_of(fake_claude, agent).prompts == []
    assert facts_of(fake_claude, flow).prompts == []


def test_interrupt_and_slash_lines_are_not_prompts(fake_claude):
    s = fake_claude.session()
    s.slash(T, "/model")
    s.interrupt(T + MIN)
    s.interrupt(T + 2 * MIN, tool=True)
    raw_user(s, T + 3 * MIN, "[Request interrupted by user]")
    real = s.prompt(T + 4 * MIN, "the real one")

    facts = facts_of(fake_claude, s)

    assert [p.uuid for p in facts.prompts] == [real["uuid"]]


def test_titles_prefer_custom_over_ai_and_last_wins(fake_claude):
    s = fake_claude.session()
    s.prompt(T)
    for text, custom in (("ai one", False), ("custom one", True), ("ai two", False), ("custom two", True),
                         ("ai three", False)):
        s.title(text, custom=custom)
    s.agent_name("reviewer")
    plain = fake_claude.session()
    plain.prompt(T)
    plain.title("first")
    plain.title("second")

    session = facts_of(fake_claude, s).sessions[s.session_id]
    other = facts_of(fake_claude, plain).sessions[plain.session_id]

    assert (session.title, session.title_source, session.agent_name) == ("custom two", "custom", "reviewer")
    assert (other.title, other.title_source, other.agent_name) == ("second", "ai", None)


def test_session_cwd_is_first_by_time_even_if_records_are_out_of_order(fake_claude):
    s = fake_claude.session("/work/alpha", version="2.1.334")
    s.prompt(T + 10 * MIN, cwd="/work/alpha/later")
    s.pr_link(T + 20 * MIN, "org/repo", 7)  # the newest record has no version
    s.version = "2.1.335"
    s.assistant(T + 15 * MIN, output=1)  # the newest record that has one
    s.version, s.branch = "2.1.333", "feature"
    s.prompt(T, cwd="/work/alpha")  # the oldest record comes late
    s.branch, s.project = "", "/work/alpha/last"
    s.assistant(T + 5 * MIN, output=1)  # the last record written

    session = facts_of(fake_claude, s).sessions[s.session_id]

    assert session.cwd == "/work/alpha"
    assert (session.first_ts, session.last_ts) == (T.timestamp(), (T + 20 * MIN).timestamp())
    assert session.version == "2.1.335"
    assert session.branches == {"main", "feature"}
    assert session.entrypoint == "cli"


def test_last_cost_state_in_file_wins(fake_claude):
    s = fake_claude.session()
    s.prompt(T)
    start_ms = int(T.timestamp() * 1000)
    s.cost_state(1.0, lines=(1, 2), start_time=start_ms)
    s.cost_state(2.5, lines=(10, 3), start_time=start_ms,
                 model_usage={"claude-opus-5-5": {"inputTokens": 5, "costUSD": 2.5, "note": "no text kept"}})
    s.raw({"type": "cost-state", "sessionId": "another-session", "totalCostUSD": 0.5})

    facts = facts_of(fake_claude, s)

    assert set(facts.cost_states) == {s.session_id, "another-session"}
    c = facts.cost_states[s.session_id]
    assert (c.session_id, c.total_cost, c.lines_added, c.lines_removed) == (s.session_id, 2.5, 10, 3)
    assert (c.start_time, c.duration_ms, c.api_duration_ms, c.unknown_model_cost) == (T.timestamp(), 0, 0, False)
    assert json.loads(c.model_usage) == {"claude-opus-5-5": {"inputTokens": 5, "costUSD": 2.5}}


def test_unknown_record_types_are_ignored(fake_claude):
    s = fake_claude.session()
    hello = s.prompt(T, "hello")
    s.raw({"type": "brand-new-kind", "sessionId": s.session_id, "payload": {"a": [1, 2]}})
    s.raw({"type": ["assistant"], "sessionId": ["not", "a", "string"], "timestamp": "2026-11-20T10:00:00Z"})
    s.raw({"type": "assistant", "message": "not an object"})
    s.raw({"type": "assistant", "message": {"id": "msg_odd", "model": "claude-opus-5-5", "usage": [1, 2]}})
    s.raw({"type": "assistant", "timestamp": 12345, "effort": ["x"], "promptCacheRequested": {"ttl": 1},
           "message": {"id": "msg_new", "model": "claude-next-9", "usage": {"output_tokens": 2, "new": {}}}})
    s.raw({"type": "ai-title", "aiTitle": {"nested": True}, "sessionId": s.session_id})
    s.raw({"type": "user", "message": {"content": 5}, "origin": {"kind": "human"}})
    s.raw_text('[1, 2, 3]\n"just a string"\n')
    s.assistant(T + MIN, output=3, message_id="msg_ok")

    facts = facts_of(fake_claude, s)

    assert [p.uuid for p in facts.prompts] == [hello["uuid"]]
    rows = {m.id: (m.model, m.output, m.ts, m.effort, m.cache_ttl) for m in facts.messages}
    assert rows == {
        "msg_odd": ("claude-opus-5-5", 0, None, None, None),
        "msg_new": ("claude-next-9", 2, None, None, None),
        "msg_ok": ("claude-opus-5-5", 3, (T + MIN).timestamp(), "high", 3600),
    }
    assert set(facts.sessions) == {s.session_id}
    assert facts.sessions[s.session_id].title is None
    assert (facts.events, facts.cost_states) == ([], {})


def test_extra_iterations_become_extra_rows_with_own_model(fake_claude):
    s = fake_claude.session()
    first = {"type": "message", "input_tokens": 5, "output_tokens": 10, "cache_read_input_tokens": 100,
             "cache_creation_input_tokens": 30,
             "cache_creation": {"ephemeral_1h_input_tokens": 20, "ephemeral_5m_input_tokens": 10}}
    advisor = {"type": "advisor_message", "model": "claude-fable-5-2", "input_tokens": 3, "output_tokens": 7,
               "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    second = {"type": "message", "input_tokens": 2, "output_tokens": 4, "cache_read_input_tokens": 50,
              "cache_creation_input_tokens": 0}
    s.assistant(T, model="claude-sonnet-5-5", input=7, output=14, cw5=10, cw1h=20, read=150, web_search=2,
                message_id="msg_it", request_id="req_it", iterations=[first, advisor, second])
    unnamed = {"type": "advisor_message", "input_tokens": 1, "output_tokens": 2}
    raw_assistant(s, T, "msg_adv", usage(input=5, output=10, iterations=[first, unnamed]),
                  model="claude-sonnet-5-5", advisorModel="claude-opus-5-5")

    facts = facts_of(fake_claude, s)

    rows = {m.id: (m.model, m.input, m.output, m.cache_write_5m, m.cache_write_1h, m.cache_read, m.context,
                   m.is_extra) for m in facts.messages}
    assert rows == {
        "msg_it": ("claude-sonnet-5-5", 5, 10, 10, 20, 100, 5 + 30 + 100, 0),
        "msg_it#1": ("claude-fable-5-2", 3, 7, 0, 0, 0, None, 1),
        "msg_it#2": ("claude-sonnet-5-5", 2, 4, 0, 0, 50, None, 1),
        "msg_adv": ("claude-sonnet-5-5", 5, 10, 10, 20, 100, 135, 0),
        "msg_adv#1": ("claude-opus-5-5", 1, 2, 0, 0, 0, None, 1),
    }
    by_id = {m.id: m for m in facts.messages}
    assert {by_id[i].request_id for i in ("msg_it", "msg_it#1", "msg_it#2")} == {"req_it"}
    assert [by_id[i].web_search for i in ("msg_it", "msg_it#1", "msg_it#2")] == [2, 0, 0]


def test_agent_responses_belong_to_the_parent_session(fake_claude):
    s = fake_claude.session()
    s.prompt(T)
    agent = s.subagent("Explore")
    agent.assistant(T, output=3, message_id="msg_sub")
    flow = s.workflow("wf_run1", agent_type="reviewer")
    flow.assistant(T, output=4, message_id="msg_wf")

    sub_facts = facts_of(fake_claude, agent)
    [sub] = sub_facts.messages
    [wf] = facts_of(fake_claude, flow).messages

    assert (sub.session_id, sub.agent_kind, sub.agent_id, sub.agent_type, sub.run_id) == (
        s.session_id, "subagent", agent.agent_id, "Explore", None)
    assert (wf.session_id, wf.agent_kind, wf.agent_id, wf.agent_type, wf.run_id) == (
        s.session_id, "workflow", flow.agent_id, "reviewer", "wf_run1")
    assert set(sub_facts.sessions) == {s.session_id}


def test_every_record_reaches_the_extractors_with_the_parse_state(fake_claude, monkeypatch):
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=1, blocks=("thinking", "text"))
    seen = []

    def spy(record, tf, state):
        seen.append((record["uuid"], tf.path, state.offset, state.pending, state.tf is tf))

    monkeypatch.setattr(parse, "EXTRACTORS", [*parse.EXTRACTORS, spy])

    facts = facts_of(fake_claude, s)

    lines = s.path.read_bytes().splitlines(keepends=True)
    ends = [sum(len(x) for x in lines[: n + 1]) for n in range(len(lines))]
    uuids = [json.loads(x)["uuid"] for x in lines]
    assert seen == [(u, s.path, end, {}, True) for u, end in zip(uuids, ends, strict=True)]
    assert len(facts.messages) == 1
    assert len(facts.prompts) == 1


# Imports each module first in a clean interpreter, then prints the order of the parser's functions.
_ORDER_PROBE = """
import importlib, sys
for first in sys.argv[1:]:
    for name in [m for m in sys.modules if m == "ccs.stat" or m.startswith("ccs.stat.")]:
        del sys.modules[name]
    importlib.import_module(first)
    parse = importlib.import_module("ccs.stat.ingest.parse")
    print(*(f"{f.__module__.rsplit('.', 1)[1]}.{f.__name__}" for f in (*parse.EXTRACTORS, *parse.FINISHERS)))
"""


def test_extractors_run_in_one_fixed_order_whichever_module_is_imported_first():
    firsts = [f"ccs.stat.ingest.{name}" for name in ("tools", "events", "fields", "parse", "store", "sync")]

    run = subprocess.run([sys.executable, "-c", _ORDER_PROBE, *firsts], capture_output=True, text=True, check=False)

    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == [
        "parse.extract_session parse.extract_response parse.extract_prompt parse.extract_cost_state "
        "tools.extract_tools events.extract_events tools.flush_pending"] * len(firsts)
