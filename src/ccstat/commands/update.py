"""`ccstat update`: installs the latest ccstat over this one with uv, as running install.sh again does, and says what
changed: 'Upgraded ccstat X -> Y', 'ccstat X reinstalled (already the latest version)', 'Installed ccstat Y' when uv
had no ccstat before (one run from a clone, say), or 'Downgraded ccstat X -> Y'. The versions are the ones
`uv tool list` gives before and after the install.

It runs `uv tool install --force --reinstall --quiet --managed-python <source>`, where the source is the tarball of the
main branch on GitHub, or $CCSTAT_REPO when set (as install.sh takes it). An older uv without --managed-python gets
`--python-preference only-managed`: either way uv runs ccstat on a Python of its own, never the system's. uv's own
messages, an error among them, reach the terminal as uv prints them. Without uv on PATH, or when uv fails, the
command says so in one line and exits 1.

It uses the network, which only it and `ccstat prices update` may do, and reads no Claude Code data."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "update"
HELP = "install the latest ccstat from GitHub over this one (with uv)"
ORDER = 99
NEEDS_DATA = False

PACKAGE = "ccstat"
ARCHIVE = "https://github.com/linnykoleh/claude-code-stats/archive/refs/heads/main.tar.gz"
INSTALLER = "curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-stats/main/install.sh | bash"
MANAGED_PYTHON = ["--managed-python"]
MANAGED_PYTHON_OF_OLD_UV = ["--python-preference", "only-managed"]


class UpdateError(Exception):
    """Why ccstat could not update itself, as one line for `ccstat: <message>`."""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Takes no flags of its own; the common ones do not change what it does."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    uv = shutil.which("uv", path=ctx.env.get("PATH"))
    if uv is None:
        raise UpdateError(f"uv is not on PATH, and ccstat updates itself with uv. Install both with: {INSTALLER}")
    source = ctx.env.get("CCSTAT_REPO") or ARCHIVE
    before = installed_version(uv)
    command = [uv, "tool", "install", "--force", "--reinstall", "--quiet", *python_flags(uv), source]
    print(f"Installing {PACKAGE} from {source}", flush=True)  # before uv's own messages, if it prints any
    try:
        code = subprocess.run(command, check=False).returncode
    except OSError as error:
        raise UpdateError(f"could not run {uv}: {error.strerror or error}") from None
    after = installed_version(uv)
    if code != 0:
        still = f"; {PACKAGE} {after} is still installed" if after is not None and after == before else ""
        raise UpdateError(f"could not install {PACKAGE} from {source}: uv exited with code {code}{still}")
    if after is None:
        raise UpdateError(f"uv installed {PACKAGE} from {source}, but `uv tool list` does not list it")
    print(outcome(before, after))
    return 0


def python_flags(uv: str) -> list[str]:
    """The flags that make uv use a Python it manages itself: --managed-python, or its older spelling."""
    try:
        shown = subprocess.run([uv, "tool", "install", "--help"], capture_output=True, text=True, check=False).stdout
    except OSError:
        shown = ""
    return MANAGED_PYTHON if "--managed-python" in shown else MANAGED_PYTHON_OF_OLD_UV


def installed_version(uv: str) -> str | None:
    """The version of ccstat that uv has installed as a tool, or None when it has none (or cannot say)."""
    try:
        listed = subprocess.run([uv, "tool", "list"], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return listed_version(listed.stdout) if listed.returncode == 0 else None


def listed_version(listing: str) -> str | None:
    """ccstat's version in the output of `uv tool list`: the line 'ccstat v0.1.0' gives '0.1.0'."""
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == PACKAGE:
            return fields[1].removeprefix("v")
    return None


def outcome(before: str | None, after: str) -> str:
    """The line that says what the install did, worded as install.sh words it."""
    if before is None:
        return f"Installed {PACKAGE} {after}"
    if before == after:
        return f"{PACKAGE} {after} reinstalled (already the latest version)"
    verb = "Upgraded" if _version_key(after) >= _version_key(before) else "Downgraded"
    return f"{verb} {PACKAGE} {before} -> {after}"


def _version_key(version: str) -> tuple[int, ...]:
    """'0.10.2' as (0, 10, 2), compared as numbers, as install.sh compares them: the first three parts, each by the
    digits it starts with (none count as 0)."""
    numbers = [int(match.group()) if (match := re.match(r"\d+", part)) else 0 for part in version.split(".")[:3]]
    return tuple(numbers + [0] * (3 - len(numbers)))
