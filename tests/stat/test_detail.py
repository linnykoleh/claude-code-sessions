"""`ccs stat project` and `ccs stat session`: one project or one session in detail. The lookups (a project by its label,
whole or in part, a session by the first characters of its id; several matches are an error that lists them, none is
a message), the numbers against the tables of the other commands and --json, the screens from 60 to 120 columns and in
24 rows, the empty states, and the commands with --json and --csv."""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from builders import FakeClaude
from ccs.stat.cli import main
from ccs.stat.ingest.history import import_history
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics import checks
from ccs.stat.metrics.aggregate import daily_metric, token_totals
from ccs.stat.metrics.code import build_code
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.detail import build_project_detail, build_session_detail, find_project, find_session
from ccs.stat.metrics.models import build_models
from ccs.stat.metrics.overview import build_overview
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.projects import build_projects
from ccs.stat.metrics.sessions import build_sessions
from ccs.stat.metrics.tools import build_tools
from ccs.stat.metrics.verify import build_verify
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.detail import render_project_detail, render_session_detail
from ccs.stat.render.theme import STATUS, get_theme

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
DARK = get_theme("dark")
MINUS = "\u2212"  # the minus sign, not the hyphen
PATCH = [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 3, "lines": [" a", "-b", "+c", "+d"]}]  # +2 -1


