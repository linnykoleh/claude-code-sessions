"""The habit checks of spec §6.6 and the verdict that the overview shows: every check's good, watch, fix and N/A on
synthetic transcripts; each dimension's worst status with data; the results shown first (the worst problem of each
failing dimension, then strengths), A0 behind every other watch, and the rule that keeps a small problem out of them;
spend that never gives fix; a refusal that is never good; texts that fit the overview's column; a cache rebuilt
after a pause longer than the TTL its request asked for, in the main thread and in each agent; the checks of 0.2.0:
the agents' model (A5), the size of workflow runs (A6), the main thread's turns over 400K (B1), hook failures (D2),
the lines of CLAUDE.md and AGENTS.md, counted and never kept (B3), and interruptions, which never give fix (C3); the
rhythm of the work (F1) and the parallel sessions (F2) for information; muted checks; and the rules file with its
thresholds, texts and links."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from rich.cells import cell_len

from builders import FakeClaude, SessionWriter
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import ACTIVE_GAP_CAP, Money, active_spans, daily_metric, session_streams
from ccs.stat.metrics.checks import (
    DIMENSIONS,
    CheckResult,
    cost_per_active_day,
    load_rules,
    run_checks,
    run_info,
    verdict,
)
from ccs.stat.metrics.context import LONGER_TURN
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import Period, parse_period
from ccs.stat.metrics.tools import build_tools
from ccs.stat.pricing import PriceTable
from ccs.stat.render.fmt import fmt_tokens
from ccs.stat.render.verdict import FINDING_WIDTH

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PERIOD = parse_period(period="28d", since=None, until=None, now=NOW, tz=UTC, data_start=None)  # Nov 5 – Dec 2
HALF_YEAR = parse_period(period=None, since="2026-06-03", until="2026-12-02", now=NOW, tz=UTC, data_start=None)
FIRST = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)  # 10:00 on the first day of the period, a Thursday
PRICES = PriceTable.load()
CHECKS = ("L1", "A3", "L2", "A5", "A6", "B1", "C1", "D1", "D2", "B3", "E1", "C3", "A0", "A1",
          "A2")  # in the order of the dimensions, as in checks.toml
INFO = ("F1", "F2")  # figures for information, without a status
NO_FIX = {"A0", "C3"}  # the checks that never give fix
BOUNDS = {"below", "at_most", "above", "at_least"}
OPUS, SONNET, FABLE = "claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"
CODE = "/work/alpha/app.py"
README = "/work/alpha/README.md"

Build = Callable[["Usage"], None]


def reply(s: SessionWriter, when: datetime, *, effort: str | None = "high", output: int = 1_000, read: int = 95_000,
          cw1h: int = 5_000, cw5: int = 0, cache_ttl: str | None = "1h",
          tools: tuple[tuple[str, dict], ...] = ()) -> list[str]:
    """A reply of Opus 5.5 ($20 a million output tokens, $0.20 read from the cache, $8 written to it for an hour,
    $5 for 5 minutes). By default it costs $0.079 and reads 95% of its input from the cache."""
    return s.assistant(when, output=output, read=read, cw1h=cw1h, cw5=cw5, effort=effort, cache_ttl=cache_ttl,
                       tool_uses=tools)


def call(s: SessionWriter, when: datetime, tool: str, tool_input: dict, *, error: bool = False,
         denial: str | None = None, decision: tuple[str, str] | None = ("accept", "config")) -> None:
    """A reply that calls one tool, and the tool's result a second later."""
    (tool_id,) = reply(s, when, tools=((tool, tool_input),))
    s.tool_result(when + timedelta(seconds=1), tool_id, is_error=error or denial is not None, denial=denial,
                  decision=decision)


def edit(s: SessionWriter, when: datetime, path: str = CODE, *, error: bool = False, rejected: bool = False) -> None:
    call(s, when, "Edit", {"file_path": path, "old_string": "a\n", "new_string": "b\n"}, error=error,
         denial="user-rejected" if rejected else None,
         decision=("reject", "user_reject") if rejected else ("accept", "config"))


def bash(s: SessionWriter, when: datetime, command: str) -> None:
    call(s, when, "Bash", {"command": command})


class Usage:
    """A fake Claude Code folder for the four weeks of PERIOD. A session on the day before makes the transcripts
    cover all of it. Each session starts at 10:00 on a day of its own (from the 29th on, the days come round again)
    with a prompt and a reply."""

    def __init__(self, root: Path) -> None:
        self.fake = FakeClaude(root)
        before = self.fake.session("/work/before", "before")
        before.prompt(FIRST - timedelta(days=1))
        before.assistant(FIRST - timedelta(days=1), output=1_000)
        self.starts: dict[str, datetime] = {}

    def session(self, *, project: str = "/work/alpha", **first_reply: Any) -> SessionWriter:
        start = FIRST + timedelta(days=len(self.starts) % 28)
        s = self.fake.session(project, f"s{len(self.starts):03d}")
        self.starts[s.session_id] = start
        s.prompt(start)
        reply(s, start, **first_reply)
        return s

    def sessions(self, n: int, **first_reply: Any) -> list[SessionWriter]:
        return [self.session(**first_reply) for _ in range(n)]

    def at(self, s: SessionWriter, minutes: float) -> datetime:
        """`minutes` after the start of the session of `s`, which may be one of its agents."""
        return self.starts[s.session_id] + timedelta(minutes=minutes)


@pytest.fixture
def dataset(tmp_path) -> Iterator[Callable[..., Dataset]]:
    """dataset(build, period=PERIOD) → the Dataset of `period`, from a fake folder that build(usage) filled; the
    archives close after the test."""
    stores: list[Store] = []

    def load(build: Build, period: Period = PERIOD) -> Dataset:
        n = len(stores)
        usage = Usage(tmp_path / f"claude-{n}")
        build(usage)
        store = Store.open(tmp_path / f"archive-{n}.db")
        stores.append(store)
        sync(store, usage.fake.root, workers=1)
        return Dataset.load(store, period, PRICES, with_previous=False)

    yield load
    for store in stores:
        store.close()


def by_id(results: list[CheckResult]) -> dict[str, CheckResult]:
    return {result.id: result for result in results}


def finding(result: CheckResult) -> str:
    """What the overview prints of a result in its finding column."""
    return f"{result.title}: {result.value_text}"


# What each check gets to see


def limit_hits(five_hour: int, weekly: int, sessions: int = 10) -> Build:
    """Requests refused for a full 5-hour window in the first session and for a full weekly one in the second."""
    def build(u: Usage) -> None:
        first, second, *_ = u.sessions(sessions)
        for n in range(five_hour):
            first.api_error(u.at(first, 5 + n), window="five_hour")
        for n in range(weekly):
            second.api_error(u.at(second, 5 + n), window="seven_day")
    return build


