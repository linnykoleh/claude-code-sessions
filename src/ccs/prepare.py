"""Fills the caches of the list and of the search before the list opens, when many sessions have to be read: on the
first run, and after an update that changed what the list's cache holds. Two processes read them, as one takes twice
as long, and a progress line on stderr counts the sessions. The list then finds every session read, and so does the
first search."""

from __future__ import annotations

import signal
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

from ccs import index, search
from ccs.progress import ProgressLine
from ccs.sessions import find_session_files, parse_session

LABEL = "reading sessions, preparing cache"
MANY_BYTES = 100_000_000  # with less to read, about a third of a second, the list reads it itself and shows nothing
PROCESSES = 2

Read = Tuple[Path, dict, str]  # a transcript, its session as the list's cache keeps it, its text for the search


def prepare(projects_dir: Path, cache_dir: Path) -> None:
    """Read the sessions the list's cache lacks, or has as they were before they changed, into both caches; nothing
    when they take less than MANY_BYTES. What was read before a Ctrl-C is kept, so the next run goes on from there."""
    index_file, text_file = index.index_file(cache_dir), search.text_file(cache_dir)
    sessions = index.read_cache(index_file)
    unread: Dict[Path, List[int]] = {}
    for path in find_session_files(projects_dir):
        try:
            st = path.stat()
        except OSError:
            continue
        key = [st.st_mtime_ns, st.st_size]
        if sessions.get(str(path), {}).get("key") != key:
            unread[path] = key
    if sum(map(_size, unread)) < MANY_BYTES:
        return

    texts = search.read_cache(text_file)
    now = time.time()
    line = ProgressLine(sys.stderr, LABEL) if sys.stderr.isatty() else None
    try:
        if line:
            line(0, len(unread))  # the first session can take seconds
        with closing(read_all(list(unread))) as results:
            for done, (path, session, text) in enumerate(results, 1):
                sessions[str(path)] = {"key": unread[path], "read": now, "session": session}
                texts[str(path)] = {"key": unread[path], "read": now, "text": text}
                if line:
                    line(done, len(unread))
    finally:
        if line:
            line.close()
        index.write_cache(index_file, sessions)
        search.write_cache(text_file, texts)


def read_all(paths: List[Path]) -> Iterator[Read]:
    """Each transcript as soon as it is read, in no order, so that one long session does not hold the count up.
    Where a pool of processes cannot start or breaks down, this process reads what the pool did not."""
    left = dict.fromkeys(paths)
    if len(paths) > 1:
        import concurrent.futures as futures  # here, not on top: fzf runs ccs often, and only this needs it

        try:
            pool = futures.ProcessPoolExecutor(PROCESSES, initializer=_ignore_interrupts)
            try:
                for future in futures.as_completed([pool.submit(read, path) for path in paths]):
                    result = future.result()
                    del left[result[0]]
                    yield result
            finally:
                pool.shutdown(cancel_futures=True)
        except (OSError, NotImplementedError, ImportError, futures.BrokenExecutor):
            pass  # no semaphores here, as in some containers, or a process that could not start or was killed
    yield from map(read, left)


def read(path: Path) -> Read:
    return path, parse_session(path).to_json(), search.said_in(path)


def _ignore_interrupts() -> None:
    """Run in each reading process: Ctrl-C is left to the main process, which stops the pool."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def _size(path: Path) -> int:
    """Bytes to read for the session at `path`, the transcripts of its subagents included."""
    try:
        agents = (path.with_suffix("") / "subagents").rglob("*.jsonl")
        return path.stat().st_size + sum(agent.stat().st_size for agent in agents)
    except OSError:  # gone since it was found
        return 0
