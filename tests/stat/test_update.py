"""`ccs stat update`: it installs the latest ccs with uv the way install.sh does and names the outcome, from the
versions `uv tool list` gives before and after. It takes the first uv that runs, from ~/.local/bin first, then from
PATH. Fake uvs stand in for the real one, and every test has a HOME of its own, so no test touches the network or the
tools installed on the machine."""

from __future__ import annotations

import os
import stat

import pytest

from ccs.stat.cli import main
from ccs.stat.commands import update

ARCHIVE = "https://github.com/linnykoleh/claude-code-sessions/archive/refs/heads/main.tar.gz"
INSTALLER = "curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash"

FAKE_UV = """#!/bin/sh
# A stand-in for uv. `--version` names it; `tool list` lists ccs at the version in ./installed (none when the
# file is missing); `tool install --help` prints ./help; `tool install ...` logs its arguments to ./calls, then fails
# with the message in ./fail when that file exists, else "installs" the version in ./latest.
here=$(dirname "$0")
if [ "$1" = "--version" ]; then echo "uv 0.0.0 (fake)"; exit 0; fi
case "$1 $2" in
  "tool list")
    if [ -f "$here/installed" ]; then printf 'claude-code-sessions-cli v%s\\n- ccs\\n' "$(cat "$here/installed")"; fi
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

BROKEN_UV = """#!/bin/sh
# A uv that does not run, as mise's shim for uv where mise has no uv version: it logs its arguments to ./calls and
# fails, whatever it is asked. It needs no other command, so it works with nothing else on PATH.
printf '%s\\n' "$*" >> "${0%/*}/calls"
echo "mise ERROR No version is set for shim: uv" >&2
exit 1
"""

NEW_UV_HELP = "      --managed-python       Require use of uv-managed Python versions\n"
OLD_UV_HELP = "      --python-preference <PYTHON_PREFERENCE>\n"


class FakeUv:
    """A fake uv's folder: `installed` is the version uv has (None: ccs is not a uv tool), `latest` the version an
    install brings, `fail` uv's error message when the install fails."""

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


def put_uv(folder, script: str = FAKE_UV) -> FakeUv:
    """Writes `script` into `folder` (made when missing) as an executable named uv."""
    folder.mkdir(parents=True, exist_ok=True)
    uv = folder / "uv"
    uv.write_text(script, encoding="utf-8")
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return FakeUv(folder)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A HOME of the test's own, with no ~/.local/bin/uv, so that no test finds the uv installed on the machine."""
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.delenv("XDG_BIN_HOME", raising=False)
    return folder


@pytest.fixture
def fake_uv(tmp_path, monkeypatch) -> FakeUv:
    """A working fake uv, first on PATH."""
    fake = put_uv(tmp_path / "fake-bin")
    monkeypatch.setenv("PATH", os.pathsep.join([str(fake.folder), os.defpath]))  # the shell's cat, cp and dirname
    monkeypatch.delenv("CCS_REPO", raising=False)
    return fake


def test_update_prints_version_change_with_fake_uv(fake_uv, capfd, tmp_path):
    fake_uv.set(installed="0.1.0", latest="0.1.1")

    assert main(["update"]) == 0

    out, err = capfd.readouterr()
    assert out.splitlines() == [f"Installing ccs from {ARCHIVE}", "Upgraded ccs 0.1.0 -> 0.1.1"]
    assert err == ""
    assert fake_uv.calls() == [f"tool install --force --reinstall --quiet --managed-python {ARCHIVE}"]
    assert fake_uv.installed() == "0.1.1"
    assert not (tmp_path / "data").exists()  # it reads no Claude Code data and opens no archive


