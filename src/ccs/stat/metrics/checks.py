"""The checks of usage habits (spec §6.6): the verdict the overview shows and the report of `ccs stat habits`. Each
check's status in one of four dimensions, the worst status with data per dimension, the results worth acting on
first, each dimension against the previous period, and two figures for information.

The checks run in the order of checks.toml, a dimension's together: L1 (limit hits), A3 (max effort), L2 (the
peaks of the windows, from limits.limits_checks), A5 (the model of the delegated agents), A6 (the size of workflow
runs) and B1 (the main thread's cost on turns over 400K) for the limits; C1 (tests after the last edit), D1 (tool
errors), D2 (hook failures) and B3 (the lines of CLAUDE.md and AGENTS.md) for quality; E1 (permission prompts) and
C3 (interruptions) for autonomy; A0 (spend per active day), A1 (cache hit rate) and A2 (cache rebuilt after breaks)
for spend. F1 (the rhythm of the work) and F2 (parallel sessions) are figures for information: no status, never in
the verdict. The thresholds, texts and links are in checks.toml, read from the package. A check says good, watch or
fix, or N/A when the period has less than its minimum sample or nothing for it to judge. $CCSTAT_MUTE turns checks
and figures off by id (CCSTAT_MUTE=A3,D1,F2): a muted check does not run, and a dimension whose checks are all muted
is left out of the verdict.

B3 alone reads files beside the archive: the CLAUDE.md and AGENTS.md of the folders the period's sessions began in,
and of Claude Code's own folder (paths.config_dir unless one is given). It counts their lines and keeps nothing else
of them; a file that is missing, no regular file or cannot be read is skipped.

A result's impact is the share of the period's cost that it is about: for a watch or fix the usage where the habit
falls short, for a good result the usage the check judged; a good result that says only that no failure was seen
(L1, D2) is about no usage in particular. The verdict shows first the worst problem of each dimension that has one,
fix before watch and the larger impact first, up to three, so that each mark it gives has its reason in view;
strengths, the larger impact first, take the places left. A0 is a reference figure rather than a habit: its watch
comes after every other, and its good is no strength. A problem is shown only when it is about a tenth of the usage,
as /usage advises, or when the failure it counts happened five times (checks.toml sets both). A result's title and
text fit the overview's column of 36 cells: a detail that would not, such as L1's split by window or the name of
D1's MCP server, is in the advice instead.

`ccs stat habits` takes the whole report from build_habits: up to three strengths, the larger impact first; up to three
opportunities, the problems worth advising with the worst of each failing dimension first, then the others by the
same rank; each dimension against the previous period of equal length when the transcripts cover all of it, and
only where both periods have a status with data; every check; and F1 and F2. --no-advice leaves out the strengths,
the opportunities and every advice."""

from __future__ import annotations

import math
import operator
import os
import tomllib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from importlib import resources
from itertools import chain, pairwise
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, NamedTuple

from .. import paths
from ..ingest.bash import categories
from ..ingest.tools import EDIT_TOOLS
from ..render.fmt import fmt_count, fmt_int, fmt_pct, fmt_tokens, fmt_usd
from . import limits
from .aggregate import Money, active_spans, session_streams, token_totals, total_cost
from .context import LONGER_TURN, cache_rebuilds
from .timeview import build_time
from .tools import UNKNOWN, build_tools

if TYPE_CHECKING:
    from .dataset import Dataset, Msg, Tool

DIMENSIONS = ("limits", "quality", "autonomy", "spend")
STATUSES = ("good", "watch", "fix", "na")
TRENDS = ("better", "same", "worse")
MUTE_ENV = "CCSTAT_MUTE"
TOP = 3  # the results the verdict shows first, and the strengths and opportunities of `ccs stat habits`
REFERENCE = frozenset({"A0"})  # reference figures, not habits: a watch ranks after every other, a good is no strength
NOT_ENOUGH = "not enough data"
NO_FILES = "none found"  # B3's text when no file of checks.toml's list is there
NO_RUNS = "no workflow run"  # A6's text without a workflow run in the period

