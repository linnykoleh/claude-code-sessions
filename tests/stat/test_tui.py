"""The window of `ccs stat`: the screens of the commands in one window, with Textual, which `ccs stat` opens without a
command in a terminal. Each tab shows what its command prints at the width of the window, and is drawn again when the
window changes; Enter on a project opens what `ccs stat project` prints, its sessions open nothing, Esc goes back and q
quits. In a pipe, with --json or --csv, or with a command named, `ccs stat` prints instead, and the command line loads
neither Textual nor rich until the window opens. The app runs headless under Textual's Pilot."""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import subprocess
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import pytest
from demo.stat.make_demo import make_demo
from rich.color import Color
from rich.console import Console
from textual.pilot import Pilot
from textual.widgets import TabbedContent

from ccs.stat.cli import build_parser, main
from ccs.stat.commands import _common, discover
from ccs.stat.commands._common import theme_for
from ccs.stat.context import AppContext
from ccs.stat.render.console import make_console
from ccs.stat.render.theme import DARK
from ccs.stat.tui import app as window
from ccs.stat.tui.app import CcstatApp, DetailScreen, Pages, PageView, TabsScreen

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
TABS = ["overview", "habits", "projects", "models", "time", "code", "tools", "context", "limits"]
WIDTH = 98  # what a page of a 100-column window has: its scrollbar keeps 2
PROJECTS = str(TABS.index("projects") + 1)  # the key of the projects tab


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


@pytest.fixture
def demo(tmp_path):
    """The demo's Claude Code folder through Dec 2, 2026, made where conftest points CLAUDE_CONFIG_DIR."""
    make_demo(tmp_path / "claude", today=NOW.date())


@pytest.fixture
def tui(monkeypatch):
    """tui(*flags) → the window that `ccs stat --tz UTC <flags>` opens at noon UTC on Dec 2, 2026, on the archive of
    conftest's Claude Code folder, without the animations the Pilot would wait for; the archive is closed after the
    test."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())
    stores = []

    def make(*flags: str) -> CcstatApp:
        args = build_parser(discover()).parse_args(["--tz", "UTC", *flags])
        ctx = AppContext.from_args(args)
        stores.append(ctx.open_store())
        app = CcstatApp(Pages(ctx, args, stores[-1], theme_for(ctx, args)))
        app.animation_level = "none"
        return app

    yield make
    for store in stores:
        store.close()


@pytest.fixture
def ccstat(monkeypatch, capsys):
    """ccs stat(width, *args) → what `ccs stat <args> --tz UTC` prints into a pipe of `width` columns at noon UTC on
    Dec 2, 2026."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def go(width: int, *args: str) -> str:
        code = main([*args, "--tz", "UTC", "--color", "never", "--width", str(width)])
        out, err = capsys.readouterr()
        assert (code, err) == (0, ""), args
        return out

    return go


def drive(app: CcstatApp, scenario: Callable[[Pilot], Awaitable[None]], size: tuple[int, int] = (100, 40)) -> None:
    """Runs the app headless in a window of `size` (columns, rows) and `scenario` on it."""

    async def run() -> None:
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await scenario(pilot)

    asyncio.run(run())


async def keys(pilot: Pilot, *names: str) -> None:
    """Presses the keys one by one, letting the app settle after each, as a person would."""
    for name in names:
        await pilot.press(name)
        await pilot.pause()


def page(app: CcstatApp) -> PageView:
    """The page the keys go to: the active tab's, or the detail's on top of the tabs."""
    focused = app.focused
    assert isinstance(focused, PageView), focused
    return focused


def text(view: PageView) -> str:
    """The page as a pipe as wide as the page prints it."""
    console = make_console(color="never", width=view.drawn_width, record=True, file=io.StringIO(), env={})
    console.print(view.drawn)
    return console.export_text()


def cursor_lines(view: PageView) -> list[int]:
    """The lines of the page drawn on the dark theme's accent: the cursor's row, a band of Apple's system blue."""
    console = Console(width=view.drawn_width, color_system="truecolor", file=io.StringIO())
    lines = console.render_lines(view.drawn, console.options, pad=False)
    band = Color.parse(DARK.accent)
    return [y for y, line in enumerate(lines) if any(part.style is not None and part.style.bgcolor == band
                                                     for part in line)]


