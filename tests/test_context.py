import json
import re
from pathlib import Path

from ccs import cli
from ccs.cli import DIM, HIT, RESET, changes_line, row, title_lines, usage_lines
from ccs.index import CACHE_VERSION, load_sessions
from ccs.pricing import context_window
from ccs.sessions import Session, Usage, parse_session, rename_session

SID = "11111111-2222-3333-4444-555555555555"
PRICES = {
    "claude-opus-5-5": {"input": 4e-6, "output": 2e-5, "cache_write": 5e-6, "cache_write_1h": 8e-6,
                        "cache_read": 2e-7, "context": 1_000_000},
    "claude-sonnet-4-5": {"input": 3e-6, "output": 1.5e-5, "cache_write": 3.75e-6, "cache_write_1h": 6e-6,
                          "cache_read": 3e-7, "context": 200_000},
}
ANSI = re.compile(r"\033\[[0-9;]*m")


def response(msg_id, input_tokens, written, read, model="claude-opus-5-5", **extra):
    return {"type": "assistant", "sessionId": SID, "timestamp": "2026-11-20T10:00:05Z", "requestId": msg_id,
            "message": {"id": msg_id, "model": model, "stop_reason": "end_turn", "content": [],
                        "usage": {"input_tokens": input_tokens, "cache_creation_input_tokens": written,
                                  "cache_read_input_tokens": read, "output_tokens": 50}}, **extra}


def test_context_is_what_the_last_main_response_had_in_its_window(tmp_path):
    path = tmp_path / "-code-api" / f"{SID}.jsonl"
    path.parent.mkdir()
    records = [
        {"type": "user", "sessionId": SID, "timestamp": "2026-11-20T10:00:00Z", "message": {"content": "go"}},
        response("m1", 10, 20_000, 0),
        response("m2", 5, 1_000, 300_000),
        response("m3", 1, 0, 900_000, model="claude-sonnet-4-5", isSidechain=True),  # a subagent's window
        response("m4", 0, 0, 0, model="<synthetic>"),  # an error message, no real response
    ]
    path.write_text("\n".join(json.dumps(r) for r in records))
    s = parse_session(path)
    assert (s.context, s.model) == (301_005, "claude-opus-5-5")


def test_context_window_comes_from_the_table_and_grows_when_a_session_proves_it():
    assert context_window("claude-opus-5-5", PRICES, 10) == 1_000_000
    assert context_window("claude-sonnet-4-5-20250929", PRICES, 10) == 200_000
    assert context_window("claude-unknown-9", {}, 150_000) == 200_000      # no table: the classic window
    assert context_window("claude-unknown-9", {}, 450_000) == 1_000_000    # past 200K, so it had 1M


def session(context, model="claude-opus-5-5"):
    return Session(id="a", file="f", cwd="/code/api", title="t", first_ts=1e9, last_ts=1e9,
                   context=context, model=model)


def test_ctx_column_is_coloured_by_how_full_the_window_is():
    cells = {pct: row(session(pct * 10_000), PRICES, {}, color=True).split("\t")[5] for pct in (12, 50, 79, 80, 96)}
    assert ANSI.sub("", cells[12]).strip() == "12%" and "\033[32m" in cells[12]  # green
    assert "\033[33m" in cells[50] and "\033[33m" in cells[79]            # yellow
    assert "\033[31m" in cells[80] and "\033[31m" in cells[96]            # red
    plain = row(session(120_000), PRICES, {}).split("\t")[5]
    assert plain.strip() == "12%" and "\033[" not in plain                 # --list stays plain


def test_preview_shows_context_and_cache_bars():
    s = session(412_000)
    s.usage = Usage()
    s.usage.add("claude-opus-5-5", {"input_tokens": 1_000, "cache_creation_input_tokens": 3_000,
                                    "cache_read_input_tokens": 96_000})
    context, cache = (ANSI.sub("", line) for line in usage_lines(s, PRICES))
    assert context.startswith("Context    ████████▏") and context.endswith("41%  412K of 1M tokens · claude-opus-5-5")
    assert cache.startswith("Cache      ███████████████████▏") and cache.endswith("96%  of input read from the prompt cache")
    assert usage_lines(session(0), PRICES) == []  # nothing known yet: no lines


def titled(title, added=0, removed=0):
    s = session(0)
    s.title, s.lines_added, s.lines_removed = title, added, removed
    return s


def plain(lines):
    return [ANSI.sub("", line) for line in lines]