Rule = Mapping[str, Any]  # a check's table in checks.toml

_SEVERITY = {"good": 0, "watch": 1, "fix": 2}
_BOUNDS: dict[str, Callable[[float, float], bool]] = {
    "below": operator.lt, "at_most": operator.le, "above": operator.gt, "at_least": operator.ge}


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


@dataclass(frozen=True)
class Info:
    """A figure for information alone (F1, F2): no status, never in the verdict."""

    id: str  # 'F1'
    title: str  # 'work rhythm'
    value_text: str  # what was found
    advice: str  # a pointer or a hint; '' under --no-advice
    link: str | None  # where to read more


@dataclass(frozen=True)
class DimensionTrend:
    """A dimension of the habits now and in the previous period of equal length."""

    dimension: str
    status: str  # the worst status with data now, 'na' when no check of it has data
    previous: str | None  # the same in the previous period; None when the transcripts do not cover all of it
    trend: str | None  # 'better', 'same' or 'worse'; None without a previous status, or when either is 'na'


@dataclass(frozen=True)
class HabitsView:
    """What `ccs stat habits` shows, and what its --json carries, field by field."""

    label: str  # the period, e.g. 'last 30 days (Nov 3 – Dec 2)'
    empty: bool  # no response and no prompt in the period: the screen says so
    previous_label: str  # the previous period, e.g. 'previous 30 days (Oct 4 – Nov 2)'
    covered: bool  # the transcripts cover all of the previous period, so the dimensions have a trend
    advice: bool  # False under --no-advice: no strengths, no opportunities and no advice in the results
    dimensions: list[DimensionTrend]  # in the order of DIMENSIONS, those with a check that is not muted
    strengths: list[CheckResult]  # good results, the larger impact first; at most TOP
    opportunities: list[CheckResult]  # problems worth advising, the worst of each failing dimension first; at most TOP
    results: list[CheckResult]  # every check that ran, in the order of checks.toml
    info: list[Info]  # F1 and F2, unless muted


def load_rules() -> dict[str, Any]:
    """The thresholds, texts and links of the checks, from checks.toml in this package."""
    return tomllib.loads(resources.files("ccs.stat.metrics").joinpath("checks.toml").read_text(encoding="utf-8"))


def run_checks(ds: Dataset, *, config_dir: Path | None = None) -> list[CheckResult]:
    """Every check that $CCSTAT_MUTE leaves on, on the facts of `ds`, in the order of checks.toml. B3 reads the files
    of `config_dir`, Claude Code's folder, which is paths.config_dir() when not given."""
    return [finding.result for finding in _findings(ds, load_rules(), config_dir)]


def run_info(ds: Dataset) -> list[Info]:
    """The figures for information that $CCSTAT_MUTE leaves on, F1 and F2, in the order of checks.toml."""
    muted = _muted()
    return [_INFO[figure](ds, rule) for figure, rule in load_rules()["info"].items() if figure not in muted]


def verdict(ds: Dataset, *, config_dir: Path | None = None) -> Verdict | None:
    """The verdict on `ds`: the worst status with data of each dimension that has a check, and the results to show
    first. None when there is nothing to judge: no check ran, or none had enough data."""
    rules = load_rules()
    findings = _findings(ds, rules, config_dir)
    results = [finding.result for finding in findings]
    if all(result.status == "na" for result in results):
        return None
    return Verdict(dims=_dims(results), top=_top(findings, rules["advice"]), results=results)


