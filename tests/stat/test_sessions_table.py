"""The sessions table: the rows build_sessions makes (period facts, sorts, --top, hidden names), the screen that
draws them at 60 to 120 columns, its empty state, and `ccs stat sessions` with --json and --csv."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from demo.stat.make_demo import make_demo

from ccs.stat.cli import main
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.projects import build_projects
from ccs.stat.metrics.sessions import SessionRow, build_sessions
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.sessions import render_sessions
from ccs.stat.render.theme import DARK, LIGHT
from ccs.stat.text import clean

MINUS = "\u2212"

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
NOW_ENV = "2026-12-02T12:00:00+00:00"
PRICES = PriceTable.load()


def at(month, day, hour=10, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def period(name):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def opus(output=0, read=0):
    """Opus 5.5: $20 per million output tokens, $0.20 per million cache-read tokens."""
    return (output * 20 + read * 0.2) / 1e6


def plain(renderable, width):
    console = make_console(color="never", width=width, record=True, file=io.StringIO())
    console.print(renderable)
    return console.export_text()


def escape(color):
    """The truecolor escape code that starts text in `color` ('#rrggbb')."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[38;2;{r};{g};{b}m"


def edit(n, session, when, path, added, removed):
    return {"id": f"e{n}", "session_id": session, "agent_kind": "main", "ts": when.timestamp(), "tool": "Edit",
            "file_path": path, "op": "edit", "added": added, "removed": removed, "method": "patch"}


@pytest.fixture
def store(fake_claude, tmp_path):
    """Four sessions in the week Nov 26 – Dec 2, built so that each sort puts them in its own order:

    cost:    b, a, c, d     a: Dec 2 09:00–11:00, 2 prompts, context 0.2, +15 −2
    ctx:     b, c, a, d     b: Dec 1 08:00–08:30, no title, context 0.9, its subagent spends $1
    time:    c, a, b, d     c: Nov 30 07:00–12:00, context 0.5
    started: d, a, b, c     d: Dec 2 10:00, a model without a price
    """
    a = fake_claude.session("/work/alpha", "sa")
    a.title("Fix login")
    a.prompt(at(12, 2, 9))
    a.assistant(at(12, 2, 9), output=100_000, read=200_000)
    a.prompt(at(12, 2, 10))
    a.assistant(at(12, 2, 11), output=50_000, read=200_000)
    b = fake_claude.session("/work/beta", "sb")
    b.prompt(at(12, 1, 8))
    b.assistant(at(12, 1, 8), output=250_000, read=900_000)
    helper = b.subagent()
    helper.task_prompt(at(12, 1, 8, 10))
    helper.assistant(at(12, 1, 8, 10), output=50_000, read=100_000)
    b.assistant(at(12, 1, 8, 30), output=0)
    c = fake_claude.session("/work/gamma", "sc")
    c.title("Docs")
    c.prompt(at(11, 30, 7))
    c.assistant(at(11, 30, 7), output=20_000, read=500_000)
    c.assistant(at(11, 30, 12), output=20_000, read=100_000)
    d = fake_claude.session("/work/alpha", "sd")
    d.prompt(at(12, 2, 10))
    d.assistant(at(12, 2, 10), model="claude-future-9", output=10)
    archive = Store.open(tmp_path / "archive.db")
    sync(archive, fake_claude.root)
    archive.upsert_rows("edits", [edit(1, "sa", at(12, 2, 9, 30), "/work/alpha/x.py", 10, 2),
                                  edit(2, "sa", at(12, 2, 9, 40), "/work/alpha/y.py", 5, 0)])
    yield archive
    archive.close()


def ids(rows):
    return [row.session_id for row in rows]


