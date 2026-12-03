"""The verification view: each session's cost and lines as ccs stat counts them against the totals Claude Code keeps
itself (the last cost-state record of the session), the spread of those ratios, the sessions that stand out from it,
and, when ccusage is installed, a day-by-day check of the cost against it.

Only sessions that lie wholly inside the period are compared: a session that began before it, or goes on after it,
has part of its cost outside the Dataset, so its ratio would only measure the cut. Claude Code's total covers every
model, so the view cannot be narrowed to one (`ccs stat verify` refuses --model); --project is fine. A session whose
cost is a lower bound (a model without a price, on either side) has no ratio and is left out of the spread.

Transcripts do not hold every call Claude Code bills, so ratios below 1 are normal. The spread says how normal: a
session is flagged when its ratio is below the 10th percentile of the spread, or below 0.85 when that is lower,
instead of a fixed share, which would flag most sessions.

ccusage runs only when it is already on PATH, as `ccusage daily --json --offline` with its telemetry switched off;
any failure skips it with a note. It also covers every project, so a view narrowed with --project does not use it: its
cost would be set against the cost of one project. ccs stat never installs it. The cost-state rows are read from the
archive, so build the view before the store is closed."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from .aggregate import Money, percentile, total_cost
from .projects import NO_PROJECT
from .sessions import _hidden_projects

if TYPE_CHECKING:
    from .dataset import Dataset, Session
    from .period import Period

DEFAULT_TOP = 10  # the flagged sessions the screen lists
COMPACT_TOP = 5  # and with --compact, which leaves room for the summary and the spread on 24 rows
FLAG_CEILING = 0.85  # a session is never flagged for a ratio above this, however low the spread's 10th percentile
FLAG_PERCENTILE = 10
LINES_CLOSE = 0.02  # lines within this share of Claude Code's count as close
CCUSAGE_ARGS = ("daily", "--json", "--offline")
CCUSAGE_ENV = {"DO_NOT_TRACK": "1", "CCUSAGE_TELEMETRY": "0"}
CCUSAGE_TIMEOUT = 60.0  # seconds
CCUSAGE_CLOSE = 0.005  # a day within this share of ccusage's counts as matching
CCUSAGE_PROJECT_NOTE = "ccusage covers every project, so --project skips it"
_SPANS = ((None, 0.70), (0.70, 0.80), (0.80, 0.90), (0.90, 0.97), (0.97, 1.03), (1.03, None))  # the spread's bins
_COST_STATE_SQL = "SELECT session_id, total_cost, lines_added, lines_removed, unknown_model_cost FROM cost_state"


@dataclass(frozen=True)
class VerifyRow:
    session_id: str
    started: datetime  # the session's first record, aware, in the period's time zone
    project: str  # the project's label; NO_PROJECT without a cwd; hidden with anonymize
    ours: Money  # the session's cost from the transcripts, subagents and workflows included
    ledger: float  # Claude Code's own total for the session
    ratio: float | None  # ours ÷ ledger; None when either is a lower bound, or the ledger is zero
    lines_ours: tuple[int, int]  # added, removed
    lines_ledger: tuple[int, int] | None  # None when the cost-state record has no line totals
    flag: bool  # the ratio is below the flag threshold


@dataclass(frozen=True)
class RatioBin:
    label: str
    low: float | None  # the bin holds ratios from here (None: from zero)
    high: float | None  # up to here (None: with no upper end)
    count: int


@dataclass(frozen=True)
class VerifyView:
    sessions: list[VerifyRow]  # every session with a total of Claude Code's: lowest ratio first, no ratio last
    total_ours: float  # over the sessions that have a ratio
    total_ledger: float
    total_ratio: float | None  # of those totals
    median: float | None  # of the sessions' ratios
    p10: float | None
    p90: float | None
    flag_threshold: float | None  # the 10th percentile or 0.85, whichever is lower
    histogram: list[RatioBin]
    compared: int  # the sessions with a ratio
    flagged: int
    active: int  # the sessions with a response or prompt in the period
    outside: int  # of those, the ones that began before the period or go on after it
    without_ledger: int  # of the rest, the ones with no usable total of Claude Code's
    lines_same: int  # sessions whose lines added and removed both equal Claude Code's
    lines_close: int  # the others whose lines are within 2% of Claude Code's
    ccusage: dict[str, Any] | None  # see compare_days; None when it was not run or failed
    ccusage_note: str | None  # why ccusage was skipped; None when it ran, or was turned off


def build_verify(ds: Dataset, *, anonymize: bool = False, env: Mapping[str, str] | None = None,
                 with_ccusage: bool = True, project_filtered: bool = False) -> VerifyView:
    """Compares the sessions of the period wholly inside it with their cost-state records, then, with `with_ccusage`
    and a ccusage on PATH in `env` (the process's environment by default), the days with ccusage's. Set
    `project_filtered` when the Dataset was loaded under --project: ccusage covers every project, so it is skipped,
    with a note. Reads the cost-state table from the archive, which must be open."""
    ledgers = _cost_states(ds)
    msgs, edits = _by_session(ds.msgs), _by_session(ds.edits)
    active = ds.active_session_ids()
    hidden = _hidden_projects(ds) if anonymize else {}
    rows: list[VerifyRow] = []
    outside = without_ledger = 0
    for sid in active:
        known = ds.sessions.get(sid)
        if not _wholly_inside(ds.period, known):
            outside += 1
        elif sid not in ledgers:
            without_ledger += 1
        else:
            total, lines, unknown = ledgers[sid]
            cost = total_cost(msgs.get(sid, ()))
            project = hidden[known.project] if anonymize else (
                NO_PROJECT if known.project is None else ds.labels.get(known.project, known.project))
            rows.append(VerifyRow(
                session_id=sid, started=datetime.fromtimestamp(known.first_ts, ds.period.tz), project=project,
                ours=cost, ledger=total, ratio=None if cost.partial or unknown or total <= 0 else cost.usd / total,
                lines_ours=(sum(e.added for e in edits.get(sid, ())), sum(e.removed for e in edits.get(sid, ()))),
                lines_ledger=lines, flag=False))
    ratios = [row.ratio for row in rows if row.ratio is not None]
    p10 = percentile(ratios, FLAG_PERCENTILE)
    threshold = None if p10 is None else min(p10, FLAG_CEILING)
    rows = [replace(row, flag=row.ratio is not None and threshold is not None and row.ratio < threshold)
            for row in rows]
    rows.sort(key=lambda row: (row.ratio is None, row.ratio or 0.0, -row.ledger, row.session_id))
    compared = [row for row in rows if row.ratio is not None]
    total_ours, total_ledger = sum(row.ours.usd for row in compared), sum(row.ledger for row in compared)
    same, close = _lines_agreement(rows)
    if not with_ccusage:
        result, note = None, None
    elif project_filtered:
        result, note = None, CCUSAGE_PROJECT_NOTE
    else:
        result, note = _ccusage(ds, env)
    return VerifyView(
        sessions=rows, total_ours=total_ours, total_ledger=total_ledger,
        total_ratio=total_ours / total_ledger if total_ledger else None,
        median=percentile(ratios, 50), p10=p10, p90=percentile(ratios, 90), flag_threshold=threshold,
        histogram=histogram(ratios), compared=len(compared), flagged=sum(row.flag for row in rows),
        active=len(active), outside=outside, without_ledger=without_ledger, lines_same=same, lines_close=close,
        ccusage=result, ccusage_note=note)


def histogram(ratios: list[float]) -> list[RatioBin]:
    """The ratios counted in six bins: under 0.70, 0.70–0.80, 0.80–0.90, 0.90–0.97, 0.97–1.03 (within 3% of Claude
    Code's number, both ends in) and over 1.03."""
    counts = [0] * len(_SPANS)
    for ratio in ratios:
        counts[_bin_of(round(ratio, 6))] += 1
    return [RatioBin(_label(low, high), low, high, count) for (low, high), count in zip(_SPANS, counts, strict=True)]


def _bin_of(ratio: float) -> int:
    for n, (_, high) in enumerate(_SPANS[:-2]):
        if ratio < high:
            return n
    return len(_SPANS) - 2 if ratio <= _SPANS[-2][1] else len(_SPANS) - 1


def _label(low: float | None, high: float | None) -> str:
    if low is None:
        return f"under {high:.2f}"
    return f"over {low:.2f}" if high is None else f"{low:.2f}–{high:.2f}"


def _wholly_inside(period: Period, session: Session | None) -> bool:
    """Whether a known session began and ended inside the period, so that the Dataset holds all of its cost."""
    return (session is not None and session.first_ts is not None and session.last_ts is not None
            and period.contains(session.first_ts) and period.contains(session.last_ts))


def _cost_states(ds: Dataset) -> dict[str, tuple[float, tuple[int, int] | None, bool]]:
    """Session → (Claude Code's total cost, its lines added and removed or None, whether Claude Code had a model it
    could not price), for the sessions whose cost-state record has a total."""
    found = {}
    for sid, total, added, removed, unknown in ds._loader._rows(_COST_STATE_SQL):  # the Dataset reads no cost-state
        if total is not None:
            found[sid] = (total, None if added is None or removed is None else (added, removed), bool(unknown))
    return found


def _by_session(facts: Any) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = defaultdict(list)
    for fact in facts:
        grouped[fact.session_id].append(fact)
    return grouped


def _lines_agreement(rows: list[VerifyRow]) -> tuple[int, int]:
    """(sessions whose lines equal Claude Code's, the others within 2% of its total) among those it counted."""
    same = close = 0
    for row in rows:
        if row.lines_ledger is None:
            continue
        if row.lines_ours == row.lines_ledger:
            same += 1
        elif (wanted := sum(row.lines_ledger)) and abs(sum(row.lines_ours) - wanted) <= LINES_CLOSE * wanted:
            close += 1
    return same, close


# --- ccusage ---------------------------------------------------------------------------------------------------


def _ccusage(ds: Dataset, env: Mapping[str, str] | None) -> tuple[dict[str, Any] | None, str | None]:
    """(the day-by-day comparison, None), or (None, why ccusage was skipped)."""
    environment = dict(os.environ if env is None else env)
    program = shutil.which("ccusage", path=environment.get("PATH", ""))
    if program is None:
        return None, "ccusage is not installed"
    try:
        done = subprocess.run([program, *CCUSAGE_ARGS], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=CCUSAGE_TIMEOUT, env={**environment, **CCUSAGE_ENV}, stdin=subprocess.DEVNULL,
                              check=False)
    except subprocess.TimeoutExpired:
        return None, f"ccusage took longer than {CCUSAGE_TIMEOUT:g} s"
    except OSError as exc:
        return None, f"ccusage could not be run ({exc.strerror or type(exc).__name__})"
    if done.returncode != 0:
        return None, f"ccusage failed (exit {done.returncode})"
    try:
        document = json.loads(done.stdout)
    except ValueError:
        document = None
    if not isinstance(document, dict):
        return None, "ccusage printed something other than JSON"
    daily = document.get("daily")
    if not isinstance(daily, list):
        return None, "ccusage printed no daily table"
    return compare_days(ds, daily), None


def compare_days(ds: Dataset, daily: list[Any]) -> dict[str, Any]:
    """ccs stat's cost per day against the rows of ccusage's daily table ({"date" or "period": "YYYY-MM-DD",
    "totalCost": …}; rows of other agents are left out), for the days of the period that the transcripts cover and
    either side has a cost on. Days count as ccusage counts them, in the system's time zone. The result:

        days            [{day, ours, ccusage, ratio, partial}…]: ratio is None without a cost of ccusage's, and
                        partial says that ccs stat had a model without a price that day
        compared_days   the days with a ratio and no unpriced model; the totals and close_days count these
        total_ours, total_ccusage, total_ratio
        close_days      the compared days within half a percent of ccusage's cost"""
    theirs: dict[date, float] = {}
    for row in daily:
        if not isinstance(row, dict) or not _is_claude_only(row):
            continue
        day, cost = _day_of(row), row.get("totalCost")
        if day is not None and isinstance(cost, int | float) and not isinstance(cost, bool):
            theirs[day] = theirs.get(day, 0.0) + float(cost)
    ours: dict[date, list[Any]] = defaultdict(list)
    for m in ds.msgs:
        ours[m.day].append(m)
    days = []
    for day in ds.period.days():
        if not ds.coverage.covers(day) or (day not in theirs and day not in ours):
            continue
        cost = total_cost(ours.get(day, ()))
        other = theirs.get(day, 0.0)
        days.append({"day": day, "ours": cost.usd, "ccusage": other, "ratio": cost.usd / other if other > 0 else None,
                     "partial": cost.partial})
    used = [d for d in days if d["ratio"] is not None and not d["partial"]]
    total_ours, total_theirs = sum(d["ours"] for d in used), sum(d["ccusage"] for d in used)
    return {"days": days, "compared_days": len(used), "total_ours": total_ours, "total_ccusage": total_theirs,
            "total_ratio": total_ours / total_theirs if total_theirs else None,
            "close_days": sum(abs(d["ratio"] - 1) <= CCUSAGE_CLOSE for d in used)}


def _day_of(row: dict[str, Any]) -> date | None:
    """The day of a row of ccusage's daily table: 'date' in ccusage 18 and before, 'period' in 20."""
    text = row.get("date", row.get("period"))
    try:
        return date.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None


def _is_claude_only(row: dict[str, Any]) -> bool:
    """False for a row that counts another agent's usage: ccusage 20 reads many agents, and its 'all' row for a day
    lists the ones it adds up in metadata.agents. Those days hold more than ccs stat counts, so they are left out."""
    metadata = row.get("metadata")
    agents = metadata.get("agents") if isinstance(metadata, dict) else None
    return row.get("agent", "claude") in ("all", "claude") and (
        not isinstance(agents, list) or all(agent == "claude" for agent in agents))
