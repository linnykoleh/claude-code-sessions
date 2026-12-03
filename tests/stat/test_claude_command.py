"""`ccs stat claude-command install|uninstall|status`: /ccstat inside Claude Code. Install writes a small plugin of
function hooks (a mod) into Claude Code's skills folder, $CLAUDE_CONFIG_DIR/skills/ccstat, which Claude Code loads by
itself; uninstall removes what install wrote and nothing else; status says whether it is there. Every test has a
Claude Code folder of its own in tmp_path (conftest), so no test reads or writes the real ~/.claude."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

import pytest

from ccs.stat import __version__
from ccs.stat.cli import main
from ccs.stat.commands import claude_command

PLUGIN_FILES = [".claude-plugin/plugin.json", "hooks/hooks.json", "hooks/register.ts"]
THIS_CCSTAT = [sys.executable, "-P", "-m", "ccs", "stat"]
CLAUDE = shutil.which("claude")
MODULE_TESTS = Path(__file__).with_name("claude_command.test.ts")
MODULE_TESTS_CCSTAT = ["/opt/ccs/bin/python", "-P", "-m", "ccs", "stat"]  # the CCSTAT that claude_command.test.ts names


@pytest.fixture
def claude_dir() -> Path:
    """The test's Claude Code folder, made as Claude Code makes it on its first run."""
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"])
    folder.mkdir(parents=True)
    return folder


def plugin(claude_dir: Path) -> Path:
    return claude_dir / "skills" / "ccstat"


