"""The subcommands: prices, sync and update. `ccs stat` without one opens the board (ccs.stat.board), which is no
subcommand. Every module in this package whose name does not start with '_' is one command, with:

    NAME: str            the subcommand, e.g. "sync"
    HELP: str            one line for `ccs stat --help`
    ORDER: int           position in the help list
    NEEDS_DATA: bool     whether it reads the archive
    add_arguments(parser) -> None
    run(ctx: AppContext, args: argparse.Namespace) -> int

Modules keep their top-level imports light (no rich), so `ccs stat --help` stays fast."""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

REQUIRED = ("NAME", "HELP", "ORDER", "NEEDS_DATA", "add_arguments", "run")


def discover() -> list[ModuleType]:
    found = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        if all(hasattr(module, attr) for attr in REQUIRED):
            found.append(module)
    return sorted(found, key=lambda m: (m.ORDER, m.NAME))
