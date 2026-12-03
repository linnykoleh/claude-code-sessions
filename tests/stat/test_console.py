"""The console: when it draws colour and how many colours, its width, and the question it asks the terminal about its
background (OSC 11) for --theme auto. The terminal that answers is a pseudo-terminal the test plays, never the one
pytest runs in."""

from __future__ import annotations

import io
import os
import pty
import re
import select
import subprocess
import sys
import termios
import threading
import time
from datetime import date, timedelta

import pytest
from demo.stat.make_demo import make_demo
from rich.text import Text

from ccs.stat.render import console as console_module
from ccs.stat.render.console import ask_background, make_console
from ccs.stat.render.fmt import fmt_int
from ccs.stat.render.theme import get_theme, parse_osc11
from ccs.stat.render.widgets import Badge, Bar, CalendarHeatmap, ColumnChart, PunchCard, SegmentedBar, Sparkline, Tile

THEME = get_theme("dark")
GRAY = "#9c9c9c"
BLUE = "#338ced"
QUERY = b"\x1b]11;?\x07\x1b[c"  # OSC 11 (the background colour?), then DA1 (what are you?)
WHITE = b"\x1b]11;rgb:ffff/ffff/ffff\x07"
DA1 = b"\x1b[?62;22c"
SGR = re.compile(r"\x1b\[[0-9;]*m")
HEAT = "░▒▓█"  # the heat levels 1 to 4 at 16 colours


class FakeTTY(io.StringIO):
    def isatty(self) -> bool:
        return True


class Terminal:
    """A pseudo-terminal whose other end the test plays: it reads all that ccs stat writes and, once the whole query
    has come, writes `answer` (None: never answers). `path` is the terminal's device, for ask_background to open."""

    def __init__(self, answer: bytes | None) -> None:
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.answer = answer
        self.received = b""
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._play, daemon=True)
        self.thread.start()

    def _play(self) -> None:
        answered = False
        while not self.stop.is_set():
            if select.select([self.master], [], [], 0.01)[0]:
                self.received += os.read(self.master, 1024)
            if not answered and self.received.endswith(QUERY) and self.answer is not None:
                os.write(self.master, self.answer)
                answered = True

    def modes(self) -> int:
        """The terminal's echo and line editing, which ask_background turns off while it waits."""
        return termios.tcgetattr(self.slave)[3] & (termios.ECHO | termios.ICANON)

    def close(self) -> None:
        """Stops playing, after a last look at what was written; closing again does nothing."""
        if not self.stop.is_set():
            time.sleep(0.05)
            self.stop.set()
            self.thread.join(timeout=5)
            os.close(self.master)
            os.close(self.slave)


@pytest.fixture
def terminal():
    made: list[Terminal] = []

    def make(answer: bytes | None) -> Terminal:
        made.append(Terminal(answer))
        return made[-1]

    yield make
    for t in made:
        t.close()


# The question about the background


def test_ask_background_reads_the_reply_and_puts_the_terminal_back(terminal):
    t = terminal(WHITE + DA1)
    before = t.modes()
    reply = ask_background({"TERM": "xterm-256color"}, file=FakeTTY(), tty=t.path, timeout=5)
    assert t.received == QUERY
    assert reply == (WHITE + DA1).decode()
    assert parse_osc11(reply) == "light"
    assert t.modes() == before == termios.ECHO | termios.ICANON


def test_whether_there_is_colour_is_the_consoles_to_say(terminal):
    """NO_COLOR alone does not stop the question: --color always wins over it, and theme_for asks only when the
    console draws colour, which it does not under NO_COLOR with --color auto."""
    t = terminal(WHITE + DA1)
    reply = ask_background({"TERM": "xterm", "NO_COLOR": "1"}, file=FakeTTY(), tty=t.path, timeout=5)
    assert t.received == QUERY and parse_osc11(reply) == "light"


def test_a_terminal_without_osc11_ends_the_wait_with_its_da1_reply(terminal):
    t = terminal(DA1)
    started = time.monotonic()
    reply = ask_background({"TERM": "xterm"}, file=FakeTTY(), tty=t.path, timeout=5)
    assert time.monotonic() - started < 2  # the DA1 reply came: no colour will, so no waiting for the timeout
    assert reply == DA1.decode()
    assert parse_osc11(reply) is None


def test_a_silent_terminal_is_given_up_after_100_ms(terminal):
    t = terminal(None)
    started = time.monotonic()
    assert ask_background({"TERM": "xterm"}, file=FakeTTY(), tty=t.path) is None
    assert 0.09 <= time.monotonic() - started < 1
    assert t.modes() == termios.ECHO | termios.ICANON


