"""Period rows for `ccs stat daily`, `weekly` and `monthly`: the tokens of each kind and the cost of each local day,
week (Monday to Sunday) or calendar month with a response, the days of a unit that the period cuts, each model's
cost with --breakdown, the total of the rows, which is the period's; the commands with --json and --csv, the last 12
weeks and 12 months that weekly and monthly show by default, and the table at 60 to 120 columns, its compact form
and its empty state."""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
from dataclasses import fields
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from demo.stat.make_demo import make_demo
from rich.cells import cell_len

from ccs.stat.cli import main
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import Money, TokenTotals, token_totals, total_cost
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import parse_period
from ccs.stat.metrics.periods import UNITS, PeriodRow, build_periods, periods_total, unit_start, units_back
from ccs.stat.pricing import PriceTable
from ccs.stat.render.console import make_console
from ccs.stat.render.fmt import fmt_day
from ccs.stat.render.screens.periods import render_periods
from ccs.stat.render.theme import DARK

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # a Wednesday
NOW_ENV = "2026-12-02T12:00:00+00:00"
PRICES = PriceTable.load()
KYIV = ZoneInfo("Europe/Kyiv")


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def price(model: str, **tokens: int) -> float:
    return PRICES.cost(model, **{"input": 0, "output": 0, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0,
                                 **tokens})


OPUS_OCT30 = price("claude-opus-5-5", output=100_000)
OPUS_NOV29 = price("claude-opus-5-5", output=50_000, cache_read=400_000)
SONNET_NOV30 = price("claude-sonnet-5-5", input=1000, output=200_000, cache_write_1h=20_000)
OPUS_DEC1 = price("claude-opus-5-5", output=10_000)
HAIKU_DEC2 = price("claude-haiku-5-5", output=1_000_000)


@pytest.fixture
def store(fake_claude, tmp_path):
    """Responses on five days in three weeks and two months:

    Fri Oct 30   alpha  opus    output 100K
    Sun Nov 29   alpha  opus    output 50K, cache read 400K, at 23:30 UTC: Monday, Nov 30 in Kyiv
    Mon Nov 30   beta   sonnet  input 1K, output 200K, cache write (1 hour) 20K
    Tue Dec 1    alpha  opus    output 10K; a model without a price, output 10
    Wed Dec 2    beta   haiku   output 1M
    """
    alpha = fake_claude.session("/work/alpha", "a")
    alpha.prompt(at(10, 30))
    alpha.assistant(at(10, 30), output=100_000)
    alpha.assistant(at(11, 29, 23, 30), output=50_000, read=400_000)
    alpha.assistant(at(12, 1), output=10_000)
    alpha.assistant(at(12, 1, 11), model="claude-future-9", output=10)
    beta = fake_claude.session("/work/beta", "b")
    beta.assistant(at(11, 30), model="claude-sonnet-5-5", input=1000, output=200_000, cw1h=20_000)
    beta.assistant(at(12, 2), model="claude-haiku-5-5", output=1_000_000)
    archive = Store.open(tmp_path / "archive.db")
    sync(archive, fake_claude.root)
    yield archive
    archive.close()


def load(store: Store, since: str, until: str | None = None, *, tz=UTC) -> Dataset:
    period = parse_period(period=None, since=since, until=until, now=NOW, tz=tz, data_start=None)
    return Dataset.load(store, period, PRICES, with_previous=False)


def spans(rows: list[PeriodRow]) -> list[tuple[date, date]]:
    return [(row.start, row.end) for row in rows]


def summed(rows: list[PeriodRow]) -> TokenTotals:
    return TokenTotals(*(sum(getattr(row.tokens, f.name) for row in rows) for f in fields(TokenTotals)))


# The rows


