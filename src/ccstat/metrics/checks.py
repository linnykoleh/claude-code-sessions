"""The checks of usage habits (spec §6.6) and the verdict the overview shows: each check's status in one of four
dimensions, the worst status with data per dimension, and the few results worth acting on first.

A stub until Task 11: the signatures are final, the bodies find nothing yet, so the overview hides its verdict."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .dataset import Dataset

DIMENSIONS = ("limits", "quality", "autonomy", "spend")
STATUSES = ("good", "watch", "fix", "na")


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
    spend_per_day: float | None  # USD per active day
    top: list[CheckResult]  # the results to show first: the worst ones and one strength
    results: list[CheckResult]  # every check that ran


def run_checks(ds: Dataset) -> list[CheckResult]:
    """Every check on the facts of `ds`. None until Task 11."""
    return []


def verdict(ds: Dataset) -> Verdict | None:
    """The verdict on `ds`, or None when there is nothing to judge. None until Task 11."""
    return None