def test_ask_background_asks_only_a_terminal_that_shows_colour_from_the_foreground(terminal, monkeypatch):
    t = terminal(WHITE + DA1)
    for env, file in (({"TERM": "xterm"}, io.StringIO()),  # the output is a pipe or a file
                      ({"TERM": "dumb"}, FakeTTY()), ({"TERM": "unknown"}, FakeTTY()),
                      # over SSH the reply may come after the wait and land on the shell's prompt
                      ({"TERM": "xterm", "SSH_TTY": "/dev/ttys004"}, FakeTTY()),
                      ({"TERM": "xterm", "SSH_CONNECTION": "192.0.2.7 51234 192.0.2.1 22"}, FakeTTY())):
        assert ask_background(env, file=file, tty=t.path, timeout=5) is None, env
    monkeypatch.setattr(console_module.os, "tcgetpgrp", lambda fd: os.getpgrp() + 1)  # a background job
    assert ask_background({"TERM": "xterm"}, file=FakeTTY(), tty=t.path, timeout=5) is None
    assert ask_background({"TERM": "xterm"}, file=FakeTTY(), tty="/nonexistent/tty", timeout=5) is None
    t.close()
    assert t.received == b""  # not a byte was written to the terminal


# Colour and width


def test_no_color_output_has_no_escape_codes():
    day = date(2026, 11, 2)
    widgets = [
        Sparkline([1, None, 3], style=GRAY, last_style=BLUE),
        Bar(3, 8, 4, style=BLUE),
        ColumnChart([(day, 1.0), (day + timedelta(days=1), 9.0)], theme=THEME, value_fmt=str),
        CalendarHeatmap({day: 3.0}, start=day, end=day + timedelta(days=6), theme=THEME, legend_fmt=fmt_int,
                        label="prompts"),
        PunchCard({(0, 9): 2.0}, theme=THEME),
        SegmentedBar([("a", 1.0, BLUE), ("b", 2.0, GRAY)], 20),
        Badge("fix"),
        Tile("Cost", [Text("$12.40", style="bold")]),
    ]
    for color, env in (("auto", {"NO_COLOR": "1"}), ("never", {})):
        out = FakeTTY()
        console = make_console(color=color, file=out, env={**env, "COLORTERM": "truecolor"})
        assert console.is_terminal
        for widget in widgets:
            console.print(widget)
        assert "\x1b" not in out.getvalue(), color

    out = FakeTTY()  # the same terminal without NO_COLOR gets colour, so the check above means something
    make_console(file=out, env={"COLORTERM": "truecolor"}).print(Badge("fix"))
    assert "\x1b[" in out.getvalue()


def test_color_always_writes_colour_into_a_pipe_even_with_no_color_set():
    out = io.StringIO()
    make_console(color="always", file=out, env={"NO_COLOR": "1", "COLORTERM": "truecolor"}).print(Badge("good"))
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
    forced.print(Badge("good"))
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


# 16 colours


def test_a_screen_at_sixteen_colours_draws_its_heat_by_density(tmp_path, golden):
    make_demo(tmp_path / "claude", today=date(2026, 12, 2))  # the folder conftest points CLAUDE_CONFIG_DIR at
    env = {name: value for name, value in os.environ.items() if name != "COLORTERM"}
    env.update({"CCSTAT_NOW": "2026-12-02T12:00:00+00:00", "TERM": "xterm"})  # 16 colours

    def ccstat(color: str) -> str:
        """`ccs stat time` in a process of its own: rich keeps the escape codes of a style once it has printed it,
        whatever the colours of the console, so printing here in 16 colours would change later tests' output."""
        flags = ["time", "--tz", "UTC", "--width", "80", "--theme", "dark", "--color", color]
        result = subprocess.run([sys.executable, "-m", "ccs", "stat", *flags], env=env, capture_output=True, text=True,
                                check=False)
        assert (result.returncode, result.stderr) == (0, "")
        return result.stdout

    drawn = ccstat("always")
    assert "\x1b[" in drawn and "\x1b[38;" not in drawn  # colour, and none but the 16: no 256-colour or 24-bit codes
    text = SGR.sub("", drawn)
    golden("time_16_80", text)
    assert max(len(line) for line in text.splitlines()) <= 80

    # The text is the plain screen's, heat cells and all: without colour the levels are drawn by density too, in
    # the calendar, in the punch card and in the legend.
    rows = [row.rstrip() for row in text.splitlines()]
    assert rows == [row.rstrip() for row in ccstat("never").splitlines()]
    assert set(HEAT) <= set(text) and "■" not in text
    legends = [row for row in rows if "blank = no data" in row]
    assert len(legends) == 1 and all(f"{glyph} " in legends[0] for glyph in "·" + HEAT)
