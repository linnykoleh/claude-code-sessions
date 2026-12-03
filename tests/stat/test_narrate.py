"""`ccs stat narrate`: the payload of aggregates that would go to the model, which --dry-run prints and which names no
project, path, title, prompt, command or file (the projects are P1, P2… by cost); the call to `claude -p` with safe
flags alone, the payload on its stdin (a fake `claude`, alone on PATH, records both, so no test spends a token); the
answer kept by the hash of the call; and a missing `claude`, a failed call and a period without data, each without a
traceback."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import pytest

from builders import FakeClaude
from ccs.stat.cli import main

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
ANSWER = "P1 carried most of the period."
SAFE_FLAGS = ["-p", "--safe-mode", "--no-session-persistence", "--tools", "", "--strict-mcp-config",
              "--disable-slash-commands", "--model", "sonnet", "--effort", "low", "--max-budget-usd", "0.10",
              "--output-format", "json"]
FAKE_CLAUDE = '''\
"""A fake `claude`: records its arguments, its stdin and its folder, then answers as reply.json says."""
import json, os, sys
from pathlib import Path

here = Path(__file__).parent
call = {"argv": sys.argv[1:], "stdin": sys.stdin.buffer.read().decode("utf-8"), "cwd": os.getcwd()}
with (here / "calls.jsonl").open("a", encoding="utf-8") as calls:
    calls.write(json.dumps(call) + "\\n")
reply = json.loads((here / "reply.json").read_text(encoding="utf-8"))
sys.stdout.buffer.write(reply["stdout"].encode("utf-8"))
sys.stderr.buffer.write(reply["stderr"].encode("utf-8"))
sys.exit(reply["code"])
'''


class FakeClaudeCli:
    """The fake `claude` on PATH: the calls it got, and the answer it gives."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def answer(self, text: str | None = ANSWER, *, stdout: str | None = None, stderr: str = "", code: int = 0,
               **fields: object) -> None:
        """Answer as `claude -p --output-format json` does, with `text` as the result; or with `stdout` as given."""
        if stdout is None:
            stdout = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text,
                                 "total_cost_usd": 0.0123, "session_id": "00000000-0000-0000-0000-000000000000"}
                                | fields)
        (self.folder / "reply.json").write_text(json.dumps({"stdout": stdout, "stderr": stderr, "code": code}))

    @property
    def calls(self) -> list[dict]:
        path = self.folder / "calls.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


@pytest.fixture
def claude(tmp_path, monkeypatch) -> FakeClaudeCli:
    """A fake `claude`, alone on PATH, so the real one never runs."""
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "fake_claude.py").write_text(FAKE_CLAUDE, encoding="utf-8")
    exe = folder / "claude"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "fake_claude.py"}" "$@"\n', encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    cli = FakeClaudeCli(folder)
    cli.answer()
    return cli


@pytest.fixture
def run(monkeypatch, capsys):
    """run(*flags) → (exit code, stdout, stderr) of `ccs stat narrate` over the 7 days to Dec 2, 2026, in UTC, at 80
    columns without colour."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def go(*flags: str) -> tuple[int, str, str]:
        code = main(["narrate", "--tz", "UTC", "--color", "never", "--width", "80", "--period", "7d", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return go


def secret_week(fake: FakeClaude) -> None:
    """Twelve sessions in the week before NOW, eight in one project and four in another, whose folders, titles,
    branches, prompts, commands, files, MCP server, skill, agent type, hook event, pull request, slash command, an
    agent's model and an effort are all 'secret'; /insights judged two of the sessions and wrote free text of each."""
    for k in range(12):
        project = "/Users/someone/secret-project-beta" if k % 3 == 0 else "/Users/someone/secret-project-alpha"
        start = NOW - timedelta(days=1 + k % 6, hours=k)
        s = fake.session(project, f"session-{k:02d}", branch="secret-branch")
        s.title("Secret title of the session")
        s.prompt(start, "my secret prompt")
        s.slash(start, "/secret-command")
        ids = s.assistant(start, output=500 if k % 3 == 0 else 2_000, read=90_000, cw1h=10_000,
                          effort="max" if k % 2 else "secret-effort",
                          tool_uses=[("Bash", {"command": "cat secret-command.txt"}),
                                     ("Edit", {"file_path": f"{project}/src/secret_module.py", "old_string": "a",
                                               "new_string": "b\nc"}),
                                     ("mcp__secretserver__fetch", {"query": "secret"}),
                                     ("mcp__secretserver__fetch", {"query": "secret"}),
                                     ("Skill", {"skill": "secret-skill"}),
                                     ("Agent", {"subagent_type": "secret-agent", "prompt": "secret task"})])
        for n, tid in enumerate(ids):
            s.tool_result(start + timedelta(seconds=5), tid, is_error=n == 2)
        s.attachment(start + timedelta(seconds=6), type="hook_non_blocking_error", hookEvent="SecretHookEvent")
        s.pr_link(start, "someone/secret-repo", 7)
        agent = s.subagent("secret-agent")
        agent.task_prompt(start, "secret task")
        agent.assistant(start + timedelta(seconds=10), model="claude-secret-model-9", output=100)
    for k in range(2):
        path = fake.root / "usage-data" / "facets" / f"session-{k:02d}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "underlying_goal": "secret goal", "goal_categories": {"secret_goal": 1}, "outcome": "fully_achieved",
            "user_satisfaction_counts": {"satisfied": 1}, "claude_helpfulness": "essential",
            "session_type": "single_task", "friction_counts": {"wrong_approach": 1, "secret_friction": 2},
            "friction_detail": "secret detail", "primary_success": "good_debugging", "brief_summary": "secret summary",
            "user_instructions_to_claude": ["secret instruction"], "session_id": f"session-{k:02d}"}))