def build_habits(ds: Dataset, *, config_dir: Path | None = None, no_advice: bool = False) -> HabitsView:
    """The report of `ccs stat habits` on `ds`, loaded with its previous period for the trend. Reads the tables the
    checks need, so build it before the archive is closed. B3 reads the files of `config_dir` (paths.config_dir()
    when not given); `no_advice` leaves out the strengths, the opportunities and every advice."""
    rules = load_rules()
    findings = _findings(ds, rules, config_dir)
    results = [finding.result for finding in findings]
    previous = ds.previous
    covered = previous is not None and previous.coverage.covers_period(previous.period)
    before = _dims(finding.result for finding in _findings(previous, rules, config_dir)) if covered else {}
    dimensions = [DimensionTrend(dimension, status, before.get(dimension) if covered else None,
                                 _trend(status, before.get(dimension)))
                  for dimension, status in _dims(results).items()]
    info = run_info(ds)
    strengths, opportunities = _strengths(findings)[:TOP], _opportunities(findings, rules["advice"])
    if no_advice:
        strengths, opportunities = [], []
        results = [replace(result, advice="") for result in results]
        info = [replace(figure, advice="") for figure in info]
    return HabitsView(label=ds.period.label, empty=not ds.msgs and not ds.prompts,
                      previous_label=ds.period.previous().label, covered=covered, advice=not no_advice,
                      dimensions=dimensions, strengths=strengths, opportunities=opportunities, results=results,
                      info=info)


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
    """What the checks share, computed once: the active sessions, the cost of the period and of each session, and
    Claude Code's folder for B3."""

    def __init__(self, ds: Dataset, config_dir: Path) -> None:
        self.ds = ds
        self.config_dir = config_dir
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


def _findings(ds: Dataset, rules: Rule, config_dir: Path | None) -> list[_Finding]:
    """The checks that $CCSTAT_MUTE leaves on, in the order of checks.toml, which keeps each dimension's together."""
    muted = _muted()
    facts = _Facts(ds, paths.config_dir() if config_dir is None else config_dir)
    found = [_CHECKS[check](facts, rule) for check, rule in rules["checks"].items() if check not in muted]
    return sorted(found, key=lambda finding: DIMENSIONS.index(finding.result.dimension))


def _muted() -> frozenset[str]:
    """The checks $CCSTAT_MUTE turns off: their ids apart by commas, in any case, such as 'A3,d1'."""
    return frozenset(part.strip().upper() for part in os.environ.get(MUTE_ENV, "").split(",") if part.strip())


def _dims(results: Iterable[CheckResult]) -> dict[str, str]:
    """The worst status with data of each dimension that has a check, in the order of DIMENSIONS."""
    results = list(results)
    return {dimension: _worst(r.status for r in results if r.dimension == dimension)
            for dimension in DIMENSIONS if any(r.dimension == dimension for r in results)}


def _trend(now: str, before: str | None) -> str | None:
    """'better', 'same' or 'worse' from `before` to `now`; None when either has no status with data."""
    if before is None or "na" in (now, before):
        return None
    return TRENDS[1 + (_SEVERITY[now] > _SEVERITY[before]) - (_SEVERITY[now] < _SEVERITY[before])]


def _problems(findings: Sequence[_Finding], advice: Rule) -> list[CheckResult]:
    """The problems worth advising, the first first: fix before watch, a REFERENCE figure after every other watch,
    then the larger impact; of equals, the one earlier in the order of the checks. A problem is worth advising when
    its impact reaches advice['share'] or its failure happened advice['repeats'] times."""
    return sorted((f.result for f in findings if f.result.status in ("fix", "watch")
                   and (f.result.impact >= advice["share"] or f.repeats >= advice["repeats"])),
                  key=lambda result: (-_SEVERITY[result.status], result.id in REFERENCE, -result.impact))


def _worst_of_each_dimension(problems: Sequence[CheckResult]) -> list[CheckResult]:
    """The first of `problems` in each dimension, in their order."""
    worst: dict[str, CheckResult] = {}
    for result in problems:  # in rank order, so a dimension keeps its first
        worst.setdefault(result.dimension, result)
    return list(worst.values())


def _strengths(findings: Sequence[_Finding]) -> list[CheckResult]:
    """The good results that are no REFERENCE figure, the larger impact first; of equals, the earlier check."""
    return sorted((f.result for f in findings if f.result.status == "good" and f.result.id not in REFERENCE),
                  key=lambda result: -result.impact)