def test_session_rows_hold_the_facts_of_each_session(store):
    ds = Dataset.load(store, period("7d"), PRICES)

    rows = {row.session_id: row for row in build_sessions(ds, top=10)}

    a, b, c, d = rows["sa"], rows["sb"], rows["sc"], rows["sd"]
    assert isinstance(a, SessionRow)
    assert (a.project, a.title, a.model, a.prompts) == ("alpha", "Fix login", "claude-opus-5-5", 2)
    assert a.started == at(12, 2, 9) and a.started.utcoffset().total_seconds() == 0
    assert a.duration == 2 * 3600
    assert a.cost.usd == pytest.approx(opus(100_000, 200_000) + opus(50_000, 200_000))
    assert a.cost.partial is False
    assert (a.ctx_peak, a.lines_added, a.lines_removed, a.delegated_share) == (pytest.approx(0.2), 15, 2, 0.0)
    helper_cost = opus(50_000, 100_000)
    main_cost = opus(250_000, 900_000)
    assert (b.project, b.title, b.prompts, b.duration) == ("beta", None, 1, 30 * 60)
    assert b.cost.usd == pytest.approx(main_cost + helper_cost)  # the subagent's spend is the session's
    assert b.ctx_peak == pytest.approx(0.9)  # the subagent's context is its own
    assert b.delegated_share == pytest.approx(helper_cost / (main_cost + helper_cost))
    assert (c.duration, c.ctx_peak, c.lines_added) == (5 * 3600, pytest.approx(0.5), 0)
    assert (d.model, d.cost.partial, d.cost.usd, d.ctx_peak, d.delegated_share) == (
        "claude-future-9", True, 0.0, None, None)  # nothing to take a share of, and no known window
    assert d.duration == 0


def test_sessions_sort_and_top(store):
    ds = Dataset.load(store, period("7d"), PRICES)

    def order(**options):
        return ids(build_sessions(ds, **options))

    assert order() == ["sb", "sa", "sc", "sd"]  # cost is the default
    assert order(sort="cost") == ["sb", "sa", "sc", "sd"]
    assert order(sort="ctx") == ["sb", "sc", "sa", "sd"]  # a session without a known window goes last
    assert order(sort="time") == ["sc", "sa", "sb", "sd"]
    assert order(sort="started") == ["sd", "sa", "sb", "sc"]  # the newest first
    assert order(sort="ctx", top=2) == ["sb", "sc"]
    assert order(top=1) == ["sb"]
    assert order(top=99) == ["sb", "sa", "sc", "sd"]
    assert len(build_sessions(ds)) == 4  # the default top is 20

    with pytest.raises(ValueError, match="unknown sort 'size': use cost, ctx, time or started"):
        build_sessions(ds, sort="size")
    with pytest.raises(ValueError, match="--top needs a number from 1, got 0"):
        build_sessions(ds, top=0)


def test_default_top_is_20_sessions(fake_claude, tmp_path):
    for n in range(25):
        fake_claude.session("/work/alpha", f"s{n:02d}").assistant(at(12, 1, 8, n), output=1000 * (n + 1))
    archive = Store.open(tmp_path / "many.db")
    try:
        sync(archive, fake_claude.root)
        rows = build_sessions(Dataset.load(archive, period("7d"), PRICES))
    finally:
        archive.close()

    assert ids(rows) == [f"s{n:02d}" for n in range(24, 4, -1)]


def test_only_the_period_counts_for_a_session_that_began_before_it(fake_claude, tmp_path):
    s = fake_claude.session("/work/alpha", "long")
    s.prompt(at(11, 10))
    s.assistant(at(11, 10), output=100_000)
    s.prompt(at(12, 1, 9))
    s.assistant(at(12, 1, 9), output=10_000)
    s.assistant(at(12, 1, 9, 20), output=10_000)
    archive = Store.open(tmp_path / "long.db")
    try:
        sync(archive, fake_claude.root)
        (row,) = build_sessions(Dataset.load(archive, period("7d"), PRICES))
    finally:
        archive.close()

    assert (row.started, row.duration, row.prompts) == (at(12, 1, 9), 20 * 60, 1)
    assert row.cost.usd == pytest.approx(opus(20_000))


