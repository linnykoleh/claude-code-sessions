"""`ccs stat claude-command [install|uninstall|status]`: adds /ccstat to Claude Code, takes it away, or says whether it
is there (status, the default). In a Claude Code session, /ccstat [command] [flags] runs ccs stat and shows what it
prints as the command's output, to the person alone: the model neither reads nor rewrites it, so it costs no tokens.

/ccstat is a mod: a Claude Code plugin of function hooks, whose module (claude_command.ts in this package) registers
the command and answers it by running ccs stat. Install writes it into Claude Code's skills folder, which Claude Code
loads by itself as ccstat@skills-dir, in new sessions and after /reload-plugins in an open one:

    <config>/skills/ccstat/hooks/register.ts            the module, naming the ccs stat it runs
    <config>/skills/ccstat/hooks/hooks.json             names the module
    <config>/skills/ccstat/.claude-plugin/plugin.json   the manifest

where <config> is Claude Code's folder ($CLAUDE_CONFIG_DIR, else ~/.claude). These three files are all that ccs stat
ever writes there, and only on `ccs stat claude-command install`; settings.json is never touched. The module's first
line is MARKER: install rewrites a /ccstat whose module starts with it and leaves alone a folder that holds anything
else, and uninstall removes the three files of such a /ccstat and the folders they leave empty, nothing else.

The module runs the ccs stat that installed it, as `<its Python> -P -m ccs stat`, which needs nothing on Claude Code's
PATH. Status says when that Python is gone, or when the files differ from what this ccs stat writes (another version,
or another ccs stat): install again to rewrite them."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from .. import __version__

if TYPE_CHECKING:
    from ..context import AppContext

NAME = "claude-command"
HELP = "add /ccstat to Claude Code or take it away: install, uninstall, status"
ORDER = 96
NEEDS_DATA = False

ACTIONS = ("install", "uninstall", "status")
PLUGIN = "ccstat"
MODULE = "hooks/register.ts"
HOOKS = "hooks/hooks.json"
MANIFEST = ".claude-plugin/plugin.json"
TEMPLATE = "claude_command.ts"  # in the ccs stat package
MARKER = "// Written by `ccs stat claude-command install`; `ccs stat claude-command uninstall` removes it."
ARGV_PREFIX = "const CCSTAT: readonly string[] = "
ARGV_LINE = ARGV_PREFIX + "['ccs', 'stat']"  # the template's line, which install fills in
DESCRIPTION = "/ccstat: statistics of your Claude Code usage from ccs stat, shown to you and not sent to the model"
HOMEPAGE = "https://github.com/linnykoleh/claude-code-sessions"
INSTALL = "ccs stat claude-command install"


class ClaudeCommandError(Exception):
    """Why /ccstat could not be installed or removed, as one line for `ccs stat: <message>`."""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", nargs="?", choices=ACTIONS, default="status",
                        help="install, uninstall, or status (the default)")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    folder = plugin_folder(ctx.config_dir)
    if args.action == "install":
        print(install(ctx.config_dir, ccstat_argv()))
    elif args.action == "uninstall":
        print(uninstall(folder))
    else:
        print(status(folder, ccstat_argv()))
    return 0


def plugin_folder(config_dir: Path) -> Path:
    return config_dir / "skills" / PLUGIN


def ccstat_argv() -> list[str]:
    """How the module starts this ccs stat: with the Python that runs it now and -m ccs stat, so that it needs nothing
    on Claude Code's PATH, which for a session the desktop app starts may not hold ~/.local/bin. -P keeps the session's
    folder off sys.path, where `-m` alone would put it first: an argparse.py or json.py in the project would be
    imported in place of the standard library's."""
    return [sys.executable, "-P", "-m", "ccs", "stat"] if sys.executable else ["ccs", "stat"]


def plugin_files(argv: Sequence[str]) -> dict[str, str]:
    """The files of /ccstat by their path in its folder, as install writes them, in the order it writes them: the
    manifest last, so that the folder is a plugin only once its module is there."""
    from importlib import resources

    template = resources.files("ccs.stat").joinpath(TEMPLATE).read_text(encoding="utf-8")
    manifest = {"name": PLUGIN, "version": __version__, "description": DESCRIPTION, "homepage": HOMEPAGE,
                "license": "MIT"}
    return {
        MODULE: template.replace(ARGV_LINE, ARGV_PREFIX + json.dumps(list(argv)), 1),
        HOOKS: json.dumps({"modules": ["./register.ts"]}, indent=2) + "\n",
        MANIFEST: json.dumps(manifest, indent=2) + "\n",
    }


