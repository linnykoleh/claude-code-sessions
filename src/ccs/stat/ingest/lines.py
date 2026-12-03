"""Counts the lines an edit added and removed (spec §6.4): from the structuredPatch of its result, from the text it
wrote, or with a line diff of the old and new text when the result has no details. Only the counts leave this
module; the text it reads is never kept."""

from __future__ import annotations

import difflib


def count_patch(structured_patch: list[dict]) -> tuple[int, int]:
    """Lines added and removed by a structuredPatch: the lines of its hunks that start with '+' and with '-'."""
    added = removed = 0
    for hunk in structured_patch:
        lines = hunk.get("lines") if isinstance(hunk, dict) else None
        if not isinstance(lines, list):
            continue
        for line in lines:
            if type(line) is not str:
                continue
            if line.startswith("+"):
                added += 1
            elif line.startswith("-"):
                removed += 1
    return added, removed


def count_text_lines(text: str) -> int:
    """The lines of a written text as Claude Code counts them in its own ledger (cost-state): '' has none, any other
    text one more than its newlines, so a final newline adds an empty last line. Counting the same way makes ccs stat's
    totals agree with Claude Code's: on real data exactly in 242 of 252 sessions, against 150 when a final newline
    added no line."""
    return text.count("\n") + 1 if text else 0


def diff_counts(old: str, new: str) -> tuple[int, int]:
    """Lines added and removed from `old` to `new` by a line diff. A replaced block counts its old lines as removed
    and its new lines as added."""
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False)
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag != "equal":
            removed += old_end - old_start
            added += new_end - new_start
    return added, removed
