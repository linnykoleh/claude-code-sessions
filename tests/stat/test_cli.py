from __future__ import annotations

import types

import pytest

from ccs.stat import __version__, board, cli, commands


def fake_command(name: str, run, order: int = 1) -> types.ModuleType:
    module = types.ModuleType(f"fake_{name}")
    module.NAME = name
    module.HELP = f"the {name} command"
    module.ORDER = order
    module.NEEDS_DATA = False
    module.add_arguments = lambda parser: None
    module.run = run
    return module


def test_version_flag_prints_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"ccs stat {__version__}"


def test_no_subcommand_runs_the_board(monkeypatch):
    calls = []
    monkeypatch.setattr(board, "run", lambda ctx, args: calls.append((args.anonymize, args.no_open)) or 0)
    monkeypatch.setattr(commands, "discover", lambda: [])
    assert cli.main(["--anonymize", "--no-open"]) == 0
    assert calls == [(True, True)]


def test_the_board_is_no_subcommand(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["board"])
    assert exit_info.value.code == 2
    assert "invalid choice: 'board'" in capsys.readouterr().err


def test_flag_before_subcommand_is_not_reset_by_subcommand_default(monkeypatch):
    seen = []
    sync = fake_command("sync", lambda ctx, args: seen.append((args.anonymize, args.tz)) or 0)
    monkeypatch.setattr(commands, "discover", lambda: [sync])
    assert cli.main(["--anonymize", "sync", "--tz", "UTC"]) == 0
    assert seen == [(True, "UTC")]


def test_errors_print_one_line_without_traceback(monkeypatch, capsys):
    def boom(ctx, args):
        raise RuntimeError("the archive is locked")

    monkeypatch.setattr(board, "run", boom)
    assert cli.main([]) == 1
    err = capsys.readouterr().err
    assert err == "ccs stat: the archive is locked\n"


def test_debug_env_shows_the_traceback(monkeypatch):
    def boom(ctx, args):
        raise RuntimeError("boom")

    monkeypatch.setattr(board, "run", boom)
    monkeypatch.setenv("CCSTAT_DEBUG", "1")
    with pytest.raises(RuntimeError):
        cli.main([])


def test_commands_are_sorted_by_order(monkeypatch):
    a = fake_command("zeta", lambda ctx, args: 0, order=1)
    b = fake_command("alpha", lambda ctx, args: 0, order=2)
    parser = cli.build_parser(sorted([b, a], key=lambda m: (m.ORDER, m.NAME)))
    help_text = parser.format_help()
    assert help_text.index("zeta") < help_text.index("alpha")
