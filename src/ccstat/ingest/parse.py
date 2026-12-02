"""Turns one transcript into facts (spec §6.4). Every record goes through each function in EXTRACTORS, which add
facts to the file's ParseState, and after the last record each function in FINISHERS closes what is still open.
Other parts of the parser (tools.py, events.py) append their own functions to these lists when they are imported,
which the end of this module does. Records are attributed by their own sessionId and agentId, never by the folder
they sit in.

Claude Code writes each content block of a response as its own line, and every line repeats the response's usage,
so responses are deduplicated by message id, keeping the line with the most output tokens."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from .discover import TranscriptFile
from .facts import CostStateFact, EventFact, FileFacts, MessageFact, PromptFact, SessionFacts
from .reader import iter_records

PARSER_VERSION: int = 2  # bump when the facts change, so every file is read again

SYNTHETIC = "<synthetic>"  # Claude Code's own placeholder responses: no tokens, never counted
UNKNOWN_MODEL = "unknown"  # a response without a model id: its tokens count, its cost is unknown
_CACHE_TTL = {"1h": 3600, "5m": 300}
_LABELS = {"ai-title": "aiTitle", "custom-title": "customTitle", "agent-name": "agentName"}
_NOT_TYPED = ("<", "[Request interrupted")  # string content that is not a prompt when a record has no origin


@dataclass(slots=True)
class PendingToolUse:
    name: str
    ts: float | None  # None when the record that made the call has no timestamp
    agent_id: str | None
    agent_kind: str
    input: dict


@dataclass
class ParseState:
    """What the extractors share while one file is parsed."""

    tf: TranscriptFile
    facts: FileFacts
    offset: int  # just after the current line
    pending: dict[str, PendingToolUse]  # tool_use id → the call, until its result shows up


Extractor = Callable[[dict, TranscriptFile, ParseState], None]
Finisher = Callable[[ParseState], None]


def parse_file(tf: TranscriptFile) -> FileFacts:
    """The facts of one transcript, each response once."""
    facts = FileFacts()
    state = ParseState(tf=tf, facts=facts, offset=0, pending={})
    extractors = tuple(EXTRACTORS)
    for offset, record in iter_records(tf.path):
        state.offset = offset
        for extract in extractors:
            extract(record, tf, state)
    for finish in tuple(FINISHERS):
        finish(state)
    facts.end_offset = state.offset
    facts.messages = _keep_most_output(facts.messages)
    return facts


def extract_session(record: dict, tf: TranscriptFile, state: ParseState) -> None:
    """Bounds, first cwd, latest version, branches and entry point of the record's session; its title and agent
    name from their own records, where the last one in the file wins and a custom title beats an AI one."""
    kind = record.get("type")
    label = _LABELS.get(kind) if type(kind) is str else None
    if label is not None:
        value = _text(record.get(label))
        if value is None:
            return
        session = _session(record, state)
        if kind == "custom-title":
            session.title, session.title_source = value, "custom"
        elif kind == "ai-title":
            if session.title_source != "custom":
                session.title, session.title_source = value, "ai"
        else:
            session.agent_name = value
        return
    ts = parse_ts(record.get("timestamp"))
    if ts is None:
        return
    session = _session(record, state)
    if session.first_ts is None or ts < session.first_ts:
        session.first_ts = ts
    if session.last_ts is None or ts > session.last_ts:
        session.last_ts = ts
    version = _text(record.get("version"))
    if version and (session.version_ts is None or ts >= session.version_ts):
        session.version, session.version_ts = version, ts
    cwd = _text(record.get("cwd"))
    earliest = cwd is not None and (session.cwd_ts is None or ts < session.cwd_ts)
    if earliest:
        session.cwd, session.cwd_ts = cwd, ts
    entrypoint = _text(record.get("entrypoint"))
    if entrypoint and (earliest or session.entrypoint is None):
        session.entrypoint = entrypoint
    branch = _text(record.get("gitBranch"))
    if branch:
        session.branches.add(branch)


def extract_response(record: dict, tf: TranscriptFile, state: ParseState) -> None:
    """A response of the model with its tokens. An API error such as a 429 is an event, not a response."""
    if record.get("type") != "assistant":
        return
    if record.get("isApiErrorMessage"):
        state.facts.events.append(_api_error(record, state))
        return
    message = record.get("message")
    if not isinstance(message, dict):
        return
    mid = _text(message.get("id"))
    model = _text(message.get("model")) or UNKNOWN_MODEL
    if mid is None or model == SYNTHETIC:
        return
    usage = _dict(message.get("usage"))
    server = _dict(usage.get("server_tool_use"))
    iterations = usage.get("iterations")
    first = _first_message(iterations)
    counted = iterations[first] if first is not None else usage
    # An iteration that does not report its thinking leaves the response's whole thinking on the main row.
    own_thinking = first is not None and isinstance(counted.get("output_tokens_details"), dict)
    inp, out, write_5m, write_1h, read = _tokens(counted)
    main = MessageFact(
        id=mid,
        request_id=_text(record.get("requestId")),
        session_id=_text(record.get("sessionId")) or tf.session_id,
        agent_id=_text(record.get("agentId")) or tf.agent_id,
        agent_kind=tf.kind,
        agent_type=tf.agent_type,
        run_id=tf.run_id,
        model=model,
        ts=parse_ts(record.get("timestamp")),
        input=inp,
        output=out,
        cache_write_5m=write_5m,
        cache_write_1h=write_1h,
        cache_read=read,
        thinking=_thinking(counted if own_thinking else usage),
        web_search=_count(server, "web_search_requests"),
        web_fetch=_count(server, "web_fetch_requests"),
        speed=_text(usage.get("speed")),
        geo=_text(usage.get("inference_geo")),
        effort=_text(record.get("effort")),
        cache_ttl=_CACHE_TTL.get(_text(record.get("promptCacheRequested")) or ""),
        context=inp + write_5m + write_1h + read,
        is_extra=0,
        stop_reason=_text(message.get("stop_reason")),
    )
    state.facts.messages.append(main)
    if first is not None:
        for n, iteration in enumerate(iterations):
            if n != first and isinstance(iteration, dict):
                state.facts.messages.append(_extra(main, n, iteration, record))


def extract_prompt(record: dict, tf: TranscriptFile, state: ParseState) -> None:
    """A prompt the person sent. Only main files have them: the first line of an agent file is its task."""
    if tf.kind != "main" or record.get("type") != "user":
        return
    if record.get("isMeta") or record.get("isSidechain") or record.get("isCompactSummary"):
        return
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    has_image = False
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                block_type = block.get("type")
                if block_type == "tool_result":
                    return
                if block_type == "image":
                    has_image = True
    origin = record.get("origin")
    if origin is not None:
        if not isinstance(origin, dict) or origin.get("kind") != "human":
            return
    elif not isinstance(content, str) or content.startswith(_NOT_TYPED):  # versions that wrote no origin
        return
    uuid = _text(record.get("uuid"))
    if uuid is None:
        return
    state.facts.prompts.append(PromptFact(
        uuid=uuid,
        session_id=_text(record.get("sessionId")) or tf.session_id,
        ts=parse_ts(record.get("timestamp")),
        source=_text(record.get("promptSource")) or "unknown",
        permission_mode=_text(record.get("permissionMode")),
        has_image=has_image,
    ))


def extract_cost_state(record: dict, tf: TranscriptFile, state: ParseState) -> None:
    """Claude Code's own totals for a session; a later record in the file replaces an earlier one."""
    if record.get("type") != "cost-state":
        return
    session_id = _text(record.get("sessionId")) or tf.session_id
    start_ms = _number(record.get("startTime"))
    state.facts.cost_states[session_id] = CostStateFact(
        session_id=session_id,
        start_time=None if start_ms is None else start_ms / 1000,
        total_cost=_number(record.get("totalCostUSD")),
        lines_added=_int(record.get("totalLinesAdded")),
        lines_removed=_int(record.get("totalLinesRemoved")),
        duration_ms=_number(record.get("totalDuration")),
        api_duration_ms=_number(record.get("totalAPIDuration")),
        unknown_model_cost=bool(record.get("hasUnknownModelCost")),
        model_usage=json.dumps(_numbers_by_model(record.get("modelUsage")), sort_keys=True),
    )


