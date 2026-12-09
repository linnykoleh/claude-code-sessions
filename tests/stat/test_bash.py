"""Sorting Bash commands into categories (spec §6.4): test, lint, build, git_commit, git_push or other. A command line
has the categories of all the commands it chains, stored joined by commas and read back as a set."""

from __future__ import annotations

import pytest

from ccs.stat.ingest.bash import CATEGORIES, bash_category, categories, classify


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
    assert bash_category(command) == category  # one command, one category: `make test` is no build


def test_a_chained_command_line_has_the_categories_of_all_its_commands():
    assert bash_category("git commit -m wip && git push") == "git_commit,git_push"
    assert bash_category("uv run pytest && git commit -m wip") == "test,git_commit"
    assert bash_category("git push; ruff check . && make test || git commit -m x") == "test,lint,git_commit,git_push"
    assert bash_category("cd /work/alpha && git commit -m wip") == "git_commit"  # other only when nothing else
    assert bash_category("git push && git push --tags") == "git_push"
    assert bash_category("cd /work/alpha && ls | wc -l") == "other"
    assert bash_category('git commit -m "then git push" && echo done') == "git_commit"


def test_a_stored_value_reads_back_as_a_set_for_membership_tests():
    stored = bash_category("uv run pytest && git commit -m wip && git push")

    assert categories(stored) == {"test", "git_commit", "git_push"}
    assert "git_push" in categories(stored)
    assert "git" not in categories("git_commit")  # whole categories, not parts of the text
    assert categories("other") == {"other"}
    assert categories(None) == categories("") == frozenset()  # no Bash command, no category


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


def test_git_options_take_a_value_only_where_git_expects_one():
    assert classify("git --git-dir=/work/alpha/.git --work-tree=/work/alpha commit -m wip") == "git_commit"
    assert classify("git --work-tree /work/alpha --namespace ns push") == "git_push"
    assert classify("git -C /work/alpha -c core.pager=cat --no-pager commit") == "git_commit"
    assert classify("git --no-pager log commit") == "other"  # log is the subcommand, not a value of --no-pager
    assert classify("git commit-tree HEAD^{tree}") == "other"
    assert classify("git commit-graph write") == "other"


def test_make_and_tsc_count_only_as_the_command_itself():
    for command in ("make", "make -j8 all", "sudo make install", "time make", "CC=clang CFLAGS=-O2 make",
                    "/usr/bin/make -C docs", "uv run make docs", "npx tsc --noEmit", "./node_modules/.bin/tsc -p .",
                    "NODE_ENV=production npx tsc", "cd /work/alpha && make"):
        assert classify(command) == "build", command
    for command in ("brew install make", "which make", "echo make sure", "man tsc", "ls src | grep tsc"):
        assert classify(command) == "other", command
