"""Events of a session (spec §6.4): context compactions, turn durations, interruptions, slash commands, hook errors
and linked pull requests. An event keeps a kind, a name, a number and a short detail, never text: a slash command
keeps its name without its arguments, a hook error the hook event without its output."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .facts import EventFact
from .parse import EXTRACTORS, ParseState, _dict, _int, _number, _text, parse_ts, record_id

if TYPE_CHECKING:
    from .discover import TranscriptFile

_INTERRUPTED = "[Request interrupted by user"
_INTERRUPTED_TOOL = "[Request interrupted by user for tool use"
_COMMAND_NAME = re.compile(r"<command-name>\s*/?([^<\s]{1,80})\s*</command-name>")


def extract_events(record: dict, tf: TranscriptFile, state: ParseState) -> None:
    """Compactions and turn durations from system lines, interruptions and slash commands from user lines, hook
    errors from attachments and pull requests from pr-link lines."""
    kind = record.get("type")
    if kind == "system":
        _system(record, state)
    elif kind == "user":
        _user(record, state)
    elif kind == "attachment":
        attachment = _dict(record.get("attachment"))
        if attachment.get("type") == "hook_non_blocking_error":
            _add(record, state, "hook_error", name=_text(attachment.get("hookEvent")))
    elif kind == "pr-link":
        _pull_request(record, state)


def _system(record: dict, state: ParseState) -> None:
    subtype = record.get("subtype")
    if subtype == "compact_boundary":
        meta = _dict(record.get("compactMetadata"))
        after = _int(meta.get("postTokens"))
        _add(record, state, "compaction", name=_text(meta.get("trigger")), value=_number(meta.get("preTokens")),
             detail=None if after is None else str(after))
    elif subtype == "turn_duration":
        ms = _number(record.get("durationMs"))
        _add(record, state, "turn", value=None if ms is None else ms / 1000)


def _user(record: dict, state: ParseState) -> None:
    """An interruption, or a slash command the person typed. Meta lines, such as a skill Claude ran by itself, are
    neither."""
    if record.get("isMeta") or record.get("isCompactSummary"):
        return
    message = record.get("message")
    text = _text_of(message.get("content") if isinstance(message, dict) else None).lstrip()
    if text.startswith(_INTERRUPTED) or _text(record.get("interruptedMessageId")):
        _add(record, state, "interrupt", name="tool" if text.startswith(_INTERRUPTED_TOOL) else "prompt")
    elif text.startswith("<command-"):  # a command line starts with its tags; a prompt that quotes them does not
        match = _COMMAND_NAME.search(text)
        if match:
            _add(record, state, "slash", name="/" + match.group(1))


def _pull_request(record: dict, state: ParseState) -> None:
    """A pull request linked to the session. Claude Code writes the link again and again, so only the first one in
    the file counts, and its time dates the link."""
    repo, number = _text(record.get("prRepository")), _int(record.get("prNumber"))
    if repo is None or number is None:
        return
    detail = f"{repo}#{number}"
    session_id = _session_id(record, state)
    if any(e.kind == "pr" and e.detail == detail and e.session_id == session_id for e in state.facts.events):
        return
    _add(record, state, "pr", detail=detail)


def _add(record: dict, state: ParseState, kind: str, *, name: str | None = None, value: float | None = None,
         detail: str | None = None) -> None:
    state.facts.events.append(EventFact(
        id=record_id(record, state), session_id=_session_id(record, state), agent_kind=state.tf.kind,
        ts=parse_ts(record.get("timestamp")), kind=kind, name=name, value=value, detail=detail))


def _session_id(record: dict, state: ParseState) -> str:
    return _text(record.get("sessionId")) or state.tf.session_id


def _text_of(content: object) -> str:
    """The text of a user line: its string, or its text blocks joined."""
    if type(content) is str:
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(block["text"] for block in content
                     if isinstance(block, dict) and block.get("type") == "text" and type(block.get("text")) is str)


EXTRACTORS.append(extract_events)
