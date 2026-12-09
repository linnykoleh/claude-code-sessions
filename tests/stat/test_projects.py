"""Project rows for the overview's top projects and `ccs stat projects`: cost and share, active sessions, the 90th
percentile of the sessions' peak context, lines and files changed, the cost of each of the 12 weeks that end with
the period, the sort orders and --top, and labels hidden behind project-a, project-b… by cost; and the table of
`ccs stat projects` that draws them (golden files at 60 to 111 columns, --json, --csv, the empty state). No screen
imports another: the helpers the screens share live in render.table."""

from __future__ import annotations

import ast
import csv
import importlib.util
import io
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from demo.stat.make_demo import make_demo

from ccs.stat.cli import main
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money, total_cost
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.projects import ProjectRow, anonymized_label, build_projects, hidden_projects
from ccs.stat.pricing import PriceTable
from ccs.stat.render import screens
from ccs.stat.render.console import make_console
from ccs.stat.render.fmt import fmt_usd
from ccs.stat.render.screens.projects import render_projects
from ccs.stat.render.theme import DARK, LIGHT

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
NOW_ENV = "2026-12-02T12:00:00+00:00"
PRICES = PriceTable.load()
MINUS = "\u2212"


def at(month, day, hour=10):
    return datetime(2026, month, day, hour, 0, tzinfo=UTC)


def period(name):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def opus(output=0, read=0):
    """Opus 5.5: $20 per million output tokens, $0.20 per million cache-read tokens."""
    return (output * 20 + read * 0.2) / 1e6


@pytest.fixture
def store(fake_claude, tmp_path):
    """Three projects. The transcripts begin on Oct 10; the last 7 days are Nov 26 – Dec 2."""
    alpha = fake_claude.session("/work/alpha", "a0")
    alpha.prompt(at(10, 10))
    alpha.assistant(at(10, 10), output=100_000)  # $2.00
    fake_claude.session("/work/alpha", "a0b").assistant(at(10, 20), model="claude-sonnet-5-5", output=150_000)
    a1 = fake_claude.session("/work/alpha", "a1")
    a1.prompt(at(12, 1))
    a1.assistant(at(12, 1), output=150_000, read=500_000)  # half of the 1M window
    a2 = fake_claude.session("/work/alpha", "a2")
    a2.prompt(at(11, 27))
    a2.assistant(at(11, 27), output=50_000, read=800_000)
    b1 = fake_claude.session("/work/beta", "b1")
    b1.prompt(at(12, 2, 9))
    b1.assistant(at(12, 2, 9), output=250_000, read=100_000)
    g1 = fake_claude.session("/srv/gamma", "g1")
    g1.prompt(at(11, 28))
    g1.assistant(at(11, 28), output=25_000, read=50_000)
    g1.assistant(at(11, 28, 11), model="claude-future-9", output=10)  # no price: gamma's cost is a lower bound
    archive = Store.open(tmp_path / "archive.db")
    sync(archive, fake_claude.root)

    def edit(n, session, when, path, added, removed):
        return {"id": f"e{n}", "session_id": session, "agent_kind": "main", "ts": when.timestamp(), "tool": "Edit",
                "file_path": path, "op": "edit", "added": added, "removed": removed, "method": "patch"}

    archive.upsert_rows("edits", [edit(1, "a1", at(12, 1, 11), "/work/alpha/x.py", 10, 2),
                                  edit(2, "a1", at(12, 1, 12), "/work/alpha/y.py", 5, 0),
                                  edit(3, "a2", at(11, 27, 11), "/work/alpha/x.py", 1, 1),
                                  edit(4, "g1", at(11, 28, 12), "/srv/gamma/z.py", 100, 50)])
    yield archive
    archive.close()


