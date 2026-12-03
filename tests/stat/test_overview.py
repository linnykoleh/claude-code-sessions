"""The overview, `ccs stat`: the six tiles and their trends, the cost of each day, the year's heatmap with history.jsonl
before the transcripts, the top projects, the models and the spend by kind of token, fast mode, --json with the
screen's numbers, the layouts from 60 to 120 columns and in 24 rows, the empty state, --anonymize, --metric, and the
limits and verdict lines that Tasks 12 and 11 fill in through the stubs."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from demo.stat.make_demo import make_demo

from builders import FakeClaude
from ccs.stat import cli, commands
from ccs.stat.commands import overview as overview_command
from ccs.stat.context import AppContext
from ccs.stat.ingest.history import import_history
from ccs.stat.ingest.stats_cache import import_stats_cache
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money
from ccs.stat.metrics.checks import CheckResult, Verdict, run_checks, verdict
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.limits import LimitsSummary, limits_checks, limits_summary
from ccs.stat.metrics.overview import build_overview, overview_to_json
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.timeview import build_time
from ccs.stat.pricing import ModelPrice, PriceTable, Rates
from ccs.stat.render.console import make_console
from ccs.stat.render.fmt import fmt_pct, fmt_tokens, fmt_usd
from ccs.stat.render.screens.overview import render_overview
from ccs.stat.render.screens.time import render_time
from ccs.stat.render.theme import get_theme

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
PRICES = PriceTable.load()
DARK = get_theme("dark")
YEAR = parse_period(period=None, since="2025-12-03", until=None, now=NOW, tz=UTC, data_start=None)  # as ccs stat does
DEMO_PROJECTS = ("payments-api", "web-shop", "ml-pipeline", "infra", "mobile-app", "docs-site")
FACT_TABLES = ("messages", "prompts", "tool_calls", "edits", "events", "limit_snapshots", "history_entries",
               "stats_cache_days")
FLAGS = {"period": None, "since": None, "until": None, "project": None, "model": None, "json": False, "csv": False,
         "color": "never", "theme": "dark", "width": 120, "compact": False, "tz": "UTC", "anonymize": False,
         "refresh": False, "no_sync": False}  # the common flags as the command line gives them
LIMITS = LimitsSummary(five_hour_peak=92.0, five_hour_peak_day=date(2026, 11, 28), seven_day_peak=71.0, hits=9,
                       hits_five_hour=7, hits_seven_day=2, has_snapshots=True)
CHECKS = [
    CheckResult(id="A3", dimension="limits", title="max effort", status="fix", value_text="72% of usage",
                target_text="under 10%", advice="try /effort high; ultrathink for one turn", impact=0.72, link=None),
    CheckResult(id="C1", dimension="quality", title="tests after the last edit", status="watch", value_text="54%",
                target_text="70% or more", advice="put the test command in CLAUDE.md", impact=0.4, link=None),
    CheckResult(id="A1", dimension="spend", title="cache hit rate", status="good", value_text="97%",
                target_text="90% or more", advice="long sessions reuse the cache well", impact=0.9, link=None),
]
VERDICT = Verdict(dims={"limits": "fix", "quality": "watch", "autonomy": "good", "spend": "watch"}, top=CHECKS,
                  results=CHECKS)
# Opus 5.5 with a long-prompt tier as well as fast rates, neither a multiple of the list rates, so the spend by kind
# of token shows which of the three a response paid.
TIERED = PriceTable("2026-12-01", [ModelPrice(
    id="claude-opus-5-5", display="Opus 5.5", family="opus", context_window=1_000_000,
    rates=Rates(4, 20, 5, 8, 0.2), long_prompt=(200_000, Rates(8, 30, 10, 16, 0.4)), fast=Rates(8, 40, 10, 16, 0.2),
    fast_until=None, geo_multiplier=False)])


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def last(name: str):
    return parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)


def overview(store: Store, period: str = "30d", **options):
    """The overview of the last `period` days at noon UTC on Dec 2, 2026, with the year's heatmap."""
    ds = Dataset.load(store, last(period), PRICES)
    year = Dataset.load(store, YEAR, PRICES, with_previous=False)
    return build_overview(ds, year, **options)


def draw(ov, width: int, *, compact: bool = False) -> str:
    """What a pipe or a NO_COLOR terminal of `width` columns shows."""
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_overview(ov, DARK, width=width, compact=compact))
    return console.export_text()


def kpi(ov, key: str):
    return next(k for k in ov.kpis if k.key == key)


def line_of(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


PATCH = [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 3, "lines": [" a", "-b", "+c", "+d"]}]  # +2 -1


def edit(path: str) -> tuple[str, dict]:
    return "Edit", {"file_path": path, "old_string": "a\nb\n", "new_string": "a\nc\nd\n"}