def install(config_dir: Path, argv: Sequence[str]) -> str:
    """Writes /ccstat's files, or rewrites those of a /ccstat that ccs stat wrote, and says what it did."""
    if not config_dir.is_dir():
        raise ClaudeCommandError(f"there is no Claude Code folder at {config_dir}: run Claude Code once, or set "
                                 "CLAUDE_CONFIG_DIR to the folder it uses")
    folder = plugin_folder(config_dir)
    ours = is_ours(folder)
    if not ours and holds_files(folder):
        raise ClaudeCommandError(f"{folder} holds files that ccs stat did not write; leaving it as it is")
    files = plugin_files(argv)
    if ours and all(_read(folder / path) == text for path, text in files.items()):
        return f"/ccstat is already in Claude Code, as this ccs stat writes it: {folder}"
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")
    done = "Updated /ccstat in" if ours else "Added /ccstat to"
    return (f"{done} Claude Code: {folder}\n"
            "New sessions have it; in a session that is open, run /reload-plugins first.\n"
            "Try /ccstat or /ccstat projects --period 7d: it takes ccs stat's commands and flags, and what it prints "
            "is shown to you alone, never sent to the model.")


def uninstall(folder: Path) -> str:
    """Removes the files of a /ccstat that ccs stat wrote and the folders they leave empty, and says what it did."""
    if not is_ours(folder):
        if holds_files(folder):
            raise ClaudeCommandError(f"{folder} holds files that ccs stat did not write; leaving it as it is")
        return "/ccstat is not in Claude Code: nothing to remove"
    for path in (MODULE, HOOKS, MANIFEST):
        (folder / path).unlink(missing_ok=True)
    for emptied in (folder / "hooks", folder / ".claude-plugin", folder):
        try:
            emptied.rmdir()
        except OSError:  # not there, or it holds files that ccs stat did not write
            pass
    left = f"\nLeft {folder}: it holds files that ccs stat did not write." if folder.exists() else ""
    return (f"Removed /ccstat from Claude Code: {folder}\n"
            f"Open sessions drop it as they notice, or at /reload-plugins.{left}")


def status(folder: Path, argv: Sequence[str]) -> str:
    """Whether /ccstat is in Claude Code, which ccs stat it runs, and what is amiss with it, if anything."""
    if not is_ours(folder):
        if holds_files(folder):
            return f"/ccstat is not in Claude Code: {folder} holds files that ccs stat did not write"
        return f"/ccstat is not in Claude Code; to add it, run: {INSTALL}"
    lines = [f"/ccstat is in Claude Code: {folder}"]
    runs = installed_argv(folder)
    if runs is not None and not _found(runs[0]):
        lines.append(f"The ccs stat it runs is gone ({runs[0]}); run: {INSTALL}")
        return "\n".join(lines)
    if runs is not None:
        lines.append(f"It runs {shlex.join(runs)}")
    if any(_read(folder / path) != text for path, text in plugin_files(argv).items()):
        lines.append(f"It differs from what this ccs stat writes (another version, or another ccs stat); to rewrite "
                     f"it, run: {INSTALL}")
    return "\n".join(lines)


def is_ours(folder: Path) -> bool:
    """Whether `folder` holds a /ccstat that ccs stat wrote: one whose module starts with MARKER."""
    return _read(folder / MODULE).split("\n", 1)[0] == MARKER


def holds_files(folder: Path) -> bool:
    """Whether anything but empty folders is there: a file or a link at `folder` or anywhere under it."""
    if folder.is_symlink() or not folder.is_dir():
        return folder.is_symlink() or folder.exists()
    return any(path.is_symlink() or not path.is_dir() for path in folder.rglob("*"))


def installed_argv(folder: Path) -> list[str] | None:
    """The command line the installed module starts ccs stat with, from its CCSTAT line; None when it has none."""
    for line in _read(folder / MODULE).splitlines():
        if line.startswith(ARGV_PREFIX):
            try:
                argv = json.loads(line.removeprefix(ARGV_PREFIX))
            except json.JSONDecodeError:
                return None
            if isinstance(argv, list) and argv and all(isinstance(word, str) for word in argv):
                return argv
            return None
    return None


def _found(program: str) -> bool:
    return Path(program).exists() if os.path.isabs(program) else shutil.which(program) is not None


def _read(path: Path) -> str:
    """The file's text; '' when it is missing or cannot be read as text."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
