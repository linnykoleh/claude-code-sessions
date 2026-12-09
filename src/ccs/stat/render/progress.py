"""A progress line for a terminal, such as `reading transcripts ████████░░░░░░░░░░░░ 412/1,830`, which a long sync
draws on stderr. It is redrawn in place (a carriage return, no escape codes) at most every `interval` seconds and
whenever the job is done, never as wide as the terminal so it cannot wrap, and erased by close() so that whatever
is printed next starts on a clean line."""

from __future__ import annotations

import os
import time
from typing import TextIO

BAR = 20  # cells
FILLED, EMPTY = "█", "░"
FALLBACK_COLUMNS = 80


class ProgressLine:
    """Call it with (done, total) as the job goes on, then close() it."""

    def __init__(self, file: TextIO, label: str = "reading transcripts", *, interval: float = 0.1,
                 columns: int | None = None) -> None:
        self._file = file
        self._label = label
        self._interval = interval
        self._room = (columns or _columns(file)) - 1  # text in the last column wraps on some terminals
        self._drawn = 0  # cells the line takes now
        self._last: float | None = None  # when it was last drawn

    def __call__(self, done: int, total: int) -> None:
        now = time.monotonic()
        if done < total and self._last is not None and now - self._last < self._interval:
            return
        self._last = now
        text = self._text(done, total)
        self._file.write("\r" + text.ljust(self._drawn))  # spaces cover what a longer line left
        self._file.flush()
        self._drawn = max(self._drawn, len(text))

    def close(self) -> None:
        if self._drawn:
            self._file.write("\r" + " " * self._drawn + "\r")
            self._file.flush()
            self._drawn = 0

    def _text(self, done: int, total: int) -> str:
        """The widest form that fits: label, bar and count; label and count; the count; the count cut short."""
        count = f"{done:,}/{total:,}"
        filled = max(0, min(BAR, BAR * done // total)) if total > 0 else BAR
        bar = FILLED * filled + EMPTY * (BAR - filled)
        for text in (f"{self._label} {bar} {count}", f"{self._label} {count}", count):
            if len(text) <= self._room:
                return text
        return count[:max(self._room, 0)]


def _columns(file: TextIO) -> int:
    try:
        return os.get_terminal_size(file.fileno()).columns or FALLBACK_COLUMNS
    except (AttributeError, ValueError, OSError):  # not a terminal, or a file without a descriptor
        return FALLBACK_COLUMNS
