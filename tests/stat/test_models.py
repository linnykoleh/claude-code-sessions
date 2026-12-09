"""Model rows for `ccs stat models`: each model's family, cost and share of the cost, tokens, and how its cost splits by
effort and by kind of agent; a model without a price, whose cost is a lower bound and whose shares are unknown; the
row of all models; `ccs stat models` with --json and --csv; and the screen at 60 to 120 columns, its compact form and
its empty state."""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
from datetime import UTC, date, datetime

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from ccs.stat.cli import main
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money, TokenTotals, token_totals
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.models import ALL_MODELS, ModelRow, build_models, models_total
from ccs.stat.metrics.period import parse_period
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.screens.models import render_models
from ccs.stat.render.theme import DARK

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
NOW_ENV = "2026-12-02T12:00:00+00:00"
PRICES = PriceTable.load()
ZERO = TokenTotals(input=0, output=0, cw5=0, cw1h=0, read=0, thinking=0)


def at(day: int, hour: int = 10) -> datetime:
    return datetime(2026, 12, day, hour, 0, tzinfo=UTC)


@pytest.fixture
def store(fake_claude, tmp_path):
    """Two sessions on Dec 1 and 2, $6.00 in all and a model without a price:

    opus     $4.50   main: max $2.00, high $1.00, no effort $0.50; a subagent: high $1.00
    sonnet   $1.00   a workflow: medium
    haiku    $0.50   a subagent: no effort
    future   no price, effort high
    """
    a = fake_claude.session("/work/alpha", "a")
    a.prompt(at(1))
    a.assistant(at(1), output=100_000, effort="max")
    a.assistant(at(1, 11), output=50_000, effort="high")
    helper = a.subagent()
    helper.task_prompt(at(1, 12))
    helper.assistant(at(1, 12), output=50_000, effort="high")
    helper.assistant(at(1, 13), model="claude-haiku-5-5", output=1_000_000, effort=None)
    flow = a.workflow("wf_1")
    flow.task_prompt(at(1, 14))
    flow.assistant(at(1, 14), model="claude-sonnet-5-5", output=100_000, effort="medium")
    a.assistant(at(2), output=25_000, effort=None)
    b = fake_claude.session("/work/beta", "b")
    b.prompt(at(2, 11))
    b.assistant(at(2, 11), model="claude-future-9", output=1000, effort="high")
    archive = Store.open(tmp_path / "archive.db")
    sync(archive, fake_claude.root)
    yield archive
    archive.close()


def load(store: Store, name: str = "7d", **filters: str) -> Dataset:
    period = parse_period(period=name, since=None, until=None, now=NOW, tz=UTC, data_start=None)
    return Dataset.load(store, period, PRICES, with_previous=False, **filters)


# The rows


def test_model_rows_split_each_models_cost_by_effort_and_kind_of_agent(store):
    ds = load(store)

    rows = build_models(ds)

    assert [(row.model, row.family) for row in rows] == [
        ("claude-opus-5-5", "opus"), ("claude-sonnet-5-5", "sonnet"), ("claude-haiku-5-5", "haiku"),
        ("claude-future-9", "other")]  # costliest first
    opus, sonnet, haiku, _ = rows
    assert [row.cost.usd for row in rows] == pytest.approx([4.5, 1.0, 0.5, 0.0])
    assert [row.share for row in rows[:3]] == pytest.approx([0.75, 1 / 6, 1 / 12])
    assert opus.tokens == token_totals(m for m in ds.msgs if m.model == "claude-opus-5-5")
    assert opus.tokens.output == 225_000
    # Effort from the highest level down, a response without one last; agents in a fixed order. Only what was used.
    assert list(opus.by_effort) == ["max", "high", "unknown"]
    assert list(opus.by_effort.values()) == pytest.approx([2 / 4.5, 2 / 4.5, 0.5 / 4.5])
    assert opus.by_agent_kind == pytest.approx({"main": 3.5 / 4.5, "subagent": 1 / 4.5})
    assert (sonnet.by_effort, sonnet.by_agent_kind) == ({"medium": 1.0}, {"workflow": 1.0})
    assert (haiku.by_effort, haiku.by_agent_kind) == ({"unknown": 1.0}, {"subagent": 1.0})


