"""The facts ccs stat keeps from a transcript: numbers, ids, times and names, never text. Parsing one file gives a
FileFacts; the archive stores each kind of fact in its own table. Times are UTC epoch seconds."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class SessionFacts:
    session_id: str
    cwd: str | None = None  # of the earliest record that has one
    first_ts: float | None = None
    last_ts: float | None = None
    title: str | None = None
    title_source: str | None = None  # 'custom' | 'ai'
    agent_name: str | None = None
    version: str | None = None  # of the latest record that has one
    branches: set[str] = field(default_factory=set)
    entrypoint: str | None = None
    cwd_ts: float | None = None  # when the record that gave `cwd` was written
    version_ts: float | None = None  # when the record that gave `version` was written


@dataclass(slots=True)
class MessageFact:
    """One response of the model, or one extra iteration of it (`id#n`, is_extra=1)."""

    id: str
    request_id: str | None
    session_id: str
    agent_id: str | None
    agent_kind: str  # 'main' | 'subagent' | 'workflow'
    agent_type: str | None
    run_id: str | None
    model: str
    ts: float | None
    input: int
    output: int  # thinking included
    cache_write_5m: int
    cache_write_1h: int
    cache_read: int
    thinking: int
    web_search: int
    web_fetch: int
    speed: str | None
    geo: str | None
    effort: str | None
    cache_ttl: int | None  # seconds Claude Code asked the cache to keep the prompt: 3600 or 300
    context: int | None  # input + cache writes + cache read; None on extra iterations
    is_extra: int
    stop_reason: str | None


@dataclass(slots=True)
class PromptFact:
    uuid: str
    session_id: str
    ts: float | None
    source: str  # promptSource: typed, suggestion_accepted, queued, sdk, or 'unknown'
    permission_mode: str | None
    has_image: bool


@dataclass(slots=True)
class ToolCallFact:
    id: str
    session_id: str
    agent_id: str | None
    agent_kind: str
    ts: float | None
    tool: str
    mcp_server: str | None
    detail: str | None
    bash_category: str | None  # Bash: comma-joined categories, e.g. 'test,git_commit'; read it with bash.categories()
    is_error: bool | None
    error_kind: str | None
    denial_kind: str | None
    decision: str | None
    decision_source: str | None


@dataclass(slots=True)
class EditFact:
    id: str
    session_id: str
    agent_kind: str
    ts: float | None
    tool: str
    file_path: str | None
    op: str
    added: int
    removed: int
    method: str


@dataclass(slots=True)
class EventFact:
    id: str
    session_id: str
    agent_kind: str
    ts: float | None
    kind: str  # e.g. 'api_error'
    name: str | None
    value: float | None
    detail: str | None


@dataclass(slots=True)
class CostStateFact:
    """Claude Code's own running totals for a session, from its last cost-state record."""

    session_id: str
    start_time: float | None
    total_cost: float | None
    lines_added: int | None
    lines_removed: int | None
    duration_ms: float | None
    api_duration_ms: float | None
    unknown_model_cost: bool
    model_usage: str  # JSON: {model: {numeric field: value}}


@dataclass(slots=True)
class FileFacts:
    sessions: dict[str, SessionFacts] = field(default_factory=dict)
    messages: list[MessageFact] = field(default_factory=list)
    prompts: list[PromptFact] = field(default_factory=list)
    tool_calls: list[ToolCallFact] = field(default_factory=list)
    edits: list[EditFact] = field(default_factory=list)
    events: list[EventFact] = field(default_factory=list)
    cost_states: dict[str, CostStateFact] = field(default_factory=dict)
    end_offset: int = 0  # just after the last record read; what follows is skipped lines or an unfinished one
