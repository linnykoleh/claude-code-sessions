"""Sorts a Bash command line into categories (spec §6.4): test, lint, build, git_commit, git_push or other. ccs stat
keeps the categories, never the command.

Quoted strings and here-documents are dropped first, so a commit message that mentions pytest is still a commit.
What is left is split into commands at &&, ||, |, &, ; and line ends (a line ending in a backslash goes on). Each
command gets the first category in priority order (test > lint > build > git_commit > git_push) whose rule matches
it, so `make test` is a test and no build. A command line has the categories of all its commands, so
`git commit && git push` counts as a commit and as a push.

A Bash call stores them as its bash_category (bash_category()): each once, in priority order and joined by commas,
such as `test,git_commit`, so the first is the call's one category (classify()). Readers test a category with
categories(), never by comparing the whole value."""

from __future__ import annotations

import re

CATEGORIES = ("test", "lint", "build", "git_commit", "git_push", "other")


def _names(names: str) -> str:
    """Tools called by name as whole words: `.venv/bin/pytest` is pytest, `pytest.ini` and `my-ruff` are not."""
    return rf"(?<![\w.-])(?:{names})(?![\w.-])"


def _command(names: str) -> str:
    """Tools that count only as the command itself, so `make` builds and `brew install make` does not: at the start
    of a command, after VAR=value settings, sudo, time, npx or uv run, with or without a path."""
    return rf"^\s*(?:(?:\w+=\S*|sudo|time|npx|uv\s+run)\s+)*(?:[^\s=]*/)?(?:{names})(?![\w.-])"


# git and its own options before the subcommand. Only -C, -c, --git-dir, --work-tree and --namespace take a value
# after a space, so in `git --no-pager log commit` the subcommand is log.
_GIT = r"\bgit(?:\s+(?:(?:-C|-c|--git-dir|--work-tree|--namespace)\s+[^-\s]\S*|-\S+))*\s+"
_END = r"(?![\w-])"  # the subcommand ends here: `git commit-tree` is no commit

_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("test", re.compile("|".join((
        _names("pytest|jest|vitest|rspec|phpunit|unittest"),
        r"\b(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b",
        r"\b(?:go|cargo|mvn|gradle|make)\s+test\b",
        r"\bmise\s+run\s+test\b",
    )))),
    ("lint", re.compile("|".join((
        _names("ruff|eslint|flake8|mypy|pyright|golangci-lint|shellcheck"),
        r"\b(?:prettier|black)\s(?:.*\s)?--check\b",
        r"\bmise\s+run\s+lint\b",
    )))),
    ("build", re.compile("|".join((
        r"\bnpm\s+run\s+build\b",
        r"\b(?:cargo|go|gradle|uv|docker)\s+build\b",
        r"\bmvn\s+(?:package|install)\b",
        _command("tsc|make"),
    )))),
    ("git_commit", re.compile(_GIT + "commit" + _END)),
    ("git_push", re.compile(_GIT + "push" + _END)),
)

# A here-document from `<<EOF` (or <<'EOF', <<-EOF) to its closing line; the rest of the opening line is kept.
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2\b", re.DOTALL | re.MULTILINE)
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
_SEPARATORS = re.compile(r"[\n;&|]+")


def bash_category(command: str) -> str:
    """What a Bash call stores as its bash_category: the categories of the commands in its command line, each once,
    in priority order and joined by commas, such as 'test,git_commit'; 'other' when none of its commands has one."""
    return ",".join(_categories(command))


def categories(value: str | None) -> frozenset[str]:
    """The categories in a stored bash_category, for membership tests such as
    `'git_commit' in categories(tool.bash_category)`. A call without a Bash command (None) has none."""
    return frozenset(value.split(",")) if value else frozenset()


def classify(command: str) -> str:
    """The one category of a Bash command line: the first of its categories."""
    return _categories(command)[0]


def _categories(command: str) -> tuple[str, ...]:
    """The categories of the commands in a command line, each once and in priority order; ('other',) when none of
    its commands has one."""
    bare = _QUOTED.sub(" ", _HEREDOC.sub(r" \3", command)).replace("\\\n", " ")
    found = {_category(part) for part in _SEPARATORS.split(bare)}
    return tuple(category for category, _ in _RULES if category in found) or ("other",)


def _category(command: str) -> str:
    """The category of one command: the first in priority order whose rule matches it."""
    return next((category for category, rule in _RULES if rule.search(command)), "other")
