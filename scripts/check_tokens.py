"""Checks ccs stat's archive against an independent count over the real transcripts. Prints aggregates only:
never a prompt, a response, a command or a path inside a project.

    uv run python scripts/check_tokens.py            # reads $CLAUDE_CONFIG_DIR or ~/.claude
    CCSTAT_DATA_DIR=/tmp/x uv run python scripts/check_tokens.py

The independent count walks the same files with its own code: every assistant line, deduplicated by message.id
(keeping the line with the most output tokens), without the parser, the reader or the store. Then it syncs a
fresh archive and compares token sums per kind, the number of responses and the rate-limit refusals (429).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ccs.stat import paths  # noqa: E402
from ccs.stat.ingest.store import Store  # noqa: E402
from ccs.stat.ingest.sync import sync  # noqa: E402

KINDS = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read")


def transcript_files(config: Path) -> list[Path]:
    projects = config / "projects"
    files = list(projects.glob("*/*.jsonl"))
    files += projects.glob("*/*/subagents/agent-*.jsonl")
    files += projects.glob("*/*/subagents/workflows/wf_*/agent-*.jsonl")
    return [f for f in files if f.is_file() and not f.is_symlink()]


def independent_count(config: Path) -> tuple[dict[str, int], int, Counter]:
    best: dict[str, tuple[int, tuple[int, ...]]] = {}
    refusals: dict[str, str] = {}
    for path in transcript_files(config):
        with path.open("rb") as fh:
            for line in fh:
                if b'"assistant"' not in line or not line.endswith(b"\n"):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict) or record.get("type") != "assistant":
                    continue
                if record.get("isApiErrorMessage"):
                    if record.get("apiErrorStatus") == 429:
                        window = (record.get("quotaLimits") or {}).get("rateLimitType") or "unknown"
                        refusals[record.get("uuid") or str(len(refusals))] = window
                    continue
                message = record.get("message") or {}
                if message.get("model") == "<synthetic>" or not message.get("id"):
                    continue
                usage = message.get("usage") or {}
                creation = usage.get("cache_creation_input_tokens") or 0
                one_hour = min((usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0, creation)
                tokens = (usage.get("input_tokens") or 0, usage.get("output_tokens") or 0, creation - one_hour,
                          one_hour, usage.get("cache_read_input_tokens") or 0)
                old = best.get(message["id"])
                if old is None or tokens[1] > old[0]:
                    best[message["id"]] = (tokens[1], tokens)
    sums = {kind: sum(t[i] for _, t in best.values()) for i, kind in enumerate(KINDS)}
    return sums, len(best), Counter(refusals.values())


def archive_count(config: Path, data: Path) -> tuple[dict[str, int], int, Counter, float, float]:
    store = Store.open(paths.archive_path(config, data))
    started = time.monotonic()
    report = sync(store, config)
    cold = time.monotonic() - started
    started = time.monotonic()
    sync(store, config)
    warm = time.monotonic() - started
    row = store.conn.execute(
        "SELECT SUM(input), SUM(output), SUM(cache_write_5m), SUM(cache_write_1h), SUM(cache_read), COUNT(*) "
        "FROM messages WHERE is_extra = 0").fetchone()
    sums = dict(zip(KINDS, row[:5], strict=True))
    refusals = Counter(dict(store.conn.execute(
        "SELECT detail, COUNT(*) FROM events WHERE kind = 'api_error' AND value = 429 GROUP BY detail").fetchall()))
    print(f"sync: {report.files_total} files, {report.files_parsed} read, cold {cold:.1f} s, warm {warm:.2f} s")
    return sums, row[5], refusals, cold, warm


def main() -> int:
    config = paths.config_dir()
    data = Path(os.environ.get("CCSTAT_DATA_DIR") or tempfile.mkdtemp(prefix="ccstat-check-"))
    print(f"config: {config}   archive folder: {data}")
    expected, responses, refusals = independent_count(config)
    got, got_responses, got_refusals, _, _ = archive_count(config, data)
    ok = True
    for kind in KINDS:
        same = expected[kind] == got[kind]
        ok &= same
        print(f"{kind:>15}: independent {expected[kind]:>15,}  archive {got[kind]:>15,}  {'ok' if same else 'DIFF'}")
    same = responses == got_responses
    ok &= same
    print(f"{'responses':>15}: independent {responses:>15,}  archive {got_responses:>15,}  {'ok' if same else 'DIFF'}")
    same = refusals == got_refusals
    ok &= same
    print(f"{'429 by window':>15}: independent {dict(refusals)}  archive {dict(got_refusals)}",
          "ok" if same else "DIFF")
    print("RESULT:", "all equal" if ok else "differences found")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
