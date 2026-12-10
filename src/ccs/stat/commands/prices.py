"""`ccs stat prices`: the table of model prices behind every dollar figure, and the date it was taken from.
`ccs stat prices update` downloads LiteLLM's price list and keeps its first-party Claude rows in the price cache, so a
model released after this ccs stat gets its price without a new ccs stat. It does not replace the shipped table: the
table loads with the cache's models on top (see ccs.stat.pricing).

`update` is the one place besides `ccs stat update` that uses the network, and it asks for exactly one file, once, with
a 30 second timeout, when it is run: LiteLLM's model_prices_and_context_window.json from raw.githubusercontent.com. It
sends nothing about the person or the machine, only a generic User-Agent (ccs and its version). The answer is
checked before anything is saved (five positive rates per model, a cache read below the input rate): a list that
fails leaves the cache as it was, and $CCSTAT_OFFLINE (any value but empty, 0, false, no or off) stops the command
before it connects. It reads no Claude Code data."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    from rich.table import Table

    from ..context import AppContext
    from ..pricing import ModelPrice, PriceTable, Rates

NAME = "prices"
HELP = "show the price table behind the cost figures, or fetch newer prices (update)"
ORDER = 90
NEEDS_DATA = False

TIMEOUT = 30  # seconds, for the one request `update` makes
MAX_DOWNLOAD = 64 * 1024 * 1024  # bytes; LiteLLM's list is about 5 MB
OFFLINE_OFF = ("", "0", "false", "no", "off")  # the values of $CCSTAT_OFFLINE that leave the network on

# The optional columns, in the order they are dropped from a narrow terminal's table: Notes first, then Fast, then
# Window. Each row is what is left to show: (window, fast, notes).
_COLUMN_STAGES = ((True, True, True), (True, True, False), (True, False, False), (False, False, False))
_UNBOUNDED = 10_000  # the width a table is measured at, wider than any terminal


class PricesError(Exception):
    """Why the prices could not be updated, as one line for `ccs stat: <message>`."""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """`ccs stat prices` shows the table, or --json; `ccs stat prices update` fetches newer prices."""
    parser.add_argument("--json", action="store_true", help="print JSON instead of the table")
    parser.add_argument("action", nargs="?", choices=("update",), metavar="update",
                        help="download LiteLLM's prices into the price cache (this uses the network)")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    if getattr(args, "action", None) == "update":
        return _run_update(ctx, args)
    table = ctx.prices()
    if getattr(args, "json", False):
        print(json.dumps(_as_json(table), indent=2))
        return 0
    console = ctx.console()
    console.print(render_prices(table, console.width))
    return 0


@dataclass(frozen=True)
class Update:
    """What an update did, against the table shipped with ccs stat."""

    fetched: str  # the day, YYYY-MM-DD
    cache: str  # the price cache file
    added: list[str]  # ids of models the shipped table lacks
    changed: list[str]  # ids of shipped models whose rates (or long-prompt tier) differ now
    unchanged: int  # LiteLLM's models that left the table as it was


def offline(env: Mapping[str, str]) -> bool:
    """Whether $CCSTAT_OFFLINE forbids the network: set to anything but empty, 0, false, no or off."""
    return env.get("CCSTAT_OFFLINE", "").strip().lower() not in OFFLINE_OFF


def _urlopen(request: Any, timeout: float) -> Any:
    """The one place that opens a connection. Tests replace it."""
    import urllib.request

    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - the URL is a constant https one


def fetch_litellm() -> Any:
    """LiteLLM's price list, parsed; PricesError, with a line to show, when the download fails, is too big or is not
    JSON."""
    import urllib.error
    import urllib.request

    from .. import __version__
    from ..pricing.pricing import LITELLM_URL

    request = urllib.request.Request(LITELLM_URL, headers={"User-Agent": f"ccs/{__version__}",
                                                           "Accept": "application/json"})
    try:
        with _urlopen(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_DOWNLOAD + 1)
    except urllib.error.HTTPError as error:
        raise PricesError(f"could not download {LITELLM_URL}: HTTP {error.code} {error.reason}") from None
    except urllib.error.URLError as error:
        raise PricesError(f"could not download {LITELLM_URL}: {error.reason}") from None
    except OSError as error:  # a timeout, a reset connection
        raise PricesError(f"could not download {LITELLM_URL}: {error.strerror or error}") from None
    if len(body) > MAX_DOWNLOAD:
        raise PricesError(f"the answer from {LITELLM_URL} is too big (over {MAX_DOWNLOAD // 2**20} MiB)")
    try:
        return json.loads(body)
    except ValueError:  # includes UnicodeDecodeError
        raise PricesError(f"the answer from {LITELLM_URL} is not JSON") from None


def update_prices(ctx: AppContext) -> Update:
    """Downloads LiteLLM's list and saves its first-party Claude rows as the price cache, dated today (the day of
    `ctx.now`). Nothing is saved when the network is off, the download fails or the list does not pass the checks."""
    from ..pricing import PriceTable
    from ..pricing.pricing import CACHE_NAME, LITELLM_URL, write_cache

    value = ctx.env.get("CCSTAT_OFFLINE", "")
    if offline(ctx.env):
        raise PricesError(f"CCSTAT_OFFLINE={value} is set, so ccs stat does not use the network; "
                          "unset it to update the prices")
    data = fetch_litellm()
    fetched = ctx.now.date().isoformat()
    try:
        update = PriceTable.from_litellm(data, fetched)
    except ValueError as error:
        raise PricesError(f"the price list from {LITELLM_URL} is not usable: {error}; nothing was saved") from None
    shipped = PriceTable.bundled()
    merged = shipped.merged(update)
    before = {model.id: model for model in shipped.models()}
    added = [model.id for model in merged.models() if model.id not in before]
    changed = [model.id for model in merged.models() if model.id in before and model != before[model.id]]
    path = ctx.cache_dir / CACHE_NAME
    try:
        write_cache(update, path)
    except OSError as error:
        raise PricesError(f"could not save {path}: {error.strerror or error}") from None
    return Update(fetched, str(path), added, changed, len(update.models()) - len(added) - len(changed))


def _run_update(ctx: AppContext, args: argparse.Namespace) -> int:
    result = update_prices(ctx)
    if getattr(args, "json", False):
        print(json.dumps({"fetched": result.fetched, "cache": result.cache, "added": result.added,
                          "changed": result.changed, "unchanged": result.unchanged}, indent=2))
        return 0
    print(f"Fetched LiteLLM's prices on {result.fetched}: {len(result.added)} added, {len(result.changed)} changed, "
          f"{result.unchanged} unchanged (against the prices shipped with ccs stat).")
    if result.added:
        print(f"  added: {', '.join(result.added)}")
    if result.changed:
        print(f"  changed: {', '.join(result.changed)}")
    if not result.added and not result.changed:
        print("The shipped table is already up to date: LiteLLM has no model it lacks and no other rate.")
    print(f"Saved to {result.cache}")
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

    Given the terminal `width`, it measures the table and leaves out the Notes, then the Fast and the Window column
    until what is left fits, so a number is never cut short, whatever the names and notes of the models are. `--json`
    always has everything."""
    for stage in _COLUMN_STAGES:
        built = _build_table(table, *stage)
        if width is None or _width_of(built) <= width:
            break
    return built


def _width_of(built: Table) -> int:
    """The width `built` needs for every cell to show whole: rich's own measure, at a width no table reaches."""
    import io

    from rich.console import Console
    from rich.measure import Measurement

    probe = Console(file=io.StringIO(), width=_UNBOUNDED)
    return Measurement.get(probe, probe.options, built).maximum


def _build_table(table: PriceTable, show_window: bool, show_fast: bool, show_notes: bool) -> Table:
    from rich import box
    from rich.table import Table

    out = Table(
        title="API-equivalent at list price, USD per million tokens",
        caption=f"as of {table.as_of} · US inference geo x{_number(table.geo_us)} where flagged"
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
