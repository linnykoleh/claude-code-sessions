"""The helpers every command shares: the synced archive, the period and the Dataset that the flags select, the year
of the calendar views, the theme, and printing a screen, JSON or CSV."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ccs.stat.commands._common import (
    emit_csv,
    emit_json,
    load_dataset,
    load_store,
    period_for,
    show,
    theme_for,
    year_period,
)
from ccs.stat.context import AppContext
from ccs.stat.metrics.aggregate import Money
from ccs.stat.render.theme import DARK, LIGHT

NOW = "2026-11-22T12:00:00+00:00"  # 14:00 in Kyiv
T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
FLAGS = {"period": None, "since": None, "until": None, "project": None, "model": None, "json": False, "csv": False,
         "color": "auto", "theme": "auto", "width": None, "compact": False, "tz": "UTC", "anonymize": False,
         "refresh": False, "no_sync": False}  # the common flags as the command line gives them


@pytest.fixture
def context(fake_claude):
    """make(**flags) → (ctx, args) over the fake Claude Code folder, at noon UTC on Nov 22, 2026."""
    made: list[AppContext] = []

    def make(*, now: str = NOW, env: dict[str, str] | None = None,
             **flags: object) -> tuple[AppContext, argparse.Namespace]:
        args = argparse.Namespace(**{**FLAGS, **flags})
        ctx = AppContext.from_args(args, {**os.environ, "CCSTAT_NOW": now, **(env or {})})
        made.append(ctx)
        return ctx, args

    yield make
    for ctx in made:
        if ctx._store is not None:
            ctx._store.close()


def test_load_store_opens_the_synced_archive_once(fake_claude, context):
    fake_claude.session("/work/alpha", "s1").assistant(T, output=5)
    ctx, _ = context()

    store = load_store(ctx)

    assert store is load_store(ctx) is ctx.open_store()
    assert store.conn.execute("SELECT session_id FROM sessions").fetchall() == [("s1",)]


def test_period_for_reads_the_period_flags_in_the_zone_of_the_context(fake_claude, context):
    fake_claude.session("/work/alpha").assistant(datetime(2026, 10, 30, 22, 30, tzinfo=UTC), output=5)

    def period(**flags):
        ctx, args = context(**flags)
        return period_for(ctx, args, load_store(ctx))

    assert period(period="7d").days() == [date(2026, 11, 16) + timedelta(days=n) for n in range(7)]
    assert period().n_days == 30  # 30d when no flag says otherwise
    assert period(since="2026-11-01", until="2026-11-03").label == "Nov 1 – Nov 3"
    # --period all begins on the archive's first day, in the zone days are counted in: 00:30 on Oct 31 in Kyiv.
    assert period(period="all").days()[0] == date(2026, 10, 30)
    kyiv = period(period="all", tz="Europe/Kyiv")
    assert (kyiv.days()[0], kyiv.start) == (date(2026, 10, 31), datetime(2026, 10, 31, tzinfo=ZoneInfo("Europe/Kyiv")))
    with pytest.raises(ValueError, match="unknown period 'week'"):
        period(period="week")


def test_load_dataset_applies_the_filters_to_the_flags_period_or_to_a_given_one(fake_claude, context):
    for sid, project, model in (("a", "/work/alpha", "claude-opus-5-5"), ("b", "/work/beta", "claude-sonnet-5-5")):
        s = fake_claude.session(project, sid)
        s.prompt(T)
        s.assistant(T, model=model, output=10)

    def sessions(ds):
        return [m.session_id for m in ds.msgs]

    ctx, args = context(period="7d")
    store = load_store(ctx)
    ds = load_dataset(ctx, args, store)
    assert ds.period == period_for(ctx, args, store) and ds.previous is not None
    assert sessions(ds) == ["a", "b"]

    ctx, args = context(project="beta")
    assert sessions(load_dataset(ctx, args, load_store(ctx))) == ["b"]
    ctx, args = context(model="opus")
    assert sessions(load_dataset(ctx, args, load_store(ctx))) == ["a"]

    year = year_period(ctx, load_store(ctx))
    ds = load_dataset(ctx, args, load_store(ctx), year, with_previous=False)
    assert (ds.period, ds.previous, sessions(ds)) == (year, None, ["a"])


def test_year_period_is_a_calendar_year_or_the_12_months_that_end_today(context):
    ctx, _ = context(tz="Europe/Kyiv")
    store = load_store(ctx)

    months = year_period(ctx, store)
    assert (months.days()[0], months.days()[-1], months.n_days) == (date(2025, 11, 23), date(2026, 11, 22), 365)
    assert months.start == datetime(2025, 11, 23, tzinfo=ZoneInfo("Europe/Kyiv"))
    assert months.label == "last 12 months (Nov 23, 2025 – Nov 22, 2026)"
    past = year_period(ctx, store, 2025)
    assert (past.days()[0], past.days()[-1], past.label) == (date(2025, 1, 1), date(2025, 12, 31), "2025")
    current = year_period(ctx, store, 2026)
    assert (current.days()[0], current.days()[-1], current.label) == (date(2026, 1, 1), date(2026, 11, 22), "2026")
    with pytest.raises(ValueError, match="^--year needs a year from 1 to 2026, got 2027$"):
        year_period(ctx, store, 2027)

    leap, _ = context(now="2028-02-29T12:00:00+00:00")
    after_leap_day = year_period(leap, load_store(leap))
    assert (after_leap_day.days()[0], after_leap_day.n_days) == (date(2027, 3, 1), 366)


def test_theme_for_follows_the_flag_then_the_terminal(context):
    def theme(env=None, **flags):
        ctx, args = context(env=env, **flags)
        return theme_for(ctx, args)

    assert theme(theme="light") is LIGHT
    assert theme(theme="dark", env={"COLORFGBG": "0;15"}) is DARK
    assert theme(env={"COLORFGBG": "0;15"}) is LIGHT  # auto: a white background
    assert theme() is DARK


def test_theme_for_asks_the_terminal_only_when_the_console_draws_colour(context, monkeypatch):
    """--theme auto asks the terminal for its background only for a console that draws colour: --color never on a
    terminal sends no question, and --color always, which wins over NO_COLOR, asks."""
    asked = []

    def ask_background(env, **_):
        asked.append(dict(env))
        return "\x1b]11;rgb:ffff/ffff/ffff\x07"  # a white background

    monkeypatch.setattr("ccs.stat.render.console.ask_background", ask_background)

    def theme(env=None, **flags):
        ctx, args = context(env={"TERM": "xterm-256color", **(env or {})}, **flags)
        return theme_for(ctx, args)

    assert theme(color="never") is DARK and not asked
    assert theme(color="always", env={"NO_COLOR": "1"}) is LIGHT and len(asked) == 1
    assert theme() is DARK and len(asked) == 1  # auto into a captured stdout, a pipe: no colour, no question


def test_show_prints_on_the_console_of_the_context(context, capsys):
    ctx, _ = context(color="never", width=40)

    show(ctx, "Cost $12")

    assert capsys.readouterr().out == "Cost $12\n"


def test_emit_json_and_emit_csv_write_to_stdout(capsys):
    emit_json({"label": "alpha", "day": date(2026, 11, 20)})
    out = capsys.readouterr().out
    assert json.loads(out) == {"schema_version": 1, "label": "alpha", "day": "2026-11-20"}
    assert out.endswith("}\n")

    emit_csv([{"label": "alpha", "cost": Money(usd=1.5, partial=False)}])
    assert capsys.readouterr().out == "label,cost_usd,cost_partial\nalpha,1.5,false\n"


def test_importing_the_helpers_loads_no_rich_metrics_or_archive():
    code = ("import sys, ccs.stat.commands._common; print(sorted(name for name in sys.modules "
            "if name.split('.')[0] == 'rich' or name.startswith(('ccs.stat.metrics', 'ccs.stat.ingest'))))")
    found = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout

    assert found.strip() == "[]"  # `ccs stat --help` imports every command module, so it must stay light