def test_a_sessions_model_is_the_costliest_one_of_its_main_thread(fake_claude, tmp_path):
    s = fake_claude.session("/work/alpha", "mixed")
    s.assistant(at(12, 1, 9), model="claude-sonnet-5-5", output=10_000)
    s.assistant(at(12, 1, 9, 5), model="claude-sonnet-5-5", output=10_000)
    s.assistant(at(12, 1, 9, 10), model="claude-haiku-5-5", output=100)
    helper = s.subagent()
    helper.task_prompt(at(12, 1, 9, 12))
    helper.assistant(at(12, 1, 9, 12), model="claude-opus-5-5", output=500_000)  # costliest, but not the main thread
    only_helper = fake_claude.session("/work/alpha", "delegating")
    agent = only_helper.workflow("wf_1")
    agent.task_prompt(at(12, 1, 10))
    agent.assistant(at(12, 1, 10), model="claude-haiku-5-5", output=1000)
    archive = Store.open(tmp_path / "mixed.db")
    try:
        sync(archive, fake_claude.root)
        rows = {row.session_id: row for row in build_sessions(Dataset.load(archive, period("7d"), PRICES))}
    finally:
        archive.close()

    assert rows["mixed"].model == "claude-sonnet-5-5"
    assert rows["delegating"].model == "claude-haiku-5-5"  # without a main thread, the agents' model
    assert rows["delegating"].delegated_share == 1.0


def test_agents_share_is_unknown_when_a_model_has_no_price(fake_claude, tmp_path):
    """A model without a price counts as $0 in the cost, so the share of the agents would read 100%."""
    s = fake_claude.session("/work/alpha", "unpriced")
    s.prompt(at(12, 1, 9))
    s.assistant(at(12, 1, 9), model="claude-future-9", output=100_000)  # the main thread
    helper = s.subagent()
    helper.task_prompt(at(12, 1, 9, 5))
    helper.assistant(at(12, 1, 9, 5), output=10_000)
    archive = Store.open(tmp_path / "unpriced.db")
    try:
        sync(archive, fake_claude.root)
        (row,) = build_sessions(Dataset.load(archive, period("7d"), PRICES))
    finally:
        archive.close()

    assert (row.cost.partial, row.cost.usd) == (True, pytest.approx(opus(10_000)))  # only the subagent has a price
    assert row.delegated_share is None
    assert screen([row], 140).splitlines()[2].split()[-2] == "n/a"  # the Agents column, before the id


def test_hidden_project_names_follow_the_projects_tables_rank_on_ties(fake_claude, tmp_path):
    """Equal costs rank by label whatever its case, then by path: one ranking gives both tables their names."""
    for name in ("gamma", "Beta", "alpha"):
        fake_claude.session(f"/work/{name}", f"s-{name}").assistant(at(12, 1, 9), output=1000)
    archive = Store.open(tmp_path / "ties.db")
    try:
        sync(archive, fake_claude.root)
        ds = Dataset.load(archive, period("7d"), PRICES)
        real = [row.label for row in build_projects(ds)]
        hidden = dict(zip(real, (row.label for row in build_projects(ds, anonymize=True)), strict=True))
        sessions = {row.session_id: row.project for row in build_sessions(ds, anonymize=True)}
    finally:
        archive.close()

    assert real == ["alpha", "Beta", "gamma"]
    assert sessions == {f"s-{name}": hidden[name] for name in real}


def test_hidden_names_replace_titles_and_projects_by_cost_rank(store):
    ds = Dataset.load(store, period("7d"), PRICES)

    rows = build_sessions(ds, anonymize=True)

    assert [(r.session_id, r.title) for r in rows] == [
        ("sb", "session-a"), ("sa", "session-b"), ("sc", "session-c"), ("sd", "session-d")]
    # beta spends the most, then alpha (two sessions), then gamma: the ranks the projects table hides them behind
    assert {r.session_id: r.project for r in rows} == {"sa": "project-b", "sb": "project-a", "sc": "project-c",
                                                       "sd": "project-b"}
    assert [r.label for r in build_projects(ds, anonymize=True)] == ["project-a", "project-b", "project-c"]
    assert [r.cost for r in rows] == [r.cost for r in build_sessions(ds)]
    assert [r.title for r in build_sessions(ds, anonymize=True, sort="started")] == [
        "session-d", "session-b", "session-a", "session-c"]  # a session keeps its name whatever the sort


@pytest.fixture
def demo_store(tmp_path):
    make_demo(tmp_path / "demo", today=date(2026, 12, 2))
    archive = Store.open(tmp_path / "demo.db")
    sync(archive, tmp_path / "demo")
    yield archive
    archive.close()


@pytest.fixture
def demo_cli(tmp_path):
    """The demo as the Claude Code folder `ccs stat` reads."""
    return make_demo(tmp_path / "claude", today=date(2026, 12, 2))