def test_a_model_without_a_price_has_no_share_and_no_splits(store):
    future = build_models(load(store))[-1]

    assert future == ModelRow(model="claude-future-9", family="other", cost=Money(0.0, True), share=None,
                              tokens=TokenTotals(input=0, output=1000, cw5=0, cw1h=0, read=0, thinking=0),
                              by_effort={}, by_agent_kind={})


def test_the_row_of_all_models_splits_the_whole_cost(store):
    ds = load(store)

    total = models_total(ds)

    assert (total.model, total.family, total.cost.partial, total.share) == (ALL_MODELS, ALL_MODELS, True, 1.0)
    assert total.cost.usd == pytest.approx(6.0)
    assert total.tokens == token_totals(ds.msgs)
    assert list(total.by_effort) == ["max", "high", "medium", "unknown"]
    assert list(total.by_effort.values()) == pytest.approx([2 / 6, 2 / 6, 1 / 6, 1 / 6])
    assert list(total.by_agent_kind) == ["main", "subagent", "workflow"]
    assert list(total.by_agent_kind.values()) == pytest.approx([3.5 / 6, 1.5 / 6, 1 / 6])


def test_no_rows_without_responses(store):
    period = parse_period(period=None, since="2026-11-01", until="2026-11-20", now=NOW, tz=UTC, data_start=None)
    ds = Dataset.load(store, period, PRICES, with_previous=False)

    assert build_models(ds) == []
    assert models_total(ds) == ModelRow(model=ALL_MODELS, family=ALL_MODELS, cost=Money(0.0, False), share=None,
                                        tokens=ZERO, by_effort={}, by_agent_kind={})


def test_the_model_filter_keeps_its_models(store):
    rows = build_models(load(store, model="opus"))

    assert [(row.model, row.share) for row in rows] == [("claude-opus-5-5", 1.0)]


# The command


