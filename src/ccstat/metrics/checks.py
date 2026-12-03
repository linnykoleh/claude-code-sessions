"""The checks of usage habits (spec §6.6) and the verdict the overview shows: each check's status in one of four
dimensions, the worst status with data per dimension, and the few results worth acting on first.

The checks of release 0.1.0 are L1 (limit hits) and A3 (max effort) for the limits, C1 (tests after the last edit)
and D1 (tool errors) for quality, E1 (permission prompts) for autonomy, and A0 (spend per active day), A1 (cache hit
rate) and A2 (cache rebuilt after breaks) for spend; L2 (the peaks of the windows) comes from limits.limits_checks.
Their thresholds, texts and links are in checks.toml, read from the package. A check says good, watch or fix, or
N/A when the period has less than its minimum sample. $CCSTAT_MUTE turns checks off by id (CCSTAT_MUTE=A3,D1): a
muted check does not run, and a dimension whose checks are all muted is left out of the verdict.

A result's impact is the share of the period's cost that it is about: for a watch or fix the usage where the habit
falls short, for a good result the usage the check judged. The verdict shows first the worst problem of each
dimension that has one, fix before watch and the larger impact first, up to three, so that each mark it gives has
its reason in view; strengths, the larger impact first, take the places left. A0 is a reference figure rather than a
habit: its watch comes after every other, and its good is no strength. A problem is shown only when it is about a
tenth of the usage, as /usage advises, or when the failure it counts happened five times (checks.toml sets both).
A result's title and text fit the overview's column of 36 cells: a detail that would not, such as L1's split by
window or the name of D1's MCP server, is in the advice instead."""

from __future__ import annotations

import math
import operator
import os
import tomllib
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, NamedTuple

from ..ingest.bash import categories
from ..ingest.tools import EDIT_TOOLS
from ..render.fmt import fmt_pct, fmt_usd
from . import limits
from .aggregate import Money, token_totals, total_cost

if TYPE_CHECKING:
    from .dataset import Dataset, Msg, Tool

DIMENSIONS = ("limits", "quality", "autonomy", "spend")
STATUSES = ("good", "watch", "fix", "na")
MUTE_ENV = "CCSTAT_MUTE"
TOP = 3  # the results the verdict shows first: problems, one of each dimension, then strengths
REFERENCE = frozenset({"A0"})  # reference figures, not habits: a watch ranks after every other, a good is no strength
NOT_ENOUGH = "not enough data"

Rule = Mapping[str, Any]  # a check's table in checks.toml

_SEVERITY = {"good": 0, "watch": 1, "fix": 2}
_BOUNDS: dict[str, Callable[[float, float], bool]] = {
    "below": operator.lt, "at_most": operator.le, "above": operator.gt, "at_least": operator.ge}
_PER_MILLION = 1_000_000


@dataclass(frozen=True)
class CheckResult:
    id: str  # e.g. 'A3'
    dimension: str  # 'limits' | 'quality' | 'autonomy' | 'spend'
    title: str  # what is checked, e.g. 'max effort'
    status: str  # 'good' | 'watch' | 'fix' | 'na'
    value_text: str  # what was found, e.g. '72% of usage'
    target_text: str  # what good looks like, e.g. 'under 10%'
    advice: str  # what to do about it
    impact: float  # the share of the usage (cost) the check is about, 0–1
    link: str | None  # where to read more


@dataclass(frozen=True)
class Verdict:
    dims: dict[str, str]  # dimension → the worst status with data ('na' when none has data)
    top: list[CheckResult]  # the results to show first: the worst problem of each failing dimension, then strengths
    results: list[CheckResult]  # every check that ran


def load_rules() -> dict[str, Any]:
    """The thresholds, texts and links of the checks, from checks.toml in this package."""
    return tomllib.loads(resources.files("ccstat.metrics").joinpath("checks.toml").read_text(encoding="utf-8"))


def run_checks(ds: Dataset) -> list[CheckResult]:
    """Every check that $CCSTAT_MUTE leaves on, on the facts of `ds`, in the order of the dimensions."""
    return [finding.result for finding in _findings(ds, load_rules())]


def verdict(ds: Dataset) -> Verdict | None:
    """The verdict on `ds`: the worst status with data of each dimension that has a check, and the results to show
    first. None when there is nothing to judge: no check ran, or none had enough data."""
    rules = load_rules()
    findings = _findings(ds, rules)
    results = [finding.result for finding in findings]
    if all(result.status == "na" for result in results):
        return None
    dims = {dimension: _worst(r.status for r in results if r.dimension == dimension)
            for dimension in DIMENSIONS if any(r.dimension == dimension for r in results)}
    return Verdict(dims=dims, top=_top(findings, rules["advice"]), results=results)