def test_project_rows_rank_by_cost_and_anonymize(store):
    ds = Dataset.load(store, period("7d"), PRICES)
    alpha_cost = opus(150_000, 500_000) + opus(50_000, 800_000)
    beta_cost, gamma_cost = opus(250_000, 100_000), opus(25_000, 50_000)
    total = alpha_cost + beta_cost + gamma_cost

    rows = build_projects(ds)

    beta, alpha, gamma = rows
    assert [(r.label, r.path, r.cost.partial, r.sessions) for r in rows] == [
        ("beta", "/work/beta", False, 1), ("alpha", "/work/alpha", False, 2), ("gamma", "/srv/gamma", True, 1)]
    assert [r.cost.usd for r in rows] == pytest.approx([beta_cost, alpha_cost, gamma_cost])
    assert [r.share for r in rows] == pytest.approx([beta_cost / total, alpha_cost / total, gamma_cost / total])
    assert (alpha.lines_added, alpha.lines_removed, alpha.files) == (16, 3, 2)
    assert (gamma.lines_added, gamma.lines_removed, gamma.files) == (100, 50, 1)
    assert (beta.lines_added, beta.lines_removed, beta.files) == (0, 0, 0)
    # The sessions' peak fills are 0.5 and 0.8 for alpha; the unpriced model of gamma has no known window.
    assert (alpha.ctx_p90, beta.ctx_p90, gamma.ctx_p90) == pytest.approx((0.5 + 0.9 * 0.3, 0.1, 0.05))

    def labels(**options):
        return [r.label for r in build_projects(ds, **options)]

    assert labels(sort="sessions") == ["alpha", "beta", "gamma"]  # a tie goes to the higher cost
    assert labels(sort="lines") == ["gamma", "alpha", "beta"]
    assert labels(sort="name") == ["alpha", "beta", "gamma"]
    top = build_projects(ds, top=2)
    assert [r.label for r in top] == ["beta", "alpha"]
    assert top[0].share == pytest.approx(beta_cost / total)  # a share of all projects, not of the shown ones

    hidden = build_projects(ds, anonymize=True)
    assert [(r.label, r.path) for r in hidden] == [("project-a", "project-a"), ("project-b", "project-b"),
                                                   ("project-c", "project-c")]
    assert [r.cost for r in hidden] == [r.cost for r in rows]
    assert labels(anonymize=True, sort="lines") == ["project-c", "project-b", "project-a"]  # ranks stay by cost
    assert labels(anonymize=True, sort="name") == ["project-a", "project-b", "project-c"]

    with pytest.raises(ValueError, match="unknown sort 'size': use cost, sessions, lines or name"):
        build_projects(ds, sort="size")
    with pytest.raises(ValueError, match="--top needs a number from 1, got 0"):
        build_projects(ds, top=0)


def test_weekly_cost_covers_the_12_weeks_that_end_with_the_period(store):
    # The weeks run Sep 10–16, …, Oct 1–7, Oct 8–14, …, Nov 26 – Dec 2. A week no day of which has data is None; a
    # week with data on some days, such as Oct 8–14 (the transcripts begin on Oct 10), has the spend of those days;
    # a covered week without spend is 0.
    before = [None] * 4
    alpha = [*before, 2.0, 1.5, 0.0, 0.0, 0.0, 0.0, 0.0, opus(150_000, 500_000) + opus(50_000, 800_000)]
    beta = [*before, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, opus(250_000, 100_000)]

    def weekly(ds):
        return {r.label: r.weekly for r in build_projects(ds)}

    week = weekly(Dataset.load(store, period("7d"), PRICES))
    assert (week["alpha"], week["beta"]) == (pytest.approx(alpha), pytest.approx(beta))
    assert weekly(Dataset.load(store, period("7d"), PRICES, with_previous=False)) == week
    assert weekly(Dataset.load(store, period("90d"), PRICES)) == week  # the weeks sit inside the period
    opus_only = weekly(Dataset.load(store, period("7d"), PRICES, model="opus"))
    assert opus_only["alpha"] == pytest.approx([*before, 2.0, 0.0, *alpha[6:]])  # the sonnet week is filtered out


def test_anonymized_names_sort_by_the_cost_rank_behind_them(fake_claude, tmp_path):
    for n in range(28):  # past project-z, where a sort by text would put project-aa before project-b
        fake_claude.session(f"/work/p{n:02d}", f"s{n:02d}").assistant(at(12, 1), output=1000 * (28 - n))
    archive = Store.open(tmp_path / "many.db")
    try:
        sync(archive, fake_claude.root)
        ds = Dataset.load(archive, period("7d"), PRICES)

        rows = build_projects(ds, anonymize=True, sort="name")

        assert [r.label for r in rows] == [anonymized_label(n) for n in range(28)]
        assert [r.cost.usd for r in rows] == sorted((r.cost.usd for r in rows), reverse=True)
        assert [r.label for r in build_projects(ds, sort="name")][:3] == ["p00", "p01", "p02"]
    finally:
        archive.close()


