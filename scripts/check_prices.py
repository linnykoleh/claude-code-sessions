"""Checks the price table shipped with ccs stat (src/ccs/stat/pricing/prices.json) against the official pricing page.

    uv run python scripts/check_prices.py              # downloads the Markdown of the page
    uv run python scripts/check_prices.py --page FILE  # reads a saved copy of it

It is a maintainer's and CI's check, not part of ccs stat: the page is read here and never at run time, because its
tables are keyed by display names. For each row of the page's "Model pricing" table it compares the five rates
(input, output, 5-minute and 1-hour cache write, cache read) with the table's model of that display name, the Haiku
rows "for prompts over N tokens" with the model's long-prompt tier, and each row of the "Fast mode pricing" table
with the model's fast rates. It reports a rate that differs, and a model the page has and the table lacks (a new
model: add it to prices.json). A model only the table has is not reported: retired models leave the page and stay in
transcripts. Fast rates the table keeps for a model the page no longer lists are historical, so they are not
reported either. It compares the shipped table alone, never the cache that `ccs stat prices update` writes.

Exit code 0: every row that could be compared matches. 1: a difference, listed on stdout. 2: the page could not be
read or has changed shape (no "Model pricing" table, no price column), which says so on stderr.
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import astuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ccs.stat.pricing import PriceTable  # noqa: E402

PAGE_URL = "https://platform.claude.com/docs/en/about-claude/pricing.md"
TIMEOUT = 30  # seconds

# The rates of a model in the order of ccs.stat.pricing.Rates, each with the words of its header on the page
RATES = (
    ("input", "base input"),
    ("output", "output"),
    ("5m cache write", "5m cache"),
    ("1h cache write", "1h cache"),
    ("cache read", "cache hits"),
)


def _urlopen(request: urllib.request.Request, timeout: float):
    """The one place that opens a connection. Tests replace it."""
    return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - a constant https URL


def download() -> str:
    request = urllib.request.Request(PAGE_URL, headers={"User-Agent": "ccstat-check-prices"})
    try:
        with _urlopen(request, timeout=TIMEOUT) as response:
            return response.read().decode("utf-8")
    except urllib.error.URLError as error:
        raise ValueError(f"could not download {PAGE_URL}: {error.reason}") from None
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"could not download {PAGE_URL}: {error}") from None


def _heading(line: str) -> str | None:
    match = re.fullmatch(r"#{1,6}\s+(.*?)\s*#*\s*", line.strip())
    return match.group(1) if match else None


def table_after(page: str, heading: str) -> list[list[str]] | None:
    """The cells of the first Markdown table under `heading`, its header row first, or None when the page has no such
    heading, or another heading comes before a table."""
    lines = page.splitlines()
    start = next((i for i, line in enumerate(lines) if _heading(line) == heading), None)
    if start is None:
        return None
    rows: list[list[str]] = []
    for line in lines[start + 1:]:
        stripped = line.strip()
        if stripped.startswith("|"):
            rows.append([cell.strip() for cell in stripped.strip("|").split("|")])
        elif rows or _heading(line):
            break
    rows = [row for row in rows if not all(re.fullmatch(r":?-+:?", cell) for cell in row)]  # the |---|---| line
    return rows or None


def usd(cell: str) -> float:
    """The dollar amount in a cell such as '$0.20 / MTok<sup>1</sup>' or '$16 USD / MTok'."""
    match = re.search(r"\$\s*(\d[\d,]*\.?\d*|\.\d+)", re.sub(r"<[^>]+>", "", cell))
    if match is None:
        raise ValueError(f"no price in the cell {cell!r}")
    return float(match.group(1).replace(",", ""))


def split_name(cell: str) -> tuple[str, int | None]:
    """('Claude Haiku 5.5', 100000) for 'Claude Haiku 5.5 (for prompts over 100,000 tokens)'; the threshold is None
    for any other row, and a note such as '([retired, ...](https://...))' is dropped."""
    name = cell.split(" (", 1)[0].strip()
    over = re.search(r"for prompts over ([\d,]+) tokens", cell)
    return name, int(over.group(1).replace(",", "")) if over else None


def _columns(header: Sequence[str], wanted: Sequence[str], table: str) -> list[int]:
    lowered = [cell.lower() for cell in header]
    found = []
    for words in wanted:
        index = next((i for i, cell in enumerate(lowered) if words in cell), None)
        if index is None:
            raise ValueError(f"the {table} table of the page has no column for '{words}': {list(header)}")
        found.append(index)
    return found


def _differences(model_id: str, labels: Sequence[str], page: Sequence[float], ours: Sequence[float],
                 suffix: str = "") -> list[str]:
    return [f"{model_id}: {label}{suffix} is ${seen:g} on the page, ${have:g} in prices.json"
            for label, seen, have in zip(labels, page, ours, strict=True) if abs(seen - have) > 1e-9]


def compare(table: PriceTable, page: str) -> tuple[int, list[str]]:
    """(the number of page rows compared with a model, the differences as lines of text). ValueError when the page
    has no "Model pricing" table or the table has lost a price column."""
    by_display = {model.display: model for model in table.models()}
    rows = table_after(page, "Model pricing")
    if rows is None:
        raise ValueError("the page has no table under the heading 'Model pricing'")
    columns = _columns(rows[0], [words for _, words in RATES], "Model pricing")
    labels = [label for label, _ in RATES]
    problems: list[str] = []
    unknown: set[str] = set()
    checked = 0

    def model_named(name: str):
        model = by_display.get(name.removeprefix("Claude ").strip())
        if model is None and name not in unknown:
            unknown.add(name)
            problems.append(f"{name} is on the page and not in prices.json")
        return model

    for cells in rows[1:]:
        if len(cells) <= max(columns):
            raise ValueError(f"a row of the Model pricing table is shorter than its header: {cells}")
        name, over = split_name(cells[0])
        model = model_named(name)
        if model is None:
            continue
        seen = [usd(cells[i]) for i in columns]
        checked += 1
        if over is None:
            problems += _differences(model.id, labels, seen, astuple(model.rates))
        elif model.long_prompt is None:
            problems.append(f"{model.id}: the page has a rate for prompts over {over:,} tokens, prices.json has none")
        elif model.long_prompt[0] != over:
            problems.append(f"{model.id}: the page's long-prompt rates start above {over:,} tokens, "
                            f"prices.json's above {model.long_prompt[0]:,}")
        else:
            problems += _differences(model.id, labels, seen, astuple(model.long_prompt[1]),
                                     f" for prompts over {over:,} tokens")

    fast = table_after(page, "Fast mode pricing")
    if fast is not None:
        lowered = [cell.lower() for cell in fast[0]]
        if "input" in lowered and "output" in lowered:
            where = [lowered.index("input"), lowered.index("output")]
            for cells in fast[1:]:
                if len(cells) <= max(where):
                    continue
                model = model_named(split_name(cells[0])[0])
                if model is None:
                    continue
                checked += 1
                if model.fast is None:
                    problems.append(f"{model.id}: the page has fast rates, prices.json has none")
                else:
                    problems += _differences(model.id, ["fast input", "fast output"],
                                             [usd(cells[i]) for i in where], [model.fast.input, model.fast.output])
    return checked, problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare ccs stat's bundled prices with the official pricing page.")
    parser.add_argument("--page", metavar="FILE", help="a saved copy of the page's Markdown (default: download it)")
    args = parser.parse_args(argv)
    try:
        page = Path(args.page).read_text(encoding="utf-8") if args.page else download()
        checked, problems = compare(PriceTable.bundled(), page)
    except (OSError, ValueError) as error:
        print(f"check_prices: {error}", file=sys.stderr)
        return 2
    source = args.page or PAGE_URL
    if problems:
        print("\n".join(problems))
        print(f"check_prices: {len(problems)} difference(s) between {source} and prices.json")
        return 1
    print(f"check_prices: the {checked} rows of {source} that prices.json has match it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
