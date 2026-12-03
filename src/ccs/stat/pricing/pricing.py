"""The price table (`prices.json`) and the cost of one request at list price.

Rates are USD per million tokens. All five rates of a model are stored explicitly, because cache reads are
0.1x of the input rate on some models and 0.025x or 0.05x on others. `PriceTable.cost` prices one request; the
caller sums requests, because the Haiku 5.5 long-prompt tier applies to a whole request, never to a total.
`PriceTable.is_fast` and `PriceTable.rates_for` say whether a request ran in fast mode and which rates it paid, the
rules `cost` follows, so a screen that splits a cost or counts fast mode agrees with it.

Every table, the shipped one or a file, passes the same checks: five positive rates per tier, a cache read below the
input rate, no model twice, and a ValueError in words for anything else. `PriceTable.load()` is the shipped table with
the models of the cache that `ccs stat prices update` writes on top (`PriceTable.merged`, `from_litellm`): the cache
adds the models the table lacks, and gives the rates of the ones it has only when it is newer than the table. A cache
that fails the checks is ignored with one warning. This module only reads and writes that file; the download is the
command's, so the module does not touch the network.

This module does not import rich: the status-line hook and the ingest code load it."""

from __future__ import annotations

import json
import math
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

from .. import paths

SCHEMA_VERSION = 1
SYNTHETIC = "<synthetic>"  # Claude Code's placeholder model on lines it writes without calling the API
LITELLM_URL = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
CACHE_NAME = "prices-litellm.json"  # in the cache folder: the first-party Claude rows of LiteLLM's list
_PER_TOKENS = 1_000_000
_DEFAULT_WINDOW = 200_000  # the window of a model from LiteLLM's list that does not give one


@dataclass(frozen=True, slots=True)
class Rates:
    """USD per million tokens."""

    input: float
    output: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float


@dataclass(frozen=True, slots=True)
class ModelPrice:
    id: str  # normalized id, e.g. "claude-opus-5-5"
    display: str  # e.g. "Opus 5.5"
    family: str  # 'opus' | 'sonnet' | 'haiku' | 'fable' | 'mythos' | 'legacy'
    context_window: int
    rates: Rates
    long_prompt: tuple[int, Rates] | None  # (prompt tokens above which the request pays these rates, rates)
    fast: Rates | None
    fast_until: str | None  # 'YYYY-MM-DD': the day the fast rates ended; older transcripts still carry them
    geo_multiplier: bool  # US inference geo costs `geo_us` times more (flagged per model in the data)


def _rates(values: Sequence[float]) -> Rates:
    """Five positive numbers, with a cache read below the input rate; ValueError in words otherwise."""
    if isinstance(values, str) or not isinstance(values, Sequence):
        raise ValueError(f"a rate list needs 5 numbers, got {values!r}")
    if len(values) != 5:
        raise ValueError(f"a rate list needs 5 numbers, got {len(values)}")
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"rates must be positive numbers, got {value!r}")
    rates = Rates(*(float(value) for value in values))
    if rates.cache_read >= rates.input:
        raise ValueError(f"the cache read rate ({rates.cache_read:g}) must be below the input rate ({rates.input:g})")
    return rates


def _day(value: object, what: str) -> str:
    """`value` when it is a date written YYYY-MM-DD, so that dates compare as text."""
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise ValueError(f"{what} must be a date like 2030-01-31, got {value!r}")


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} must be text, got {value!r}")
    return value


