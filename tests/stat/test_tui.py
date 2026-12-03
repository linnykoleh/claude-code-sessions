"""`ccs stat tui`: the screens of the commands in one window, with Textual. Each tab shows what its command prints at
the width of the window, and is drawn again when the window changes; Enter on a project or a session opens what
`ccs stat project` or `ccs stat session` prints, Esc goes back and q quits. Without Textual the command says how to
install the tui extra and exits 1, and the command module loads neither Textual nor rich until it runs. The app runs
headless under Textual's Pilot."""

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
from ccs.stat.tui.app import CcstatApp, DetailScreen, Pages, PageView, TabsScreen

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
TABS = ["overview", "projects", "sessions", "time", "code", "tools", "context", "habits", "limits"]
WIDTH = 98  # what a page of a 100-column window has: its scrollbar keeps 2
INSTALL = ("uv tool install --force 'claude-code-sessions-cli[tui] @ "
           "https://github.com/linnykoleh/claude-code-sessions/archive/refs/heads/main.tar.gz'")


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


@pytest.fixture
def demo(tmp_path):
    """The demo's Claude Code folder through Dec 2, 2026, made where conftest points CLAUDE_CONFIG_DIR."""
    make_demo(tmp_path / "claude", today=NOW.date())


@pytest.fixture
def tui(monkeypatch):
    """tui(*flags) → the app that `ccs stat tui --tz UTC <flags>` runs at noon UTC on Dec 2, 2026, on the archive of
    conftest's Claude Code folder, without the animations the Pilot would wait for; the archive is closed after the
    test."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())
    stores = []

    def make(*flags: str) -> CcstatApp:
        args = build_parser(discover()).parse_args(["tui", "--tz", "UTC", *flags])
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
    """The lines of the page drawn on the colour of the dark theme's grid: the cursor's row."""
    console = Console(width=view.drawn_width, color_system="truecolor", file=io.StringIO())
    lines = console.render_lines(view.drawn, console.options, pad=False)
    grid = Color.parse(DARK.grid)
    return [y for y, line in enumerate(lines) if any(part.style is not None and part.style.bgcolor == grid
                                                     for part in line)]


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


def test_the_sessions_tab_is_titled_by_the_rule_that_titles_ccstat_sessions(demo, tui, ccstat, monkeypatch):
    """One rule titles both, so a change to it shows in the tab as in the command."""
    monkeypatch.setitem(_common.SORT_NAMES, "cost", "spend")

    title = shown_on_tab(tui(), "sessions").splitlines()[0]

    assert title == ccstat(WIDTH, "sessions").splitlines()[0]
    assert title == "Sessions · last 30 days (Nov 3 – Dec 2) · top 20 by spend"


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


def test_left_and_right_go_through_the_tabs_esc_stays_and_q_quits(tui):
    app = tui()

    async def scenario(pilot: Pilot) -> None:
        tabs = app.screen.query_one(TabbedContent)
        assert offered(app) == ["left/right Tabs", "q Quit"]  # Enter only where a row opens something
        await keys(pilot, "right")
        assert tabs.active == "projects" and page(app) is tabs.active_pane.query_one(PageView)
        await keys(pilot, "left", "left")
        assert tabs.active == "limits"
        await keys(pilot, "escape")
        assert isinstance(app.screen, TabsScreen)
        await pilot.press("q")

    drive(app, scenario)
    assert app.return_code == 0


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_theme_of_the_screens_picks_textuals_theme_of_the_same_background(tui, theme):
    app = tui("--theme", theme)
    seen = []

    async def scenario(pilot: Pilot) -> None:
        seen.append(app.theme)

    drive(app, scenario)
    assert seen == [f"textual-{theme}"] and app.pages.theme.name == theme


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
        await keys(pilot, "5")

    with pytest.raises(ValueError, match="the code view broke"):
        drive(app, scenario)
    assert app.return_code == 1


# Opening a project or a session


def test_enter_on_a_project_opens_it_enter_on_its_session_opens_that_and_esc_goes_back(demo, tui, ccstat):
    app = tui()
    shown = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, "2")
        assert offered(app) == ["enter Open", "left/right Tabs", "q Quit"]
        await keys(pilot, "down", "enter")  # the second costliest project
        assert isinstance(app.screen, DetailScreen)
        assert offered(app) == ["enter Open", "esc Back", "q Quit"]
        shown.append(text(page(app)))
        await keys(pilot, "down", "enter")  # its second costliest session
        assert offered(app) == ["esc Back", "q Quit"]
        shown.append(text(page(app)))
        await keys(pilot, "escape")
        assert page(app).cursor == 1
        shown.append(text(page(app)))
        await keys(pilot, "escape")
        assert isinstance(app.screen, TabsScreen)
        assert app.screen.query_one(TabbedContent).active == "projects" and page(app).cursor == 1

    drive(app, scenario)
    project, session, back = shown
    assert project.startswith("Project · mobile-app · ")
    assert project == ccstat(WIDTH, "project", "mobile-app") == back
    second = json.loads(ccstat(WIDTH, "project", "mobile-app", "--json"))["sessions"][1]["session_id"]
    assert session == ccstat(WIDTH, "session", second)


def test_enter_on_a_session_opens_it_as_ccstat_session_does(demo, tui, ccstat):
    app = tui("--period", "7d")
    shown = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, "3", "down", "down", "enter")
        assert isinstance(app.screen, DetailScreen)
        shown.append(text(page(app)))
        await keys(pilot, "escape")
        assert app.screen.query_one(TabbedContent).active == "sessions" and page(app).cursor == 2

    drive(app, scenario)
    third = json.loads(ccstat(WIDTH, "sessions", "--period", "7d", "--json"))["sessions"][2]["session_id"]
    assert shown == [ccstat(WIDTH, "session", third, "--period", "7d")]


def test_with_anonymize_a_project_opens_under_a_hidden_name(demo, tui, ccstat):
    app = tui("--anonymize")
    shown = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, "2", "enter")
        shown.append(text(page(app)))

    drive(app, scenario)
    assert shown[0].startswith("Project · project-a · ") and "payments" not in shown[0]
    assert shown == [ccstat(WIDTH, "project", "/Users/demo/code/payments-api", "--anonymize")]


def test_the_cursor_row_is_highlighted_kept_in_view_and_stops_at_the_ends(demo, tui):
    app = tui()
    seen = []

    async def scenario(pilot: Pilot) -> None:
        await keys(pilot, "3", "up")
        view = page(app)
        seen.append((view.cursor, cursor_lines(view)))
        for _ in range(25):
            await pilot.press("down")
        await pilot.pause()
        seen.append((view.cursor, cursor_lines(view)))
        top, height = view.scroll_y, view.scrollable_content_region.height
        assert top <= 3 + view.cursor < top + height  # the row is on the screen

    drive(app, scenario, size=(100, 15))
    assert seen == [(0, [3]), (19, [3 + 19])]  # a row is the 4th line on: under the title, the header and its rule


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
        await keys(pilot, "2")
        assert "(no project)" in text(page(app))
        await keys(pilot, "enter")
        assert isinstance(app.screen, TabsScreen)

    drive(app, scenario, size=(120, 40))  # wide enough for the label not to be cut
    assert bells == [True]


# The command


def test_without_textual_the_command_says_how_to_install_the_tui_extra_and_exits_1(tmp_path):
    code = "import sys; sys.modules['textual'] = None; from ccs.stat.cli import main; raise SystemExit(main(['tui']))"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == (f"ccs stat: the TUI needs Textual, which comes with the tui extra; install with: "
                             f"{INSTALL}\n")
    assert not (tmp_path / "data").exists()  # said before the archive is opened


def test_the_commands_load_neither_textual_nor_rich_until_the_tui_runs():
    code = ("import sys; from ccs.stat.commands import discover; assert 'tui' in [m.NAME for m in discover()]; "
            "sys.exit(1 if any(m.split('.')[0] in ('textual', 'rich') for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("flag", ["--json", "--csv"])
def test_json_and_csv_are_for_the_other_commands(capsys, flag):
    assert main(["tui", flag]) == 1
    assert capsys.readouterr() == ("", "ccs stat: the TUI has no --json or --csv: the other commands print them\n")


def test_outside_a_terminal_the_command_says_so_before_reading_anything(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, "stdin", io.StringIO())  # pipes, even under pytest -s in a terminal
    monkeypatch.setattr(sys, "stdout", io.StringIO())

    assert main(["tui"]) == 1
    assert capsys.readouterr().err == "ccs stat: the TUI needs a terminal; in a pipe, use the other commands\n"
    assert sys.stdout.getvalue() == "" and not (tmp_path / "data").exists()


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_the_command_runs_the_app_on_the_synced_archive_and_closes_it_after(demo, monkeypatch):
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(sys, "stdout", Terminal())
    ran = []

    def run(app: CcstatApp) -> None:
        assert app.pages.dataset.msgs  # the demo, synced, and the archive open while the app runs
        ran.append(app.pages)

    monkeypatch.setattr(CcstatApp, "run", run)
    assert main(["tui", "--period", "7d", "--theme", "light", "--tz", "UTC"]) == 0
    (pages,) = ran
    assert pages.dataset.period.label == "last 7 days (Nov 26 – Dec 2)" and pages.theme.name == "light"
    with pytest.raises(sqlite3.ProgrammingError):
        pages.store.conn.execute("SELECT 1")
