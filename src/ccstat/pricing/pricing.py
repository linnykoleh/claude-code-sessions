"""The price table (`prices.json`) and the cost of one request at list price.

Rates are USD per million tokens. All five rates of a model are stored explicitly, because cache reads are
0.1x of the input rate on some models and 0.025x or 0.05x on others. `PriceTable.cost` prices one request; the
caller sums requests, because the Haiku 5.5 long-prompt tier applies to a whole request, never to a total.
`PriceTable.is_fast` and `PriceTable.rates_for` say whether a request ran in fast mode and which rates it paid, the
rules `cost` follows, so a screen that splits a cost or counts fast mode agrees with it.

This module does not import rich: the status-line hook and the ingest code load it."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
SYNTHETIC = "<synthetic>"  # Claude Code's placeholder model on lines it writes without calling the API
_PER_TOKENS = 1_000_000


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
    if len(values) != 5:
        raise ValueError(f"a rate list needs 5 numbers, got {len(values)}")
    return Rates(*(float(value) for value in values))


def _model(raw: Mapping[str, Any]) -> ModelPrice:
    long_prompt = raw.get("long_prompt")
    fast = raw.get("fast")
    return ModelPrice(
        id=raw["id"],
        display=raw["display"],
        family=raw["family"],
        context_window=int(raw["context_window"]),
        rates=_rates(raw["rates"]),
        long_prompt=(int(long_prompt[0]), _rates(long_prompt[1])) if long_prompt else None,
        fast=_rates(fast) if fast else None,
        fast_until=raw.get("fast_until"),
        geo_multiplier=bool(raw.get("geo_multiplier", False)),
    )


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
        self.as_of = as_of
        self.sources = tuple(sources)
        self.geo_us = geo_us
        self.web_search_per_request = web_search_per_request
        self._models = tuple(models)
        self._by_id = {model.id: model for model in self._models}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PriceTable:
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(f"unsupported price table schema {version!r} (expected {SCHEMA_VERSION})")
        modifiers = data.get("modifiers", {})
        return cls(
            data["as_of"],
            [_model(raw) for raw in data["models"]],
            sources=data.get("sources", ()),
            geo_us=float(modifiers.get("geo_us", 1.1)),
            web_search_per_request=float(modifiers.get("web_search_per_request", 0.01)),
        )

    @classmethod
    def load(cls, path: Path | None = None) -> PriceTable:
        """The table in `path`, else the one shipped inside the package."""
        if path is None:
            text = resources.files("ccstat.pricing").joinpath("prices.json").read_text(encoding="utf-8")
        else:
            text = Path(path).read_text(encoding="utf-8")
        return cls.from_dict(json.loads(text))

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
