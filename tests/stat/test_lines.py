"""Counting the lines an edit added and removed: from a structuredPatch, from a file's text and by a line diff
(spec §6.4)."""

from __future__ import annotations

from ccs.stat.ingest.lines import count_patch, count_text_lines, diff_counts


def test_patch_lines_count_plus_and_minus_only():
    patch = [
        {"oldStart": 1, "oldLines": 3, "newStart": 1, "newLines": 4,
         "lines": [" keep", "-old one", "+new one", "+new two", " keep", "\\ No newline at end of file"]},
        {"oldStart": 10, "oldLines": 3, "newStart": 11, "newLines": 2,
         "lines": ["-gone", "-", "+back", "", " context"]},
    ]

    assert count_patch(patch) == (3, 3)


def test_patch_with_odd_hunks_counts_what_it_can():
    assert count_patch([]) == (0, 0)
    assert count_patch([{"lines": None}, "not a hunk", {}, {"lines": ["+a", 5, None, "-b", ["+c"]]}]) == (1, 1)


def test_text_lines_count_a_final_newline_as_one_more_line_as_claude_code_does():
    # Claude Code's own ledger (cost-state) counts the newlines of a written text plus one. Counting the same way
    # makes ccs stat's totals agree with it: on real data, exact in 242 of 252 sessions against 150 with splitlines().
    assert count_text_lines("") == 0
    assert count_text_lines("one") == 1
    assert count_text_lines("one\n") == 2
    assert count_text_lines("a\nb") == 2
    assert count_text_lines("a\nb\n") == 3
    assert count_text_lines("one\n\nthree") == 3
    assert count_text_lines("\n") == 2
    assert count_text_lines("one\r\ntwo\r\n") == 3  # a Windows line end is one line end


def test_line_diff_counts_a_replaced_block_as_removed_and_added():
    assert diff_counts("a\nb\nc\nd\n", "a\nB\nC\nd\ne\n") == (3, 2)  # b, c → B, C and a new e
    assert diff_counts("", "x\ny") == (2, 0)
    assert diff_counts("x\ny\n", "") == (0, 2)
    assert diff_counts("same\n", "same") == (0, 0)
    assert diff_counts("", "") == (0, 0)
