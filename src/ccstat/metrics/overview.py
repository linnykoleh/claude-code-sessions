"""The overview, `ccstat`: one screen of a period. Six tiles (cost, sessions, tokens, code, context, active days),
each with its values per day and, for cost and sessions, the change against the previous period; the cost of each
day and of an active day; a year of activity for the heatmap; the top projects; the models, each with its family in
the price table, and the kinds of token the money went to; the cost of fast mode; the limits; and the verdict.

The tiles' texts are formatted here, so whatever draws the overview says the same; the numbers behind them stay in
Kpi.numbers for --json. A day the transcripts do not cover has no value (None), never zero, and a period they do not
cover at all shows '—'. A trend needs a previous period the transcripts cover in full; without one it is n/a
(None). An archive with neither transcripts nor prompt history is empty, and the screen says where it looked."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import chain
from typing import TYPE_CHECKING, Any

from ..ingest.bash import categories
from ..render.export import to_jsonable
from ..render.fmt import DASH, fmt_count, fmt_int, fmt_pct, fmt_tokens, fmt_usd
from . import checks, limits
from .aggregate import (
    METRICS,
    Money,
    current_streak,
    daily_metric,
    delta_pct,
    percentile,
    session_peak_fill,
    token_totals,
    total_cost,
)
from .checks import Verdict
from .limits import LimitsSummary
from .projects import ProjectRow, build_projects

if TYPE_CHECKING:
    from .dataset import Dataset, Msg

TREND_KEYS = ("cost", "sessions")  # the tiles that compare with the previous period
SPEND_KINDS = ("output", "cache read", "cache write", "input")
TOP_PROJECTS = 5
TOP_MODELS = 3  # the models after these are 'other'
LONG_TURN = 200_000  # context tokens above which a turn counts as long
CAPTION = "cost = API-equivalent at list price"
ALL_PROJECTS = "all projects"


@dataclass(frozen=True)
class Kpi:
    """One tile. `value` heads it and `line2` is its second fact. `spark` holds a value per day of the period (None
    for a day without data), for a chart; it is empty on tiles without one. `delta` is the change against the
    previous period in percent points, None when there is none to compare with (only the TREND_KEYS tiles have
    one). `numbers` are the unformatted numbers behind the texts."""

    key: str  # cost, sessions, tokens, code, context or active_days
    title: str
    value: str
    delta: float | None
    line2: str
    spark: list[float | None]
    numbers: dict[str, float | int | bool | None] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelShare:
    model: str  # the model id without 'claude-', or 'other' for the models after the top ones
    family: str  # its family in the price table ('opus', 'sonnet'…), which picks its colour; 'other' if none
    share: float  # of the cost


@dataclass(frozen=True)
class Overview:
    title: str  # 'ccstat · <period> · <filters> · cost = API-equivalent at list price'
    empty: bool  # the archive has no transcripts and no prompt history
    kpis: list[Kpi]
    daily_cost: list[tuple[date, float | None]]  # USD on each day of the period; None: no data
    cost_per_active_day: Money | None  # the cost per day with a prompt (checks.cost_per_active_day); None: no prompt
    heatmap: dict[date, float | None]  # the metric on each day of the year; None: no data
    heatmap_metric: str
    heatmap_start: date
    heatmap_end: date
    top_projects: list[ProjectRow]
    models: list[ModelShare]  # by cost: the top 3, then 'other'
    spend_mix: list[tuple[str, float]]  # (kind of token, share of the cost), for each of SPEND_KINDS
    fast: Money | None  # what the responses in fast mode cost; None when there were none
    limits: LimitsSummary | None
    verdict: Verdict | None


def build_overview(ds: Dataset, year: Dataset, *, metric: str = "prompts", anonymize: bool = False,
                   scope: str = ALL_PROJECTS, no_advice: bool = False) -> Overview:
    """The overview of `ds`, loaded with its previous period for the trends, and the heatmap of `year` in `metric`
    (one of aggregate.METRICS). `scope` names what the filters keep, for the title; `anonymize` hides the project
    names; `no_advice` leaves out the verdict (--no-advice). The project rows read their 12 weeks from the archive,
    so build the overview before closing it."""
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}: use {', '.join(METRICS)}")
    title = f"ccstat · {ds.period.label} · {scope} · {CAPTION}"
    first, last = year.period.days()[0], year.period.days()[-1]
    if ds.coverage.transcripts is None and ds.coverage.history is None:
        return Overview(title=title, empty=True, kpis=[], daily_cost=[], cost_per_active_day=None, heatmap={},
                        heatmap_metric=metric, heatmap_start=first, heatmap_end=last, top_projects=[], models=[],
                        spend_mix=[], fast=None, limits=None, verdict=None)
    heatmap = daily_metric(year, metric)
    prompts = daily_metric(ds, "prompts")
    year_prompts = heatmap if metric == "prompts" else daily_metric(year, "prompts")
    active = {day for day, count in chain(prompts.items(), year_prompts.items()) if count}
    daily_cost = list(daily_metric(ds, "cost").items())
    return Overview(
        title=title,
        empty=False,
        kpis=_kpis(ds, daily_cost, prompts, current_streak(active, ds.period.days()[-1])),
        daily_cost=daily_cost,
        cost_per_active_day=checks.cost_per_active_day(ds),
        heatmap=heatmap,
        heatmap_metric=metric,
        heatmap_start=first,
        heatmap_end=last,
        top_projects=build_projects(ds, top=TOP_PROJECTS, anonymize=anonymize),
        models=_models(ds.msgs),
        spend_mix=_spend_mix(ds),
        fast=_fast(ds.msgs),
        limits=limits.limits_summary(ds),
        verdict=None if no_advice else checks.verdict(ds),
    )


def overview_to_json(ov: Overview) -> dict[str, Any]:
    """The --json document of the overview, but for the schema version that the export adds: the numbers of the
    screen, unrounded, with dates in ISO."""
    return to_jsonable({
        "title": ov.title,
        "empty": ov.empty,
        "kpis": ov.kpis,
        "daily_cost": [{"day": day, "usd": usd} for day, usd in ov.daily_cost],
        "cost_per_active_day": ov.cost_per_active_day,
        "heatmap": {"metric": ov.heatmap_metric, "start": ov.heatmap_start, "end": ov.heatmap_end,
                    "days": ov.heatmap},
        "top_projects": ov.top_projects,
        "models": ov.models,
        "spend_mix": [{"kind": kind, "share": share} for kind, share in ov.spend_mix],
        "fast": ov.fast,
        "limits": ov.limits,
        "verdict": ov.verdict,
    })


def _kpis(ds: Dataset, daily_cost: list[tuple[date, float | None]], prompts: dict[date, float | None],
          streak: int) -> list[Kpi]:
    previous = ds.previous
    if previous is not None and not previous.coverage.covers_period(previous.period):
        previous = None  # a trend needs the whole previous period
    found = [_cost(ds, previous, daily_cost), _sessions(ds, previous), _tokens(ds), _code(ds), _context(ds)]
    if not any(ds.coverage.covers(day) for day in ds.period.days()):
        found = [_no_data(kpi) for kpi in found]  # nothing was recorded, which is not zero
    return [*found, _active_days(prompts, streak)]


def _cost(ds: Dataset, previous: Dataset | None, daily: list[tuple[date, float | None]]) -> Kpi:
    cost = total_cost(ds.msgs)
    before = None if previous is None else total_cost(previous.msgs).usd
    return Kpi("cost", "Cost", fmt_usd(cost.usd, partial=cost.partial), delta_pct(cost.usd, before), "",
               [usd for _, usd in daily], {"usd": cost.usd, "partial": cost.partial, "previous_usd": before})


def _sessions(ds: Dataset, previous: Dataset | None) -> Kpi:
    sessions, prompts = len(ds.active_session_ids()), len(ds.prompts)
    before = None if previous is None else len(previous.active_session_ids())
    return Kpi("sessions", "Sessions", f"{fmt_int(sessions)} · {fmt_count(prompts, 'prompt')}",
               delta_pct(sessions, before), "", list(daily_metric(ds, "sessions").values()),
               {"sessions": sessions, "prompts": prompts, "previous_sessions": before})


def _tokens(ds: Dataset) -> Kpi:
    totals = token_totals(ds.msgs)
    share = totals.cache_share
    return Kpi("tokens", "Tokens", fmt_tokens(totals.total), None,
               "" if share is None else f"{fmt_pct(share)} from cache", list(daily_metric(ds, "tokens").values()),
               {"total": totals.total, "input": totals.input, "output": totals.output,
                "cache_write": totals.cache_write, "cache_read": totals.read, "cache_share": share})


def _code(ds: Dataset) -> Kpi:
    """Lines added and removed, the files created or changed, and the commits: Bash calls with a git commit among
    their commands that did not fail."""
    added = sum(e.added for e in ds.edits)
    removed = sum(e.removed for e in ds.edits)
    files = len({e.file_path for e in ds.edits if e.file_path})
    commits = sum(1 for t in ds.tools if t.is_error is False and "git_commit" in categories(t.bash_category))
    return Kpi("code", "Code", f"+{fmt_tokens(added)} -{fmt_tokens(removed)} lines", None,
               f"{fmt_count(files, 'file')} · {fmt_count(commits, 'commit')}", [],
               {"lines_added": added, "lines_removed": removed, "files": files, "commits": commits})


def _context(ds: Dataset) -> Kpi:
    """The 90th percentile of the sessions' peak context as a share of the window, and the share of main-thread
    turns whose context was above 200K tokens; a subagent works in a context of its own."""
    p90 = percentile(list(session_peak_fill(ds.msgs).values()), 90)
    turns = [m.context for m in ds.msgs if m.agent_kind == "main" and m.context is not None]
    long_share = sum(context > LONG_TURN for context in turns) / len(turns) if turns else None
    return Kpi("context", "Context", "p90 peak n/a" if p90 is None else f"p90 peak {fmt_pct(p90)} of window", None,
               "no turns in this period" if long_share is None else f"{fmt_pct(long_share)} of turns over 200K", [],
               {"peak_fill_p90": p90, "turns": len(turns), "turns_over_200k_share": long_share})


def _active_days(prompts: dict[date, float | None], streak: int) -> Kpi:
    """Days with a prompt of the days with data, the current streak, and the prompts of each day for the strip."""
    known = [count for count in prompts.values() if count is not None]
    active = sum(1 for count in known if count > 0)
    return Kpi("active_days", "Active days", f"{active} of {len(known)} · streak {streak}" if known else DASH, None,
               "", list(prompts.values()), {"active": active, "days": len(known), "streak": streak})


def _no_data(kpi: Kpi) -> Kpi:
    return replace(kpi, value=DASH, delta=None, line2="", numbers=dict.fromkeys(kpi.numbers))


def _models(msgs: Iterable[Msg]) -> list[ModelShare]:
    """Each model's share of the cost, highest first, with its family; the fourth and later ones together as
    'other'. A model without a price has no share: the cost shows that it is a lower bound."""
    spent: dict[str, float] = defaultdict(float)
    family: dict[str, str] = {}
    for m in msgs:
        spent[m.model] += m.cost
        family[m.model] = m.family
    ranked = sorted(((usd, model) for model, usd in spent.items() if usd > 0), key=lambda item: (-item[0], item[1]))
    total = sum(usd for usd, _ in ranked)
    if not total:
        return []
    shares = [ModelShare(model.removeprefix("claude-"), family[model], usd / total)
              for usd, model in ranked[:TOP_MODELS]]
    rest = sum(usd for usd, _ in ranked[TOP_MODELS:])
    return shares + ([ModelShare("other", "other", rest / total)] if rest else [])


def _spend_mix(ds: Dataset) -> list[tuple[str, float]]:
    """The shares of the cost by kind of token. Each response's cost is split in proportion to its tokens of each
    kind times the rates it paid (PriceTable.rates_for, the rates of its cost), so fast mode, long prompts and the
    US surcharge count where they were paid; web search, which is no token, is spread with the rest. Responses
    without a price are left out."""
    spent = dict.fromkeys(SPEND_KINDS, 0.0)
    for m in ds.msgs:
        if m.cost <= 0:
            continue
        rates = ds.prices.rates_for(m.model, speed=m.speed, prompt_tokens=m.input + m.read + m.cw5 + m.cw1h)
        if rates is None:
            continue
        parts = (m.output * rates.output, m.read * rates.cache_read,
                 m.cw5 * rates.cache_write_5m + m.cw1h * rates.cache_write_1h, m.input * rates.input)
        whole = sum(parts)
        if whole > 0:
            for kind, part in zip(SPEND_KINDS, parts, strict=True):
                spent[kind] += m.cost * part / whole
    total = sum(spent.values())
    return [(kind, usd / total) for kind, usd in spent.items()] if total else []


def _fast(msgs: Iterable[Msg]) -> Money | None:
    """What the responses in fast mode cost: the Dataset marks them, those of a '-fast' model id among them."""
    fast = [m for m in msgs if m.speed == "fast"]
    return total_cost(fast) if fast else None