def edited(path: str) -> dict:
    return {"filePath": path, "oldString": "a\nb\n", "newString": "a\nc\nd\n", "originalFile": None,
            "structuredPatch": PATCH, "userModified": False, "replaceAll": False}


def week(fake: FakeClaude, *, previous_day: int = 19) -> None:
    """A week of work, Nov 26 – Dec 2, and one session the week before, on Nov `previous_day`: $1.00 of Opus.

    s1, alpha, Nov 30: Opus, 100K output and 300K cache read, $2.06, one turn of 300K; an edit (+2 -1) and three
    commits, one of which failed. s2, beta, Dec 2: two prompts, Sonnet, 50K output, a 10K one-hour cache write and
    100K cache read, $0.55, one turn of 110K; an edit (+2 -1)."""
    s0 = fake.session("/work/alpha", "s0")
    s0.prompt(at(11, previous_day))
    s0.assistant(at(11, previous_day), output=50_000)
    s1 = fake.session("/work/alpha", "s1")
    s1.prompt(at(11, 30))
    ids = s1.assistant(at(11, 30), output=100_000, read=300_000,
                       tool_uses=[edit("/work/alpha/a.py"), ("Bash", {"command": "git commit -m one"}),
                                  ("Bash", {"command": "pytest -q && git commit -m two"}),
                                  ("Bash", {"command": "ruff check . && git commit -m three"})])
    s1.tool_result(at(11, 30, 10, 1), ids[0], tool_use_result=edited("/work/alpha/a.py"))
    s1.tool_result(at(11, 30, 10, 2), ids[1])
    s1.tool_result(at(11, 30, 10, 3), ids[2], is_error=True)  # a failed commit is no commit
    s1.tool_result(at(11, 30, 10, 4), ids[3])
    s2 = fake.session("/work/beta", "s2")
    s2.prompt(at(12, 2, 9))
    s2.prompt(at(12, 2, 9, 5))
    ids = s2.assistant(at(12, 2, 9, 6), model="claude-sonnet-5-5", output=50_000, cw1h=10_000, read=100_000,
                       tool_uses=[edit("/work/beta/b.py")])
    s2.tool_result(at(12, 2, 9, 7), ids[0], tool_use_result=edited("/work/beta/b.py"))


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
def demo_path(tmp_path_factory):
    """The archive of the demo data (120 days to Dec 2, 2026; transcripts from Oct 22, history.jsonl from Aug 5)."""
    root = make_demo(tmp_path_factory.mktemp("demo") / "claude", today=NOW.date())
    path = tmp_path_factory.mktemp("data") / "archive.db"
    store = Store.open(path)
    try:
        sync(store, root, workers=1)
        import_history(store, root)
        import_stats_cache(store, root, path.parent / "imports")
    finally:
        store.close()
    return path


@pytest.fixture(scope="module")
def demo(demo_path):
    store = Store.open(demo_path)
    yield store
    store.close()


@pytest.fixture
def ccstat(capsys):
    """ccs stat(**flags) → what `ccs stat` prints on the fake Claude Code folder at noon UTC on Dec 2, 2026. Flags not
    given take the defaults of the command line, but --tz UTC, --color never and --width 120."""
    contexts: list[AppContext] = []

    def run(**flags: object) -> str:
        args = argparse.Namespace(**{**FLAGS, **flags})
        ctx = AppContext.from_args(args, {**os.environ, "CCSTAT_NOW": NOW.isoformat()})
        contexts.append(ctx)
        assert overview_command.run(ctx, args) == 0
        return capsys.readouterr().out

    yield run
    for ctx in contexts:
        if ctx._store is not None:
            ctx._store.close()


# The numbers


