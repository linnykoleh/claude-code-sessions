"""Tool calls and file edits (spec §6.4). A call is a tool_use block of a response, and its outcome is the
tool_result block with the same id on a later user line of the same file. Until the outcome shows up the call waits in
ParseState.pending as a PendingToolUse with only what its facts need: the path and text of an edit (until its lines are
counted), the categories of a Bash command (never the command), the skill or the agent type. A call that has no
result by the end of the file has an unknown outcome. A result whose call is not in the same file is dropped: each
file is parsed on its own, so the call cannot be found.

A Bash call's bash_category holds every category of its command line, in priority order and joined by commas, such
as `test,git_commit,git_push` (bash.bash_category). Its first item is the call's one category, as bash.classify gives
it; readers test a category with bash.categories."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .bash import bash_category
from .facts import EditFact, ToolCallFact
from .fields import as_dict, as_text, parse_ts, session_of, text_of
from .lines import count_patch, count_text_lines, diff_counts

if TYPE_CHECKING:
    from .discover import TranscriptFile
    from .parse import ParseState

EDIT_TOOLS = frozenset({"Edit", "MultiEdit", "Write", "NotebookEdit"})
_EDIT_INPUT = ("file_path", "notebook_path", "old_string", "new_string", "content", "edits", "new_source")
_DETAIL_INPUT = {"Skill": "skill", "Agent": "subagent_type", "Task": "subagent_type"}
_PATCH_OP = {"Edit": "edit", "MultiEdit": "edit", "Write": "update", "NotebookEdit": "notebook"}


@dataclass(slots=True)
class PendingToolUse:
    """A call that waits for its result."""

    name: str
    ts: float | None  # None when the record that made the call has no timestamp
    agent_id: str | None
    agent_kind: str
    input: dict  # only what the facts need, see _needed


def extract_tools(record: dict, tf: TranscriptFile, state: ParseState) -> None:
    """Calls from the responses, outcomes from the user lines that answer them."""
    kind = record.get("type")
    if kind not in ("assistant", "user"):
        return
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return
    if kind == "assistant":
        _calls(record, content, tf, state)
    else:
        _results(record, content, tf, state)


def flush_pending(state: ParseState) -> None:
    """The calls that got no result in the file, because they were still running or were cut off: their outcome
    is unknown, so is_error is None and they change no lines."""
    for tool_use_id, call in state.pending.items():
        state.facts.tool_calls.append(_call_fact(tool_use_id, call, state.tf.session_id, None, is_error=None))
    state.pending.clear()


def _calls(record: dict, content: list, tf: TranscriptFile, state: ParseState) -> None:
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        tool_use_id, name = as_text(block.get("id")), as_text(block.get("name"))
        if tool_use_id is None or name is None:
            continue
        state.pending[tool_use_id] = PendingToolUse(
            name=name, ts=parse_ts(record.get("timestamp")), agent_id=as_text(record.get("agentId")) or tf.agent_id,
            agent_kind=tf.kind, input=_needed(name, as_dict(block.get("input"))))


def _needed(tool: str, given: dict) -> dict:
    """What the facts of a call need from its input."""
    if tool in EDIT_TOOLS:
        return {key: given[key] for key in _EDIT_INPUT if key in given}
    if tool == "Bash":
        command = given.get("command")
        return {"bash_category": bash_category(command) if type(command) is str else None}
    key = _DETAIL_INPUT.get(tool)
    return {"detail": as_text(given.get(key))} if key else {}


def _results(record: dict, content: list, tf: TranscriptFile, state: ParseState) -> None:
    results = [block for block in content if isinstance(block, dict) and block.get("type") == "tool_result"]
    if not results:
        return
    # The line's own fields describe its result; on a line with several results they cannot say whose they are.
    line = record if len(results) == 1 else {}
    result = line.get("toolUseResult")
    decision = as_dict(line.get("permissionDecision"))
    session_id = session_of(record, tf)
    ts = parse_ts(record.get("timestamp"))
    for block in results:
        tool_use_id = as_text(block.get("tool_use_id"))
        call = state.pending.pop(tool_use_id, None) if tool_use_id is not None else None
        if call is None:  # the call is not in this file
            continue
        is_error = bool(block.get("is_error"))
        state.facts.tool_calls.append(_call_fact(
            tool_use_id, call, session_id, ts, is_error=is_error,
            error_kind=_error_kind(result, block) if is_error and call.name in EDIT_TOOLS else None,
            denial_kind=as_text(line.get("toolDenialKind")), decision=as_text(decision.get("decision")),
            decision_source=as_text(decision.get("source"))))
        if not is_error and call.name in EDIT_TOOLS:  # an edit that failed changed nothing
            state.facts.edits.append(_edit(tool_use_id, call, as_dict(result), session_id, ts))


def _call_fact(tool_use_id: str, call: PendingToolUse, session_id: str, ts: float | None, *, is_error: bool | None,
               error_kind: str | None = None, denial_kind: str | None = None, decision: str | None = None,
               decision_source: str | None = None) -> ToolCallFact:
    """A call at the time it was made, or at the time of its result when its own line has none."""
    return ToolCallFact(
        id=tool_use_id, session_id=session_id, agent_id=call.agent_id, agent_kind=call.agent_kind,
        ts=call.ts if call.ts is not None else ts, tool=call.name, mcp_server=_mcp_server(call.name),
        detail=call.input.get("detail"), bash_category=call.input.get("bash_category"), is_error=is_error,
        error_kind=error_kind, denial_kind=denial_kind, decision=decision, decision_source=decision_source)


def _mcp_server(tool: str) -> str | None:
    """The server of an MCP tool, which Claude Code names mcp__<server>__<tool>."""
    if not tool.startswith("mcp__"):
        return None
    return tool.split("__")[1] or None


def _error_kind(result: object, block: dict) -> str:
    """Why an edit failed, as a category only. The message is the line's toolUseResult, else the text of the
    tool_result itself; only its first line is read, as the rest can quote the file."""
    message = as_text(result) or text_of(block.get("content"))
    first = message.split("\n", 1)[0].lower()
    if "has not been read" in first or "read it first" in first:
        return "not_read"
    if "not found" in first:
        return "not_found"
    if "matches" in first:
        return "multiple"
    return "other"


def _edit(tool_use_id: str, call: PendingToolUse, result: dict, session_id: str, ts: float | None) -> EditFact:
    given = call.input
    added, removed, method, op = _lines_changed(call.name, result, given)
    path = as_text(result.get("filePath")) or as_text(given.get("file_path")) or as_text(given.get("notebook_path"))
    return EditFact(id=tool_use_id, session_id=session_id, agent_kind=call.agent_kind,
                    ts=call.ts if call.ts is not None else ts, tool=call.name, file_path=path, op=op, added=added,
                    removed=removed, method=method)


def _lines_changed(tool: str, result: dict, given: dict) -> tuple[int, int, str, str]:
    """(added, removed, method, op) of a successful edit: the text a Write wrote when it made a file or its result
    has no patch, else the result's structuredPatch, else, when the result has no details (as in most workflow
    agents), the call's own input."""
    kind, patch = result.get("type"), result.get("structuredPatch")
    if tool == "Write" and (kind == "create" or not isinstance(patch, list)):
        # Every line written counts as added. Without a result a new file and a rewrite look the same: create.
        written = _str(result.get("content")) or _str(given.get("content"))
        return count_text_lines(written), 0, "content", "update" if kind == "update" else "create"
    if isinstance(patch, list):
        return (*count_patch(patch), "patch", _PATCH_OP[tool])
    if tool == "Edit":
        return (*diff_counts(_str(given.get("old_string")), _str(given.get("new_string"))), "difflib", "edit")
    if tool == "MultiEdit":
        added = removed = 0
        edits = given.get("edits")
        for edit in edits if isinstance(edits, list) else ():
            if isinstance(edit, dict):
                more, fewer = diff_counts(_str(edit.get("old_string")), _str(edit.get("new_string")))
                added, removed = added + more, removed + fewer
        return added, removed, "difflib", "edit"
    return count_text_lines(_str(given.get("new_source"))), 0, "content", "notebook"  # the cell's new source


def _str(value: object) -> str:
    return value if type(value) is str else ""