def at(month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def last(name: str):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def draw(renderable, width: int) -> str:
    """What a pipe or a NO_COLOR terminal of `width` columns shows."""
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(renderable)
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


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """The demo's archive, to Dec 2, 2026; open for the module's tests, which read it lazily."""
    root = tmp_path_factory.mktemp("detail-demo")
    make_demo(root / "claude", today=NOW.date())
    store = Store.open(root / "archive.db")
    sync(store, root / "claude", workers=1)
    import_history(store, root / "claude")
    yield store
    store.close()


# The lookups


def six_projects(fake: FakeClaude) -> None:
    """A session on Dec 1 in each of alpha, alphabet and beta under /work and in gamma under /srv and /work; old's
    only session is in October."""
    for n, path in enumerate(("/work/alpha", "/work/alphabet", "/work/beta", "/srv/gamma", "/work/gamma")):
        session = fake.session(path, f"s{n}")
        session.prompt(at(12, 1, 9))
        session.assistant(at(12, 1, 9), output=1_000)
    old = fake.session("/work/old", "s9")
    old.prompt(at(10, 1, 9))
    old.assistant(at(10, 1, 9), output=1_000)


def test_project_lookup_by_part_of_name_and_ambiguity(archive):
    ds = Dataset.load(archive(six_projects), last("7d"), PRICES)

    assert find_project(ds, "beta") == "/work/beta"
    assert find_project(ds, " ETA ") == "/work/beta"  # part of the label, whatever the case
    assert find_project(ds, "alpha") == "/work/alpha"  # a whole label wins over the labels that hold it
    assert find_project(ds, "srv/gamma") == "/srv/gamma"  # labels that share a folder name hold its parent too
    assert find_project(ds, "/work/gamma") == "/work/gamma"  # a whole path
    assert find_project(ds, "delta") is None
    with pytest.raises(ValueError) as error:
        find_project(ds, "alp")
    assert str(error.value) == "'alp' matches 2 projects: alpha, alphabet. Give more of the name."
    with pytest.raises(ValueError, match=r"^'gamma' matches 2 projects: srv/gamma, work/gamma\. "):
        find_project(ds, "gamma")
    with pytest.raises(ValueError, match="empty"):
        find_project(ds, "  ")

    detail = build_project_detail(ds, "eta")
    assert (detail.project, detail.path, detail.query, detail.empty) == ("beta", "/work/beta", "eta", False)
    assert [row.session_id for row in detail.sessions] == ["s2"]
    old = build_project_detail(ds, "old")  # in the archive, without a fact in the period
    assert (old.project, old.empty, old.row, old.sessions) == ("old", True, None, [])
    unknown = build_project_detail(ds, "delta")
    assert (unknown.project, unknown.path, unknown.query, unknown.empty) == (None, None, "delta", True)


def test_an_ambiguous_name_lists_ten_matches_at_most():
    labels = {f"/work/app-{n:02d}": f"app-{n:02d}" for n in range(12)}

    with pytest.raises(ValueError) as error:
        find_project(SimpleNamespace(labels=labels), "app")

    assert str(error.value) == ("'app' matches 12 projects: app-00, app-01, app-02, app-03, app-04, app-05, app-06, "
                                "app-07, app-08, app-09 and 2 more. Give more of the name.")


def four_sessions(fake: FakeClaude) -> None:
    for sid in ("3f2a0000-aaaa", "3f2b0000-bbbb", "s1", "s10"):
        session = fake.session("/work/alpha", sid)
        session.prompt(at(12, 1, 9))
        session.assistant(at(12, 1, 9), output=1_000)


def test_session_lookup_by_prefix(archive):
    ds = Dataset.load(archive(four_sessions), last("7d"), PRICES, with_previous=False)

    assert find_session(ds, "3f2a").session_id == "3f2a0000-aaaa"
    assert find_session(ds, " 3F2B ").session_id == "3f2b0000-bbbb"  # whatever the case
    assert find_session(ds, "s1").session_id == "s1"  # a whole id wins over the ids it begins
    assert find_session(ds, "s10").session_id == "s10"
    assert find_session(ds, "77") is None
    with pytest.raises(ValueError) as error:
        find_session(ds, "3f2")
    assert str(error.value) == "'3f2' matches 2 sessions: 3f2a0000-aaaa, 3f2b0000-bbbb. Give more of the id."
    with pytest.raises(ValueError, match="empty"):
        find_session(ds, "")

    detail = build_session_detail(ds, "3F2A")
    assert (detail.session_id, detail.query, detail.empty) == ("3f2a0000-aaaa", "3F2A", False)
    assert detail.row == next(row for row in build_sessions(ds) if row.session_id == "3f2a0000-aaaa")
    unknown = build_session_detail(ds, "77")
    assert (unknown.session_id, unknown.query, unknown.row, unknown.empty) == (None, "77", None, True)


def test_a_name_or_an_id_that_matches_nothing_reads_no_facts(archive):
    ds = Dataset.load(archive(four_sessions), last("7d"), PRICES)

    assert build_session_detail(ds, "77").tools.empty and build_project_detail(ds, "delta").code.empty
    assert not {"msgs", "prompts", "edits", "tools", "events"} & set(vars(ds))  # the lists a Dataset reads lazily


# The numbers


def test_detail_numbers_equal_tables(demo):
    ds = Dataset.load(demo, last("30d"), PRICES)
    only = Dataset.load(demo, last("30d"), PRICES, project="payments-api")  # what --project gives the other commands

    detail = build_project_detail(ds, "payments")

    assert detail.row == next(row for row in build_projects(ds) if row.label == "payments-api")
    assert detail.sessions == build_sessions(only, top=100)
    assert len(detail.sessions) == detail.row.sessions == 18
    assert detail.code == build_code(only)
    assert detail.tools == build_tools(only)
    assert detail.models == build_models(only)
    assert detail.daily_cost == list(daily_metric(only, "cost").items())
    assert detail.verdict == checks.verdict(only)
    assert detail.cost_per_active_day == checks.cost_per_active_day(only)
    assert (detail.prompts, detail.active_days) == (len(only.prompts), len({p.day for p in only.prompts}))
    assert detail.tokens == token_totals(only.msgs)
    assert sum(usd or 0.0 for _, usd in detail.daily_cost) == pytest.approx(detail.row.cost.usd)
    assert sum(row.cost.usd for row in detail.sessions) == pytest.approx(detail.row.cost.usd)

    week = build_project_detail(Dataset.load(demo, last("7d"), PRICES), "payments")
    week_only = Dataset.load(demo, last("7d"), PRICES, project="payments-api")
    cost, sessions = build_overview(week_only, week_only).kpis[:2]  # the overview's tiles under --project
    assert week.cost_delta == cost.delta and week.cost_delta is not None  # Nov 19–25 is covered: a trend
    assert (week.prompts, week.row.sessions) == (sessions.numbers["prompts"], sessions.numbers["sessions"])

    row = build_sessions(ds, top=1)[0]  # the costliest session of the period
    sid = row.session_id
    session = build_session_detail(ds, sid)  # the demo's ids differ only at their ends

    assert session.row == row
    compared = next(r for r in build_verify(ds, with_ccusage=False).sessions if r.session_id == sid)
    assert session.ledger == replace(compared, flag=False)  # a flag weighs a session against the period's spread
    assert session.ledger_note is None
    assert sum(usd for _, usd in session.hourly_cost) == pytest.approx(row.cost.usd)
    assert sum(thread.cost.usd for thread in session.threads) == pytest.approx(row.cost.usd)
    main_thread = next(thread for thread in session.threads if thread.kind == "main")
    assert 1 - main_thread.share == pytest.approx(row.delegated_share)
    assert (session.code.lines_added, session.code.lines_removed) == (row.lines_added, row.lines_removed)
    assert session.tokens == token_totals(m for m in ds.msgs if m.session_id == sid)
    assert session.tools.total.calls == sum(1 for t in ds.tools if t.session_id == sid)
    assert len(session.context.compactions) == sum(1 for e in ds.events if e.kind == "compaction"
                                                   and e.session_id == sid)
    assert session.context.turns == len([m for m in ds.msgs if m.session_id == sid and m.context is not None])


# The screens


# The demo's ids are UUIDs, which scripts/privacy_check.py refuses in the files git tracks unless each of their groups
# repeats one character: the golden files show this one in their place, as long as the id it stands for.
PLACEHOLDER = "11111111-2222-3333-4444-555555555555"


@pytest.fixture(scope="module")
def views(demo):
    """The demo's last 30 days: the detail of payments-api, of the costliest session and of the session that ran a
    workflow, those two under PLACEHOLDER's id."""
    ds = Dataset.load(demo, last("30d"), PRICES)
    costliest = build_sessions(ds, top=1)[0].session_id
    workflow = next(m.session_id for m in ds.msgs if m.agent_kind == "workflow")
    return {"project": build_project_detail(ds, "payments"),
            "session": replace(build_session_detail(ds, costliest), session_id=PLACEHOLDER),
            "workflow": replace(build_session_detail(ds, workflow), session_id=PLACEHOLDER)}


def screen(view, width: int, *, compact: bool = False) -> str:
    render = render_project_detail if hasattr(view, "project") else render_session_detail
    return draw(render(view, DARK, width=width, compact=compact), width)


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_project_screen_renders_at_60_80_100_120_columns(views, golden, width):
    text = screen(views["project"], width)

    golden(f"detail_project_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width  # golden() ignores trailing spaces, so check the width
    assert len(lines) <= 40
    assert "API-equivalent at list price" in text
    assert lines[0].startswith("Project · payments-api · last 30 days")
    assert line_of(text, "Cost ").split(" · ")[:2] == ["Cost        $26.88", "38% of all projects"]
    assert len([line for line in lines if line.rstrip().endswith(" 00000000")]) == 8  # the ids of the costliest 8


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_session_screen_renders_at_60_80_100_120_columns(views, golden, width):
    text = screen(views["session"], width)

    golden(f"detail_session_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width
    assert len(lines) <= 40
    assert lines[0].startswith("Session · Upgrade database driver")
    assert PLACEHOLDER in text  # the whole id, to copy (claude --resume takes it)


def test_a_session_with_a_workflow_shows_its_run_beside_the_main_thread(views, golden):
    view = views["workflow"]
    text = screen(view, 80)

    golden("detail_session_workflow_80", text)
    workflows = next(thread for thread in view.threads if thread.kind == "workflow")
    assert line_of(text, "workflows · 1 run ").split()[4:6] == [str(workflows.agents), str(workflows.turns)]
    assert line_of(text, "main thread ").split()[2] == "—"  # the main thread is no agent


def escape(color: str) -> str:
    """The truecolor escape code that starts text in `color` ('#rrggbb')."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[38;2;{r};{g};{b}m"


def test_colour_sits_on_the_marks_lines_bars_and_statuses(views):
    for name, view in views.items():
        for theme in (DARK, get_theme("light")):
            out = io.StringIO()
            console = make_console(color="always", width=100, file=out, env={"TERM": "xterm", "COLORTERM": "truecolor"})
            console.print((render_project_detail if name == "project" else render_session_detail)(
                view, theme, width=100))
            text = out.getvalue()
            assert escape(theme.added) in text and escape(theme.removed) in text, name  # the lines added and removed
            assert escape(theme.accent) in text, name  # the columns of the cost, the bars of the threads
            if name == "project":
                assert all(escape(STATUS[status]) in text for status in set(view.verdict.dims.values()))


def test_both_screens_with_compact_fit_a_24_row_terminal(views, golden):
    golden("detail_project_compact_80", screen(views["project"], 80, compact=True))
    golden("detail_session_compact_80", screen(views["session"], 80, compact=True))
    for name, view in views.items():
        for width in (60, 80, 100, 120):
            lines = screen(view, width, compact=True).splitlines()
            assert len(lines) <= 23, (name, width)  # a row for the shell's prompt
            assert max(cell_len(line) for line in lines) <= width, (name, width)
            assert lines[0].endswith(" · cost = API-equivalent at list price"), (name, width)
    first = screen(views["project"], 60, compact=True).splitlines()[0]
    assert first == "Project · payments-api · cost = API-equivalent at list price"  # the period gives way first


# The commands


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


def edited(path: str) -> dict:
    return {"filePath": path, "oldString": "a\nb\n", "newString": "a\nc\nd\n", "originalFile": None,
            "structuredPatch": PATCH, "userModified": False, "replaceAll": False}


def two_projects(fake: FakeClaude) -> None:
    """alpha: s1 on Dec 1, 09:00 to 11:30 (an edit of +2 −1, a test run that failed, an Explore subagent, a
    compaction and Claude Code's cost-state of $3.50), s2 on Dec 2 with a workflow run of two agents, and s0 on
    Oct 1, before the last 30 days; beta: s3 on Dec 2. At $20 per million output tokens and $0.20 per million cache
    reads, s1 costs $3.54, s2 $1.00 and s3 $0.60."""
    s1 = fake.session("/work/alpha", "s1")
    s1.title("Fix login")
    s1.prompt(at(12, 1, 9))
    ids = s1.assistant(at(12, 1, 9), output=100_000, read=50_000, tool_uses=[
        ("Edit", {"file_path": "/work/alpha/a.py", "old_string": "a\nb\n", "new_string": "a\nc\nd\n"}),
        ("Bash", {"command": "uv run pytest"})])
    s1.tool_result(at(12, 1, 9, 1), ids[0], tool_use_result=edited("/work/alpha/a.py"))
    s1.tool_result(at(12, 1, 9, 2), ids[1], is_error=True)
    agent = s1.subagent("Explore")
    agent.task_prompt(at(12, 1, 10))
    agent.assistant(at(12, 1, 10), output=25_000)
    s1.prompt(at(12, 1, 11))
    s1.assistant(at(12, 1, 11, 30), output=50_000, read=150_000)
    s1.system("compact_boundary", at(12, 1, 11, 40), compactMetadata={"trigger": "auto", "preTokens": 612_000})
    s1.cost_state(3.50, lines=(2, 1))
    s2 = fake.session("/work/alpha", "s2")
    s2.prompt(at(12, 2, 9))
    s2.assistant(at(12, 2, 9), output=10_000)
    for n in range(2):
        flow = s2.workflow("wf_1")
        flow.task_prompt(at(12, 2, 10, n))
        flow.assistant(at(12, 2, 10, n), output=20_000)
    s3 = fake.session("/work/beta", "s3")
    s3.prompt(at(12, 2, 9))
    s3.assistant(at(12, 2, 9), output=30_000)
    s0 = fake.session("/work/alpha", "s0")
    s0.prompt(at(10, 1, 9))
    s0.assistant(at(10, 1, 9), output=1_000)


def body(document: str) -> dict:
    """A --json document without its schema version."""
    doc = json.loads(document)
    assert doc.pop("schema_version") == 1
    return doc


def test_project_json_and_csv_carry_the_numbers_of_the_tables(fake_claude, run):
    two_projects(fake_claude)

    code, out, err = run("project", "alp", "--json")
    doc = body(out)

    assert (code, err) == (0, "")
    assert (doc["project"], doc["path"], doc["query"], doc["empty"]) == ("alpha", "/work/alpha", "alp", False)
    projects = body(run("projects", "--json")[1])["projects"]
    alpha = next(row for row in projects if row["label"] == "alpha")
    assert doc["row"] == {name: value for name, value in alpha.items() if name != "cost_per_session"}
    assert doc["row"]["cost"]["usd"] == pytest.approx(4.54) and doc["row"]["share"] == pytest.approx(4.54 / 5.14)
    sessions = body(run("sessions", "--project", "alpha", "--json")[1])["sessions"]
    assert doc["sessions"] == sessions and [s["session_id"] for s in sessions] == ["s1", "s2"]
    assert doc["code"] == body(run("code", "--project", "alpha", "--json")[1])
    assert doc["tools"] == body(run("tools", "--project", "alpha", "--json")[1])
    assert doc["verdict"] == body(run("overview", "--project", "alpha", "--json")[1])["verdict"]
    assert (doc["prompts"], doc["active_days"], doc["cost_delta"]) == (3, 2, None)  # $0 from Oct 4 to Nov 2

    code, screen_text, err = run("project", "alp")
    assert (code, err) == (0, "")
    assert screen_text.splitlines()[:3] == ["Project · alpha · last 30 days (Nov 3 – Dec 2)",
                                            "cost = API-equivalent at list price", "/work/alpha"]
    assert line_of(screen_text, "Cost ") == (
        "Cost        $4.54 · 88% of all projects · n/a vs prev · $2.27 per active day")
    assert line_of(screen_text, "Sessions ") == "Sessions    2 · 3 prompts · 2 active days"
    assert line_of(screen_text, "Code ") == (
        f"Code        +2 {MINUS}1 lines · 1 file (0 new) · 0 commits · 0 pushes · 0 PRs")
    assert line_of(screen_text, "Tools ") == (
        "Tools       2 calls in 2 tools · 1 error (50.0%) · none denied · Bash 1 · Edit 1")
    assert line_of(screen_text, "Dec 1 09:00 ").split()[3:] == ["Fix", "login", "opus-5-5", "2h30", "2", "$3.54",
                                                                "15%", "+2", f"{MINUS}1", "s1"]

    code, out, err = run("project", "alp", "--csv")
    assert (code, err) == (0, "")
    assert out == run("sessions", "--project", "alpha", "--csv")[1]
    assert [row["session_id"] for row in csv.DictReader(io.StringIO(out))] == ["s1", "s2"]


def test_session_json_and_csv_carry_the_numbers_of_the_tables(fake_claude, run):
    two_projects(fake_claude)

    code, out, err = run("session", "S1", "--json")
    doc = body(out)

    assert (code, err) == (0, "")
    assert (doc["session_id"], doc["query"], doc["label"], doc["empty"]) == ("s1", "S1", "Dec 1", False)
    assert doc["row"] == next(s for s in body(run("sessions", "--json")[1])["sessions"] if s["session_id"] == "s1")
    ledger = next(s for s in body(run("verify", "--json")[1])["sessions"] if s["session_id"] == "s1")
    assert doc["ledger"] == {**ledger, "flag": False}
    assert (doc["ledger"]["ledger"], doc["ledger"]["ratio"]) == (3.50, pytest.approx(3.54 / 3.50))
    assert [(hour, usd) for hour, usd in doc["hourly_cost"]] == [
        ("2026-12-01T09:00:00+00:00", pytest.approx(2.01)), ("2026-12-01T10:00:00+00:00", pytest.approx(0.50)),
        ("2026-12-01T11:00:00+00:00", pytest.approx(1.03))]
    threads = {thread["kind"]: thread for thread in doc["threads"]}
    assert (threads["main"]["turns"], threads["subagent"]["agents"], threads["workflow"]["turns"]) == (2, 1, 0)
    assert threads["subagent"]["share"] == pytest.approx(0.50 / 3.54)
    assert doc["context"]["compactions"] == [["2026-12-01", "auto", 612_000]]
    assert doc["tools"]["agent_types"] == [["Explore", 1]]

    code, screen_text, err = run("session", "s1")
    assert (code, err) == (0, "")
    assert screen_text.splitlines()[:2] == ["Session · Fix login · cost = API-equivalent at list price",
                                            "s1 · alpha · branch main · Claude Code 2.1.333"]
    assert line_of(screen_text, "Time ") == "Time        Dec 1 09:00 – 11:30 · 2h30 · 2 prompts · opus-5-5"
    assert line_of(screen_text, "Cost ") == "Cost        $3.54 · 14% by agents"
    assert line_of(screen_text, "Context ") == "Context     peak 15% of window · 3 turns · median 50.0K"
    assert line_of(screen_text, " " * 12 + "1 compaction") == " " * 12 + "1 compaction: auto at 612K"  # went on
    assert line_of(screen_text, "Cost-state ") == ("Cost-state  Claude Code $3.50 · ccs stat $3.54 · ratio 1.01 · "
                                                   "lines the same")
    assert line_of(screen_text, "Subagents ") == "Subagents   Explore 1"
    assert line_of(screen_text, "Spend by ") == "Spend by    output 99% · cache read 1%"  # no share, no part
    assert line_of(screen_text, " " * 7 + "09:00") == " " * 7 + "09:00 – 11:00"  # three columns hold neither alone

    code, out, err = run("session", "s2", "--csv")
    assert (code, err) == (0, "")
    assert list(csv.DictReader(io.StringIO(out))) == [{"hour": "2026-12-02T09:00:00+00:00", "cost_usd": "0.2"},
                                                     {"hour": "2026-12-02T10:00:00+00:00", "cost_usd": "0.8"}]
    assert "workflows · 1 run " in run("session", "s2")[1]


def test_a_session_is_found_in_the_whole_archive_unless_a_period_is_given(fake_claude, run):
    two_projects(fake_claude)

    code, out, err = run("session", "s0")
    assert (code, err) == (0, "")
    assert out.splitlines()[0] == "Session · (untitled) · cost = API-equivalent at list price"
    assert body(run("session", "s0", "--json")[1])["label"] == "Oct 1"

    code, out, err = run("session", "s0", "--period", "30d")
    assert (code, err) == (0, "")
    assert out.splitlines() == ["Session · last 30 days (Nov 3 – Dec 2)", "No session id begins with 's0'.",
                                "ccs stat project <name> lists a project's sessions with their ids."]


def test_a_session_without_a_response_or_prompt_says_so_and_suggests_only_what_could_help(fake_claude, run):
    fake_claude.session("/work/alpha", "e1").api_error(at(12, 1, 9))  # a refused request alone
    cut = fake_claude.session("/work/alpha", "c1")
    cut.prompt(at(11, 30, 9))
    cut.assistant(at(11, 30, 9), output=1_000)
    cut.assistant(at(12, 2, 9), output=1_000)

    code, out, err = run("session", "e1")
    assert (code, err) == (0, "")
    assert out.splitlines() == ["Session e1 · Dec 1", "No response or prompt of this session in this period."]
    code, out, err = run("session", "c1", "--since", "2026-12-01", "--until", "2026-12-01")  # open, quiet that day
    assert (code, err) == (0, "")
    assert out.splitlines() == ["Session c1 · Dec 1", "No response or prompt of this session in this period.",
                                "Try --period all without --since and --until."]
    assert line_of(run("session", "c1", "--period", "1d")[1], "Cost-state ") == (
        "Cost-state  not compared: the period holds only part of it")


def test_ambiguous_names_are_errors_and_unknown_ones_get_a_message(fake_claude, run, golden):
    two_projects(fake_claude)

    assert run("project", "a") == (1, "", "ccs stat: 'a' matches 2 projects: alpha, beta. Give more of the name.\n")
    assert run("session", "s") == (1, "", "ccs stat: 's' matches 4 sessions: s0, s1, s2, s3. Give more of the id.\n")
    code, out, err = run("project", "zeta")
    assert (code, err) == (0, "")
    golden("detail_project_unknown_80", out)
    assert out.splitlines()[1:] == ["No project matches 'zeta'.", "ccs stat projects --period all lists every project."]
    code, out, err = run("session", "zz")
    assert (code, err) == (0, "")
    golden("detail_session_unknown_80", out)
    assert out.splitlines()[1] == "No session id begins with 'zz'."
    code, out, err = run("project", "alpha", "--until", "2026-11-20")  # a project of the archive, idle then
    assert (code, err) == (0, "")
    assert out.splitlines() == ["Project · alpha · Oct 22 – Nov 20", "No activity in this project in this period.",
                                "Try --period all without --until."]
    doc = body(run("project", "zeta", "--json")[1])
    assert (doc["project"], doc["empty"], doc["sessions"], doc["row"]) == (None, True, [], None)
    assert body(run("session", "zz", "--json")[1])["session_id"] is None
    assert run("project", "zeta", "--csv") == (0, "", "")


def test_without_a_claude_folder_both_commands_say_so_and_exit_zero(run):
    code, out, err = run("project", "alpha")
    assert (code, err) == (0, "")
    assert out.splitlines()[1:] == ["No project matches 'alpha'.",
                                    "ccs stat projects --period all lists every project."]
    code, out, err = run("session", "abc")
    assert (code, err) == (0, "")
    assert out.splitlines()[1] == "No session id begins with 'abc'."
    assert body(run("session", "abc", "--json")[1])["empty"] is True


def test_anonymize_hides_names_titles_paths_and_branches(fake_claude, run):
    two_projects(fake_claude)

    for command, name in (("project", "alpha"), ("session", "s1")):
        for flags in ([], ["--json"], ["--csv"], ["--compact"]):
            code, out, err = run(command, name, "--anonymize", *flags)
            assert (code, err) == (0, ""), (command, flags)
            assert not any(text in out for text in ("alpha", "/work", "Fix login", "branch main")), (command, flags)
    assert "project-a" in run("project", "alpha", "--anonymize")[1]
    assert "session-a" in run("session", "s1", "--anonymize")[1]
    assert body(run("session", "s1", "--anonymize", "--json")[1])["branches"] == []
    code, out, err = run("project", "zeta", "--anonymize")
    assert (code, err) == (0, "") and out.splitlines()[1] == "No project matches the name given."


def test_no_advice_leaves_out_the_verdict(demo, fake_claude, run):
    ds = Dataset.load(demo, last("30d"), PRICES)
    advised, quiet = build_project_detail(ds, "payments"), build_project_detail(ds, "payments", no_advice=True)

    assert advised.verdict is not None and quiet.verdict is None
    assert line_of(screen(advised, 80), "Verdict ") and "Verdict" not in screen(quiet, 80)
    assert replace(advised, verdict=None) == quiet
    two_projects(fake_claude)
    for flags in (["project", "alpha", "--no-advice"], ["--no-advice", "project", "alpha"]):  # before it or after
        assert run(*flags, "--json")[0] == 0


def test_hours_are_local_hours_of_the_time_zone_and_an_idle_hour_is_zero(archive):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 10, 10))
        s.assistant(at(12, 1, 10, 10), output=50_000)  # 15:40 in Kolkata
        s.assistant(at(12, 1, 10, 50), output=50_000)  # 16:20
        s.assistant(at(12, 1, 13, 10), output=50_000)  # 18:40, after an idle hour

    store = archive(build)
    kolkata = parse_period(period="7d", since=None, until=None, now=NOW, tz=ZoneInfo("Asia/Kolkata"),
                           data_start=None)

    hours = build_session_detail(Dataset.load(store, kolkata, PRICES, with_previous=False), "s1").hourly_cost
    assert [(f"{hour:%H:%M}", round(usd, 2)) for hour, usd in hours] == [
        ("15:00", 1.0), ("16:00", 1.0), ("17:00", 0.0), ("18:00", 1.0)]
    hours = build_session_detail(Dataset.load(store, last("7d"), PRICES, with_previous=False), "s1").hourly_cost
    assert [(f"{hour:%H:%M}", round(usd, 2)) for hour, usd in hours] == [
        ("10:00", 2.0), ("11:00", 0.0), ("12:00", 0.0), ("13:00", 1.0)]


def test_a_model_without_a_price_makes_the_figures_lower_bounds(archive):
    def build(fake: FakeClaude) -> None:
        unpriced = fake.session("/work/alpha", "s1")
        unpriced.prompt(at(12, 1, 9))
        unpriced.assistant(at(12, 1, 9), model="claude-future-9", output=10_000)
        mixed = fake.session("/work/alpha", "s2")
        mixed.prompt(at(12, 1, 10))
        mixed.assistant(at(12, 1, 10), output=100_000)  # $2.00
        mixed.assistant(at(12, 1, 10, 30), model="claude-future-9", output=10)

    ds = Dataset.load(archive(build), last("7d"), PRICES)

    unpriced = build_session_detail(ds, "s1")
    text = screen(unpriced, 80)
    assert line_of(text, "Cost ") == "Cost        $0.00+"
    assert line_of(text, "Cost per hour") == "Cost per hour · no price for its model"  # not 'nothing spent'
    assert line_of(text, "Cost-state ") == "Cost-state  not compared: Claude Code kept no cost-state for it"
    assert [thread.share for thread in unpriced.threads] == [None, None, None]
    assert line_of(screen(build_session_detail(ds, "s2"), 80), "Cost per hour") == (
        "Cost per hour · peak $2.00+ at Dec 1 10:00")
    project = screen(build_project_detail(ds, "alpha"), 80)
    assert line_of(project, "Cost ").startswith("Cost        $2.00+ · 100% of all projects · ")
    assert line_of(project, "Cost per day") == "Cost per day · peak $2.00+ on Dec 1 · blank = no data"  # Nov 26–30


def test_a_session_over_midnight_names_the_days_of_its_hours(archive):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 23, 30))
        s.assistant(at(12, 1, 23, 30), output=50_000)
        s.assistant(at(12, 2, 1, 10), output=50_000)

    text = screen(build_session_detail(Dataset.load(archive(build), last("7d"), PRICES), "s1"), 80)

    assert line_of(text, "Time ") == "Time        Dec 1 23:30 – Dec 2 01:10 · 1h40 · 1 prompt · opus-5-5"
    assert line_of(text, " " * 7 + "Dec 1") == " " * 7 + "Dec 1 23:00 – Dec 2 01:00"  # three hours, a column each


def test_the_detail_models_and_commands_load_no_rich():
    code = ("import sys, ccs.stat.metrics.detail, ccs.stat.commands.project, ccs.stat.commands.session; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