def screen(rows, width, theme=DARK, **options):
    return plain(render_sessions(rows, theme, width=width, **options), width)


def test_sessions_screen_at_each_width_matches_its_golden_file(demo_store, golden):
    rows = build_sessions(Dataset.load(demo_store, period("30d"), PRICES, with_previous=False))
    assert len(rows) == 20

    for width in (111, 100, 80, 60):
        text = screen(rows, width, title="Sessions · last 30 days (Nov 3 – Dec 2) · top 20 by cost")
        golden(f"sessions_{width}", text)
        assert max(len(line) for line in text.splitlines()) <= width  # golden() ignores trailing spaces
        assert len(text.splitlines()) == 20 + 4  # the title, the header, its rule, 20 rows and the caption


def test_sessions_screen_drops_columns_in_order_and_never_wraps(demo_store):
    rows = build_sessions(Dataset.load(demo_store, period("30d"), PRICES, with_previous=False), top=5)
    headers = {}
    for width in (111, 100, 80, 60):
        lines = screen(rows, width).splitlines()
        headers[width] = set(lines[0].split())
        assert len(lines) == 5 + 3  # the header, its rule, 5 rows and the caption: nothing wrapped
        assert max(len(line) for line in lines) <= width
    assert headers[60] < headers[80] < headers[100] <= headers[111]  # a narrower screen only loses columns
    assert {"Start", "Title", "Cost"} <= headers[60]
    assert {"Start", "Project", "Title", "Time", "Cost", "Ctx"} <= headers[80]


def test_sessions_screen_colours_the_changed_lines_and_marks_a_lower_bound(store):
    rows = build_sessions(Dataset.load(store, period("7d"), PRICES))
    out = io.StringIO()
    console = make_console(color="always", width=120, file=out, env={"TERM": "xterm", "COLORTERM": "truecolor"})
    console.print(render_sessions(rows, LIGHT, width=120))

    assert escape(LIGHT.added) in out.getvalue() and escape(LIGHT.removed) in out.getvalue()
    assert "$0.00+" in screen(rows, 120)  # a lower bound of zero, never a bare $0.00


def test_lines_added_and_removed_stand_in_two_columns_whose_digits_line_up(store):
    rows = build_sessions(Dataset.load(store, period("7d"), PRICES))
    header, _, *body = screen(rows, 140).splitlines()[:6]

    assert "+Lines" in header.split() and f"{MINUS}Lines" in header.split()
    assert {"+15", f"{MINUS}2"} <= set(next(line for line in body if "Fix login" in line).split())
    assert all({"+0", f"{MINUS}0"} <= set(line.split()) for line in body if "Fix login" not in line)
    for title in ("+Lines", f"{MINUS}Lines"):  # each cell ends where its header ends
        end = header.index(title) + len(title)
        assert all(line[:end].split()[-1][0] == title[0] for line in body)
        assert all(line[end] == " " for line in body)


def test_session_without_numbers_shows_n_a_not_zeros(store):
    rows = build_sessions(Dataset.load(store, period("7d"), PRICES))
    unpriced = next(line for line in screen(rows, 140).splitlines() if "future-9" in line)

    assert unpriced.count("n/a") == 2  # no known window gives no context, and no cost no share
    assert unpriced.split()[-1] == "sd"  # a wide screen ends with the session's id (the first 8 characters)
    untitled = next(line for line in screen(rows, 140).splitlines() if line.endswith("sb"))
    assert "(untitled)" in untitled and "$" in untitled


def test_titles_and_projects_are_shown_as_written_never_as_markup():
    row = SessionRow("s" * 12, at(12, 2, 9), "[bold]app[/]", "[red]fix[/red] [oops", "claude-opus-5-5", 60.0, 1,
                     Money(1.0, False), 0.5, 3, 1, 0.0)

    text = screen([row], 140)

    assert "[bold]app[/]" in text and "[red]fix[/red] [oops" in text and text.splitlines()[2].endswith("ssssssss")


def test_table_cells_are_cleaned_by_the_one_clean_the_dataset_uses():
    title = "a\nb\tc\x1b[31md\u2028e\u202ef"
    row = SessionRow("s" * 12, at(12, 2, 9), "app", title, "claude-opus-5-5", 60.0, 1, Money(1.0, False), 0.5, 3, 1,
                     0.0)

    assert clean(title) == "a b c\ufffd[31md e\ufffdf"  # breaks become spaces, other controls U+FFFD
    assert clean(title) in screen([row], 140)


