"""Builds a fake Claude Code data folder with a few months of made-up work, for the screenshots of docs/stat.md, golden
tests and trying ccs stat without real data:

    uv run python demo/stat/make_demo.py /tmp/ccstat-demo
    CLAUDE_CONFIG_DIR=/tmp/ccstat-demo CCSTAT_DATA_DIR=/tmp/ccstat-demo-data uv run ccs stat

Like a real machine after Claude Code's cleanup, transcripts cover only the last weeks, history.jsonl covers
every day, and stats-cache.json covers a few early months. The same seed and day give the same files. A session's
id is a UUID whose groups each repeat a hex digit (placeholder_id), which scripts/privacy_check.py lets into the
files git tracks, so a screenshot may show it whole.

Each session ends with a cost-state record: Claude Code's own totals. With `priced_cost_state`, which the command
line and the screens of docs/stat.md use, they are what Claude Code would keep: the list-price cost of the responses of
the session and its agents, divided by the share of it the transcripts hold (Claude Code also bills calls that never
reach them: 0.90 to 1.00 for most sessions, down to 0.60 for a few), and the lines their edits added and removed,
counted as Claude Code counts them. Without it the totals are made up from the context and a random number, as the
golden files of `ccs stat session` (tests/golden/detail_session_*) still show; it can become the default when those
are drawn again. Either way the rest of the files is the same.
"""

from __future__ import annotations

import argparse
import random
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "stat"))
from builders import FakeClaude, SessionWriter  # noqa: E402
from ccs.stat.pricing import PriceTable  # noqa: E402

PROJECTS = [  # path, weight, main model
    ("/Users/demo/code/payments-api", 5, "claude-opus-5-5"),
    ("/Users/demo/code/web-shop", 4, "claude-opus-5-5"),
    ("/Users/demo/code/ml-pipeline", 3, "claude-fable-5-2"),
    ("/Users/demo/code/infra", 2, "claude-sonnet-5-5"),
    ("/Users/demo/code/mobile-app", 2, "claude-opus-5-5"),
    ("/Users/demo/code/docs-site", 1, "claude-sonnet-5-5"),
]
TITLES = ["Fix flaky checkout test", "Add retry to webhook sender", "Refactor price calculator",
          "Migrate CI to new runners", "Investigate memory leak", "Write onboarding docs",
          "Speed up nightly ETL", "Add dark mode toggle", "Upgrade database driver", "Review pull request"]
PROMPTS = ["fix the failing test", "why is this slow?", "add a unit test for the parser", "refactor this module",
           "explain this error", "update the docs", "make the build green", "review my change"]
BASH = ["pytest -q", "npm test", "ruff check .", "make build", "git commit -m 'wip'", "git push", "ls -la",
        "git status", "go test ./...", "cargo build"]
EFFORTS = (["max", "high", "xhigh", "medium"], [5, 3, 2, 1])
# the shipped prices, for the totals of priced_cost_state: not what `ccs stat prices update` left in this machine's
# cache, which a demo drawn again would bake in
PRICES = PriceTable.bundled()


@dataclass
class Ledger:
    """What Claude Code's cost-state counts of a session: the list-price cost of the responses of the session and
    its agents, and the lines their edits added and removed."""

    usd: float = 0.0
    added: int = 0
    removed: int = 0


