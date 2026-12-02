"""Sorts a Bash command into a category (spec §6.4): test, lint, build, git_commit, git_push or other. ccstat keeps
the category, never the command.

Quoted strings and here-documents are dropped first, so a commit message that mentions pytest is still a commit.
What is left is split into commands at &&, ||, |, ; and line ends (a line ending in a backslash goes on), and the
first category in priority order (test > lint > build > git_commit > git_push) that matches any of them wins."""

from __future__ import annotations

import re

CATEGORIES = ("test", "lint", "build", "git_commit", "git_push", "other")


def _names(names: str) -> str:
    """Tools called by name as whole words: `.venv/bin/pytest` is pytest, `pytest.ini` and `my-ruff` are not."""
    return rf"(?<![\w.-])(?:{names})(?![\w.-])"


_GIT = r"\bgit(?:\s+-\S+(?:\s+[^-\s]\S*)?)*\s+"  # git and its own options, such as -C <dir> or -c <key=value>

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
        _names("tsc|make"),
    )))),
    ("git_commit", re.compile(_GIT + r"commit\b")),
    ("git_push", re.compile(_GIT + r"push\b")),
)

# A here-document from `<<EOF` (or <<'EOF', <<-EOF) to its closing line; the rest of the opening line is kept.
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2\b", re.DOTALL | re.MULTILINE)
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
_SEPARATORS = re.compile(r"[\n;&|]+")


def classify(command: str) -> str:
    """The category of a Bash command."""
    bare = _QUOTED.sub(" ", _HEREDOC.sub(r" \3", command)).replace("\\\n", " ")
    commands = _SEPARATORS.split(bare)
    for category, rule in _RULES:
        if any(rule.search(part) for part in commands):
            return category
    return "other"
