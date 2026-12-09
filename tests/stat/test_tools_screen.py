"""`ccs stat tools`: the calls of each tool with their errors and the calls refused permission, the MCP servers, the
skills, the subagents by type, the workflow runs with their agents, tokens and cost, --json and --csv with the numbers
of the screen, and the screen from 60 to 120 columns and in 24 rows. The empty state is tested with `ccs stat code`'s in
test_code.py."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from datetime import UTC, datetime

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from builders import FakeClaude
from ccs.stat.cli import main
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money, total_cost
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.tools import ToolRow, ToolsView, WorkflowRow, build_tools
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.tools import render_tools
from ccs.stat.render.theme import get_theme
from ccs.stat.text import REPLACEMENT

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
DARK = get_theme("dark")


def at(month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def last(name: str):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def bash(command: str) -> tuple[str, dict]:
    return "Bash", {"command": command}


def draw(view: ToolsView, width: int, *, compact: bool = False) -> str:
    """What a pipe or a NO_COLOR terminal of `width` columns shows."""
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_tools(view, DARK, width=width, compact=compact))
    return console.export_text()


def line_of(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


def answer(writer, ids: list[str], outcomes: list[bool | None], *, denials: dict[int, str] | None = None) -> None:
    """A result for each call: an error (True) or not (False); None leaves the call without one. A call in
    `denials` is refused permission of that kind, as Claude Code reports it: an error that the person or a rule
    rejected."""
    denials = denials or {}
    for n, (tool_use_id, error) in enumerate(zip(ids, outcomes, strict=True)):
        if error is None:
            continue
        denied = denials.get(n)
        writer.tool_result(at(12, 1, 9, 1, n), tool_use_id, is_error=error or denied is not None, denial=denied,
                           decision=("reject", "user_reject") if denied else ("accept", "config"))


def mcp_calls(fake: FakeClaude) -> None:
    """Six MCP calls on two servers and two Bash calls, on Dec 1. github: get_issue three times (one error) and
    create_pr once; idea: build_project twice, one an error and one never answered. Both Bash calls fail, the second
    refused by the person."""
    s = fake.session("/work/alpha", "s1")
    s.prompt(at(12, 1, 9))
    ids = s.assistant(at(12, 1, 9), output=1_000, tool_uses=[
        ("mcp__github__get_issue", {"number": 1}), ("mcp__github__get_issue", {"number": 2}),
        ("mcp__github__get_issue", {"number": 3}), ("mcp__github__create_pr", {"title": "x"}),
        ("mcp__idea__build_project", {}), ("mcp__idea__build_project", {}), bash("pytest -q"), bash("rm -rf /tmp/x")])
    answer(s, ids, [False, True, False, False, True, None, True, True], denials={7: "user-rejected"})


@pytest.fixture
def archive(tmp_path):
    """archive(build) → an archive synced from a fake Claude Code folder that build(fake) filled; closed after the
    test."""
    opened: list[Store] = []

    def make(build) -> Store:
        fake = FakeClaude(tmp_path / f"claude-{len(opened)}")
        build(fake)
        store = Store.open(tmp_path / f"archive-{len(opened)}.db")
        opened.append(store)
        sync(store, fake.root, workers=1)
        return store

    yield make
    for store in opened:
        store.close()


@pytest.fixture
def run(monkeypatch, capsys):
    """run(*flags) → (exit code, stdout, stderr) of `ccs stat tools` at 80 columns without colour, in UTC, at noon UTC
    on Wednesday, Dec 2, 2026."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def go(*flags: str) -> tuple[int, str, str]:
        code = main(["tools", "--tz", "UTC", "--color", "never", "--width", "80", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return go


# The numbers


def test_mcp_error_rates_per_server(archive):
    view = build_tools(Dataset.load(archive(mcp_calls), last("7d"), PRICES, with_previous=False))

    # A call without a result has no outcome: the rate counts the calls with one.
    assert view.mcp_servers == [ToolRow("github", calls=4, errors=1, error_rate=0.25, denials=0),
                                ToolRow("idea", calls=2, errors=1, error_rate=1.0, denials=0)]
    assert view.mcp_total == ToolRow("MCP", calls=6, errors=2, error_rate=pytest.approx(2 / 5), denials=0)
    # Each MCP tool under its own name as well, the most called first, then by name.
    assert view.tools == [ToolRow("mcp__github__get_issue", 3, 1, pytest.approx(1 / 3), 0),
                          ToolRow("Bash", 2, 2, 1.0, 1),
                          ToolRow("mcp__idea__build_project", 2, 1, 1.0, 0),
                          ToolRow("mcp__github__create_pr", 1, 0, 0.0, 0)]
    assert view.total == ToolRow("all", calls=8, errors=4, error_rate=pytest.approx(4 / 7), denials=1)
    assert view.denials_by_kind == {"user-rejected": 1}
    assert not view.empty


def test_workflow_runs_group_agents_tokens_and_cost(archive):
    def build(fake: FakeClaude) -> None:
        s1 = fake.session("/work/alpha", "s1")
        s1.prompt(at(12, 1, 9))
        s1.assistant(at(12, 1, 9), output=10_000)  # the main thread is no run
        first = s1.workflow("wf_aaa")
        first.task_prompt(at(12, 1, 10))
        first.assistant(at(12, 1, 10), output=100_000, read=50_000)
        first.assistant(at(12, 1, 10, 5), output=50_000)
        second = s1.workflow("wf_aaa")  # another agent of the same run
        second.task_prompt(at(12, 1, 10, 1))
        second.assistant(at(12, 1, 10, 2), model="claude-sonnet-5-5", input=1_000, output=20_000)
        helper = s1.subagent("Explore")  # a subagent is no workflow
        helper.task_prompt(at(12, 1, 11))
        helper.assistant(at(12, 1, 11), output=5_000)
        s2 = fake.session("/work/beta", "s2")
        s2.prompt(at(12, 2, 8))
        s2.assistant(at(12, 2, 8), output=1_000)
        later = s2.workflow("wf_bbb")
        later.task_prompt(at(12, 2, 9))
        later.assistant(at(12, 2, 9), model="claude-future-9", output=1_000)  # no price: a lower bound

    ds = Dataset.load(archive(build), last("7d"), PRICES, with_previous=False)
    view = build_tools(ds)

    first = (PRICES.cost("claude-opus-5-5", input=0, output=100_000, cache_write_5m=0, cache_write_1h=0,
                         cache_read=50_000)
             + PRICES.cost("claude-opus-5-5", input=0, output=50_000, cache_write_5m=0, cache_write_1h=0,
                           cache_read=0)
             + PRICES.cost("claude-sonnet-5-5", input=1_000, output=20_000, cache_write_5m=0, cache_write_1h=0,
                           cache_read=0))
    assert view.workflows == [  # in the order they started: at their first response
        WorkflowRow("wf_aaa", agents=2, tokens=221_000, cost=Money(pytest.approx(first), False), started=at(12, 1, 10)),
        WorkflowRow("wf_bbb", agents=1, tokens=1_000, cost=Money(0.0, True), started=at(12, 2, 9)),
    ]
    assert view.workflows[0].cost == total_cost(m for m in ds.msgs if m.run_id == "wf_aaa")
    assert view.agent_types == [("Explore", 1)]  # the workflow agents are counted in their runs


def test_skills_subagent_types_and_denials_are_counted(archive):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 9))
        ids = s.assistant(at(12, 1, 9), output=1_000, tool_uses=[
            ("Skill", {"skill": "tdd"}), ("Skill", {"skill": "tdd"}), ("Skill", {"skill": "plans"}), ("Skill", {}),
            bash("rm -rf a"), bash("rm -rf b"), bash("rm -rf c"), ("Write", {"file_path": "/etc/x", "content": "x"})])
        answer(s, ids, [False] * 8,
               denials={4: "user-rejected", 5: "automode-blocked", 6: "user-rejected", 7: "permission-rule"})
        for agent_type in ("Explore", "code-reviewer", "Explore"):
            agent = s.subagent(agent_type)
            agent.task_prompt(at(12, 1, 10))
            agent.assistant(at(12, 1, 10), output=1_000)
            agent.assistant(at(12, 1, 10, 1), output=1_000)  # one agent, however many responses
        s.workflow("wf_x", agent_type="Explore").assistant(at(12, 1, 11), output=1_000)  # in its run, not here

    view = build_tools(Dataset.load(archive(build), last("7d"), PRICES, with_previous=False))

    assert view.skills == [("tdd", 2), ("(unknown)", 1), ("plans", 1)]  # most runs first, then by name
    assert view.agent_types == [("Explore", 2), ("code-reviewer", 1)]
    assert view.denials_by_kind == {"user-rejected": 2, "automode-blocked": 1, "permission-rule": 1}
    assert [(row.name, row.calls, row.errors, row.denials) for row in view.tools] == [
        ("Skill", 4, 0, 0), ("Bash", 3, 3, 3), ("Write", 1, 1, 1)]
    assert view.total.denials == 4
    screen = draw(view, 120)
    assert line_of(screen, "Calls · ") == ("Calls · 8 in 3 tools · 4 errors (50.0%) · 4 denied: user-rejected 2 · "
                                           "automode-blocked 1 · permission-rule 1")
    assert line_of(screen, "Skills · ") == "Skills · 4 calls · tdd 2 · (unknown) 1 · plans 1"
    assert line_of(screen, "Subagents · ") == "Subagents · 3 agents · Explore 2 · code-reviewer 1"
    assert line_of(screen, "MCP · ") == "MCP · none in this period"
    assert line_of(screen, "Workflows · ").startswith("Workflows · 1 run · 1 agent · ")


