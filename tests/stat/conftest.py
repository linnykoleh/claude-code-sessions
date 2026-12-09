"""Shared test setup: every test gets its own Claude Code folder, data folder and cache, so no test ever
reads the real ~/.claude or writes to the real ~/.local/share/ccstat."""

from __future__ import annotations

import io
import sys
import tempfile

import pytest


def pytest_configure(config):
    """Test modules build their PriceTable when they are imported, before any fixture runs, and a PriceTable adds the
    prices `ccs stat prices update` left in the cache. Until the fixture below takes over, the cache is an empty folder,
    so a collection never reads the developer's own ~/.cache/ccstat nor warns about it."""
    config._ccstat_cache = tempfile.TemporaryDirectory(prefix="ccstat-test-cache-")
    config._ccstat_env = pytest.MonkeyPatch()
    config._ccstat_env.setenv("XDG_CACHE_HOME", config._ccstat_cache.name)
    # `ccs stat html` opens the page it writes: no test starts a browser (a test that looks at it sets its own)
    config._ccstat_env.setattr("webbrowser.open", lambda url, *args, **kwargs: True)


def pytest_unconfigure(config):
    if hasattr(config, "_ccstat_env"):
        config._ccstat_env.undo()
        config._ccstat_cache.cleanup()


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    # stdin is no terminal, so that `ccs stat` prints rather than opening its window, also under pytest -s
    monkeypatch.setattr(sys, "stdin", io.StringIO())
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


@pytest.fixture
def store(tmp_path):
    """An empty archive at tmp_path/archive.db, closed after the test."""
    from ccs.stat.ingest.store import Store

    archive = Store.open(tmp_path / "archive.db")
    yield archive
    archive.close()


@pytest.fixture
def golden(request):
    """check(name, text) compares text with tests/stat/golden/<name>.txt, ignoring spaces at the ends of lines (an
    editor may strip them). With --update-golden (tests/conftest.py) it writes the file instead; review the diff
    before committing."""
    from pathlib import Path

    folder = Path(__file__).parent / "golden"
    update = request.config.getoption("--update-golden")

    def normalized(text: str) -> str:
        return "\n".join(line.rstrip() for line in text.rstrip().splitlines()) + "\n"

    def check(name: str, text: str) -> None:
        path = folder / f"{name}.txt"
        if update:
            path.write_text(normalized(text), encoding="utf-8")
            return
        assert path.exists(), f"no golden file {path.name}: run pytest with --update-golden and review it"
        assert normalized(text) == normalized(path.read_text(encoding="utf-8"))

    return check