def strings(obj: object) -> Iterator[str]:
    """Every key and text value in a JSON document."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from strings(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from strings(item)


# The payload


def test_payload_has_no_names_paths_or_text(fake_claude, claude, run, capsys):
    secret_week(fake_claude)
    main(["habits", "--json", "--tz", "UTC", "--period", "7d"])
    habits = capsys.readouterr().out
    assert "secretserver" in habits and "SecretHookEvent" in habits  # the advice of D1 and D2 names them

    code, out, err = run("--dry-run")
    payload = json.loads(out)

    assert (code, err) == (0, "")
    assert claude.calls == []  # a dry run sends nothing
    assert "secret" not in out.lower()
    assert not [text for text in strings(payload) if "/" in text or "\\" in text or "~" in text]
    assert [project["project"] for project in payload["projects"]] == ["P1", "P2"]  # by cost: alpha, then beta
    assert [project["sessions"] for project in payload["projects"]] == [8, 4]
    assert payload["projects_total"] == 2
    assert (payload["totals"]["sessions"], payload["totals"]["prompts"]) == (12, 12)
    assert payload["totals"]["cost_is_lower_bound"] is True  # the agents' model has no price
    assert set(payload["cost_by_effort"]) == {"max", "high", "other"}  # the made-up effort is 'other'
    assert payload["cost_by_model"] == {"claude-opus-5-5": 1.0, "other": None}  # and so is the agents' model
    assert payload["insights"]["judged"] == 2 and payload["insights"]["friction"] == {"wrong_approach": 2, "other": 4}
    assert {check["id"] for check in payload["checks"]} >= {"L1", "A3", "D1", "D2", "A0"}
    assert set(payload) == {"schema_version", "period", "filtered_by", "totals", "previous_period", "cost_by_agent",
                            "cost_by_model", "cost_by_effort", "projects", "projects_total", "verdict", "trend",
                            "checks", "info", "insights"}


def test_the_payload_splits_the_cost_as_ccstat_models_does_and_counts_the_code_as_ccstat_code_does(
        fake_claude, claude, run, capsys):
    secret_week(fake_claude)
    s = fake_claude.session("/Users/someone/secret-project-alpha", "session-12")
    s.prompt(NOW - timedelta(days=2), "my secret prompt")
    s.assistant(NOW - timedelta(days=2), output=3_000, effort=None)  # a response that says no effort
    main(["models", "--json", "--tz", "UTC", "--period", "7d"])
    models = json.loads(capsys.readouterr().out)
    main(["code", "--json", "--tz", "UTC", "--period", "7d"])
    code = json.loads(capsys.readouterr().out)
    total, by_effort = models["total"], models["total"]["by_effort"]

    payload = json.loads(run("--dry-run")[1])

    assert payload["cost_by_agent"] == {kind: round(share, 3) for kind, share in total["by_agent_kind"].items()}
    assert list(payload["cost_by_agent"]) == ["main", "subagent"]  # the agents' model has no price: a share of 0
    assert list(by_effort) == ["max", "high", "secret-effort", "unknown"]
    assert payload["cost_by_effort"] == {"max": round(by_effort["max"], 3), "high": 0.0,
                                         "other": round(by_effort["secret-effort"], 3),
                                         "unknown": round(by_effort["unknown"], 3)}
    assert list(payload["cost_by_effort"]) == ["max", "high", "other", "unknown"]  # in the order of ccs stat models
    assert [(row["model"], row["family"], row["share"]) for row in models["models"]] == [
        ("claude-opus-5-5", "opus", 1.0), ("claude-secret-model-9", "other", None)]
    assert payload["cost_by_model"] == {"claude-opus-5-5": 1.0, "other": None}  # no price: no share to give
    assert code["lines_added"] > 0 and code["files_created"] + code["files_edited"] > 0
    assert [payload["totals"][key] for key in ("lines_added", "lines_removed", "files_changed")] == [
        code["lines_added"], code["lines_removed"], code["files_created"] + code["files_edited"]]


def test_the_payload_says_which_filters_narrow_it_but_not_their_values(fake_claude, claude, run):
    secret_week(fake_claude)

    payload = json.loads(run("--dry-run", "--project", "secret-project-beta", "--model", "opus")[1])

    assert payload["filtered_by"] == ["project", "model"]
    assert [project["project"] for project in payload["projects"]] == ["P1"]
    assert payload["totals"]["sessions"] == 4
    assert "secret" not in json.dumps(payload)


def test_a_period_without_data_is_not_narrated(claude, run):
    code, out, err = run()

    assert (code, err) == (0, "")
    assert out.splitlines() == ["Narrative · last 7 days (Nov 26 – Dec 2)", "No Claude Code sessions in this period.",
                                "Try --period all."]
    assert json.loads(run("--json")[1])["empty"] is True
    payload = json.loads(run("--dry-run")[1])  # the dry run still shows what would go
    assert (payload["totals"]["sessions"], payload["projects"], payload["insights"]) == (0, [], None)
    assert claude.calls == []


# The call


def test_narrate_uses_safe_flags(fake_claude, claude, run, tmp_path):
    secret_week(fake_claude)
    payload = run("--dry-run")[1]

    code, out, err = run()

    assert (code, err) == (0, "")
    (call,) = claude.calls
    prompt = resources.files("ccs.stat.commands").joinpath("narrate_prompt.txt").read_text(encoding="utf-8")
    assert call["argv"] == [*SAFE_FLAGS, "--system-prompt", prompt]  # nothing else: no prompt argument, no tools
    assert call["stdin"] == payload  # exactly what --dry-run printed
    assert Path(call["cwd"]).resolve() == (tmp_path / "cache" / "ccstat" / "narrate").resolve()  # no project folder
    assert out.splitlines() == ["Narrative · last 7 days (Nov 26 – Dec 2)", "", ANSWER, "",
                                "by Claude (claude -p) from the aggregates of --dry-run · $0.01 API-equivalent"]


def test_the_system_prompt_ships_in_the_package():
    prompt = resources.files("ccs.stat.commands").joinpath("narrate_prompt.txt").read_text(encoding="utf-8")

    assert "P1, P2" in prompt and "API-equivalent" in prompt and "Markdown" in prompt
    assert prompt.isascii()


def test_the_answer_is_kept_by_the_hash_of_the_call(fake_claude, claude, run, tmp_path):
    secret_week(fake_claude)
    run()
    claude.answer("Another answer.")

    code, out, err = run()

    assert (code, err) == (0, "")
    assert len(claude.calls) == 1  # the same numbers are not sent again
    assert ANSWER in out and out.splitlines()[-1] == "kept from 2026-12-02 12:00 · nothing was sent this time"
    (kept,) = (tmp_path / "cache" / "ccstat" / "narrate").glob("*.json")
    assert len(kept.stem) == 64 and ANSWER in kept.read_text(encoding="utf-8")
    assert "Another answer." in run("--period", "30d")[1]  # other numbers are asked again
    assert len(claude.calls) == 2


def test_narrate_json_says_whether_the_answer_was_kept(fake_claude, claude, run):
    secret_week(fake_claude)

    first = json.loads(run("--json")[1])
    second = json.loads(run("--json")[1])

    assert first == {"schema_version": 1, "label": "last 7 days (Nov 26 – Dec 2)", "empty": False, "text": ANSWER,
                     "cached": False, "cost_usd": 0.0123, "created": "2026-12-02T12:00:00+00:00",
                     "key": first["key"]}
    assert second == first | {"cached": True}
    assert len(claude.calls) == 1


def test_the_answer_is_printed_without_control_characters(fake_claude, claude, run):
    secret_week(fake_claude)
    claude.answer("Spend \x1b[2J\x1b]0;owned\x07 rose.\n\nSecond paragraph.\u202e")

    code, out, err = run()

    assert (code, err) == (0, "")
    assert not [char for char in "\x1b\x07\u202e" if char in out]
    assert "Second paragraph.\ufffd" in out.splitlines()  # one harmless character for one


def test_narrate_without_claude_says_what_to_do(fake_claude, claude, run, monkeypatch, tmp_path):
    secret_week(fake_claude)
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))

    code, out, err = run()

    assert (code, out) == (1, "")
    assert err == ("ccs stat: narrate runs Claude Code's `claude`, which is not on PATH; "
                   "ccs stat narrate --dry-run shows what it would send\n")


def test_a_failed_call_is_one_line_and_is_not_kept(fake_claude, claude, run):
    secret_week(fake_claude)
    failures = [
        ({"stdout": "", "stderr": "error: unknown option '--effort'\n", "code": 1},
         "ccs stat: claude -p failed (exit 1): error: unknown option '--effort'\n"),
        ({"text": "Exceeded the budget\x1b[0m", "is_error": True, "subtype": "error_max_budget_usd"},
         "ccs stat: claude -p failed: error_max_budget_usd: Exceeded the budget\ufffd[0m\n"),
        ({"stdout": "Not logged in"}, "ccs stat: claude -p gave no answer in JSON\n"),
        ({"text": None}, "ccs stat: claude -p gave no answer in JSON\n"),
    ]

    for reply, message in failures:
        claude.answer(**reply)
        assert run() == (1, "", message)

    claude.answer()
    assert run()[0] == 0
    assert len(claude.calls) == len(failures) + 1  # no failure was kept


def test_the_narrate_command_loads_no_rich():
    code = ("import sys, ccs.stat.commands.narrate; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