def test_lines_of_numbers_go_on_to_further_lines_and_cut_no_number_at_60_columns():
    """Two kinds of denial, six subagent types and a workflow line of 70 cells: at 60 columns each line of numbers
    goes on at a ' · ' under its first part, so every count is there whole. With --compact each keeps to one line,
    without the kinds of denial and the note of the runs left out, and a list ends in '· N more' for the items it
    leaves out, still cutting no number."""
    started = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    agents = ("general-purpose", "code-reviewer", "Explore", "Plan", "test-writer", "doc-writer")
    view = ToolsView(
        label="last 30 days (Nov 3 – Dec 2)", empty=False, total=ToolRow("ALL", 753, 25, 25 / 753, 11),
        tools=[ToolRow("Bash", 753, 25, 25 / 753, 11)], mcp_total=ToolRow("MCP", 0, 0, None, 0), mcp_servers=[],
        skills=[], agent_types=[(name, 7 - n) for n, name in enumerate(agents)],
        workflows=[WorkflowRow(f"wf_{n:03d}", 26, 1_784_000, Money(10.2875, False), started) for n in range(12)],
        denials_by_kind={"user-rejected": 8, "automode-blocked": 3})

    full, compact = draw(view, 60).splitlines(), draw(view, 60, compact=True).splitlines()

    assert [line.rstrip() for line in full if not line.startswith(("Tools", "cost", "Bash", "Tool", "─", "Started",
                                                                  "Dec 1", "MCP", "Skills"))] == [
        "Calls · 753 in 1 tool · 25 errors (3.3%)",
        "        11 denied: user-rejected 8 · automode-blocked 3",
        "Subagents · 27 agents · general-purpose 7 · code-reviewer 6",
        "            Explore 5 · Plan 4 · test-writer 3",
        "            doc-writer 2",
        "Workflows · 12 runs · 312 agents · 21.4M tokens · $123",
        "            the newest 5"]
    assert [line.rstrip() for line in compact if line.startswith(("Calls", "Subagents", "Workflows"))] == [
        "Calls · 753 in 1 tool · 25 errors (3.3%) · 11 denied",
        "Subagents · 27 agents · general-purpose 7 · 5 more",
        "Workflows · 12 runs · 312 agents · 21.4M tokens · $123"]
    for lines in (full, compact):
        assert max(cell_len(line) for line in lines) <= 60
        assert not any(re.search(r"[0-9]…", line) for line in lines), lines