@pytest.mark.parametrize(("installed", "latest", "said"), [
    ("0.1.0", "0.1.0", "ccs 0.1.0 reinstalled (already the latest version)"),
    ("0.9.0", "0.10.0", "Upgraded ccs 0.9.0 -> 0.10.0"),  # compared as numbers, not as text
    ("0.2.0", "0.1.1", "Downgraded ccs 0.2.0 -> 0.1.1"),
    (None, "0.1.1", "Installed ccs 0.1.1"),  # a ccs that uv did not install, such as one run from a clone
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
    assert err == ("ccs stat: uv is not on PATH, and ccs updates itself with uv. Install both with: curl -fsSL "
                   "https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash\n")


def test_update_passes_over_a_uv_that_does_not_run_for_the_next_one_on_path(fake_uv, tmp_path, monkeypatch, capfd):
    shim = put_uv(tmp_path / "shims", BROKEN_UV)
    monkeypatch.setenv("PATH", os.pathsep.join([str(shim.folder), str(fake_uv.folder), os.defpath]))
    fake_uv.set(installed="0.1.0", latest="0.1.1")

    assert main(["update"]) == 0

    out, err = capfd.readouterr()
    assert out.splitlines() == [f"Installing ccs from {ARCHIVE}", "Upgraded ccs 0.1.0 -> 0.1.1"]
    assert err == ""  # the broken uv's complaint is not shown
    assert shim.calls() == ["--version"]  # asked whether it runs, and nothing more
    assert fake_uv.calls() == [f"tool install --force --reinstall --quiet --managed-python {ARCHIVE}"]


@pytest.mark.parametrize("where", ["~/.local/bin", "$XDG_BIN_HOME"])
def test_update_tries_the_uv_in_local_bin_before_the_ones_on_path(fake_uv, home, tmp_path, monkeypatch, capfd, where):
    # where install.sh has uv's own installer put uv: $XDG_BIN_HOME, else ~/.local/bin
    folder = home / ".local" / "bin" if where == "~/.local/bin" else tmp_path / "xdg-bin"
    if where == "$XDG_BIN_HOME":
        monkeypatch.setenv("XDG_BIN_HOME", str(folder))
    local = put_uv(folder)
    local.set(installed="0.1.0", latest="0.1.1")
    fake_uv.set(installed="0.1.0", latest="0.1.1")

    assert main(["update"]) == 0

    assert local.calls() == [f"tool install --force --reinstall --quiet --managed-python {ARCHIVE}"]
    assert fake_uv.calls() == []
    assert capfd.readouterr().out.splitlines()[-1] == "Upgraded ccs 0.1.0 -> 0.1.1"


def test_update_when_no_uv_runs_names_each_one_it_tried(home, tmp_path, monkeypatch, capfd):
    local = put_uv(home / ".local" / "bin", BROKEN_UV)
    shim = put_uv(tmp_path / "shims", BROKEN_UV)
    # no other folder on PATH: no uv of the machine's may answer; the same uv twice is tried once
    monkeypatch.setenv("PATH", os.pathsep.join([str(shim.folder), str(local.folder), str(shim.folder)]))

    assert main(["update"]) == 1

    out, err = capfd.readouterr()
    assert out == ""
    assert err == (f"ccs stat: uv does not run: {local.folder / 'uv'}, {shim.folder / 'uv'}. "
                   f"Install uv and ccs again with: {INSTALLER}\n")
    assert local.calls() == shim.calls() == ["--version"]


def test_update_with_an_old_uv_asks_for_its_own_python_by_preference(fake_uv, capfd):
    fake_uv.set(installed="0.1.0", latest="0.1.1", help_text=OLD_UV_HELP)

    assert main(["update"]) == 0

    assert fake_uv.calls() == [
        f"tool install --force --reinstall --quiet --python-preference only-managed {ARCHIVE}"]
    assert capfd.readouterr().out.splitlines()[-1] == "Upgraded ccs 0.1.0 -> 0.1.1"


def test_update_that_uv_fails_leaves_uv_error_and_one_line_of_its_own(fake_uv, capfd):
    fake_uv.set(installed="0.1.0", latest="0.1.1", fail="error: Failed to fetch: main.tar.gz (no network)\n")

    assert main(["update"]) == 1

    out, err = capfd.readouterr()
    assert out.splitlines() == [f"Installing ccs from {ARCHIVE}"]
    assert err.splitlines() == [
        "error: Failed to fetch: main.tar.gz (no network)",  # uv's own message, as uv printed it
        f"ccs stat: could not install ccs from {ARCHIVE}: uv exited with code 2; ccs 0.1.0 is still installed",
    ]
    assert fake_uv.installed() == "0.1.0"


def test_update_installs_from_ccs_repo_when_it_is_set(fake_uv, capfd, monkeypatch, tmp_path):
    clone = tmp_path / "claude-code-sessions"
    monkeypatch.setenv("CCS_REPO", str(clone))
    fake_uv.set(installed="0.1.0", latest="0.1.1")

    assert main(["update"]) == 0

    assert fake_uv.calls() == [f"tool install --force --reinstall --quiet --managed-python {clone}"]
    assert capfd.readouterr().out.splitlines() == [f"Installing ccs from {clone}", "Upgraded ccs 0.1.0 -> 0.1.1"]


def test_update_reads_the_version_from_uv_tool_list_lines():
    listing = ("other-tool v9.9.9\n- other-tool\nclaude-code-sessions-cli v0.1.0\n- ccs\n"
               "claude-code-sessions-cli-extra v2.0.0\n- ccs-extra\n")

    assert update.listed_version(listing) == "0.1.0"
    assert update.listed_version("other-tool v9.9.9\n- other-tool\n") is None
    assert update.listed_version("") is None


def test_update_is_a_command_that_needs_no_data():
    assert (update.NAME, update.NEEDS_DATA) == ("update", False)
