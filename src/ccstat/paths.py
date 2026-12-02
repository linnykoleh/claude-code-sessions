"""Where ccstat reads Claude Code's data and keeps its own archive, cache, snapshots and imports."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path


def _home(env: Mapping[str, str]) -> Path:
    return Path(env.get("HOME") or os.path.expanduser("~"))


def config_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Claude Code's data folder: $CLAUDE_CONFIG_DIR, else ~/.claude."""
    raw = env.get("CLAUDE_CONFIG_DIR")
    return Path(raw).expanduser() if raw else _home(env) / ".claude"


def data_dir(env: Mapping[str, str] = os.environ) -> Path:
    """ccstat's own durable data: $CCSTAT_DATA_DIR, else $XDG_DATA_HOME/ccstat, else ~/.local/share/ccstat."""
    if env.get("CCSTAT_DATA_DIR"):
        return Path(env["CCSTAT_DATA_DIR"]).expanduser()
    base = env.get("XDG_DATA_HOME")
    return (Path(base).expanduser() if base else _home(env) / ".local" / "share") / "ccstat"


def cache_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Data ccstat can rebuild at any time: $XDG_CACHE_HOME/ccstat, else ~/.cache/ccstat."""
    base = env.get("XDG_CACHE_HOME")
    return (Path(base).expanduser() if base else _home(env) / ".cache") / "ccstat"


def archive_path(config: Path, data: Path) -> Path:
    """One archive per Claude Code data folder, so demo data never mixes with real data."""
    key = hashlib.sha1(str(config.expanduser().resolve()).encode()).hexdigest()[:12]
    return data / f"archive-{key}.db"


def statusline_dir(data: Path) -> Path:
    """Snapshots of the status line that `ccstat record` appends, one file per month."""
    return data / "statusline"


def imports_dir(data: Path) -> Path:
    """Copies of Claude Code files kept for import, such as an old stats-cache.json."""
    return data / "imports"