def test_names_from_transcripts_reach_the_screen_without_control_characters(archive):
    esc, bel = chr(27), chr(7)

    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 9))
        ids = s.assistant(at(12, 1, 9), output=1_000, tool_uses=[("Skill", {"skill": f"evil{esc}]0;title{bel}"}),
                                                                  bash("rm -rf x")])
        answer(s, ids, [False, False], denials={1: f"user-{esc}[31mrejected"})
        s.subagent(f"agent{esc}[2J").assistant(at(12, 1, 10), output=1_000)

    screen = draw(build_tools(Dataset.load(archive(build), last("7d"), PRICES, with_previous=False)), 120)

    assert esc not in screen and bel not in screen
    assert f"user-{REPLACEMENT}[31mrejected" in line_of(screen, "Calls · ")
    assert f"evil{REPLACEMENT}]0;title{REPLACEMENT}" in line_of(screen, "Skills · ")
    assert f"agent{REPLACEMENT}[2J" in line_of(screen, "Subagents · ")


# The command


def test_tools_json_and_csv_carry_the_numbers_of_the_screen(fake_claude, run):
    mcp_calls(fake_claude)
    flow = fake_claude.session("/work/alpha", "s2").workflow("wf_123")
    flow.task_prompt(at(12, 2, 9))
    flow.assistant(at(12, 2, 9, 30), output=100_000)  # $2.00

    code, screen, err = run("--period", "7d")
    doc = json.loads(run("--period", "7d", "--json")[1])

    assert (code, err) == (0, "")
    assert (doc["schema_version"], doc["label"], doc["empty"]) == (1, "last 7 days (Nov 26 – Dec 2)", False)
    assert doc["total"] == {"name": "all", "calls": 8, "errors": 4, "error_rate": pytest.approx(4 / 7), "denials": 1}
    assert doc["mcp_servers"][0] == {"name": "github", "calls": 4, "errors": 1, "error_rate": 0.25, "denials": 0}
    assert doc["tools"][1] == {"name": "Bash", "calls": 2, "errors": 2, "error_rate": 1.0, "denials": 1}
    assert doc["workflows"] == [{"run_id": "wf_123", "agents": 1, "tokens": 100_000,
                                 "cost": {"usd": pytest.approx(2.0), "partial": False},
                                 "started": "2026-12-02T09:30:00+00:00"}]
    assert (doc["skills"], doc["agent_types"], doc["denials_by_kind"]) == ([], [], {"user-rejected": 1})

    lines = screen.splitlines()
    assert lines[0] == "Tools · last 7 days (Nov 26 – Dec 2) · cost = API-equivalent at list price"
    assert line_of(screen, "Calls · ") == "Calls · 8 in 4 tools · 4 errors (57.1%) · 1 denied (user-rejected)"
    assert line_of(screen, "Bash ").split() == ["Bash", "2", "█████▍", "2", "100.0%", "1"]  # 2 of 3 calls
    assert line_of(screen, "MCP · ") == "MCP · 6 calls · 2 servers · 2 errors (40.0%)"
    assert line_of(screen, "github ").split() == ["github", "4", "████████", "1", "25.0%", "0"]
    assert line_of(screen, "idea ").split() == ["idea", "2", "████", "1", "100.0%", "0"]
    assert line_of(screen, "Skills · ") == "Skills · none in this period"
    assert line_of(screen, "Subagents · ") == "Subagents · none in this period"
    assert line_of(screen, "Workflows · ") == "Workflows · 1 run · 1 agent · 100K tokens · $2.00"
    assert line_of(screen, "Dec 2 09:30").split() == ["Dec", "2", "09:30", "wf_123", "1", "100K", "$2.00",
                                                      "████████"]

    rows = run("--period", "7d", "--csv")[1].splitlines()
    assert rows[0] == "name,calls,errors,error_rate,denials"
    assert rows[1:3] == ["mcp__github__get_issue,3,1,0.3333333333333333,0", "Bash,2,2,1.0,1"]
    assert len(rows) == 5  # every tool, the MCP tools among them


