"""The console `ccs stat prices` prints with: when it draws colour and how many colours, and its width."""

from __future__ import annotations

import io

import pytest
from rich.text import Text

from ccs.stat.render.console import make_console


class FakeTTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_no_color_output_has_no_escape_codes():
    for color, env in (("auto", {"NO_COLOR": "1"}), ("never", {})):
        out = FakeTTY()
        console = make_console(color=color, file=out, env={**env, "COLORTERM": "truecolor"})
        assert console.is_terminal
        console.print(Text("$12.40", style="bold #0a84ff"))
        assert "\x1b" not in out.getvalue(), color

    out = FakeTTY()  # the same terminal without NO_COLOR gets colour, so the check above means something
    make_console(file=out, env={"COLORTERM": "truecolor"}).print(Text("fix", style="#ff3b30"))
    assert "\x1b[" in out.getvalue()


def test_color_always_writes_colour_into_a_pipe_even_with_no_color_set():
    out = io.StringIO()
    console = make_console(color="always", file=out, env={"NO_COLOR": "1", "COLORTERM": "truecolor"})
    console.print(Text("good", style="#34c759"))
    assert "\x1b[" in out.getvalue()


def test_console_without_tty_uses_80_columns_or_columns_env():
    assert make_console(file=io.StringIO(), env={}).width == 80
    assert make_console(file=io.StringIO(), env={"COLUMNS": "100"}).width == 100
    assert make_console(file=io.StringIO(), env={"COLUMNS": "100"}, width=60).width == 60
    with pytest.raises(ValueError, match="sometimes"):
        make_console(color="sometimes")


def test_console_takes_colour_depth_from_colorterm_and_term():
    def depth(env: dict[str, str], color: str = "always") -> str | None:
        return make_console(color=color, file=FakeTTY(), env=env).color_system

    assert depth({"COLORTERM": "truecolor"}) == depth({"COLORTERM": "24bit", "TERM": "xterm-256color"}) == "truecolor"
    assert depth({"TERM": "xterm-256color"}) == depth({"TERM": "xterm-kitty"}) == "256"
    assert depth({"TERM": "xterm"}) == depth({}) == "standard"
    assert depth({"TERM": "dumb", "COLORTERM": "truecolor"}, color="auto") is None  # a dumb terminal has no colour
    assert depth({"TERM": "dumb"}) == "standard"  # unless --color always asks for it


def test_force_color_makes_any_output_a_terminal_unless_it_is_empty():
    out = io.StringIO()
    forced = make_console(file=out, env={"FORCE_COLOR": "1", "COLORTERM": "truecolor"})
    assert forced.is_terminal and forced.color_system == "truecolor"
    forced.print(Text("good", style="#34c759"))
    assert "\x1b[" in out.getvalue()
    assert make_console(file=io.StringIO(), env={"FORCE_COLOR": "1", "NO_COLOR": "1"}).color_system is None
    assert not make_console(file=io.StringIO(), env={"FORCE_COLOR": ""}).is_terminal  # empty is not set
    assert make_console(file=FakeTTY(), env={"FORCE_COLOR": ""}).is_terminal  # so the file decides


def test_console_reads_the_env_it_is_given_and_not_os_environ(monkeypatch):
    for name, value in {"COLORTERM": "truecolor", "TERM": "xterm-256color", "FORCE_COLOR": "1", "NO_COLOR": "1",
                        "COLUMNS": "33"}.items():
        monkeypatch.setenv(name, value)
    pipe = make_console(file=io.StringIO(), env={})
    assert (pipe.is_terminal, pipe.width, pipe.color_system) == (False, 80, None)
    tty = make_console(file=FakeTTY(), env={})
    assert (tty.is_terminal, tty.color_system, tty.no_color) == (True, "standard", False)