def cost_per_active_day(ds: Dataset) -> Money | None:
    """What the period cost per active day, a day with a prompt, as a lower bound when a model without a price was
    used; None without a prompt. A0 judges it, and the overview shows it over the cost of each day."""
    days = {p.day for p in ds.prompts}
    if not days:
        return None
    cost = total_cost(ds.msgs)
    return Money(cost.usd / len(days), cost.partial)


class _Finding(NamedTuple):
    """A check's result and what the verdict weighs besides: how many times the failure it counts happened."""

    result: CheckResult
    repeats: int = 0


class _Facts:
    """What the checks share, computed once: the active sessions, and the cost of the period and of each session."""

    def __init__(self, ds: Dataset) -> None:
        self.ds = ds
        self.sessions = ds.active_session_ids()
        self.cost = 0.0
        self.session_cost: dict[str, float] = defaultdict(float)
        for m in ds.msgs:
            self.cost += m.cost
            self.session_cost[m.session_id] += m.cost

    def enough_sessions(self, rule: Rule) -> bool:
        return len(self.sessions) >= rule["min_sessions"]

    def share(self, usd: float) -> float:
        """`usd` as a share of the period's cost; 0 when nothing was spent."""
        return min(1.0, usd / self.cost) if self.cost > 0 else 0.0

    def share_of_sessions(self, session_ids: Iterable[str]) -> float:
        """The cost of these sessions as a share of the period's cost."""
        return self.share(sum(self.session_cost.get(sid, 0.0) for sid in set(session_ids)))


def _findings(ds: Dataset, rules: Rule) -> list[_Finding]:
    """The checks that $CCSTAT_MUTE leaves on, L2 among them, in the order of the dimensions."""
    muted = _muted()
    facts = _Facts(ds)
    found = [check(facts, rules["checks"][check_id]) for check_id, check in _CHECKS.items() if check_id not in muted]
    found += [_Finding(result) for result in limits.limits_checks(ds) if result.id.upper() not in muted]
    return sorted(found, key=lambda finding: DIMENSIONS.index(finding.result.dimension))


def _muted() -> frozenset[str]:
    """The checks $CCSTAT_MUTE turns off: their ids apart by commas, in any case, such as 'A3,d1'."""
    return frozenset(part.strip().upper() for part in os.environ.get(MUTE_ENV, "").split(",") if part.strip())


def _top(findings: Sequence[_Finding], advice: Rule) -> list[CheckResult]:
    """The worst problem worth advising of each dimension, up to TOP of them, then the strengths in the places left.
    Problems rank fix before watch, a REFERENCE figure after every other watch, then the larger impact first;
    strengths, which are no REFERENCE figure, rank by the larger impact. A problem is worth advising when its impact
    reaches advice['share'] or its failure happened advice['repeats'] times. Of equals, the one earlier in the order
    of the dimensions comes first."""
    problems = sorted((f.result for f in findings if f.result.status in ("fix", "watch")
                       and (f.result.impact >= advice["share"] or f.repeats >= advice["repeats"])),
                      key=lambda result: (-_SEVERITY[result.status], result.id in REFERENCE, -result.impact))
    worst: dict[str, CheckResult] = {}
    for result in problems:  # in rank order, so a dimension keeps its first
        worst.setdefault(result.dimension, result)
    shown = list(worst.values())[:TOP]
    strengths = sorted((f.result for f in findings if f.result.status == "good" and f.result.id not in REFERENCE),
                       key=lambda result: -result.impact)
    return shown + strengths[:TOP - len(shown)]


# The checks. Each takes the shared facts and its table of checks.toml.