def test_control_characters_in_archive_text_never_wrap_a_row_or_reach_the_terminal():
    """Titles and project paths come from transcripts: a newline would add a line, and an escape would send the
    terminal a sequence."""
    row = SessionRow("s\x1b" * 6, at(12, 2, 9), "my\napp\x1b[31m", "two\nlines \x1b[31mred\x1b[0m\there\u2029too",
                     "opus\x1b[2J", 60.0, 1, Money(1.0, False), 0.5, 3, 1, 0.0)

    for width in (140, 80, 60):
        text = screen([row], width)

        assert "\x1b" not in text and "\t" not in text and "\u2029" not in text
        assert len(text.splitlines()) == 4  # the header, its rule, the row and the caption: the row did not wrap
        assert max(len(line) for line in text.splitlines()) <= width  # the cells were measured as they print
    wide = screen([row], 140)
    assert "my app\ufffd[31m" in wide and "two lines \ufffd[31mred\ufffd[0m here too" in wide
    assert "opus\ufffd[2J" in wide


def test_started_is_in_the_time_zone_of_the_period(store):
    kyiv = parse_period(period="7d", since=None, until=None, now=NOW, tz=ZoneInfo("Europe/Kyiv"), data_start=None)

    rows = {r.session_id: r for r in build_sessions(Dataset.load(store, kyiv, PRICES))}

    assert rows["sa"].started == at(12, 2, 9)  # the same moment
    assert rows["sa"].started.isoformat() == "2026-12-02T11:00:00+02:00"  # as the clock on the wall in Kyiv shows it
    assert "Dec 2 11:00" in screen(list(rows.values()), 120)


def test_sessions_table_with_no_data_says_so():
    text = screen([], 80, title="Sessions · last 30 days (Nov 3 – Dec 2)")

    assert text.splitlines()[0] == "Sessions · last 30 days (Nov 3 – Dec 2)"
    assert "No sessions" in text
    assert max(len(line) for line in text.splitlines()) <= 80
    assert "Cost" not in text  # no header over nothing


