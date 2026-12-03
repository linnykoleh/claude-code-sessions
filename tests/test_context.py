"""Context and cache, `ccstat context`: the sessions' peak context in bins of their model's window, the turns of every
thread with the shares above 200K and 400K, the compactions, the base context of each project, the cache hit rate of
the main thread and of its agents, the cache rebuilt after a break by the TTL its request asked for and what that
cost (the rebuilds check A2 judges, by the same rule, and its share written as A2 writes it), --json and --csv with
the screen's numbers, the empty state, and the screen from 60 to 120 columns and in 24 rows."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from demo.make_demo import make_demo
from rich.cells import cell_len

from builders import FakeClaude, SessionWriter
from ccstat.cli import main
from ccstat.ingest.store import Store
from ccstat.ingest.sync import sync
from ccstat.metrics import checks
from ccstat.metrics import context as context_model
from ccstat.metrics.aggregate import Money, percentile
from ccstat.metrics.context import ContextView, Rebuilds, build_context, cache_rebuilds, turn_context
from ccstat.metrics.dataset import Dataset
from ccstat.metrics.overview import build_overview
from ccstat.metrics.period import Period, parse_period
from ccstat.metrics.projects import build_projects
from ccstat.pricing import PriceTable
from ccstat.render.console import make_console
from ccstat.render.screens.context import render_context
from ccstat.render.theme import DARK, LIGHT, STATUS

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
BINS = ["0–10%", "10–20%", "20–30%", "30–40%", "40–50%", "50–60%", "60–70%", "70–80%", "80–90%", "90–100%"]

Build = Callable[[FakeClaude], None]


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def last(name: str) -> Period:
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def cost(model: str, **tokens: int) -> float:
    """What one response of `model` costs at list price."""
    return PRICES.cost(model, **{"input": 0, "output": 0, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0,
                                 **tokens})


def iteration(kind: str, read: int) -> dict[str, Any]:
    """One iteration of a response's usage that read `read` tokens from the cache."""
    return {"type": kind, "model": "claude-opus-5-5", "input_tokens": 0, "output_tokens": 100,
            "cache_read_input_tokens": read, "cache_creation_input_tokens": 0,
            "cache_creation": {"ephemeral_1h_input_tokens": 0, "ephemeral_5m_input_tokens": 0}}


def session(fake: FakeClaude, project: str, name: str, start: datetime, *contexts: int,
            model: str = "claude-opus-5-5") -> SessionWriter:
    """A session that starts with a prompt at `start`, then a response a minute for each context, read from the
    cache."""
    s = fake.session(project, name)
    s.prompt(start)
    for n, context in enumerate(contexts):
        s.assistant(start + timedelta(minutes=n), model=model, read=context)
    return s


def draw(view: ContextView, width: int, *, compact: bool = False) -> str:
    """What a pipe or a NO_COLOR terminal of `width` columns shows."""
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_context(view, DARK, width=width, compact=compact))
    return console.export_text()


