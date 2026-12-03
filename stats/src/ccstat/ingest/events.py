"""Events of a session (spec §6.4): context compactions, turn durations, interruptions, slash commands, hook errors
and linked pull requests. An event keeps a kind, a name, a number and a short detail, never text: a slash command
keeps its name without its arguments, a hook error the hook event without its output."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .facts import EventFact
from .fields import as_dict, as_int, as_number, as_text, parse_ts, record_id, session_of, storable, text_of

if TYPE_CHECKING:
    from .discover import TranscriptFile
    from .parse import ParseState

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
        attachment = as_dict(record.get("attachment"))
        if attachment.get("type") == "hook_non_blocking_error":
            _add(record, state, "hook_error", name=as_text(attachment.get("hookEvent")))
    elif kind == "pr-link":
        _pull_request(record, state)


def _system(record: dict, state: ParseState) -> None:
    subtype = record.get("subtype")
    if subtype == "compact_boundary":
        meta = as_dict(record.get("compactMetadata"))
        after = as_int(meta.get("postTokens"))
        _add(record, state, "compaction", name=as_text(meta.get("trigger")), value=as_number(meta.get("preTokens")),
             detail=None if after is None else str(after))
    elif subtype == "turn_duration":
        ms = as_number(record.get("durationMs"))
        _add(record, state, "turn", value=None if ms is None else ms / 1000)


def _user(record: dict, state: ParseState) -> None:
    """An interruption, or a slash command the person typed; at most one event per line. Meta lines, such as a
    skill Claude ran by itself, are neither."""
    if record.get("isMeta") or record.get("isCompactSummary"):
        return
    message = record.get("message")
    text = text_of(message.get("content") if isinstance(message, dict) else None).lstrip()
    # Claude Code marks an interruption with interruptedMessageId and the text, or with the text alone in versions
    # before the id: either mark makes the one interruption of the line.
    if text.startswith(_INTERRUPTED) or as_text(record.get("interruptedMessageId")):
        _add(record, state, "interrupt", name="tool" if text.startswith(_INTERRUPTED_TOOL) else "prompt")
    elif text.startswith("<command-"):  # a command line starts with its tags; a prompt that quotes them does not
        match = _COMMAND_NAME.search(text)
        if match:
            _add(record, state, "slash", name="/" + storable(match.group(1)))


def _pull_request(record: dict, state: ParseState) -> None:
    """A pull request linked to the session. Claude Code writes the link again and again, so only the first one in
    the file counts, and its time dates the link."""
    repo, number = as_text(record.get("prRepository")), as_int(record.get("prNumber"))
    if repo is None or number is None:
        return
    detail = f"{repo}#{number}"
    link = (session_of(record, state.tf), detail)
    if link in state.linked_prs:
        return
    state.linked_prs.add(link)
    _add(record, state, "pr", detail=detail)


def _add(record: dict, state: ParseState, kind: str, *, name: str | None = None, value: float | None = None,
         detail: str | None = None) -> None:
    state.facts.events.append(EventFact(
        id=record_id(record, state.tf.path, state.offset), session_id=session_of(record, state.tf),
        agent_kind=state.tf.kind, ts=parse_ts(record.get("timestamp")), kind=kind, name=name, value=value,
        detail=detail))
