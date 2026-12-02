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


@pytest.fixture
def store(tmp_path):
    """An empty archive at tmp_path/archive.db, closed after the test."""
    from ccstat.ingest.store import Store

    archive = Store.open(tmp_path / "archive.db")
    yield archive
    archive.close()


def pytest_addoption(parser):
    parser.addoption("--update-golden", action="store_true", default=False,
                     help="write the current output to tests/golden/ instead of comparing with it")


@pytest.fixture
def golden(request):
    """check(name, text) compares text with tests/golden/<name>.txt, ignoring spaces at the ends of lines (an
    editor may strip them). With --update-golden it writes the file instead; review the diff before committing."""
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
