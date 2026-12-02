"""`ccstat prices`: the table of model prices behind every dollar figure, and the date it was taken from."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rich.table import Table

    from ..context import AppContext
    from ..pricing import ModelPrice, PriceTable, Rates

NAME = "prices"
HELP = "show the price table behind the cost figures"
ORDER = 90
NEEDS_DATA = False

# Terminal widths from which the optional columns fit; the table needs 60 columns without them.
_WIDTH_WITH_WINDOW = 69
_WIDTH_WITH_FAST = 85
_WIDTH_WITH_NOTES = 111


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Takes only the common flags (--json among them)."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    table = ctx.prices()
    if getattr(args, "json", False):
        print(json.dumps(_as_json(table), indent=2))
        return 0
    console = ctx.console()
    console.print(render_prices(table, console.width))
    return 0


def _number(value: float) -> str:
    return f"{value:g}"


def _window(tokens: int) -> str:
    return f"{tokens // 1_000_000}M" if tokens % 1_000_000 == 0 else f"{tokens // 1_000}K"


def _notes(model: ModelPrice) -> str:
    notes = []
    if model.long_prompt:
        threshold, rates = model.long_prompt
        notes.append(f"prompt >{_window(threshold)}: {_number(rates.input)} / {_number(rates.output)}")
    if model.fast_until:
        notes.append(f"fast until {model.fast_until}")
    return "; ".join(notes)


def render_prices(table: PriceTable, width: int | None = None) -> Table:
    """The price table as a rich table, one row per model, with the date of the rates as its caption.

    Given the terminal `width`, it leaves out the Notes, then the Fast and the Window column when they would not
    fit, so a number is never cut short. `--json` always has everything."""
    from rich import box
    from rich.table import Table

    show_notes = width is None or width >= _WIDTH_WITH_NOTES
    show_fast = width is None or width >= _WIDTH_WITH_FAST
    show_window = width is None or width >= _WIDTH_WITH_WINDOW
    out = Table(
        title="API-equivalent at list price, USD per million tokens",
        caption=f"as of {table.as_of} · US inference geo x{_number(table.geo_us)} on models 4.6 and newer"
        f" · web search ${_number(table.web_search_per_request)} per request",
        box=box.SIMPLE_HEAD,
        show_edge=False,
        pad_edge=False,
        caption_style="dim",
        header_style="bold",
    )
    out.add_column("Model", no_wrap=True)
    for heading in ("Input", "Output", "Write 5m", "Write 1h", "Read"):
        out.add_column(heading, justify="right", no_wrap=True)
    if show_window:
        out.add_column("Window", justify="right", no_wrap=True)
    if show_fast:
        out.add_column("Fast in / out", justify="right", no_wrap=True)
    if show_notes:
        out.add_column("Notes", style="dim", no_wrap=True)
    for model in table.models():
        rates = model.rates
        cells = [model.display, *(_number(v) for v in (rates.input, rates.output, rates.cache_write_5m,
                                                          rates.cache_write_1h, rates.cache_read))]
        if show_window:
            cells.append(_window(model.context_window))
        if show_fast:
            cells.append(f"{_number(model.fast.input)} / {_number(model.fast.output)}" if model.fast else "")
        if show_notes:
            cells.append(_notes(model))
        out.add_row(*cells)
    return out


def _rates_json(rates: Rates) -> dict[str, float]:
    return {
        "input": rates.input,
        "output": rates.output,
        "cache_write_5m": rates.cache_write_5m,
        "cache_write_1h": rates.cache_write_1h,
        "cache_read": rates.cache_read,
    }


def _model_json(model: ModelPrice) -> dict[str, Any]:
    return {
        "id": model.id,
        "display": model.display,
        "family": model.family,
        "context_window": model.context_window,
        "rates": _rates_json(model.rates),
        "long_prompt": {"above": model.long_prompt[0], "rates": _rates_json(model.long_prompt[1])}
        if model.long_prompt
        else None,
        "fast": _rates_json(model.fast) if model.fast else None,
        "fast_until": model.fast_until,
        "geo_multiplier": model.geo_multiplier,
    }


def _as_json(table: PriceTable) -> dict[str, Any]:
    return {
        "as_of": table.as_of,
        "sources": list(table.sources),
        "modifiers": {"geo_us": table.geo_us, "web_search_per_request": table.web_search_per_request},
        "models": [_model_json(model) for model in table.models()],
    }
