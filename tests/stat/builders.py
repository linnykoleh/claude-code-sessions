"""Writes a fake Claude Code data folder in the real on-disk format, for tests and the demo.

The format follows Claude Code 2.1.3xx (see docs/research/2026-12-02-data-transcripts.md):
- every line is compact JSON, so the reader skips lines by their first bytes as it does on real data;
- each content block of a response is its own `assistant` line, and every line repeats the same `usage`;
- subagents live in <project>/<session>/subagents/agent-<id>.jsonl with agent-<id>.meta.json beside it;
- workflow agents live in <project>/<session>/subagents/workflows/wf_<run>/agent-<id>.jsonl.
Ids come from a counter per FakeClaude, so the same calls always produce the same files.
"""

from __future__ import annotations

import itertools
import json
import os
import uuid as uuidlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def iso(at: datetime) -> str:
    """Claude Code's timestamp format: UTC with milliseconds and a Z."""
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def json_line(obj: object) -> str:
    """One JSONL line as Claude Code writes it: compact, with no spaces after ',' and ':'."""
    return json.dumps(obj, separators=(",", ":")) + "\n"


def encode_project(path: str) -> str:
    """The name of a project's folder under projects/: every non-alphanumeric character becomes '-'."""
    return "".join(c if c.isalnum() else "-" for c in path)


def usage(*, input: int = 0, output: int = 0, cw5: int = 0, cw1h: int = 0, read: int = 0, thinking: int = 0,
          speed: str = "standard", geo: str = "global", web_search: int = 0,
          iterations: list[dict] | None = None) -> dict:
    """A `message.usage` object as Claude Code writes it."""
    cache_creation = {"ephemeral_1h_input_tokens": cw1h, "ephemeral_5m_input_tokens": cw5}
    if iterations is None:
        iterations = [{
            "input_tokens": input, "output_tokens": output, "cache_read_input_tokens": read,
            "cache_creation_input_tokens": cw5 + cw1h, "cache_creation": dict(cache_creation), "type": "message",
        }]
    return {
        "input_tokens": input,
        "cache_creation_input_tokens": cw5 + cw1h,
        "cache_read_input_tokens": read,
        "output_tokens": output,
        "output_tokens_details": {"thinking_tokens": thinking},
        "server_tool_use": {"web_search_requests": web_search, "web_fetch_requests": 0},
        "service_tier": "standard",
        "cache_creation": cache_creation,
        "inference_geo": geo,
        "iterations": iterations,
        "speed": speed,
        "fallback_credit": None,
    }


def stats_cache_object(days: dict[str, tuple], *, version: int = 4, tokens_version: int | None = None) -> dict:
    """A stats-cache.json object. `days` maps a date to (messages, sessions, tool calls, {model: tokens}); None
    leaves that part out of the file."""
    obj: dict[str, Any] = {
        "version": version,
        "lastComputedDate": "2026-07-12",
        "dailyActivity": [{"date": day, "messageCount": m, "sessionCount": s, "toolCallCount": t}
                          for day, (m, s, t, _) in days.items() if m is not None],
        "dailyModelTokens": [{"date": day, "tokensByModel": by} for day, (*_, by) in days.items() if by is not None],
        "modelUsage": {}, "totalSessions": 3, "totalMessages": 99, "hourCounts": {"9": 2},
    }
    if tokens_version is not None:
        obj["dailyModelTokensVersion"] = tokens_version
    return obj


