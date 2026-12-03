"""Finds Claude Code's transcripts under <config>/projects: each session's main file, the files of the subagents
it started and the files of its workflow agents. Symlinks are skipped: a resumed or forked session links to the
agent files of the session it came from, and following the links would count those files twice."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .fields import as_text

SUFFIX = ".jsonl"
AGENT_PREFIX = "agent-"
RUN_PREFIX = "wf_"
_INODE_BITS = 2**63 - 1  # what SQLite stores of an inode; SMB, CIFS and some FUSE file systems go past it


@dataclass(frozen=True, slots=True)
class TranscriptFile:
    path: Path
    kind: str  # 'main' | 'subagent' | 'workflow'
    session_id: str  # main: the file name; agent: the name of its session's folder
    agent_id: str | None  # the agent file name without 'agent-'
    agent_type: str | None  # agentType from agent-<id>.meta.json
    run_id: str | None  # 'wf_…' for workflow agents
    inode: int  # its low 63 bits, which SQLite can store
    size: int
    mtime_ns: int


def discover(config_dir: Path) -> list[TranscriptFile]:
    """Every transcript, sorted by path: projects/*/*.jsonl, projects/*/*/subagents/agent-*.jsonl and
    projects/*/*/subagents/workflows/wf_*/agent-*.jsonl. A missing folder means no transcripts. Paths start at the
    folder's real path, so a symlinked spelling of it names every file the same way."""
    found: list[TranscriptFile] = []
    for project in _entries(config_dir.resolve() / "projects"):
        if not project.is_dir(follow_symlinks=False):
            continue
        for entry in _entries(project.path):
            if entry.is_dir(follow_symlinks=False):
                found.extend(_agents(entry))
            elif entry.name.endswith(SUFFIX) and entry.is_file(follow_symlinks=False):
                main = _transcript(entry, "main", entry.name[: -len(SUFFIX)], None, None, None)
                if main is not None:
                    found.append(main)
    found.sort(key=lambda tf: str(tf.path))
    return found


def _agents(session: os.DirEntry[str]) -> list[TranscriptFile]:
    subagents = os.path.join(session.path, "subagents")
    if not _real_dir(subagents):
        return []
    found = _agent_files(subagents, session.name, "subagent", None)
    workflows = os.path.join(subagents, "workflows")
    if _real_dir(workflows):
        for run in _entries(workflows):
            if run.name.startswith(RUN_PREFIX) and run.is_dir(follow_symlinks=False):
                found.extend(_agent_files(run.path, session.name, "workflow", run.name))
    return found


def _agent_files(folder: str, session_id: str, kind: str, run_id: str | None) -> list[TranscriptFile]:
    found = []
    for entry in _entries(folder):
        name = entry.name
        if name.startswith(AGENT_PREFIX) and name.endswith(SUFFIX) and entry.is_file(follow_symlinks=False):
            agent_id = name[len(AGENT_PREFIX) : -len(SUFFIX)]
            agent_type = _agent_type(os.path.join(folder, f"{AGENT_PREFIX}{agent_id}.meta.json"))
            tf = _transcript(entry, kind, session_id, agent_id, agent_type, run_id)
            if tf is not None:
                found.append(tf)
    return found


def _transcript(entry: os.DirEntry[str], kind: str, session_id: str, agent_id: str | None,
                agent_type: str | None, run_id: str | None) -> TranscriptFile | None:
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:  # removed since the folder was listed
        return None
    return TranscriptFile(path=Path(entry.path), kind=kind, session_id=session_id, agent_id=agent_id,
                          agent_type=agent_type, run_id=run_id, inode=st.st_ino & _INODE_BITS, size=st.st_size,
                          mtime_ns=st.st_mtime_ns)


def _agent_type(meta_path: str) -> str | None:
    try:
        with open(meta_path, "rb") as f:
            meta = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    return as_text(meta.get("agentType")) if isinstance(meta, dict) else None


def _entries(folder: str | Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(folder) as it:
            return list(it)
    except OSError:
        return []


def _real_dir(path: str) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False
