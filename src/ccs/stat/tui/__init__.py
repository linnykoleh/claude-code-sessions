"""The window of `ccs stat` (app.py), drawn with Textual: in a terminal, `ccs stat` without a command opens it (see
ccs.stat.cli). Textual is imported only when the window opens, so the commands that print start without it."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse

    from ..context import AppContext


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    """Opens the window on the synced archive, with the flags `ccs stat` was given, and closes the archive after."""
    from ..commands._common import load_store, theme_for
    from .app import CcstatApp, Pages

    theme = theme_for(ctx, args)  # before the window takes the terminal: --theme auto may ask it for its background
    store = load_store(ctx)
    try:
        app = CcstatApp(Pages(ctx, args, store, theme))
        app.run()
        return app.return_code or 0
    finally:
        store.close()
