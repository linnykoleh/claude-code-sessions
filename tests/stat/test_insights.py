"""The /insights layer: the enumerated fields of the facets that Claude Code's /insights keeps of each session it
judged, and nothing else of them; values normalized, any other value as 'other'; counts that are whole numbers above
zero; files that cannot be read skipped; how many of the period's sessions /insights judged; and `ccs stat habits
--insights` on the screen, in 24 rows with --compact and in --json."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from rich.cells import cell_len

from builders import FakeClaude
from ccs.stat.cli import main
from ccs.stat.ingest.insights import MAX_BYTES, OTHER, Facet, InsightsView, build_insights, facets_dir, read_facets
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.habits import render_habits
from ccs.stat.render.theme import DARK

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
# The free text of a facets file, and a goal category and a kind of friction that /insights made up: none of it may
# reach a facet, a screen or --json.
SECRETS = ("SECRET GOAL", "SECRET SUMMARY", "SECRET FRICTION", "SECRET INSTRUCTION", "secret_goal_category",
           "secret_made_up_friction")


def write_facet(config: Path, session_id: str, **fields: object) -> Path:
    """A facets file as /insights writes it, its free-text fields filled; `fields` replace the defaults."""
    facet = {
        "underlying_goal": "SECRET GOAL of the session",
        "goal_categories": {"secret_goal_category": 1},
        "outcome": "fully_achieved",
        "user_satisfaction_counts": {"satisfied": 2},
        "claude_helpfulness": "very_helpful",
        "session_type": "single_task",
        "friction_counts": {},
        "friction_detail": "SECRET FRICTION in one sentence",
        "primary_success": "correct_code_edits",
        "brief_summary": "SECRET SUMMARY in one sentence",
        "user_instructions_to_claude": ["SECRET INSTRUCTION"],
        "session_id": session_id,
    } | fields
    path = facets_dir(config) / f"{session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(facet, indent=2), encoding="utf-8")
    return path


def facet(session_id: str, **fields: object) -> Facet:
    """What read_facets gives for write_facet's defaults; `fields` replace them."""
    values: dict[str, object] = {
        "outcome": "fully_achieved", "session_type": "single_task", "helpfulness": "very_helpful",
        "primary_success": "correct_code_edits", "friction": {}, "satisfaction": {"satisfied": 2}} | fields
    return Facet(session_id=session_id, **values)  # type: ignore[arg-type]


# Reading the facets


def test_only_the_enumerated_fields_are_read(tmp_path):
    write_facet(tmp_path, "s1", friction_counts={"wrong_approach": 2, "secret_made_up_friction": 1})

    facets = read_facets(tmp_path)

    assert facets == {"s1": facet("s1", friction={"wrong_approach": 2, OTHER: 1})}
    assert not [secret for secret in SECRETS if secret in repr(facets)]


def test_values_are_normalized_and_any_other_value_counts_as_other(tmp_path):
    write_facet(tmp_path, "s1", outcome="Fully Achieved", claude_helpfulness="VERY-HELPFUL",
                session_type=" multi task ", primary_success="handled_complexity",  # /insights's own alias
                user_satisfaction_counts={"Likely Satisfied": 1, "unclear": 2, "over the moon": 1},
                friction_counts={"Wrong Approach": 1, "wrong_approach": 1, "Claude wrote to /etc/hosts": 3})
    write_facet(tmp_path, "s2", outcome="unclear", session_type="pair programming with a friend",
                claude_helpfulness=3, primary_success="  ")
    write_facet(tmp_path, "s3", outcome="вдалося")  # text that has no letter of a-z is no kind either

    facets = read_facets(tmp_path)

    assert facets["s1"] == facet("s1", session_type="multi_task", primary_success="multi_file_changes",
                                 friction={"wrong_approach": 2, OTHER: 3},
                                 satisfaction={"likely_satisfied": 1, "unsure": 2, OTHER: 1})
    assert facets["s2"] == facet("s2", outcome="unclear_from_transcript", session_type=OTHER, helpfulness=None,
                                 primary_success=None)
    assert facets["s3"].outcome == OTHER
    assert "etc" not in repr(facets) and "moon" not in repr(facets) and "friend" not in repr(facets)


def test_counts_are_whole_numbers_above_zero(tmp_path):
    write_facet(tmp_path, "s1", friction_counts={
        "buggy_code": 2.0, "tool_failed": 1.5, "wrong_approach": -1, "user_unclear": 0, "external_issue": True,
        "slow_or_verbose": "3", "excessive_changes": None, "misunderstood_request": [1]},
        user_satisfaction_counts=["happy"])
    path = facets_dir(tmp_path) / "s2.json"
    path.write_text('{"friction_counts": {"buggy_code": NaN, "tool_failed": Infinity, "wrong_approach": 1}}')

    facets = read_facets(tmp_path)

    assert (facets["s1"].friction, facets["s1"].satisfaction) == ({"buggy_code": 2}, {})
    assert facets["s2"] == Facet(session_id="s2", outcome=None, session_type=None, helpfulness=None,
                                 primary_success=None, friction={"wrong_approach": 1}, satisfaction={})


