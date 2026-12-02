"""Sorting Bash commands into categories (spec §6.4): test, lint, build, git_commit, git_push or other. A command line
has the categories of all the commands it chains."""

from __future__ import annotations

import pytest

from ccstat.ingest.bash import CATEGORIES, categories, classify


@pytest.mark.parametrize(("command", "category"), [
    ("pytest -q", "test"),
    ("uv run --group dev pytest -p no:cacheprovider -q tests/test_x.py", "test"),
    ("cd /work/alpha && .venv/bin/pytest tests", "test"),
    ("npm test", "test"),
    ("pnpm run test", "test"),
    ("yarn test --watch", "test"),
    ("go test ./...", "test"),
    ("cargo test", "test"),
    ("mvn test", "test"),
    ("gradle test", "test"),
    ("mise run test", "test"),
    ("make test", "test"),
    ("npx jest src", "test"),
    ("npx vitest run", "test"),
    ("bundle exec rspec", "test"),
    ("vendor/bin/phpunit", "test"),
    ("python -m unittest discover", "test"),
    ("ruff check src", "lint"),
    ("npx eslint .", "lint"),
    ("flake8", "lint"),
    ("mypy src", "lint"),
    ("pyright", "lint"),
    ("golangci-lint run", "lint"),
    ("shellcheck install.sh", "lint"),
    ("npx prettier --check .", "lint"),
    ("black --check src", "lint"),
    ("mise run lint", "lint"),
    ("npm run build", "build"),
    ("cargo build --release", "build"),
    ("go build ./cmd/x", "build"),
    ("mvn package", "build"),
    ("mvn install -DskipTests", "build"),
    ("gradle build", "build"),
    ("uv build", "build"),
    ("npx tsc --noEmit", "build"),
    ("docker build -t app .", "build"),
    ("make", "build"),
    ("make -j8 all", "build"),
    ("git commit -m wip", "git_commit"),
    ("git -C /work/alpha commit --amend --no-edit", "git_commit"),
    ("git push origin develop", "git_push"),
    ("git -c core.pager=cat push", "git_push"),
    ("ls -la", "other"),
    ("git status", "other"),
    ("git log --oneline", "other"),
    ("cat pytest.ini ruff.toml jest.config.js", "other"),
    ("cmake ..", "other"),
    ("prettier --write .", "other"),
    ("", "other"),
])
def test_each_category_is_recognized(command, category):
    assert classify(command) == category
    assert categories(command) == (category,)  # one command, one category: `make test` is no build


def test_a_chained_command_line_has_the_categories_of_all_its_commands():
    assert categories("git commit -m wip && git push") == ("git_commit", "git_push")
    assert categories("uv run pytest && git commit -m wip") == ("test", "git_commit")
    assert categories("git push; ruff check . && make test || git commit -m x") == (
        "test", "lint", "git_commit", "git_push")
    assert categories("cd /work/alpha && git commit -m wip") == ("git_commit",)  # other only when nothing else
    assert categories("git push && git push --tags") == ("git_push",)
    assert categories("cd /work/alpha && ls | wc -l") == ("other",)
    assert categories('git commit -m "then git push" && echo done') == ("git_commit",)


def test_test_beats_lint_beats_build_beats_commit_beats_push():
    assert classify("ruff check . && pytest && git commit -m x && git push") == "test"
    assert classify("ruff format . | tee log; tsc") == "lint"
    assert classify("git push; make") == "build"
    assert classify("git push || git commit -m x") == "git_commit"
    assert {classify(c) for c in ("pytest", "ruff", "make", "git commit", "git push", "ls")} == set(CATEGORIES)


def test_quoted_text_and_here_documents_do_not_change_the_category():
    heredoc = ('git add -A && git commit -m "$(cat <<\'EOF\'\nfix: make pytest and ruff happy\n\n'
               "Don't run make; it is slow\nEOF\n)\"")
    assert classify(heredoc) == "git_commit"
    assert classify('git commit -m "run pytest; make build"') == "git_commit"
    assert classify("echo 'pytest' | grep -c x") == "other"
    assert classify("cat <<EOF > notes.txt\nrun pytest later\nEOF") == "other"


def test_each_line_of_a_script_is_its_own_command():
    assert classify("cd /work/alpha\nuv run pytest") == "test"
    assert classify("git status\ngit push") == "git_push"
    assert classify("git -C /work/alpha \\\n  commit -m wip") == "git_commit"  # one command continued
