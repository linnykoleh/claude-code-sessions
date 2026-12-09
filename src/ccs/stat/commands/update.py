"""`ccs stat update`: installs the latest ccs, its statistics included, over this one with uv, as running install.sh
again does, and says what changed: 'Upgraded ccs X -> Y', 'ccs X reinstalled (already the latest version)',
'Installed ccs Y' when uv had no ccs before (one run from a clone, say), or 'Downgraded ccs X -> Y'. The versions are
the ones `uv tool list` gives for the package claude-code-sessions-cli before and after the install.

It finds uv as install.sh does: first in the folder where uv's own installer puts it ($XDG_BIN_HOME, else
~/.local/bin), then each uv on PATH in turn, and takes the first one for which `uv --version` exits 0. A uv that does
not run is passed over quietly: mise's shim for uv, say, is on PATH even in a folder where mise has no uv version for
it to run.

It runs `uv tool install --force --reinstall --quiet --managed-python <source>`, where the source is the tarball of the
main branch on GitHub, or $CCS_REPO when set (as install.sh takes it). An older uv without --managed-python gets
`--python-preference only-managed`: either way uv runs ccs on a Python of its own, never the system's. uv's own
messages, an error among them, reach the terminal as uv prints them. Without uv, when no uv runs, or when uv fails,
the command says so in one line and exits 1.

It uses the network, which only it and `ccs stat prices update` may do, and reads no Claude Code data."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ..context import AppContext

NAME = "update"
HELP = "install the latest ccs from GitHub over this one (with uv)"
ORDER = 99
NEEDS_DATA = False

PACKAGE = "claude-code-sessions-cli"  # as uv knows ccs
COMMAND = "ccs"  # as the messages name it, as install.sh does
ARCHIVE = "https://github.com/linnykoleh/claude-code-sessions/archive/refs/heads/main.tar.gz"
INSTALLER = "curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash"
MANAGED_PYTHON = ["--managed-python"]
MANAGED_PYTHON_OF_OLD_UV = ["--python-preference", "only-managed"]


class UpdateError(Exception):
    """Why ccs could not update itself, as one line for `ccs stat: <message>`."""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Takes no flags of its own; the common ones do not change what it does."""


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    uv = find_uv(ctx.env)
    source = ctx.env.get("CCS_REPO") or ARCHIVE
    before = installed_version(uv)
    command = [uv, "tool", "install", "--force", "--reinstall", "--quiet", *python_flags(uv), source]
    print(f"Installing {COMMAND} from {source}", flush=True)  # before uv's own messages, if it prints any
    try:
        code = subprocess.run(command, check=False).returncode
    except OSError as error:
        raise UpdateError(f"could not run {uv}: {error.strerror or error}") from None
    after = installed_version(uv)
    if code != 0:
        still = f"; {COMMAND} {after} is still installed" if after is not None and after == before else ""
        raise UpdateError(f"could not install {COMMAND} from {source}: uv exited with code {code}{still}")
    if after is None:
        raise UpdateError(f"uv installed {PACKAGE} from {source}, but `uv tool list` does not list it")
    print(outcome(before, after))
    return 0


def find_uv(env: Mapping[str, str]) -> str:
    """The first of `uv_candidates` that runs; UpdateError when there is none, or none of them runs."""
    candidates = uv_candidates(env)
    for uv in candidates:
        if runs(uv):
            return uv
    if not candidates:
        raise UpdateError(f"uv is not on PATH, and ccs updates itself with uv. Install both with: {INSTALLER}")
    raise UpdateError(f"uv does not run: {', '.join(candidates)}. Install uv and ccs again with: {INSTALLER}")


def uv_candidates(env: Mapping[str, str]) -> list[str]:
    """Each uv there is, once, in the order install.sh tries them: the one where uv's own installer puts uv
    ($XDG_BIN_HOME, else ~/.local/bin, which install.sh puts first on PATH), then each one on PATH."""
    home = env.get("HOME") or os.path.expanduser("~")
    folders = [env.get("XDG_BIN_HOME") or os.path.join(home, ".local", "bin"),
               *env.get("PATH", os.defpath).split(os.pathsep)]
    found = (shutil.which("uv", path=folder) for folder in folders)  # None for an empty entry, not the current folder
    return list(dict.fromkeys(os.path.abspath(uv) for uv in found if uv is not None))


def runs(uv: str) -> bool:
    """Whether `uv --version` exits 0. It gets no input and its output is dropped: a uv that does not run may
    complain, or ask a question (mise asks whether to trust a folder's config) that no one would see."""
    try:
        done = subprocess.run([uv, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, check=False)
    except OSError:
        return False
    return done.returncode == 0


def python_flags(uv: str) -> list[str]:
    """The flags that make uv use a Python it manages itself: --managed-python, or its older spelling."""
    try:
        shown = subprocess.run([uv, "tool", "install", "--help"], capture_output=True, text=True, check=False).stdout
    except OSError:
        shown = ""
    return MANAGED_PYTHON if "--managed-python" in shown else MANAGED_PYTHON_OF_OLD_UV


def installed_version(uv: str) -> str | None:
    """The version of ccs that uv has installed as a tool, or None when it has none (or cannot say)."""
    try:
        listed = subprocess.run([uv, "tool", "list"], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return listed_version(listed.stdout) if listed.returncode == 0 else None


def listed_version(listing: str) -> str | None:
    """ccs's version in the output of `uv tool list`: the line 'claude-code-sessions-cli v0.5.0' gives '0.5.0'."""
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == PACKAGE:
            return fields[1].removeprefix("v")
    return None


def outcome(before: str | None, after: str) -> str:
    """The line that says what the install did, worded as install.sh words it."""
    if before is None:
        return f"Installed {COMMAND} {after}"
    if before == after:
        return f"{COMMAND} {after} reinstalled (already the latest version)"
    verb = "Upgraded" if _version_key(after) >= _version_key(before) else "Downgraded"
    return f"{verb} {COMMAND} {before} -> {after}"


def _version_key(version: str) -> tuple[int, ...]:
    """'0.10.2' as (0, 10, 2), compared as numbers, as install.sh compares them: the first three parts, each by the
    digits it starts with (none count as 0)."""
    numbers = [int(match.group()) if (match := re.match(r"\d+", part)) else 0 for part in version.split(".")[:3]]
    return tuple(numbers + [0] * (3 - len(numbers)))