class FakeClaude:
    """A fake ~/.claude. `root` is what CLAUDE_CONFIG_DIR points at."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        (self.root / "projects").mkdir(parents=True, exist_ok=True)
        self._ids = itertools.count(1)

    def next_int(self) -> int:
        return next(self._ids)

    def uuid(self) -> str:
        return str(uuidlib.UUID(int=self.next_int()))

    def short_id(self, prefix: str) -> str:
        return f"{prefix}{self.next_int():024d}"

    def session(self, project: str = "/work/alpha", session_id: str | None = None, *, branch: str = "main",
                version: str = "2.1.333") -> SessionWriter:
        sid = session_id or self.uuid()
        path = self.root / "projects" / encode_project(project) / f"{sid}.jsonl"
        return SessionWriter(fake=self, path=path, session_id=sid, project=project, kind="main",
                             branch=branch, version=version)

    def history(self, at: datetime, display: str, project: str, session_id: str | None = None) -> dict:
        record = {"display": display, "pastedContents": {}, "timestamp": int(at.timestamp() * 1000),
                  "project": project, "sessionId": session_id}
        path = self.root / "history.jsonl"
        with path.open("a") as f:
            f.write(json_line(record))
        return record

    def stats_cache(self, obj: dict) -> Path:
        path = self.root / "stats-cache.json"
        path.write_text(json.dumps(obj))
        return path

    def symlink_agent(self, src: SessionWriter, dst: SessionWriter) -> Path:
        """Like a resumed or forked session: dst's subagents folder links to src's agent file."""
        assert src.kind != "main", "link an agent file"
        link = dst.path.parent / dst.session_id / "subagents" / src.path.name
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(src.path, link)
        return link


@dataclass
class SessionWriter:
    fake: FakeClaude
    path: Path
    session_id: str
    project: str
    kind: str  # 'main' | 'subagent' | 'workflow'
    branch: str
    version: str
    agent_id: str | None = None
    agent_type: str | None = None
    run_id: str | None = None
    last_uuid: str | None = field(default=None, repr=False)

    # --- low level -------------------------------------------------------------------------------------
    def raw(self, obj: dict) -> dict:
        """Append one record as a JSON line."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json_line(obj))
        return obj

    def raw_text(self, text: str) -> None:
        """Append text as is, e.g. half a line, to imitate a file Claude Code is still writing."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(text)

    def base(self, at: datetime, type_: str, *, cwd: str | None = None) -> dict:
        u = self.fake.uuid()
        record: dict[str, Any] = {
            "parentUuid": self.last_uuid, "isSidechain": self.kind != "main", "type": type_, "uuid": u,
            "timestamp": iso(at), "userType": "external", "entrypoint": "cli", "cwd": cwd or self.project,
            "sessionId": self.session_id, "version": self.version, "gitBranch": self.branch,
        }
        if self.agent_id:
            record["agentId"] = self.agent_id
        self.last_uuid = u
        return record

    # --- user side ---------------------------------------------------------------------------------------
    def prompt(self, at: datetime, text: str = "hi", *, source: str = "typed", image: bool = False,
               permission_mode: str = "default", origin: bool = True, cwd: str | None = None) -> dict:
        record = self.base(at, "user", cwd=cwd)
        content: Any = text
        if image:
            content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AA=="}},
                       {"type": "text", "text": text}]
        record["message"] = {"role": "user", "content": content}
        if origin:
            record.update({"origin": {"kind": "human"}, "promptSource": source, "permissionMode": permission_mode})
        return self.raw(record)

    def tool_result(self, at: datetime, tool_use_id: str, *, is_error: bool = False,
                    tool_use_result: Any = None, denial: str | None = None,
                    decision: tuple[str, str] | None = ("accept", "config"), content: str = "ok") -> dict:
        record = self.base(at, "user")
        block: dict[str, Any] = {"tool_use_id": tool_use_id, "type": "tool_result", "content": content}
        if is_error:
            block["is_error"] = True
        record["message"] = {"role": "user", "content": [block]}
        if tool_use_result is not None:
            record["toolUseResult"] = tool_use_result
        if decision:
            record["permissionDecision"] = {"decision": decision[0], "source": decision[1], "reasonType": "rule"}
        if denial:
            record["toolDenialKind"] = denial
        return self.raw(record)

    def slash(self, at: datetime, name: str) -> dict:
        record = self.base(at, "user")
        record["message"] = {"role": "user", "content":
                             f"<command-name>{name}</command-name>\n<command-message>{name.lstrip('/')}"
                             f"</command-message>\n<command-args></command-args>"}
        return self.raw(record)

    def interrupt(self, at: datetime, *, tool: bool = False) -> dict:
        record = self.base(at, "user")
        text = "[Request interrupted by user for tool use]" if tool else "[Request interrupted by user]"
        record["message"] = {"role": "user", "content": [{"type": "text", "text": text}]}
        record["interruptedMessageId"] = self.fake.short_id("msg_")
        return self.raw(record)

    # --- assistant side ----------------------------------------------------------------------------------
    def assistant(self, at: datetime, *, model: str = "claude-opus-5-5", input: int = 0, output: int = 0,
                  cw5: int = 0, cw1h: int = 0, read: int = 0, thinking: int = 0,
                  blocks: Sequence[str] = ("text",), effort: str | None = "high", speed: str = "standard",
                  geo: str = "global", cache_ttl: str | None = "1h", message_id: str | None = None,
                  request_id: str | None = None, tool_uses: Iterable[tuple[str, dict]] = (),
                  web_search: int = 0, iterations: list[dict] | None = None) -> list[str]:
        """One response: a line per content block (thinking/text, then each tool_use), all with the same usage.
        Returns the ids of the tool_use blocks, in order."""
        mid = message_id or self.fake.short_id("msg_")
        rid = request_id or self.fake.short_id("req_")
        u = usage(input=input, output=output, cw5=cw5, cw1h=cw1h, read=read, thinking=thinking, speed=speed,
                  geo=geo, web_search=web_search, iterations=iterations)
        content: list[dict] = []
        for kind in blocks:
            if kind == "thinking":
                content.append({"type": "thinking", "thinking": "", "signature": "sig"})
            else:
                content.append({"type": "text", "text": "Done."})
        ids: list[str] = []
        for name, tool_input in tool_uses:
            tid = self.fake.short_id("toolu_")
            ids.append(tid)
            content.append({"type": "tool_use", "id": tid, "name": name, "input": tool_input,
                            "caller": {"type": "direct"}})
        stop = "tool_use" if ids else "end_turn"
        for block in content:
            record = self.base(at, "assistant")
            record["message"] = {"model": model, "id": mid, "type": "message", "role": "assistant",
                                 "content": [block], "stop_reason": stop, "stop_sequence": None, "usage": u}
            record["requestId"] = rid
            if effort is not None:
                record["effort"] = effort
            if cache_ttl is not None:
                record["promptCacheRequested"] = cache_ttl
            self.raw(record)
        return ids

    def api_error(self, at: datetime, *, status: int = 429, window: str | None = "five_hour") -> dict:
        record = self.base(at, "assistant")
        zero = usage()
        zero["iterations"] = None
        record["message"] = {"id": self.fake.uuid(), "model": "<synthetic>", "role": "assistant",
                             "stop_reason": "stop_sequence", "type": "message", "usage": zero,
                             "content": [{"type": "text", "text": "API Error"}]}
        record.update({"requestId": self.fake.short_id("req_"), "isApiErrorMessage": True, "apiErrorStatus": status,
                       "error": "rate_limit" if status == 429 else "server_error"})
        if window:
            record["quotaLimits"] = {"status": "rejected", "resetsAt": int(at.timestamp()) + 3600,
                                     "rateLimitType": window}
        return self.raw(record)

    # --- metadata records ---------------------------------------------------------------------------------
    def title(self, text: str, *, custom: bool = False) -> dict:
        if custom:
            return self.raw({"type": "custom-title", "customTitle": text, "sessionId": self.session_id})
        return self.raw({"type": "ai-title", "aiTitle": text, "sessionId": self.session_id})

    def agent_name(self, name: str) -> dict:
        return self.raw({"type": "agent-name", "agentName": name, "sessionId": self.session_id})

    def cost_state(self, total: float, *, lines: tuple[int, int] = (0, 0), model_usage: dict | None = None,
                   start_time: int = 0) -> dict:
        return self.raw({
            "type": "cost-state", "sessionId": self.session_id, "totalCostUSD": total, "totalAPIDuration": 0,
            "totalAPIDurationWithoutRetries": 0, "totalToolDuration": 0, "totalLinesAdded": lines[0],
            "totalLinesRemoved": lines[1], "totalDuration": 0, "startTime": start_time,
            "modelUsage": model_usage or {}, "hasUnknownModelCost": False,
        })

    def system(self, subtype: str, at: datetime, **fields: Any) -> dict:
        record = self.base(at, "system")
        record["subtype"] = subtype
        record.update(fields)
        return self.raw(record)

    def attachment(self, at: datetime, **attachment: Any) -> dict:
        record = self.base(at, "attachment")
        record["attachment"] = attachment
        return self.raw(record)

    def pr_link(self, at: datetime, repo: str, number: int) -> dict:
        return self.raw({"type": "pr-link", "sessionId": self.session_id, "prNumber": number,
                         "prRepository": repo, "prUrl": f"https://github.com/{repo}/pull/{number}",
                         "timestamp": iso(at)})

    # --- agents -------------------------------------------------------------------------------------------
    def _agent(self, folder: Path, kind: str, agent_type: str, run_id: str | None) -> SessionWriter:
        assert self.kind == "main", "agents hang off the main session"
        aid = f"a{self.fake.next_int():016x}"
        path = folder / f"agent-{aid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = {"agentType": agent_type, "isBuiltIn": agent_type in ("general-purpose", "Explore", "Plan"),
                "description": "a task", "toolUseId": self.fake.short_id("toolu_"), "spawnDepth": 1,
                "finished": True}
        path.with_suffix(".meta.json").write_text(json.dumps(meta))
        return SessionWriter(fake=self.fake, path=path, session_id=self.session_id, project=self.project,
                             kind=kind, branch=self.branch, version=self.version, agent_id=aid,
                             agent_type=agent_type, run_id=run_id)

    def subagent(self, agent_type: str = "general-purpose") -> SessionWriter:
        folder = self.path.parent / self.session_id / "subagents"
        return self._agent(folder, "subagent", agent_type, None)

    def workflow(self, run_id: str = "wf_test", agent_type: str = "workflow-agent") -> SessionWriter:
        folder = self.path.parent / self.session_id / "subagents" / "workflows" / run_id
        return self._agent(folder, "workflow", agent_type, run_id)

    def task_prompt(self, at: datetime, text: str = "do the task") -> dict:
        """The first line of an agent file: the task given to it, which is not a human prompt."""
        record = self.base(at, "user")
        record["message"] = {"role": "user", "content": text}
        return self.raw(record)


def snapshot_line(at: datetime, session_id: str, **fields: object) -> None:
    """One status-line snapshot, as `ccs stat record` appended them before it was removed: a JSON line in the month's
    file of the statusline folder, which sync still imports from archives that have them."""
    from ccs.stat import paths

    folder = paths.statusline_dir(paths.data_dir())
    folder.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ts": at.timestamp(), "session_id": session_id, **fields}) + "\n"
    with open(folder / f"{at.astimezone(UTC):%Y-%m}.jsonl", "a", encoding="utf-8") as out:
        out.write(line)