def cursor_colours(view: PageView) -> set[str]:
    """The colours of the text on the cursor's row: white alone, as ccs's list draws the row under its cursor."""
    console = Console(width=view.drawn_width, color_system="truecolor", file=io.StringIO())
    lines = console.render_lines(view.drawn, console.options, pad=False)
    band = Color.parse(DARK.accent)
    return {part.style.color.name for line in lines for part in line
            if part.text.strip() and part.style is not None and part.style.bgcolor == band and part.style.color}


def offered(app: CcstatApp) -> list[str]:
    """The keys the footer shows, as it shows them, with what they do."""
    return sorted(f"{app.get_key_display(active.binding)} {active.binding.description}"
                  for active in app.screen.active_bindings.values() if active.binding.show)


def tabs_as_shown(app: CcstatApp) -> dict[str, tuple[int, str]]:
    """Each tab, chosen by its number, as (the width it is drawn at, what it shows)."""
    seen = {}

    async def scenario(pilot: Pilot) -> None:
        for number, name in enumerate(TABS, 1):
            await keys(pilot, str(number))
            assert app.screen.query_one(TabbedContent).active == name
            seen[name] = (page(app).drawn_width, text(page(app)))

    drive(app, scenario)
    return seen


def shown_on_tab(app: CcstatApp, name: str) -> str:
    """What the tab of that name shows, chosen by its number."""
    seen = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, str(TABS.index(name) + 1))
        seen.append(text(page(app)))

    drive(app, scenario)
    return seen[0]


# The tabs


@pytest.mark.parametrize("flags", [[], ["--period", "7d", "--anonymize", "--compact"]])
def test_each_tab_shows_what_its_command_prints_at_the_width_of_the_window(demo, tui, ccstat, flags):
    seen = tabs_as_shown(tui(*flags))

    assert list(seen) == TABS
    for name, (width, shown) in seen.items():
        assert width == WIDTH, name
        assert shown == ccstat(width, name, *flags), name


def test_without_data_each_tab_says_so_as_its_command_does(tui, ccstat):
    seen = tabs_as_shown(tui())

    for name, (width, shown) in seen.items():
        assert shown == ccstat(width, name), name
    assert seen["projects"][1].splitlines()[1:] == ["No projects with activity in this period.", "Try --period all."]


def test_the_models_tab_is_titled_by_the_rule_that_titles_ccstat_models(demo, tui, ccstat, monkeypatch):
    """One rule titles both, so a change to it shows in the tab as in the command."""
    monkeypatch.setattr(_common, "models_title", lambda ds: f"The models · {ds.period.label}")
    monkeypatch.setattr("ccs.stat.tui.app.models_title", _common.models_title)

    title = shown_on_tab(tui(), "models").splitlines()[0]

    assert title == ccstat(WIDTH, "models").splitlines()[0]
    assert title == "The models · last 30 days (Nov 3 – Dec 2)"


def test_there_is_no_tab_of_sessions_ccs_shows_them():
    assert "sessions" not in window.TABS and not hasattr(Pages, "sessions") and not hasattr(Pages, "session")


def test_the_overview_tab_names_the_filters_as_ccstat_does_and_hides_the_project_with_anonymize(demo, tui, ccstat):
    flags = ["--project", "mobile-app", "--model", "sonnet", "--anonymize"]

    shown = shown_on_tab(tui(*flags), "overview")

    assert shown == ccstat(WIDTH, "overview", *flags)
    assert "selected projects · model sonnet" in shown and "mobile" not in shown


def test_a_page_is_drawn_again_at_the_new_width_when_the_window_changes(demo, tui, ccstat):
    app = tui()
    seen = []

    async def scenario(pilot: Pilot) -> None:
        seen.append((page(app).drawn_width, text(page(app))))
        await pilot.resize_terminal(72, 30)
        await pilot.pause()
        seen.append((page(app).drawn_width, text(page(app))))

    drive(app, scenario, size=(120, 40))
    (wide, before), (narrow, after) = seen
    assert (wide, narrow) == (118, 70)
    assert before == ccstat(118, "overview") and after == ccstat(70, "overview")


