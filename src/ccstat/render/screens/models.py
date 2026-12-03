"""The screen of `ccstat models`: two tables of the period's models, costliest first, each closed by the row of all
models in bold. The first has each model's cost, its share of the cost of all models as a number and a bar in the
colour of its family (the overview's), its tokens, and the shares of its cost that the main thread, subagents and
workflows spent; the second, under 'Effort', the shares of its cost at each effort level that was used, the highest
first. A model without a price shows its cost as a lower bound ($X+) and n/a for its shares; a part a model did not
use is 0%, muted. The row of all models has no share of its own.

The tables keep to the width they are drawn in (render.table): when it is short, the share bar goes first, then the
tokens, and a model's name is cut with '…' below 60 columns. The effort levels come from the transcripts, so their
names, which head the columns, are escaped rather than read as markup. --compact keeps the costliest COMPACT_MODELS
models, with the row of all models and a note of how many it left out, so the screen fits a 24-row terminal with a
row to spare for the shell prompt."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from rich.console import Group, RenderableType
from rich.markup import escape
from rich.text import Text

from ...metrics.models import AGENT_KINDS, ModelRow
from ..fmt import fmt_count, fmt_pct, fmt_tokens, fmt_usd
from ..table import Column, caption, empty_screen, fit_columns, heading, layout_table
from ..widgets import Bar

if TYPE_CHECKING:
    from ..theme import Theme

BAR_WIDTH = 8
COMPACT_MODELS = 7  # 1 + (7 + 3) + 1 + (7 + 3) + 1 = 23 lines: the title, two tables, the effort title, the caption
AGENT_HEADERS = {"main": "Main", "subagent": "Subagents", "workflow": "Workflows"}
NOTE = "agents and effort: shares of each model's cost"


def render_models(rows: Sequence[ModelRow], total: ModelRow, theme: Theme, *, width: int, title: str | None = None,
                  hint: str | None = None, compact: bool = False) -> RenderableType:
    """The tables of `rows` and of `total` (metrics.models.models_total), for a terminal `width` columns wide, under
    a bold `title` and above a caption that names the price basis. No rows gives a message that says so, and the
    `hint` of what to try."""
    if not rows:
        return empty_screen(title, "No models used in this period.", hint, theme)
    shown = list(rows[:COMPACT_MODELS] if compact else rows)
    every = [*shown, total]
    names = [*(Text(row.model.removeprefix("claude-")) for row in shown), Text(total.model, style="bold")]
    other = theme.family["other"]
    bars: list[RenderableType] = [Bar(row.share or 0.0, 1.0, BAR_WIDTH, style=theme.family.get(row.family, other))
                                  for row in shown]
    columns = [
        Column.of("Model", names, narrowest=10),
        Column.of("Cost", [_bold(fmt_usd(row.cost.usd, partial=row.cost.partial), row is total) for row in every],
                  right=True),
        Column.of("Share", [Text(_share(row.share)) for row in shown] + [Text()], right=True),
        Column("", [*bars, Text()], BAR_WIDTH, drop=1),
        Column.of("Tokens", [_bold(fmt_tokens(row.tokens.total), row is total) for row in every], right=True, drop=2),
        *(Column.of(AGENT_HEADERS[kind], [_part(row, row.by_agent_kind, kind, total, theme) for row in every],
                    right=True) for kind in AGENT_KINDS),
    ]
    fitted = fit_columns(columns, width)
    parts: list[RenderableType] = [*heading(title), layout_table(fitted, width, theme)]
    if total.by_effort:  # some cost to split
        efforts = [Column.of("Model", names, narrowest=10),
                   *(Column.of(escape(effort), [_part(row, row.by_effort, effort, total, theme) for row in every],
                               right=True) for effort in total.by_effort)]
        parts += [*([] if compact else [Text()]), *heading("Effort"),
                  layout_table(fit_columns(efforts, width), width, theme)]
    hidden = len(rows) - len(shown)
    notes = [("Model", f"{fmt_count(hidden, 'more model')} not shown")] if hidden else []
    return Group(*parts, caption([*notes, ("Main", NOTE)], fitted, width, theme))


def _part(row: ModelRow, split: dict[str, float], name: str, total: ModelRow, theme: Theme) -> Text:
    """The share of the row's cost in one part of a split: n/a when the cost cannot be split, 0% (muted) for a part
    the row did not use, bold on the row of all models."""
    if not split:
        return Text(fmt_pct(None))
    share = split.get(name, 0.0)
    if share <= 0:
        return Text(fmt_pct(0.0), style=theme.muted)
    return _bold(_share(share), row is total)


def _share(share: float | None) -> str:
    """'61%', '<1%' for a share that rounds to nothing, 'n/a' for none."""
    text = fmt_pct(share)
    return "<1%" if text == "0%" and share else text


def _bold(text: str, bold: bool) -> Text:
    return Text(text, style="bold" if bold else "")