def line_of(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


@pytest.fixture
def dataset(tmp_path) -> Iterator[Callable[[Build], Dataset]]:
    """dataset(build) → the Dataset of the last 30 days (Nov 3 – Dec 2), from a fake Claude Code folder that
    build(fake) filled; the archives close after the test."""
    stores: list[Store] = []

    def load(build: Build) -> Dataset:
        n = len(stores)
        fake = FakeClaude(tmp_path / f"claude-{n}")
        build(fake)
        store = Store.open(tmp_path / f"archive-{n}.db")
        stores.append(store)
        sync(store, fake.root, workers=1)
        return Dataset.load(store, last("30d"), PRICES, with_previous=False)

    yield load
    for store in stores:
        store.close()


# The numbers


def test_peak_fill_bins_use_model_window(dataset):
    def build(fake: FakeClaude) -> None:
        session(fake, "/work/alpha", "small", at(12, 1), 100_000, 150_000, model="claude-haiku-4-5")  # 75% of 200K
        big = session(fake, "/work/alpha", "big", at(12, 1), 150_000)  # 15% of Opus 5.5's 1M
        helper = big.subagent()  # an agent works in a context of its own
        helper.task_prompt(at(12, 1, 11))
        helper.assistant(at(12, 1, 11), read=950_000)
        session(fake, "/work/alpha", "past-200k", at(12, 1), 350_000, model="claude-haiku-4-5")  # on the 1M variant
        session(fake, "/work/alpha", "near-full", at(12, 1), 190_000, model="claude-haiku-4-5")  # 95% of 200K
        session(fake, "/work/alpha", "no-window", at(12, 1), 500_000, model="claude-future-9")  # no price, no window

    view = build_context(dataset(build))

    assert view.peak_bins == list(zip(BINS, [0, 1, 0, 1, 0, 0, 0, 1, 0, 1], strict=True))
    assert view.sessions == 4
    assert view.peak_p90 == pytest.approx(percentile([0.75, 0.15, 0.35, 0.95], 90))


def test_turn_context_counts_the_turns_of_every_thread(dataset):
    def build(fake: FakeClaude) -> None:
        s = session(fake, "/work/alpha", "s1", at(12, 1), 100_000, 150_000, 250_000, 450_000)
        s.assistant(at(12, 1, 11), iterations=[iteration("message", 300_000), iteration("advisor_message", 900_000)])
        helper = s.subagent()
        helper.task_prompt(at(12, 1, 12))
        helper.assistant(at(12, 1, 12), read=950_000)  # a subagent's turn, in a context of its own
        flow = s.workflow("wf_1")
        flow.task_prompt(at(12, 1, 13))
        flow.assistant(at(12, 1, 13), read=50_000)  # a workflow agent's turn

    ds = dataset(build)
    turns = turn_context(ds.msgs)  # 50K, 100K, 150K, 250K, 300K, 450K and 950K; the advisor's iteration: none
    view = build_context(ds)

    assert turns == (7, 250_000, 650_000, pytest.approx(4 / 7), pytest.approx(2 / 7))
    assert {name: getattr(view, name) for name in turns._fields} == turns._asdict()  # the view's fields, the same


def test_compactions_keep_their_day_trigger_and_tokens_before(dataset):
    def build(fake: FakeClaude) -> None:
        s = session(fake, "/work/alpha", "s1", at(11, 28, 9), 100_000)
        s.system("compact_boundary", at(11, 28, 10),
                 compactMetadata={"trigger": "manual", "preTokens": 750_231, "postTokens": 45_000})
        s.system("compact_boundary", at(12, 2, 9), compactMetadata={"trigger": "auto", "preTokens": 612_000})
        s.system("compact_boundary", at(12, 2, 10), compactMetadata={})  # says neither

    view = build_context(dataset(build))

    assert view.compactions == [(date(2026, 11, 28), "manual", 750_231), (date(2026, 12, 2), "auto", 612_000),
                                (date(2026, 12, 2), "unknown", None)]


def test_base_context_is_the_median_first_request_of_the_sessions_that_began_in_the_period(dataset):
    def build(fake: FakeClaude) -> None:
        session(fake, "/work/alpha", "a1", at(11, 20), 60_000, 200_000)  # the later turns are no base
        session(fake, "/work/alpha", "a2", at(11, 21), 80_000)
        session(fake, "/work/alpha", "a3", at(11, 22), 100_000)
        session(fake, "/work/beta", "b1", at(11, 23), 90_000)
        older = session(fake, "/work/beta", "b0", at(11, 2, 23), 20_000)  # began the day before the period
        older.assistant(at(11, 4), read=300_000)

    view = build_context(dataset(build))

    assert view.base_context == [("beta", 90_000), ("alpha", 80_000)]


def test_anonymize_hides_the_project_names_as_ccstat_projects_does(dataset):
    def build(fake: FakeClaude) -> None:
        session(fake, "/work/alpha", "a1", at(11, 20), 60_000)
        session(fake, "/work/beta", "b1", at(11, 21), 90_000, 400_000)  # beta costs more: project-a

    ds = dataset(build)
    alias = {named.label: hidden.label
             for named, hidden in zip(build_projects(ds), build_projects(ds, anonymize=True), strict=True)}

    hidden = build_context(ds, anonymize=True)

    assert hidden.base_context == [(alias[label], tokens) for label, tokens in build_context(ds).base_context]
    assert hidden.base_context == [("project-a", 90_000), ("project-b", 60_000)]


def test_cache_hit_main_vs_delegated(dataset):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 9))
        s.assistant(at(12, 1, 9), read=90_000, cw1h=10_000)  # 90% of its input from the cache
        s.assistant(at(12, 1, 9, 5), read=80_000, cw1h=20_000)  # 80%
        helper = s.subagent()
        helper.task_prompt(at(12, 1, 9, 1))
        helper.assistant(at(12, 1, 9, 1), read=50_000, cw5=50_000, cache_ttl="5m")  # 50%
        flow = s.workflow("wf_1")
        flow.task_prompt(at(12, 1, 9, 2))
        flow.assistant(at(12, 1, 9, 2), input=30_000, read=70_000)  # 70%

    def main_thread_alone(fake: FakeClaude) -> None:
        session(fake, "/work/alpha", "s1", at(12, 1), 100_000)

    view = build_context(dataset(build))

    assert (view.cache_hit_main, view.cache_hit_delegated) == (pytest.approx(170 / 200), pytest.approx(120 / 200))
    assert build_context(dataset(main_thread_alone)).cache_hit_delegated is None