def _count(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{what} must be a positive whole number, got {value!r}")
    return value


def _model(raw: Mapping[str, Any]) -> ModelPrice:
    """The model of one entry of a price file; ValueError, naming the model, when the entry is not right."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"a model entry must be an object, got {raw!r}")
    name = raw.get("id")
    if not isinstance(name, str) or not name:
        raise ValueError(f"a model has no id: {raw!r:.80}")
    try:
        long_prompt = raw.get("long_prompt")
        if long_prompt and (isinstance(long_prompt, str) or not isinstance(long_prompt, Sequence)
                            or len(long_prompt) != 2):
            raise ValueError("long_prompt must be [threshold, rates]")
        fast = raw.get("fast")
        fast_until = raw.get("fast_until")
        return ModelPrice(
            id=name,
            display=_text(raw["display"], "display"),
            family=_text(raw["family"], "family"),
            context_window=_count(raw["context_window"], "context_window"),
            rates=_rates(raw["rates"]),
            long_prompt=(_count(long_prompt[0], "the long_prompt threshold"), _rates(long_prompt[1]))
            if long_prompt else None,
            fast=_rates(fast) if fast else None,
            fast_until=None if fast_until is None else _day(fast_until, "fast_until"),
            geo_multiplier=bool(raw.get("geo_multiplier", False)),
        )
    except KeyError as missing:
        raise ValueError(f"model {name}: {missing.args[0]} is missing") from None
    except ValueError as error:
        raise ValueError(f"model {name}: {error}") from None


def _modifier(modifiers: Mapping[str, Any], name: str, default: float) -> float:
    value = modifiers.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"modifiers.{name} must be a positive number, got {value!r}")
    return float(value)


def _rate_list(rates: Rates) -> list[float]:
    return [rates.input, rates.output, rates.cache_write_5m, rates.cache_write_1h, rates.cache_read]


# LiteLLM's names for the five rates of a model, in the order of Rates, with what an error calls each
_LITELLM_RATES = (
    ("input", "input_cost_per_token"),
    ("output", "output_cost_per_token"),
    ("5-minute cache write", "cache_creation_input_token_cost"),
    ("1-hour cache write", "cache_creation_input_token_cost_above_1hr"),
    ("cache read", "cache_read_input_token_cost"),
)
_LITELLM_TIER_START = re.compile(r"input_cost_per_token_above_(\d+)k_tokens")
_FAMILIES = ("opus", "sonnet", "haiku", "fable", "mythos")


def _per_million(value: object) -> float | None:
    """A LiteLLM cost per token as USD per million tokens, rounded so that 3.75e-06 gives 3.75; None if it is not a
    number."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return round(value * _PER_TOKENS, 6)


def _litellm_model(key: str, model_id: str, row: Mapping[str, Any]) -> ModelPrice:
    values = []
    for label, field in _LITELLM_RATES:
        rate = _per_million(row.get(field))
        if rate is None or not math.isfinite(rate) or rate <= 0:
            raise ValueError(f"LiteLLM row {key!r}: no usable {label} rate ({field} is {row.get(field)!r})")
        values.append(rate)
    try:
        rates = _rates(values)
    except ValueError as error:
        raise ValueError(f"LiteLLM row {key!r}: {error}") from None
    window = row.get("max_input_tokens")
    if isinstance(window, bool) or not isinstance(window, int | float) or not math.isfinite(window) or window < 1:
        window = _DEFAULT_WINDOW
    entry = row.get("provider_specific_entry")
    display, family = _describe(model_id)
    return ModelPrice(
        id=model_id,
        display=display,
        family=family,
        context_window=int(window),
        rates=rates,
        long_prompt=_litellm_tier(row),
        fast=None,
        fast_until=None,
        geo_multiplier=isinstance(entry, Mapping) and bool(entry.get("us")),
    )


def _litellm_tier(row: Mapping[str, Any]) -> tuple[int, Rates] | None:
    """The long-prompt tier of a LiteLLM row (the lowest threshold it has), or None when it has none or its rates are
    incomplete or invalid."""
    starts = sorted(int(match.group(1)) for name in row if (match := _LITELLM_TIER_START.fullmatch(name)))
    if not starts:
        return None
    k = starts[0]
    names = (f"input_cost_per_token_above_{k}k_tokens", f"output_cost_per_token_above_{k}k_tokens",
             f"cache_creation_input_token_cost_above_{k}k_tokens",
             f"cache_creation_input_token_cost_above_1hr_above_{k}k_tokens",
             f"cache_read_input_token_cost_above_{k}k_tokens")
    values = [_per_million(row.get(name)) for name in names]
    rates = [value for value in values if value is not None]
    if len(rates) != len(names) or k <= 0:
        return None
    try:
        return k * 1000, _rates(rates)
    except ValueError:
        return None


def _describe(model_id: str) -> tuple[str, str]:
    """(display name, family) of a model from its id alone: 'claude-opus-5-6' is 'Opus 5.6', family 'opus'; an old id
    such as 'claude-3-5-sonnet' is 'Sonnet 3.5', family 'legacy'; an id without a family word is 'other'."""
    parts = model_id.removeprefix("claude-").split("-")
    words: list[str] = []
    for part in parts:
        if part.isdigit() and words and words[-1].replace(".", "").isdigit():
            words[-1] += f".{part}"  # '5', '5' read as the version 5.5
        else:
            words.append(part)
    family = next((word for word in words if word in _FAMILIES), None)
    if family is not None:
        words.remove(family)
        words.insert(0, family)
    kind = "legacy" if parts[0].isdigit() else family or "other"
    return " ".join(word.capitalize() for word in words), kind


def cache_path(env: Mapping[str, str] = os.environ) -> Path:
    """Where `ccs stat prices update` keeps what it downloaded: prices-litellm.json in the cache folder."""
    return paths.cache_dir(env) / CACHE_NAME


def write_cache(update: PriceTable, path: Path) -> None:
    """Saves `update` (what `from_litellm` made) as the price cache at `path`, all or nothing: a table that was there
    is replaced only by a whole new file."""
    import contextlib
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(update.to_dict(), out, indent=1)
            out.write("\n")
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


class PriceTable:
    """The models and modifiers of one `prices.json`."""

    as_of: str  # the day the rates were taken from the official pricing page
    sources: tuple[str, ...]
    geo_us: float  # multiplier for `inference_geo == "us"`
    web_search_per_request: float  # USD

    def __init__(
        self,
        as_of: str,
        models: Sequence[ModelPrice],
        *,
        sources: Sequence[str] = (),
        geo_us: float = 1.1,
        web_search_per_request: float = 0.01,
    ) -> None:
        seen: set[str] = set()
        for model in models:
            if model.id in seen:
                raise ValueError(f"model {model.id} is in the price table twice")
            seen.add(model.id)
        self.as_of = as_of
        self.sources = tuple(sources)
        self.geo_us = geo_us
        self.web_search_per_request = web_search_per_request
        self._models = tuple(models)
        self._by_id = {model.id: model for model in self._models}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PriceTable:
        """The table of a price file's content; ValueError, in words, when it is not a valid one."""
        if not isinstance(data, Mapping):
            raise ValueError("a price table is a JSON object")
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(f"unsupported price table schema {version!r} (expected {SCHEMA_VERSION})")
        models = data.get("models")
        if isinstance(models, str) or not isinstance(models, Sequence):
            raise ValueError(f"models must be a list, got {models!r:.40}")
        sources = data.get("sources", ())
        if isinstance(sources, str) or not isinstance(sources, Sequence):
            raise ValueError("sources must be a list of text")
        if not all(isinstance(source, str) for source in sources):
            raise ValueError("sources must be a list of text")
        modifiers = data.get("modifiers", {})
        if not isinstance(modifiers, Mapping):
            raise ValueError("modifiers must be an object")
        return cls(
            _day(data.get("as_of"), "as_of"),
            [_model(raw) for raw in models],
            sources=sources,
            geo_us=_modifier(modifiers, "geo_us", 1.1),
            web_search_per_request=_modifier(modifiers, "web_search_per_request", 0.01),
        )

    def to_dict(self) -> dict[str, Any]:
        """The table as a price file's content, the form `from_dict` reads."""
        models = []
        for model in self._models:
            entry: dict[str, Any] = {"id": model.id, "display": model.display, "family": model.family,
                                     "context_window": model.context_window, "rates": _rate_list(model.rates)}
            if model.long_prompt:
                entry["long_prompt"] = [model.long_prompt[0], _rate_list(model.long_prompt[1])]
            if model.fast:
                entry["fast"] = _rate_list(model.fast)
            if model.fast_until:
                entry["fast_until"] = model.fast_until
            if model.geo_multiplier:
                entry["geo_multiplier"] = True
            models.append(entry)
        return {
            "schema_version": SCHEMA_VERSION,
            "as_of": self.as_of,
            "sources": list(self.sources),
            "modifiers": {"geo_us": self.geo_us, "web_search_per_request": self.web_search_per_request},
            "models": models,
        }

    @classmethod
    def bundled(cls) -> PriceTable:
        """The table shipped inside the package, without any cache."""
        text = resources.files("ccs.stat.pricing").joinpath("prices.json").read_text(encoding="utf-8")
        return cls.from_dict(json.loads(text))

    @classmethod
    def load(cls, path: Path | None = None, *, cache: Path | None = None) -> PriceTable:
        """The table in `path` alone, else the shipped one with the models of the price cache on top.

        The cache is `cache`, else prices-litellm.json in the cache folder. None there is the shipped table, as it is;
        a cache that is unreadable or fails the checks is ignored with one line on stderr."""
        if path is not None:
            return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        table = cls.bundled()
        source = Path(cache) if cache is not None else cache_path()
        try:
            update = cls.from_dict(json.loads(source.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return table
        except (OSError, ValueError) as error:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
            reason = " ".join(str(error).split()) or error.__class__.__name__
            print(f"ccs stat: ignoring the price cache {source}: {reason}; using the bundled prices", file=sys.stderr)
            return table
        return table.merged(update)

    def merged(self, update: PriceTable) -> PriceTable:
        """This table with the models of `update` on top; none is taken away.

        A model this table lacks is added. For a model it has, `update` gives the five rates, and a long-prompt tier
        if it has one, only when `update` is newer than this table (its date is later): this table was checked
        against the official pricing page on its date, and an older update must not undo that. Fast rates, geo
        multiplier, display name, family and window stay as this table has them. The table is as new as the newer of
        the two, and lists the source of `update` when anything came from it."""
        newer = update.as_of > self.as_of
        models = list(self._models)
        place = {model.id: index for index, model in enumerate(models)}
        used = False
        for model in update.models():
            index = place.get(model.id)
            if index is None:
                models.append(model)
                used = True
            elif newer:
                current = models[index]
                changed = replace(current, rates=model.rates, long_prompt=model.long_prompt or current.long_prompt)
                if changed != current:
                    models[index] = changed
                    used = True
        if not used:
            return self
        return PriceTable(max(self.as_of, update.as_of), models, sources=(*self.sources, *update.sources),
                          geo_us=self.geo_us, web_search_per_request=self.web_search_per_request)

    @classmethod
    def from_litellm(cls, data: Mapping[str, Any], fetched: str) -> PriceTable:
        """The first-party Claude rows of LiteLLM's price list (`litellm_provider == "anthropic"`) as a table dated
        `fetched`. The rows are USD per token; the table has them per million tokens.

        A model is named by its id without a date, so `claude-opus-4-5-20251101` and `claude-opus-4-5` are one
        model, and the row of the undated key wins. `-latest` aliases are left out. A row must give the five rates,
        each positive, with a cache read below the input rate: otherwise ValueError names the row, and no table
        comes out. A long-prompt tier is optional: one with a missing or invalid rate is left out. Fast rates are not
        in LiteLLM's list for first-party models, so a model that comes only from here has none."""
        if not isinstance(data, Mapping):
            raise ValueError("LiteLLM's price list is not a JSON object")
        found: dict[str, tuple[bool, ModelPrice]] = {}
        for key, row in data.items():
            if not isinstance(row, Mapping) or row.get("litellm_provider") != "anthropic":
                continue
            model_id = _parse(str(key))[0]
            if model_id.endswith("-latest"):
                continue
            undated = model_id == str(key).strip().lower()
            model = _litellm_model(str(key), model_id, row)
            if model_id not in found or (undated and not found[model_id][0]):
                found[model_id] = (undated, model)
        if not found:
            raise ValueError("LiteLLM's price list has no first-party Anthropic rows")
        source = f"LiteLLM {LITELLM_URL.rsplit('/', 1)[-1]} (first-party Claude rows, fetched {fetched})"
        return cls(_day(fetched, "the fetch date"), [model for _, model in found.values()], sources=[source])

    def normalize(self, model_id: str) -> str:
        """The table id for a model id as it appears in transcripts or on a cloud provider."""
        return _parse(model_id)[0]

    def lookup(self, model_id: str) -> ModelPrice | None:
        return self._by_id.get(self.normalize(model_id))

    def family(self, model_id: str) -> str:
        """'opus', 'sonnet', 'haiku', 'fable', 'mythos' or 'legacy'; 'other' for a model not in the table."""
        model = self.lookup(model_id)
        return model.family if model else "other"

    def context_window(self, model_id: str) -> int | None:
        model = self.lookup(model_id)
        return model.context_window if model else None

    def models(self) -> list[ModelPrice]:
        return list(self._models)

    def is_fast(self, model_id: str, speed: str | None = None) -> bool:
        """Whether a request ran in fast mode: its usage gives speed 'fast', or its model id ends in `-fast`, as
        Foundry names a model's fast mode. This holds for a model without a price or without fast rates too."""
        return speed == "fast" or _parse(model_id)[1]

    def rates_for(self, model_id: str, *, speed: str | None = None, prompt_tokens: int = 0) -> Rates | None:
        """The rates `cost` charges a request at; None when the model is not in the table.

        In fast mode (`is_fast`) a model with fast rates pays them, flat across the whole window, so no long-prompt
        tier comes on top. Otherwise a request whose prompt (`prompt_tokens`: its input, cache writes and cache
        reads) is above the model's long-prompt threshold pays the long-prompt rates, and any other the list rates."""
        model = self.lookup(model_id)
        return None if model is None else _rates_paid(model, self.is_fast(model_id, speed), prompt_tokens)

    def cost(
        self,
        model_id: str,
        *,
        input: int,
        output: int,
        cache_write_5m: int,
        cache_write_1h: int,
        cache_read: int,
        speed: str | None = None,
        geo: str | None = None,
        web_search: int = 0,
    ) -> float | None:
        """List-price cost in USD of one request (one iteration) at the rates of `rates_for`, or None when the model
        is not in the table.

        Thinking tokens are inside `output` already. `<synthetic>` costs nothing.

        `web_search` is a per-request charge, not a per-iteration one: pass it on exactly one row of a request.
        The parser gives the extra iteration rows `web_search=0`, so summing `cost` over a request's rows counts
        the charge once."""
        normalized = _parse(model_id)[0]
        if normalized == SYNTHETIC:
            return 0.0
        model = self._by_id.get(normalized)
        if model is None:
            return None

        # the rates of rates_for, without looking the model up again: cost runs once per response
        rates = _rates_paid(model, self.is_fast(model_id, speed), input + cache_read + cache_write_5m + cache_write_1h)
        tokens = (
            input * rates.input
            + output * rates.output
            + cache_write_5m * rates.cache_write_5m
            + cache_write_1h * rates.cache_write_1h
            + cache_read * rates.cache_read
        ) / _PER_TOKENS
        if geo == "us" and model.geo_multiplier:
            tokens *= self.geo_us
        return tokens + web_search * self.web_search_per_request


def _rates_paid(model: ModelPrice, fast: bool, prompt_tokens: int) -> Rates:
    """The rates of PriceTable.rates_for for a model in the table, in fast mode or not, with a prompt that long."""
    if fast and model.fast is not None:
        return model.fast
    if model.long_prompt is not None and prompt_tokens > model.long_prompt[0]:
        return model.long_prompt[1]
    return model.rates


_BRACKET_SUFFIX = re.compile(r"\[\d+m\]$")
_PROVIDER_PREFIX = re.compile(r"^([a-z-]+\.)?anthropic\.")
_VERSION_SUFFIX = re.compile(r"-v\d+(:\d+)?$")
_AT_SUFFIX = re.compile(r"@.*$")
_DATE_SUFFIX = re.compile(r"-\d{8}$")


@lru_cache(maxsize=1024)
def _parse(model_id: str) -> tuple[str, bool]:
    """(normalized id, whether the id carried a `-fast` suffix). The steps follow Claude Code's own. An archive
    holds a handful of ids across 100K responses, so each id is parsed once: the five patterns cost more than the
    rest of a request's price."""
    name = model_id.strip().lower()
    name = _BRACKET_SUFFIX.sub("", name)  # [1m], [2m]: the long-context variant has the same rates
    name = name.rsplit("/", 1)[-1]  # anthropic/claude-sonnet-4-6
    name = _PROVIDER_PREFIX.sub("", name)  # us.anthropic.claude-... (Bedrock)
    name = _VERSION_SUFFIX.sub("", name)  # -v1:0 (Bedrock)
    name = _AT_SUFFIX.sub("", name)  # @20251101 (Vertex)
    name = _DATE_SUFFIX.sub("", name)  # -20251101
    fast = name.endswith("-fast")
    return (name[: -len("-fast")] if fast else name), fast
