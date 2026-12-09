"""Syncing many files, and syncing side by side: a pool of parser processes, one per CPU this process may use and at
most 8, gives the same archive as parsing in one process and starts at 8 changed files; where the pool cannot start
or breaks down, this process parses the rest; syncs of one archive take turns, one that waits too long reads the
archive as it is, and `ccs stat sync`, a hook, waits 2 s at most and then does nothing; a file system without locks
syncs without one; `ccs stat sync` prints nothing unless -v; a long sync on a terminal shows a progress line, which it
erases when it is done."""

from __future__ import annotations

import argparse
import concurrent.futures
import errno
import fcntl
import io
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from demo.stat.make_demo import make_demo

import ccs.stat
from ccs.stat import cli
from ccs.stat.commands import sync as sync_command
from ccs.stat.context import AppContext
from ccs.stat.ingest import sync as sync_module
from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync, sync_archive
from ccs.stat.paths import archive_path
from ccs.stat.render.progress import ProgressLine

SRC = Path(ccs.stat.__file__).resolve().parents[2]
T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
# What `ccs stat sync -v` prints: files on disk, files read (and by how many processes), files gone, seconds.
REPORT = re.compile(r"synced (\d+) transcripts?: (\d+) read(?: by (\d+) processes)?, (\d+) gone, in \d+\.\d\d s\n")
NOT_SYNCED = "the archive was not synced: another ccs stat is updating it\n"  # what `ccs stat sync -v` prints then


def context(**flags) -> AppContext:
    return AppContext.from_args(argparse.Namespace(**{"no_sync": False, "refresh": False, **flags}))


def the_archive() -> Path:
    ctx = context()
    return archive_path(ctx.config_dir, ctx.data_dir)


