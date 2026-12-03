"""Checks that the files git tracks hold nothing private, before a push (spec §6.9). For each file `git ls-files`
lists it prints `file:line: category`, never the text that matched, and it exits 1 when it finds anything:

- home folder: this machine's home folder ($HOME), also spelled /Users/<name> or /home/<name>, and each of these
  in a folder name: with '-' for '/', or as Claude Code names its folders in ~/.claude/projects, with '-' for every
  character but letters and digits (-Users-zoe-acme-billing). A home of one part, such as /root, has no folder-name
  spelling: '-root' would be every --root option;
- project name: the name of a folder the person ran Claude Code in. The names are read when the check runs, from
  the first "cwd" of each transcript in $CLAUDE_CONFIG_DIR/projects (else ~/.claude/projects), and are never printed
  or written anywhere. Names shorter than 4 characters, common words (src, docs, test…) and the name of this
  repository's own folder are left out. A name matches in any case, as a whole word: letters, digits, '_' and '-'
  around it make another word;
- e-mail address: any but noreply ones and those at example domains (example.com, .org, .net, *.example);
- UUID: any, also one inside a longer id such as org-<uuid>, but placeholders whose groups each repeat one character,
  such as 11111111-aaaa-bbbb-cccc-222222222222;
- control character: in text files (a file with a NUL byte is binary), the bidi controls (U+202A–U+202E,
  U+2066–U+2069, U+200E, U+200F, U+061C), which can make code read differently from what it does, and every other
  control character but tab, newline and carriage return.

LICENSE (it names the author) is not checked, and links to the author's GitHub account (github.com/linnykoleh and
its raw.githubusercontent.com files) are skipped where they stand in a line.

    python3 scripts/privacy_check.py              # in the repository, or with --root <folder>

Exit code 0 when clean, 1 when something was found, 2 when the folder is not in a git repository. It needs only
the standard library, so any Python from 3.11 runs it, from a git hook too."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

ALLOWED_FILES = frozenset({"LICENSE"})
ALLOWED_LINK = re.compile(
    r"(?:https?://)?(?:www\.|raw\.)?github(?:usercontent)?\.com/linnykoleh(?![\w-])[^\s\"'<>()\[\]]*")
COMMON_WORDS = frozenset({
    "src", "app", "apps", "doc", "docs", "test", "tests", "demo", "code", "work", "main", "home", "temp", "tmp",
    "repo", "repos", "project", "projects", "scripts", "tools", "data", "dev", "lib", "web", "api", "cli", "server",
    "client", "sandbox", "playground", "desktop", "documents", "downloads",
})
MIN_NAME = 4  # characters
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
EXAMPLE_DOMAINS = ("example.com", "example.org", "example.net")
UUID = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
NOT_ALNUM = re.compile(r"[^A-Za-z0-9]")  # what Claude Code turns into '-' when it names a project's folder
# the control characters to report, as code points so that this file holds none of them: C0 but tab, newline and
# carriage return; DEL; C1; then the bidi controls
CONTROL_POINTS = (*range(0x00, 0x09), 0x0B, 0x0C, *range(0x0E, 0x20), *range(0x7F, 0xA0),
                  0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))
CONTROL = re.compile("[" + "".join(re.escape(chr(point)) for point in CONTROL_POINTS) + "]")
CWD = re.compile(rb'"cwd"\s*:\s*"((?:[^"\\]|\\.)*)"')
PRIVATE_LINES = (b'{"type":"session-owner"', b'{"type":"last-prompt"')  # never read, as ccs stat never reads them
CATEGORIES = ("home folder", "project name", "e-mail address", "UUID", "control character")


class NotARepository(Exception):
    pass


@dataclass(frozen=True)
class Rules:
    home: re.Pattern[str] | None  # None: no home folder to look for
    names: re.Pattern[str] | None  # None: no project names were found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=Path.cwd(),
                        help="a folder of the repository to check (default: the current folder)")
    args = parser.parse_args(argv)
    try:
        root = repository_root(args.root)
        files = tracked_files(root)
    except NotARepository as error:
        print(f"privacy check: {error}", file=sys.stderr)
        return 2
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    names = checked_names(project_names(config), own=root.name)
    findings = scan(root, files, Rules(home=home_pattern(), names=name_pattern(names)))
    for path, line, category in findings:
        print(f"{path}:{line}: {category}")
    if not names:
        print(f"privacy check: no transcripts in {config / 'projects'}, so project names were not checked",
              file=sys.stderr)
    checked = f"{len(files)} tracked files checked against {len(names)} project names"
    if not findings:
        print(f"privacy check: clean, {checked}", file=sys.stderr)
        return 0
    found_in = len({path for path, _, _ in findings})
    print(f"privacy check: {_count(len(findings), 'finding')} in {_count(found_in, 'file')} ({checked})",
          file=sys.stderr)
    return 1


def repository_root(folder: Path) -> Path:
    top = _git(folder, "rev-parse", "--show-toplevel").strip()
    return Path(top)


def tracked_files(root: Path) -> list[str]:
    return sorted(name for name in _git(root, "ls-files", "-z").split("\0") if name)


def _git(folder: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, check=False)
    except OSError as error:
        raise NotARepository(f"cannot run git: {error.strerror or error}") from None
    if done.returncode != 0:
        raise NotARepository(f"{folder} is not a git repository")
    return os.fsdecode(done.stdout)


def project_names(config: Path) -> set[str]:
    """The last part of the first cwd of each transcript in <config>/projects: the folders Claude Code ran in."""
    names = set()
    for transcript in sorted(config.glob("projects/*/*.jsonl")):
        cwd = first_cwd(transcript)
        if cwd:
            names.add(os.path.basename(cwd.rstrip("/")))
    return names


def first_cwd(path: Path) -> str | None:
    """The first "cwd" value in a transcript, found in each line's bytes, so no prompt text is ever decoded."""
    try:
        with open(path, "rb") as lines:
            for line in lines:
                if line.startswith(PRIVATE_LINES):
                    continue
                match = CWD.search(line)
                if match is None:
                    continue
                try:
                    value = json.loads(b'"' + match.group(1) + b'"')
                except ValueError:
                    continue
                return value or None
    except OSError:
        return None
    return None