def _limit_hits(facts: _Facts, rule: Rule) -> _Finding:
    """L1: requests refused (429) because a window of the plan was full, per week of the period's days that the
    transcripts cover; the advice heads with the 5-hour and the weekly window apart ('5h 6.2, weekly 1.5: …'). Good
    only without a refusal: one refusal in a long period is a rate that rounds to none, and still a watch. Impact:
    the sessions that were refused."""
    ds = facts.ds
    days = sum(1 for day in ds.period.days() if ds.coverage.covers(day))
    if not days or not facts.enough_sessions(rule):
        return _not_enough("L1", rule)
    hits = [e for e in ds.events if e.kind == "api_error" and e.value == limits.REFUSED]
    if not hits:
        return _judged("L1", rule, "good", "none", short=0.0, scope=0.0)
    weeks = days / 7
    found = len(hits) / weeks
    shown, text = _rate(found)
    named = [limits.window_of(e.detail) for e in hits]
    windows = (("5h", named.count(limits.FIVE_HOUR) / weeks), ("weekly", named.count(limits.SEVEN_DAY) / weeks))
    split = ", ".join(f"{label} {_rate(per_week)[1]}" for label, per_week in windows if per_week)
    refused = facts.share_of_sessions(e.session_id for e in hits)
    return _judged("L1", rule, _worst(("watch", _status(shown, rule))), f"{text} a week", short=refused,
                   scope=refused, repeats=len(hits), advice=f"{split}: {rule['advice']}" if split else None)


def _max_effort(facts: _Facts, rule: Rule) -> _Finding:
    """A3: the share of the period's cost spent at max effort. A reply that says no effort (from a Claude Code
    before effort levels, or of a model without them) is usage below max; N/A when no reply says its effort. A
    good result is about the replies that say it."""
    stated = [m for m in facts.ds.msgs if m.effort is not None]
    if not facts.enough_sessions(rule) or not stated or facts.cost <= 0:
        return _not_enough("A3", rule)
    at_max = sum(m.cost for m in stated if m.effort == rule["effort"])
    found = at_max / facts.cost
    shown, text = _share(found)
    return _judged("A3", rule, _status(shown, rule), f"{text} of usage", short=facts.share(at_max),
                   scope=facts.share(sum(m.cost for m in stated)))


def _checked_edits(facts: _Facts, rule: Rule) -> _Finding:
    """C1: the share of the sessions that edit code in which a test, lint or build ran after the last edit of code.
    The edits and commands of a session's agents count as the session's; a command that was refused never ran."""
    extensions, kinds = frozenset(rule["code_extensions"]), frozenset(rule["kinds"])
    last_edit: dict[str, float] = {}
    for e in facts.ds.edits:  # in time order, so the last one stays
        if e.file_path and PurePath(e.file_path).suffix.lower() in extensions:
            last_edit[e.session_id] = e.ts
    if len(last_edit) < rule["min_sessions"]:
        return _not_enough("C1", rule)
    checked = {t.session_id for t in facts.ds.tools
               if t.denial_kind is None and kinds & categories(t.bash_category)
               and t.ts >= last_edit.get(t.session_id, math.inf)}
    unchecked = last_edit.keys() - checked
    found = len(checked) / len(last_edit)
    shown, text = _share(found)
    return _judged("C1", rule, _status(shown, rule), text,
                   short=facts.share_of_sessions(unchecked), scope=facts.share_of_sessions(last_edit),
                   repeats=len(unchecked))


class _Part(NamedTuple):
    """What D1 judges apart: the edits, or the calls of one MCP server."""

    label: str  # 'edits', or the name of the server
    calls: list[Tool]
    failed: list[Tool]
    rate: float  # unrounded
    text: str  # e.g. 'edits 2.3%', or 'MCP 12%' for a server: its name, which can be long, is in the advice
    status: str
    advice: str


def _part(label: str, calls: list[Tool], rule: Rule, *, server: bool = False) -> _Part:
    failed = [t for t in calls if t.is_error]
    rate = len(failed) / len(calls)
    shown, text = _share(rate)
    name, advice = ("MCP", rule["advice"].format(server=label)) if server else (label, rule["advice"])
    return _Part(label, calls, failed, rate, f"{name} {text}", _status(shown, rule), advice)


