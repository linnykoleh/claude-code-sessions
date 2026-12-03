"""Context and cache, for `ccs stat context`: how full the sessions' context ran at its peak, how large the turns were
and how many passed 200K and 400K tokens, the compactions, the context the sessions of each project start with, the
cache hit rate of the main thread and of the agents it delegates to, and the cache rebuilt after a break with what
that cost more than a read of it.

- A turn's context is its input, cache writes and cache reads (spec §6.4). The turns are those of every thread, the
  main thread's, its subagents' and its workflow agents': spec §6.4 counts the share of all turns, and Appendix A
  measured every thread's (opus-5-5: median ≈148K, 29% over 200K). An extra iteration has no context of its own.
  turn_context counts them, the one definition for this view and for any other that shows them.
- A session's peak fill is the largest context of its main thread, since an agent works in a context of its own,
  over its model's window (Msg.window, so a 200K model past 200K ran on its 1M variant), counted in ten bins of a
  tenth of the window. The fills and their 90th percentile are the ones the overview's context tile gives
  (aggregate.session_peak_fill).
- The base context of a project is the median context of the first request of its sessions that began in the period:
  what Claude Code sends before any work, its system prompt, tools, CLAUDE.md files and MCP servers. A session that
  began before the period had its first request outside it, so it is left out.
- A compaction counts in any thread, with the trigger Claude Code gives ('auto' or 'manual'; UNKNOWN_TRIGGER when it
  gives none) and the context it had before (None when it gives none).
- The cache hit rate is cache reads over all input (input, cache writes and cache reads), for the main thread and for
  the agents apart, as check A1 takes it.
- A rebuild is check A2's (spec §6.4). cache_rebuilds finds them, for this view and for A2, by A2's rule in
  checks.toml, so the screen and the check never disagree."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import date
from operator import attrgetter
from statistics import median
from typing import TYPE_CHECKING, Any, NamedTuple

from ..render.export import to_jsonable
from .aggregate import Money, percentile, session_peak_fill, token_totals
from .projects import NO_PROJECT
from .sessions import _hidden_projects  # the names `ccs stat projects --anonymize` gives, by the same rank

if TYPE_CHECKING:
    from ..pricing import PriceTable
    from .dataset import Dataset, Msg

BINS = 10  # the sessions' peak fill in bins of a tenth of the window each
BIN_LABELS = tuple(f"{10 * n}–{10 * (n + 1)}%" for n in range(BINS))  # '0–10%' … '90–100%'
NEAR_FULL = 0.8  # the share of the window from which a bin is close to full, for the screen to mark
LONG_TURN = 200_000  # context tokens above which a turn is long, as the overview's tile counts it
LONGER_TURN = 400_000
UNKNOWN_TRIGGER = "unknown"  # a compaction whose record names no trigger
_PER_MILLION = 1_000_000


@dataclass(frozen=True)
class ContextView:
    """What `ccs stat context` shows, and what its --json carries (context_to_json), field by field."""

    label: str  # the period, e.g. 'last 30 days (Nov 3 – Dec 2)'
    empty: bool  # no response in the period: the screen says so
    sessions: int  # the sessions whose peak fill is known (their model has a window): all the bins hold
    peak_bins: list[tuple[str, int]]  # (BIN_LABELS[n], sessions) for each of the BINS bins of the peak fill
    peak_p90: float | None  # the 90th percentile of the sessions' peak fill, 0–1; None without one
    turns: int  # the turns of every thread, each with its context
    median_context: int | None  # tokens; None without turns
    p90_context: int | None
    share_over_200k: float | None  # of the turns; None without turns
    share_over_400k: float | None
    compactions: list[tuple[date, str, int | None]]  # (local day, trigger, tokens before), in time order
    base_context: list[tuple[str, int]]  # (project, median context of its sessions' first request), largest first
    cache_hit_main: float | None  # cache reads over all input of the main thread; None without input
    cache_hit_delegated: float | None  # the same of its subagents and workflow agents together
    rebuilds: int  # requests that rebuilt the cache after a break (cache_rebuilds)
    rebuild_cost: Money  # what that cost more than reading the cache; a lower bound when a model has no price
    rebuild_share: float | None  # rebuild_cost.usd over the main thread's cost, as A2 judges it; None: it cost $0


class TurnContext(NamedTuple):
    """The turns of every thread and how large their context was, under the names ContextView gives them."""

    turns: int  # the turns of every thread, each with its context
    median_context: int | None  # tokens; None without turns
    p90_context: int | None
    share_over_200k: float | None  # of the turns; None without turns
    share_over_400k: float | None


class Rebuilds(NamedTuple):
    """The cache rebuilt after breaks, as check A2 judges it."""

    times: int  # the requests that rebuilt it
    cost: Money  # what they paid more than a read of it; a lower bound when a model without a price rebuilt it
    share: float | None  # cost.usd over the main thread's cost; None when the main thread cost nothing


def build_context(ds: Dataset, *, anonymize: bool = False) -> ContextView:
    """The context view of the period of `ds`. It reads the responses and the events; with `anonymize` the prompts
    and the edits too, to name the projects as `ccs stat projects --anonymize` does (project-a, project-b… by cost).
    Build it before the archive is closed."""
    msgs = ds.msgs
    fills = session_peak_fill(msgs)
    counts = [0] * BINS
    for fill in fills.values():
        counts[min(int(fill * BINS), BINS - 1)] += 1  # a fill past the window (none so far) is in the last bin
    main = [m for m in msgs if m.agent_kind == "main"]
    turns = turn_context(msgs)
    rebuilt = cache_rebuilds(msgs, ds.prices)
    return ContextView(
        label=ds.period.label,
        empty=not msgs,
        sessions=len(fills),
        peak_bins=list(zip(BIN_LABELS, counts, strict=True)),
        peak_p90=percentile(list(fills.values()), 90),
        turns=turns.turns,
        median_context=turns.median_context,
        p90_context=turns.p90_context,
        share_over_200k=turns.share_over_200k,
        share_over_400k=turns.share_over_400k,
        compactions=[(e.day, e.name or UNKNOWN_TRIGGER, _whole(e.value)) for e in ds.events if e.kind == "compaction"],
        base_context=_base_context(ds, main, anonymize),
        cache_hit_main=token_totals(main).cache_share,
        cache_hit_delegated=token_totals(m for m in msgs if m.agent_kind != "main").cache_share,
        rebuilds=rebuilt.times,
        rebuild_cost=rebuilt.cost,
        rebuild_share=rebuilt.share,
    )


def turn_context(msgs: Iterable[Msg]) -> TurnContext:
    """The turns of every thread, the main thread's, its subagents' and its workflow agents', with the median and the
    90th percentile of their context and the shares of them above LONG_TURN and LONGER_TURN tokens. An extra
    iteration has no context of its own, so it is no turn."""
    contexts = [m.context for m in msgs if m.context is not None]
    return TurnContext(len(contexts), _whole(percentile(contexts, 50)), _whole(percentile(contexts, 90)),
                       _share_above(contexts, LONG_TURN), _share_above(contexts, LONGER_TURN))


def cache_rebuilds(msgs: Iterable[Msg], prices: PriceTable, rule: Mapping[str, Any] | None = None) -> Rebuilds:
    """The requests that rebuilt the cache after a break, by check A2's rule (spec §6.4). Each thread, a session's
    main thread or one of its agents, is timed on its own in time order, so a reply in one never cuts the pause of
    another short. A request after a pause longer than the TTL it asked for (cache_ttl; when it names none,
    rule['ttl'] in the main thread and rule['agent_ttl'] in an agent) that read less than rule['cold'] of its input
    from the cache rebuilt it, and paid cw5 × (write 5m − read) + cw1h × (write 1h − read) more than a read of it, at
    the rates of its model and speed. An extra iteration belongs to the request before it. `rule` is A2's table in
    checks.toml, read from the package when not given."""
    if rule is None:
        from .checks import load_rules  # checks imports this module: not at the top

        rule = load_rules()["checks"]["A2"]
    ttl, agent_ttl, cold = rule["ttl"], rule["agent_ttl"], rule["cold"]
    last: dict[tuple[str, str | None], float] = {}
    times, usd, partial, main_cost = 0, 0.0, False, 0.0
    for m in sorted(msgs, key=attrgetter("ts")):  # a Dataset holds them in order already, which sorts in one pass
        if m.agent_kind == "main":
            main_cost += m.cost
        if m.is_extra:
            continue
        thread = (m.session_id, m.agent_id)  # the main thread has no agent id
        before, last[thread] = last.get(thread), m.ts
        prompt = m.input + m.cw5 + m.cw1h + m.read
        lifetime = m.cache_ttl or (ttl if m.agent_kind == "main" else agent_ttl)
        if before is None or not prompt or m.ts - before <= lifetime or m.read / prompt >= cold:
            continue
        times += 1
        rates = prices.rates_for(m.model, speed=m.speed, prompt_tokens=prompt)
        if rates is None:
            partial = True
        else:
            usd += (m.cw5 * (rates.cache_write_5m - rates.cache_read)
                    + m.cw1h * (rates.cache_write_1h - rates.cache_read)) / _PER_MILLION
    return Rebuilds(times, Money(usd, partial), usd / main_cost if main_cost > 0 else None)


def context_to_json(view: ContextView) -> dict[str, Any]:
    """The --json document of the view, but for the schema version that the export adds: its fields, unrounded, with
    dates in ISO, and the bins, the compactions and the base context as rows of named fields."""
    doc = {f.name: getattr(view, f.name) for f in fields(view)}
    doc["peak_bins"] = [{"bin": label, "sessions": count} for label, count in view.peak_bins]
    doc["compactions"] = [{"day": day, "trigger": trigger, "pre_tokens": tokens}
                          for day, trigger, tokens in view.compactions]
    doc["base_context"] = base_context_rows(view)
    return to_jsonable(doc)


def base_context_rows(view: ContextView) -> list[dict[str, Any]]:
    """The base context of each project, as --json and --csv write it: {"project": …, "median_tokens": …}."""
    return [{"project": project, "median_tokens": tokens} for project, tokens in view.base_context]


def _base_context(ds: Dataset, main: list[Msg], anonymize: bool) -> list[tuple[str, int]]:
    """(project, median context of the first request of its sessions that began in the period), the largest first,
    then by name. `main` holds the main thread's responses in time order."""
    first: dict[str, int] = {}
    for m in main:
        if m.context is not None:
            first.setdefault(m.session_id, m.context)
    start = ds.period.start.timestamp()
    contexts: dict[str | None, list[int]] = defaultdict(list)
    for sid, context in first.items():
        began = ds.sessions.get(sid)
        if began is not None and began.first_ts is not None and began.first_ts >= start:
            contexts[began.project].append(context)
    hidden = _hidden_projects(ds) if anonymize else {}
    rows = [(hidden[path] if anonymize else NO_PROJECT if path is None else ds.labels.get(path, path),
             round(median(values))) for path, values in contexts.items()]
    return sorted(rows, key=lambda row: (-row[1], row[0].casefold(), row[0]))


def _share_above(turns: list[int], tokens: int) -> float | None:
    """The share of the turns whose context was above `tokens`; None without turns."""
    return sum(context > tokens for context in turns) / len(turns) if turns else None


def _whole(value: float | None) -> int | None:
    """A token count as a whole number; None for none, or for a number that is not one (NaN, infinity)."""
    return None if value is None or not math.isfinite(value) else round(value)