def test_the_tools_model_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.tools, ccs.stat.commands.tools; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The screen


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> ToolsView:
    """The demo's last 30 days to Dec 2, 2026, in UTC; the folders are the fixture's own."""
    root = tmp_path_factory.mktemp("tools-demo")
    make_demo(root / "claude", today=NOW.date())
    store = Store.open(root / "archive.db")
    try:
        sync(store, root / "claude", workers=1)
        view = build_tools(Dataset.load(store, last("30d"), PRICES, with_previous=False))
    finally:
        store.close()
    return view


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_tools_screen_renders_at_60_80_100_120_columns(demo, golden, width):
    text = draw(demo, width)

    golden(f"tools_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width  # golden() ignores trailing spaces, so check the width
    assert len(lines) <= 40
    assert "API-equivalent at list price" in text
    assert demo.workflows and demo.mcp_servers and demo.agent_types  # the demo has every part but skills


def test_tools_screen_with_compact_fits_a_24_row_terminal(demo, golden):
    golden("tools_compact_80", draw(demo, 80, compact=True))
    for width in (60, 80, 100, 120):
        lines = draw(demo, width, compact=True).splitlines()
        assert len(lines) <= 24, width
        assert max(cell_len(line) for line in lines) <= width, width
        assert lines[0].startswith("Tools · ") and lines[0].endswith(" · cost = API-equivalent at list price")
