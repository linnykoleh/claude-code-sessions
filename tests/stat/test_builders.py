from __future__ import annotations

import json
from datetime import UTC, datetime

from builders import FakeClaude, encode_project

T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_builder_writes_one_line_per_content_block_with_same_usage(fake_claude):
    s = fake_claude.session("/work/alpha")
    ids = s.assistant(T, input=5, output=100, cw5=10, cw1h=20, read=1000, blocks=("thinking", "text"),
                      tool_uses=[("Bash", {"command": "ls"})])
    records = lines(s.path)
    assert len(records) == 3
    assert len(ids) == 1
    assert len({r["message"]["id"] for r in records}) == 1
    assert all(r["message"]["usage"] == records[0]["message"]["usage"] for r in records)
    usage = records[0]["message"]["usage"]
    assert usage["cache_creation_input_tokens"] == 30
    assert usage["cache_creation"] == {"ephemeral_1h_input_tokens": 20, "ephemeral_5m_input_tokens": 10}
    assert s.path.parent.name == encode_project("/work/alpha")


def test_builder_subagent_files_have_meta_json(fake_claude):
    s = fake_claude.session("/work/alpha")
    agent = s.subagent("Explore")
    agent.task_prompt(T)
    assert agent.path.parent == s.path.parent / s.session_id / "subagents"
    meta = json.loads(agent.path.with_suffix(".meta.json").read_text())
    assert meta["agentType"] == "Explore"
    wf = s.workflow("wf_abc")
    wf.assistant(T, output=1)
    assert wf.path.parent.name == "wf_abc"
    assert wf.path.parent.parent.name == "workflows"
    assert all(r["isSidechain"] for r in lines(wf.path))


def test_same_calls_give_the_same_files(tmp_path):
    def build(root):
        fake = FakeClaude(root)
        s = fake.session("/work/alpha")
        s.prompt(T)
        s.assistant(T, output=3)
        return s.path.read_text()

    assert build(tmp_path / "a") == build(tmp_path / "b")


def test_api_error_is_a_synthetic_429_with_its_window(fake_claude):
    s = fake_claude.session()
    record = s.api_error(T, window="seven_day")
    assert record["message"]["model"] == "<synthetic>"
    assert record["apiErrorStatus"] == 429
    assert record["quotaLimits"]["rateLimitType"] == "seven_day"