def test_files_that_cannot_be_read_are_skipped(tmp_path):
    assert read_facets(tmp_path) == {}  # no usage-data folder at all
    folder = facets_dir(tmp_path)
    folder.mkdir(parents=True)
    (folder / "broken.json").write_text("{not json")
    (folder / "list.json").write_text("[1, 2]")
    (folder / "folder.json").mkdir()
    (folder / "binary.json").write_bytes(b"\xff\xfe\x00\xd8garbage")
    (folder / "notes.txt").write_text(json.dumps({"outcome": "fully_achieved"}))
    (folder / "deep.json").write_text("[" * 100_000 + "]" * 100_000)
    (folder / "large.json").write_text(json.dumps({"outcome": "fully_achieved", "brief_summary": "x" * MAX_BYTES}))
    write_facet(tmp_path, "ok")

    assert list(read_facets(tmp_path)) == ["ok"]

    other = tmp_path / "other"
    facets_dir(other).parent.mkdir(parents=True)
    facets_dir(other).write_text("a file where the folder should be")
    assert read_facets(other) == {}


# The period's sessions


def test_the_counts_are_of_the_period_sessions_that_insights_judged(tmp_path):
    write_facet(tmp_path, "s1", friction_counts={"wrong_approach": 2}, user_satisfaction_counts={"happy": 1})
    write_facet(tmp_path, "s2", outcome="mostly_achieved", claude_helpfulness="essential", session_type="exploration",
                friction_counts={"buggy_code": 1, "wrong_approach": 1, "secret_made_up_friction": 4},
                user_satisfaction_counts={"satisfied": 1, "frustrated": 1})
    write_facet(tmp_path, "s3", outcome="not_achieved", primary_success="none", session_type="exploration")
    write_facet(tmp_path, "s9", outcome="partially_achieved")  # a session outside the period

    view = build_insights(read_facets(tmp_path), ["s1", "s2", "s3", "s4"])

    assert view == InsightsView(
        sessions=4, judged=3, achieved=pytest.approx(2 / 3),
        outcome={"fully_achieved": 1, "mostly_achieved": 1, "not_achieved": 1},
        helpfulness={"essential": 1, "very_helpful": 2},
        satisfaction={"happy": 1, "satisfied": 3, "frustrated": 1},
        session_type={"exploration": 2, "single_task": 1},
        primary_success={"correct_code_edits": 2, "none": 1},
        friction={"wrong_approach": 3, "buggy_code": 1, OTHER: 4})


def test_without_facets_no_session_is_judged(tmp_path):
    view = build_insights(read_facets(tmp_path), ["s1", "s2"])

    assert view == InsightsView(sessions=2, judged=0, achieved=None, outcome={}, helpfulness={}, satisfaction={},
                                session_type={}, primary_success={}, friction={})


