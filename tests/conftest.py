"""Shared test setup: every test gets its own Claude Code folder, data folder and cache, so no test ever
reads the real ~/.claude or writes to the real ~/.local/share/ccstat."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CCSTAT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    for name in ("NO_COLOR", "FORCE_COLOR", "CCSTAT_NOW", "CCSTAT_MUTE", "CCSTAT_DEBUG", "CCSTAT_OFFLINE",
                 "COLORFGBG"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def fake_claude(tmp_path):
    from builders import FakeClaude

    return FakeClaude(tmp_path / "claude")