def test_rebuild_after_idle_uses_ttl_and_rebuild_cost_formula(dataset):
    def build(fake: FakeClaude) -> None:
        s = fake.session("/work/alpha", "s1")
        s.prompt(at(12, 1, 9))
        s.assistant(at(12, 1, 9), output=1_000, read=95_000, cw1h=5_000)  # asks the cache to keep it an hour
        s.assistant(at(12, 1, 9, 30), read=0, cw1h=30_000)  # cold, but back within the hour: kept
        s.assistant(at(12, 1, 11), read=0, cw1h=30_000)  # cold after 90 minutes: rebuilt
        s.assistant(at(12, 1, 11, 30), read=0, cw5=10_000, cw1h=20_000, cache_ttl="5m")  # 30 of its 5 minutes
        s.assistant(at(12, 1, 13, 30), read=60_000, cw1h=40_000)  # two hours, but 60% read from the cache
        helper = s.subagent()
        helper.task_prompt(at(12, 1, 9, 1))
        helper.assistant(at(12, 1, 9, 1), read=50_000, cw5=1_000, cache_ttl=None)
        helper.assistant(at(12, 1, 9, 10), read=0, cw5=10_000, cache_ttl=None)  # an agent's cache keeps 5 minutes
        future = fake.session("/work/alpha", "s2")
        future.prompt(at(12, 2, 8))
        future.assistant(at(12, 2, 8), model="claude-future-9", read=10_000)
        future.assistant(at(12, 2, 10), model="claude-future-9", read=0, cw1h=10_000)  # rebuilt, at no known price

    ds = dataset(build)
    view = build_context(ds)
    # cw5 × (write 5m − read) + cw1h × (write 1h − read), at Opus 5.5's $5, $8 and $0.20 a million
    rebuilt = (30_000 * (8 - 0.20) + 10_000 * (5 - 0.20) + 20_000 * (8 - 0.20) + 10_000 * (5 - 0.20)) / 1e6
    main_thread = (cost("claude-opus-5-5", output=1_000, cache_read=95_000, cache_write_1h=5_000)
                   + 2 * cost("claude-opus-5-5", cache_write_1h=30_000)
                   + cost("claude-opus-5-5", cache_write_5m=10_000, cache_write_1h=20_000)
                   + cost("claude-opus-5-5", cache_read=60_000, cache_write_1h=40_000))

    assert (view.rebuilds, view.rebuild_cost) == (4, Money(pytest.approx(rebuilt), True))
    assert view.rebuild_share == pytest.approx(rebuilt / main_thread)
    assert cache_rebuilds(ds.msgs, ds.prices) == (view.rebuilds, view.rebuild_cost, view.rebuild_share)


def ten_sessions_and_a_break(fake: FakeClaude) -> None:
    """Ten sessions of a reply ($0.079 each); the first comes back after 90 minutes to a request that reads nothing
    from the cache and writes 30K tokens to it for an hour: $0.234 more than a read, of the main thread's $1.05."""
    for n in range(10):
        s = fake.session("/work/alpha", f"s{n}")
        s.prompt(at(11, 20 + n))
        s.assistant(at(11, 20 + n), output=1_000, read=95_000, cw1h=5_000)
        if n == 0:
            s.assistant(at(11, 20, 11, 30), output=1_000, read=0, cw1h=30_000)


