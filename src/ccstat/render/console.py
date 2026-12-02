"""The rich console every command prints with.

- `--color never`, or NO_COLOR with `--color auto`: plain text, not a single escape code (no bold either).
- `--color always`: colour even into a pipe, for `less -R`; the flag wins over NO_COLOR, as no-color.org asks.
- Output that is not a terminal is 80 columns wide, or $COLUMNS, unless `--width` is given. rich alone would
  take the width of whichever of stdin, stdout or stderr is still a terminal, so `ccstat | cat` would not be 80.
- No highlighting and no emoji codes: numbers keep the text colour and ':name:' stays as written."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import IO

from rich.console import Console

COLOR_MODES = ("auto", "always", "never")
PIPE_WIDTH = 80


def make_console(*, color: str = "auto", width: int | None = None, file: IO[str] | None = None,
                 record: bool = False, env: Mapping[str, str] = os.environ) -> Console:
    if color not in COLOR_MODES:
        raise ValueError(f"unknown --color value: {color} (expected auto, always or never)")
    plain = color == "never" or (color == "auto" and env.get("NO_COLOR", "") != "")
    console = Console(
        file=file,
        width=width,
        record=record,
        force_terminal=True if color == "always" else None,
        color_system=None if plain else "auto",
        no_color=plain,
        highlight=False,
        emoji=False,
        _environ=env,
    )
    if width is None and not console.is_terminal:
        columns = env.get("COLUMNS", "")
        console.width = int(columns) if columns.isdigit() and int(columns) > 0 else PIPE_WIDTH
    return console
