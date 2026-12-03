"""Checks the lines added and removed that ccs stat counts against Claude Code's own ledger (`cost-state` records)
on the real archive. Prints aggregates only.

    CCSTAT_DATA_DIR=<folder used by check_tokens.py> uv run python scripts/check_lines.py

Claude Code counts lines of Edit/Write/MultiEdit/NotebookEdit in the main session and its agents, not Bash
edits. The research baseline (2026-12-02): exact in 146 of 248 sessions, within ±2 % in 86 more.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ccs.stat import paths  # noqa: E402
from ccs.stat.ingest.store import Store  # noqa: E402


def main() -> int:
    store = Store.open(paths.archive_path(paths.config_dir(), Path(os.environ["CCSTAT_DATA_DIR"])))
    ours = {sid: (a or 0, r or 0) for sid, a, r in store.conn.execute(
        "SELECT session_id, SUM(added), SUM(removed) FROM edits GROUP BY session_id")}
    exact = close = off = 0
    tot_ours = [0, 0]
    tot_ledger = [0, 0]
    for sid, added, removed in store.conn.execute("SELECT session_id, lines_added, lines_removed FROM cost_state"):
        a, r = ours.get(sid, (0, 0))
        tot_ours[0] += a
        tot_ours[1] += r
        tot_ledger[0] += added or 0
        tot_ledger[1] += removed or 0
        if (a, r) == (added, removed):
            exact += 1
        elif abs(a + r - (added or 0) - (removed or 0)) <= 0.02 * max(1, (added or 0) + (removed or 0)):
            close += 1
        else:
            off += 1
    total = exact + close + off
    print(f"sessions with a ledger: {total}; exact {exact}, within ±2 % {close}, off {off}")
    print(f"totals: ccs stat +{tot_ours[0]:,} −{tot_ours[1]:,}   ledger +{tot_ledger[0]:,} −{tot_ledger[1]:,}")
    ok = total > 0 and exact + close >= 0.9 * total
    print("RESULT:", "lines agree with Claude Code" if ok else "lines differ more than the research baseline")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