def test_hidden_names_follow_the_projects_tables_rank_on_ties(fake_claude, tmp_path):
    """Equal costs rank by label whatever its case, then by path: one ranking names a project in every view that hides
    it (hidden_projects, which code and context take) as the projects table does."""
    for name in ("gamma", "Beta", "alpha"):
        fake_claude.session(f"/work/{name}", f"s-{name}").assistant(at(12, 1), output=1000)
    archive = Store.open(tmp_path / "ties.db")
    try:
        sync(archive, fake_claude.root)
        ds = Dataset.load(archive, period("7d"), PRICES)
        real, hidden, names = build_projects(ds), build_projects(ds, anonymize=True), hidden_projects(ds)
    finally:
        archive.close()

    assert [row.label for row in real] == ["alpha", "Beta", "gamma"]
    assert [names[row.path] for row in real] == [row.label for row in hidden] == ["project-a", "project-b", "project-c"]


def test_anonymized_labels_continue_after_z():
    assert [anonymized_label(n) for n in (0, 1, 25, 26, 27, 701, 702)] == [
        "project-a", "project-b", "project-z", "project-aa", "project-ab", "project-zz", "project-aaa"]


def test_no_projects_without_data(tmp_path):
    store = Store.open(tmp_path / "empty.db")
    try:
        ds = Dataset.load(store, period("30d"), PRICES)
        assert (build_projects(ds), ds.trail()) == ([], [])  # the trail is read while the store is open
    finally:
        store.close()


# The screen and `ccs stat projects`


def plain(renderable, width):
    console = make_console(color="never", width=width, record=True, file=io.StringIO())
    console.print(renderable)
    return console.export_text()


def screen(rows, width, theme=DARK, **options):
    return plain(render_projects(rows, theme, width=width, **options), width)


