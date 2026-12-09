"""The rich console every command prints with.

- `--color never`, or NO_COLOR with `--color auto`: plain text, not a single escape code (no bold either).
- `--color always`: colour even into a pipe, for `less -R`; the flag wins over NO_COLOR, as no-color.org asks.
- FORCE_COLOR set to anything but '' makes any output count as a terminal, so a pipe gets colour too
  (force-color.org); NO_COLOR still wins under `--color auto`.
- Colour depth: 24-bit when COLORTERM is truecolor or 24bit, 256 colours when TERM ends in 256color or kitty,
  else the 16 standard ones. A dumb terminal (TERM dumb or unknown) gets none, unless `--color always`.
- Output that is not a terminal is 80 columns wide, or $COLUMNS, unless `--width` is given. rich alone would
  take the width of whichever of stdin, stdout or stderr is still a terminal, so `ccs stat | cat` would not be 80.
- No highlighting and no emoji codes: numbers keep the text colour and ':name:' stays as written.

All of this is read from `env` and handed to rich as its public arguments, so a test can pass its own
environment. rich still measures a terminal itself when neither `--width` nor COLUMNS gives the width.

`--theme auto` may also ask the terminal for its background colour (OSC 11, ask_background), for 100 ms at most,
and only when the console draws colour on a terminal and the session is not over SSH."""

from __future__ import annotations

import os
import re
import select
import sys
import time
from collections.abc import Mapping
from typing import IO

from rich.console import Console

COLOR_MODES = ("auto", "always", "never")
PIPE_WIDTH = 80
DUMB_TERMS = ("dumb", "unknown")
# What is your background colour (OSC 11)? Then: what are you (DA1)? Nearly every terminal answers DA1, and in the
# order asked, so its reply says that no colour is coming when the first question got none.
BACKGROUND_QUERY = b"\x1b]11;?\x07\x1b[c"
DA1_REPLY = re.compile(rb"\x1b\[\?[0-9;]*c")
ASK_TIMEOUT = 0.1  # seconds
# Set by sshd: the terminal is at the far end of a network link, whose round trip may well take longer than the wait.
SSH_VARIABLES = ("SSH_CONNECTION", "SSH_TTY")


def make_console(*, color: str = "auto", width: int | None = None, file: IO[str] | None = None,
                 record: bool = False, env: Mapping[str, str] = os.environ) -> Console:
    if color not in COLOR_MODES:
        raise ValueError(f"unknown --color value: {color} (expected auto, always or never)")
    terminal = color == "always" or _is_terminal(file, env)
    plain = color == "never" or (color == "auto" and env.get("NO_COLOR", "") != "")
    if width is None:
        width = _columns(env) or (None if terminal else PIPE_WIDTH)
    return Console(
        file=file,
        width=width,
        record=record,
        force_terminal=terminal,
        color_system=None if plain else _color_system(env, terminal=terminal, always=color == "always"),
        no_color=plain,
        highlight=False,
        emoji=False,
    )


def _is_terminal(file: IO[str] | None, env: Mapping[str, str]) -> bool:
    """FORCE_COLOR set to anything but '' says yes; otherwise the file is asked (stdout when none is given)."""
    return env.get("FORCE_COLOR", "") != "" or _isatty(sys.stdout if file is None else file)


def _isatty(file: object) -> bool:
    isatty = getattr(file, "isatty", None)
    try:
        return isatty is not None and isatty()
    except ValueError:  # a closed file
        return False


def ask_background(env: Mapping[str, str] = os.environ, *, file: IO[str] | None = None, tty: str = "/dev/tty",
                   timeout: float = ASK_TIMEOUT) -> str | None:
    """What the terminal answers when asked for its background colour (OSC 11) and then for what it is (DA1), for
    theme.parse_osc11 to read; None when nothing came back in `timeout` seconds, or when ccs stat does not ask:

    - the output (`file`, stdout when None) is not a terminal, as in a pipe, so no one sees the colours;
    - TERM is dumb: such a terminal answers no question;
    - the session is over SSH (SSH_CONNECTION or SSH_TTY set): the reply may come after the wait, when the terminal
      echoes input again, and show on the screen or on the shell's next prompt;
    - ccs stat runs in the background, where touching its terminal would stop it;
    - the terminal (`tty`: the controlling one) cannot be opened or set, as on a system without termios.

    Whether there is colour at all is the console's to say (--color, NO_COLOR, a pipe): the commands ask through
    commands._common.theme_for, which asks only when their console draws colour. The terminal neither echoes the
    answer nor waits for Enter while ccs stat reads it, and its modes are put back after. The wait ends at the DA1
    reply, so a terminal that does not know OSC 11 costs no more than a round trip.
    """
    if env.get("TERM", "").strip().lower() in DUMB_TERMS:
        return None
    if any(env.get(name, "") != "" for name in SSH_VARIABLES):
        return None
    if not _isatty(sys.stdout if file is None else file):
        return None
    try:
        import termios
    except ImportError:  # not a POSIX system
        return None
    try:
        fd = os.open(tty, os.O_RDWR | os.O_NOCTTY)
    except OSError:
        return None
    try:
        reply = _exchange(fd, BACKGROUND_QUERY, timeout) if _in_foreground(fd) else b""
    except (OSError, termios.error):
        reply = b""
    finally:
        os.close(fd)
    return reply.decode("ascii", "replace") or None


def _in_foreground(fd: int) -> bool:
    """Whether this process may use the terminal at `fd`: a job in the background of its controlling terminal may
    not (it would be stopped). A terminal that is not the controlling one stops no one."""
    try:
        return os.tcgetpgrp(fd) == os.getpgrp()
    except OSError:  # not the controlling terminal
        return True


def _exchange(fd: int, query: bytes, timeout: float) -> bytes:
    """Writes `query` to the terminal at `fd` with its echo and line editing off, and reads what it answers until
    a reply to DA1 has come or `timeout` seconds have passed; then puts the terminal's modes back."""
    import termios

    saved = termios.tcgetattr(fd)
    quiet = termios.tcgetattr(fd)
    quiet[3] &= ~(termios.ECHO | termios.ICANON)
    quiet[6][termios.VMIN], quiet[6][termios.VTIME] = 1, 0  # a read returns what has come, a byte at least
    termios.tcsetattr(fd, termios.TCSANOW, quiet)
    try:
        os.write(fd, query)
        reply = b""
        deadline = time.monotonic() + timeout
        while not DA1_REPLY.search(reply):
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                break
            chunk = os.read(fd, 1024)
            if not chunk:
                break
            reply += chunk
        return reply
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, saved)


def _columns(env: Mapping[str, str]) -> int | None:
    columns = env.get("COLUMNS", "")
    return int(columns) if columns.isdigit() and int(columns) > 0 else None


def _color_system(env: Mapping[str, str], *, terminal: bool, always: bool) -> str | None:
    """rich's name for the colours the output can show, or None for no colour at all."""
    term = env.get("TERM", "").strip().lower()
    if not terminal or (term in DUMB_TERMS and not always):
        return None
    if env.get("COLORTERM", "").strip().lower() in ("truecolor", "24bit"):
        return "truecolor"
    return "256" if term.rpartition("-")[2] in ("256color", "kitty") else "standard"