def test_daily_totals_equal_dataset_totals(store):
    ds = load(store, "2026-10-01")

    days = build_periods(ds, "day")

    # A row per day with a response, oldest first, each the sum of that day's responses.
    assert spans(days) == [(d, d) for d in (date(2026, 10, 30), date(2026, 11, 29), date(2026, 11, 30),
                                            date(2026, 12, 1), date(2026, 12, 2))]
    for row in days:
        msgs = [m for m in ds.msgs if m.day == row.start]
        assert row.tokens == token_totals(msgs)
        assert row.cost == total_cost(msgs)
    assert [row.cost.usd for row in days] == pytest.approx(
        [OPUS_OCT30, OPUS_NOV29, SONNET_NOV30, OPUS_DEC1, HAIKU_DEC2])
    assert [row.cost.partial for row in days] == [False, False, False, True, False]  # Dec 1: a model without a price
    assert days[2].tokens == TokenTotals(input=1000, output=200_000, cw5=0, cw1h=20_000, read=0, thinking=0)
    # Days, weeks and months alike add up to the period: every response falls in exactly one row. The total spans
    # the rows, from the first one's start to the last one's end.
    for unit, first in (("day", date(2026, 10, 30)), ("week", date(2026, 10, 26)), ("month", date(2026, 10, 1))):
        rows = build_periods(ds, unit)
        total = periods_total(rows)
        assert summed(rows) == total.tokens == token_totals(ds.msgs), unit
        assert total.cost.usd == pytest.approx(total_cost(ds.msgs).usd), unit
        assert total.cost.partial is True, unit
        assert (total.start, total.end, total.by_model) == (first, date(2026, 12, 2), None), unit
    assert periods_total([]) is None


def test_weeks_run_monday_to_sunday_and_months_by_the_calendar_cut_to_the_period(store):
    ds = load(store, "2026-10-28")  # a Wednesday, through Wednesday, Dec 2

    weeks, months = build_periods(ds, "week"), build_periods(ds, "month")

    # A unit the period cuts counts the period's days in it; a week without a response has no row.
    assert spans(weeks) == [(date(2026, 10, 28), date(2026, 11, 1)), (date(2026, 11, 23), date(2026, 11, 29)),
                            (date(2026, 11, 30), date(2026, 12, 2))]
    assert [row.cost.usd for row in weeks] == pytest.approx(
        [OPUS_OCT30, OPUS_NOV29, SONNET_NOV30 + OPUS_DEC1 + HAIKU_DEC2])
    assert spans(months) == [(date(2026, 10, 28), date(2026, 10, 31)), (date(2026, 11, 1), date(2026, 11, 30)),
                             (date(2026, 12, 1), date(2026, 12, 2))]
    assert [row.cost.usd for row in months] == pytest.approx(
        [OPUS_OCT30, OPUS_NOV29 + SONNET_NOV30, OPUS_DEC1 + HAIKU_DEC2])
    assert spans(build_periods(load(store, "2026-11-30", "2026-11-30"), "month")) == [
        (date(2026, 11, 30), date(2026, 11, 30))]  # a period of one day


def test_rows_follow_the_local_days_of_the_time_zone(store):
    ds = load(store, "2026-10-01", tz=KYIV)  # 23:30 UTC on Sunday, Nov 29 is 01:30 on Monday, Nov 30 in Kyiv

    assert spans(build_periods(ds, "day"))[1:3] == [(date(2026, 11, 30), date(2026, 11, 30)),
                                                     (date(2026, 12, 1), date(2026, 12, 1))]
    weeks = build_periods(ds, "week")
    assert spans(weeks) == [(date(2026, 10, 26), date(2026, 11, 1)), (date(2026, 11, 30), date(2026, 12, 2))]
    assert weeks[1].cost.usd == pytest.approx(OPUS_NOV29 + SONNET_NOV30 + OPUS_DEC1 + HAIKU_DEC2)


def test_breakdown_by_model(store):
    ds = load(store, "2026-10-01")

    assert all(row.by_model is None for unit in UNITS for row in build_periods(ds, unit))
    weeks = build_periods(ds, "week", breakdown=True)

    last = weeks[-1]  # Nov 30 – Dec 2: sonnet, haiku, opus and a model without a price
    assert list(last.by_model) == ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5", "claude-future-9"]
    assert [money.usd for money in last.by_model.values()] == pytest.approx(
        [SONNET_NOV30, HAIKU_DEC2, OPUS_DEC1, 0.0])  # costliest first
    assert [money.partial for money in last.by_model.values()] == [False, False, False, True]
    assert sum(money.usd for money in last.by_model.values()) == pytest.approx(last.cost.usd)
    assert weeks[0].by_model == {"claude-opus-5-5": Money(OPUS_OCT30, False)}
    # The total adds each model's cost up over the rows.
    total = periods_total(weeks)
    assert list(total.by_model) == ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-future-9"]
    assert total.by_model["claude-opus-5-5"].usd == pytest.approx(OPUS_OCT30 + OPUS_NOV29 + OPUS_DEC1)
    # --model keeps one model's rows and costs.
    sonnet = build_periods(Dataset.load(store, ds.period, PRICES, model="sonnet", with_previous=False), "day",
                           breakdown=True)
    assert [(row.start, list(row.by_model)) for row in sonnet] == [(date(2026, 11, 30), ["claude-sonnet-5-5"])]