def test_check_a2_judges_the_rebuilds_the_screen_shows(dataset):
    ds = dataset(ten_sessions_and_a_break)

    view = build_context(ds)
    (a2,) = [result for result in checks.run_checks(ds) if result.id == "A2"]

    assert (view.rebuilds, view.rebuild_cost, view.rebuild_share) == (
        1, Money(pytest.approx(0.234), False), pytest.approx(0.234 / 1.05))
    assert (a2.status, a2.value_text) == ("fix", "22%")


def test_the_screen_and_check_a2_take_the_ttl_from_the_same_rule(dataset, monkeypatch):
    def build(fake: FakeClaude) -> None:
        for n in range(10):
            s = session(fake, "/work/alpha", f"s{n}", at(11, 20 + n), 100_000)
            s.assistant(at(11, 20 + n, 11, 30), read=0, cw1h=30_000, cache_ttl=None)  # back after 90 minutes

    def a2(ds: Dataset) -> tuple[str, str]:
        (result,) = [result for result in checks.run_checks(ds) if result.id == "A2"]
        return result.status, result.value_text

    ds = dataset(build)
    assert (build_context(ds).rebuilds, a2(ds)[0]) == (10, "fix")  # past the main thread's hour of checks.toml
    rules = checks.load_rules()
    rules["checks"]["A2"]["ttl"] = 2 * 3600  # a main thread whose request names no TTL keeps it two hours
    monkeypatch.setattr(checks, "load_rules", lambda: rules)

    assert build_context(ds).rebuilds == 0
    assert a2(ds) == ("good", "0%")


@pytest.mark.parametrize(("share", "text"), [(0.215, "21%"), (0.495, "49%"), (0.0785, "7.9%")])
def test_the_rebuilds_share_reads_as_check_a2_writes_it(dataset, monkeypatch, share, text):
    """Shares whose text depends on rounding them before they are written: 0.215 is 21.5 percent once multiplied, but
    0.21499… as the float it is, so a check rounds it to 0.21 and writes '21%'."""
    ds = dataset(ten_sessions_and_a_break)
    found = Rebuilds(1, Money(0.234, False), share)  # what the screen and the check both take from cache_rebuilds
    monkeypatch.setattr(context_model, "cache_rebuilds", lambda *_: found)
    monkeypatch.setattr(checks, "cache_rebuilds", lambda *_: found)
    (a2,) = [result for result in checks.run_checks(ds) if result.id == "A2"]

    shown = line_of(draw(build_context(ds), 80), "After breaks").rstrip()

    assert a2.value_text == text
    assert shown == f"After breaks  1 rebuild · $0.23 · {a2.value_text} of main-thread cost"


# The command


