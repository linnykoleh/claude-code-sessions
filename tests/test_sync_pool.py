"""Syncing many files, and syncing side by side: a pool of parser processes gives the same archive as parsing in
one process and starts at 8 changed files; syncs of one archive take turns, and one that waits too long reads the
archive as it is; `ccstat sync` prints nothing unless -v; a long sync on a terminal shows a progress line, which it
erases when it is done."""

from __future__ import annotations

import argparse
import fcntl
import io
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from demo.make_demo import make_demo

import ccstat
from ccstat import cli
from ccstat.context import AppContext
from ccstat.ingest import sync as sync_module
from ccstat.ingest.store import Store
from ccstat.ingest.sync import open_synced_store, sync, sync_archive
from ccstat.paths import archive_path
from ccstat.render.progress import ProgressLine

SRC = Path(ccstat.__file__).resolve().parents[1]
T = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
# What `ccstat sync -v` prints: files on disk, files read (and by how many processes), files gone, seconds.
REPORT = re.compile(r"synced (\d+) transcripts?: (\d+) read(?: by (\d+) processes)?, (\d+) gone, in \d+\.\d\d s\n")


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
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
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

        monkeypatch.setattr(os, "cpu_count", lambda: None)  # unknown: one CPU
        for s in sessions:
            s.assistant(T + 2 * MIN, output=3)
        assert sync(store, fake_claude.root).workers == 1
        assert count(store, "messages") == 23
    finally:
        store.close()


def test_concurrent_syncs_do_not_corrupt(fake_claude):
    for n in range(6):
        s = fake_claude.session(f"/work/p{n}")
        for k in range(40):
            s.prompt(T + k * MIN)
            s.assistant(T + k * MIN, output=k + 1)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")]))}

    runs = [subprocess.Popen([sys.executable, "-m", "ccstat", "sync", "-v"], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True) for _ in range(4)]
    outputs = [run.communicate(timeout=120) for run in runs]

    assert [(run.returncode, err) for run, (_, err) in zip(runs, outputs, strict=True)] == [(0, "")] * 4
    reports = [REPORT.fullmatch(out) for out, _ in outputs]
    assert all(reports), outputs
    # They took turns: one read the files, the others waited for it and then found nothing new.
    assert sorted(int(report.group(2)) for report in reports) == [0, 0, 0, 6]
    store = Store.open(the_archive())
    try:
        assert store.conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert (count(store, "files"), count(store, "messages"), count(store, "prompts")) == (6, 240, 240)
    finally:
        store.close()


def test_a_sync_that_waits_too_long_reads_the_archive_as_it_is(fake_claude, monkeypatch, capsys):
    fake_claude.session().assistant(T, output=5)
    monkeypatch.setattr(sync_module, "LOCK_WAIT", 0.3)
    path = the_archive()
    path.parent.mkdir(parents=True)
    held = os.open(f"{path}.lock", os.O_RDWR | os.O_CREAT)
    fcntl.flock(held, fcntl.LOCK_EX)  # another ccstat is syncing
    try:
        started = time.monotonic()
        store, report = sync_archive(context())
        waited = time.monotonic() - started
        try:
            assert report is None and count(store, "messages") == 0
        finally:
            store.close()
        assert cli.main(["sync", "-v"]) == 0
    finally:
        os.close(held)
    assert 0.3 <= waited < 3
    note = "ccstat: another ccstat is updating the archive; reading it as it is\n"
    assert capsys.readouterr() == ("the archive was not synced\n", note * 2)

    store, report = sync_archive(context())  # no one holds it now
    try:
        assert report is not None and report.files_parsed == 1 and count(store, "messages") == 1
    finally:
        store.close()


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


@pytest.mark.parametrize(("files", "terminal", "shown"), [(51, True, True), (50, True, False), (51, False, False)])
def test_a_progress_line_shows_on_a_terminal_when_more_than_50_files_need_reading(fake_claude, monkeypatch, files,
                                                                                  terminal, shown):
    for n in range(files):
        fake_claude.session(f"/work/p{n}").assistant(T, output=1)
    stderr = Terminal() if terminal else io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(os, "cpu_count", lambda: 1)  # parse here: the line is the same with a pool

    open_synced_store(context()).close()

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
    code = ("import sys, ccstat.ingest.sync; "
            "sys.exit(1 if any(m == 'rich' or m.startswith(('rich.', 'ccstat.render')) for m in sys.modules) else 0)")
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
