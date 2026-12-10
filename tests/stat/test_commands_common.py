"""The helpers every command shares: the synced archive and the Dataset of a period under the filters."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import UTC, datetime

import pytest

from ccs.stat.commands._common import load_dataset, load_store
from ccs.stat.context import AppContext
from ccs.stat.metrics.period import parse_period

NOW = "2026-11-22T12:00:00+00:00"
T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
FLAGS = {"project": None, "model": None, "tz": "UTC", "anonymize": False, "refresh": False,
         "no_sync": False}  # the common flags as the command line gives them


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


def test_load_dataset_applies_the_filters_to_the_period(fake_claude, context):
    for sid, project, model in (("a", "/work/alpha", "claude-opus-5-5"), ("b", "/work/beta", "claude-sonnet-5-5")):
        s = fake_claude.session(project, sid)
        s.prompt(T)
        s.assistant(T, model=model, output=10)

    def sessions(ds):
        return [m.session_id for m in ds.msgs]

    def week(ctx):
        return parse_period(period="7d", since=None, until=None, now=ctx.now, tz=ctx.tz, data_start=None)

    ctx, args = context()
    ds = load_dataset(ctx, args, load_store(ctx), week(ctx))
    assert ds.period == week(ctx) and ds.previous is not None
    assert sessions(ds) == ["a", "b"]

    ctx, args = context(project="beta")
    assert sessions(load_dataset(ctx, args, load_store(ctx), week(ctx))) == ["b"]
    ctx, args = context(model="opus")
    ds = load_dataset(ctx, args, load_store(ctx), week(ctx), with_previous=False)
    assert (ds.previous, sessions(ds)) == (None, ["a"])


def test_importing_the_helpers_loads_no_rich_metrics_or_archive():
    code = ("import sys, ccs.stat.commands._common; print(sorted(name for name in sys.modules "
            "if name.split('.')[0] == 'rich' or name.startswith(('ccs.stat.metrics', 'ccs.stat.ingest'))))")
    found = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout

    assert found.strip() == "[]"  # `ccs stat --help` imports every command module, so it must stay light