def escape(color):
    """The truecolor escape code that starts text in `color` ('#rrggbb')."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[38;2;{r};{g};{b}m"


def line_of(text, label):
    return next(line for line in text.splitlines() if line.startswith(label))


@pytest.fixture
def demo(tmp_path):
    """The demo's 120 days as the Claude Code folder `ccs stat` reads, and an archive of the same files to compare
    with."""
    make_demo(tmp_path / "claude", today=date(2026, 12, 2))
    archive = Store.open(tmp_path / "expected.db")
    sync(archive, tmp_path / "claude")
    yield archive
    archive.close()


def run_cli(capsys, monkeypatch, *argv):
    monkeypatch.setenv("CCSTAT_NOW", NOW_ENV)
    code = main(["--tz", "UTC", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_project_rows_sum_to_overview_cost(store):
    ds = Dataset.load(store, period("7d"), PRICES)
    rows = build_projects(ds)
    overview = total_cost(ds.msgs)  # what the overview's cost tile adds up

    assert sum(r.cost.usd for r in rows) == pytest.approx(overview.usd)
    assert any(r.cost.partial for r in rows) is overview.partial is True  # gamma's unpriced model
    assert sum(r.share for r in rows) == pytest.approx(1.0)
    text = screen(rows, 111)
    for row in rows:  # the screen prints the numbers of the rows
        assert fmt_usd(row.cost.usd, partial=row.cost.partial) in line_of(text, row.label).split()
    only_alpha = build_projects(Dataset.load(store, period("7d"), PRICES, project="alpha"))
    assert [r.label for r in only_alpha] == ["alpha"] and only_alpha[0].share == 1.0  # the filter leaves one project


def test_json_carries_the_rows_and_their_cost(demo, capsys, monkeypatch):
    ds = Dataset.load(demo, period("30d"), PRICES)
    rows = build_projects(ds)

    code, out, err = run_cli(capsys, monkeypatch, "projects", "--json")

    document = json.loads(out)
    assert (code, err, document["schema_version"]) == (0, "", 1)
    assert document["sort"] == "cost" and document["period"]["label"].startswith("last 30 days")
    assert (document["period"]["since"], document["period"]["until"]) == ("2026-11-03", "2026-12-02")
    assert sum(p["cost"]["usd"] for p in document["projects"]) == pytest.approx(total_cost(ds.msgs).usd)
    assert sum(p["share"] for p in document["projects"]) == pytest.approx(1.0)
    assert [p["label"] for p in document["projects"]] == [r.label for r in rows]
    assert [p["cost"]["usd"] for p in document["projects"]] == pytest.approx([r.cost.usd for r in rows])
    assert [(p["sessions"], p["files"]) for p in document["projects"]] == [(r.sessions, r.files) for r in rows]
    assert [p["cost_per_session"] for p in document["projects"]] == pytest.approx(
        [r.cost.usd / r.sessions for r in rows])


def test_weekly_sparkline_blank_for_weeks_without_data(store):
    rows = build_projects(Dataset.load(store, period("7d"), PRICES))
    text = screen(rows, 111)

    # The transcripts begin on Oct 10, so the first 4 of the 12 weeks have no data: blank cells, not ▁. After that a
    # week without spend is ▁ and the busiest week of the project is █.
    assert line_of(text, "alpha")[-12:] == "    ▄▃▁▁▁▁▁█"  # 2.0 and 1.5 against 4.26 a week
    assert line_of(text, "beta")[-12:] == "    ▁▁▁▁▁▁▁█"
    assert line_of(text, "gamma")[-12:] == "    ▁▁▁▁▁▁▁█"
    assert " ▁" not in line_of(text, "alpha")[-12:-8]
    for line in (line_of(text, label) for label in ("alpha", "beta", "gamma")):
        assert len(line) == len(line_of(text, "alpha"))  # the columns line up


def test_screen_prints_dashes_where_a_value_is_unknown(store):
    rows = build_projects(Dataset.load(store, period("7d"), PRICES))
    text = screen(rows, 111)

    assert "n/a" not in line_of(text, "alpha")
    assert fmt_usd(rows[2].cost.usd, partial=True) in line_of(text, "gamma")  # '$…+': a lower bound
    assert {"+16", f"{MINUS}3"} <= set(line_of(text, "alpha").split())
    assert {"+0", f"{MINUS}0"} <= set(line_of(text, "beta").split())
    header = text.splitlines()[0]
    for title in ("+Lines", f"{MINUS}Lines"):  # right-aligned: each cell ends where its header ends
        end = header.index(title) + len(title)
        assert [line_of(text, label)[:end].split()[-1][0] for label in ("beta", "alpha", "gamma")] == [title[0]] * 3


def test_added_and_removed_lines_take_the_diff_colours(store):
    rows = build_projects(Dataset.load(store, period("7d"), PRICES))
    for theme in (DARK, LIGHT):
        out = io.StringIO()
        console = make_console(color="always", width=111, file=out, env={"TERM": "xterm", "COLORTERM": "truecolor"})
        console.print(render_projects(rows, theme, width=111))

        assert escape(theme.added) in out.getvalue() and escape(theme.removed) in out.getvalue()
        assert escape(theme.accent) in out.getvalue()  # the bars and the latest week


def test_screen_at_each_width_matches_its_golden_file(demo, golden):
    rows = build_projects(Dataset.load(demo, period("30d"), PRICES, with_previous=False))
    assert len(rows) == 6

    for width in (111, 100, 80, 60):
        text = screen(rows, width, title="Projects · last 30 days (Nov 3 – Dec 2)")
        golden(f"projects_{width}", text)
        assert max(len(line) for line in text.splitlines()) <= width  # golden() ignores trailing spaces
        assert len(text.splitlines()) == 6 + 4  # the title, the header, its rule, 6 rows and the caption


def test_screen_drops_columns_by_priority_and_keeps_the_trend(demo):
    rows = build_projects(Dataset.load(demo, period("30d"), PRICES, with_previous=False))
    headers = {}
    for width in (111, 100, 90, 80, 60):
        lines = screen(rows, width).splitlines()
        headers[width] = lines[0]
        assert len(lines) == 6 + 3 and max(len(line) for line in lines) <= width
    for width in (111, 100):
        assert all(name in headers[width] for name in ("Project", "Cost", "Share", "Sessions", "$/sess", "Ctx p90",
                                                       "+Lines", f"{MINUS}Lines", "Files", "Trend"))
    assert "Files" not in headers[90] and "$/sess" not in headers[90] and "Ctx p90" in headers[90]
    assert "Ctx p90" not in headers[80] and "+Lines" in headers[80]  # the context goes before the lines
    assert "Ctx p90" not in headers[60] and "Lines" not in headers[60]
    assert all(name in headers[60] for name in ("Project", "Cost", "Share", "Trend"))
    for width in range(60, 121):  # the lines added and removed go together, never one without the other
        header = screen(rows, width).splitlines()[0].split()
        assert ("+Lines" in header) == (f"{MINUS}Lines" in header), width


def test_csv_round_trip_gives_same_numbers(demo, capsys, monkeypatch):
    expected = build_projects(Dataset.load(demo, period("30d"), PRICES), sort="lines", top=4)

    code, out, err = run_cli(capsys, monkeypatch, "projects", "--csv", "--sort", "lines", "--top", "4")

    assert (code, err) == (0, "")
    table = list(csv.DictReader(io.StringIO(out)))
    assert list(table[0]) == ["label", "path", "cost_usd", "cost_partial", "share", "sessions", "ctx_p90",
                              "lines_added", "lines_removed", "files", "weekly", "cost_per_session"]
    assert [r["label"] for r in table] == [r.label for r in expected]
    for got, row in zip(table, expected, strict=True):
        assert (got["path"], got["cost_partial"]) == (row.path, "true" if row.cost.partial else "false")
        assert float(got["cost_usd"]) == pytest.approx(row.cost.usd)
        assert float(got["share"]) == pytest.approx(row.share)
        assert float(got["cost_per_session"]) == pytest.approx(row.cost.usd / row.sessions)
        assert float(got["ctx_p90"]) == pytest.approx(row.ctx_p90)
        assert [int(got[k]) for k in ("sessions", "lines_added", "lines_removed", "files")] == [
            row.sessions, row.lines_added, row.lines_removed, row.files]
        weekly = json.loads(got["weekly"])
        assert [w is None for w in weekly] == [w is None for w in row.weekly]
        assert [w for w in weekly if w is not None] == pytest.approx([w for w in row.weekly if w is not None])


def test_hidden_names_reach_every_output(demo, capsys, monkeypatch):
    shown = [r.label for r in build_projects(Dataset.load(demo, period("30d"), PRICES))]

    for flag in ([], ["--json"], ["--csv"]):
        code, out, err = run_cli(capsys, monkeypatch, "projects", "--anonymize", *flag)
        assert (code, err) == (0, "")
        assert "project-a" in out
        assert not any(label in out for label in shown) and "/Users/demo" not in out


def test_projects_command_prints_the_screen(demo, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "projects")

    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0].startswith("Projects · last 30 days (Nov 3 – Dec 2)")
    assert "payments-api" in out and "API-equivalent at list price" in out
    assert max(len(line) for line in lines) <= 80  # into a pipe the screen is 80 columns wide
    assert "\x1b" not in out
    code, out, err = run_cli(capsys, monkeypatch, "projects", "--top", "2", "--sort", "name", "--width", "60")
    assert (code, err, len(out.splitlines())) == (0, "", 2 + 4)
    assert max(len(line) for line in out.splitlines()) <= 60
    with pytest.raises(SystemExit) as refused:
        run_cli(capsys, monkeypatch, "projects", "--sort", "size")
    assert refused.value.code == 2 and "invalid choice: 'size'" in capsys.readouterr().err


def test_tables_with_no_data_say_so(capsys, monkeypatch, tmp_path):
    text = screen([], 80, title="Projects · last 30 days (Nov 3 – Dec 2)", hint="Try --period all.")
    assert text.splitlines() == ["Projects · last 30 days (Nov 3 – Dec 2)", "No projects with activity in this period.",
                                 "Try --period all."]
    assert screen([], 80).splitlines() == ["No projects with activity in this period."]  # no title, no hint

    for folder in (None, "projects"):  # no Claude Code folder at all, and one that has no transcripts yet
        if folder:
            (tmp_path / "claude" / folder).mkdir(parents=True)
        code, out, err = run_cli(capsys, monkeypatch, "projects")
        assert (code, err) == (0, "") and "No projects" in out and out.splitlines()[-1] == "Try --period all."
        code, out, err = run_cli(capsys, monkeypatch, "projects", "--period", "all")
        assert (code, err) == (0, "") and "No projects" in out and "Try" not in out  # nothing left to try

        code, out, err = run_cli(capsys, monkeypatch, "projects", "--json")
        document = json.loads(out)
        assert (code, err, document["projects"], document["schema_version"]) == (0, "", [], 1)

        assert run_cli(capsys, monkeypatch, "projects", "--csv") == (0, "", "")


def test_an_empty_table_under_filters_suggests_leaving_them_out(store, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "projects", "--period", "all", "--project", "beta", "--model",
                             "claude-future-9")  # beta's only session ran on opus

    assert (code, err) == (0, "")
    assert out.splitlines()[1:] == ["No projects with activity in this period.", "Try without --project and --model."]


def test_project_labels_are_shown_as_written_never_as_markup():
    row = ProjectRow("[bold]app[/] [oops", "/work/app", Money(1.0, False), 1.0, 1, 0.5, 3, 1, 1, [None, 1.0])

    assert "[bold]app[/] [oops" in screen([row], 111)


def test_compact_screen_fits_a_24_row_terminal_and_data_outputs_ignore_it(fake_claude, capsys, monkeypatch):
    for n in range(20):
        fake_claude.session(f"/work/p{n:02d}", f"s{n:02d}").assistant(at(12, 1), output=1000 * (n + 1))

    code, out, err = run_cli(capsys, monkeypatch, "projects")
    assert (code, err) == (0, "") and len(out.splitlines()) == 20 + 4
    code, out, err = run_cli(capsys, monkeypatch, "projects", "--compact")
    assert (code, err) == (0, "") and len(out.splitlines()) == 18 + 4
    code, out, err = run_cli(capsys, monkeypatch, "projects", "--compact", "--top", "3")
    assert (code, err) == (0, "") and len(out.splitlines()) == 3 + 4
    code, out, err = run_cli(capsys, monkeypatch, "projects", "--compact", "--json")
    assert (code, err, len(json.loads(out)["projects"])) == (0, "", 20)


def test_control_characters_in_a_project_label_never_wrap_a_row_or_reach_the_terminal():
    row = ProjectRow("app\nsecond\x1b[31m line\t\u2028end", "/work/app", Money(1.0, False), 1.0, 1, 0.5, 3, 1, 1,
                     [None, 1.0])

    for width in (111, 80, 60):
        text = screen([row], width)

        assert "\x1b" not in text and "\t" not in text and "\u2028" not in text
        assert len(text.splitlines()) == 4  # the header, its rule, the row and the caption: the row did not wrap
        assert max(len(line) for line in text.splitlines()) <= width
    assert "app second\ufffd[31m line  end" in screen([row], 140)  # as ccs.stat.text.clean writes it


# The screens' modules


def screens_imported(path):
    """The modules of ccs.stat.render.screens that the module at `path` imports anywhere in it, by name."""
    package = screens.__name__
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            base = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            modules = [base, *(f"{base}.{alias.name}" for alias in node.names)]
        elif isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        else:
            continue
        found.update(module.removeprefix(f"{package}.").split(".")[0] for module in modules
                     if module.startswith(f"{package}."))
    return found


def test_no_screen_imports_another_screen():
    folder = Path(screens.__file__).parent
    names = {path.stem for path in folder.glob("*.py")} - {"__init__"}
    assert {"overview", "projects", "detail"} <= names

    imported = {name: screens_imported(folder / f"{name}.py") & (names - {name}) for name in sorted(names)}
    assert {name: found for name, found in imported.items() if found} == {}  # shared helpers live in render.table
