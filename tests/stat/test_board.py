"""The board that `ccs stat` opens in the browser: its data adds up (the sessions' agent time and cost to the
projects' days, and the projects' cost to the archive's), a project keeps its colour by its rank, the page holds no
session's title (ccs lists the sessions), loads nothing and runs only its own script, no project name can end the
data block, and `ccs stat` without a command opens it only in a terminal."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import subprocess
import sys
from datetime import UTC, datetime

import pytest
from demo.stat.make_demo import make_demo

from ccs.stat import paths
from ccs.stat.cli import main
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import tokens_total
from ccs.stat.metrics.board import build_board, project_colour
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.pricing import PriceTable
from ccs.stat.render.theme import CATEGORICAL

NOW = datetime(2026, 12, 2, 23, 30, tzinfo=UTC)


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def data_of(page: str) -> dict:
    (blob,) = re.findall(r'<script type="application/json" id="data">(.*?)</script>', page, re.DOTALL)
    return json.loads(blob)


@pytest.fixture
def ccstat(monkeypatch, capsys):
    """ccstat(*args) → (exit code, stdout, stderr) of `ccs stat <args> --tz UTC` at NOW, with no browser opened."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())
    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)

    def go(*args: str) -> tuple[int, str, str]:
        code = main([*args, "--tz", "UTC", "--color", "never", "--width", "80"])
        out, err = capsys.readouterr()
        return code, out, err

    go.opened = opened
    return go


def board_page() -> str:
    return (paths.cache_dir() / "ccstat-board.html").read_text(encoding="utf-8")


# The data


def test_the_board_adds_up_and_colours_projects_by_their_rank(tmp_path, store):
    make_demo(tmp_path / "claude", today=NOW.date())
    sync(store, tmp_path / "claude")
    first, _ = store.coverage()["transcripts"]
    period = parse_period(period="all", since=None, until=None, now=NOW, tz=UTC, data_start=first)
    ds = Dataset.load(store, period, PriceTable.load(), with_previous=False)

    data = build_board(ds, made=NOW)

    projects, sessions = data["projects"], data["sessions"]
    assert len(data["days"]) == len(period.days()) and data["made"] == "2026-12-02"
    assert sum(sum(p["cost"]) for p in projects) == pytest.approx(sum(m.cost for m in ds.msgs), rel=1e-6)
    assert sum(s["cost"] for s in sessions) == pytest.approx(sum(m.cost for m in ds.msgs), rel=1e-6)
    assert sum(sum(p["tokens"]) for p in projects) == sum(tokens_total(m) for m in ds.msgs)
    assert sum(s["time"] for s in sessions) == pytest.approx(sum(sum(p["time"]) for p in projects), abs=len(projects))
    totals = [sum(p["time"]) for p in projects]
    assert totals == sorted(totals, reverse=True)
    assert [p["color"] for p in projects] == [project_colour(n) for n in range(len(projects))]
    assert [p["sessions"] for p in projects] == [sum(s["p"] == n for s in sessions) for n in range(len(projects))]
    assert [s["ts"] for s in sessions] == sorted((s["ts"] for s in sessions), reverse=True)
    assert all(0 <= s["d"] <= s["e"] < len(data["days"]) for s in sessions)


# The page


def test_every_project_has_a_colour_of_its_own():
    colours = [project_colour(n) for n in range(40)]

    assert colours[:6] == list(CATEGORICAL)
    assert len(set(colours)) == 40 and all(re.fullmatch(r"#[0-9a-f]{6}", c) for c in colours)


def test_ccs_stat_board_writes_the_page_to_the_cache_and_opens_it(fake_claude, ccstat):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(at(12, 1, 9))
    s.assistant(at(12, 1, 9, 2), output=1_000)

    code, out, err = ccstat("board")

    path = paths.cache_dir() / "ccstat-board.html"
    assert (code, out, err) == (0, f"Wrote {path}\n", "")
    assert ccstat.opened == [path.as_uri()]
    assert oct(path.stat().st_mode & 0o777) == "0o600"  # it holds the names of the projects
    (session,) = data_of(board_page())["sessions"]
    assert (session["d"], session["m"], session["time"]) == (len(data_of(board_page())["days"]) - 2, 9 * 60, 120)