def test_left_and_right_go_through_the_tabs_q_does_nothing_and_esc_quits(tui):
    app = tui()

    async def scenario(pilot: Pilot) -> None:
        tabs = app.screen.query_one(TabbedContent)
        assert offered(app) == ["esc Quit", "left/right Tabs"]  # Enter only where a row opens something
        await keys(pilot, "right")
        assert tabs.active == "habits" and page(app) is tabs.active_pane.query_one(PageView)
        await keys(pilot, "left", "left")
        assert tabs.active == "limits"
        await keys(pilot, "q")
        assert isinstance(app.screen, TabsScreen) and app.is_running  # q is no key of the window
        await pilot.press("escape")

    drive(app, scenario)
    assert app.return_code == 0


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_window_keeps_the_terminals_colours_with_the_accent_of_the_screens(tui, theme):
    app = tui("--theme", theme)
    seen = []

    async def scenario(pilot: Pilot) -> None:
        seen.append(app.theme)

    drive(app, scenario)
    assert seen == [f"ccs-stat-{theme}"] and app.pages.theme.name == theme
    assert app.ansi_color and app.current_theme.background == "ansi_default"  # the terminal's own background


def broken(pages: Pages) -> None:
    raise ValueError("the code view broke")


def test_a_page_that_cannot_be_built_shows_why_in_its_place(tui, monkeypatch):
    monkeypatch.setattr(Pages, "code", broken)
    seen = tabs_as_shown(tui())

    assert seen["code"][1] == "ccs stat: the code view broke\n"
    assert seen["tools"][1].startswith("Tools · ")  # the other tabs go on


def test_with_ccstat_debug_the_error_of_a_page_goes_through(tui, monkeypatch):
    monkeypatch.setattr(Pages, "code", broken)
    monkeypatch.setenv("CCSTAT_DEBUG", "1")
    app = tui()

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, str(TABS.index("code") + 1))

    with pytest.raises(ValueError, match="the code view broke"):
        drive(app, scenario)
    assert app.return_code == 1


# Opening a project


def test_enter_on_a_project_opens_it_its_sessions_open_nothing_and_esc_goes_back(demo, tui, ccstat):
    app = tui()
    shown = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, PROJECTS)
        assert offered(app) == ["enter Open", "esc Quit", "left/right Tabs"]
        await keys(pilot, "down", "enter")  # the second costliest project
        assert isinstance(app.screen, DetailScreen)
        assert offered(app) == ["esc Back"]  # its sessions open nothing: ccs shows them
        shown.append(text(page(app)))
        await keys(pilot, "enter")
        assert isinstance(app.screen, DetailScreen) and text(page(app)) == shown[0]
        await keys(pilot, "escape")
        assert isinstance(app.screen, TabsScreen)
        assert app.screen.query_one(TabbedContent).active == "projects" and page(app).cursor == 1

    drive(app, scenario)
    (project,) = shown
    assert project.startswith("Project · mobile-app · ")
    assert project == ccstat(WIDTH, "project", "mobile-app")


def test_with_anonymize_a_project_opens_under_a_hidden_name(demo, tui, ccstat):
    app = tui("--anonymize")
    shown = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, PROJECTS, "enter")
        shown.append(text(page(app)))

    drive(app, scenario)
    assert shown[0].startswith("Project · project-a · ") and "payments" not in shown[0]
    assert shown == [ccstat(WIDTH, "project", "/Users/demo/code/payments-api", "--anonymize")]


def test_the_cursor_row_is_highlighted_kept_in_view_and_stops_at_the_ends(demo, tui):
    app = tui()
    seen = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, PROJECTS, "up")
        view = page(app)
        seen.append((view.cursor, cursor_lines(view)))
        for _ in range(25):
            await pilot.press("down")
        await pilot.pause()
        seen.append((view.cursor, cursor_lines(view)))
        top, height = view.scroll_y, view.scrollable_content_region.height
        assert top > 0 and top <= 3 + view.cursor < top + height  # scrolled, and the row is on the screen
        assert cursor_colours(view) == {"#ffffff"}  # its +lines, −lines and bars lose their own colours there

    drive(app, scenario, size=(100, 8))  # a page of 5 lines, for 6 projects under a title, a header and its rule
    assert seen == [(0, [3]), (5, [3 + 5])]  # a row is the 4th line on: under the title, the header and its rule


