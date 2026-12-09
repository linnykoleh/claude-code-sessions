"""The /insights layer: how Claude Code's /insights judged the sessions it analysed. /insights keeps its judgement of
each session in <Claude Code's folder>/usage-data/facets/<session id>.json, and read_facets takes the enumerated
fields of each and nothing else: the outcome, the kind of session, how helpful Claude was, the primary success, and
the kinds of friction and the levels of satisfaction with their counts. The free text beside them (the goal, the
summary, the friction's detail, the instructions to Claude) and the goal categories, whose keys are free-form, are
never kept, so no screen, --json or payload can carry them.

A value is normalized (lower case, each run of other characters than a-z and 0-9 one '_') and kept when it is one
that /insights asks for, or an alias it is known to write for one (handled_complexity for multi_file_changes, unclear
for unclear_from_transcript or unsure); any other text counts as OTHER, so a kind can never carry free text. A count
must be a whole number above zero. A file that is missing, no regular file, larger than MAX_BYTES, not JSON or not an
object is skipped, and so is a field of the wrong type.

The facets are a model's estimates, and they exist only for the sessions /insights analysed: a run judges at most 200
sessions it has not seen and skips the shortest, a session that went on is not judged again, and Claude Code deletes
them with the transcripts after cleanupPeriodDays. build_insights therefore says how many of the period's sessions
/insights judged, and counts those alone."""

from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

OTHER = "other"  # any value that /insights does not ask for
# The values /insights asks for (Claude Code 2.1.33x), the best first where they are a scale.
OUTCOMES = ("fully_achieved", "mostly_achieved", "partially_achieved", "not_achieved", "unclear_from_transcript")
ACHIEVED = ("fully_achieved", "mostly_achieved")
HELPFULNESS = ("essential", "very_helpful", "moderately_helpful", "slightly_helpful", "unhelpful")
SATISFACTION = ("delighted", "happy", "satisfied", "likely_satisfied", "neutral", "unsure", "dissatisfied",
                "frustrated")
SESSION_TYPES = ("single_task", "multi_task", "iterative_refinement", "exploration", "quick_question")
SUCCESSES = ("correct_code_edits", "multi_file_changes", "good_debugging", "fast_accurate_search",
             "good_explanations", "proactive_help", "none")
FRICTIONS = ("misunderstood_request", "wrong_approach", "buggy_code", "user_rejected_action", "claude_got_blocked",
             "user_stopped_early", "wrong_file_or_location", "excessive_changes", "slow_or_verbose", "tool_failed",
             "user_unclear", "external_issue")
MAX_BYTES = 1_000_000  # a facets file takes a few KB

_NOT_WORD = re.compile(r"[^a-z0-9]+")
_OUTCOME_ALIASES = {"unclear": "unclear_from_transcript"}
_SUCCESS_ALIASES = {"handled_complexity": "multi_file_changes"}  # /insights's own report counts it so
_SATISFACTION_ALIASES = {"unclear": "unsure"}


@dataclass(frozen=True)
class Facet:
    """What /insights judged of one session: its enumerated fields alone."""

    session_id: str  # the name of the file
    outcome: str | None  # one of OUTCOMES, or OTHER; None when the file gives none
    session_type: str | None  # one of SESSION_TYPES, or OTHER; None when the file gives none
    helpfulness: str | None  # claude_helpfulness: one of HELPFULNESS, or OTHER; None when the file gives none
    primary_success: str | None  # one of SUCCESSES, or OTHER; None when the file gives none
    friction: dict[str, int]  # kind of friction (FRICTIONS or OTHER) → times
    satisfaction: dict[str, int]  # level of satisfaction (SATISFACTION or OTHER) → times


@dataclass(frozen=True)
class InsightsView:
    """How /insights judged the period's sessions, for `ccs stat habits --insights`, its --json and the payload of
    `ccs stat narrate`. Each count holds the values seen, none at zero."""

    sessions: int  # the period's active sessions
    judged: int  # of them, the sessions /insights judged
    achieved: float | None  # the judged sessions fully or mostly achieved, of those with an outcome; None without
    outcome: dict[str, int]  # value → sessions, in the order of OUTCOMES, then OTHER
    helpfulness: dict[str, int]  # value → sessions, in the order of HELPFULNESS, the most helpful first
    satisfaction: dict[str, int]  # level → times, in the order of SATISFACTION, the happiest first
    session_type: dict[str, int]  # kind → sessions, the most first
    primary_success: dict[str, int]  # kind → sessions, the most first
    friction: dict[str, int]  # kind → times, the most first


