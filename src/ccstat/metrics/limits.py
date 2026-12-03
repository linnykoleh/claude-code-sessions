"""The plan's usage limits: the peaks of the 5-hour and weekly windows from the status line's snapshots, and the
requests refused with 429 because a window was full. The overview shows them on one line.

A stub until Task 12: the signatures are final, the bodies find nothing yet, so the overview hides its limits line."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .checks import CheckResult  # only for typing: checks imports this module (Task 11)
    from .dataset import Dataset


@dataclass(frozen=True)
class LimitsSummary:
    five_hour_peak: float | None  # the highest 5-hour window use, in percent (0–100) as the status line reports it
    five_hour_peak_day: date | None  # the local day of that peak
    seven_day_peak: float | None  # the highest weekly window use, in percent (0–100)
    hits: int  # requests refused because a window was full (429)
    hits_five_hour: int
    hits_seven_day: int
    has_snapshots: bool  # the status line recorded the windows during the period


def limits_summary(ds: Dataset) -> LimitsSummary | None:
    """The limits during the period of `ds`, or None when there is nothing to tell. None until Task 12."""
    return None


def limits_checks(ds: Dataset) -> list[CheckResult]:
    """The checks of the limits dimension that need the snapshots (L2). None until Task 12."""
    return []