def _top(findings: Sequence[_Finding], advice: Rule) -> list[CheckResult]:
    """The worst problem worth advising of each dimension, up to TOP of them, then the strengths in the places
    left."""
    shown = _worst_of_each_dimension(_problems(findings, advice))[:TOP]
    return shown + _strengths(findings)[:TOP - len(shown)]


def _opportunities(findings: Sequence[_Finding], advice: Rule) -> list[CheckResult]:
    """Up to TOP problems worth advising: the worst of each failing dimension first, then the others, each part in
    the rank of _problems."""
    problems = _problems(findings, advice)
    first = _worst_of_each_dimension(problems)
    return (first + [result for result in problems if result not in first])[:TOP]


# The checks. Each takes the shared facts and its table of checks.toml.


def _limit_hits(facts: _Facts, rule: Rule) -> _Finding:
    """L1: requests refused (429) because a window of the plan was full, per week of the period's days that the
    transcripts cover; the advice heads with the 5-hour and the weekly window apart ('5h 6.2, weekly 1.5: …'). Good
    only without a refusal: one refusal in a long period is a rate that rounds to none, and still a watch. Impact:
    the sessions that were refused."""
    ds = facts.ds
    days = _covered_days(ds)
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


def _window_peaks(facts: _Facts, rule: Rule) -> _Finding:
    """L2, which limits.limits_checks judges on the status line's snapshots."""
    (result,) = limits.limits_checks(facts.ds)
    return _Finding(result)


def _delegated_model(facts: _Facts, rule: Rule) -> _Finding:
    """A5: the share of the delegated usage, the cost of the subagents and the workflow agents, spent on a model of
    rule['families'], the top tier. Judged once the agents spend rule['judge_from'] of the period's cost: below it,
    their model matters little, and the result is N/A with the agents' share as its text. Impact: the agents' usage
    on the top tier on a watch or fix, all of the agents' usage on a good result."""
    if not facts.enough_sessions(rule) or facts.cost <= 0:
        return _not_enough("A5", rule)
    families = frozenset(rule["families"])
    spent = top = 0.0
    for m in facts.ds.msgs:
        if m.agent_kind != "main":
            spent += m.cost
            top += m.cost if m.family in families else 0.0
    shown, text = _share(spent / facts.cost)
    if spent <= 0 or shown < rule["judge_from"]:
        return _not_enough("A5", rule, f"agents {text} of usage")
    shown, text = _share(top / spent)
    return _judged("A5", rule, _status(shown, rule), f"{text} top tier", short=facts.share(top),
                   scope=facts.share(spent))


def _workflow_size(facts: _Facts, rule: Rule) -> _Finding:
    """A6: the workflow runs with more than rule['agents'] agents or more than rule['tokens'] tokens, per 30 days of
    the period's days that the transcripts cover, or as they are counted when those are fewer than 30, so that one
    run in a first week is one and not four. The runs and their agents are those of ccs stat tools (the responses
    of one run id, the distinct agents that answered). Their tokens are input, output and cache writes: Claude Code
    warns of a run whose token total passes 1.5M (workflows#cost) without saying how it counts, and an agent reads
    its context back from the cache on every request, so the cache reads that ccs stat tools counts among the five
    kinds would make almost every run large. N/A without a run. Good only without a large run, as L1 is without a
    refusal; the advice heads with the runs over each line ('2 over 25 agents, 1 over 1.5M tokens: …'). Impact: the
    cost of the large runs on a watch or fix, of every run on a good result."""
    days = _covered_days(facts.ds)
    if not days or not facts.enough_sessions(rule):
        return _not_enough("A6", rule)
    runs = build_tools(facts.ds).workflows
    if not runs:
        return _not_enough("A6", rule, NO_RUNS)
    added: Counter[str | None] = Counter()  # run id → the input, output and cache writes of its responses
    for m in facts.ds.msgs:
        if m.agent_kind == "workflow":
            added[m.run_id] += m.input + m.output + m.cw5 + m.cw1h
    many = [run for run in runs if run.agents > rule["agents"]]
    heavy = [run for run in runs if added[run.run_id] > rule["tokens"]]
    large = [run for run in runs if run.agents > rule["agents"] or added[run.run_id] > rule["tokens"]]
    every = facts.share(sum(run.cost.usd for run in runs))
    if not large:
        return _judged("A6", rule, "good", f"{fmt_count(len(runs), 'run')}, none large", short=0.0, scope=every)
    shown, text = _rate(len(large) / (max(days, 30) / 30))
    split = ", ".join(f"{len(over)} over {line}" for over, line in (
        (many, f"{rule['agents']} agents"), (heavy, f"{fmt_tokens(rule['tokens'])} tokens")) if over)
    return _judged("A6", rule, _worst(("watch", _status(shown, rule))), f"{text} large in 30 days",
                   short=facts.share(sum(run.cost.usd for run in large)), scope=every, repeats=len(large),
                   advice=f"{split}: {rule['advice']}")