@pytest.fixture
def run_context(monkeypatch, capsys):
    """run(*flags) → (exit code, stdout, stderr) of `ccstat context` at 80 columns without colour, in UTC, at noon
    UTC on Wednesday, Dec 2, 2026."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def run(*flags: str) -> tuple[int, str, str]:
        code = main(["context", "--tz", "UTC", "--color", "never", "--width", "80", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return run


def two_projects(fake: FakeClaude) -> None:
    """alpha: a session on Haiku 4.5 (a 200K window) that peaks at 85% of it, is compacted, and comes back after
    two hours to rebuild its cache; it delegates to an agent. beta: a session on Opus 5.5 at 25% of its 1M."""
    s = fake.session("/work/alpha", "s1")
    s.prompt(at(12, 1, 9))
    s.assistant(at(12, 1, 9), model="claude-haiku-4-5", read=60_000, cw1h=10_000)
    s.assistant(at(12, 1, 9, 5), model="claude-haiku-4-5", read=150_000, cw1h=20_000)
    s.assistant(at(12, 1, 11, 5), model="claude-haiku-4-5", read=0, cw1h=50_000)
    s.system("compact_boundary", at(12, 1, 12), compactMetadata={"trigger": "auto", "preTokens": 180_000})
    helper = s.subagent()
    helper.task_prompt(at(12, 1, 9, 1))
    helper.assistant(at(12, 1, 9, 1), read=40_000, cw5=10_000, cache_ttl="5m")
    session(fake, "/work/beta", "s2", at(12, 2, 9), 250_000)


def test_context_json_and_csv_carry_the_numbers_of_the_screen(fake_claude, run_context):
    two_projects(fake_claude)
    haiku = [cost("claude-haiku-4-5", cache_read=60_000, cache_write_1h=10_000),
             cost("claude-haiku-4-5", cache_read=150_000, cache_write_1h=20_000),
             cost("claude-haiku-4-5", cache_write_1h=50_000)]
    rebuilt = 50_000 * (2 - 0.10) / 1e6  # Haiku 4.5 writes for an hour at $2 a million and reads at $0.10
    main_thread = sum(haiku) + cost("claude-opus-5-5", cache_read=250_000)

    code, screen, err = run_context()
    doc = json.loads(run_context("--json")[1])

    assert (code, err) == (0, "")
    assert (doc["schema_version"], doc["label"], doc["empty"]) == (1, "last 30 days (Nov 3 – Dec 2)", False)
    assert doc["peak_bins"] == [{"bin": label, "sessions": int(label in ("20–30%", "80–90%"))} for label in BINS]
    assert (doc["sessions"], doc["peak_p90"]) == (2, pytest.approx(0.25 + 0.9 * (0.85 - 0.25)))
    assert (doc["turns"], doc["median_context"], doc["p90_context"]) == (5, 70_000, 218_000)  # the agent's turn too
    assert (doc["share_over_200k"], doc["share_over_400k"]) == (0.2, 0.0)
    assert doc["compactions"] == [{"day": "2026-12-01", "trigger": "auto", "pre_tokens": 180_000}]
    assert doc["base_context"] == [{"project": "beta", "median_tokens": 250_000},
                                   {"project": "alpha", "median_tokens": 70_000}]
    assert (doc["cache_hit_main"], doc["cache_hit_delegated"]) == (pytest.approx(460 / 540), pytest.approx(0.8))
    assert (doc["rebuilds"], doc["rebuild_cost"]) == (1, {"usd": pytest.approx(rebuilt), "partial": False})
    assert doc["rebuild_share"] == pytest.approx(rebuilt / main_thread)

    lines = [line.rstrip() for line in screen.splitlines()]
    assert lines[0] == "Context · last 30 days (Nov 3 – Dec 2) · cost = API-equivalent at list price"
    for shown in ("All threads   5 turns · median context 70.0K · p90 218K",
                  "Long turns    20% of them over 200K · 0% over 400K",
                  "Compactions   1 auto · 180K before",
                  "Cache hits    main thread 85% · agents 80%",
                  f"After breaks  1 rebuild · $0.10 · {rebuilt / main_thread:.0%} of main-thread cost",
                  "Peak context · 2 sessions · p90 79% of the window",
                  "Base context · median first request"):
        assert shown in lines, shown
    assert line_of(screen, " 80–90%").split()[-2:] == ["1", "!"]  # 80% of the window or more
    assert line_of(screen, " 20–30%").split()[-1] == "1"
    assert line_of(screen, "beta").split()[:2] == ["beta", "250K"]
    assert line_of(screen, "alpha").split()[:2] == ["alpha", "70.0K"]

    assert run_context("--csv")[1].splitlines() == ["project,median_tokens", "beta,250000", "alpha,70000"]


def test_bins_of_80_percent_or_more_are_marked_in_the_watch_colour(dataset):
    console = make_console(color="always", width=80, record=True, file=io.StringIO(), env={"COLORTERM": "truecolor"})
    console.print(render_context(build_context(dataset(two_projects)), LIGHT, width=80))
    lines = console.file.getvalue().splitlines()
    watch = "38;2;{};{};{}".format(*(int(STATUS["watch"][i:i + 2], 16) for i in (1, 3, 5)))

    marked = next(line for line in lines if "80–90%" in line)  # a session peaked at 85% of its window
    calm = next(line for line in lines if "20–30%" in line)

    assert watch in marked and "!" in marked
    assert watch not in calm and "!" not in calm


def test_context_screen_with_compactions_rebuilds_and_marked_bins(dataset, golden):
    view = build_context(dataset(two_projects))
    text = draw(view, 60)

    golden("context_marks_60", text)
    assert max(cell_len(line) for line in text.splitlines()) <= 60
    assert "         ! 80% of the window or more" in [line.rstrip() for line in text.splitlines()]  # under the bars
    assert "of the window or more" not in draw(view, 60, compact=True)  # --compact has no row to spare for it


def test_context_with_no_data_says_so(tmp_path, run_context, golden):
    code, screen, err = run_context()  # no Claude Code folder at all

    assert (code, err) == (0, "")
    assert screen.splitlines() == ["Context · last 30 days (Nov 3 – Dec 2)", "No Claude Code responses in this period.",
                                   "Try --period all."]
    golden("context_empty_80", screen)
    (tmp_path / "claude" / "projects").mkdir(parents=True)  # a folder without transcripts
    assert run_context() == (0, screen, "")
    FakeClaude(tmp_path / "claude").session("/work/alpha").api_error(NOW - timedelta(hours=1))  # <synthetic> only
    assert run_context() == (0, screen, "")
    assert run_context("--project", "alpha")[1].splitlines()[-1] == "Try --period all, or without --project."

    code, out, err = run_context("--json")
    doc = json.loads(out)
    assert (code, err, doc["empty"], doc["sessions"], doc["turns"], doc["rebuilds"]) == (0, "", True, 0, 0, 0)
    assert doc["peak_bins"] == [{"bin": label, "sessions": 0} for label in BINS]
    assert (doc["median_context"], doc["cache_hit_main"], doc["rebuild_share"]) == (None, None, None)
    assert (doc["compactions"], doc["base_context"]) == ([], [])
    assert run_context("--csv") == (0, "", "")  # no projects, no rows


def test_the_context_model_and_command_load_no_rich():
    code = ("import sys, ccstat.metrics.context, ccstat.commands.context; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The screen


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> dict[str, Any]:
    """The demo's last 30 days to Dec 2, 2026, in UTC: the context view, and the overview's context tile. The
    folders are the fixture's own, never the environment's."""
    root = tmp_path_factory.mktemp("context-demo")
    make_demo(root / "claude", today=NOW.date())
    store = Store.open(root / "archive.db")
    try:
        sync(store, root / "claude", workers=1)
        ds = Dataset.load(store, last("30d"), PRICES)
        view = build_context(ds)
        year = Dataset.load(store, last("90d"), PRICES, with_previous=False)
        tile = next(kpi for kpi in build_overview(ds, year).kpis if kpi.key == "context")
    finally:
        store.close()
    return {"view": view, "tile": tile}


def test_the_peak_fill_agrees_with_the_overview_context_tile(demo):
    view, tile = demo["view"], demo["tile"]

    assert view.peak_p90 == tile.numbers["peak_fill_p90"]
    assert view.sessions == sum(count for _, count in view.peak_bins) > 0


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="the overview's context tile still counts the main thread's turns alone (overview._context); "
                          "once it takes them from context.turn_context, drop this mark")
def test_the_turns_agree_with_the_overview_context_tile(demo):
    view, tile = demo["view"], demo["tile"]

    assert (view.turns, view.share_over_200k) == (tile.numbers["turns"], tile.numbers["turns_over_200k_share"])


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_context_screen_renders_at_60_80_100_120_columns(demo, golden, width):
    text = draw(demo["view"], width)

    golden(f"context_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width  # golden() ignores trailing spaces, so check the width
    assert len(lines) <= 40
    assert "API-equivalent at list price" in text


def test_context_screen_with_compact_fits_a_24_row_terminal(demo, golden):
    golden("context_compact_80", draw(demo["view"], 80, compact=True))
    for width in (60, 80, 100, 120):
        lines = draw(demo["view"], width, compact=True).splitlines()
        assert len(lines) <= 24, width
        assert max(cell_len(line) for line in lines) <= width, width
        assert lines[0].startswith("Context · ") and lines[0].endswith(" · cost = API-equivalent at list price")


def test_the_themes_change_the_colours_and_nothing_else(demo):
    def colored(theme) -> tuple[str, str]:
        console = make_console(color="always", width=100, record=True, file=io.StringIO(),
                               env={"COLORTERM": "truecolor"})
        console.print(render_context(demo["view"], theme, width=100))
        return console.file.getvalue(), console.export_text()

    (dark, dark_text), (light, light_text) = colored(DARK), colored(LIGHT)

    assert dark_text == light_text == draw(demo["view"], 100)
    assert "\x1b[" in dark and dark != light