def test_preview_names_the_session_first_under_the_caption_title():
    """The list has no TITLE column: the preview's first line gives the whole title in the colours of the folder and
    branch under it, a dim caption and the value as it is, and a long one goes on under its first word."""
    lines = title_lines(titled("Rotate refresh tokens on every use and revoke the whole family", 1_234, 56), 40)
    assert lines == [f"{DIM}Title      {RESET}Rotate refresh tokens on",
                     "           every use and revoke the",
                     "           whole family"]


def test_a_title_pages_long_keeps_to_a_few_lines():
    """A first prompt stands in for a missing title, and a pasted one can be pages long: the title ends in … after
    a few lines, so the conversation stays in view."""
    lines = plain(title_lines(titled(" ".join(["word"] * 1000)), 40))
    assert len(lines) < 10 and lines[-1].endswith("…")
    assert all(len(line) <= 40 for line in lines)


def test_an_untitled_session_does_not_look_named():
    (line,) = title_lines(titled(""), 40)
    assert ANSI.sub("", line) == "Title      (untitled)"
    assert line.endswith(f"{DIM}(untitled){RESET}")


def test_wide_characters_take_two_cells():
    assert plain(title_lines(titled("修复 退款 服务 重试 策略 测试"), 31)) == ["Title      修复 退款 服务 重试",
                                                                       "           策略 测试"]


def test_preview_shows_the_lines_claude_changed_on_a_line_of_their_own():
    line = changes_line(titled("Fix the refund worker", 1_234, 56))
    assert ANSI.sub("", line) == "Changes    +1,234 -56 lines"
    assert "\033[32m+1,234" in line and "\033[31m-56" in line  # plus green, minus red


def titled_transcript(tmp_path, monkeypatch):
    monkeypatch.setenv("FZF_PREVIEW_COLUMNS", "40")
    monkeypatch.setattr(cli, "CACHE_DIR", tmp_path / "cache")
    path = tmp_path / "-code-api" / f"{SID}.jsonl"
    path.parent.mkdir()
    records = [
        {"type": "user", "sessionId": SID, "timestamp": "2026-11-20T10:00:00Z", "cwd": "/code/api",
         "gitBranch": "PAY-512", "message": {"content": "go"}},
        {"type": "custom-title", "customTitle": "Rotate refresh tokens on every use and revoke the whole family",
         "sessionId": SID},
    ]
    path.write_text("\n".join(json.dumps(r) for r in records))
    return path


def test_preview_gives_the_title_first_then_the_details(tmp_path, monkeypatch, capsys):
    cli.print_preview(titled_transcript(tmp_path, monkeypatch))
    assert plain(capsys.readouterr().out.split("\n"))[:9] == [
        "Title      Rotate refresh tokens on",
        "           every use and revoke the",
        "           whole family",
        "Folder     /code/api",
        "Branch     PAY-512",
        f"Session ID {SID}",
        "Changes    +0 -0 lines",
        "",
        "Prompts    1, newest first",
    ]


def test_preview_highlights_the_words_searched_for_in_the_title(tmp_path, monkeypatch, capsys):
    """The list shows no title, so the preview's says why a session matched when only its title did."""
    cli.print_preview(titled_transcript(tmp_path, monkeypatch), ["REFRESH"])
    assert f"{HIT}refresh{RESET}" in capsys.readouterr().out.split("\n")[0]


def indexed_as(cache_dir, path, **fields):
    """Make the list's index hold `fields` for the session at `path`, as if it had counted them."""
    cache_file = cache_dir / f"index-v{CACHE_VERSION}.json"
    data = json.loads(cache_file.read_text())
    data["sessions"][str(path)]["session"].update(fields)
    cache_file.write_text(json.dumps(data))


def test_preview_takes_the_lines_changed_and_tokens_from_the_lists_index(tmp_path, monkeypatch, capsys):
    """Counting them means reading every subagent's transcript too: a second for a long session with a hundred
    subagents, on each move of the cursor. The list's index has them already."""
    path = titled_transcript(tmp_path, monkeypatch)
    load_sessions(tmp_path, cli.CACHE_DIR)  # the list reads the session into its index
    indexed_as(cli.CACHE_DIR, path, lines_added=7, lines_removed=2)
    cli.print_preview(path)
    assert "Changes    +7 -2 lines" in plain(capsys.readouterr().out.split("\n"))


def test_preview_reads_the_title_from_the_transcript_itself(tmp_path, monkeypatch, capsys):
    """A rename shows at once, before the list reads the session again."""
    path = titled_transcript(tmp_path, monkeypatch)
    load_sessions(tmp_path, cli.CACHE_DIR)
    rename_session(path, SID, "Rotate tokens")
    cli.print_preview(path)
    assert plain(capsys.readouterr().out.split("\n"))[0] == "Title      Rotate tokens"

