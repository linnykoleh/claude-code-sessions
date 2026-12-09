"""Model rows for `ccs stat models`: each model of the period's responses with its family in the price table, its cost
and share of the cost, its tokens, and how its cost splits by effort and by kind of agent (the main thread, subagents
and workflows); and the same for all models together.

Every share is of a cost at list price. A model without a price has no cost to share out: its cost is a lower bound
($X+, Money.partial), its share is unknown (None) and so are its splits ({}), and the other models' shares leave it
out, as the overview's models line does. A response that says no effort (from a Claude Code before effort levels, or
of a model without them) counts as UNKNOWN_EFFORT. The effort is the one text here that comes from a transcript
without the Dataset cleaning it, so it is cleaned here (ccs.stat.text.clean)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..text import clean
from .aggregate import Money, TokenTotals, token_totals, total_cost

if TYPE_CHECKING:
    from .dataset import Dataset, Msg

EFFORTS = ("max", "xhigh", "high", "medium", "low")  # Claude Code's effort levels, highest first
UNKNOWN_EFFORT = "unknown"  # the effort of a response that says none
AGENT_KINDS = ("main", "subagent", "workflow")
ALL_MODELS = "all models"  # the model and family of the row of all models


@dataclass(frozen=True)
class ModelRow:
    model: str  # normalized id, e.g. 'claude-opus-5-5'; ALL_MODELS on the row of all models
    family: str  # in the price table: 'opus', 'sonnet'…; 'other' when the model is not in it; ALL_MODELS for all
    cost: Money
    share: float | None  # of the cost of all models, 0–1; None without a price, or when nothing was spent
    tokens: TokenTotals
    by_effort: dict[str, float]  # effort → share of the row's cost, highest effort first, unknown last
    by_agent_kind: dict[str, float]  # 'main', 'subagent', 'workflow' → share of the row's cost, in that order
    # Both splits hold what the row's responses used, and are {} when its cost cannot be split: no price, or nothing
    # spent.


def build_models(ds: Dataset) -> list[ModelRow]:
    """A row per model of the period's responses, costliest first; ties go to more tokens, then to the id."""
    by_model: dict[str, list[Msg]] = defaultdict(list)
    for m in ds.msgs:
        by_model[m.model].append(m)
    spent = sum(m.cost for m in ds.msgs)
    rows = [_row(model, msgs[0].family, msgs, spent) for model, msgs in by_model.items()]
    return sorted(rows, key=lambda row: (-row.cost.usd, -row.tokens.total, row.model))


def models_total(ds: Dataset) -> ModelRow:
    """All the period's responses as one row, ALL_MODELS: what every model cost, its tokens and how the cost of the
    models with a price splits."""
    return _row(ALL_MODELS, ALL_MODELS, ds.msgs, sum(m.cost for m in ds.msgs))


def _row(model: str, family: str, msgs: Sequence[Msg], spent: float) -> ModelRow:
    """The row of `msgs`; `spent` is the cost of all models, which the share is of."""
    cost = total_cost(msgs)
    priced = cost.usd > 0 or not cost.partial  # nothing spent as a lower bound: only models without a price
    return ModelRow(
        model=model,
        family=family,
        cost=cost,
        share=cost.usd / spent if priced and spent > 0 else None,
        tokens=token_totals(msgs),
        by_effort=_split(msgs, cost.usd, _effort, _effort_order),
        by_agent_kind=_split(msgs, cost.usd, lambda m: m.agent_kind, _agent_order),
    )


def _split(msgs: Sequence[Msg], usd: float, key: Callable[[Msg], str],
           order: Callable[[str], tuple[int, str]]) -> dict[str, float]:
    """The share of `usd` that the responses of each `key` cost, in `order`; {} when nothing was spent."""
    if usd <= 0:
        return {}
    spent: dict[str, float] = defaultdict(float)
    for m in msgs:
        spent[key(m)] += m.cost
    return {name: spent[name] / usd for name in sorted(spent, key=order)}


def _effort(m: Msg) -> str:
    return clean(m.effort) if m.effort else UNKNOWN_EFFORT


def _effort_order(effort: str) -> tuple[int, str]:
    """Claude Code's levels from the highest down, then any other effort by name, then UNKNOWN_EFFORT."""
    if effort in EFFORTS:
        return EFFORTS.index(effort), ""
    return (len(EFFORTS) + 1, "") if effort == UNKNOWN_EFFORT else (len(EFFORTS), effort)


def _agent_order(kind: str) -> tuple[int, str]:
    return (AGENT_KINDS.index(kind), "") if kind in AGENT_KINDS else (len(AGENT_KINDS), kind)