def run_cli(capsys, monkeypatch, *argv: str) -> tuple[int, str, str]:
    monkeypatch.setenv("CCSTAT_NOW", NOW_ENV)
    code = main(["--tz", "UTC", "--color", "never", "--width", "100", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_models_json_csv_and_screen_carry_the_same_numbers(store, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "models", "--json")
    doc = json.loads(out)

    assert (code, err) == (0, "")
    assert doc["period"] == {"label": "last 30 days (Nov 3 – Dec 2)", "since": "2026-11-03", "until": "2026-12-02"}
    assert [model["model"] for model in doc["models"]] == ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5",
                                                           "claude-future-9"]
    opus = doc["models"][0]
    assert (opus["family"], opus["share"], opus["cost"]["partial"]) == ("opus", 0.75, False)
    assert opus["by_effort"] == pytest.approx({"max": 2 / 4.5, "high": 2 / 4.5, "unknown": 0.5 / 4.5})
    assert opus["tokens"]["output"] == 225_000
    assert (doc["models"][-1]["share"], doc["models"][-1]["by_effort"]) == (None, {})
    assert (doc["total"]["model"], doc["total"]["cost"]["partial"]) == (ALL_MODELS, True)

    code, out, err = run_cli(capsys, monkeypatch, "models", "--csv")
    rows = list(csv.DictReader(io.StringIO(out)))
    assert (code, err, [row["model"] for row in rows]) == (0, "", [m["model"] for m in doc["models"]])
    assert (rows[0]["cost_usd"], rows[0]["by_agent_kind_main"], rows[0]["by_effort_max"]) == (
        "4.5", str(3.5 / 4.5), str(2 / 4.5))
    assert (rows[-1]["share"], rows[-1]["cost_partial"]) == ("", "true")  # no share for a model without a price

    code, out, err = run_cli(capsys, monkeypatch, "models")
    lines = out.splitlines()
    assert (code, err, lines[0]) == (0, "", "Models · last 30 days (Nov 3 – Dec 2)")
    assert line_of(lines, "opus-5-5").split() == ["opus-5-5", "$4.50", "75%", "██████", "225K", "78%", "22%", "0%"]
    assert line_of(lines, "future-9").split() == ["future-9", "$0.00+", "n/a", "1.0K", "n/a", "n/a", "n/a"]
    assert line_of(lines, "all models").split() == ["all", "models", "$6.00+", "1.3M", "58%", "25%", "17%"]
    effort = lines.index("Effort")
    assert lines[effort + 1].split() == ["Model", "max", "high", "medium", "unknown"]
    assert lines[effort + 3].split() == ["opus-5-5", "44%", "44%", "0%", "11%"]
    assert lines[-2].split() == ["all", "models", "33%", "33%", "17%", "17%"]
    assert lines[-1] == "API-equivalent at list price · agents and effort: shares of each model's cost"


def line_of(lines: list[str], name: str) -> str:
    return next(line for line in lines if line.startswith(name))


def test_models_with_no_data_say_so(capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "models")  # no Claude Code folder at all

    assert (code, err) == (0, "")
    assert out.splitlines() == ["Models · last 30 days (Nov 3 – Dec 2)", "No models used in this period.",
                                "Try --period all."]
    code, out, err = run_cli(capsys, monkeypatch, "models", "--json")
    doc = json.loads(out)
    assert (code, err, doc["models"], doc["total"]["share"]) == (0, "", [], None)


def test_the_models_module_and_command_load_no_rich():
    code = ("import sys, ccs.stat.metrics.models, ccs.stat.commands.models; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The screen


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> tuple[list[ModelRow], ModelRow]:
    """The models of the demo's last 30 days through Dec 2, 2026, and the row of all of them."""
    root = tmp_path_factory.mktemp("demo")
    make_demo(root / "claude", today=date(2026, 12, 2))
    archive = Store.open(root / "archive.db")
    try:
        sync(archive, root / "claude")
        ds = load(archive, "30d")
        return build_models(ds), models_total(ds)
    finally:
        archive.close()


def screen(rows: list[ModelRow], total: ModelRow, width: int, **options) -> str:
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_models(rows, total, DARK, width=width, **options))
    return console.export_text()


TITLE = "Models · last 30 days (Nov 3 – Dec 2)"


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_models_screen_renders_at_60_80_100_120_columns(demo, golden, width):
    rows, total = demo
    text = screen(rows, total, width, title=TITLE)

    golden(f"models_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width
    # The title; the models, their header and rule and all models; a blank line; the effort table under its own
    # title; the caption.
    assert len(lines) == 1 + (len(rows) + 3) + 1 + 1 + (len(rows) + 3) + 1
    for header in ("Model", "Cost", "Share", "Main", "Subagents", "Workflows"):
        assert header in lines[1], (width, header)
    assert "…" not in text


def test_models_screen_drops_the_bar_then_the_tokens_on_narrow_screens(demo):
    rows, total = demo
    headers = {width: screen(rows, total, width).splitlines()[0].split() for width in (120, 80, 60)}

    assert headers[120] == ["Model", "Cost", "Share", "Tokens", "Main", "Subagents", "Workflows"]  # the bar has none
    assert "█" in screen(rows, total, 120) and "█" not in screen(rows, total, 60)
    assert headers[60] == ["Model", "Cost", "Share", "Main", "Subagents", "Workflows"]


def test_models_screen_with_compact_fits_a_24_row_terminal(demo, golden):
    rows, total = demo
    text = screen(rows, total, 80, title=TITLE, compact=True)

    golden("models_compact_80", text)
    assert len(text.splitlines()) <= 23
    many = [ModelRow(f"claude-model-{n}", "other", Money(10.0 - n, False), 0.1, ZERO, {"high": 1.0}, {"main": 1.0})
            for n in range(10)]
    lines = screen(many, total, 60, title=TITLE, compact=True).splitlines()
    assert len(lines) <= 23 and max(cell_len(line) for line in lines) <= 60
    assert lines[-1].endswith("3 more models not shown")  # the costliest 7 stand in the tables
    assert "model-6" in "".join(lines) and "model-7" not in "".join(lines)


def test_effort_names_and_models_are_shown_as_written_never_as_markup():
    row = ModelRow("claude-[bold]x[/]", "other", Money(1.0, False), 1.0, ZERO, {"[red]odd": 1.0}, {"main": 1.0})

    text = screen([row], row, 100)

    assert "[red]odd" in text and "[bold]x[/]" in text


def test_the_effort_table_is_left_out_when_no_cost_can_be_split():
    row = ModelRow("claude-future-9", "other", Money(0.0, True), None, ZERO, {}, {})
    total = ModelRow(ALL_MODELS, ALL_MODELS, Money(0.0, True), None, ZERO, {}, {})

    lines = screen([row], total, 80).splitlines()

    assert "Effort" not in lines
    assert lines[2].split() == ["future-9", "$0.00+", "n/a", "0", "n/a", "n/a", "n/a"]