def test_overview_kpis_sum_costs_sessions_and_tokens(archive):
    ov = overview(archive(week), "7d")
    cost, sessions, tokens, code, context, active = ov.kpis

    assert [(k.key, k.title) for k in ov.kpis] == [("cost", "Cost"), ("sessions", "Sessions"), ("tokens", "Tokens"),
                                                   ("code", "Code"), ("context", "Context"),
                                                   ("active_days", "Active days")]
    assert (cost.value, cost.numbers["usd"], cost.numbers["partial"]) == ("$2.61", pytest.approx(2.61), False)
    assert cost.spark == pytest.approx([0, 0, 0, 0, 2.06, 0, 0.55])  # Nov 26 – Dec 2
    assert ov.daily_cost == [(date(2026, 11, 26) + timedelta(days=n), pytest.approx(usd))
                             for n, usd in enumerate([0, 0, 0, 0, 2.06, 0, 0.55])]
    assert (sessions.value, sessions.numbers["sessions"], sessions.numbers["prompts"]) == ("2 · 3 prompts", 2, 3)
    assert sessions.spark == [0, 0, 0, 0, 1, 0, 1]
    assert (tokens.value, tokens.line2, tokens.numbers["total"]) == ("560K", "98% from cache", 560_000)
    assert tokens.numbers["cache_share"] == pytest.approx(400 / 410)  # reads ÷ (input + cache writes + reads)
    assert (code.value, code.line2, code.spark) == ("+4 -2 lines", "2 files · 2 commits", [])  # the failed one is out
    assert context.numbers["peak_fill_p90"] == pytest.approx(0.281)  # of the sessions' peaks, 30% and 11% of 1M
    assert (context.value, context.line2) == ("p90 peak 28% of window", "50% of turns over 200K")
    assert (active.value, active.spark) == ("2 of 7 · streak 1", [0, 0, 0, 0, 1, 0, 2])
    assert [(row.label, row.cost.usd) for row in ov.top_projects] == [("alpha", pytest.approx(2.06)),
                                                                     ("beta", pytest.approx(0.55))]
    assert [(m.model, m.family) for m in ov.models] == [("opus-5-5", "opus"), ("sonnet-5-5", "sonnet")]
    assert [m.share for m in ov.models] == pytest.approx([2.06 / 2.61, 0.55 / 2.61])
    assert ov.cost_per_active_day == Money(pytest.approx(2.61 / 2), False)  # prompts on Nov 30 and Dec 2
    assert [kind for kind, _ in ov.spend_mix] == ["output", "cache read", "cache write", "input"]
    assert [share for _, share in ov.spend_mix] == pytest.approx([2.5 / 2.61, 0.07 / 2.61, 0.04 / 2.61, 0])
    assert (ov.fast, ov.limits, ov.verdict) == (None, None, None)  # no fast mode; Tasks 12 and 11 fill the others


def test_overview_trend_is_na_without_previous_coverage(archive):
    covered = overview(archive(week), "7d")  # the transcripts begin on Nov 19, the first day of the week before
    late = overview(archive(lambda fake: week(fake, previous_day=20)), "7d")  # Nov 19 has no data

    assert (kpi(covered, "cost").delta, kpi(covered, "sessions").delta) == (pytest.approx(161), pytest.approx(100))
    assert kpi(covered, "cost").numbers["previous_usd"] == pytest.approx(1.0)
    assert (kpi(late, "cost").delta, kpi(late, "sessions").delta) == (None, None)
    assert (kpi(late, "cost").numbers["previous_usd"], kpi(late, "sessions").numbers["previous_sessions"]) == (None,
                                                                                                          None)
    assert all(k.delta is None for k in covered.kpis if k.key not in ("cost", "sessions"))  # tiles without a trend
    assert "▲ 161% vs prev" in line_of(draw(covered, 100), "│ $2.61")
    assert "▲ 100% vs prev" in draw(covered, 100)
    assert "n/a vs prev" in line_of(draw(late, 100), "│ $2.61")


def test_models_are_ranked_by_cost_with_the_rest_as_other_and_spend_follows_the_rates_paid(archive):
    def build(fake):
        s = fake.session("/work/alpha")
        s.prompt(at(12, 1))
        for n, (model, output) in enumerate([("claude-opus-5-5", 400_000), ("claude-fable-5-2", 100_000),
                                             ("claude-sonnet-5-5", 200_000), ("claude-haiku-5-5", 1_000_000),
                                             ("claude-future-9", 50_000)]):
            s.assistant(at(12, 1, 10, n), model=model, output=output)  # $8, $4, $2, $0.50, unknown
        s.assistant(at(12, 1, 11), model="claude-haiku-5-5", input=150_000, output=10_000)  # above Haiku's 100K

    ov = overview(archive(build), "7d")

    assert [(m.model, m.family) for m in ov.models] == [("opus-5-5", "opus"), ("fable-5-2", "fable"),
                                                        ("sonnet-5-5", "sonnet"), ("other", "other")]
    haiku = 0.5 + (150_000 * 0.5 + 10_000 * 2.5) / 1e6  # the long-prompt rates: $0.50 and $2.50 per million
    total = 8 + 4 + 2 + haiku
    assert [m.share for m in ov.models] == pytest.approx([8 / total, 4 / total, 2 / total, haiku / total])
    assert kpi(ov, "cost").value == f"${total:.2f}+"  # a model without a price makes the cost a lower bound
    assert dict(ov.spend_mix) == pytest.approx({"output": (total - 0.075) / total, "cache read": 0,
                                                "cache write": 0, "input": 0.075 / total})


def test_fast_mode_gets_its_own_line_when_it_was_used(archive):
    def build(fake):
        s = fake.session("/work/alpha")
        s.prompt(at(12, 1))
        s.assistant(at(12, 1), output=100_000, speed="fast")  # Opus fast: $40 per million output tokens
        s.assistant(at(12, 1, 11), output=100_000)  # $2.00

    ov = overview(archive(build), "7d")
    plain = overview(archive(week), "7d")

    assert ov.fast == Money(usd=pytest.approx(4.0), partial=False)
    assert "Fast mode   $4.00 of the cost" in draw(ov, 100)
    assert plain.fast is None and "Fast mode" not in draw(plain, 100)