def count(store: Store, table: str) -> int:
    return store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def every_row(store: Store) -> dict[str, list[tuple]]:
    tables = [name for (name,) in store.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {table: sorted(store.conn.execute(f"SELECT * FROM {table}").fetchall(), key=repr) for table in tables}


@contextmanager
def another_sync(archive: Path) -> Iterator[None]:
    """Holds the archive's sync lock, as a ccs stat that is syncing it does."""
    archive.parent.mkdir(parents=True, exist_ok=True)
    held = os.open(f"{archive}.lock", os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        yield
    finally:
        os.close(held)


def test_pool_and_serial_sync_give_identical_archives(tmp_path):
    root = make_demo(tmp_path / "demo")
    serial, pooled = Store.open(tmp_path / "serial.db"), Store.open(tmp_path / "pooled.db")
    try:
        one = sync(serial, root, workers=1)
        two = sync(pooled, root, workers=2)

        assert (one.workers, two.workers) == (1, 2)
        assert one.files_parsed == two.files_parsed == one.files_total > 50
        rows = every_row(serial)
        assert all(rows[table] for table in ("files", "sessions", "messages", "prompts", "tool_calls", "edits",
                                             "events", "cost_state"))
        assert every_row(pooled) == rows
    finally:
        serial.close()
        pooled.close()


def test_the_pool_starts_at_8_changed_files(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setattr(sync_module, "_cpu_count", lambda: 2)
    sessions = [fake_claude.session(f"/work/p{n}") for n in range(8)]
    for s in sessions[:7]:
        s.assistant(T, output=1)
    store = Store.open(tmp_path / "archive.db")
    try:
        first = sync(store, fake_claude.root)
        assert (first.files_parsed, first.workers) == (7, 1)

        for s in sessions:
            s.assistant(T + MIN, output=2)
        second = sync(store, fake_claude.root)
        assert (second.files_parsed, second.workers) == (8, 2)  # min(8, the CPU count)
        assert count(store, "messages") == 15

        monkeypatch.setattr(sync_module, "_cpu_count", lambda: 1)
        for s in sessions:
            s.assistant(T + 2 * MIN, output=3)
        assert sync(store, fake_claude.root).workers == 1
        assert count(store, "messages") == 23
    finally:
        store.close()


def test_the_pool_has_a_process_for_each_cpu_this_process_may_use_and_at_most_8(monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 64)  # the machine's
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1, 2}, raising=False)  # the ones it may run on
    monkeypatch.setattr(os, "process_cpu_count", lambda: 5, raising=False)  # Python 3.13+: these, or -X cpu_count
    assert sync_module._worker_count(None, 8) == 5
    monkeypatch.setattr(os, "process_cpu_count", lambda: None)  # unknown: one CPU
    assert sync_module._worker_count(None, 8) == 1
    monkeypatch.delattr(os, "process_cpu_count")  # Python 3.11 and 3.12 on Linux
    assert sync_module._worker_count(None, 8) == 3
    monkeypatch.delattr(os, "sched_getaffinity")  # ... and on macOS
    assert sync_module._worker_count(None, 8) == 8
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert sync_module._worker_count(None, 8) == 1
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    assert (sync_module._worker_count(None, 7), sync_module._worker_count(None, 400)) == (1, 4)


class FailingPool:
    """Stands in for ProcessPoolExecutor where the pool cannot run: it fails with `error` when it is made, or, given
    `after`, once it has parsed that many files (0: a worker process cannot be started)."""

    def __init__(self, error: BaseException, after: int | None = None) -> None:
        self.error, self.after = error, after

    def __call__(self, workers: int, initializer=None) -> FailingPool:  # ProcessPoolExecutor(workers, ...)
        if self.after is None:
            raise self.error
        return self

    def map(self, parse, files, chunksize=1) -> Iterator:
        if self.after == 0:
            raise self.error
        return self._parsed(parse, files)

    def _parsed(self, parse, files) -> Iterator:
        yield from map(parse, files[:self.after])
        raise self.error

    def shutdown(self, cancel_futures=False) -> None:
        pass


@pytest.mark.parametrize("pool", [
    FailingPool(OSError(errno.ENOSYS, "Function not implemented")),  # no working semaphores, as in some sandboxes
    FailingPool(NotImplementedError("too few semaphores")),
    FailingPool(ImportError("no _multiprocessing")),
    FailingPool(OSError(errno.ENOMEM, "Cannot allocate memory"), after=0),
    FailingPool(BrokenProcessPool("a worker process was killed"), after=3),
], ids=["OSError when made", "NotImplementedError", "ImportError", "OSError when used", "BrokenProcessPool"])
def test_a_pool_that_cannot_start_or_breaks_down_leaves_the_parsing_to_this_process(fake_claude, tmp_path,
                                                                                     monkeypatch, pool):
    for n in range(10):
        s = fake_claude.session(f"/work/p{n}")
        s.prompt(T)
        s.assistant(T, output=n + 1)
    serial = Store.open(tmp_path / "serial.db")
    pooled = Store.open(tmp_path / "pooled.db")
    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", pool)
    try:
        one = sync(serial, fake_claude.root, workers=1)
        two = sync(pooled, fake_claude.root, workers=2)

        assert one.files_parsed == two.files_parsed == 10
        assert two.workers == 1  # what `ccs stat sync -v` tells: this process did the parsing
        assert every_row(pooled) == every_row(serial)
    finally:
        serial.close()
        pooled.close()


def test_concurrent_syncs_do_not_corrupt(fake_claude):
    for n in range(10):  # 8 or more: the sync that reads them parses them in a pool
        s = fake_claude.session(f"/work/p{n}")
        for k in range(40):
            s.prompt(T + k * MIN)
            s.assistant(T + k * MIN, output=k + 1)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")]))}

    runs = [subprocess.Popen([sys.executable, "-m", "ccs", "stat", "sync", "-v"], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True) for _ in range(4)]
    outputs = [run.communicate(timeout=120) for run in runs]

    assert [(run.returncode, err) for run, (_, err) in zip(runs, outputs, strict=True)] == [(0, "")] * 4
    synced = [REPORT.fullmatch(out) for out, _ in outputs if out != NOT_SYNCED]
    assert all(synced), outputs
    # They took turns: one read every file with its pool; the others found nothing new after it, or, as a hook waits
    # 2 s at most, gave up waiting for it.
    workers = sync_module._worker_count(None, 10)
    read = sorted((int(report.group(2)), report.group(3)) for report in synced)
    assert read[-1] == (10, None if workers == 1 else str(workers))
    assert sum(files for files, _ in read) == 10
    store = Store.open(the_archive())
    try:
        assert store.conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert (count(store, "files"), count(store, "messages"), count(store, "prompts")) == (10, 400, 400)
    finally:
        store.close()


def test_a_sync_that_waits_too_long_reads_the_archive_as_it_is(fake_claude, monkeypatch, capsys):
    fake_claude.session().assistant(T, output=5)
    monkeypatch.setattr(sync_module, "LOCK_WAIT", 0.3)
    with another_sync(the_archive()):
        started = time.monotonic()
        store, report = sync_archive(context())
        waited = time.monotonic() - started
        try:
            assert report is None and count(store, "messages") == 0
        finally:
            store.close()
    assert 0.3 <= waited < 3
    assert capsys.readouterr() == ("", "ccs stat: another ccs stat is updating the archive; reading it as it is\n")

    store, report = sync_archive(context())  # no one holds it now
    try:
        assert report is not None and report.files_parsed == 1 and count(store, "messages") == 1
    finally:
        store.close()


def test_the_sync_command_waits_2_s_at_most_for_another_sync_and_then_quietly_does_nothing(fake_claude, monkeypatch,
                                                                                          capsys):
    assert 0 < sync_command.LOCK_WAIT <= 2  # a hook must not hold Claude Code up
    fake_claude.session().assistant(T, output=5)
    monkeypatch.setattr(sync_command, "LOCK_WAIT", 0.3)
    path = the_archive()
    with another_sync(path):
        started = time.monotonic()
        assert cli.main(["sync"]) == 0
        waited = time.monotonic() - started
        assert capsys.readouterr() == ("", "")
        assert cli.main(["sync", "-v"]) == 0
        assert capsys.readouterr() == (NOT_SYNCED, "")
    assert 0.3 <= waited < 3
    assert not path.exists()  # not even opened: the other ccs stat syncs the same files

    assert cli.main(["sync", "-v"]) == 0  # no one holds it now
    assert REPORT.fullmatch(capsys.readouterr().out).group(2) == "1"


@pytest.mark.parametrize("code", [errno.ENOLCK, errno.EOPNOTSUPP], ids=["ENOLCK", "EOPNOTSUPP"])
def test_a_file_system_without_locks_syncs_without_the_lock_and_says_so(fake_claude, monkeypatch, capsys, code):
    fake_claude.session().assistant(T, output=5)

    def cannot_lock(fd: int, operation: int) -> None:
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(fcntl, "flock", cannot_lock)
    note = f"ccs stat: cannot lock the archive ({os.strerror(code)}); syncing it without the lock\n"
    store, report = sync_archive(context())
    try:
        assert report is not None and report.files_parsed == 1 and count(store, "messages") == 1
    finally:
        store.close()
    assert capsys.readouterr().err == note

    assert cli.main(["sync"]) == 0
    assert capsys.readouterr() == ("", note)


def test_sync_command_prints_nothing_and_v_prints_the_report(fake_claude, capsys):
    s = fake_claude.session()
    s.prompt(T)
    s.assistant(T, output=5)
    assert cli.main(["sync"]) == 0
    assert capsys.readouterr() == ("", "")

    s.assistant(T + MIN, output=6)
    fake_claude.session("/work/beta").assistant(T, output=1)
    assert cli.main(["sync", "-v"]) == 0
    out, err = capsys.readouterr()
    assert REPORT.fullmatch(out).groups() == ("2", "2", None, "0") and err == ""
    store = Store.open(the_archive())
    try:
        assert count(store, "messages") == 3
    finally:
        store.close()


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(("files", "terminal", "cpus", "shown"), [
    (51, True, 1, True),
    (51, True, 2, True),  # a pool parses the files, this process draws the line as it writes them
    (50, True, 1, False),
    (51, False, 1, False),
])
def test_a_progress_line_shows_on_a_terminal_when_more_than_50_files_need_reading(fake_claude, monkeypatch, files,
                                                                                  terminal, cpus, shown):
    for n in range(files):
        fake_claude.session(f"/work/p{n}").assistant(T, output=1)
    stderr = Terminal() if terminal else io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(sync_module, "_cpu_count", lambda: cpus)

    store, report = sync_archive(context())
    store.close()

    assert (report.files_parsed, report.workers) == (files, cpus)
    text = stderr.getvalue()
    if shown:
        assert f" {files}/{files}" in text
        assert text.endswith("\r") and text.rsplit("\r", 2)[1].strip() == ""  # erased when done
    else:
        assert text == ""


def test_the_progress_line_is_redrawn_in_place_and_erased_at_the_end():
    out = io.StringIO()
    line = ProgressLine(out, interval=0, columns=60)
    line(1, 4)
    line(4, 4)
    line.close()

    text = out.getvalue()
    assert "\n" not in text and "\x1b" not in text
    start, first, last, blank, end = text.split("\r")
    assert (start, end) == ("", "")
    assert first == "reading transcripts █████░░░░░░░░░░░░░░░ 1/4"
    assert last == "reading transcripts ████████████████████ 4/4"
    assert blank == " " * len(last)


def test_the_progress_line_fits_a_narrow_terminal():
    out = io.StringIO()
    ProgressLine(out, interval=0, columns=40)(412, 1830)
    assert out.getvalue() == "\rreading transcripts 412/1,830"
    out = io.StringIO()
    ProgressLine(out, interval=0, columns=12)(412, 1830)
    assert out.getvalue() == "\r412/1,830"


def test_the_progress_line_is_redrawn_at_most_once_an_interval_and_always_at_the_end():
    out = io.StringIO()
    line = ProgressLine(out, interval=3600, columns=80)
    for done in range(1, 101):
        line(done, 100)
    assert [frame.rsplit(" ", 1)[1] for frame in out.getvalue().split("\r")[1:]] == ["1/100", "100/100"]


def test_the_sync_module_loads_neither_rich_nor_the_renderer():
    code = ("import sys, ccs.stat.ingest.sync; "
            "sys.exit(1 if any(m == 'rich' or m.startswith(('rich.', 'ccs.stat.render')) for m in sys.modules) else 0)")
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
