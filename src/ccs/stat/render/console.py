"""The rich console `ccs stat prices` prints its table with.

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
environment. rich still measures a terminal itself when neither `--width` nor COLUMNS gives the width."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from typing import IO

from rich.console import Console

COLOR_MODES = ("auto", "always", "never")
PIPE_WIDTH = 80
DUMB_TERMS = ("dumb", "unknown")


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