def facets_dir(config_dir: Path) -> Path:
    """Where /insights keeps its facets: <Claude Code's folder>/usage-data/facets."""
    return config_dir / "usage-data" / "facets"


def read_facets(config_dir: Path) -> dict[str, Facet]:
    """The facets of every session /insights judged, by session id; {} when it has judged none, or when the folder
    cannot be read."""
    folder = facets_dir(config_dir)
    try:
        with os.scandir(folder) as entries:
            names = sorted(entry.name for entry in entries if entry.name.endswith(".json"))
    except OSError:  # no folder, a file in its place, or one that cannot be read
        return {}
    facets = (read_facet(folder / name) for name in names)
    return {facet.session_id: facet for facet in facets if facet is not None}


def read_facet(path: Path) -> Facet | None:
    """The enumerated fields of one facets file; None when it is no regular file, is larger than MAX_BYTES, cannot be
    read, or holds no JSON object."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        raw = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):  # unreadable, not JSON (nor UTF-8), or nested too deep
        return None
    if not isinstance(raw, dict):
        return None
    return Facet(
        session_id=path.stem,
        outcome=_kind(raw.get("outcome"), OUTCOMES, _OUTCOME_ALIASES),
        session_type=_kind(raw.get("session_type"), SESSION_TYPES),
        helpfulness=_kind(raw.get("claude_helpfulness"), HELPFULNESS),
        primary_success=_kind(raw.get("primary_success"), SUCCESSES, _SUCCESS_ALIASES),
        friction=_counts(raw.get("friction_counts"), FRICTIONS),
        satisfaction=_counts(raw.get("user_satisfaction_counts"), SATISFACTION, _SATISFACTION_ALIASES),
    )


def build_insights(facets: Mapping[str, Facet], session_ids: Iterable[str]) -> InsightsView:
    """How /insights judged the sessions of `session_ids`, the period's active sessions: how many of them it judged,
    and the counts of their values."""
    sessions = set(session_ids)
    judged = [facets[sid] for sid in sorted(sessions) if sid in facets]
    outcome = Counter(f.outcome for f in judged if f.outcome)
    friction: Counter[str] = Counter()
    satisfaction: Counter[str] = Counter()
    for f in judged:
        friction.update(f.friction)
        satisfaction.update(f.satisfaction)
    total = sum(outcome.values())
    return InsightsView(
        sessions=len(sessions),
        judged=len(judged),
        achieved=sum(outcome[value] for value in ACHIEVED) / total if total else None,
        outcome=_in_order(outcome, OUTCOMES),
        helpfulness=_in_order(Counter(f.helpfulness for f in judged if f.helpfulness), HELPFULNESS),
        satisfaction=_in_order(satisfaction, SATISFACTION),
        session_type=_most_first(Counter(f.session_type for f in judged if f.session_type), SESSION_TYPES),
        primary_success=_most_first(Counter(f.primary_success for f in judged if f.primary_success), SUCCESSES),
        friction=_most_first(friction, FRICTIONS),
    )


def _kind(value: object, known: Sequence[str], aliases: Mapping[str, str] | None = None) -> str | None:
    """`value` as one of `known`, normalized and through `aliases`; OTHER for any other text; None for no text."""
    if not isinstance(value, str) or not value.strip():
        return None
    slug = _NOT_WORD.sub("_", value.lower()).strip("_")
    slug = (aliases or {}).get(slug, slug)
    return slug if slug in known else OTHER


def _counts(value: object, known: Sequence[str], aliases: Mapping[str, str] | None = None) -> dict[str, int]:
    """A field of counts by kind: each key as _kind takes it, with the counts that are whole numbers above zero; the
    keys that come to the same kind add up."""
    if not isinstance(value, dict):
        return {}
    counts: Counter[str] = Counter()
    for key, count in value.items():
        kind, times = _kind(key, known, aliases), _whole(count)
        if kind is not None and times:
            counts[kind] += times
    return dict(counts)


def _whole(value: object) -> int:
    """`value` when it is a whole number above zero, else 0: a bool, a fraction, NaN, infinity or text count as
    nothing."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return max(int(value), 0)
    return 0


def _in_order(counts: Counter[str], order: Sequence[str]) -> dict[str, int]:
    """The values seen, in `order`, then OTHER."""
    return {value: counts[value] for value in (*order, OTHER) if counts[value]}


def _most_first(counts: Counter[str], order: Sequence[str]) -> dict[str, int]:
    """The values seen, the most first, equal ones in `order`; OTHER last."""
    seen = sorted((value for value in order if counts[value]), key=lambda value: -counts[value])
    return {value: counts[value] for value in (*seen, OTHER) if counts[value]}