def test_units_begin_on_the_day_the_monday_and_the_1st():
    wednesday = date(2026, 12, 2)

    assert [unit_start(wednesday, unit) for unit in UNITS] == [wednesday, date(2026, 11, 30), date(2026, 12, 1)]
    assert [units_back(wednesday, unit, 12) for unit in UNITS] == [date(2026, 11, 21), date(2026, 9, 14),
                                                                   date(2026, 1, 1)]
    assert units_back(date(2026, 3, 10), "month", 12) == date(2025, 4, 1)  # back over New Year
    assert units_back(date(2026, 1, 31), "month", 1) == date(2026, 1, 1)
    assert units_back(date(2027, 1, 3), "week", 2) == date(2026, 12, 21)  # Jan 3, 2027 is a Sunday


def test_an_unknown_unit_is_refused(store):
    with pytest.raises(ValueError, match="unknown unit 'year': use day, week or month"):
        build_periods(load(store, "2026-11-01"), "year")


def test_a_period_without_responses_has_no_rows(store):
    assert build_periods(load(store, "2026-11-02", "2026-11-20"), "day") == []


# The commands


def run_cli(capsys, monkeypatch, *argv: str) -> tuple[int, str, str]:
    monkeypatch.setenv("CCSTAT_NOW", NOW_ENV)
    code = main(["--tz", "UTC", "--color", "never", "--width", "80", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_daily_json_and_csv_carry_the_rows_and_the_total(store, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "daily", "--period", "7d", "--json")
    doc = json.loads(out)

    assert (code, err) == (0, "")
    assert (doc["schema_version"], doc["unit"], doc["breakdown"]) == (1, "day", False)
    assert doc["period"] == {"label": "last 7 days (Nov 26 – Dec 2)", "since": "2026-11-26", "until": "2026-12-02"}
    assert [row["start"] for row in doc["rows"]] == ["2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02"]
    sonnet = doc["rows"][1]
    assert sonnet["tokens"] == {"input": 1000, "output": 200_000, "cw5": 0, "cw1h": 20_000, "read": 0, "thinking": 0}
    assert (sonnet["end"], sonnet["total_tokens"], sonnet["by_model"]) == ("2026-11-30", 221_000, None)
    assert sonnet["cost"]["usd"] == pytest.approx(SONNET_NOV30)
    assert doc["total"]["cost"] == {"usd": pytest.approx(OPUS_NOV29 + SONNET_NOV30 + OPUS_DEC1 + HAIKU_DEC2),
                                    "partial": True}
    assert doc["total"]["total_tokens"] == sum(row["total_tokens"] for row in doc["rows"])

    code, out, err = run_cli(capsys, monkeypatch, "daily", "--period", "7d", "--csv")
    rows = list(csv.DictReader(io.StringIO(out)))
    assert (code, err, len(rows)) == (0, "", 4)  # the rows; the total is the --json's
    assert list(rows[1])[:4] == ["start", "end", "tokens_input", "tokens_output"]
    assert (rows[1]["start"], rows[1]["total_tokens"], rows[1]["cost_partial"]) == ("2026-11-30", "221000", "false")
    assert float(rows[1]["cost_usd"]) == pytest.approx(SONNET_NOV30)
    assert "by_model" not in rows[1]

    code, out, err = run_cli(capsys, monkeypatch, "weekly", "--period", "7d", "--csv", "--breakdown")
    rows = list(csv.DictReader(io.StringIO(out)))
    assert float(rows[-1]["by_model_claude-haiku-5-5_usd"]) == pytest.approx(HAIKU_DEC2)
    assert rows[-1]["by_model_claude-future-9_partial"] == "true"


def test_weekly_and_monthly_show_the_last_12_weeks_and_months_by_default(store, capsys, monkeypatch):
    def period(*argv: str) -> dict:
        code, out, err = run_cli(capsys, monkeypatch, *argv, "--json")
        assert (code, err) == (0, ""), argv
        return json.loads(out)["period"]

    assert period("daily") == {"label": "last 30 days (Nov 3 – Dec 2)", "since": "2026-11-03", "until": "2026-12-02"}
    # From the Monday 11 weeks before this week's, and from the 1st 11 months before this month's, through today.
    assert period("weekly") == {"label": "last 12 weeks (Sep 14 – Dec 2)", "since": "2026-09-14",
                                "until": "2026-12-02"}
    assert period("monthly") == {"label": "last 12 months (Jan 1 – Dec 2)", "since": "2026-01-01",
                                 "until": "2026-12-02"}
    # --until ends the 12 units on its day; --period and --since pick the period as for every command.
    assert period("weekly", "--until", "2026-11-15") == {"label": "last 12 weeks (Aug 24 – Nov 15)",
                                                         "since": "2026-08-24", "until": "2026-11-15"}
    assert period("monthly", "--until", "2026-03-10")["since"] == "2025-04-01"
    assert period("weekly", "--period", "30d")["label"] == "last 30 days (Nov 3 – Dec 2)"
    assert period("monthly", "--since", "2026-10-01")["label"] == "Oct 1 – Dec 2"
    code, out, err = run_cli(capsys, monkeypatch, "weekly", "--until", "2026-13-01")
    assert (code, out, err) == (1, "", "ccs stat: --until needs a date as YYYY-MM-DD, got '2026-13-01'\n")


def test_the_commands_print_their_tables(store, capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "monthly")
    lines = out.splitlines()

    assert (code, err) == (0, "")
    assert lines[0] == "Monthly · last 12 months (Jan 1 – Dec 2)"
    assert [line.split()[:2] for line in lines[3:6]] == [["Oct", "2026"], ["Nov", "2026"], ["Dec", "2026"]]
    assert lines[6].startswith("Total") and lines[-1] == "API-equivalent at list price"
    weekly = run_cli(capsys, monkeypatch, "weekly", "--breakdown")[1].splitlines()
    assert weekly[0] == "Weekly · last 12 weeks (Sep 14 – Dec 2)"
    # The last week, each model's cost under it, then the total and each model's cost over the period.
    assert weekly[-11].startswith("Nov 30 – Dec 2")
    assert [line.split()[0] for line in weekly[-10:-1]] == ["sonnet-5-5", "haiku-5-5", "opus-5-5", "future-9", "Total",
                                                            "opus-5-5", "sonnet-5-5", "haiku-5-5", "future-9"]
    assert weekly[-10].startswith("  sonnet-5-5")  # indented under its row


def test_periods_with_no_data_say_so(capsys, monkeypatch):
    code, out, err = run_cli(capsys, monkeypatch, "daily")  # no Claude Code folder at all

    assert (code, err) == (0, "")
    assert out.splitlines() == ["Daily · last 30 days (Nov 3 – Dec 2)", "No usage in this period.",
                                "Try --period all."]
    code, out, err = run_cli(capsys, monkeypatch, "weekly", "--json")
    assert (code, err, json.loads(out)["rows"], json.loads(out)["total"]) == (0, "", [], None)


def test_the_period_modules_and_commands_load_no_rich():
    code = ("import sys, ccs.stat.metrics.periods, ccs.stat.commands.daily, ccs.stat.commands.weekly, "
            "ccs.stat.commands.monthly; "
            "sys.exit(1 if any(m == 'rich' or m.startswith('rich.') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


# The screen


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> Store:
    """The demo's 120 days through Dec 2, 2026, synced."""
    root = tmp_path_factory.mktemp("demo")
    make_demo(root / "claude", today=date(2026, 12, 2))
    archive = Store.open(root / "archive.db")
    sync(archive, root / "claude")
    yield archive
    archive.close()


def table(store: Store, unit: str, since: str, *, breakdown: bool = False) -> list[PeriodRow]:
    return build_periods(load(store, since), unit, breakdown=breakdown)


def screen(rows: list[PeriodRow], unit: str, width: int, **options) -> str:
    console = make_console(color="never", width=width, record=True, file=io.StringIO(), env={})
    console.print(render_periods(rows, periods_total(rows), DARK, unit=unit, width=width, **options))
    return console.export_text()


TITLES = {"day": "Daily · last 30 days (Nov 3 – Dec 2)", "week": "Weekly · last 12 weeks (Sep 14 – Dec 2)",
          "month": "Monthly · last 12 months (Jan 1 – Dec 2)"}


@pytest.mark.parametrize("width", [60, 80, 100, 120])
def test_daily_table_renders_at_60_80_100_120_columns(demo, golden, width):
    rows = table(demo, "day", "2026-11-03")
    text = screen(rows, "day", width, title=TITLES["day"])

    golden(f"periods_daily_{width}", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= width
    assert len(lines) == len(rows) + 5  # the title, the header and its rule, a line per day, the total, the caption
    assert lines[3].startswith("Tue, Nov 3") and lines[-2].startswith("Total")
    assert {"Day", "Tokens", "Cost"} <= set(lines[1].split())


@pytest.mark.parametrize(("unit", "since"), [("week", "2026-09-14"), ("month", "2026-01-01")])
def test_weekly_and_monthly_tables_match_their_golden_files(demo, golden, unit, since):
    text = screen(table(demo, unit, since), unit, 80, title=TITLES[unit])

    golden(f"periods_{unit}ly_80", text)
    assert max(cell_len(line) for line in text.splitlines()) <= 80


def test_breakdown_puts_each_models_cost_under_its_row(demo, golden):
    rows = table(demo, "week", "2026-09-14", breakdown=True)
    text = screen(rows, "week", 80, title=TITLES["week"])

    golden("periods_breakdown_80", text)
    lines = text.splitlines()
    assert max(cell_len(line) for line in lines) <= 80
    total = periods_total(rows)
    assert len(lines) == sum(1 + len(row.by_model) for row in [*rows, total]) + 4
    first = rows[0]  # the first week of the transcripts
    assert lines[3].startswith(f"{fmt_day(first.start)} – {fmt_day(first.end)}")
    assert [line.split()[0] for line in lines[4:4 + len(first.by_model)]] == [
        model.removeprefix("claude-") for model in first.by_model]


def test_compact_keeps_the_newest_rows_that_fit_a_24_row_terminal(demo, golden):
    rows = table(demo, "day", "2026-11-03")
    full = screen(rows, "day", 80, title=TITLES["day"]).splitlines()
    text = screen(rows, "day", 80, title=TITLES["day"], compact=True)

    golden("periods_compact_80", text)
    lines = text.splitlines()
    assert len(lines) == 23  # a row is left for the shell prompt
    assert [line.split("  ")[0] for line in lines[3:-2]] == [line.split("  ")[0] for line in full[5:-2]]  # newest 18
    assert lines[-2].split() == full[-2].split()  # the total is the period's
    assert lines[-1] == f"API-equivalent at list price · {len(rows) - 18} earlier days not shown"
    for width in (60, 100, 120):
        for unit, since, breakdown in (("day", "2026-11-03", True), ("week", "2026-09-14", True)):
            drawn = screen(table(demo, unit, since, breakdown=breakdown), unit, width, title=TITLES[unit],
                           compact=True).splitlines()
            assert len(drawn) <= 23, (width, unit)
            assert max(cell_len(line) for line in drawn) <= width, (width, unit)


def test_table_columns_go_by_priority_and_numbers_are_never_cut(demo):
    rows = table(demo, "day", "2026-11-03", breakdown=True)
    headers = {}
    for width in (120, 100, 80, 60):
        lines = screen(rows, "day", width).splitlines()
        headers[width] = lines[0].replace("Cache write", "Cache_write").replace("Cache read", "Cache_read").split()
        assert max(cell_len(line) for line in lines) <= width
        assert "…" not in "".join(line for line in lines if not line.startswith("  "))  # only a model may be cut
    assert headers[120] == ["Day", "Input", "Output", "Cache_write", "Cache_read", "Tokens", "Cost"]
    assert {"Day", "Output", "Cache_read", "Tokens", "Cost"} <= set(headers[60])


def test_days_show_their_year_when_the_period_spans_two(store):
    rows = build_periods(load(store, "2025-12-30", "2026-12-02"), "day")
    text = screen(rows, "day", 100, years=True)

    assert "Fri, Oct 30, 2026" in text
    weeks = build_periods(load(store, "2025-12-30", "2026-12-02"), "week")
    assert "Nov 30 – Dec 2, 2026" in screen(weeks, "week", 100, years=True)
    assert "Oct 26 – Nov 1" in screen(weeks, "week", 100)
    new_year = PeriodRow(date(2025, 12, 29), date(2026, 1, 4), weeks[0].tokens, weeks[0].cost, None)
    assert "Dec 29, 2025 – Jan 4, 2026" in screen([new_year], "week", 100, years=True)


def test_the_empty_table_says_so_with_a_hint():
    text = screen([], "day", 80, title="Daily · last 30 days (Nov 3 – Dec 2)", hint="Try --period all.")

    assert text.splitlines() == ["Daily · last 30 days (Nov 3 – Dec 2)", "No usage in this period.",
                                 "Try --period all."]
