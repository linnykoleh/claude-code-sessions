"""The verdict as the screens draw it: the line of the dimensions' marks (dimension_marks), which the overview, the
habits screen and the detail screens share, and under it the results to act on first, as the overview and the detail
screens draw them: a row each with the result's badge, its dimension, what its check found and, when there is room,
what to do. What was found takes FINDING_WIDTH cells at most and the advice takes what is left of the line, both cut
with '…' rather than wrapped; with fewer than MIN_ADVICE cells left, the advice is left out."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from rich.cells import cell_len
from rich.console import RenderableType
from rich.table import Table
from rich.text import Text

from .fmt import NA
from .theme import STATUS
from .widgets import BADGES, Badge

if TYPE_CHECKING:
    from ..metrics.checks import Verdict

BADGE_WIDTH = 7  # '▲ WATCH'
FINDING_WIDTH = 36  # at most, for what a check found
MIN_ADVICE = 12  # a result's advice is left out when fewer cells are left for it


def dimension_marks(dims: Iterable[tuple[str, str]]) -> list[Text]:
    """'limits ▲', 'quality ✗', 'spend n/a': each (dimension, status) with the mark of its status in the status's
    colour, as the line of the verdict gives them, joined by ' · '. N/A is written as 'n/a', since its mark, '·', is
    also what separates them."""
    return [Text.assemble(f"{dimension} ", (NA if status == "na" else BADGES[status][0], STATUS[status]))
            for dimension, status in dims]


def results_table(verdict: Verdict | None, width: int, *, rows: int) -> list[Table]:
    """The verdict's first `rows` results to act on, a row each: the badge, the dimension, what was found and, when
    there is room, what to do. Nothing without a verdict or a result to show."""
    results = [] if verdict is None else verdict.top[:rows]
    if not results:
        return []
    findings = [f"{result.title}: {result.value_text}" for result in results]
    dimension = max(cell_len(result.dimension) for result in results)
    finding = min(FINDING_WIDTH, max(cell_len(text) for text in findings))
    advice = width - BADGE_WIDTH - dimension - finding - 3 * 2
    table = Table.grid(padding=(0, 2, 0, 0))
    table.add_column(width=BADGE_WIDTH, no_wrap=True)
    table.add_column(width=dimension, no_wrap=True)
    table.add_column(width=finding, no_wrap=True, overflow="ellipsis")
    if advice >= MIN_ADVICE:
        table.add_column(width=advice, no_wrap=True, overflow="ellipsis")
    for result, text in zip(results, findings, strict=True):
        cells: list[RenderableType] = [Badge(result.status), Text(result.dimension), Text(text)]
        if advice >= MIN_ADVICE:
            cells.append(Text(result.advice))
        table.add_row(*cells)
    return [table]