def _long_turns(facts: _Facts, rule: Rule) -> _Finding:
    """B1: the share of the main thread's cost spent on turns whose context was over context.LONGER_TURN tokens, the
    turns over 400K that ccs stat context counts. An extra iteration of a response has no context of its own and counts
    with its turn, the response before it in its session's main thread. Agents work in contexts of their own and are
    left out. N/A when the main thread cost nothing. Impact: the cost of the long turns on a watch or fix, the main
    thread's on a good result."""
    if not facts.enough_sessions(rule):
        return _not_enough("B1", rule)
    main = long = 0.0
    in_long: dict[str, bool] = {}  # session → whether its last turn was long; the Dataset holds them in time order
    for m in facts.ds.msgs:
        if m.agent_kind != "main":
            continue
        if not m.is_extra:
            in_long[m.session_id] = m.context is not None and m.context > LONGER_TURN
        main += m.cost
        long += m.cost if in_long.get(m.session_id, False) else 0.0
    if main <= 0:
        return _not_enough("B1", rule)
    shown, text = _share(long / main)
    return _judged("B1", rule, _status(shown, rule), f"{text} of main thread", short=facts.share(long),
                   scope=facts.share(main))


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


def _hook_failures(facts: _Facts, rule: Rule) -> _Finding:
    """D2: hooks that ended in a non-blocking error, after which the action went ahead without the hook's check, per
    active session; the advice heads with the failures of each hook event, the most first ('PreToolUse 392,
    PostToolUse 60: …'). Good only without a failure, as L1 is without a refusal, and then about no usage in
    particular: no failure says nothing of the hooks that ran. Impact: the sessions whose hooks failed."""
    if not facts.enough_sessions(rule):
        return _not_enough("D2", rule)
    failed = [e for e in facts.ds.events if e.kind == "hook_error"]
    if not failed:
        return _judged("D2", rule, "good", "none", short=0.0, scope=0.0)
    shown, text = _rate(len(failed) / len(facts.sessions))
    events = Counter(e.name or UNKNOWN for e in failed)
    split = ", ".join(f"{event} {count}" for event, count in sorted(events.items(), key=lambda item: (-item[1],
                                                                                                       item[0]))[:3])
    return _judged("D2", rule, _worst(("watch", _status(shown, rule))), f"{text} a session",
                   short=facts.share_of_sessions(e.session_id for e in failed), scope=0.0, repeats=len(failed),
                   advice=f"{split}: {rule['advice']}")