def efforts(at_max: int, sessions: int = 10, effort: str | None = "high") -> Build:
    """Sessions of one reply each, all costing the same: the first `at_max` at max effort, the others at `effort`."""
    def build(u: Usage) -> None:
        for n in range(sessions):
            u.session(effort="max" if n < at_max else effort)
    return build


def after_edits(checked: int, sessions: int = 10) -> Build:
    """Sessions that edit code. The first `checked` run a test, lint or build after their last edit; of the others,
    every second one runs a test and then edits again. One more session edits only a README, which is no code."""
    commands = ("pytest -q", "ruff check .", "make build")

    def build(u: Usage) -> None:
        for n, s in enumerate(u.sessions(sessions)):
            edit(s, u.at(s, 1))
            if n < checked:
                bash(s, u.at(s, 2), commands[n % 3])
            elif n % 2:
                bash(s, u.at(s, 2), "pytest -q")
                edit(s, u.at(s, 3))
        docs = u.session()
        edit(docs, u.at(docs, 1), README)
    return build


def tool_errors(failed: int, edits: int = 30, *, server: tuple[int, int] = (0, 0), path: str = CODE,
                rejected: bool = True, name: str = "github") -> Build:
    """Ten sessions that edit `path` `edits` times, the first `failed` edits failing; one more edit the person
    rejected, which is no failure of the tool; and `server` = (calls, failures) of the MCP server `name`."""
    def build(u: Usage) -> None:
        sessions = u.sessions(10)
        for n in range(edits):
            s = sessions[n % 10]
            edit(s, u.at(s, 1 + n // 10), path, error=n < failed)
        if rejected:
            edit(sessions[0], u.at(sessions[0], 30), path, rejected=True)
        calls, failures = server
        for n in range(calls):
            s = sessions[n % 10]
            call(s, u.at(s, 40 + n // 10), f"mcp__{name}__get_issue", {"number": n}, error=n < failures)
    return build


def permission_prompts(manual: int, calls: int = 30, blocked: int = 0) -> Build:
    """Ten sessions that read files `calls` times: the person allowed the first `manual` reads by hand, auto mode
    blocked the next `blocked`, and the configuration allowed the rest."""
    def build(u: Usage) -> None:
        sessions = u.sessions(10)
        for n in range(calls):
            s = sessions[n % 10]
            when, read = u.at(s, 1 + n // 10), {"file_path": CODE}
            if n < manual:
                call(s, when, "Read", read, decision=("accept", "user_temporary"))
            elif n < manual + blocked:
                call(s, when, "Read", read, denial="automode-blocked", decision=None)
            else:
                call(s, when, "Read", read)
    return build


def spend(usd: float, sessions: int = 10) -> Build:
    """Sessions on days of their own, each with one reply that costs `usd` in Opus 5.5 output."""
    def build(u: Usage) -> None:
        u.sessions(sessions, output=round(usd / 20 * 1_000_000), read=0, cw1h=0)
    return build


def hits(share: float, *, five_minutes: bool = False) -> dict[str, int]:
    """The tokens of a reply that reads `share` of its 100K input from the cache and writes the rest to it."""
    read = round(share * 100_000)
    return {"read": read, "cw1h": 0 if five_minutes else 100_000 - read, "cw5": 100_000 - read if five_minutes else 0}


def cache_hits(main: float, agents: float | None = None, replies: int = 3) -> Build:
    """Ten sessions of `replies` replies that read the share `main` of their input from the cache; with `agents`,
    each session also runs a subagent of three replies that read that share."""
    def build(u: Usage) -> None:
        for _ in range(10):
            s = u.session(**hits(main))
            for k in range(1, replies):
                reply(s, u.at(s, k), **hits(main))
            if agents is not None:
                agent = s.subagent()
                agent.task_prompt(u.at(s, 10))
                for k in range(3):
                    reply(agent, u.at(s, 11 + k), cache_ttl="5m", **hits(agents, five_minutes=True))
    return build


def rebuilt(cold: int, *, pause: int = 90, times: int = 1, sessions: int = 10) -> Build:
    """Sessions of one reply; the first `times` of them come back after `pause` minutes to a reply that reads
    nothing from the cache and writes `cold` tokens to it for an hour."""
    def build(u: Usage) -> None:
        for s in u.sessions(sessions)[:times]:
            reply(s, u.at(s, pause), read=0, cw1h=cold)
    return build


def delegated(*models: str, sessions: int = 10) -> Build:
    """Sessions of one reply ($0.079); the first len(models) of them hand a task to a subagent that answers once
    with 10K tokens of output on its model: $0.20 on Opus 5.5, $0.10 on Sonnet 5.5, $0.40 on Fable 5.2."""
    def build(u: Usage) -> None:
        for s, model in zip(u.sessions(sessions), models, strict=False):
            agent = s.subagent()
            agent.task_prompt(u.at(s, 1))
            agent.assistant(u.at(s, 2), model=model, output=10_000, cache_ttl="5m")
    return build


def workflows(*runs: tuple[int, int], sessions: int = 10) -> Build:
    """Sessions of one reply; the first len(runs) of them run a workflow each, given as (its agents, the tokens of
    each agent's one reply, all of them output)."""
    def build(u: Usage) -> None:
        for n, (s, (agents, tokens)) in enumerate(zip(u.sessions(sessions), runs, strict=False)):
            for _ in range(agents):
                agent = s.workflow(f"wf_{n:03d}")
                agent.task_prompt(u.at(s, 1))
                agent.assistant(u.at(s, 2), output=tokens, cache_ttl="5m")
    return build


def long_turns(long: int, sessions: int = 10, *, agent: bool = False) -> Build:
    """Sessions of one reply ($0.079, 100K of context); the first `long` of them add a reply with 500K of context
    ($0.159): in the main thread, or with `agent` in a subagent's."""
    def build(u: Usage) -> None:
        for s in u.sessions(sessions)[:long]:
            thread = s
            if agent:
                thread = s.subagent()
                thread.task_prompt(u.at(s, 1))
            reply(thread, u.at(s, 2), read=495_000)
    return build


def hook_failures(failures: int, sessions: int = 10, *, events: tuple[str, ...] = ("PreToolUse",)) -> Build:
    """Sessions of one reply; a hook of the first one ends in a non-blocking error `failures` times, of `events` in
    turn."""
    def build(u: Usage) -> None:
        first, *_ = u.sessions(sessions)
        for n in range(failures):
            event = events[n % len(events)]
            first.attachment(u.at(first, 1 + n / 60), type="hook_non_blocking_error", hookName=f"{event}:Bash",
                             hookEvent=event, exitCode=1, durationMs=12)
    return build


def config_dir() -> Path:
    """Claude Code's own folder as ccs stat finds it: $CLAUDE_CONFIG_DIR, which conftest points at a tmp folder."""
    return Path(os.environ["CLAUDE_CONFIG_DIR"])


def lines(path: Path, count: int) -> Path:
    """A file of `count` lines at `path`, its folder made."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Run the tests before you commit.\n" * count, encoding="utf-8")
    return path


def instructions(project: int | None, user: int | None = None, *, sessions: int = 10) -> Build:
    """Sessions of one reply in a folder of their own, whose CLAUDE.md has `project` lines (None: it has none), and a
    CLAUDE.md of `user` lines in Claude Code's own folder."""
    def build(u: Usage) -> None:
        folder = u.fake.root.parent / "work" / "beta"
        folder.mkdir(parents=True, exist_ok=True)
        if project is not None:
            lines(folder / "CLAUDE.md", project)
        if user is not None:
            lines(config_dir() / "CLAUDE.md", user)
        u.sessions(sessions, project=str(folder))
    return build


def interruptions(*times: int, sessions: int = 10, agent: bool = False) -> Build:
    """Sessions of one prompt and one reply; the first len(times) of them are interrupted that many times, in their
    main thread or, with `agent`, in a subagent's."""
    def build(u: Usage) -> None:
        for s, count in zip(u.sessions(sessions), times, strict=False):
            thread = s
            if agent:
                thread = s.subagent()
                thread.task_prompt(u.at(s, 1))
            for n in range(count):
                thread.interrupt(u.at(s, 2 + n))
    return build


CASES = [
    ("L1", "good", limit_hits(0, 0), "none"),
    ("L1", "watch", limit_hits(3, 1), "1.0 a week"),  # 4 in 4 weeks; the advice splits them by window
    ("L1", "fix", limit_hits(15, 5), "5.0 a week"),
    ("L1", "na", limit_hits(15, 5, sessions=9), "not enough data"),  # fewer than 10 sessions
    ("A3", "good", efforts(0), "0% of usage"),
    ("A3", "watch", efforts(3), "30% of usage"),
    ("A3", "fix", efforts(6), "60% of usage"),
    ("A3", "na", efforts(6, sessions=9), "not enough data"),
    ("A3", "watch", efforts(3, effort=None), "30% of usage"),  # a reply that says no effort is usage all the same
    ("A3", "na", efforts(0, effort=None), "not enough data"),  # no reply says its effort
    ("C1", "good", after_edits(10), "100%"),
    ("C1", "watch", after_edits(5), "50%"),
    ("C1", "fix", after_edits(3), "30%"),
    ("C1", "na", after_edits(9, sessions=9), "not enough data"),  # the README session edits no code
    ("D1", "good", tool_errors(0), "edits 0%"),  # the rejected edit is no failure
    ("D1", "watch", tool_errors(1), "edits 3.3%"),
    ("D1", "fix", tool_errors(2), "edits 6.7%"),
    ("D1", "fix", tool_errors(0, server=(20, 3)), "edits 0%, MCP 15%"),  # the advice names the server
    ("D1", "na", tool_errors(0, edits=29), "not enough data"),  # nor does the rejected edit count as a call
    ("E1", "good", permission_prompts(0), "0 in 100 calls"),
    ("E1", "watch", permission_prompts(1, calls=50), "2.0 in 100 calls"),
    ("E1", "fix", permission_prompts(1, blocked=1), "6.7 in 100 calls"),
    ("E1", "na", permission_prompts(0, calls=29), "not enough data"),
    ("A0", "good", spend(1), "$1.00"),
    ("A0", "watch", spend(40), "$40.00"),
    ("A0", "na", spend(40, sessions=9), "not enough data"),
    ("A1", "good", cache_hits(0.95), "main 95%"),
    ("A1", "watch", cache_hits(0.85), "main 85%"),
    ("A1", "fix", cache_hits(0.95, agents=0.70), "main 95%, agents 70%"),
    ("A1", "na", cache_hits(0.95, replies=2), "not enough data"),  # 20 replies of the main thread, 30 needed
    ("A2", "good", rebuilt(30_000, pause=30), "0%"),  # back within the hour its requests keep the cache for
    ("A2", "watch", rebuilt(5_000), "4.6%"),  # $0.039 of the main thread's $0.85
    ("A2", "fix", rebuilt(30_000), "22%"),  # $0.234 of $1.05
    ("A2", "na", rebuilt(30_000, sessions=9), "not enough data"),
    # The agents' $1.30 is 62% of the usage, $0.60 of it on Opus: 46%.
    ("A5", "good", delegated(*[OPUS] * 3, *[SONNET] * 7), "46% top tier"),
    ("A5", "watch", delegated(*[OPUS] * 7, *[SONNET] * 3), "82% top tier"),
    ("A5", "fix", delegated(*[OPUS] * 10), "100% top tier"),
    ("A5", "fix", delegated(*[FABLE] * 10), "100% top tier"),  # Fable is of the top tier too
    ("A5", "na", delegated(SONNET), "agents 11% of usage"),  # $0.10 of $0.89: below 30%, no judging the agents
    ("A5", "na", delegated(*[OPUS] * 9, sessions=9), "not enough data"),
    ("A6", "good", workflows((3, 1_000), (25, 60_000)), "2 runs, none large"),  # 25 agents and 1.5M are no more
    ("A6", "watch", workflows((26, 1_000)), "1.0 large in 30 days"),  # one large run in the 28 days of PERIOD
    ("A6", "fix", workflows((26, 1_000), (2, 800_000), (30, 1_000)), "3.0 large in 30 days"),  # 1.6M tokens
    ("A6", "na", workflows(), "no workflow run"),
    ("A6", "na", workflows((26, 1_000), sessions=9), "not enough data"),
    ("B1", "good", long_turns(0), "0% of main thread"),
    ("B1", "good", long_turns(3, agent=True), "0% of main thread"),  # an agent works in a context of its own
    ("B1", "watch", long_turns(1), "17% of main thread"),  # $0.159 of $0.949
    ("B1", "fix", long_turns(3), "38% of main thread"),  # $0.477 of $1.267
    ("B1", "na", long_turns(3, sessions=9), "not enough data"),
    ("D2", "good", hook_failures(0), "none"),
    ("D2", "watch", hook_failures(5), "0.5 a session"),
    ("D2", "fix", hook_failures(50), "5.0 a session"),
    ("D2", "na", hook_failures(50, sessions=9), "not enough data"),
    ("B3", "good", instructions(145), "longest 145 lines"),
    ("B3", "good", instructions(200), "longest 200 lines"),
    ("B3", "watch", instructions(150, user=250), "longest 250 lines"),
    ("B3", "fix", instructions(450), "longest 450 lines"),
    ("B3", "na", instructions(None), "none found"),
    ("B3", "na", instructions(450, sessions=9), "not enough data"),
    ("C3", "good", interruptions(2, 2, 1), "no session with 3+"),
    ("C3", "good", interruptions(5, agent=True), "no session with 3+"),  # the agent's copy of an interruption
    ("C3", "watch", interruptions(3), "1 session with 3+"),
    ("C3", "watch", interruptions(*[5] * 10), "10 sessions with 3+"),  # never fix: a correction is no fault
    ("C3", "na", interruptions(3, sessions=9), "not enough data"),
]


@pytest.mark.parametrize(("check", "status", "build", "value"), CASES,
                         ids=[f"{check}-{status}-{n}" for n, (check, status, *_) in enumerate(CASES)])
def test_each_check_good_watch_fix_and_na(dataset, check, status, build, value):
    results = by_id(run_checks(dataset(build)))
    result = results[check]

    assert list(results) == list(CHECKS)
    assert (result.status, result.value_text) == (status, value)
    rule = load_rules()["checks"][check]
    assert (result.dimension, result.title, result.target_text, result.link) == (
        rule["dimension"], rule["title"], rule["target"], rule["link"])
    if status == "good":
        assert result.advice == rule["strength"]
    elif status == "na":
        assert (result.advice, result.impact) == ("", 0.0)
    else:
        assert result.advice
    assert 0.0 <= result.impact <= 1.0
    # Whatever the overview may show (a result with data) fits its finding column whole, without '…'.
    assert all(cell_len(finding(r)) <= FINDING_WIDTH for r in results.values() if r.status != "na"), [
        finding(r) for r in results.values() if r.status != "na"]


def test_finding_texts_fit_the_overview_column_and_the_advice_carries_the_detail(dataset):
    """L1 at a high rate keeps its split by window for the advice, and D1 names a long MCP server there too, so
    their texts stay short whatever the numbers and the names."""
    def busy(u: Usage) -> None:
        limit_hits(40, 17)(u)  # 14 a week: 10 for the 5-hour window, 4.2 for the weekly one
        tool_errors(0, server=(20, 3), name="plugin_playwright_playwright")(u)

    results = by_id(run_checks(dataset(busy)))
    rules = load_rules()["checks"]

    l1, d1 = results["L1"], results["D1"]
    assert (l1.status, l1.value_text, l1.advice) == ("fix", "14 a week", f"5h 10, weekly 4.2: {rules['L1']['advice']}")
    assert (d1.status, d1.value_text, d1.advice) == (
        "fix", "edits 0%, MCP 15%", "check plugin_playwright_playwright in /mcp, or use its CLI")
    assert all(cell_len(finding(r)) <= FINDING_WIDTH for r in results.values() if r.status != "na")


def test_a_status_judges_the_number_its_text_shows(dataset):
    """89.97% of the agents' input from the cache shows as 90%, which is good, and so is the result."""
    def build(u: Usage) -> None:
        for _ in range(10):
            s = u.session(**hits(0.95))
            for k in range(1, 3):
                reply(s, u.at(s, k), **hits(0.95))
            agent = s.subagent()
            agent.task_prompt(u.at(s, 10))
            for k in range(3):
                reply(agent, u.at(s, 11 + k), cache_ttl="5m", **hits(0.8997, five_minutes=True))

    result = by_id(run_checks(dataset(build)))["A1"]

    assert (result.status, result.value_text) == ("good", "main 95%, agents 90%")


def test_a_refusal_is_never_good_however_long_the_period(dataset):
    """One refusal in the 26 weeks of HALF_YEAR is 0.04 a week, which one decimal rounds to 0.0."""
    def build(u: Usage) -> None:
        early = u.fake.session("/work/early", "early")  # the transcripts cover the half year from its first day
        early.prompt(datetime(2026, 6, 3, 10, tzinfo=UTC))
        early.assistant(datetime(2026, 6, 3, 10, tzinfo=UTC), output=1_000)
        limit_hits(1, 0)(u)

    result = by_id(run_checks(dataset(build, HALF_YEAR)))["L1"]

    assert (result.status, result.value_text) == ("watch", "<0.1 a week")
    assert result.advice == f"5h <0.1: {load_rules()['checks']['L1']['advice']}"


def test_tool_errors_advise_on_the_part_that_fails(dataset):
    rules = load_rules()["checks"]["D1"]
    edits = by_id(run_checks(dataset(tool_errors(2))))["D1"]
    server = by_id(run_checks(dataset(tool_errors(0, server=(20, 3)))))["D1"]

    assert (edits.advice, server.advice) == (rules["edits"]["advice"], rules["mcp"]["advice"].format(server="github"))
    assert server.advice == "check github in /mcp, or use its CLI"


def test_a_session_counts_the_edits_and_checks_of_its_agents(dataset):
    def build(u: Usage) -> None:
        for n, s in enumerate(u.sessions(10)):
            agent = s.subagent()
            agent.task_prompt(u.at(s, 1))
            edit(agent, u.at(s, 2))
            bash(agent if n % 2 else s, u.at(s, 3), "pytest -q")

    assert by_id(run_checks(dataset(build)))["C1"].value_text == "100%"


def test_rebuild_after_idle_uses_ttl_of_the_request(dataset):
    def returns(ttl: str | None, pause: int) -> Build:
        def build(u: Usage) -> None:
            first, *_ = u.sessions(10)
            written = {"cw5": 30_000, "cw1h": 0} if ttl == "5m" else {"cw1h": 30_000}
            reply(first, u.at(first, pause), read=0, cache_ttl=ttl, **written)
        return build

    def status(ttl: str | None, pause: int) -> str:
        return by_id(run_checks(dataset(returns(ttl, pause))))["A2"].status

    assert status("5m", 30) == "fix"  # half an hour is longer than the 5 minutes the request asked for
    assert status("1h", 30) == "good"
    assert status(None, 30) == "good"  # a request that says nothing keeps the main thread's hour
    assert status(None, 90) == "fix"


def test_an_agent_at_work_does_not_shorten_the_pause_of_the_main_thread(dataset):
    def build(u: Usage) -> None:
        first, *_ = u.sessions(10)
        agent = first.subagent()
        agent.task_prompt(u.at(first, 1))
        for minute in range(5, 90, 10):
            reply(agent, u.at(first, minute), cache_ttl="5m", read=95_000, cw5=5_000, cw1h=0)
        reply(first, u.at(first, 90), read=0, cw1h=30_000)  # 90 minutes after the main thread's last reply

    assert by_id(run_checks(dataset(build)))["A2"].status == "fix"


def test_an_agent_whose_request_names_no_ttl_keeps_its_cache_five_minutes(dataset):
    def back_after(pause: int, *, agent: bool) -> Build:
        """The first session's main thread, or an agent of it, comes back after `pause` minutes to a request that
        names no TTL, reads nothing from the cache and writes 30K tokens to it for 5 minutes ($0.144 more than a
        read of them)."""
        def build(u: Usage) -> None:
            first, *_ = u.sessions(10)
            thread = first
            if agent:
                thread = first.subagent()
                thread.task_prompt(u.at(first, 1))
                reply(thread, u.at(first, 1), cache_ttl=None)
            reply(thread, u.at(first, 1 + pause), read=0, cw5=30_000, cw1h=0, cache_ttl=None)
        return build

    def a2(pause: int, *, agent: bool) -> tuple[str, str]:
        result = by_id(run_checks(dataset(back_after(pause, agent=agent))))["A2"]
        return result.status, result.value_text

    assert a2(9, agent=True) == ("fix", "18%")  # of the main thread's $0.79, without the agent's own cost
    assert a2(4, agent=True) == ("good", "0%")
    assert a2(9, agent=False) == ("good", "0%")  # the main thread keeps the hour


# The checks of 0.2.0


def test_the_agents_model_is_judged_once_they_spend_three_tenths_of_the_usage(dataset):
    """Three agents on Opus: $0.60 of $1.39, 43% of the usage, all of it on the top tier. One agent on Opus: $0.20
    of $0.99 is 20%, too little for its model to matter."""
    three = by_id(run_checks(dataset(delegated(*[OPUS] * 3))))["A5"]
    one = by_id(run_checks(dataset(delegated(OPUS))))["A5"]
    good = by_id(run_checks(dataset(delegated(*[OPUS] * 3, *[SONNET] * 7))))["A5"]

    assert (three.status, three.value_text, three.impact) == ("fix", "100% top tier", pytest.approx(0.6 / 1.39))
    assert (one.status, one.value_text, one.impact, one.advice) == ("na", "agents 20% of usage", 0.0, "")
    assert good.impact == pytest.approx(1.3 / 2.09)  # a good result is about all of the agents' usage
    assert load_rules()["checks"]["A5"]["families"] == ["opus", "fable", "mythos"]


def test_a_large_workflow_run_has_more_than_25_agents_or_1_5m_tokens(dataset):
    """The third run is over both lines and counts once among the large runs, and under each line in the advice."""
    found = by_id(run_checks(dataset(workflows((26, 1_000), (2, 800_000), (30, 60_000)))))["A6"]
    rule = load_rules()["checks"]["A6"]
    large = 26 * 1_000 + 1_600_000 + 1_800_000  # output tokens of the three runs, $20 a million
    total = 10 * 0.079 + large * 20 / 1e6

    assert (rule["agents"], rule["tokens"]) == (25, 1_500_000)
    assert (found.status, found.value_text) == ("fix", "3.0 large in 30 days")
    assert found.advice == f"2 over 25 agents, 2 over 1.5M tokens: {rule['advice']}"
    assert found.impact == pytest.approx(large * 20 / 1e6 / total)


def test_a_runs_cache_reads_do_not_count_toward_its_tokens(dataset):
    """Claude Code warns of a run whose token total passes 1.5M. Its agents read their context back from the cache
    on every request, which is no sign of a large run, so A6 counts input, output and cache writes. Two agents that
    each read 1M tokens from the cache ($0.44 in all) make no large run; two that each write 800K to it ($8.04) do.
    ccs stat tools still shows every run's five kinds of tokens."""
    def build(u: Usage) -> None:
        for s, tokens in zip(u.sessions(10), ({"read": 1_000_000}, {"cw5": 800_000}), strict=False):
            for _ in range(2):
                agent = s.workflow(f"wf_{s.session_id}")
                agent.task_prompt(u.at(s, 1))
                agent.assistant(u.at(s, 2), output=1_000, cache_ttl="5m", **tokens)

    ds = dataset(build)
    found = by_id(run_checks(ds))["A6"]

    assert (found.status, found.value_text) == ("watch", "1.0 large in 30 days")  # one large run in 28 days
    assert found.advice == f"1 over 1.5M tokens: {load_rules()['checks']['A6']['advice']}"
    assert found.impact == pytest.approx(8.04 / (10 * 0.079 + 0.44 + 8.04))
    assert [run.tokens for run in build_tools(ds).workflows] == [2_002_000, 1_602_000]


def test_large_runs_over_fewer_than_30_covered_days_count_as_they_are(tmp_path):
    """Transcripts that cover the last six days of the period, with one workflow run of 2M tokens: that is one large
    run, a watch, where a rate scaled up to 30 days would say five and give the fix a new user meets in the first
    week."""
    fake = FakeClaude(tmp_path / "claude")
    first = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)  # the transcripts cover Nov 27 – Dec 2 of PERIOD
    sessions = [fake.session("/work/alpha", f"s{n:03d}") for n in range(10)]
    for n, s in enumerate(sessions):
        s.prompt(first + timedelta(hours=12 * n))
        reply(s, first + timedelta(hours=12 * n))
    agent = sessions[0].workflow("wf_000")
    agent.task_prompt(first + timedelta(minutes=1))
    agent.assistant(first + timedelta(minutes=2), output=2_000_000, cache_ttl="5m")
    store = Store.open(tmp_path / "archive.db")
    try:
        sync(store, fake.root, workers=1)
        ds = Dataset.load(store, PERIOD, PRICES, with_previous=False)
        found = by_id(run_checks(ds))["A6"]
    finally:
        store.close()

    assert sum(ds.coverage.covers(day) for day in PERIOD.days()) == 6
    assert (found.status, found.value_text) == ("watch", "1.0 large in 30 days")


def test_a_turns_extra_iteration_counts_with_it_among_the_long_turns(dataset):
    """A reply with 495K of context ($0.119) whose advisor iteration writes 100K tokens of output ($2.00): the
    iteration has no context of its own, and belongs to the long turn."""
    def iteration(kind: str, **tokens: int) -> dict[str, Any]:
        return {"type": kind, "model": OPUS, "input_tokens": 0, "output_tokens": tokens.get("output", 0),
                "cache_read_input_tokens": tokens.get("read", 0), "cache_creation_input_tokens": 0,
                "cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0}}

    def build(u: Usage) -> None:
        first, *_ = u.sessions(10)
        first.assistant(u.at(first, 1), output=1_000, read=495_000, iterations=[
            iteration("message", output=1_000, read=495_000), iteration("advisor_message", output=100_000)])

    found = by_id(run_checks(dataset(build)))["B1"]

    assert (found.status, found.value_text) == ("fix", "73% of main thread")  # $2.119 of $2.909
    assert load_rules()["checks"]["B1"]["title"] == f"turns over {fmt_tokens(LONGER_TURN)}"  # as ccs stat context


def test_hook_failures_are_a_rate_per_session_and_the_advice_names_their_events(dataset):
    once = by_id(run_checks(dataset(hook_failures(1, sessions=30))))["D2"]  # 0.03 a session, still no good
    mixed = by_id(run_checks(dataset(hook_failures(5, events=("PreToolUse", "PostToolUse")))))["D2"]
    rule = load_rules()["checks"]["D2"]

    assert (once.status, once.value_text, once.advice) == ("watch", "<0.1 a session", f"PreToolUse 1: {rule['advice']}")
    assert (mixed.status, mixed.value_text) == ("watch", "0.5 a session")
    assert mixed.advice == f"PreToolUse 3, PostToolUse 2: {rule['advice']}"
    assert mixed.impact == pytest.approx(0.1)  # the one session whose hooks failed, of ten that cost the same


def test_claude_md_files_are_counted_once_by_their_lines_and_what_is_no_file_is_skipped(dataset):
    """gamma's AGENTS.md is a link to its CLAUDE.md of 250 lines, and its .claude/CLAUDE.md has 120; delta's
    CLAUDE.md is a folder and its AGENTS.md a pipe, which a read would wait on forever."""
    def build(u: Usage) -> None:
        gamma, delta = u.fake.root.parent / "work" / "gamma", u.fake.root.parent / "work" / "delta"
        lines(gamma / "CLAUDE.md", 250)
        (gamma / "AGENTS.md").symlink_to(gamma / "CLAUDE.md")
        lines(gamma / ".claude" / "CLAUDE.md", 120)
        (delta / "CLAUDE.md").mkdir(parents=True)
        os.mkfifo(delta / "AGENTS.md")
        u.sessions(5, project=str(gamma))
        u.sessions(5, project=str(delta))

    results = run_checks(dataset(build))
    found = by_id(results)["B3"]
    rule = load_rules()["checks"]["B3"]

    assert (found.status, found.value_text) == ("watch", "longest 250 lines")
    assert found.advice == f"1 file too long: {rule['advice']}"
    assert found.impact == pytest.approx(0.5)  # gamma's five sessions of ten that cost the same
    assert "Run the tests" not in repr(results)  # the lines are counted, and nothing of them is kept


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_claude_md_that_cannot_be_read_is_skipped(dataset):
    def build(u: Usage) -> None:
        folder = u.fake.root.parent / "work" / "locked"
        lines(folder / "CLAUDE.md", 900).chmod(0)
        lines(folder / "AGENTS.md", 30)
        u.sessions(10, project=str(folder))

    found = by_id(run_checks(dataset(build)))["B3"]

    assert (found.status, found.value_text) == ("good", "longest 30 lines")


def test_a_long_claude_md_in_claude_codes_own_folder_is_about_every_session(dataset):
    found = by_id(run_checks(dataset(instructions(None, user=250))))["B3"]  # the project has none

    assert (found.status, found.value_text, found.impact) == ("watch", "longest 250 lines", pytest.approx(1.0))


def test_interruptions_mark_sessions_and_the_advice_says_how_often(dataset):
    found = by_id(run_checks(dataset(interruptions(3, 1))))["C3"]
    rule = load_rules()["checks"]["C3"]

    assert (found.status, found.value_text) == ("watch", "1 session with 3+")
    assert found.advice == f"40 in 100 prompts: {rule['advice']}"  # four interruptions, ten prompts
    assert found.impact == pytest.approx(0.1)
    assert "fix" not in rule  # a correction is no fault: the most C3 gives is watch


# Figures for information


def test_the_rhythm_counts_active_days_streaks_hours_and_weekends_as_ccstat_time_does(dataset):
    found = {info.id: info for info in run_info(dataset(lambda u: u.sessions(10)))}  # Nov 5 – Nov 14, at 10:00
    quiet = {info.id: info for info in run_info(dataset(lambda u: None))}
    rule = load_rules()["info"]["F1"]

    # Nov 7, 8 and 14 fall on a weekend: three prompts of ten
    assert found["F1"].value_text == "10 of 28 days · longest streak 10 · busiest 10:00 · weekends 30%"
    assert (found["F1"].title, found["F1"].advice, found["F1"].link) == (rule["title"], rule["advice"],
                                                                         rule.get("link"))
    assert quiet["F1"].value_text == "no prompt in this period"


def test_parallel_sessions_are_the_share_of_active_time_with_two_or_more(dataset):
    """alpha works from 9:00 to 9:10 and beta from 9:05 to 9:15, a reply a minute: of the 15 active minutes, five
    have both; gamma's agent works beside it and counts as gamma's."""
    def build(u: Usage) -> None:
        for name, start in (("alpha", 0), ("beta", 5)):
            s = u.fake.session(f"/work/{name}", name)
            s.prompt(FIRST.replace(hour=9, minute=start))
            for minute in range(1, 11):
                s.assistant(FIRST.replace(hour=9, minute=start + minute), output=100)
        gamma = u.fake.session("/work/gamma", "gamma")
        gamma.prompt(FIRST.replace(hour=12))
        gamma.assistant(FIRST.replace(hour=12, minute=4), output=100)
        agent = gamma.subagent()
        agent.task_prompt(FIRST.replace(hour=12, minute=1))
        agent.assistant(FIRST.replace(hour=12, minute=2), output=100)

    (f2,) = [info for info in run_info(dataset(build)) if info.id == "F2"]
    quiet = {info.id: info for info in run_info(dataset(lambda u: None))}

    assert f2.value_text == "26% of active time with 2+ sessions · up to 2 at once"  # 5 of 19 minutes
    assert f2.link == load_rules()["info"]["F2"]["link"]
    assert quiet["F2"].value_text == "no active time in this period"


def test_parallel_sessions_measure_a_session_as_ccstat_time_measures_active_time(dataset):
    """F2 and ccs stat time take a session's moments from aggregate.session_streams, its prompts, responses and tool
    calls, its agents' among them, and its spans from aggregate.active_spans, the gaps between them cut to five
    minutes. The first session works from 10:00 to 10:04, its agent at 10:04, and comes back at 10:20: five minutes
    of that pause count. The second has a prompt and a reply at the same moment, which make no active time."""
    def build(u: Usage) -> None:
        first, _ = u.sessions(2)
        call(first, u.at(first, 2), "Read", {"file_path": CODE})  # a reply at 10:02 that calls a tool
        agent = first.subagent()
        agent.task_prompt(u.at(first, 3))  # an agent's task is no prompt of the person
        agent.assistant(u.at(first, 4), output=100)
        reply(first, u.at(first, 20))

    ds = dataset(build)
    streams = session_streams(ds)
    t = FIRST.timestamp()

    assert {sid: sorted(times) for sid, times in streams.items()} == {
        "s000": [t, t, t + 120, t + 120, t + 240, t + 1_200], "s001": [t + 86_400] * 2}
    assert active_spans(streams["s000"]) == [(t, t + 240 + ACTIVE_GAP_CAP)]
    assert active_spans(streams["s001"]) == []
    assert active_spans([t + 600, t]) == [(t, t + ACTIVE_GAP_CAP)]  # in any order, cut to the cap
    assert daily_metric(ds, "hours")[FIRST.date()] == pytest.approx(540 / 3_600)  # ccs stat time's active time
    (f2,) = [info for info in run_info(ds) if info.id == "F2"]
    assert f2.value_text == "0% of active time with 2+ sessions"


def test_muted_figures_are_left_out(dataset, monkeypatch):
    ds = dataset(lambda u: u.sessions(10))
    monkeypatch.setenv("CCSTAT_MUTE", "f1")

    assert [info.id for info in run_info(ds)] == ["F2"]
    assert [r.id for r in run_checks(ds)] == list(CHECKS)  # a figure is no check


# The verdict


def test_verdict_dimension_is_worst_status_with_data(dataset):
    def mixed(u: Usage) -> None:
        limit_hits(15, 5)(u)  # 5 a week: fix
        tool_errors(1, path=README, rejected=False)(u)  # tool errors watch; no code is edited, so C1 is N/A

    found = verdict(dataset(mixed))
    quiet = verdict(dataset(efforts(0)))  # nothing but ten replies

    assert {r.id: r.status for r in found.results} == {
        "L1": "fix", "A3": "good", "L2": "na", "A5": "na", "A6": "na", "B1": "good", "C1": "na", "D1": "watch",
        "D2": "good", "B3": "na", "E1": "good", "C3": "good", "A0": "good", "A1": "good", "A2": "good"}  # L2 has no
    # snapshots to judge, A5 no agents, A6 no workflow and B3 no CLAUDE.md
    assert found.dims == {"limits": "fix", "quality": "watch", "autonomy": "good", "spend": "good"}
    # No hook failed and no session was interrupted three times: D2 and C3 are good on their own
    assert quiet.dims == {"limits": "good", "quality": "good", "autonomy": "good", "spend": "good"}


def test_top_shows_the_worst_problem_of_each_failing_dimension_then_strengths(dataset):
    def refused_first_session(at_max: int, *, rebuild: bool = False) -> Build:
        def build(u: Usage) -> None:
            first, *_ = [u.session(effort="max" if n < at_max else "high") for n in range(10)]
            for n in range(20):  # 5 a week, all in the first session: fix
                first.api_error(u.at(first, 5 + n))
            if rebuild:  # back after 90 minutes to rebuild the cache: $0.234 of $1.05, fix
                reply(first, u.at(first, 90), effort="max", read=0, cw1h=30_000)
        return build

    two_fixes = verdict(dataset(refused_first_session(6)))  # max effort: 60% of usage, fix
    a_fix_and_a_watch = verdict(dataset(refused_first_session(3)))  # 30%, watch
    # As seen on real data: two fixes of the limits used to take both places, so spend's reason never showed.
    with_spend = verdict(dataset(refused_first_session(6, rebuild=True)))

    # One problem a dimension, then strengths: of those about all of the usage, the first in the order of the checks
    assert [(r.id, r.status) for r in two_fixes.top] == [("A3", "fix"), ("B1", "good"), ("C3", "good")]
    assert [r.impact for r in two_fixes.top] == pytest.approx([0.6, 1.0, 1.0])
    assert [(r.id, r.status) for r in a_fix_and_a_watch.top] == [("L1", "fix"), ("B1", "good"),
                                                                 ("C3", "good")]  # fix before watch
    assert with_spend.dims == {"limits": "fix", "quality": "good", "autonomy": "good", "spend": "fix"}
    assert [(r.id, r.impact) for r in with_spend.results if r.status == "fix"] == [
        ("L1", pytest.approx(0.339 / 1.05)), ("A3", pytest.approx(0.734 / 1.05)), ("A2", pytest.approx(0.234 / 1.05))]
    assert [(r.id, r.status) for r in with_spend.top] == [("A3", "fix"), ("A2", "fix"),
                                                          ("B1", "good")]  # A0's good is no strength


def test_top_shows_at_most_three_problems_and_fills_the_rest_with_strengths(dataset):
    def failing(u: Usage) -> None:
        """Ten sessions of five replies, so that all four dimensions fail: max effort in the first reply of four of
        them (14% of usage, watch), a test before the edit of code but none after it (C1 fix), a read allowed by
        hand in each (E1 fix), and cache hits of 85% in all (A1 watch)."""
        for n in range(10):
            s = u.session(effort="max" if n < 4 else "high", **hits(0.70))
            bash(s, u.at(s, 1), "pytest -q")
            edit(s, u.at(s, 2))
            call(s, u.at(s, 3), "Read", {"file_path": CODE}, decision=("accept", "user_temporary"))
            reply(s, u.at(s, 4), **hits(0.70))

    found = verdict(dataset(failing))
    calm = verdict(dataset(efforts(0)))  # ten replies: nothing fails

    assert found.dims == {"limits": "watch", "quality": "fix", "autonomy": "fix", "spend": "watch"}
    assert [(r.id, r.status, r.impact) for r in found.top] == [  # fix before watch, the larger impact first
        ("C1", "fix", pytest.approx(1.0)), ("E1", "fix", pytest.approx(1.0)), ("A1", "watch", pytest.approx(1.0))]
    assert by_id(found.results)["A3"].status == "watch"  # the fourth failing dimension: no place left for it
    # Nothing fails: the strengths take the places. A0's good is none of them: it is a reference figure, no habit;
    # nor are L1's and D2's, about no usage in particular, while others are about all of it.
    assert [(r.id, r.status) for r in calm.top] == [("A3", "good"), ("B1", "good"), ("C3", "good")]
    assert {r.id: r.impact for r in calm.results if r.id in ("L1", "D2")} == {"L1": 0.0, "D2": 0.0}


def test_spend_per_active_day_ranks_after_every_other_watch(dataset):
    def costly(at_max: int = 0, *, back: int = 0) -> Build:
        """Ten sessions on days of their own, $40 of output each, the first `at_max` at max effort; the first `back`
        come back after 90 minutes to rebuild a cache of 1M tokens, $7.80 more than a read of it."""
        def build(u: Usage) -> None:
            for n in range(10):
                s = u.session(effort="max" if n < at_max else "high", output=2_000_000, read=0, cw1h=0)
                if n < back:
                    reply(s, u.at(s, 90), read=0, cw1h=1_000_000, output=1_000)
        return build

    with_effort = verdict(dataset(costly(at_max=3)))  # max effort: 30% of usage, watch; $40 a day, watch
    with_rebuilds = verdict(dataset(costly(back=5)))  # rebuilds: 8.9% of the cost, five times, watch

    assert {r.id: r.status for r in with_effort.results if r.status == "watch"} == {"A3": "watch", "A0": "watch"}
    assert by_id(with_effort.results)["A0"].impact == 1.0  # all of the usage, and still after the A3 of 30%
    assert [(r.id, r.status) for r in with_effort.top] == [("A3", "watch"), ("A0", "watch"), ("B1", "good")]
    assert {r.id for r in with_rebuilds.results if r.status == "watch"} == {"A0", "A2"}  # the rebuilt 1M is a turn
    # over 400K, but 9.1% of the main thread's cost: B1 is good
    assert [(r.id, r.status) for r in with_rebuilds.top] == [("A2", "watch"), ("A3", "good"), ("B1", "good")]  # the
    # reason of spend's mark rather than A0, and strengths in the places left


def test_a_problem_is_advised_when_it_is_a_tenth_of_the_usage_or_repeats_five_times(dataset):
    once = verdict(dataset(rebuilt(5_000)))  # 4.6% of the main thread, which is all of the usage, once
    often = verdict(dataset(rebuilt(1_000, times=5)))  # 4.2%, five times

    assert by_id(once.results)["A2"].impact == pytest.approx(0.039 / 0.85)
    assert (once.dims["spend"], [r.id for r in once.top]) == ("watch", ["A3", "B1", "C3"])  # only strengths
    assert (often.dims["spend"], [r.id for r in often.top]) == ("watch", ["A2", "A3", "B1"])


def test_verdict_is_none_when_no_check_has_enough_data(dataset):
    ds = dataset(efforts(3, sessions=9))

    assert verdict(ds) is None
    assert [(r.id, r.status) for r in run_checks(ds)] == [(check, "na") for check in CHECKS]


def test_large_spend_never_gives_fix(dataset):
    ds = dataset(spend(10_000))  # $10,000 on each active day
    found = verdict(ds)
    a0 = by_id(found.results)["A0"]

    assert (a0.status, a0.value_text, a0.impact) == ("watch", "$10,000", 1.0)
    assert found.dims["spend"] == "watch"
    assert cost_per_active_day(ds) == Money(pytest.approx(10_000), False)  # the amount A0 judges
    assert "fix" not in load_rules()["checks"]["A0"]


def test_cost_per_active_day_is_a_lower_bound_with_an_unpriced_model(dataset):
    def build(u: Usage) -> None:
        spend(1)(u)  # ten days of $1.00
        s = u.session()  # an eleventh day: a reply of $0.079, then one of a model without a price
        s.assistant(u.at(s, 1), model="claude-future-9", output=1_000)

    ds = dataset(build)
    a0 = by_id(run_checks(ds))["A0"]

    assert cost_per_active_day(ds) == Money(pytest.approx((10 + 0.079) / 11), True)
    assert a0.value_text == "$0.92+"
    assert cost_per_active_day(dataset(lambda u: None)) is None  # no prompt in the period: no active day


def test_muted_checks_are_skipped(dataset, monkeypatch):
    ds = dataset(tool_errors(2))  # failing edits of code that is never tested: quality is fix
    assert verdict(ds).dims["quality"] == "fix"

    monkeypatch.setenv("CCSTAT_MUTE", " a3, D1 ,C1,d2, B3")
    found = verdict(ds)

    assert [r.id for r in run_checks(ds)] == [r.id for r in found.results] == [
        "L1", "L2", "A5", "A6", "B1", "E1", "C3", "A0", "A1", "A2"]
    assert "quality" not in found.dims  # every check of it is muted: nothing to show, not even N/A
    monkeypatch.setenv("CCSTAT_MUTE", "A0")
    assert "A0" not in [r.id for r in verdict(ds).results]
    monkeypatch.setenv("CCSTAT_MUTE", ",".join(CHECKS))
    assert (run_checks(ds), verdict(ds)) == ([], None)


# The rules file


def test_rules_file_has_thresholds_texts_and_links_for_every_check():
    rules = load_rules()

    assert resources.files("ccs.stat.metrics").joinpath("checks.toml").is_file()  # shipped inside the package
    assert type(rules["version"]) is int
    assert (rules["advice"]["share"], rules["advice"]["repeats"]) == (0.10, 5)
    assert list(rules["checks"]) == list(CHECKS)
    assert {rule["dimension"] for rule in rules["checks"].values()} == set(DIMENSIONS)  # each has a check
    for check, rule in rules["checks"].items():
        for text in ("title", "target", "strength"):
            assert isinstance(rule[text], str) and rule[text].strip(), (check, text)
        assert rule["link"].startswith("https://code.claude.com/docs/en/"), check
        parts = [rule[name] for name in ("edits", "mcp") if name in rule] or [rule]  # D1 judges two parts
        for part in parts:
            assert isinstance(part["advice"], str) and part["advice"].strip(), check
            samples = [value for key, value in part.items() if key.startswith("min_")]
            assert samples and all(type(value) is int and value > 0 for value in samples), check
            assert ("fix" in part) == (check not in NO_FIX), check  # A0 and C3 never give fix
            for bound in [part["good"], *([part["fix"]] if "fix" in part else [])]:
                ((name, value),) = bound.items()
                assert name in BOUNDS and isinstance(value, int | float), check
    peak = rules["checks"]["L2"]["peak"]  # L2's peak day, in percent of each window as the status line gives it
    assert set(peak) == {"five_hour", "seven_day"} and all(0 < value <= 100 for value in peak.values())
    assert rules["checks"]["B3"]["files"] == ["CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md"]
    assert 0 < rules["checks"]["A5"]["judge_from"] < 1 and rules["checks"]["C3"]["flag"] == 3
    # The figures for information: a title, a pointer or advice and, where the docs have one, a link; no status
    assert list(rules["info"]) == list(INFO)
    for figure, rule in rules["info"].items():
        assert set(rule) <= {"title", "advice", "link"}, figure
        assert all(isinstance(rule[text], str) and rule[text].strip() for text in ("title", "advice")), figure
        assert rule.get("link", "https://code.claude.com/docs/en/").startswith("https://code.claude.com/docs/en/")