def checked_names(names: Iterable[str], *, own: str) -> list[str]:
    """The project names worth looking for: not too short, not a common word, not this repository's own folder."""
    return sorted(name for name in set(names)
                  if len(name) >= MIN_NAME and name.lower() not in COMMON_WORDS and name.lower() != own.lower())


def name_pattern(names: list[str]) -> re.Pattern[str] | None:
    if not names:
        return None
    alternatives = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])", re.IGNORECASE)


def home_pattern() -> re.Pattern[str] | None:
    """This machine's home folder, and /Users/<name> and /home/<name> for its last part, each also in a folder name;
    None without a home folder."""
    try:
        home = Path.home()
    except RuntimeError:
        return None
    if len(home.parts) < 2:  # '/' or nothing
        return None
    paths = {str(home), f"/Users/{home.name}", f"/home/{home.name}"}
    folders = {spelling for path in paths if len(Path(path).parts) > 2  # not /root: '-root' is an option
               for spelling in (path.replace("/", "-"), NOT_ALNUM.sub("-", path))}
    # a path ends before anything but a letter, digit, '_' or '-'; a folder name goes on with '-' and the next part
    # of the path, so it ends before anything but a letter, digit or '_': -Users-zoe-acme is zoe's, -Users-zoey is not
    return re.compile(rf"(?:{_either(paths)})(?![\w-])|(?:{_either(folders)})(?![A-Za-z0-9_])")


def _either(spellings: Iterable[str]) -> str:
    """The spellings as alternatives of a regular expression, the longest first."""
    return "|".join(re.escape(spelling) for spelling in sorted(spellings, key=len, reverse=True))


def scan(root: Path, files: Iterable[str], rules: Rules) -> list[tuple[str, int, str]]:
    """(file, line, category) of each finding, once per line and category, in the order of files and lines."""
    found = set()
    for name in files:
        if name in ALLOWED_FILES:
            continue
        path = root / name
        try:
            data = os.fsencode(os.readlink(path)) if path.is_symlink() else path.read_bytes()
        except OSError:  # gone from the working tree, or a submodule's folder
            continue
        binary = b"\0" in data
        for number, line in enumerate(data.decode("utf-8", errors="replace").split("\n"), 1):
            for category in line_findings(ALLOWED_LINK.sub(_blank, line), rules, binary=binary):
                found.add((name, number, category))
    return sorted(found, key=lambda item: (item[0], item[1], CATEGORIES.index(item[2])))


def line_findings(line: str, rules: Rules, *, binary: bool) -> list[str]:
    found = []
    if rules.home is not None and rules.home.search(line):
        found.append("home folder")
    if rules.names is not None and rules.names.search(line):
        found.append("project name")
    if any(not _allowed_email(match.group()) for match in EMAIL.finditer(line)):
        found.append("e-mail address")
    if any(not _placeholder(match.group()) for match in UUID.finditer(line)):
        found.append("UUID")
    if not binary and CONTROL.search(line):
        found.append("control character")
    return found


def _allowed_email(address: str) -> bool:
    address = address.lower()
    domain = address.rpartition("@")[2]
    if "noreply" in address or "no-reply" in address:
        return True
    return domain.endswith(".example") or any(domain == d or domain.endswith(f".{d}") for d in EXAMPLE_DOMAINS)


def _placeholder(uuid: str) -> bool:
    return all(len(set(group.lower())) == 1 for group in uuid.split("-"))


def _blank(match: re.Match[str]) -> str:
    return " " * len(match.group())


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


if __name__ == "__main__":
    sys.exit(main())
