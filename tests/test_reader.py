"""Reading JSONL transcripts: kinds skipped by their first bytes, broken lines, and a last line Claude Code is
still writing. Lines are written the way Claude Code writes them: compact JSON."""

from __future__ import annotations

import json

from ccstat.ingest.reader import iter_records


def compact(obj: object) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode() + b"\n"


SKIPPED_KINDS = ("api-request", "api-request-blob", "api-request-shape", "file-history-snapshot",
                 "file-history-delta", "session-owner", "last-prompt", "queue-operation", "atis-latch",
                 "isolation-latch", "tools-used", "mode")


def test_reader_skips_unparseable_and_skipped_prefix_lines(tmp_path):
    first = compact({"type": "user", "uuid": "u1"})
    skipped = [compact({"type": kind, "secret": "never read"}) for kind in SKIPPED_KINDS]
    plain_attachment = compact({"parentUuid": "p1", "isSidechain": False, "type": "attachment",
                                "attachment": {"type": "skill_listing"}, "uuid": "x1"})
    late_attachment = compact({"parentUuid": "p2", "attachment": {"type": "edited_text_file", "pad": "z" * 3000},
                               "type": "attachment", "uuid": "x2"})
    hook_error = compact({"parentUuid": "p3", "isSidechain": False, "type": "attachment",
                          "attachment": {"type": "hook_non_blocking_error", "hookEvent": "PreToolUse"}, "uuid": "h1"})
    broken = b'{"type":"user","uuid":\n'
    blank = b"\n"
    not_an_object = b"[1,2,3]\n"
    permission_mode = compact({"type": "permission-mode", "permissionMode": "plan"})
    mode_like = compact({"type": "mode-switch", "uuid": "m1"})
    last = compact({"type": "assistant", "uuid": "a1"})
    lines = [first, *skipped, plain_attachment, late_attachment, broken, blank, not_an_object, hook_error,
             permission_mode, mode_like, last]
    path = tmp_path / "t.jsonl"
    path.write_bytes(b"".join(lines))

    def end_of(line: bytes) -> int:
        return sum(len(x) for x in lines[: lines.index(line) + 1])

    assert list(iter_records(path)) == [
        (end_of(first), json.loads(first)),
        (end_of(hook_error), json.loads(hook_error)),
        (end_of(permission_mode), json.loads(permission_mode)),
        (end_of(mode_like), json.loads(mode_like)),
        (end_of(last), json.loads(last)),
    ]


def test_reader_stops_before_an_unterminated_last_line(tmp_path):
    first, second, third = compact({"n": 1}), compact({"n": 2}), compact({"n": 3})
    path = tmp_path / "t.jsonl"

    path.write_bytes(first + second + third[:4])
    assert list(iter_records(path)) == [(len(first), {"n": 1}), (len(first) + len(second), {"n": 2})]

    path.write_bytes(first + second + third[:-1])  # a whole object, but its newline is not written yet
    assert [r["n"] for _, r in iter_records(path)] == [1, 2]
    assert list(iter_records(path, start=len(first))) == [(len(first) + len(second), {"n": 2})]

    with path.open("ab") as f:
        f.write(b"\n")
    assert list(iter_records(path, start=len(first) + len(second))) == [(len(first + second + third), {"n": 3})]
