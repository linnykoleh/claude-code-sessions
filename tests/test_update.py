"""`ccstat update`: it installs the latest ccstat with uv the way install.sh does and names the outcome, from the
versions `uv tool list` gives before and after. A fake uv on PATH stands in for the real one, so no test touches the
network or the tools installed on the machine."""

from __future__ import annotations

import os
import stat

import pytest

from ccstat.cli import main
from ccstat.commands import update

ARCHIVE = "https://github.com/linnykoleh/claude-code-stats/archive/refs/heads/main.tar.gz"

FAKE_UV = """#!/bin/sh
# A stand-in for uv. `tool list` lists ccstat at the version in ./installed (none when the file is missing);
# `tool install --help` prints ./help; `tool install ...` logs its arguments to ./calls, then fails with the
# message in ./fail when that file exists, else "installs" the version in ./latest.
here=$(dirname "$0")
case "$1 $2" in
  "tool list")
    if [ -f "$here/installed" ]; then printf 'ccstat v%s\\n- ccstat\\n' "$(cat "$here/installed")"; fi
    printf 'other-tool v9.9.9\\n- other-tool\\n'
    exit 0 ;;
  "tool install")
    if [ "$3" = "--help" ]; then cat "$here/help"; exit 0; fi
    printf '%s\\n' "$*" >> "$here/calls"
    if [ -f "$here/fail" ]; then cat "$here/fail" >&2; exit 2; fi
    cp "$here/latest" "$here/installed"
    exit 0 ;;
esac
echo "fake uv: unexpected arguments: $*" >&2
exit 3
"""

NEW_UV_HELP = "      --managed-python       Require use of uv-managed Python versions\n"
OLD_UV_HELP = "      --python-preference <PYTHON_PREFERENCE>\n"


class FakeUv:
    """The fake uv's folder, first on PATH: `installed` is the version uv has (None: ccstat is not a uv tool),
    `latest` the version an install brings, `fail` uv's error message when the install fails."""

    def __init__(self, folder):
        self.folder = folder

    def set(self, *, installed: str | None, latest: str, help_text: str = NEW_UV_HELP, fail: str | None = None):
        for name, text in (("installed", installed), ("latest", latest), ("help", help_text), ("fail", fail)):
            path = self.folder / name
            if text is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(text, encoding="utf-8")

    def calls(self) -> list[str]:
        path = self.folder / "calls"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def installed(self) -> str | None:
        path = self.folder / "installed"
        return path.read_text(encoding="utf-8") if path.exists() else None


@pytest.fixture
def fake_uv(tmp_path, monkeypatch) -> FakeUv:
    folder = tmp_path / "fake-bin"
    folder.mkdir()
    script = folder / "uv"
    script.write_text(FAKE_UV, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("PATH", os.pathsep.join([str(folder), os.defpath]))  # the shell's cat, cp and dirname
    monkeypatch.delenv("CCSTAT_REPO", raising=False)
    return FakeUv(folder)


def test_update_prints_version_change_with_fake_uv(fake_uv, capfd, tmp_path):
    fake_uv.set(installed="0.1.0", latest="0.1.1")

    assert main(["update"]) == 0

    out, err = capfd.readouterr()
    assert out.splitlines() == [f"Installing ccstat from {ARCHIVE}", "Upgraded ccstat 0.1.0 -> 0.1.1"]
    assert err == ""
    assert fake_uv.calls() == [f"tool install --force --reinstall --quiet --managed-python {ARCHIVE}"]
    assert fake_uv.installed() == "0.1.1"
    assert not (tmp_path / "data").exists()  # it reads no Claude Code data and opens no archive


@pytest.mark.parametrize(("installed", "latest", "said"), [
    ("0.1.0", "0.1.0", "ccstat 0.1.0 reinstalled (already the latest version)"),
    ("0.9.0", "0.10.0", "Upgraded ccstat 0.9.0 -> 0.10.0"),  # compared as numbers, not as text
    ("0.2.0", "0.1.1", "Downgraded ccstat 0.2.0 -> 0.1.1"),
    (None, "0.1.1", "Installed ccstat 0.1.1"),  # a ccstat that uv did not install, such as one run from a clone
])
def test_update_names_each_outcome_as_install_sh_does(fake_uv, capfd, installed, latest, said):
    fake_uv.set(installed=installed, latest=latest)

    assert main(["update"]) == 0

    assert capfd.readouterr().out.splitlines()[-1] == said


def test_update_without_uv_explains_what_to_do(tmp_path, monkeypatch, capfd):
    empty = tmp_path / "bin-without-uv"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    assert main(["update"]) == 1

    out, err = capfd.readouterr()
    assert out == ""
    assert err == ("ccstat: uv is not on PATH, and ccstat updates itself with uv. Install both with: curl -fsSL "
                   "https://raw.githubusercontent.com/linnykoleh/claude-code-stats/main/install.sh | bash\n")


def test_update_with_an_old_uv_asks_for_its_own_python_by_preference(fake_uv, capfd):
    fake_uv.set(installed="0.1.0", latest="0.1.1", help_text=OLD_UV_HELP)

    assert main(["update"]) == 0

    assert fake_uv.calls() == [
        f"tool install --force --reinstall --quiet --python-preference only-managed {ARCHIVE}"]
    assert capfd.readouterr().out.splitlines()[-1] == "Upgraded ccstat 0.1.0 -> 0.1.1"


def test_update_that_uv_fails_leaves_uv_error_and_one_line_of_its_own(fake_uv, capfd):
    fake_uv.set(installed="0.1.0", latest="0.1.1", fail="error: Failed to fetch: main.tar.gz (no network)\n")

    assert main(["update"]) == 1

    out, err = capfd.readouterr()
    assert out.splitlines() == [f"Installing ccstat from {ARCHIVE}"]
    assert err.splitlines() == [
        "error: Failed to fetch: main.tar.gz (no network)",  # uv's own message, as uv printed it
        f"ccstat: could not install ccstat from {ARCHIVE}: uv exited with code 2; ccstat 0.1.0 is still installed",
    ]
    assert fake_uv.installed() == "0.1.0"


def test_update_installs_from_ccstat_repo_when_it_is_set(fake_uv, capfd, monkeypatch, tmp_path):
    clone = tmp_path / "claude-code-stats"
    monkeypatch.setenv("CCSTAT_REPO", str(clone))
    fake_uv.set(installed="0.1.0", latest="0.1.1")

    assert main(["update"]) == 0

    assert fake_uv.calls() == [f"tool install --force --reinstall --quiet --managed-python {clone}"]
    assert capfd.readouterr().out.splitlines() == [f"Installing ccstat from {clone}", "Upgraded ccstat 0.1.0 -> 0.1.1"]


def test_update_reads_the_version_from_uv_tool_list_lines():
    listing = "other-tool v9.9.9\n- other-tool\nccstat v0.1.0\n- ccstat\nccstat-extra v2.0.0\n- ccstat-extra\n"

    assert update.listed_version(listing) == "0.1.0"
    assert update.listed_version("other-tool v9.9.9\n- other-tool\n") is None
    assert update.listed_version("") is None


def test_update_is_a_command_that_needs_no_data():
    assert (update.NAME, update.NEEDS_DATA) == ("update", False)