def files_under(folder: Path) -> dict[str, bytes]:
    """Every file under `folder`, by its path inside it, with its bytes."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def put(folder: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text, encoding="utf-8")


def run(capsys, *args: str) -> tuple[int, str, str]:
    code = main(["claude-command", *args])
    out, err = capsys.readouterr()
    return code, out, err


def test_install_writes_the_three_files_of_the_plugin_into_the_skills_folder(claude_dir, capsys):
    code, out, err = run(capsys, "install")

    assert (code, err) == (0, "")
    folder = plugin(claude_dir)
    assert sorted(files_under(folder)) == PLUGIN_FILES
    assert f"Added /ccstat to Claude Code: {folder}" in out
    assert "/reload-plugins" in out
    manifest = json.loads((folder / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert (manifest["name"], manifest["version"]) == ("ccstat", __version__)
    assert json.loads((folder / "hooks/hooks.json").read_text(encoding="utf-8")) == {"modules": ["./register.ts"]}


def test_the_module_runs_the_ccstat_that_installed_it_whatever_the_sessions_folder_holds(claude_dir, tmp_path, capsys):
    run(capsys, "install")

    module = (plugin(claude_dir) / "hooks/register.ts").read_text(encoding="utf-8")
    assert module.startswith(claude_command.MARKER + "\n")
    assert claude_command.ARGV_LINE not in module
    argv = claude_command.installed_argv(plugin(claude_dir))
    assert argv == THIS_CCSTAT
    # Claude Code runs it in the session's folder: a module there must not stand in for one that ccs stat imports.
    project = tmp_path / "project"
    put(project, {"argparse.py": "raise SystemExit('the project folder was on sys.path')\n"})
    done = subprocess.run([*argv, "--version"], capture_output=True, text=True, check=False, cwd=project)
    assert (done.returncode, done.stdout.strip(), done.stderr) == (0, f"ccs stat {__version__}", "")


def test_the_module_shows_the_output_to_the_person_alone_and_never_to_the_model():
    """What docs/stat.md promises: /ccstat costs no tokens, as its answer goes in no request to the model."""
    module = claude_command.plugin_files(THIS_CCSTAT)["hooks/register.ts"]

    assert "name: 'ccstat'" in module
    assert "isTextDisplayOnly: true" in module


@pytest.mark.skipif(CLAUDE is None, reason="claude is not on PATH")
def test_the_installed_module_passes_its_tests_under_claude_plugin_test(claude_dir, tmp_path):
    """claude_command.test.ts tests the module against Claude Code's own engine: how it splits the arguments, the width
    and colour it asks ccs stat for, the order of ccs stat's argv, the fence, and what it says when ccs stat prints
    nothing or cannot start. Its hooks stand for the engine and for ccs stat, so nothing runs ccs stat or goes to the
    network. claude gets a HOME of the test's own beside its CLAUDE_CONFIG_DIR, so it reads nothing of the person's."""
    claude_command.install(claude_dir, MODULE_TESTS_CCSTAT)
    folder = plugin(claude_dir)
    put(folder, {"tests/claude_command.test.ts": MODULE_TESTS.read_text(encoding="utf-8")})
    home = tmp_path / "home"
    home.mkdir()
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(home), "TMPDIR": str(tmp_path),
           "CLAUDE_CONFIG_DIR": str(claude_dir), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}

    done = subprocess.run([CLAUDE, "plugin", "test", str(folder)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=300, check=False)

    printed = done.stdout + done.stderr
    assert done.returncode == 0, printed
    assert re.search(r"^ *0 fail$", printed, re.MULTILINE), printed


def test_install_and_uninstall_touch_nothing_else_in_the_claude_code_folder(claude_dir, capsys):
    put(claude_dir, {
        "settings.json": '{"statusLine": {"type": "command", "command": "ccs stat record"}}\n',
        "commands/mine.md": "my own command\n",
        "skills/other/SKILL.md": "---\nname: other\n---\nanother skill\n",
        "projects/-work-app/0000.jsonl": "{}\n",
    })
    before = files_under(claude_dir)

    run(capsys, "install")
    after = files_under(claude_dir)
    assert {path: data for path, data in after.items() if path in before} == before
    assert sorted(set(after) - set(before)) == [f"skills/ccstat/{path}" for path in PLUGIN_FILES]

    run(capsys, "uninstall")
    assert files_under(claude_dir) == before


def test_install_again_says_the_plugin_is_there_and_rewrites_nothing(claude_dir, capsys):
    run(capsys, "install")
    module = plugin(claude_dir) / "hooks/register.ts"
    os.utime(module, (1, 1))

    code, out, _ = run(capsys, "install")

    assert code == 0
    assert out.startswith("/ccstat is already in Claude Code")
    assert module.stat().st_mtime == 1


def test_install_updates_a_plugin_that_another_ccstat_wrote(claude_dir, capsys):
    put(plugin(claude_dir), claude_command.plugin_files(["/old/python", "-m", "ccstat"]))
    put(plugin(claude_dir), {"hooks/register.ts": claude_command.MARKER + "\n// an older module\n"})

    code, out, _ = run(capsys, "install")

    assert code == 0
    assert out.startswith(f"Updated /ccstat in Claude Code: {plugin(claude_dir)}")
    assert files_under(plugin(claude_dir)) == {
        path: text.encode() for path, text in claude_command.plugin_files(THIS_CCSTAT).items()
    }


@pytest.mark.parametrize("files", [
    {"SKILL.md": "---\nname: ccs stat\n---\nmy own skill about ccs stat\n"},
    {"hooks/register.ts": "// my own mod\n", "hooks/hooks.json": '{"modules": ["./register.ts"]}\n'},
    {"notes.md": "a folder of my own\n"},
], ids=["a skill", "a mod", "a file"])
def test_install_leaves_a_folder_that_ccstat_did_not_write(claude_dir, capsys, files):
    put(plugin(claude_dir), files)
    before = files_under(claude_dir)

    code, out, err = run(capsys, "install")

    assert (code, out) == (1, "")
    assert err == f"ccs stat: {plugin(claude_dir)} holds files that ccs stat did not write; leaving it as it is\n"
    assert files_under(claude_dir) == before


def test_install_without_a_claude_code_folder_fails_and_makes_none(capsys):
    claude = Path(os.environ["CLAUDE_CONFIG_DIR"])

    code, out, err = run(capsys, "install")

    assert (code, out) == (1, "")
    assert err.startswith(f"ccs stat: there is no Claude Code folder at {claude}")
    assert not claude.exists()


def test_uninstall_removes_the_plugin_and_the_folders_it_leaves_empty(claude_dir, capsys):
    run(capsys, "install")

    code, out, err = run(capsys, "uninstall")

    assert (code, err) == (0, "")
    assert out.startswith(f"Removed /ccstat from Claude Code: {plugin(claude_dir)}")
    assert not plugin(claude_dir).exists()
    assert (claude_dir / "skills").is_dir()  # Claude Code's own folder, which may hold the person's skills


def test_uninstall_keeps_the_files_that_ccstat_did_not_write(claude_dir, capsys):
    run(capsys, "install")
    folder = plugin(claude_dir)
    put(folder, {"notes.md": "mine\n", "hooks/extra.ts": "// mine\n"})

    code, out, _ = run(capsys, "uninstall")

    assert code == 0
    assert sorted(files_under(folder)) == ["hooks/extra.ts", "notes.md"]
    assert f"Left {folder}: it holds files that ccs stat did not write." in out


def test_uninstall_refuses_a_plugin_that_ccstat_did_not_write(claude_dir, capsys):
    put(plugin(claude_dir), {
        ".claude-plugin/plugin.json": '{"name": "ccstat"}\n',
        "hooks/hooks.json": '{"modules": ["./register.ts"]}\n',
        "hooks/register.ts": "// someone else's /ccstat\n",
    })
    before = files_under(claude_dir)

    code, out, err = run(capsys, "uninstall")

    assert (code, out) == (1, "")
    assert err == f"ccs stat: {plugin(claude_dir)} holds files that ccs stat did not write; leaving it as it is\n"
    assert files_under(claude_dir) == before


def test_uninstall_without_the_plugin_has_nothing_to_remove(claude_dir, capsys):
    code, out, err = run(capsys, "uninstall")

    assert (code, err) == (0, "")
    assert out == "/ccstat is not in Claude Code: nothing to remove\n"
    assert files_under(claude_dir) == {}


def test_status_says_whether_the_command_is_installed_and_what_it_runs(claude_dir, capsys):
    not_there = "/ccstat is not in Claude Code; to add it, run: ccs stat claude-command install\n"
    assert run(capsys, "status") == (0, not_there, "")

    run(capsys, "install")
    code, out, _ = run(capsys, "status")
    assert code == 0
    assert out == f"/ccstat is in Claude Code: {plugin(claude_dir)}\nIt runs {shlex.join(THIS_CCSTAT)}\n"

    run(capsys, "uninstall")
    assert run(capsys, "status") == (0, not_there, "")


def test_status_is_what_the_command_does_without_an_action(claude_dir, capsys):
    run(capsys, "install")

    assert run(capsys) == run(capsys, "status")


def test_status_says_when_the_plugin_differs_from_what_this_ccstat_writes(claude_dir, tmp_path, capsys):
    other = tmp_path / "other" / "python"
    put(other.parent, {"python": ""})
    put(plugin(claude_dir), claude_command.plugin_files([str(other), "-m", "ccstat"]))

    _, out, _ = run(capsys, "status")

    assert out.startswith(f"/ccstat is in Claude Code: {plugin(claude_dir)}\nIt runs {other} -m ccstat\n")
    assert "differs from what this ccs stat writes" in out
    assert out.endswith("run: ccs stat claude-command install\n")


def test_status_says_when_the_ccstat_the_plugin_runs_is_gone(claude_dir, tmp_path, capsys):
    gone = tmp_path / "gone" / "python"
    put(plugin(claude_dir), claude_command.plugin_files([str(gone), "-m", "ccstat"]))

    _, out, _ = run(capsys, "status")

    assert out == (f"/ccstat is in Claude Code: {plugin(claude_dir)}\n"
                   f"The ccs stat it runs is gone ({gone}); run: ccs stat claude-command install\n")


def test_status_names_a_folder_that_ccstat_did_not_write(claude_dir, capsys):
    put(plugin(claude_dir), {"SKILL.md": "my own skill\n"})

    assert run(capsys, "status") == (
        0, f"/ccstat is not in Claude Code: {plugin(claude_dir)} holds files that ccs stat did not write\n", "")


def test_the_template_is_packaged_with_the_marker_first_and_one_line_naming_the_ccstat_to_run():
    template = resources.files("ccs.stat").joinpath("claude_command.ts").read_text(encoding="utf-8")

    assert template.startswith(claude_command.MARKER + "\n")
    assert template.count(claude_command.ARGV_LINE) == 1
    assert template.isascii()


def test_help_lists_the_command(capsys):
    with pytest.raises(SystemExit):
        main(["--help"])

    assert "claude-command" in capsys.readouterr().out