EXTRACTORS: list[Extractor] = [extract_session, extract_response, extract_prompt, extract_cost_state]
FINISHERS: list[Finisher] = []  # run once after a file's last record


def parse_ts(value: object) -> float | None:
    """Claude Code's timestamp ('2026-11-20T10:00:00.000Z') as UTC epoch seconds; None when there is none."""
    if type(value) is not str:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def record_id(record: dict, state: ParseState) -> str:
    """The record's uuid, else an id made from where the record sits in its file."""
    return _text(record.get("uuid")) or hashlib.sha1(f"{state.tf.path}:{state.offset}".encode()).hexdigest()[:16]


def _api_error(record: dict, state: ParseState) -> EventFact:
    status = _int(record.get("apiErrorStatus"))
    error = _text(record.get("error"))
    cause = status or error
    window = (_text(_dict(record.get("quotaLimits")).get("rateLimitType"))
              or _text(_dict(_dict(record.get("apiErrorParams")).get("rate_limit_info")).get("rateLimitType")))
    return EventFact(
        id=record_id(record, state),
        session_id=_text(record.get("sessionId")) or state.tf.session_id,
        agent_kind=state.tf.kind,
        ts=parse_ts(record.get("timestamp")),
        kind="api_error",
        name=None if cause is None else str(cause),
        value=status,
        detail=window or error,
    )