def _instruction_files(facts: _Facts, rule: Rule) -> _Finding:
    """B3: the lines of the longest file of rule['files'] (CLAUDE.md, .claude/CLAUDE.md, AGENTS.md) in the folders
    the period's active sessions began in, and in Claude Code's own folder, which every session reads. Only the lines
    are counted (len(text.splitlines())), nothing of a file is kept; a file that is missing, no regular file or cannot
    be read is skipped, one that two names lead to counts once, and a folder that is no absolute path is not looked
    in. N/A without a file. The advice heads with the files too long. Impact: the sessions that read a file too long
    on a watch or fix, those that read any file on a good result."""
    if not facts.enough_sessions(rule):
        return _not_enough("B3", rule)
    readers: dict[str, set[str]] = defaultdict(set)  # folder → the active sessions that began in it
    for sid in facts.sessions:
        session = facts.ds.sessions.get(sid)
        if session is not None and session.project and PurePath(session.project).is_absolute():
            readers[session.project].add(sid)
    counted: set[Path] = set()
    found: list[tuple[int, set[str]]] = []  # (lines, the sessions that read the file)
    for folder, sessions in [(facts.config_dir, facts.sessions), *((Path(path), s) for path, s in readers.items())]:
        for name in rule["files"]:
            lines = _line_count(folder / name, counted)
            if lines is not None:
                found.append((lines, sessions))
    if not found:
        return _not_enough("B3", rule, NO_FILES)
    longest = max(lines for lines, _ in found)
    too_long = [sessions for lines, sessions in found if _status(lines, rule) != "good"]
    return _judged("B3", rule, _status(longest, rule), f"longest {fmt_int(longest)} lines",
                   short=facts.share_of_sessions(set().union(*too_long)),
                   scope=facts.share_of_sessions(set().union(*(sessions for _, sessions in found))),
                   advice=f"{fmt_count(len(too_long), 'file')} too long: {rule['advice']}" if too_long else None)


def _line_count(path: Path, counted: set[Path]) -> int | None:
    """The lines of the regular file at `path`, counted as text whatever its bytes; None when there is none, when it
    cannot be read, or when `counted`, the real paths of the files counted so far, holds it already."""
    try:
        if not path.is_file():  # a folder, or a pipe that a read would wait on
            return None
        real = path.resolve()
        if real in counted:
            return None
        counted.add(real)
        return len(path.read_text(encoding="utf-8", errors="replace").splitlines())
    except (OSError, RuntimeError):  # unreadable, or a loop of links
        return None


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