def test_enter_on_the_row_without_a_project_folder_opens_nothing(fake_claude, tui, monkeypatch):
    """A session whose records name no working directory is '(no project)', which has no folder to open."""
    lost = fake_claude.session("/work/lost", "lost")
    lost.prompt(at(12, 1, 9))
    lost.assistant(at(12, 1, 9, 1), output=1_000)
    records = [json.loads(line) for line in lost.path.read_text().splitlines()]
    lost.path.write_text("".join(json.dumps({k: v for k, v in r.items() if k != "cwd"}) + "\n" for r in records))
    app = tui()
    bells = []
    monkeypatch.setattr(app, "bell", lambda: bells.append(True))

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, PROJECTS)
        assert "(no project)" in text(page(app))
        await keys(pilot, "enter")
        assert isinstance(app.screen, TabsScreen)

    drive(app, scenario, size=(120, 40))  # wide enough for the label not to be cut
    assert bells == [True]


# The command line


def test_the_command_line_loads_neither_textual_nor_rich_until_the_window_opens():
    code = ("import sys, ccs.stat.cli, ccs.stat.tui; from ccs.stat.commands import discover; "
            "assert 'tui' not in [m.NAME for m in discover()]; "
            "sys.exit(1 if any(m.split('.')[0] in ('textual', 'rich') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def in_a_terminal(monkeypatch) -> list[Pages]:
    """Makes stdin and stdout a terminal, and a window that opens record its pages instead of running; called in the
    test itself, as pytest sets sys.stdout again once the fixtures are set up."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(sys, "stdout", Terminal())
    opened: list[Pages] = []

    def run(app: CcstatApp) -> None:
        assert app.pages.dataset.msgs  # the demo, synced, and the archive open while the app runs
        opened.append(app.pages)

    monkeypatch.setattr(CcstatApp, "run", run)
    return opened


def test_in_a_terminal_ccs_stat_opens_the_window_on_the_synced_archive_and_closes_it_after(demo, monkeypatch):
    opened = in_a_terminal(monkeypatch)

    assert main(["--period", "7d", "--theme", "light", "--tz", "UTC"]) == 0

    (pages,) = opened
    assert pages.dataset.period.label == "last 7 days (Nov 26 – Dec 2)" and pages.theme.name == "light"
    with pytest.raises(sqlite3.ProgrammingError):
        pages.store.conn.execute("SELECT 1")
    assert sys.stdout.getvalue() == ""  # the window drew it all


def test_in_a_terminal_json_prints_the_overview_and_a_named_command_prints_its_screen(demo, monkeypatch):
    opened = in_a_terminal(monkeypatch)

    assert main(["--json", "--tz", "UTC"]) == 0
    assert json.loads(sys.stdout.getvalue())["title"].startswith("ccs stat · last 30 days (Nov 3 – Dec 2)")
    sys.stdout.seek(0)
    sys.stdout.truncate()

    assert main(["overview", "--tz", "UTC", "--width", "80", "--color", "never"]) == 0
    assert sys.stdout.getvalue().startswith("ccs stat · last 30 days (Nov 3 – Dec 2) · all projects")
    assert opened == []  # no window


def test_in_a_terminal_csv_says_the_overview_has_none_as_without_a_window(monkeypatch, capsys):
    opened = in_a_terminal(monkeypatch)

    assert main(["--csv"]) == 1
    assert capsys.readouterr().err.startswith("ccs stat: the overview has no table to print as CSV")
    assert opened == []


def test_in_a_pipe_ccs_stat_prints_the_overview(demo, monkeypatch, capsys):
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())
    monkeypatch.setattr(sys, "stdin", io.StringIO())  # pipes, even under pytest -s in a terminal
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(CcstatApp, "run", lambda app: pytest.fail("the window opened in a pipe"))

    assert main(["--tz", "UTC", "--width", "80", "--color", "never"]) == 0
    assert sys.stdout.getvalue().startswith("ccs stat · last 30 days (Nov 3 – Dec 2) · all projects")