def test_a_model_id_ending_in_fast_is_fast_mode_on_the_fast_line_and_in_the_spend_by_kind(archive):
    """Foundry names fast mode with a '-fast' suffix on the model id and may report no speed. The cost charges such a
    response the fast rates, ahead of the long-prompt ones, and the overview counts it the same way."""
    def build(fake):
        s = fake.session("/work/alpha")
        s.prompt(at(12, 1))
        s.assistant(at(12, 1), model="claude-opus-5-5-fast", output=100_000, read=1_000_000, speed=None)  # $4.20
        s.assistant(at(12, 1, 11), output=100_000)  # the list rates: $2.00

    store = archive(build)
    ov = build_overview(Dataset.load(store, last("7d"), TIERED), Dataset.load(store, YEAR, TIERED, with_previous=False))

    assert kpi(ov, "cost").numbers["usd"] == pytest.approx(6.2)  # $4.00 of output and $0.20 of reads at fast rates
    assert dict(ov.spend_mix) == pytest.approx({"output": 6.0 / 6.2, "cache read": 0.2 / 6.2, "cache write": 0,
                                                "input": 0})
    assert ov.fast == Money(usd=pytest.approx(4.2), partial=False)
    assert overview_to_json(ov)["fast"] == {"usd": pytest.approx(4.2), "partial": False}
    assert "Fast mode   $4.20 of the cost" in draw(ov, 100)


def test_heatmap_uses_history_days_before_transcripts(archive):
    def build(fake):
        for when in (at(11, 10, 9), at(11, 10, 15), at(11, 12, 9)):  # only history.jsonl remembers these days
            fake.history(when, "fix the test", "/work/alpha")
        s = fake.session("/work/alpha", "s1")  # the transcripts begin on Nov 20
        s.prompt(at(11, 20))
        fake.history(at(11, 20), "fix the test", "/work/alpha", "s1")  # in both: counted once
        s.assistant(at(11, 20), output=1_000)

    store = archive(build)
    ov = overview(store)
    by_cost = overview(store, metric="cost")

    assert (ov.heatmap_metric, ov.heatmap_start, ov.heatmap_end) == ("prompts", date(2025, 12, 3), date(2026, 12, 2))
    assert len(ov.heatmap) == 365
    assert ov.heatmap[date(2026, 11, 9)] is None  # before every source: no data, drawn blank
    assert [ov.heatmap[date(2026, 11, day)] for day in (10, 11, 12, 19, 20, 21)] == [2, 0, 1, 0, 1, 0]
    assert by_cost.heatmap_metric == "cost"
    assert by_cost.heatmap[date(2026, 11, 12)] is None  # dollars only where the transcripts are
    assert by_cost.heatmap[date(2026, 11, 20)] == pytest.approx(0.02)
    assert line_of(draw(ov, 120), "Activity") == "Activity · prompts per day · Dec 3, 2025 – Dec 2, 2026"
    assert line_of(draw(by_cost, 120), "Activity").startswith("Activity · cost per day · ")
    assert kpi(ov, "active_days").value == "3 of 23 · streak 0"  # history covers the period from Nov 10


def test_a_period_without_transcripts_shows_no_data_rather_than_zero(archive):
    def build(fake):
        for day in (20, 25, 30):  # only history.jsonl: the transcripts are gone
            fake.history(at(11, day), "fix the test", "/work/alpha")

    ov = overview(archive(build))
    text = draw(ov, 100)

    assert not ov.empty
    assert [(k.value, k.line2) for k in ov.kpis[:5]] == [("—", "")] * 5
    assert kpi(ov, "cost").numbers == {"usd": None, "partial": None, "previous_usd": None}
    assert kpi(ov, "active_days").value == "3 of 13 · streak 0"  # history covers Nov 20 – Dec 2
    assert "$0" not in text and "vs prev" not in text and "n/a" not in text
    assert line_of(text, "Cost per day") == "Cost per day · no data"
    assert line_of(text, "Top projects") == "Top projects · no activity in this period"


def test_active_days_streak_reaches_back_before_the_period(archive):
    def build(fake):
        s = fake.session("/work/alpha")
        for n in range(10):  # every day from Nov 23 to Dec 2
            s.prompt(at(11, 23) + timedelta(days=n))
            s.assistant(at(11, 23) + timedelta(days=n), output=10)

    assert kpi(overview(archive(build), "7d"), "active_days").value == "7 of 7 · streak 10"


# --json