def _tool_errors(facts: _Facts, rule: Rule) -> _Finding:
    """D1: the share of the calls that failed, of the edits (Edit, Write, MultiEdit, NotebookEdit) and of each MCP
    server, among the calls that ran: a call that was refused never ran, and one without a result has no outcome.
    Each part needs its own sample. The status is the worst part's and so is the advice, the edits' first; the text
    gives the edits and the MCP server that fails most ('edits 2.3%, MCP 12%'), and a server's advice names it
    ('check github in /mcp…')."""
    ran = [t for t in facts.ds.tools if t.is_error is not None and t.denial_kind is None]
    edits = [t for t in ran if t.tool in EDIT_TOOLS]
    servers: dict[str, list[Tool]] = defaultdict(list)
    for t in ran:
        if t.mcp_server:
            servers[t.mcp_server].append(t)
    edit_part = [_part("edits", edits, rule["edits"])] if len(edits) >= rule["edits"]["min_calls"] else []
    mcp = sorted((_part(server, calls, rule["mcp"], server=True) for server, calls in servers.items()
                  if len(calls) >= rule["mcp"]["min_calls"]), key=lambda part: (-part.rate, part.label))
    parts = edit_part + mcp
    if not parts:
        return _not_enough("D1", rule)
    text = ", ".join(part.text for part in edit_part + mcp[:1])
    status = _worst(part.status for part in parts)
    worst = [part for part in parts if part.status == status]
    failed = [t for part in worst for t in part.failed]
    return _judged("D1", rule, status, text, short=facts.share_of_sessions(t.session_id for t in failed),
                   scope=facts.share_of_sessions(t.session_id for part in parts for t in part.calls),
                   repeats=len(failed), advice=worst[0].advice)


def _permission_prompts(facts: _Facts, rule: Rule) -> _Finding:
    """E1: tool calls that the person allowed or refused by hand, or that auto mode blocked, per 100 tool calls."""
    calls = facts.ds.tools
    if len(calls) < rule["min_calls"]:
        return _not_enough("E1", rule)
    sources, denials = frozenset(rule["sources"]), frozenset(rule["denials"])
    stopped = [t for t in calls if t.decision_source in sources or t.denial_kind in denials]
    found = 100 * len(stopped) / len(calls)
    shown, text = _rate(found)
    return _judged("E1", rule, _status(shown, rule), f"{text} in 100 calls",
                   short=facts.share_of_sessions(t.session_id for t in stopped),
                   scope=facts.share_of_sessions(t.session_id for t in calls), repeats=len(stopped))


def _spend_per_day(facts: _Facts, rule: Rule) -> _Finding:
    """A0: dollars per active day (cost_per_active_day) against what Claude Code's docs say people spend. A large
    spend alone is no fault, so it never gives fix, whatever the rules say. It is a REFERENCE figure, no habit: its
    watch ranks after every other and its good is no strength. Its impact is all of the usage on a watch and none on
    a good result."""
    spent = cost_per_active_day(facts.ds)
    if spent is None or not facts.enough_sessions(rule):
        return _not_enough("A0", rule)
    shown = round(spent.usd, 2)  # cents, as fmt_usd shows them below $100, where the threshold lies
    status = "good" if _passes(shown, rule["good"]) else "watch"
    return _judged("A0", rule, status, fmt_usd(shown, partial=spent.partial), short=1.0, scope=0.0)


def _cache_hits(facts: _Facts, rule: Rule) -> _Finding:
    """A1: cache reads as a share of all input, apart for the main thread and for the agents it delegates to
    (subagents and workflows), each when it has enough replies; the status is the worse of the two."""
    if not facts.enough_sessions(rule):
        return _not_enough("A1", rule)
    threads: dict[str, list[Msg]] = {"main": [], "agents": []}
    for m in facts.ds.msgs:
        threads["main" if m.agent_kind == "main" else "agents"].append(m)
    parts = []  # (its text, status, cost)
    for label, msgs in threads.items():
        found = token_totals(msgs).cache_share
        if found is not None and sum(not m.is_extra for m in msgs) >= rule["min_responses"]:
            shown, text = _share(found)
            parts.append((f"{label} {text}", _status(shown, rule), sum(m.cost for m in msgs)))
    if not parts:
        return _not_enough("A1", rule)
    status = _worst(part_status for _, part_status, _ in parts)
    return _judged("A1", rule, status, ", ".join(text for text, _, _ in parts),
                   short=facts.share(sum(cost for _, part_status, cost in parts if part_status == status)),
                   scope=facts.share(sum(cost for *_, cost in parts)))