def run_cli(capsys, monkeypatch, *argv):
    monkeypatch.setenv("CCSTAT_NOW", NOW_ENV)
    code = main(["--tz", "UTC", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_sessions_command_without_a_claude_folder_says_so_and_exits_zero(capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "sessions")
    assert (code, err) == (0, "")
    assert "No sessions" in out and out.splitlines()[-1] == "Try --period all."

    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--period", "all")
    assert (code, err) == (0, "") and out.splitlines()[-1] == "No sessions in this period."  # nothing left to try

    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--json")
    document = json.loads(out)
    assert (code, err, document["sessions"], document["schema_version"]) == (0, "", [], 1)

    assert run_cli(capsys, monkeypatch, "sessions", "--csv") == (0, "", "")


def test_sessions_csv_and_json_carry_the_numbers_of_the_rows(fake_claude, store, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--csv", "--sort", "time", "--top", "3")
    assert (code, err) == (0, "")
    table = list(csv.DictReader(io.StringIO(out)))
    expected = build_sessions(Dataset.load(store, period("30d"), PRICES), sort="time", top=3)

    assert [r["session_id"] for r in table] == ids(expected)
    for got, row in zip(table, expected, strict=True):
        assert float(got["cost_usd"]) == pytest.approx(row.cost.usd)
        assert got["cost_partial"] == ("true" if row.cost.partial else "false")
        assert float(got["duration"]) == row.duration
        assert int(got["prompts"]) == row.prompts
        assert got["project"] == row.project and got["title"] == (row.title or "")
        assert got["started"] == row.started.isoformat()
        assert (got["ctx_peak"] == "") == (row.ctx_peak is None)
        assert (got["delegated_share"] == "") == (row.delegated_share is None)
    assert list(table[0]) == ["session_id", "started", "project", "title", "model", "duration", "prompts",
                              "cost_usd", "cost_partial", "ctx_peak", "lines_added", "lines_removed",
                              "delegated_share"]

    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--json", "--sort", "time", "--top", "3")
    document = json.loads(out)
    assert [s["session_id"] for s in document["sessions"]] == ids(expected)
    assert [s["cost"]["usd"] for s in document["sessions"]] == pytest.approx([r.cost.usd for r in expected])
    assert document["sort"] == "time" and document["period"]["label"].startswith("last 30 days")


def test_an_empty_table_suggests_only_the_flags_that_could_fill_it(fake_claude, store, capsys, monkeypatch):
    """The sessions are on Nov 30 – Dec 2, beta's only with opus."""

    def hint(*flags):
        code, out, err = run_cli(capsys, monkeypatch, "sessions", *flags)
        assert (code, err) == (0, "") and out.splitlines()[1] == "No sessions in this period."
        return "\n".join(out.splitlines()[2:])

    assert hint("--until", "2026-11-20") == "Try --period all without --until."
    assert hint("--period", "all", "--until", "2026-11-20") == "Try --period all without --until."
    assert hint("--since", "2026-11-01", "--until", "2026-11-20") == "Try --period all without --since and --until."
    assert hint("--period", "all", "--project", "beta", "--model", "claude-future-9") == (
        "Try without --project and --model.")
    assert hint("--period", "7d", "--until", "2026-11-20", "--project", "alpha") == (
        "Try --period all without --until, or without --project.")


def test_title_says_top_n_only_when_the_period_holds_more_sessions(fake_claude, store, capsys, monkeypatch):
    def title(*flags):
        code, out, err = run_cli(capsys, monkeypatch, "sessions", *flags)
        assert (code, err) == (0, "")
        return out.splitlines()[0]

    assert title() == "Sessions · last 30 days (Nov 3 – Dec 2) · by cost"  # 4 sessions, 20 at most
    assert title("--top", "4") == "Sessions · last 30 days (Nov 3 – Dec 2) · by cost"  # all 4 are shown
    assert title("--top", "3", "--sort", "time") == "Sessions · last 30 days (Nov 3 – Dec 2) · top 3 by time"


def test_sessions_command_prints_the_screen(fake_claude, store, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "sessions")
    assert (code, err) == (0, "")
    assert out.splitlines()[0].startswith("Sessions · last 30 days")
    assert "Fix login" in out and "alpha" in out and "API-equivalent at list price" in out
    assert max(len(line) for line in out.splitlines()) <= 80  # a pipe is 80 columns

    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--top", "0")
    assert (code, out, err) == (1, "", "ccs stat: --top needs a number from 1, got 0\n")


def test_hidden_names_reach_the_screen_json_and_csv(fake_claude, store, capsys, monkeypatch):
    names = ("Fix login", "Docs", "alpha", "beta", "gamma", "/work")

    for flag in ([], ["--json"], ["--csv"]):
        code, out, err = run_cli(capsys, monkeypatch, "sessions", "--anonymize", *flag)
        assert (code, err) == (0, "")
        assert "session-a" in out and "project-a" in out
        assert not any(name in out for name in names), flag


def test_compact_screen_fits_a_24_row_terminal_and_data_outputs_ignore_it(demo_cli, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--compact")
    assert (code, err) == (0, "") and len(out.splitlines()) == 18 + 4

    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--compact", "--top", "5")
    assert (code, err) == (0, "") and len(out.splitlines()) == 5 + 4

    code, out, err = run_cli(capsys, monkeypatch, "sessions", "--compact", "--json")
    assert (code, err, len(json.loads(out)["sessions"])) == (0, "", 20)


def test_a_title_with_a_newline_and_an_escape_prints_on_one_line_from_the_command(fake_claude, capsys, monkeypatch):
    session = fake_claude.session("/work/alpha", "sx")
    session.title("two\nlines \x1b[31mred", custom=True)
    session.prompt(at(12, 1, 8))
    session.assistant(at(12, 1, 8), output=1000)

    code, out, err = run_cli(capsys, monkeypatch, "sessions")

    assert (code, err) == (0, "")
    assert "\x1b" not in out
    assert len(out.splitlines()) == 1 + 2 + 1 + 1  # the title, the header and its rule, the row, the caption
    assert "two lines \ufffd[31mred" in out  # the Dataset reads the newline as a space and the escape as U+FFFD