def test_overview_json_matches_screen_numbers(fake_claude, ccstat):
    week(fake_claude)

    screen = ccstat(period="7d")
    document = json.loads(ccstat(period="7d", json=True))

    assert (document["schema_version"], document["empty"]) == (1, False)
    assert document["title"] == screen.splitlines()[0] == ("ccs stat · last 7 days (Nov 26 – Dec 2) · all projects · "
                                                           "cost = API-equivalent at list price")
    kpis = {k["key"]: k["numbers"] for k in document["kpis"]}
    tiles = line_of(screen, "│ $2.61")  # the first line of the first row of tiles
    assert re.search(rf"{re.escape(fmt_usd(kpis['cost']['usd']))} +▲ 161% vs prev", tiles)
    sessions = kpis["sessions"]
    assert re.search(rf"{sessions['sessions']} · {sessions['prompts']} prompts +▲ 100% vs prev", tiles)
    tokens = kpis["tokens"]
    assert re.search(rf"{fmt_tokens(tokens['total'])} +{fmt_pct(tokens['cache_share'])} from cache", tiles)
    code = kpis["code"]
    assert f"+{code['lines_added']} -{code['lines_removed']} lines" in screen
    assert f"{code['files']} files · {code['commits']} commits" in screen
    context = kpis["context"]
    assert f"p90 peak {fmt_pct(context['peak_fill_p90'])} of window" in screen
    assert f"{fmt_pct(context['turns_over_200k_share'])} of turns over 200K" in screen
    active = kpis["active_days"]
    assert f"{active['active']} of {active['days']} · streak {active['streak']}" in screen
    peak = max(document["daily_cost"], key=lambda day: day["usd"])
    assert (peak["day"], fmt_usd(peak["usd"])) == ("2026-11-30", "$2.06")
    per_day = document["cost_per_active_day"]
    assert per_day == {"usd": pytest.approx(2.61 / 2), "partial": False}
    assert line_of(screen, "Cost per day") == (f"Cost per day · {fmt_usd(per_day['usd'])} per active day · "
                                               "peak $2.06 on Nov 30")
    for row in document["top_projects"]:
        cells = line_of(screen, row["label"]).split()
        assert cells[:2] == [row["label"], fmt_usd(row["cost"]["usd"])] and str(row["sessions"]) in cells
    models = line_of(screen, "Models")
    assert all(f"{model['model']} " in models and f" {fmt_pct(model['share'])}" in models
               for model in document["models"])
    assert [(model["model"], model["family"]) for model in document["models"]] == [("opus-5-5", "opus"),
                                                                                  ("sonnet-5-5", "sonnet")]
    spend = line_of(screen, "Spend by")
    assert all(f" {fmt_pct(part['share'])}" in spend for part in document["spend_mix"] if part["share"] >= 0.005)
    assert "input" not in spend  # no input tokens were paid for: a part of nothing is left out
    assert document["heatmap"]["metric"] == "prompts" and document["heatmap"]["days"]["2026-12-02"] == 2
    assert (document["fast"], document["limits"], document["verdict"]) == (None, None, None)


def test_metric_flag_picks_what_the_heatmap_counts(fake_claude, ccstat):
    week(fake_claude)
    parser = cli.build_parser([overview_command])

    for argv in (["--metric", "cost"], ["overview", "--metric", "cost"], ["--metric", "cost", "overview"]):
        assert parser.parse_args(argv).metric == "cost"
    with pytest.raises(SystemExit):
        parser.parse_args(["--metric", "words"])
    assert json.loads(ccstat(json=True))["heatmap"]["metric"] == "prompts"  # without the flag
    heatmap = json.loads(ccstat(json=True, metric="cost"))["heatmap"]
    assert heatmap["metric"] == "cost" and heatmap["days"]["2026-11-30"] == pytest.approx(2.06)
    assert heatmap["days"]["2026-11-18"] is None


