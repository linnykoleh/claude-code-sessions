"""scripts/privacy_check.py on a throwaway git repository: it reports file:line and the category of each private
string in the files git tracks (the home folder, the names of the person's Claude Code projects, e-mail addresses,
UUIDs, control characters), never the name it matched, and exits 1; a clean repository exits 0.

The planted strings are put together at run time, so this file holds none of them and the check stays clean when it
scans this repository."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "privacy_check.py"
EMAIL = "bob" + "@" + "acme.io"
UUID = "-".join(("123e4567", "e89b", "12d3", "a456", "426614174000"))
RLO = chr(0x202E)  # right-to-left override: text that reads differently from what it does


@pytest.fixture
def check(tmp_path):
    """check(files, projects=…) → (exit code, stdout, stderr) of the script run in a new git repository of `files`
    (path → text or bytes) in the folder zoe-website, with HOME at tmp_path/home/zoe (or at `home`, a folder that
    need not exist) and a Claude Code folder whose transcripts ran in the `projects` folders, the first cwd of each
    file counting. Files named in `untracked` are written but not added."""
    home = tmp_path / "home" / "zoe"
    home.mkdir(parents=True)
    claude = tmp_path / "claude"
    # no GIT_DIR or GIT_INDEX_FILE from a git hook that runs the tests: git must see the new repository
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update({"HOME": str(home), "CLAUDE_CONFIG_DIR": str(claude)})

    def run(files: dict[str, str | bytes], projects: list[list[str]] | None = None,
            untracked: tuple[str, ...] = (), home: str | None = None) -> tuple[int, str, str]:
        repo = tmp_path / "zoe-website"
        repo.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", str(repo)], env=env, check=True)
        for name, content in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8", newline="")
        tracked = [name for name in files if name not in untracked]
        if tracked:
            subprocess.run(["git", "-C", str(repo), "add", "--", *tracked], env=env, check=True)
        for n, cwds in enumerate(projects or []):
            folder = claude / "projects" / f"-project-{n}"
            folder.mkdir(parents=True, exist_ok=True)
            lines = [{"type": "file-history-snapshot", "snapshot": {}}]  # a record without a cwd comes first
            lines += [{"type": "user", "cwd": cwd, "sessionId": f"s{n}", "message": {"content": "hi"}} for cwd in cwds]
            (folder / f"s{n}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        script_env = env if home is None else {**env, "HOME": home}
        result = subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, env=script_env, capture_output=True,
                                text=True, check=False)
        return result.returncode, result.stdout, result.stderr

    run.home = home
    return run


def test_privacy_check_reports_each_planted_string_by_file_line_and_category(check):
    home = check.home
    files = {
        "README.md": f"# demo\n\nData lives in {home}/.claude\n",
        "src/app.py": "import os\n\n# from the acme-billing service\nOWNER = '" + EMAIL + "'\n",
        "tests/fixture.json": '{"org": "' + UUID + '"}\n',
        "notes/raw.txt": "plain line\nreads " + RLO + "backwards\nbell \x07 here\n",
        "docs/linux.md": "On Linux the same folder is /home/zoe/.claude\n",
        "docs/case.md": "Also LEDGER-TOOL, in capitals.\n",
        "tests/ids.txt": "org-" + UUID + "\n",  # a UUID after a '-'
        # Claude Code's folder for /Users/zoe/acme-billing in ~/.claude/projects: the user's and the project's name
        "tests/folders.txt": "transcripts in projects/-Users-zoe-acme-billing\n",
    }

    code, out, err = check(files, projects=[["/work/acme-billing"], ["/srv/ledger-tool"]])

    assert code == 1
    assert out.splitlines() == [
        "README.md:3: home folder",
        "docs/case.md:1: project name",
        "docs/linux.md:1: home folder",
        "notes/raw.txt:2: control character",
        "notes/raw.txt:3: control character",
        "src/app.py:3: project name",
        "src/app.py:4: e-mail address",
        "tests/fixture.json:1: UUID",
        "tests/folders.txt:1: home folder",
        "tests/ids.txt:1: UUID",
    ]
    assert "10 findings in 8 files" in err


def test_privacy_check_never_prints_a_project_name(check):
    code, out, err = check({"a.txt": "acme-billing\n"}, projects=[["/work/acme-billing"]])

    assert (code, out) == (1, "a.txt:1: project name\n")
    assert "acme-billing" not in out + err


def test_privacy_check_passes_a_clean_repository(check):
    files = {
        "README.md": "Install from https://github.com/linnykoleh/acme-billing/archive/main.tar.gz or "
                     "raw.githubusercontent.com/linnykoleh/acme-billing/main/install.sh\n",
        "LICENSE": "Copyright (c) 2026 Zoe Acme-Billing <" + EMAIL + ">\n",
        "src/mail.py": "FROM = 'noreply@anthropic.com'\nTO = 'user@example.com'\nBOT = 'ci@users.noreply.github.com'\n",
        "tests/ids.py": "SESSION = '11111111-aaaa-bbbb-cccc-222222222222'\n"
                        "NIL = '00000000-0000-0000-0000-000000000000'\n",
        "src/words.py": "# docs, demo, code, work and main are words, not project names; so is abc\n",
        "src/names.py": "# acme-billing-v2 and acme-billings are other names; zoe-website is this repository\n",
        "src/users.py": "# -Users-zoey, -home-zoey and /home/zoey are another person's folders\n",
        "src/text.py": "TABS = 'a\\tb'\n\tindented\r\n",
        "assets/logo.bin": b"\x00\x01\x02\x1b[31m\x7f binary data",
    }
    projects = [["/work/acme-billing"], ["/work/abc"], ["/work/docs"], ["/Users/zoe/zoe-website"]]

    code, out, err = check(files, projects=projects)

    assert (code, out) == (0, "")
    assert "clean" in err


def test_privacy_check_finds_the_home_folder_as_claude_code_names_its_folders(check):
    # Claude Code puts '-' for every character but letters and digits, the '.' of zoe.ward too
    code, out, _ = check({"a.txt": "projects/-Users-zoe-ward-acme-billing\n"}, home="/Users/zoe.ward")

    assert (code, out) == (1, "a.txt:1: home folder\n")


def test_privacy_check_with_home_at_root_finds_root_paths_but_not_root_options(check):
    # '-root', /root as a folder name, would be every --root option
    files = {"run.sh": "python3 scripts/privacy_check.py --root .\n", "notes.md": "kept in /root/.claude\n"}

    code, out, _ = check(files, home="/root")

    assert (code, out) == (1, "notes.md:1: home folder\n")


def test_privacy_check_counts_only_the_first_cwd_of_a_transcript(check):
    code, out, _ = check({"a.txt": "later-folder\n"}, projects=[["/work/acme-billing", "/work/later-folder"]])

    assert (code, out) == (0, "")


def test_privacy_check_reads_only_the_files_git_tracks(check):
    files = {"tracked.txt": "fine\n", "untracked.txt": "mail " + EMAIL + "\n"}

    code, out, _ = check(files, untracked=("untracked.txt",))

    assert (code, out) == (0, "")


def test_privacy_check_without_claude_code_projects_still_checks_the_rest(check):
    code, out, err = check({"a.txt": "mail " + EMAIL + "\n"})

    assert (code, out) == (1, "a.txt:1: e-mail address\n")
    assert "project names were not checked" in err


def test_privacy_check_outside_a_git_repository_says_so(tmp_path):
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}

    result = subprocess.run([sys.executable, str(SCRIPT), "--root", str(tmp_path)], env=env, capture_output=True,
                            text=True, check=False)

    assert result.returncode == 2
    assert result.stdout == ""
    assert "not a git repository" in result.stderr