def test_the_insights_layer_loads_no_rich():
    code = ("import sys, ccs.stat.ingest.insights; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# ccs stat habits --insights


def sessions(fake: FakeClaude, n: int = 3) -> list[str]:
    """`n` sessions of a prompt and a reply each, on the last days before NOW; their ids."""
    ids = []
    for k in range(n):
        start = NOW - timedelta(days=k + 1)
        s = fake.session("/work/alpha", f"session-{k}")
        s.prompt(start)
        s.assistant(start, output=1_000, read=95_000, cw1h=5_000)
        ids.append(s.session_id)
    return ids


@pytest.fixture
def run(monkeypatch, capsys):
    """run(*flags) → (exit code, stdout, stderr) of `ccs stat habits` at 80 columns without colour, in UTC."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def go(*flags: str) -> tuple[int, str, str]:
        code = main(["habits", "--tz", "UTC", "--color", "never", "--width", "80", "--period", "7d", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return go


def section(screen: str) -> list[str]:
    """The lines of the screen from the heading 'Insights' on."""
    lines = screen.splitlines()
    first = next(n for n, line in enumerate(lines) if line.startswith("Insights"))
    return lines[first:]


def test_habits_insights_shows_how_insights_judged_the_period(fake_claude, run):
    first, second, _ = sessions(fake_claude)
    write_facet(fake_claude.root, first, friction_counts={"wrong_approach": 2, "secret_made_up_friction": 1})
    write_facet(fake_claude.root, second, outcome="partially_achieved",
                user_satisfaction_counts={"likely_satisfied": 1}, friction_counts={"buggy_code": 1})

    code, screen, err = run("--insights")

    assert (code, err) == (0, "")
    assert section(screen) == [
        "Insights · /insights judged 2 of 3 sessions",
        "outcome       50% fully or mostly achieved · fully achieved 1",
        "              partially achieved 1",
        "helpfulness   very helpful 2",
        "satisfaction  satisfied 2 · likely satisfied 1",
        "session type  single task 2",
        "success       correct code edits 2",
        "friction      wrong approach 2 · buggy code 1 · other 1",
        "a model's estimates, of the sessions /insights analysed",
        "run /insights in Claude Code to judge the newer ones",
    ]
    assert not [secret for secret in SECRETS if secret in screen]
    assert "Insights" not in run()[1]  # only with --insights


def test_habits_insights_without_facets_says_how_to_get_them(fake_claude, run):
    sessions(fake_claude)

    code, screen, err = run("--insights")

    assert (code, err) == (0, "")
    assert section(screen) == ["Insights · /insights judged none of 3 sessions",
                               "run /insights in Claude Code to judge them"]
    assert section(run("--insights", "--no-advice")[1]) == ["Insights · /insights judged none of 3 sessions"]


def test_habits_insights_with_compact_takes_one_line(fake_claude, run):
    first, *_ = sessions(fake_claude)
    write_facet(fake_claude.root, first)

    code, screen, err = run("--insights", "--compact")

    assert (code, err) == (0, "")
    assert len(screen.splitlines()) <= 24
    assert "Insights · 100% fully or mostly achieved · /insights judged 1 of 3 sessions" in screen.splitlines()
    assert screen.splitlines()[-1].startswith("The 15 checks in detail")
    narrow = run("--insights", "--compact", "--width", "60")[1]  # the numbers stay whole
    assert "Insights · 100% fully or mostly achieved · 1 of 3 judged" in narrow.splitlines()


def test_habits_insights_json_carries_the_counts(fake_claude, run):
    first, *_ = sessions(fake_claude)
    write_facet(fake_claude.root, first, friction_counts={"secret_made_up_friction": 1})

    code, out, err = run("--insights", "--json")

    doc = json.loads(out)
    assert (code, err) == (0, "")
    assert doc["insights"] == {
        "sessions": 3, "judged": 1, "achieved": 1.0, "outcome": {"fully_achieved": 1},
        "helpfulness": {"very_helpful": 1}, "satisfaction": {"satisfied": 2}, "session_type": {"single_task": 1},
        "primary_success": {"correct_code_edits": 1}, "friction": {OTHER: 1}}
    assert [r["id"] for r in doc["results"]][:2] == ["L1", "A3"]  # the habits are all there
    assert not [secret for secret in SECRETS if secret in out]
    assert "insights" not in json.loads(run("--json")[1])


def test_habits_insights_with_no_data_says_so(run):
    code, screen, err = run("--insights")

    assert (code, err) == (0, "")
    assert screen.splitlines()[1:] == ["No Claude Code sessions in this period.", "Try --period all."]


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_the_insights_section_keeps_to_the_width(tmp_path, width):
    for n in range(12):
        write_facet(tmp_path, f"s{n}", outcome=("fully_achieved", "mostly_achieved", "partially_achieved",
                                               "not_achieved", "unclear_from_transcript")[n % 5],
                    claude_helpfulness=("essential", "very_helpful", "moderately_helpful", "slightly_helpful",
                                        "unhelpful")[n % 5],
                    friction_counts={"misunderstood_request": n, "wrong_file_or_location": 1, "user_stopped_early": 2,
                                     "claude_got_blocked": 1, "user_rejected_action": 1, "excessive_changes": 1},
                    user_satisfaction_counts={"likely_satisfied": 1, "dissatisfied": 1, "delighted": 1})
    insights = build_insights(read_facets(tmp_path), [f"s{n}" for n in range(20)])
    view = habits_view()

    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_habits(view, DARK, width=width, insights=insights))
    lines = section(console.export_text())

    assert max(cell_len(line) for line in lines) <= width
    assert not [line for line in lines if "…" in line]
    assert lines[0] == "Insights · /insights judged 12 of 20 sessions"
    assert "50% fully or mostly achieved" in lines[1]


def habits_view():
    """A habits view of a period with one session, for drawing the section beneath it."""
    from ccs.stat.metrics.checks import HabitsView

    return HabitsView(label="last 7 days (Nov 26 – Dec 2)", empty=False, previous_label="previous 7 days",
                      covered=False, advice=True, dimensions=[], strengths=[], opportunities=[], results=[], info=[])