def test_ccstat_without_a_command_runs_the_overview(fake_claude, monkeypatch, capsys):
    week(fake_claude)
    monkeypatch.setattr(commands, "discover", lambda: [overview_command])  # only this command, as test_cli does
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    assert cli.main(["--json", "--tz", "UTC", "--period", "7d"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["heatmap"]["metric"] == "prompts"  # --metric has no default of its own
    assert [k["value"] for k in document["kpis"] if k["key"] == "cost"] == ["$2.61"]
    assert cli.main(["overview", "--period", "7d", "--compact", "--width", "80", "--color", "never",
                     "--tz", "UTC"]) == 0
    assert line_of(capsys.readouterr().out, "Cost ").startswith("Cost        $2.61")


def test_csv_is_refused_with_a_pointer_to_the_tables(ccstat):
    with pytest.raises(ValueError, match="^the overview has no table to print as CSV: use --json, or --csv with "
                                         "ccs stat projects$"):
        ccstat(csv=True)


# The screen


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_overview_renders_at_60_80_100_120_columns(demo, golden, width):
    ov = overview(demo)
    text = draw(ov, width)
    full = draw(replace(ov, fast=Money(usd=1.5, partial=False), limits=LIMITS, verdict=VERDICT), width)

    golden(f"overview_{width}", text)
    budget = 46 if width >= 92 else 52  # with a blank line between the parts
    for shown in (text, full):  # the demo, and with every optional line: fast mode, two lines of limits, a verdict
        lines = shown.splitlines()
        assert max(len(line) for line in lines) <= width  # golden() ignores trailing spaces, so check the width
        assert len(lines) <= budget, (width, len(lines))
        assert "API-equivalent at list price" in shown
    assert [line[:12].strip() for line in full.splitlines() if line.startswith(("Fast", "Limits", "Verdict"))] == [
        "Fast mode", "Limits", "Verdict"]
    rows = text.splitlines()[text.splitlines().index(line_of(text, "Verdict")) + 1:]
    shown = ov.verdict.top[:len(rows)]
    assert rows and all(f"{r.title}: {r.value_text}" in row for r, row in zip(shown, rows, strict=True))  # whole


def test_the_calendar_legend_prints_each_metric_as_ccstat_time_does(demo):
    ds = Dataset.load(demo, last("30d"), PRICES)
    year = Dataset.load(demo, YEAR, PRICES, with_previous=False)  # the days of `ccs stat time`'s last 12 months

    def legend(text: str) -> str:
        return next(line for line in text.splitlines() if "≤" in line)

    for metric in ("prompts", "sessions", "cost", "tokens", "hours", "lines"):
        console = make_console(color="never", width=120, record=True, file=io.StringIO(), env={})
        console.print(render_time(build_time(year, metric=metric), DARK, width=120))
        assert legend(draw(build_overview(ds, year, metric=metric), 120)) == legend(console.export_text()), metric


def test_the_themes_change_the_colours_and_nothing_else(demo):
    ov = overview(demo)

    def colored(name: str) -> tuple[str, str]:
        console = make_console(color="always", width=100, record=True, file=io.StringIO(),
                               env={"COLORTERM": "truecolor"})
        console.print(render_overview(ov, get_theme(name), width=100))
        return console.file.getvalue(), console.export_text()

    (dark, dark_text), (light, light_text) = colored("dark"), colored("light")
    assert dark_text == light_text
    # The plain screen is the same but for the heat cells, which without colour draw their levels by density.
    changed = {(a, b) for row, plain_row in zip(dark_text.splitlines(), draw(ov, 100).splitlines(), strict=True)
               for a, b in zip(row, plain_row, strict=True) if a != b}
    assert {a for a, _ in changed} == {"■"} and {b for _, b in changed} <= set("░▒▓█")
    assert "\x1b[" in dark and dark != light
    assert "38;2;132;185;243" in light  # #84b9f3, the light calendar's lowest level
    assert "38;2;27;100;190" in dark  # #1b64be, the dark calendar's lowest level


def test_the_cost_per_active_day_heads_the_daily_chart_with_its_partial_flag(archive):
    def build(fake):
        s = fake.session("/work/alpha")
        for day in (1, 2):
            s.prompt(at(12, day))
            s.assistant(at(12, day), output=100_000)  # $2.00 on each of two days
        s.assistant(at(12, 2, 11), model="claude-future-9", output=1_000)  # no price: the cost is a lower bound

    ov = overview(archive(build), "7d")

    assert ov.cost_per_active_day == Money(pytest.approx(2.0), True)
    assert overview_to_json(ov)["cost_per_active_day"] == {"usd": pytest.approx(2.0), "partial": True}
    assert line_of(draw(ov, 100), "Cost per day") == "Cost per day · $2.00+ per active day · peak $2.00 on Dec 1"
    # Where the line is short, the amount stays and the peak goes: the chart marks a peak above its scale itself.
    assert line_of(draw(ov, 40), "Cost per day") == "Cost per day · $2.00+ per active day"


def test_the_calendar_label_names_the_weeks_it_draws(demo):
    ov = overview(demo)  # the year from Dec 3, 2025: 53 weeks from Monday, Dec 1, 2025

    assert line_of(draw(ov, 120), "Activity") == "Activity · prompts per day · Dec 3, 2025 – Dec 2, 2026"
    assert line_of(draw(ov, 80), "Activity") == "Activity · prompts per day · Mar 16 – Dec 2, 2026"  # 38 weeks
    assert line_of(draw(ov, 60), "Activity") == "Activity · prompts per day · May 25 – Dec 2, 2026"  # 28 weeks
    by_lines = draw(build_overview(Dataset.load(demo, last("30d"), PRICES),
                                   Dataset.load(demo, YEAR, PRICES, with_previous=False), metric="lines"), 60)
    assert line_of(by_lines, "Activity") == "Activity · lines changed per day · May 25 – Dec 2, 2026"  # not cut


def test_the_cost_peak_is_the_highest_of_the_days_the_chart_draws(archive):
    def build(fake):
        s = fake.session("/work/alpha")
        for when, output in ((at(8, 6), 1_500_000), (at(9, 10), 1_000_000), (at(11, 20), 100_000),
                             (at(12, 1), 50_000)):  # $30, $20, $2 and $1
            s.prompt(when)
            s.assistant(when, output=output)

    store = archive(build)
    quarter = overview(store, "90d")  # Sep 4 – Dec 2: 90 columns after an axis of 5

    assert line_of(draw(quarter, 120), "Cost per day").endswith(" · peak $20.00 on Sep 10")  # every day is drawn
    assert line_of(draw(quarter, 60), "Cost per day").endswith(" · peak $2.00 on Nov 20")  # the newest 55 are
    # A terminal wider than 120 columns gets the layout of 120: the chart too, so its newest 115 days from Aug 10.
    wide = draw(overview(store, "120d"), 200)
    assert line_of(wide, "Cost per day").endswith(" · peak $20.00 on Sep 10")
    assert max(len(line) for line in wide.splitlines()) <= 120


def test_model_colours_follow_the_family_in_the_price_table(archive):
    """A model's bar takes its family's colour from the price table, not from the first word of its id."""
    nova = ModelPrice(id="claude-nova-1", display="Nova 1", family="sonnet", context_window=1_000_000,
                      rates=Rates(4, 20, 5, 8, 0.2), long_prompt=None, fast=None, fast_until=None, geo_multiplier=False)
    table = PriceTable("2026-12-01", [*TIERED.models(), nova])

    def build(fake):
        s = fake.session("/work/alpha")
        s.prompt(at(12, 1))
        s.assistant(at(12, 1), output=300_000)  # Opus: $6.00
        s.assistant(at(12, 1, 11), model="claude-nova-1", output=100_000)  # of the sonnet family: $2.00

    store = archive(build)
    ov = build_overview(Dataset.load(store, last("7d"), table), Dataset.load(store, YEAR, table, with_previous=False))
    console = make_console(color="always", width=120, record=True, file=io.StringIO(), env={"COLORTERM": "truecolor"})
    console.print(render_overview(ov, DARK, width=120))
    models = next(line for line in console.file.getvalue().splitlines() if "Models" in line)

    assert [(m.model, m.family) for m in ov.models] == [("opus-5-5", "opus"), ("nova-1", "sonnet")]
    sonnet = DARK.family["sonnet"].lstrip("#")  # 'nova' is no family: by its id it would take the grey of 'other'
    rgb = ";".join(str(int(sonnet[i:i + 2], 16)) for i in (0, 2, 4))
    assert re.search(rf"nova-1 .*?\x1b\[38;2;{rgb}m█", models), models


def test_top_projects_show_the_lines_added_and_removed_in_two_columns(demo):
    text = draw(overview(demo), 120)
    header, row = line_of(text, "Top 5 projects"), line_of(text, "payments-api")

    assert "  +Lines  −Lines  " in header  # − is the minus sign, U+2212
    for title, cell in (("+Lines", "+523"), ("−Lines", "−55")):  # right-aligned, so the digits line up
        assert row.index(cell) + len(cell) == header.index(title) + len(title)


def test_overview_compact_fits_24_rows(demo, golden):
    ov = overview(demo)
    full = replace(ov, fast=Money(usd=1.5, partial=False), limits=LIMITS, verdict=VERDICT)  # every optional line

    golden("overview_compact_80", draw(ov, 80, compact=True))
    for width in (60, 80, 100, 120):
        for shown in (ov, full):
            lines = draw(shown, width, compact=True).splitlines()
            assert len(lines) <= 24, (width, len(lines))
            assert max(len(line) for line in lines) <= width
            assert lines[0].startswith("ccs stat · last 30 days (Nov 3 – Dec 2)")
            titles = [line[:12].strip() for line in lines]  # the tiles shrink to one line each
            first = titles.index("Cost")
            assert titles[first:first + 6] == ["Cost", "Sessions", "Tokens", "Code", "Context", "Active days"]
    assert "Activity" not in draw(full, 120, compact=True)  # the heatmap needs 10 rows


def test_limits_and_verdict_show_once_their_tasks_provide_them(archive):
    store = archive(week)
    ds = Dataset.load(store, last("7d"), PRICES)
    ov = overview(store, "7d")

    assert verdict(ds) is None and {r.status for r in run_checks(ds)} == {"na"}  # two sessions: too few to judge
    assert (limits_summary(ds), [(r.id, r.status) for r in limits_checks(ds)]) == (None, [("L2", "na")])
    assert not any(line.startswith(("Limits", "Verdict")) for line in draw(ov, 100).splitlines())
    text = draw(replace(ov, limits=LIMITS, verdict=VERDICT), 100)
    limits = line_of(text, "Limits")
    assert limits.startswith("Limits      5h peak 92% (Nov 28) · weekly peak 71% · 9 limit hits in 7 days")
    assert limits.endswith("see ccs stat limits")
    # The badges alone: an amount beside spend's would read as the reason for its mark. It heads the cost chart.
    assert line_of(text, "Verdict") == "Verdict     limits ✗ · quality ▲ · autonomy ✓ · spend ▲"
    per_day = fmt_usd(ov.cost_per_active_day.usd)
    assert line_of(text, "Cost per day") == f"Cost per day · {per_day} per active day · peak $2.06 on Nov 30"
    rows = text.splitlines()[text.splitlines().index(line_of(text, "Verdict")) + 1:]
    assert [row.split()[:3] for row in rows] == [["✗", "FIX", "limits"], ["▲", "WATCH", "quality"],
                                                 ["✓", "GOOD", "spend"]]
    assert "max effort: 72% of usage" in rows[0]
    assert rows[0].rstrip().endswith("try /effort high; ultrathink for one turn")
    no_window = replace(LIMITS, five_hour_peak=None, five_hour_peak_day=None, seven_day_peak=None,
                        has_snapshots=False)
    assert line_of(draw(replace(ov, limits=no_window), 100), "Limits").startswith("Limits      9 limit hits in 7 days")
    quiet = replace(no_window, hits=0, hits_five_hour=0, hits_seven_day=0)
    assert "Limits" not in draw(replace(ov, limits=quiet), 100)  # neither snapshots nor refusals: nothing to say


def test_no_advice_leaves_out_the_verdict(fake_claude, ccstat):
    for day in range(20, 30):  # ten sessions, enough for the checks to judge
        s = fake_claude.session("/work/alpha", f"v{day}")
        s.prompt(at(11, day))
        s.assistant(at(11, day), output=1_000)
    parser = cli.build_parser([overview_command])

    for argv in (["--no-advice"], ["overview", "--no-advice"], ["--no-advice", "overview"]):
        assert parser.parse_args(argv).no_advice is True
    assert "no_advice" not in vars(parser.parse_args(["overview"]))  # the command reads it as False
    screen = ccstat().splitlines()
    block = screen.index(line_of("\n".join(screen), "Verdict"))
    assert [row.split()[:2] for row in screen[block + 1:]] == [["✓", "GOOD"]] * 3  # nothing fails: strengths
    assert screen[block - 1] == ""  # a blank line before the verdict, which goes with it
    assert ccstat(no_advice=True).splitlines() == screen[:block - 1]  # the verdict and its results, and nothing else
    assert "per active day" in line_of("\n".join(screen[:block]), "Cost per day")  # a fact of the cost, kept
    assert json.loads(ccstat(json=True, no_advice=True))["verdict"] is None


def test_overview_with_no_data_says_so(ccstat, tmp_path):
    folder = tmp_path / "claude"  # CLAUDE_CONFIG_DIR, as conftest sets it

    def says_so(out: str) -> None:
        text = " ".join(out.split())
        assert f"No Claude Code data found in {folder}." in text
        assert "CLAUDE_CONFIG_DIR" in text and "Traceback" not in text

    says_so(ccstat(width=200))  # no folder at all
    fake = FakeClaude(folder)
    says_so(ccstat(width=200))  # an empty projects/
    fake.session("/work/alpha").api_error(at(12, 1))  # only Claude Code's own <synthetic> line
    says_so(ccstat(width=200))
    document = json.loads(ccstat(json=True))
    assert (document["empty"], document["kpis"], document["top_projects"], document["daily_cost"]) == (True, [], [],
                                                                                                       [])


def test_anonymize_hides_project_names(demo):
    named = overview(demo)
    hidden = overview(demo, anonymize=True)

    assert "payments-api" in draw(named, 120)
    text = draw(hidden, 120) + json.dumps(overview_to_json(hidden))
    assert not [name for name in (*DEMO_PROJECTS, "/Users/demo") if name in text]
    assert [row.label for row in hidden.top_projects] == ["project-a", "project-b", "project-c", "project-d",
                                                          "project-e"]
    assert [row.cost for row in hidden.top_projects] == [row.cost for row in named.top_projects]  # same rank


def test_the_year_heatmap_reads_only_prompts_and_history_for_its_default_metric(demo, demo_path):
    year_store = Store.open(demo_path)  # a connection of its own, to see what the year's Dataset reads
    try:
        statements: list[str] = []
        year_store.conn.set_trace_callback(statements.append)
        ds = Dataset.load(demo, last("30d"), PRICES)
        year = Dataset.load(year_store, YEAR, PRICES, with_previous=False)
        statements.clear()  # loading reads the sessions and the project labels

        build_overview(ds, year)

        read = {table for sql in statements for table in FACT_TABLES if re.search(rf"\bFROM {table} WHERE", sql)}
        assert read == {"prompts", "history_entries"}
    finally:
        year_store.close()


def test_the_overview_model_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.overview, ccs.stat.commands.overview; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
