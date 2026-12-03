"""Checks ccs stat's prices against Claude Code's own ledger (`cost-state` records) on the real archive. Prints
aggregates only.

    CCSTAT_DATA_DIR=<folder used by check_tokens.py> uv run python scripts/check_cost_state.py

For every session and model where the archive's token counts equal the ledger's exactly, the cost ccs stat computes
must equal the ledger's costUSD (within 0.5 %). Over all sessions it also prints how much of the ledger the
transcripts explain: the rest is calls Claude Code makes without writing them to a transcript.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ccs.stat import paths  # noqa: E402
from ccs.stat.ingest.store import Store  # noqa: E402
from ccs.stat.pricing import PriceTable  # noqa: E402

LEDGER_KEYS = ("inputTokens", "outputTokens", "cacheCreationEphemeral5mInputTokens",
               "cacheCreationEphemeral1hInputTokens", "cacheReadInputTokens")


def main() -> int:
    config = paths.config_dir()
    data = Path(os.environ["CCSTAT_DATA_DIR"])
    store = Store.open(paths.archive_path(config, data))
    prices = PriceTable.bundled()  # the shipped prices, which the release is checked against: not a price cache
    ours: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0, 0, 0, 0, 0, 0.0])
    for sid, model, i, o, w5, w1, r, speed, geo, ws in store.conn.execute(
            "SELECT session_id, model, input, output, cache_write_5m, cache_write_1h, cache_read, speed, geo, "
            "web_search FROM messages"):
        acc = ours[(sid, prices.normalize(model))]
        for k, v in enumerate((i, o, w5, w1, r)):
            acc[k] += v or 0
        acc[5] += prices.cost(model, input=i or 0, output=o or 0, cache_write_5m=w5 or 0, cache_write_1h=w1 or 0,
                              cache_read=r or 0, speed=speed, geo=geo, web_search=ws or 0) or 0.0
    ratios, exact_pairs, pairs = [], 0, 0
    ledger_total = ours_total = 0.0
    session_ratios = []
    for sid, total, usage in store.conn.execute("SELECT session_id, total_cost, model_usage FROM cost_state"):
        ledger_total += total or 0
        session_ours = sum(v[5] for (s, _), v in ours.items() if s == sid)
        ours_total += session_ours
        if total:
            session_ratios.append(session_ours / total)
        for model, u in (json.loads(usage) if usage else {}).items():
            pairs += 1
            mine = ours.get((sid, prices.normalize(model)))
            if mine is None:
                continue
            if [mine[k] for k in range(5)] == [u.get(key) or 0 for key in LEDGER_KEYS] and u.get("costUSD"):
                exact_pairs += 1
                ratios.append(mine[5] / u["costUSD"])
    print(f"session/model pairs in the ledger: {pairs}, with exactly equal tokens: {exact_pairs}")
    if ratios:
        worst = max(abs(x - 1) for x in ratios)
        print(f"price check on equal-token pairs: median ratio {statistics.median(ratios):.6f}, "
              f"worst deviation {worst:.2e}")
    print(f"transcripts explain {ours_total / ledger_total:.4f} of the ledger's total cost "
          f"(per session: median {statistics.median(session_ratios):.3f}, "
          f"p10 {statistics.quantiles(session_ratios, n=10)[0]:.3f})")
    ok = bool(ratios) and max(abs(x - 1) for x in ratios) <= 0.005
    print("RESULT:", "prices match Claude Code" if ok else "price mismatch")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