def _cache_rebuilds(facts: _Facts, rule: Rule) -> _Finding:
    """A2: what the threads paid to write their cache again after a pause longer than the TTL their request asked
    for, as a share of the main thread's cost. A thread is a session's main thread or one of its agents, each timed
    on its own, so a reply in one never cuts the pause of another short. A request that names no TTL keeps
    rule['ttl'] in the main thread and rule['agent_ttl'] in an agent. A request after such a pause that read less
    than rule['cold'] of its input from the cache rebuilt it, at its write rates less its read rate. Every thread
    is judged, so a good result is about all of the usage."""
    if not facts.enough_sessions(rule):
        return _not_enough("A2", rule)
    main_cost = sum(m.cost for m in facts.ds.msgs if m.agent_kind == "main")
    if main_cost <= 0:
        return _not_enough("A2", rule)
    last: dict[tuple[str, str | None], float] = {}
    rebuilt, times = 0.0, 0
    for m in facts.ds.msgs:  # in time order
        if m.is_extra:  # an extra iteration belongs to the request before it
            continue
        thread = (m.session_id, m.agent_id)  # the main thread has no agent id
        before, last[thread] = last.get(thread), m.ts
        prompt = m.input + m.cw5 + m.cw1h + m.read
        ttl = m.cache_ttl or (rule["ttl"] if m.agent_kind == "main" else rule["agent_ttl"])
        if before is None or not prompt or m.ts - before <= ttl or m.read / prompt >= rule["cold"]:
            continue
        times += 1
        rates = facts.ds.prices.rates_for(m.model, speed=m.speed, prompt_tokens=prompt)
        if rates is not None:
            rebuilt += (m.cw5 * (rates.cache_write_5m - rates.cache_read)
                        + m.cw1h * (rates.cache_write_1h - rates.cache_read)) / _PER_MILLION
    found = rebuilt / main_cost
    shown, text = _share(found)
    return _judged("A2", rule, _status(shown, rule), text, short=facts.share(rebuilt), scope=1.0,
                   repeats=times)


_CHECKS: dict[str, Callable[[_Facts, Rule], _Finding]] = {
    "L1": _limit_hits, "A3": _max_effort, "C1": _checked_edits, "D1": _tool_errors, "E1": _permission_prompts,
    "A0": _spend_per_day, "A1": _cache_hits, "A2": _cache_rebuilds,
}


# Statuses and texts


def _passes(value: float, bound: Mapping[str, float] | None) -> bool:
    """Whether `value` passes a bound of the rules, such as {'below': 0.1}; no bound passes nothing."""
    if not bound:
        return False
    ((name, limit),) = bound.items()
    return _BOUNDS[name](value, limit)


def _status(value: float, rule: Rule) -> str:
    """good when `value` passes the rule's `good` bound, fix when it passes its `fix` bound, watch in between."""
    if _passes(value, rule["good"]):
        return "good"
    return "fix" if _passes(value, rule.get("fix")) else "watch"


def _worst(statuses: Iterable[str]) -> str:
    """The worst status with data, fix before watch before good; na when none has data."""
    known = [status for status in statuses if status != "na"]
    return max(known, key=_SEVERITY.__getitem__) if known else "na"


def _judged(check: str, rule: Rule, status: str, text: str, *, short: float, scope: float, repeats: int = 0,
            advice: str | None = None) -> _Finding:
    """A result with data. Its impact is `short`, the share of the cost where the habit falls short, on a watch or
    fix, and `scope`, the share the check judged, on a good result, which shows the rule's strength instead of
    advice."""
    good = status == "good"
    return _Finding(CheckResult(
        id=check, dimension=rule["dimension"], title=rule["title"], status=status, value_text=text,
        target_text=rule["target"], advice=rule["strength"] if good else advice or rule["advice"],
        impact=scope if good else short, link=rule.get("link")), repeats)


def _not_enough(check: str, rule: Rule) -> _Finding:
    return _Finding(CheckResult(
        id=check, dimension=rule["dimension"], title=rule["title"], status="na", value_text=NOT_ENOUGH,
        target_text=rule["target"], advice="", impact=0.0, link=rule.get("link")))


def _share(share: float) -> tuple[float, str]:
    """(the share as shown, its text): a decimal below 10%, where the thresholds lie close together ('0%', '3.3%',
    '45%'). The checks judge the number as shown, so a status never disagrees with its text: 0.8997 shows as 90%
    and passes 'at least 90%'."""
    digits = 1 if 0 < share < 0.0995 else 0
    shown = round(share, digits + 2)
    return shown, fmt_pct(shown, digits)


def _rate(rate: float) -> tuple[float, str]:
    """(the rate as shown, its text): '0', '<0.1', '0.8', '14'. Judged as shown, as _share's. A rate above zero
    never shows as zero: below 0.05 it shows as '<0.1' and is judged unrounded, never as zero."""
    if rate == 0:
        return 0.0, "0"
    if rate < 0.05:
        return rate, "<0.1"
    if rate < 9.95:
        shown = round(rate, 1)
        return shown, f"{shown:.1f}"
    return float(round(rate)), f"{round(rate)}"
