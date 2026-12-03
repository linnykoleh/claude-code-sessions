"""`ccs stat code`: the lines added and removed on each day, in each project and by each kind of agent, the files
created and edited, the web pages fetched and the searches run, the commits, pushes and pull requests, the dollars per
100 lines changed, --json and --csv with the numbers of the screen, --anonymize, the empty state, the two-sided bars of
the days in colour and without, and the screen from 60 to 120 columns and in 24 rows. The no-data test covers
`ccs stat tools` too."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from operator import itemgetter

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from builders import FakeClaude
from ccs.stat.cli import main
from ccs.stat.ingest.history import import_history
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money, total_cost
from ccs.stat.metrics.code import CodeView, build_code
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.projects import build_projects
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.fmt import fmt_day, fmt_int
from ccs.stat.render.screens.code import DivergingBar, render_code
from ccs.stat.render.theme import get_theme
from ccs.stat.render.widgets import UP

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
DARK = get_theme("dark")
MINUS = "\u2212"  # the minus sign, not the hyphen
PATCH = [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 3, "lines": [" a", "-b", "+c", "+d"]}]  # +2 -1
NOT_FOUND = "<tool_use_error>String to replace not found in file.</tool_use_error>"


def at(month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def last(name: str):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def edit(path: str) -> tuple[str, dict]:
    return "Edit", {"file_path": path, "old_string": "a\nb\n", "new_string": "a\nc\nd\n"}


def edited(path: str) -> dict:
    return {"filePath": path, "oldString": "a\nb\n", "newString": "a\nc\nd\n", "originalFile": None,
            "structuredPatch": PATCH, "userModified": False, "replaceAll": False}


def write(path: str, text: str) -> tuple[str, dict]:
    return "Write", {"file_path": path, "content": text}


def created(path: str, text: str) -> dict:
    return {"type": "create", "filePath": path, "content": text, "structuredPatch": [], "originalFile": None}


def bash(command: str) -> tuple[str, dict]:
    return "Bash", {"command": command}


def draw(view: CodeView, width: int, *, compact: bool = False, hint: str | None = None) -> str:
    """What a pipe or a NO_COLOR terminal of `width` columns shows."""
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_code(view, DARK, width=width, compact=compact, hint=hint))
    return console.export_text()


def line_of(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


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
        import_history(store, fake.root)
        return store

    yield make
    for store in opened:
        store.close()


@pytest.fixture
def run(monkeypatch, capsys):
    """run(command, *flags) → (exit code, stdout, stderr) of `ccs stat <command>` at 80 columns without colour, in UTC,
    at noon UTC on Wednesday, Dec 2, 2026."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def go(command: str, *flags: str) -> tuple[int, str, str]:
        code = main([command, "--tz", "UTC", "--color", "never", "--width", "80", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return go


def two_projects(fake: FakeClaude) -> None:
    """alpha on Dec 1: the main thread edits a.py and b.py (+2 −1 each) and creates new.py (3 lines), one edit fails,
    and an Explore subagent edits a.py (+2 −1). beta on Dec 2: a workflow agent writes w.py (4 lines) and edits c.py
    without results, as workflow agents leave them, so the lines come from its input."""
    s1 = fake.session("/work/alpha", "s1")
    s1.prompt(at(12, 1, 9))
    ids = s1.assistant(at(12, 1, 9), output=100_000, tool_uses=[
        edit("/work/alpha/a.py"), write("/work/alpha/new.py", "x\ny\nz"), edit("/work/alpha/a.py"),
        edit("/work/alpha/b.py")])
    s1.tool_result(at(12, 1, 9, 1), ids[0], tool_use_result=edited("/work/alpha/a.py"))
    s1.tool_result(at(12, 1, 9, 2), ids[1], tool_use_result=created("/work/alpha/new.py", "x\ny\nz"))
    s1.tool_result(at(12, 1, 9, 3), ids[2], is_error=True, tool_use_result=NOT_FOUND)  # a failed edit changed nothing
    s1.tool_result(at(12, 1, 9, 4), ids[3], tool_use_result=edited("/work/alpha/b.py"))
    agent = s1.subagent("Explore")
    agent.task_prompt(at(12, 1, 10))
    ids = agent.assistant(at(12, 1, 10), output=50_000, tool_uses=[edit("/work/alpha/a.py")])
    agent.tool_result(at(12, 1, 10, 1), ids[0], tool_use_result=edited("/work/alpha/a.py"))
    s2 = fake.session("/work/beta", "s2")
    s2.prompt(at(12, 2, 9))
    s2.assistant(at(12, 2, 9), output=50_000)
    flow = s2.workflow("wf_1")
    flow.task_prompt(at(12, 2, 10))
    ids = flow.assistant(at(12, 2, 10), output=100_000, tool_uses=[write("/work/beta/w.py", "1\n2\n3\n4"),
                                                                    edit("/work/beta/c.py")])
    flow.tool_result(at(12, 2, 10, 1), ids[0])
    flow.tool_result(at(12, 2, 10, 2), ids[1])


# The numbers


def test_code_lines_match_edit_rows(archive):
    ds = Dataset.load(archive(two_projects), last("7d"), PRICES, with_previous=False)
    view = build_code(ds)

    edits = ds.edits
    assert (view.lines_added, view.lines_removed) == (15, 4)
    assert (view.lines_added, view.lines_removed) == (sum(e.added for e in edits), sum(e.removed for e in edits))
    # The days before the transcripts begin have no data, which is not zero.
    assert view.daily == [*[(date(2026, 11, d), None, None) for d in range(26, 31)],
                          (date(2026, 12, 1), 9, 3), (date(2026, 12, 2), 6, 1)]
    for day, added, removed in view.daily[-2:]:
        assert (added, removed) == (sum(e.added for e in edits if e.day == day),
                                    sum(e.removed for e in edits if e.day == day))
    assert view.by_project == [("alpha", 9, 3, 3), ("beta", 6, 1, 2)]  # most lines changed first
    assert [(row.label, row.lines_added, row.lines_removed, row.files) for row in build_projects(ds, sort="lines")
            if row.lines_added or row.lines_removed] == view.by_project  # as `ccs stat projects` counts them
    assert view.by_agent_kind == {"main": (7, 2), "subagent": (2, 1), "workflow": (6, 1)}
    # new.py was created; w.py too as far as anyone can tell, since a Write without its result looks like one.
    assert (view.files_created, view.files_edited) == (2, 3)
    assert view.cost == total_cost(ds.msgs)
    assert view.usd_per_100_lines == pytest.approx(view.cost.usd / 19 * 100)
    assert not view.empty


def test_commits_and_pushes_count_successful_chained_commands(archive):
    def build(fake: FakeClaude) -> None:
        s1 = fake.session("/work/alpha", "s1")
        s1.prompt(at(12, 1, 9))
        ids = s1.assistant(at(12, 1, 9), output=1_000, tool_uses=[
            bash("git commit -m one"),
            bash("git add -A && git commit -m two && git push"),  # a commit and a push
            bash("uv run pytest && git commit -m three"),  # failed: no commit
            bash('git commit -m "then git push"'),  # a commit: the push is in its message
            bash("git status"),
            bash("git push origin main"),  # never answered: nothing says it ran
            ("WebFetch", {"url": "https://example.com/a"}),
            ("WebFetch", {"url": "https://example.com/b"}),
            ("WebSearch", {"query": "rich reverse video"}),
        ])
        for n, tool_use_id in enumerate(ids):
            if n != 5:
                s1.tool_result(at(12, 1, 9, 1, n), tool_use_id, is_error=n in (2, 7))
        s1.pr_link(at(12, 1, 9, 5), "org/alpha", 12)
        s1.pr_link(at(12, 1, 9, 6), "org/alpha", 12)  # Claude Code writes the link again and again
        s1.pr_link(at(12, 1, 9, 7), "org/alpha", 13)
        agent = s1.subagent("general-purpose")
        agent.task_prompt(at(12, 1, 10))
        ids = agent.assistant(at(12, 1, 10), output=1_000, tool_uses=[bash("git push")])  # an agent's push counts
        agent.tool_result(at(12, 1, 10, 1), ids[0])
        s2 = fake.session("/work/alpha", "s2")
        s2.prompt(at(12, 2, 9))
        s2.assistant(at(12, 2, 9), output=1_000)
        s2.pr_link(at(12, 2, 9, 1), "org/alpha", 13)  # the same pull request, linked in another session

    view = build_code(Dataset.load(archive(build), last("7d"), PRICES, with_previous=False))

    assert (view.commits, view.pushes, view.prs) == (3, 2, 2)
    assert (view.web_fetches, view.web_searches) == (2, 1)  # calls, whatever their outcome
    assert (view.lines_added, view.lines_removed, view.usd_per_100_lines) == (0, 0, None)  # no line changed
    assert not view.empty  # commits and pages are something to show


def test_dollars_per_100_lines_are_a_lower_bound_when_a_model_has_no_price(archive):
    def build(fake: FakeClaude) -> None:
        s1 = fake.session("/work/alpha", "s1")
        s1.prompt(at(12, 1, 9))
        ids = s1.assistant(at(12, 1, 9), output=100_000, tool_uses=[edit("/work/alpha/a.py")])  # $2.00
        s1.tool_result(at(12, 1, 9, 1), ids[0], tool_use_result=edited("/work/alpha/a.py"))
        s1.assistant(at(12, 1, 9, 2), model="claude-future-9", output=10_000)

    view = build_code(Dataset.load(archive(build), last("7d"), PRICES, with_previous=False))

    assert view.cost == Money(pytest.approx(2.0), True)
    assert view.usd_per_100_lines == pytest.approx(2.0 / 3 * 100)
    screen = draw(view, 80)
    assert "$66.67+ per 100 lines" in line_of(screen, "Lines · ")


def test_anonymize_names_the_projects_as_ccstat_projects_does(archive):
    ds = Dataset.load(archive(two_projects), last("7d"), PRICES, with_previous=False)

    hidden = {row.lines_added: row.label for row in build_projects(ds, anonymize=True)}
    rows = build_code(ds, anonymize=True).by_project

    assert [label for label, *_ in rows] == [hidden[9], hidden[6]]
    assert {label for label, *_ in rows} == {"project-a", "project-b"}
    assert "alpha" not in draw(build_code(ds, anonymize=True), 100)


# The command


def test_code_json_and_csv_carry_the_numbers_of_the_screen(fake_claude, run):
    two_projects(fake_claude)

    code, screen, err = run("code", "--period", "7d")
    doc = json.loads(run("code", "--period", "7d", "--json")[1])

    assert (code, err) == (0, "")
    assert (doc["schema_version"], doc["label"], doc["empty"]) == (1, "last 7 days (Nov 26 – Dec 2)", False)
    assert (doc["lines_added"], doc["lines_removed"], doc["files_created"], doc["files_edited"]) == (15, 4, 2, 3)
    assert doc["daily"][-2:] == [["2026-12-01", 9, 3], ["2026-12-02", 6, 1]]
    assert doc["daily"][0] == ["2026-11-26", None, None]
    assert doc["by_project"] == [["alpha", 9, 3, 3], ["beta", 6, 1, 2]]
    assert doc["by_agent_kind"] == {"main": [7, 2], "subagent": [2, 1], "workflow": [6, 1]}
    assert (doc["commits"], doc["pushes"], doc["prs"], doc["web_fetches"], doc["web_searches"]) == (0, 0, 0, 0, 0)
    usd = doc["cost"]["usd"]
    assert doc["usd_per_100_lines"] == pytest.approx(usd / 19 * 100)
    assert screen.splitlines()[0] == "Code · last 7 days (Nov 26 – Dec 2) · cost = API-equivalent at list price"
    assert line_of(screen, "Lines · ") == (f"Lines · +15 {MINUS}4 · 5 files · 2 new · ${usd / 19 * 100:.2f} per 100 "
                                           "lines · blank = no data")  # Nov 26–30 are before the transcripts
    for day, removed, added in (("Dec 1 ", 3, 9), ("Dec 2 ", 1, 6)):  # −removed, the bars, +added
        row = line_of(screen, day).rstrip()
        assert row.split()[2] == f"{MINUS}{removed}" and "│" in row and row.endswith(f" +{added}"), row
    assert line_of(screen, "Nov 30").rstrip() == "Nov 30"  # no data: no axis, no numbers
    assert line_of(screen, "Agents · ") == "Agents · main 47% · subagents 16% · workflows 37% of lines"
    assert line_of(screen, "alpha").split() == ["alpha", "+9", f"{MINUS}3", "3"]

    rows = run("code", "--period", "7d", "--csv")[1].splitlines()
    assert rows[0] == "day,lines_added,lines_removed"
    assert rows[1] == "2026-11-26,,"
    assert rows[-2:] == ["2026-12-01,9,3", "2026-12-02,6,1"]


def test_code_and_tools_with_no_data_say_so(tmp_path, run, golden):
    code, screen, err = run("code")  # no Claude Code folder at all

    assert (code, err) == (0, "")
    assert screen.splitlines() == ["Code · last 30 days (Nov 3 – Dec 2)", "No code changes in this period.",
                                   "Try --period all."]
    golden("code_empty_80", screen)
    code, tools, err = run("tools")
    assert (code, err) == (0, "")
    assert tools.splitlines() == ["Tools · last 30 days (Nov 3 – Dec 2)", "No tool calls in this period.",
                                  "Try --period all."]
    golden("tools_empty_80", tools)

    (tmp_path / "claude" / "projects").mkdir(parents=True)  # a folder without transcripts
    assert run("code") == (0, screen, "")
    s = FakeClaude(tmp_path / "claude").session("/work/alpha")
    s.api_error(NOW - timedelta(hours=1))  # <synthetic> only
    s.prompt(NOW - timedelta(hours=2))  # a prompt, but nothing changed and no tool ran
    assert run("code") == (0, screen, "")
    assert run("tools") == (0, tools, "")
    assert run("code", "--period", "all")[1].splitlines()[1:] == ["No code changes in this period."]  # nothing to try
    assert run("tools", "--project", "alpha")[1].splitlines()[-1] == "Try --period all, or without --project."

    doc = json.loads(run("code", "--json")[1])
    assert (doc["empty"], doc["lines_added"], doc["by_project"], doc["usd_per_100_lines"]) == (True, 0, [], None)
    doc = json.loads(run("tools", "--json")[1])
    assert (doc["empty"], doc["tools"], doc["workflows"], doc["denials_by_kind"]) == (True, [], [], {})
    assert run("tools", "--csv") == (0, "", "")  # no tools, no rows


def test_the_code_model_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.code, ccs.stat.commands.code; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The two-sided bars


def bar_text(bar: DivergingBar, *, color: str) -> str:
    """The bar as printed, without the spaces at the end of its line."""
    console = make_console(color=color, width=40, record=True, file=io.StringIO(), env={"COLORTERM": "truecolor"})
    console.print(bar)
    return console.file.getvalue().rstrip()


def bar(added: int | None, removed: int | None, scale: float, *, left: int = 4, right: int = 4) -> DivergingBar:
    return DivergingBar(added, removed, scale=scale, left=left, right=right, theme=DARK)


def test_removed_lines_grow_left_of_the_axis_and_added_lines_right_on_one_scale():
    # 2 lines to a cell: 3 lines removed are 12 eighths (a cell and a half), 8 added fill their 4 cells.
    assert bar_text(bar(8, 3, 2), color="never") == "  ▐█│████"
    assert bar_text(bar(1, 8, 2), color="never") == "████│▌"  # an added half cell, filled from the left
    assert bar_text(bar(0, 0, 2), color="never") == "    │"  # zero: the axis alone
    assert bar_text(bar(None, None, 2), color="never") == ""  # no data: blank, no axis
    assert bar_text(bar(1, 3, 2, left=1, right=7), color="never") == "█│▌"  # the sides differ, the scale does not
    # Without colour there is no reverse video either: a part of a cell filled from the right is the nearest of ▕
    # (an eighth), ▐ (a half) and █; a line removed that rounds to nothing still shows.
    assert bar_text(bar(0, 1, 250), color="never") == "   ▕│"
    for removed, cells in ((4, "   ▕│"), (6, "   ▐│"), (10, "   ▐│"), (12, "   █│"), (18, "  ▕█│")):
        assert bar_text(bar(0, removed, 16), color="never") == cells, removed


def test_a_removed_bar_ends_in_reverse_video_for_eighths_of_a_cell():
    red = "38;2;255;69;58"  # the dark theme's removed colour, #ff453a
    shown = bar_text(bar(8, 3, 2), color="always")

    # Half a cell filled from the right: the left half block in reverse video, so its right half shows the colour.
    assert f"\x1b[7;{red}m▌" in shown
    assert f"\x1b[{red}m█" in shown and "│" in shown and "████" in shown
    for removed, glyph in ((1, "▉"), (2, "▊"), (3, "▋"), (5, "▍"), (6, "▎"), (7, "▏")):  # 1 to 7 eighths of a cell
        assert f"\x1b[7;{red}m{glyph}" in bar_text(bar(0, removed, 8), color="always")


def test_the_days_share_one_scale_with_the_axis_where_zero_falls():
    view = CodeView(label="Dec 1 – Dec 2", empty=False, lines_added=300, lines_removed=100,
                    daily=[(date(2026, 12, 1), 300, 0), (date(2026, 12, 2), 0, 100)],
                    by_project=[("alpha", 300, 100, 2)], by_agent_kind={"main": (300, 100)}, files_created=1,
                    files_edited=1, web_fetches=0, web_searches=0, commits=0, pushes=0, prs=0,
                    cost=Money(4.0, False), usd_per_100_lines=1.0)

    for width in (60, 80, 120):
        text = draw(view, width)
        added, removed = line_of(text, "Dec 1 "), line_of(text, "Dec 2 ")
        axis = added.index("│")
        assert removed.index("│") == axis
        # 300 lines added take three times the cells of 100 removed, so the axis stands a quarter of the way along.
        assert added[axis:].count("█") == 3 * removed[:axis].count("█") > 0, width


# The screen


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> dict[str, CodeView]:
    """The demo's last 30 and 90 days to Dec 2, 2026, in UTC; the folders are the fixture's own."""
    root = tmp_path_factory.mktemp("code-demo")
    make_demo(root / "claude", today=NOW.date())
    store = Store.open(root / "archive.db")
    try:
        sync(store, root / "claude", workers=1)
        import_history(store, root / "claude")
        views = {name: build_code(Dataset.load(store, last(name), PRICES, with_previous=False))
                 for name in ("30d", "90d")}
    finally:
        store.close()
    return views


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_code_screen_renders_at_60_80_100_120_columns(demo, golden, width):
    text = draw(demo["30d"], width)

    golden(f"code_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width  # golden() ignores trailing spaces, so check the width
    assert len(lines) <= 43
    assert "API-equivalent at list price" in text
    assert len([line for line in lines if "│" in line]) == 30  # a row for each day


def test_a_long_period_draws_its_newest_days_and_says_so(demo):
    text = draw(demo["90d"], 100)

    assert "the newest 31 days" in line_of(text, "Lines · ")
    assert "blank = no data" not in line_of(text, "Lines · ")  # the transcripts cover the last 42 days
    assert len([line for line in text.splitlines() if "│" in line]) == 31
    assert line_of(text, "Dec 2 ")
    assert not any(line.startswith("Nov 1 ") for line in text.splitlines())


def test_code_screen_with_compact_fits_a_24_row_terminal(demo, golden):
    golden("code_compact_80", draw(demo["30d"], 80, compact=True))
    for view in demo.values():
        for width in (60, 80, 100, 120):
            lines = draw(view, width, compact=True).splitlines()
            assert len(lines) <= 24, width
            assert max(cell_len(line) for line in lines) <= width, width
            assert lines[0].startswith("Code · ") and lines[0].endswith(" · cost = API-equivalent at list price")
            assert line_of("\n".join(lines), "+Lines ") and line_of("\n".join(lines), f"{MINUS}Lines ")


def test_compact_says_which_days_its_sparklines_draw_and_finds_their_peaks_among_them(demo, golden):
    text = draw(demo["30d"], 60, compact=True)

    # 60 columns leave the sparklines 27 cells: the newest 27 of the 30 days, Nov 6 to Dec 2.
    assert "the newest 27 days" in text
    drawn = demo["30d"].daily[-27:]
    assert drawn[0][0] == date(2026, 11, 6)
    for sign, index in (("+", 1), (MINUS, 2)):
        row = line_of(text, f"{sign}Lines ")
        assert sum(map(row.count, UP)) == 27, row  # a cell for each day drawn
        peak = max(drawn, key=itemgetter(index))  # the first of the drawn days with the most
        assert f"peak {sign}{fmt_int(peak[index])} on {fmt_day(peak[0])} " in row, row
    assert "Nov 4" not in text  # the period's peak falls on a day the sparklines leave out
    golden("code_compact_60", text)
    # The notes speak of the days drawn: of 90 days, 60 columns draw 27, all after the transcripts begin; 80 columns
    # draw 47, the oldest of them before.
    long = draw(demo["90d"], 60, compact=True)
    assert "the newest 27 days" in long and "blank = no data" not in long
    assert "the newest 47 days · blank = no data" in draw(demo["90d"], 80, compact=True)
