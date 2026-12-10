"""Where ccs stat reads Claude Code's data and keeps its own archive, cache, snapshots and imports. What ccs stat keeps
of the person's sessions (the archive, its lock, the snapshots, the HTML page) holds their titles, project folders and
the paths of changed files, so the folders made for it and its files are the person's alone (private_dir,
private_opener), whatever the umask lets other users read."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path

PRIVATE_DIR = 0o700  # a folder ccs stat makes for its data
PRIVATE_FILE = 0o600  # a file that holds what ccs stat keeps of the sessions


def private_dir(folder: Path) -> Path:
    """`folder`, made when it is missing (any missing folder above it in the usual mode) for the person alone, 0700
    whatever the umask. A folder that is there keeps its mode, which may be the person's choice."""
    if not folder.is_dir():
        folder.mkdir(mode=PRIVATE_DIR, parents=True, exist_ok=True)
        folder.chmod(PRIVATE_DIR)
    return folder


def private_opener(path: str, flags: int) -> int:
    """An opener for open(): a file it creates is the person's alone (0600, less what the umask takes)."""
    return os.open(path, flags, PRIVATE_FILE)


def _home(env: Mapping[str, str]) -> Path:
    return Path(env.get("HOME") or os.path.expanduser("~"))


def config_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Claude Code's data folder: $CLAUDE_CONFIG_DIR, else ~/.claude."""
    raw = env.get("CLAUDE_CONFIG_DIR")
    return Path(raw).expanduser() if raw else _home(env) / ".claude"


def data_dir(env: Mapping[str, str] = os.environ) -> Path:
    """ccs stat's own durable data: $CCSTAT_DATA_DIR, else $XDG_DATA_HOME/ccstat, else ~/.local/share/ccstat."""
    if env.get("CCSTAT_DATA_DIR"):
        return Path(env["CCSTAT_DATA_DIR"]).expanduser()
    base = env.get("XDG_DATA_HOME")
    return (Path(base).expanduser() if base else _home(env) / ".local" / "share") / "ccstat"


def cache_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Data ccs stat can rebuild at any time: $XDG_CACHE_HOME/ccstat, else ~/.cache/ccstat."""
    base = env.get("XDG_CACHE_HOME")
    return (Path(base).expanduser() if base else _home(env) / ".cache") / "ccstat"


def archive_path(config: Path, data: Path) -> Path:
    """One archive per Claude Code data folder, so demo data never mixes with real data."""
    key = hashlib.sha1(str(config.expanduser().resolve()).encode()).hexdigest()[:12]
    return data / f"archive-{key}.db"


def statusline_dir(data: Path) -> Path:
    """Snapshots of the status line that `ccs stat record` appended until it was removed, one file per month."""
    return data / "statusline"


def imports_dir(data: Path) -> Path:
    """Copies of Claude Code files kept for import, such as an old stats-cache.json."""
    return data / "imports"