def _first_message(iterations: object) -> int | None:
    """Where a response's own tokens are when its usage lists several iterations: in the first `message` one."""
    if not isinstance(iterations, list) or len(iterations) < 2:
        return None
    for n, iteration in enumerate(iterations):
        if isinstance(iteration, dict) and iteration.get("type") == "message":
            return n
    return None


def _extra(main: MessageFact, n: int, iteration: dict, record: dict) -> MessageFact:
    """Iteration `n` other than the response's own: a row with its own tokens and model, and no context."""
    model = _text(iteration.get("model"))
    if model is None and iteration.get("type") == "advisor_message":
        model = _text(record.get("advisorModel"))
    inp, out, write_5m, write_1h, read = _tokens(iteration)
    return replace(main, id=f"{main.id}#{n}", model=model or main.model, input=inp, output=out,
                   cache_write_5m=write_5m, cache_write_1h=write_1h, cache_read=read, thinking=_thinking(iteration),
                   web_search=0, web_fetch=0, context=None, is_extra=1, stop_reason=None)


def _tokens(usage: dict) -> tuple[int, int, int, int, int]:
    """Input, output, 5-minute and 1-hour cache writes, and cache reads of a usage or of one of its iterations."""
    written = _count(usage, "cache_creation_input_tokens")
    one_hour = min(_count(_dict(usage.get("cache_creation")), "ephemeral_1h_input_tokens"), written)
    return (_count(usage, "input_tokens"), _count(usage, "output_tokens"), written - one_hour, one_hour,
            _count(usage, "cache_read_input_tokens"))


def _thinking(usage: dict) -> int:
    return _count(_dict(usage.get("output_tokens_details")), "thinking_tokens")


def _keep_most_output(messages: list[MessageFact]) -> list[MessageFact]:
    """One fact per id: the one with the most output tokens, the later one on a tie."""
    kept: dict[str, MessageFact] = {}
    for message in messages:
        seen = kept.get(message.id)
        if seen is None or message.output >= seen.output:
            kept[message.id] = message
    return list(kept.values())


def _numbers_by_model(usage: object) -> dict[str, dict[str, int | float]]:
    """modelUsage with only its numbers: tokens, requests and dollars per model."""
    if not isinstance(usage, dict):
        return {}
    return {model: {key: value for key, value in fields.items() if type(value) in (int, float)}
            for model, fields in usage.items() if isinstance(fields, dict)}


def _session(record: dict, state: ParseState) -> SessionFacts:
    session_id = _text(record.get("sessionId")) or state.tf.session_id
    session = state.facts.sessions.get(session_id)
    if session is None:
        session = state.facts.sessions[session_id] = SessionFacts(session_id)
    return session


# Records come from many Claude Code versions, so every value is checked before it is used.
def _text(value: object) -> str | None:
    return value if type(value) is str and value else None


def _int(value: object) -> int | None:
    return value if type(value) is int else None


def _number(value: object) -> int | float | None:
    return value if type(value) in (int, float) else None


def _count(obj: dict, key: str) -> int:
    value = obj.get(key)
    return value if type(value) is int else 0


def _dict(value: object) -> dict:
    return value if type(value) is dict else {}


# Tool calls, edits and events: these modules use the helpers above and append their functions to EXTRACTORS and
# FINISHERS when imported, so they are imported last.
from . import events, tools  # noqa: E402, F401