def make_demo(target: Path, *, days: int = 120, seed: int = 7, today: date | None = None,
              transcript_days: int = 42, priced_cost_state: bool = False) -> Path:
    rng = random.Random(seed)
    today = today or date(2026, 12, 2)
    fake = FakeClaude(target)
    start = today - timedelta(days=days - 1)
    first_transcript_day = today - timedelta(days=transcript_days - 1)
    for i in range(days):
        day = start + timedelta(days=i)
        weekend = day.weekday() >= 5
        if rng.random() < (0.55 if weekend else 0.12):
            continue
        for _ in range(rng.randint(1, 2 if weekend else 4)):
            path, _, model = rng.choices(PROJECTS, weights=[w for _, w, _ in PROJECTS])[0]
            hour = rng.choice([8, 9, 10, 11, 13, 14, 15, 16, 17, 19, 21, 23])
            at = datetime(day.year, day.month, day.day, hour, rng.randint(0, 59), tzinfo=UTC)
            if day < first_transcript_day:
                # only history.jsonl remembers these days, as on a real machine after the cleanup
                for k in range(rng.randint(1, 6)):
                    fake.history(at + timedelta(minutes=7 * k), rng.choice(PROMPTS), path)
                continue
            _session(fake, rng, path, model, at, priced_cost_state)
    _stats_cache(fake, rng, start, start + timedelta(days=min(60, days // 2)))
    return target


def placeholder_id(number: int) -> str:
    """The id of the session FakeClaude numbers `number`, with a hex digit of the number in each group, the last
    digit in the last group: 0x1855 gives 00000000-1111-8888-5555-555555555555. The ids sort as the numbers do, as
    FakeClaude's own (UUID(int=number)) did, and the first group stays zeros below 0x10000."""
    return "-".join(digit * size for digit, size in zip(f"{number:05x}", (8, 4, 4, 4, 12), strict=True))


def _session(fake: FakeClaude, rng: random.Random, project: str, model: str, at: datetime,
             priced_cost_state: bool) -> None:
    s = fake.session(project, placeholder_id(fake.next_int()),
                     branch=rng.choice(["main", "feature/checkout", "fix/flaky-test"]))
    s.title(rng.choice(TITLES))
    ctx = rng.randint(55_000, 70_000)
    t = at
    ledger = Ledger()
    added = removed = 0  # the main thread's lines, for the made-up totals
    for _ in range(rng.choices([1, 2, 3, 5, 8, 13], weights=[3, 4, 4, 3, 2, 1])[0]):
        prompt_text = rng.choice(PROMPTS)
        s.prompt(t, prompt_text, source=rng.choices(["typed", "suggestion_accepted", "queued"], [10, 1, 1])[0])
        fake.history(t, prompt_text, project, s.session_id)
        if rng.random() < 0.08:
            name = rng.choice(["/clear", "/compact", "/effort", "/model"])
            s.slash(t, name)
            fake.history(t, name, project, s.session_id)
        turn_start = t
        turns = rng.randint(1, 6)
        for _ in range(turns):
            t += timedelta(seconds=rng.randint(5, 90))
            a, r, ctx = _turn(s, rng, model, t, ctx, project, ledger)
            added, removed = added + a, removed + r
        s.system("turn_duration", t, durationMs=int((t - turn_start).total_seconds() * 1000),
                 messageCount=turns * 2)
        if rng.random() < 0.04:
            s.interrupt(t, tool=rng.random() < 0.5)
        t += timedelta(minutes=rng.randint(1, 20))
        if rng.random() < 0.1:
            t += timedelta(minutes=rng.randint(61, 180))  # a break long enough for the cache to expire
        if ctx > 600_000 and rng.random() < 0.5:
            s.system("compact_boundary", t, compactMetadata={"trigger": rng.choice(["manual", "auto"]),
                                                             "preTokens": ctx, "postTokens": 45_000})
            ctx = 60_000
    if rng.random() < 0.3:
        _agent(s.subagent(rng.choice(["general-purpose", "Explore", "code-reviewer"])), rng, t, project, ledger)
    if rng.random() < 0.06:
        run = f"wf_{rng.randint(10**8, 10**9 - 1)}"
        for _ in range(rng.randint(3, 30)):
            _agent(s.workflow(run), rng, t, project, ledger, tool_results=False)
    if rng.random() < 0.06:
        s.api_error(t, window=rng.choice(["five_hour", "five_hour", "seven_day"]))
    if rng.random() < 0.05:
        s.attachment(t, type="hook_non_blocking_error", hookName="PreToolUse", hookEvent="PreToolUse",
                     exitCode=1, durationMs=12)
    if rng.random() < 0.03:
        s.pr_link(t, "demo-org/" + project.rsplit("/", 1)[-1], rng.randint(10, 999))
    draw = rng.random()  # drawn either way, so that the rest of the demo stays the same
    if priced_cost_state:
        s.cost_state(round(ledger.usd / _transcript_share(draw), 4), lines=(ledger.added, ledger.removed))
    else:
        s.cost_state(round(ctx / 1e6 * 3.1 + draw, 4), lines=(added, removed))


def _transcript_share(draw: float) -> float:
    """The share of a session's cost that its transcripts hold, for a draw from 0 to 1: 0.90 to 1.00 for nine
    sessions in ten, and 0.60 to 0.90 for the tenth, which lost more of its calls."""
    return 0.9 + (draw - 0.1) / 9 if draw >= 0.1 else 0.6 + 3 * draw


def _turn(s: SessionWriter, rng: random.Random, model: str, t: datetime, ctx: int, project: str, ledger: Ledger,
          tool_results: bool = True) -> tuple[int, int, int]:
    """One response and the result of its tool call, added to `ledger`. Returns the lines added and removed as the
    made-up totals count them, and the context after the response."""
    cw = rng.randint(800, 9000)
    out = rng.randint(300, 6000)
    tool = _tool(rng, project)
    five_min = rng.random() < 0.2 or s.kind != "main"
    tokens = {"input": rng.randint(1, 30), "output": out, "cache_write_5m": cw if five_min else 0,
              "cache_write_1h": 0 if five_min else cw, "cache_read": ctx}
    ids = s.assistant(t, model=model, input=tokens["input"], output=out, cw5=tokens["cache_write_5m"],
                      cw1h=tokens["cache_write_1h"], read=ctx, thinking=out // 2, blocks=("thinking", "text"),
                      effort=rng.choices(*EFFORTS)[0], cache_ttl="5m" if five_min else "1h",
                      tool_uses=[tool] if tool else ())
    ledger.usd += PRICES.cost(model, **tokens) or 0.0
    added = removed = 0
    if ids:
        name, tool_input = tool
        result, is_error, a, r = _result(rng, name, tool_input, tool_results)
        decision = ("reject", "user_reject") if rng.random() < 0.01 else ("accept", "config")
        s.tool_result(t + timedelta(seconds=2), ids[0], is_error=is_error, tool_use_result=result,
                      decision=decision, denial="user-rejected" if decision[0] == "reject" else None)
        if not is_error:
            added, removed = a, r
            # Claude Code counts the empty line after a written text's last newline too, as ccs stat does
            ledger.added += a + (1 if name == "Write" else 0)
            ledger.removed += r
    return added, removed, ctx + cw + out


def _tool(rng: random.Random, project: str) -> tuple[str, dict] | None:
    kind = rng.choices(["none", "Edit", "Write", "Bash", "Read", "mcp", "WebFetch"], [3, 4, 1, 4, 4, 1, 1])[0]
    file_path = f"{project}/src/{rng.choice(['app', 'core', 'api', 'utils'])}.{rng.choice(['py', 'ts', 'go'])}"
    if kind == "Edit":
        return "Edit", {"file_path": file_path, "old_string": "a\nb\n", "new_string": "a\nc\nd\n"}
    if kind == "Write":
        return "Write", {"file_path": file_path, "content": "line\n" * rng.randint(5, 80)}
    if kind == "Bash":
        return "Bash", {"command": rng.choice(BASH)}
    if kind == "Read":
        return "Read", {"file_path": file_path}
    if kind == "mcp":
        return "mcp__github__get_issue", {"number": rng.randint(1, 500)}
    if kind == "WebFetch":
        return "WebFetch", {"url": "https://docs.example.com/page"}
    return None


def _result(rng: random.Random, name: str, tool_input: dict, with_result: bool) -> tuple[object, bool, int, int]:
    """(toolUseResult, is_error, lines added, lines removed)."""
    if name == "Edit":
        if rng.random() < 0.03:
            return "<tool_use_error>String to replace not found in file.</tool_use_error>", True, 0, 0
        patch = [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 3, "lines": [" a", "-b", "+c", "+d"]}]
        result = {"filePath": tool_input["file_path"], "oldString": tool_input["old_string"],
                  "newString": tool_input["new_string"], "originalFile": None, "structuredPatch": patch,
                  "userModified": False, "replaceAll": False}
        return (result if with_result else None), False, 2, 1
    if name == "Write":
        n = tool_input["content"].count("\n")
        result = {"type": "create", "filePath": tool_input["file_path"], "content": tool_input["content"],
                  "structuredPatch": [], "originalFile": None}
        return (result if with_result else None), False, n, 0
    if name == "Bash":
        failed = rng.random() < 0.06
        return {"stdout": "", "stderr": "", "interrupted": False, "isImage": False}, failed, 0, 0
    if name.startswith("mcp__"):
        return None, rng.random() < 0.12, 0, 0
    return None, False, 0, 0


def _agent(agent: SessionWriter, rng: random.Random, at: datetime, project: str, ledger: Ledger,
           tool_results: bool = True) -> None:
    agent.task_prompt(at)
    ctx = rng.randint(15_000, 30_000)
    t = at
    for _ in range(rng.randint(2, 8)):
        t += timedelta(seconds=rng.randint(3, 40))
        _, _, ctx = _turn(agent, rng, rng.choice(["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]),
                          t, ctx, project, ledger, tool_results=tool_results)


def _stats_cache(fake: FakeClaude, rng: random.Random, first: date, last: date) -> None:
    activity, tokens = [], []
    day = first
    while day <= last:
        if rng.random() > 0.3:
            n = rng.randint(20, 400)
            activity.append({"date": day.isoformat(), "messageCount": n, "sessionCount": rng.randint(1, 5),
                             "toolCallCount": n // 2})
            tokens.append({"date": day.isoformat(), "tokensByModel": {"claude-opus-4-8": n * 900}})
        day += timedelta(days=1)
    fake.stats_cache({"version": 4, "lastComputedDate": last.isoformat(), "dailyActivity": activity,
                      "dailyModelTokens": tokens, "modelUsage": {}, "totalSessions": len(activity),
                      "totalMessages": sum(a["messageCount"] for a in activity)})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("target", type=Path, help="folder to create (CLAUDE_CONFIG_DIR)")
    parser.add_argument("--days", type=int, default=120)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--today", type=date.fromisoformat, default=date(2026, 12, 2))
    args = parser.parse_args()
    if args.target.exists() and any(args.target.iterdir()):
        parser.error(f"{args.target} is not empty")
    print(make_demo(args.target, days=args.days, seed=args.seed, today=args.today, priced_cost_state=True))


if __name__ == "__main__":
    main()
