"""The habit checks of spec §6.6 and the verdict that the overview shows: every check's good, watch, fix and N/A on
synthetic transcripts; each dimension's worst status with data; the results shown first (the worst problem of each
failing dimension, then strengths), A0 behind every other watch, and the rule that keeps a small problem out of them;
spend that never gives fix; a refusal that is never good; texts that fit the overview's column; a cache rebuilt
after a pause longer than the TTL its request asked for, in the main thread and in each agent; muted checks; and the
rules file with its thresholds, texts and links."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from rich.cells import cell_len

from builders import FakeClaude, SessionWriter
from ccstat.ingest.store import Store
from ccstat.ingest.sync import sync
from ccstat.metrics.aggregate import Money
from ccstat.metrics.checks import DIMENSIONS, CheckResult, cost_per_active_day, load_rules, run_checks, verdict
from ccstat.metrics.dataset import Dataset
from ccstat.metrics.period import Period, parse_period
from ccstat.pricing import PriceTable
from ccstat.render.screens.overview import FINDING_WIDTH

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PERIOD = parse_period(period="28d", since=None, until=None, now=NOW, tz=UTC, data_start=None)  # Nov 5 – Dec 2
HALF_YEAR = parse_period(period=None, since="2026-06-03", until="2026-12-02", now=NOW, tz=UTC, data_start=None)
FIRST = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)  # 10:00 on the first day of the period
PRICES = PriceTable.load()
CHECKS = ("L1", "A3", "L2", "C1", "D1", "E1", "A0", "A1", "A2")  # in the order of the dimensions, as in checks.toml
BOUNDS = {"below", "at_most", "above", "at_least"}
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

    def session(self, **first_reply: Any) -> SessionWriter:
        start = FIRST + timedelta(days=len(self.starts) % 28)
        s = self.fake.session("/work/alpha", f"s{len(self.starts):03d}")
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


# The verdict


def test_verdict_dimension_is_worst_status_with_data(dataset):
    def mixed(u: Usage) -> None:
        limit_hits(15, 5)(u)  # 5 a week: fix
        tool_errors(1, path=README, rejected=False)(u)  # tool errors watch; no code is edited, so C1 is N/A

    found = verdict(dataset(mixed))
    quiet = verdict(dataset(efforts(0)))  # nothing but ten replies

    assert {r.id: r.status for r in found.results} == {"L1": "fix", "A3": "good", "L2": "na", "C1": "na",
                                                       "D1": "watch", "E1": "good", "A0": "good", "A1": "good",
                                                       "A2": "good"}  # L2 has no snapshots to judge
    assert found.dims == {"limits": "fix", "quality": "watch", "autonomy": "good", "spend": "good"}
    assert quiet.dims == {"limits": "good", "quality": "na", "autonomy": "na", "spend": "good"}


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

    assert [(r.id, r.status) for r in two_fixes.top] == [("A3", "fix"), ("A2", "good")]  # one problem a dimension
    assert [r.impact for r in two_fixes.top] == pytest.approx([0.6, 1.0])
    assert [(r.id, r.status) for r in a_fix_and_a_watch.top] == [("L1", "fix"), ("A2", "good")]  # fix before watch
    assert with_spend.dims == {"limits": "fix", "quality": "na", "autonomy": "na", "spend": "fix"}
    assert [(r.id, r.impact) for r in with_spend.results if r.status == "fix"] == [
        ("L1", pytest.approx(0.339 / 1.05)), ("A3", pytest.approx(0.734 / 1.05)), ("A2", pytest.approx(0.234 / 1.05))]
    assert [(r.id, r.status) for r in with_spend.top] == [("A3", "fix"), ("A2", "fix")]  # A0's good is no strength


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
    # Nothing fails: the strengths take the places. A0's good is none of them: it is a reference figure, no habit.
    assert [(r.id, r.status) for r in calm.top] == [("A3", "good"), ("A2", "good"), ("L1", "good")]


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
    assert [(r.id, r.status) for r in with_effort.top] == [("A3", "watch"), ("A0", "watch"), ("A2", "good")]
    assert {r.id for r in with_rebuilds.results if r.status == "watch"} == {"A0", "A2"}
    assert [(r.id, r.status) for r in with_rebuilds.top] == [("A2", "watch"), ("A3", "good"), ("L1", "good")]  # the
    # reason of spend's mark rather than A0, and strengths in the places left


def test_a_problem_is_advised_when_it_is_a_tenth_of_the_usage_or_repeats_five_times(dataset):
    once = verdict(dataset(rebuilt(5_000)))  # 4.6% of the main thread, which is all of the usage, once
    often = verdict(dataset(rebuilt(1_000, times=5)))  # 4.2%, five times

    assert by_id(once.results)["A2"].impact == pytest.approx(0.039 / 0.85)
    assert (once.dims["spend"], [r.id for r in once.top]) == ("watch", ["A3", "L1"])  # only strengths
    assert (often.dims["spend"], [r.id for r in often.top]) == ("watch", ["A2", "A3", "L1"])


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

    monkeypatch.setenv("CCSTAT_MUTE", " a3, D1 ,C1")
    found = verdict(ds)

    assert [r.id for r in run_checks(ds)] == [r.id for r in found.results] == ["L1", "L2", "E1", "A0", "A1", "A2"]
    assert "quality" not in found.dims  # every check of it is muted: nothing to show, not even N/A
    monkeypatch.setenv("CCSTAT_MUTE", "A0")
    assert "A0" not in [r.id for r in verdict(ds).results]
    monkeypatch.setenv("CCSTAT_MUTE", ",".join(CHECKS))
    assert (run_checks(ds), verdict(ds)) == ([], None)


# The rules file


def test_rules_file_has_thresholds_texts_and_links_for_every_check():
    rules = load_rules()

    assert resources.files("ccstat.metrics").joinpath("checks.toml").is_file()  # shipped inside the package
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
            bounds = [part["good"]] if check == "A0" else [part["good"], part["fix"]]  # A0 never gives fix
            for bound in bounds:
                ((name, value),) = bound.items()
                assert name in BOUNDS and isinstance(value, int | float), check
    peak = rules["checks"]["L2"]["peak"]  # L2's peak day, in percent of each window as the status line gives it
    assert set(peak) == {"five_hour", "seven_day"} and all(0 < value <= 100 for value in peak.values())
