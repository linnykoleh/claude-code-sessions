"""`ccs stat habits`: the verdict on the period's habits in four dimensions, the strengths, up to three opportunities
(the worst problem of each failing dimension first, each with the share of usage it is about and its page of the
docs), each dimension against the previous period only when the transcripts cover it, every check in detail, the
rhythm of the work and the parallel sessions for information, --no-advice and CCSTAT_MUTE, --json and --csv with the
results of the screen, the empty state, and the screen from 60 to 120 columns and in 24 rows on demo data."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from builders import FakeClaude
from ccs.stat.cli import main
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.checks import DIMENSIONS, HabitsView, build_habits, load_rules
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import Period, parse_period
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.habits import render_habits
from ccs.stat.render.theme import DARK, LIGHT
from ccs.stat.render.verdict import dimension_marks

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
CHECKS = ("L1", "A3", "L2", "A5", "A6", "B1", "C1", "D1", "D2", "B3", "E1", "C3", "A0", "A1", "A2")
DOCS = "https://code.claude.com/docs/en/"

Build = Callable[[FakeClaude], None]


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def last(name: str) -> Period:
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def draw(view: HabitsView, width: int, *, compact: bool = False, theme=DARK) -> str:
    """What a pipe or a NO_COLOR terminal of `width` columns shows."""
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_habits(view, theme, width=width, compact=compact))
    return console.export_text()


def line_of(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


def blocks(screen: str, heading: str) -> dict[str, list[str]]:
    """The lines of each check under 'Checks', or of each figure under 'Info', by its id: its first line, then the
    lines indented under it, stripped, up to the blank line that ends the section."""
    lines = screen.splitlines()
    found: dict[str, list[str]] = {}
    for line in lines[lines.index(line_of(screen, heading)) + 1:]:
        if not line.strip():
            break
        if line.startswith(" "):
            found[next(reversed(found))].append(line.strip())  # under the check or figure above
        else:
            found[line.split()[2 if heading == "Checks" else 0]] = [line]  # '▲ WATCH  L1  …', 'F1  work rhythm  …'
    return found


def assert_detailed_whole(view: HabitsView, screen: str, width: int) -> None:
    """Every check's target, advice and page of the docs, and every figure's advice and page, are on the screen
    whole: the lines under a check or a figure go on to another line rather than being cut. A check takes four lines
    at most, five below 80 columns, where an advice may need two."""
    checks = blocks(screen, "Checks")
    for result in view.results:
        first, *below = checks[result.id]
        assert not [line for line in below if "…" in line], (width, below)
        whole = " ".join([first, *below])
        for part in (f"target {result.target_text}", result.advice, result.link.removeprefix(DOCS)):
            assert part in whole, (width, result.id, part, below)
        assert len(below) <= (3 if width >= 80 else 4), (width, below)
    figures = blocks(screen, "Info")
    for figure in view.info:
        whole = " ".join(figures[figure.id])
        assert "…" not in whole, (width, whole)
        assert figure.advice in whole and (figure.link or "").removeprefix(DOCS) in whole, (width, whole)


def sessions(fake: FakeClaude, first: datetime, n: int = 10, *, effort: str = "high", project: str = "/work/alpha",
             interrupted: int = 0) -> None:
    """`n` sessions, the k-th of them on the day `first` + k % 7, each a prompt and a reply of Opus 5.5 at `effort`
    ($0.079, 95% of its input from the cache); the first `interrupted` of them are interrupted three times."""
    for k in range(n):
        start = first + timedelta(days=k % 7, minutes=k)
        s = fake.session(project, f"{first:%m%d}-{k:02d}")
        s.prompt(start)
        s.assistant(start, effort=effort, output=1_000, read=95_000, cw1h=5_000)
        for minute in range(3 if k < interrupted else 0):
            s.interrupt(start + timedelta(minutes=minute + 1))


@pytest.fixture
def archive(tmp_path) -> Iterator[Callable[[Build], Store]]:
    """archive(build) → an archive synced from a fake Claude Code folder that build(fake) filled; closed after the
    test."""
    opened: list[Store] = []

    def make(build: Build) -> Store:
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
    """run(*flags) → (exit code, stdout, stderr) of `ccs stat habits` at 80 columns without colour, in UTC, at noon UTC
    on Wednesday, Dec 2, 2026."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def go(*flags: str) -> tuple[int, str, str]:
        code = main(["habits", "--tz", "UTC", "--color", "never", "--width", "80", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return go


# The view


def test_trend_is_na_without_covered_previous_period(archive):
    """A week at high effort after one at max: the limits are better than they were. The transcripts must cover the
    whole previous week for a trend, and a dimension needs a status with data in both weeks."""
    def covered(fake: FakeClaude) -> None:
        sessions(fake, at(11, 19), effort="max")  # Nov 19 – 25: max effort, A3 fix
        sessions(fake, at(11, 26))  # Nov 26 – Dec 2

    def uncovered(fake: FakeClaude) -> None:
        sessions(fake, at(11, 22), n=1)  # the transcripts begin on Nov 22, in the middle of the previous week
        sessions(fake, at(11, 26))

    def thin(fake: FakeClaude) -> None:
        sessions(fake, at(11, 19), n=3)  # covered, but three sessions are too few to judge
        sessions(fake, at(11, 26))

    trend, missing, few = (build_habits(Dataset.load(archive(build), last("7d"), PRICES))
                           for build in (covered, uncovered, thin))

    assert (trend.covered, trend.previous_label) == (True, "previous 7 days (Nov 19 – Nov 25)")
    assert [(d.dimension, d.status, d.previous, d.trend) for d in trend.dimensions] == [
        ("limits", "good", "fix", "better"), ("quality", "good", "good", "same"),
        ("autonomy", "good", "good", "same"), ("spend", "good", "good", "same")]
    assert not missing.covered
    assert [(d.dimension, d.status, d.previous, d.trend) for d in missing.dimensions] == [
        (dimension, "good", None, None) for dimension in DIMENSIONS]
    assert few.covered and [(d.previous, d.trend) for d in few.dimensions] == [("na", None)] * 4

    screen = draw(trend, 80)
    assert line_of(screen, "Trend") == "Trend · against the previous 7 days (Nov 19 – Nov 25)"
    assert line_of(screen, "limits ").split() == ["limits", "✓", "GOOD", "was", "✗", "FIX", "better"]
    assert line_of(screen, "spend ").split() == ["spend", "✓", "GOOD", "was", "✓", "GOOD", "same"]
    assert line_of(draw(few, 80), "autonomy ").split() == ["autonomy", "✓", "GOOD", "was", "·", "N/A", "n/a"]
    screen = draw(missing, 80)
    trend = screen.splitlines().index(line_of(screen, "Trend"))
    assert [line.rstrip() for line in screen.splitlines()[trend:trend + 2]] == [
        "Trend · against the previous 7 days (Nov 19 – Nov 25)", "n/a: the transcripts do not cover all of it"]
    assert not [line for line in screen.splitlines() if line.startswith(DIMENSIONS)]  # no row without a trend


def test_a_side_without_data_reads_n_a_on_the_verdict_line(archive):
    """The verdict's line gives each side its mark alone, and '·', N/A's mark, also separates the sides: a side that
    no check could judge, as in a new user's first days, reads 'n/a' instead. The overview and ccs stat project draw the
    line with the same helper (render.verdict.dimension_marks)."""
    def few(fake: FakeClaude) -> None:
        sessions(fake, at(11, 26), n=3)  # fewer sessions than any check needs

    view = build_habits(Dataset.load(archive(few), last("7d"), PRICES))

    assert line_of(draw(view, 80), "Verdict") == "Verdict     limits n/a · quality n/a · autonomy n/a · spend n/a"
    assert [mark.plain for mark in dimension_marks([("limits", "watch"), ("spend", "na"), ("quality", "fix"),
                                                    ("autonomy", "good")])] == [
        "limits ▲", "spend n/a", "quality ✗", "autonomy ✓"]


def test_strengths_come_first_then_the_worst_problem_of_each_failing_dimension(archive):
    """Ten sessions at max effort, three of them interrupted three times: the limits fail on max effort (fix, all of
    the usage) and autonomy on the interruptions (watch, three sessions of ten). The strengths are the good results
    about the most usage, three at most."""
    def build(fake: FakeClaude) -> None:
        sessions(fake, at(11, 26), effort="max", interrupted=3)

    view = build_habits(Dataset.load(archive(build), last("7d"), PRICES))
    screen = draw(view, 100)

    assert [(r.id, r.status) for r in view.opportunities] == [("A3", "fix"), ("C3", "watch")]
    assert [(r.id, r.status) for r in view.strengths] == [("B1", "good"), ("A2", "good"), ("L1", "good")]
    lines = [line.rstrip() for line in screen.splitlines()]
    text = "\n".join(lines)
    assert lines.index("Strengths") < lines.index("Opportunities") < lines.index(line_of(text, "Trend")) < lines.index(
        line_of(text, "Checks"))
    first = lines.index("Opportunities") + 1
    rows = [n for n in range(first, lines.index(line_of(text, "Trend"))) if lines[n].startswith(("✓", "▲", "✗"))]
    assert [lines[n].split()[:4] for n in rows] == [["✗", "FIX", "limits", "max"], ["▲", "WATCH", "autonomy",
                                                                                    "interruptions:"]]
    # Under each: the thing to do, whole (its row has no room for C3's whole), the share of usage it is about and
    # its page of the docs, going on to another line at a ' · '
    below = [" · ".join(line.strip() for line in lines[start + 1:end] if line)
             for start, end in zip(rows, [*rows[1:], lines.index(line_of(text, "Trend"))], strict=True)]
    assert below == [
        f"{view.opportunities[0].advice} · 100% of usage · best-practices#change-the-model-and-effort",
        f"{view.opportunities[1].advice} · 30% of usage · best-practices#steer-the-session"]
    assert view.opportunities[1].advice == f"90 in 100 prompts: {load_rules()['checks']['C3']['advice']}"


def test_every_check_is_detailed_with_its_value_target_advice_and_docs(archive):
    def build(fake: FakeClaude) -> None:
        sessions(fake, at(11, 26), effort="max", interrupted=3)

    view = build_habits(Dataset.load(archive(build), last("7d"), PRICES))
    lines = draw(view, 120).splitlines()
    details = lines[lines.index(line_of("\n".join(lines), "Checks")) + 1:]

    assert line_of("\n".join(lines), "Checks") == f"Checks · docs pages under {DOCS}"
    for result in view.results:
        (row,) = [n for n, line in enumerate(details) if line[9:].startswith(f"{result.id}  {result.title} ")]
        assert details[row].split()[:2] == {"good": ["✓", "GOOD"], "watch": ["▲", "WATCH"], "fix": ["✗", "FIX"],
                                            "na": ["·", "N/A"]}[result.status]
        assert result.value_text in details[row] and details[row].rstrip().endswith(f"target {result.target_text}")
        below = details[row + 1].strip()
        assert below == " · ".join(part for part in (result.advice, result.link.removeprefix(DOCS)) if part)


def test_no_advice_leaves_out_the_strengths_the_opportunities_and_every_advice(archive, run, fake_claude):
    def build(fake: FakeClaude) -> None:
        sessions(fake, at(11, 26), effort="max", interrupted=3)

    view = build_habits(Dataset.load(archive(build), last("7d"), PRICES), no_advice=True)
    screen = draw(view, 120)
    texts = [rule[text] for rule in load_rules()["checks"].values() for text in ("advice", "strength") if text in rule]

    assert (view.advice, view.strengths, view.opportunities) == (False, [], [])
    assert {r.advice for r in view.results} == {""} and {info.advice for info in view.info} == {""}
    assert "Strengths" not in screen and "Opportunities" not in screen
    assert not [text for text in texts if text in screen]
    assert line_of(screen, "Verdict").split()[1:3] == ["limits", "✗"]  # the verdict and the details stay
    assert line_of(screen, "Checks").rstrip() == "Checks"  # no advice, no docs

    sessions(fake_claude, at(11, 26), effort="max")
    advised, plain = main_screen(run, "--period", "7d"), main_screen(run, "--period", "7d", "--no-advice")
    assert "Opportunities" in advised and "Opportunities" not in plain
    assert line_of(advised, "Verdict") == line_of(plain, "Verdict")


def main_screen(run, *flags: str) -> str:
    """What `ccs stat habits` prints with `flags`, which must succeed."""
    code, out, err = run(*flags)
    assert (code, err) == (0, "")
    return out


def test_muted_checks_and_figures_are_left_out(archive, monkeypatch):
    def build(fake: FakeClaude) -> None:
        sessions(fake, at(11, 26), effort="max")

    monkeypatch.setenv("CCSTAT_MUTE", "A3,f2")
    view = build_habits(Dataset.load(archive(build), last("7d"), PRICES))
    screen = draw(view, 120)

    assert "A3" not in [r.id for r in view.results] and [info.id for info in view.info] == ["F1"]
    assert "max effort" not in screen and "parallel sessions" not in screen and "work rhythm" in screen


# The command


def test_habits_with_no_data_says_so(tmp_path, run, golden):
    code, screen, err = run()  # no Claude Code folder at all

    assert (code, err) == (0, "")
    assert screen.splitlines() == ["Habits · last 30 days (Nov 3 – Dec 2)", "No Claude Code sessions in this period.",
                                   "Try --period all."]
    golden("habits_empty_80", screen)
    (tmp_path / "claude" / "projects").mkdir(parents=True)  # a folder without transcripts
    assert run() == (0, screen, "")
    FakeClaude(tmp_path / "claude").session("/work/alpha").api_error(NOW - timedelta(hours=1))  # <synthetic> only
    assert run() == (0, screen, "")
    assert run("--project", "alpha")[1].splitlines()[-1] == "Try --period all, or without --project."

    code, out, err = run("--json")
    doc = json.loads(out)
    assert (code, err, doc["empty"], doc["strengths"], doc["opportunities"]) == (0, "", True, [], [])
    assert [(r["id"], r["status"]) for r in doc["results"]] == [(check, "na") for check in CHECKS]


def test_habits_json_and_csv_carry_the_results_of_the_screen(fake_claude, run):
    sessions(fake_claude, at(11, 26), effort="max", interrupted=3)

    screen = main_screen(run, "--period", "7d", "--width", "120")
    doc = json.loads(main_screen(run, "--period", "7d", "--json"))
    rows = main_screen(run, "--period", "7d", "--csv").splitlines()

    assert (doc["schema_version"], doc["label"], doc["empty"], doc["advice"]) == (
        1, "last 7 days (Nov 26 – Dec 2)", False, True)
    assert (doc["previous_label"], doc["covered"]) == ("previous 7 days (Nov 19 – Nov 25)", False)
    assert [d["dimension"] for d in doc["dimensions"]] == list(DIMENSIONS)
    assert doc["dimensions"][0] == {"dimension": "limits", "status": "fix", "previous": None, "trend": None}
    assert [r["id"] for r in doc["results"]] == list(CHECKS)
    assert [r["id"] for r in doc["opportunities"]] == ["A3", "C3"]
    a3 = next(r for r in doc["results"] if r["id"] == "A3")
    assert (a3["status"], a3["value_text"], a3["impact"]) == ("fix", "100% of usage", pytest.approx(1.0))
    assert a3["link"] == load_rules()["checks"]["A3"]["link"]
    assert [info["id"] for info in doc["info"]] == ["F1", "F2"]
    for result in doc["results"]:  # the screen shows each check's value as the JSON gives it
        assert f"{result['id']}  {result['title']}" in screen and result["value_text"] in screen
    assert rows[0] == "id,dimension,title,status,value_text,target_text,advice,impact,link"
    assert [row.split(",")[0] for row in rows[1:]] == list(CHECKS)


def test_the_habits_model_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.checks, ccs.stat.commands.habits; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The screen


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> dict[str, HabitsView]:
    """The demo's last 30 days to Dec 2, 2026, in UTC, and its last 14 days, whose previous 14 the transcripts cover.
    The folders are the fixture's own, never the environment's: Claude Code's folder holds a CLAUDE.md of 145
    lines for B3, and the demo's project folders do not exist."""
    root = tmp_path_factory.mktemp("habits-demo")
    claude = make_demo(root / "claude", today=NOW.date())
    (claude / "CLAUDE.md").write_text("Keep the tests green.\n" * 145, encoding="utf-8")
    store = Store.open(root / "archive.db")
    try:
        sync(store, claude, workers=1)
        views = {name: build_habits(Dataset.load(store, last(name), PRICES), config_dir=claude)
                 for name in ("30d", "14d")}
        views["no_advice"] = build_habits(Dataset.load(store, last("30d"), PRICES), config_dir=claude,
                                          no_advice=True)
    finally:
        store.close()
    return views


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_habits_screen_renders_at_60_80_100_120_columns(demo, golden, width):
    view = demo["30d"]
    text = draw(view, width)

    golden(f"habits_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width  # golden() ignores trailing spaces, so check the width
    assert_detailed_whole(view, text, width)  # a full report has no height to keep to: --compact does
    assert "API-equivalent at list price" in text
    assert view.strengths and view.opportunities and not view.covered  # the transcripts begin on Oct 22
    assert {r.status for r in view.results} == {"good", "watch", "fix", "na"}  # every badge has a row


def test_habits_screen_with_a_trend_and_without_advice(demo, golden):
    golden("habits_trend_80", draw(demo["14d"], 80))
    golden("habits_no_advice_80", draw(demo["no_advice"], 80))
    assert demo["14d"].covered and all(d.trend is not None for d in demo["14d"].dimensions)
    for view in (demo["14d"], demo["no_advice"]):
        for width in (60, 120):
            assert max(cell_len(line) for line in draw(view, width).splitlines()) <= width
    for width in (60, 80, 100, 120):
        assert_detailed_whole(demo["14d"], draw(demo["14d"], width), width)


def test_habits_screen_with_compact_fits_a_24_row_terminal(demo, golden):
    golden("habits_compact_80", draw(demo["30d"], 80, compact=True))
    for view in demo.values():
        for width in (60, 80, 100, 120):
            lines = draw(view, width, compact=True).splitlines()
            assert len(lines) <= 24, width
            assert max(cell_len(line) for line in lines) <= width, width
            assert lines[0].startswith("Habits · ") and lines[0].endswith(" · cost = API-equivalent at list price")


def test_the_themes_change_the_colours_and_nothing_else(demo):
    def colored(theme) -> tuple[str, str]:
        console = make_console(color="always", width=100, record=True, file=io.StringIO(),
                               env={"COLORTERM": "truecolor"})
        console.print(render_habits(demo["30d"], theme, width=100))
        return console.file.getvalue(), console.export_text()

    (dark, dark_text), (light, light_text) = colored(DARK), colored(LIGHT)

    assert dark_text == light_text == draw(demo["30d"], 100)
    assert "\x1b[" in dark and dark != light


def test_b3_reads_claude_codes_own_folder_given_to_it(tmp_path, archive):
    """The command gives the view Claude Code's folder; the projects' folders come from the sessions."""
    folder = tmp_path / "work" / "beta"
    (folder / "CLAUDE.md").parent.mkdir(parents=True)
    (folder / "CLAUDE.md").write_text("x\n" * 120, encoding="utf-8")
    own = tmp_path / "own"
    own.mkdir()
    (own / "AGENTS.md").write_text("x\n" * 260, encoding="utf-8")

    def build(fake: FakeClaude) -> None:
        sessions(fake, at(11, 26), project=str(folder))

    ds = Dataset.load(archive(build), last("7d"), PRICES)
    b3 = {r.id: r for r in build_habits(ds, config_dir=own).results}["B3"]
    alone = {r.id: r for r in build_habits(ds, config_dir=Path(tmp_path / "missing")).results}["B3"]

    assert (b3.status, b3.value_text) == ("watch", "longest 260 lines")
    assert (alone.status, alone.value_text) == ("good", "longest 120 lines")