def _interruptions(facts: _Facts, rule: Rule) -> _Finding:
    """C3: the sessions in whose main thread the person interrupted Claude rule['flag'] times or more; an agent's
    copy of an interruption is left out, since the main thread has its own. The status counts those sessions and
    checks.toml gives it no fix bound, so the most it gives is watch; the advice heads with the interruptions per
    100 prompts. N/A without a prompt. Impact: the marked sessions on a watch, the sessions with a prompt on a good
    result."""
    prompted = {p.session_id for p in facts.ds.prompts}
    if not facts.enough_sessions(rule) or not prompted:
        return _not_enough("C3", rule)
    times = Counter(e.session_id for e in facts.ds.events if e.kind == "interrupt" and e.agent_kind == "main")
    marked = {sid: count for sid, count in times.items() if count >= rule["flag"]}
    text = f"{fmt_count(len(marked), 'session') if marked else 'no session'} with {rule['flag']}+"
    if not marked:
        return _judged("C3", rule, _status(0, rule), text, short=0.0, scope=facts.share_of_sessions(prompted))
    per_prompts = _rate(100 * sum(times.values()) / len(facts.ds.prompts))[1]
    return _judged("C3", rule, _status(len(marked), rule), text, short=facts.share_of_sessions(marked),
                   scope=facts.share_of_sessions(prompted), repeats=sum(marked.values()),
                   advice=f"{per_prompts} in 100 prompts: {rule['advice']}")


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
    for, as a share of the main thread's cost. context.cache_rebuilds finds the rebuilds with this rule, for this
    check and for `ccs stat context` alike: each thread, a session's main thread or one of its agents, timed on its
    own; a request that names no TTL keeps rule['ttl'] in the main thread and rule['agent_ttl'] in an agent; one
    after such a pause that read less than rule['cold'] of its input from the cache rebuilt it, at its write rates
    less its read rate. N/A when the main thread cost nothing. Every thread is judged, so a good result is about all
    of the usage."""
    if not facts.enough_sessions(rule):
        return _not_enough("A2", rule)
    rebuilt = cache_rebuilds(facts.ds.msgs, facts.ds.prices, rule)
    if rebuilt.share is None:
        return _not_enough("A2", rule)
    shown, text = _share(rebuilt.share)
    return _judged("A2", rule, _status(shown, rule), text, short=facts.share(rebuilt.cost.usd), scope=1.0,
                   repeats=rebuilt.times)


_CHECKS: dict[str, Callable[[_Facts, Rule], _Finding]] = {
    "L1": _limit_hits, "A3": _max_effort, "L2": _window_peaks, "A5": _delegated_model, "A6": _workflow_size,
    "B1": _long_turns, "C1": _checked_edits, "D1": _tool_errors, "D2": _hook_failures, "B3": _instruction_files,
    "E1": _permission_prompts, "C3": _interruptions, "A0": _spend_per_day, "A1": _cache_hits, "A2": _cache_rebuilds,
}


# The figures for information. Each takes the Dataset and its table of checks.toml.


def _rhythm(ds: Dataset, rule: Rule) -> Info:
    """F1: the days with a prompt of the days with data, the longest run of them, the hour with the most prompts and
    the share of the prompts on a weekend, as ccs stat time counts them (timeview.build_time)."""
    view = build_time(ds)
    if not view.active_days:
        return _info("F1", rule, "no prompt in this period")
    parts = [f"{view.active_days} of {fmt_count(view.days_with_data, 'day')}", f"longest streak {view.longest_streak}"]
    if view.busiest_hour is not None:
        parts.append(f"busiest {view.busiest_hour:02d}:00")
    if view.weekend_share is not None:
        parts.append(f"weekends {_share(view.weekend_share)[1]}")
    return _info("F1", rule, " · ".join(parts))


def _parallel_sessions(ds: Dataset, rule: Rule) -> Info:
    """F2: the share of your active time in which two sessions or more were active, and the most at once. A session
    is active over the spans that ccs stat time counts as your active time: aggregate.session_streams gives its
    moments, its agents' among them, so an agent beside its session is no second session, and
    aggregate.active_spans the gaps between them, each cut to aggregate.ACTIVE_GAP_CAP."""
    edges: list[tuple[float, int]] = []  # (moment, +1 where a session's span begins, -1 where it ends)
    for times in session_streams(ds).values():
        for start, end in active_spans(times):
            edges += [(start, 1), (end, -1)]
    edges.sort()  # of one moment the ends come first, so spans that only touch never overlap
    active = parallel = 0.0
    running = most = 0
    for (moment, step), (following, _) in pairwise(chain(edges, [(math.inf, 0)])):
        running += step
        most = max(most, running)
        if running and following < math.inf:
            active += following - moment
            parallel += following - moment if running >= 2 else 0.0
    if active <= 0:
        return _info("F2", rule, "no active time in this period")
    text = f"{_share(parallel / active)[1]} of active time with 2+ sessions"
    return _info("F2", rule, f"{text} · up to {most} at once" if most >= 2 else text)


def _info(figure: str, rule: Rule, text: str) -> Info:
    return Info(id=figure, title=rule["title"], value_text=text, advice=rule["advice"], link=rule.get("link"))


_INFO: dict[str, Callable[[Dataset, Rule], Info]] = {"F1": _rhythm, "F2": _parallel_sessions}


# Statuses and texts


def _covered_days(ds: Dataset) -> int:
    """The days of the period that the transcripts cover."""
    return sum(1 for day in ds.period.days() if ds.coverage.covers(day))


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


def _not_enough(check: str, rule: Rule, text: str = NOT_ENOUGH) -> _Finding:
    """An N/A result: below the check's minimum sample (`text` says so by default), or with nothing to judge."""
    return _Finding(CheckResult(
        id=check, dimension=rule["dimension"], title=rule["title"], status="na", value_text=text,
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
