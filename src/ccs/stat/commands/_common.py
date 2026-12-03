"""What the command modules share, and the window of `ccs stat` with them: the synced archive, the period and the
Dataset that the flags select, the year of the calendar views, the period of the time view, the theme, the rows a
table shows, the titles of the projects and models tables, what the overview's title says the filters keep, what an
empty table suggests trying, the period as --json gives it, and printing a screen, JSON or CSV.

The leading '_' keeps this module out of the command list. Like the commands, it imports rich, the metrics and the
archive only inside its functions, so `ccs stat --help` stays fast."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rich.console import RenderableType

    from ..context import AppContext
    from ..ingest.store import Store
    from ..metrics.dataset import Dataset
    from ..metrics.period import Period
    from ..render.theme import Theme

COMPACT_TOP = 18  # the rows of a table that leave room for its title, header and caption on a 24-row terminal
PERIOD_FLAGS = ("period", "since", "until")  # the flags that pick a period


def load_store(ctx: AppContext) -> Store:
    """The archive, brought up to date unless --no-sync. The context keeps it open for the rest of the command,
    which the Dataset needs: it reads each table when it is first asked for."""
    return ctx.open_store()


def period_for(ctx: AppContext, args: argparse.Namespace, store: Store) -> Period:
    """The period that --period, --since and --until select, in the days of --tz; --period all begins on the first
    day any source of the archive covers."""
    from ..metrics.dataset import data_start
    from ..metrics.period import parse_period

    return parse_period(period=getattr(args, "period", None), since=getattr(args, "since", None),
                        until=getattr(args, "until", None), now=ctx.now, tz=ctx.tz,
                        data_start=data_start(store, ctx.tz))


def load_dataset(ctx: AppContext, args: argparse.Namespace, store: Store, period: Period | None = None, *,
                 with_previous: bool = True) -> Dataset:
    """The facts of `period` (by default the one the flags select) under --project and --model, with the previous
    period of equal length for trends unless `with_previous` is False."""
    from ..metrics.dataset import Dataset

    return Dataset.load(store, period or period_for(ctx, args, store), ctx.prices(),
                        project=getattr(args, "project", None), model=getattr(args, "model", None),
                        with_previous=with_previous)


def year_period(ctx: AppContext, store: Store, year: int | None = None) -> Period:
    """A calendar year in the days of --tz, through today for the current one; without a year, the 12 months that
    end today. `store` is taken so that every period helper is called alike; a year does not depend on the data."""
    from ..metrics.period import parse_period

    today = ctx.now.astimezone(ctx.tz).date()
    if year is None:
        first = _a_year_before(today) + timedelta(days=1)
        span = parse_period(period=None, since=first.isoformat(), until=None, now=ctx.now, tz=ctx.tz,
                            data_start=None)
        return replace(span, label=f"last 12 months ({span.label})")
    if not 1 <= year <= today.year:
        raise ValueError(f"--year needs a year from 1 to {today.year}, got {year}")
    span = parse_period(period=None, since=f"{year:04d}-01-01", until=f"{year:04d}-12-31", now=ctx.now, tz=ctx.tz,
                        data_start=None)
    return replace(span, label=str(year))


def time_period(ctx: AppContext, args: argparse.Namespace, store: Store) -> Period:
    """The period of the time view: the year --year names, else the period of --period, --since and --until, else
    the last 12 months."""
    year = getattr(args, "year", None)
    given = [f"--{flag}" for flag in PERIOD_FLAGS if getattr(args, flag, None) is not None]
    if year is not None and given:
        raise ValueError(f"--year cannot be combined with {' or '.join(given)}")
    return period_for(ctx, args, store) if given else year_period(ctx, store, year)


def period_summary(period: Period) -> dict[str, Any]:
    """The period as --json gives it: its label, first day and last day."""
    days = period.days()
    return {"label": period.label, "since": days[0], "until": days[-1]}


def table_top(args: argparse.Namespace, default: int | None = None) -> int | None:
    """The rows a table shows: --top N when it is given, else COMPACT_TOP on a screen with --compact (--json and --csv
    are not bound by the screen), else `default` (None: every row)."""
    top = getattr(args, "top", None)
    if top is not None:
        return top
    on_screen = not (getattr(args, "json", False) or getattr(args, "csv", False))
    return COMPACT_TOP if on_screen and getattr(args, "compact", False) else default


def projects_title(ds: Dataset) -> str:
    """The title of the projects table: its period."""
    return f"Projects · {ds.period.label}"


def models_title(ds: Dataset) -> str:
    """The title of the models tables: their period."""
    return f"Models · {ds.period.label}"


def overview_scope(args: argparse.Namespace) -> str:
    """What the filters keep, for the overview's title: 'all projects', 'project alpha', 'model opus'…; with
    --anonymize the project is not named."""
    parts = []
    project, model = getattr(args, "project", None), getattr(args, "model", None)
    if project is not None:
        parts.append("selected projects" if getattr(args, "anonymize", False) else f"project {project.strip()}")
    if model is not None:
        parts.append(f"model {model.strip()}")
    return " · ".join(parts) or "all projects"


def empty_hint(args: argparse.Namespace) -> str | None:
    """What a table without rows suggests trying, from the flags given: --period all unless it was given (without
    --since and --until, which take the place of --period), and leaving out --project and --model when either is
    set. None when no flag narrows the data."""
    bounds = [flag for flag in ("--since", "--until") if getattr(args, flag[2:], None) is not None]
    filters = [flag for flag in ("--project", "--model") if getattr(args, flag[2:], None) is not None]
    tries = []
    if bounds or (getattr(args, "period", None) or "").strip().lower() != "all":
        tries.append(f"--period all without {' and '.join(bounds)}" if bounds else "--period all")
    if filters:
        tries.append(f"without {' and '.join(filters)}")
    return f"Try {', or '.join(tries)}." if tries else None


def theme_for(ctx: AppContext, args: argparse.Namespace) -> Theme:
    """The colours --theme names; for auto, the ones that suit the terminal's background. The terminal is asked for it
    (render.console.ask_background) only when the command's console draws colour: never with --color never, NO_COLOR
    under --color auto, a pipe or a dumb terminal, and with --color always even under NO_COLOR."""
    from ..render import console
    from ..render.theme import get_theme

    def ask(env: Mapping[str, str]) -> str | None:
        return None if ctx.console().color_system is None else console.ask_background(env)

    return get_theme(getattr(args, "theme", None) or "auto", ctx.env, ask=ask)


def show(ctx: AppContext, renderable: RenderableType) -> None:
    """Prints a screen on the command's console, which follows --color, --width, NO_COLOR and the pipe."""
    ctx.console().print(renderable)


def emit_json(obj: Any) -> None:
    """Prints the --json document of a view model: its fields under the schema version."""
    from ..render.export import dump_json

    print(dump_json(obj))


def emit_csv(rows: Sequence[Any]) -> None:
    """Prints table rows (mappings or dataclasses) as --csv, with a header; nothing when there are no rows."""
    from ..render.export import write_csv

    write_csv(rows, sys.stdout)


def _a_year_before(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # Feb 29 has no day a year before: take Feb 28
        return day.replace(year=day.year - 1, day=28)
