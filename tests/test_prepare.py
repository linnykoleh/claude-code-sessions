"""The first run: ccs reads the sessions its caches lack in two processes, behind a progress line."""

import concurrent.futures
import io
import json
import sys
from pathlib import Path

import pytest

from ccs import cli, index, prepare, pricing, search
from ccs.progress import notice

COUNT = 5


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def add_session(projects: Path, name: str) -> Path:
    path = projects / "-code-api" / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [{"type": "user", "sessionId": name, "timestamp": "2026-11-20T10:00:00Z", "cwd": "/code/api",
                "message": {"content": f"Fix the {name} worker"}}]
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return path


def terminal(monkeypatch) -> Terminal:
    """A terminal as stderr. Called in the test itself: pytest puts its own stderr back after the fixtures."""
    stderr = Terminal()
    monkeypatch.setattr(sys, "stderr", stderr)
    return stderr


@pytest.fixture
def ccs(tmp_path, monkeypatch):
    """ccs on COUNT sessions with no cache yet, any of them enough to prepare for."""
    for n in range(COUNT):
        add_session(tmp_path / "projects", f"s{n}")
    monkeypatch.setenv("CCS_OFFLINE", "1")
    monkeypatch.setattr(cli, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(cli, "LIVE_DIR", tmp_path / "live")
    monkeypatch.setattr(cli, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(prepare, "MANY_BYTES", 1)
    return tmp_path


def no_reading(monkeypatch):
    """From here on, reading a transcript fails the test."""
    def read(*args, **kwargs):
        raise AssertionError("read again")

    monkeypatch.setattr(index, "parse_session", read)
    monkeypatch.setattr(search, "messages", read)


def test_the_first_run_counts_the_sessions_it_reads_then_erases_the_line(ccs, monkeypatch, capsys):
    stderr = terminal(monkeypatch)
    assert cli.main(["--list"]) == 0
    frames = stderr.getvalue().split("\r")
    assert frames[1] == f"reading sessions, preparing cache {'░' * 20} 0/{COUNT}"  # before the first one is read
    assert f"reading sessions, preparing cache {'█' * 20} {COUNT}/{COUNT}" in frames
    assert frames[-1] == "" and frames[-2].strip() == ""  # erased
    assert len(capsys.readouterr().out.splitlines()) == 1 + COUNT


def test_preparing_fills_the_list_and_the_search(ccs, monkeypatch):
    prepare.prepare(ccs / "projects", ccs / "cache")
    no_reading(monkeypatch)
    sessions = index.load_sessions(ccs / "projects", ccs / "cache")
    assert sorted(s.title for s in sessions) == [f"Fix the s{n} worker" for n in range(COUNT)]
    assert [s.id for s in search.search(sessions, "s3", ccs / "cache")] == ["s3"]


def test_two_processes_read_the_sessions(ccs, monkeypatch):
    pools = []

    class Pool(concurrent.futures.ProcessPoolExecutor):
        def __init__(self, workers, **kwargs):
            pools.append(workers)
            super().__init__(workers, **kwargs)

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", Pool)
    prepare.prepare(ccs / "projects", ccs / "cache")
    assert pools == [2]


def test_without_a_pool_this_process_reads_them_all(ccs, monkeypatch):
    stderr = terminal(monkeypatch)
    def no_pool(*args, **kwargs):
        raise OSError("no semaphores here")

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", no_pool)
    prepare.prepare(ccs / "projects", ccs / "cache")
    assert f" {COUNT}/{COUNT}" in stderr.getvalue()
    no_reading(monkeypatch)
    assert len(index.load_sessions(ccs / "projects", ccs / "cache")) == COUNT


def test_only_new_sessions_are_read_the_next_time(ccs, monkeypatch):
    stderr = terminal(monkeypatch)
    prepare.prepare(ccs / "projects", ccs / "cache")
    stderr.truncate(0)
    prepare.prepare(ccs / "projects", ccs / "cache")
    assert stderr.getvalue() == ""
    add_session(ccs / "projects", "late")
    prepare.prepare(ccs / "projects", ccs / "cache")
    assert " 1/1" in stderr.getvalue()
    assert len(index.load_sessions(ccs / "projects", ccs / "cache")) == COUNT + 1


def test_a_little_to_read_shows_nothing(ccs, monkeypatch):
    stderr = terminal(monkeypatch)
    monkeypatch.setattr(prepare, "MANY_BYTES", 1_000_000)
    assert cli.main(["--list"]) == 0
    assert stderr.getvalue() == ""


def test_the_size_to_read_includes_the_subagents(ccs, monkeypatch):
    stderr = terminal(monkeypatch)
    agent = ccs / "projects" / "-code-api" / "s0" / "subagents" / "agent-1.jsonl"
    agent.parent.mkdir(parents=True)
    agent.write_text(" " * 1_000_000)
    monkeypatch.setattr(prepare, "MANY_BYTES", 1_000_000)
    prepare.prepare(ccs / "projects", ccs / "cache")
    assert f" {COUNT}/{COUNT}" in stderr.getvalue()


def test_a_pipe_gets_no_progress(ccs, monkeypatch):
    pipe = io.StringIO()
    monkeypatch.setattr(sys, "stderr", pipe)
    assert cli.main(["--list"]) == 0
    assert pipe.getvalue() == ""


def test_a_reload_of_the_open_list_never_prepares(ccs, monkeypatch):
    stderr = terminal(monkeypatch)
    assert cli.main(["--rows", ""]) == 0
    assert stderr.getvalue() == ""


def test_ctrl_c_ends_quietly_and_keeps_what_was_read(ccs, monkeypatch):
    stderr = terminal(monkeypatch)
    def interrupted(paths):
        yield prepare.read(paths[0])
        raise KeyboardInterrupt

    monkeypatch.setattr(prepare, "read_all", interrupted)
    assert cli.main(["--list"]) == 130
    assert stderr.getvalue().endswith("\r")  # the line is erased
    monkeypatch.undo()
    assert len(index.read_cache(index.index_file(ccs / "cache"))) == 1


def test_downloading_the_prices_says_so(tmp_path, monkeypatch):
    stderr = terminal(monkeypatch)
    monkeypatch.delenv("CCS_OFFLINE", raising=False)
    shown = []

    def download(path):
        shown.append(stderr.getvalue())
        raise OSError("offline")

    monkeypatch.setattr(pricing, "_download", download)
    assert pricing.load_prices(tmp_path) == {}
    assert shown == ["\rdownloading prices…"]
    assert stderr.getvalue().split("\r")[-2:] == [" " * len("downloading prices…"), ""]


def test_a_notice_is_for_a_terminal_only(monkeypatch):
    pipe = io.StringIO()
    monkeypatch.setattr(sys, "stderr", pipe)
    with notice("downloading prices…"):
        pass
    assert pipe.getvalue() == ""