def test_a_session_runs_from_its_first_day_to_its_last(fake_claude, ccstat):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(at(11, 30, 23, 50))
    s.assistant(at(12, 1, 0, 10), output=1_000)
    ccstat("board", "--no-open")

    data = data_of(board_page())
    (session,) = data["sessions"]
    assert (data["days"][session["d"]], data["days"][session["e"]]) == ("2026-11-30", "2026-12-01")


def test_no_open_only_writes_the_page(fake_claude, ccstat):
    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))

    assert ccstat("board", "--no-open")[0] == 0
    assert ccstat.opened == []


def test_the_page_loads_nothing_and_runs_only_its_own_script(fake_claude, ccstat):
    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))
    ccstat("board", "--no-open")
    page = board_page()

    (csp,) = re.findall(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page)
    (style,) = re.findall(r"<style>(.*?)</style>", page, re.DOTALL)
    (script,) = re.findall(r"<script>(.*?)</script>", page, re.DOTALL)

    def sha(text: str) -> str:
        return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()

    assert csp == f"default-src 'none'; style-src 'sha256-{sha(style)}'; script-src 'sha256-{sha(script)}'"
    assert not re.search(r"\b(?:src|href)=", page)
    assert "innerHTML" not in script  # text from the archive goes in as textContent alone


def test_no_project_name_can_end_the_data_block(fake_claude, ccstat):
    folder = "<script>alert(1)<!--"  # a folder name has no '/'
    fake_claude.session(f"/work/{folder}", "s1").prompt(at(12, 1, 9))
    ccstat("board", "--no-open")
    page = board_page()

    assert folder not in page
    assert page.count("</script>") == 2 and page.count("<!--") == 0  # only the data block and the script end
    assert data_of(page)["projects"][0]["name"] == folder


def test_the_page_holds_no_session_title_and_anonymize_hides_project_names(fake_claude, ccstat):
    s = fake_claude.session("/work/secret-project", "s1-abcdefgh")
    s.title("a secret title")
    s.prompt(at(12, 1, 9))
    ccstat("board", "--no-open")
    assert "a secret title" not in board_page()

    ccstat("board", "--no-open", "--anonymize")
    page = board_page()
    assert "secret" not in page
    assert data_of(page)["projects"][0]["name"] == "project-a"


def test_an_archive_without_data_gives_an_empty_board(ccstat):
    assert ccstat("board", "--no-open")[0] == 0
    data = data_of(board_page())
    assert (data["days"], data["projects"], data["sessions"]) == (["2026-12-02"], [], [])


def test_json_and_csv_are_for_the_other_commands(ccstat):
    code, _, err = ccstat("board", "--json")
    assert (code, err) == (1, "ccs stat: ccs stat board writes a page: --json and --csv go with the other commands\n")


# The command line


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_in_a_terminal_ccs_stat_opens_the_board(fake_claude, ccstat, monkeypatch):
    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(sys, "stdout", Terminal())

    assert ccstat()[0] == 0

    assert ccstat.opened == [(paths.cache_dir() / "ccstat-board.html").as_uri()]


def test_in_a_terminal_json_prints_the_overview_and_a_named_command_prints_its_screen(fake_claude, ccstat,
                                                                                         monkeypatch):
    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(sys, "stdout", Terminal())

    assert ccstat("--json")[0] == 0
    assert json.loads(sys.stdout.getvalue())["title"].startswith("ccs stat · last 30 days (Nov 3 – Dec 2)")
    assert ccstat("overview")[0] == 0
    assert ccstat.opened == []


def test_in_a_pipe_ccs_stat_prints_the_overview(fake_claude, ccstat, monkeypatch):
    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))
    monkeypatch.setattr(sys, "stdin", io.StringIO())  # pipes, even under pytest -s in a terminal

    code, out, _ = ccstat()

    assert code == 0 and out.startswith("ccs stat · last 30 days (Nov 3 – Dec 2) · all projects")
    assert ccstat.opened == []


def test_the_command_line_loads_no_rich_until_a_command_runs():
    code = ("import sys, ccs.stat.cli; from ccs.stat.commands import discover; discover(); "
            "sys.exit(1 if any(m.split('.')[0] == 'rich' for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
