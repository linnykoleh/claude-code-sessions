"""The window of `ccs stat`, drawn with Textual. A tab each for the overview, habits, projects, models, time, code,
tools, context and limits, each showing the screen its command prints: drawn for the width of the window, again when
that changes, and scrolled when it is taller. Enter on a project opens it as `ccs stat project` shows it; Esc goes back
from it, and on the tabs Esc quits, as it quits the list of ccs; left and right, or 1 to 9, change the tab. Sessions
have no tab and open from no page: ccs itself, the session list, shows each session.

Pages builds each page as the command builds its screen: the same view models from the same flags, drawn by the same
render functions, with the glue the commands share (commands._common: the periods, the rows a table shows, the
titles, the facts of one session, what an empty table suggests), so a tab shows what its command prints. A page is
built the first time it is shown and kept; the archive stays open while the window does, and the command closes it
after. A page that cannot be built shows why, as `ccs stat: <message>`, and the other pages go on
(CCSTAT_DEBUG=1 lets the error through, as the command line does).

A page that lists projects says what Enter on each row of its first table opens (Page.opens). Up and down, or k and
j, move a cursor over those rows: the cursor's row is drawn on the colour of the grid and kept in view."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, ClassVar

from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.measure import Measurement
from rich.segment import Segment
from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.geometry import Region
from textual.screen import Screen
from textual.theme import BUILTIN_THEMES
from textual.theme import Theme as WindowTheme
from textual.widgets import Footer, Static, TabbedContent, TabPane

from ..commands import overview as overview_command
from ..commands import time as time_command
from ..commands._common import (
    empty_hint,
    load_dataset,
    models_title,
    overview_scope,
    projects_title,
    table_top,
    time_period,
    year_period,
)
from ..metrics.checks import build_habits
from ..metrics.code import build_code
from ..metrics.context import build_context
from ..metrics.detail import build_project_detail
from ..metrics.limits import build_limits
from ..metrics.models import build_models, models_total
from ..metrics.overview import build_overview
from ..metrics.projects import build_projects
from ..metrics.timeview import build_time
from ..metrics.tools import build_tools
from ..render.screens.code import render_code
from ..render.screens.context import render_context
from ..render.screens.detail import render_project_detail
from ..render.screens.habits import render_habits
from ..render.screens.limits import render_limits
from ..render.screens.models import render_models
from ..render.screens.overview import render_overview
from ..render.screens.projects import render_projects
from ..render.screens.time import render_time
from ..render.screens.tools import render_tools
from ..text import clean

if TYPE_CHECKING:
    import argparse

    from ..context import AppContext
    from ..ingest.store import Store
    from ..metrics.dataset import Dataset
    from ..metrics.period import Period
    from ..render.theme import Theme

TABS = ("overview", "habits", "projects", "models", "time", "code", "tools", "context", "limits")
CURSOR_KEY = "ccstat-cursor"  # marks the cursor's row, to find the line it is drawn on
SELECTED_TEXT = "#ffffff"  # the text of the cursor's row, on the accent's band, as ccs's list draws it


@dataclass(frozen=True)
class Page:
    """A screen as the window shows it: `draw` makes it for a width, and `opens` holds, for each row of its first
    table in order, what Enter on that row opens: another page, or None for a row that opens nothing."""

    draw: Callable[[int], RenderableType]
    opens: Sequence[Callable[[], Page] | None] = ()


class Pages:
    """The pages of the window, each built as its command builds its screen, with the flags `ccs stat` was given: the
    period, the filters, the theme, --compact, --anonymize, --metric and --no-advice."""

    def __init__(self, ctx: AppContext, args: argparse.Namespace, store: Store, theme: Theme) -> None:
        self.ctx, self.args, self.store, self.theme = ctx, args, store, theme
        self.compact = bool(getattr(args, "compact", False))
        self.anonymize = bool(getattr(args, "anonymize", False))
        self.no_advice = bool(getattr(args, "no_advice", False))
        self.hint = empty_hint(args)
        # The period of the flags with the previous one, for the trends and the checks; a flag that is wrong fails
        # here, before the window opens. The facts are read when a page first asks for them.
        self.dataset = load_dataset(ctx, args, store)
        self._datasets: dict[Period, Dataset] = {self.dataset.period: self.dataset}

    @property
    def cursor(self) -> Style:
        """The cursor's row, as ccs's list and macOS draw the row under the cursor: a band of the accent, Apple's
        system blue, with all its text white (the row's cells lose their own colours: _Plain)."""
        return Style(bgcolor=self.theme.accent, color=SELECTED_TEXT, meta={CURSOR_KEY: True})

    def _dataset(self, period: Period) -> Dataset:
        """The facts of `period`, read once for every page that shows it."""
        if period not in self._datasets:
            self._datasets[period] = load_dataset(self.ctx, self.args, self.store, period, with_previous=False)
        return self._datasets[period]

    # The tabs

    def overview(self) -> Page:
        """`ccs stat`: the period at a glance, and the calendar of the 12 months that end today."""
        view = build_overview(self.dataset, self._dataset(year_period(self.ctx, self.store)),
                              metric=getattr(self.args, "metric", None) or overview_command.DEFAULT_METRIC,
                              anonymize=self.anonymize, scope=overview_scope(self.args), no_advice=self.no_advice)
        return Page(lambda width: render_overview(view, self.theme, width=width, compact=self.compact,
                                                  config_dir=self.ctx.config_dir))

    def projects(self) -> Page:
        """`ccs stat projects`, by cost; a project opens as `ccs stat project` shows it. With --anonymize the rows hide
        their folders, so the folders come from the same rows unhidden: the order is the same."""
        top = table_top(self.args)
        rows = build_projects(self.dataset, top=top, anonymize=self.anonymize)
        folders = [row.path for row in (build_projects(self.dataset, top=top) if self.anonymize else rows)]
        title = projects_title(self.dataset)
        return Page(lambda width: render_projects(rows, self.theme, width=width, title=title, hint=self.hint),
                    [partial(self.project, folder) if folder else None for folder in folders])  # '': no project

    def models(self) -> Page:
        """`ccs stat models`: each model's cost and tokens, and its cost by kind of agent and by effort."""
        rows, total = build_models(self.dataset), models_total(self.dataset)
        title = models_title(self.dataset)
        return Page(lambda width: render_models(rows, total, self.theme, width=width, title=title, hint=self.hint,
                                                compact=self.compact))

    def time(self) -> Page:
        """`ccs stat time`: the 12 months that end today, or the period of the flags."""
        view = build_time(self._dataset(time_period(self.ctx, self.args, self.store)),
                          metric=getattr(self.args, "metric", None) or time_command.DEFAULT_METRIC)
        return Page(lambda width: render_time(view, self.theme, width=width, compact=self.compact))

    def code(self) -> Page:
        view = build_code(self.dataset, anonymize=self.anonymize)
        return Page(lambda width: render_code(view, self.theme, width=width, compact=self.compact, hint=self.hint))

    def tools(self) -> Page:
        view = build_tools(self.dataset)
        return Page(lambda width: render_tools(view, self.theme, width=width, compact=self.compact, hint=self.hint))

    def context(self) -> Page:
        view = build_context(self.dataset, anonymize=self.anonymize)
        return Page(lambda width: render_context(view, self.theme, width=width, compact=self.compact,
                                                 hint=self.hint))

    def habits(self) -> Page:
        view = build_habits(self.dataset, config_dir=self.ctx.config_dir, no_advice=self.no_advice)
        return Page(lambda width: render_habits(view, self.theme, width=width, compact=self.compact,
                                                hint=self.hint))

    def limits(self) -> Page:
        view = build_limits(self.dataset, now=self.ctx.now)
        return Page(lambda width: render_limits(view, self.theme, width=width, compact=self.compact))

    # What Enter opens

    def project(self, folder: str) -> Page:
        """`ccs stat project <folder>`. Its sessions open nothing: ccs, the session list, shows each session."""
        view = build_project_detail(self.dataset, folder, anonymize=self.anonymize, config_dir=self.ctx.config_dir,
                                    no_advice=self.no_advice)
        return Page(lambda width: render_project_detail(view, self.theme, width=width, compact=self.compact,
                                                        hint=self.hint))


class PageView(VerticalScroll, inherit_bindings=False):
    """A page in the window: built the first time it is shown, drawn for the width it has and again when that
    changes, and scrolled when it is taller. The scrollbar keeps its columns, so a page that grows taller is not
    drawn again narrower. A page is never wider than the view, so left and right are left to the screen."""

    DEFAULT_CSS = """
    PageView {
        scrollbar-gutter: stable;
    }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up,k", "move(-1)", "Up", show=False),
        Binding("down,j", "move(1)", "Down", show=False),
        Binding("pageup", "page_up", "Page up", show=False),
        Binding("pagedown", "page_down", "Page down", show=False),
        Binding("home", "scroll_home", "Top", show=False),
        Binding("end", "scroll_end", "Bottom", show=False),
        # a word, not Textual's symbol: ccs stat's own glyphs only
        Binding("enter", "open", "Open", key_display="enter"),
    ]

    def __init__(self, make: Callable[[], Page], cursor: Style) -> None:
        super().__init__()
        self._make = make
        self._page: Page | None = None
        self._cursor_style = cursor  # the cursor's row is drawn in it
        self.cursor = 0  # the row of the first table Enter opens
        self.rows = 0  # the rows the cursor goes over; none on a page that opens nothing
        self.drawn: RenderableType = Text()
        self.drawn_width = 0

    def compose(self) -> ComposeResult:
        yield Static()

    def on_resize(self) -> None:
        self.redraw()

    def redraw(self) -> None:
        """Draws the page for the width the view has, with the cursor's row highlighted."""
        width = self.scrollable_content_region.width
        if width < 1:  # not shown yet
            return
        try:
            page = self.page
            drawn = page.draw(width)
        except Exception as error:
            if os.environ.get("CCSTAT_DEBUG"):
                raise
            message = Text(clean(f"ccs stat: {error or error.__class__.__name__}"))  # as the command line says it
            page = self._page = Page(lambda _width: message)
            drawn = message
        table = _first_table(drawn) if page.opens else None
        rows = 0 if table is None else min(len(table.rows), len(page.opens))
        if rows:
            self.cursor = min(self.cursor, rows - 1)
            # a new table each time it is drawn, which no one shares: its cursor's row can be changed in place
            table.rows[self.cursor].style = self._cursor_style
            for column in table.columns:
                if self.cursor < len(column._cells):
                    column._cells[self.cursor] = _Plain(column._cells[self.cursor])
            self.call_after_refresh(self._show_cursor)
        offered = bool(rows) != bool(self.rows)  # Enter comes or goes (check_action)
        self.rows, self.drawn, self.drawn_width = rows, drawn, width
        self.query_one(Static).update(drawn)
        if offered:
            self.refresh_bindings()

    @property
    def page(self) -> Page:
        if self._page is None:
            self._page = self._make()
        return self._page

    def _show_cursor(self) -> None:
        """Scrolls as little as shows the line that the cursor's row is drawn on."""
        lines = self.app.console.render_lines(self.drawn, self.app.console_options.update_width(self.drawn_width),
                                              pad=False)
        for y, line in enumerate(lines):
            if any(part.style is not None and part.style.meta.get(CURSOR_KEY) for part in line):
                self.scroll_to_region(Region(0, y, self.drawn_width, 1), animate=False, immediate=True)
                return

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Enter is offered on a page with rows to open; elsewhere it is no key of this view."""
        return action != "open" or self.rows > 0

    def action_move(self, step: int) -> None:
        """The cursor a row up or down, stopping at the first and last rows; a page without rows scrolls."""
        if not self.rows:
            (self.action_scroll_down if step > 0 else self.action_scroll_up)()
            return
        self.cursor = max(0, min(self.rows - 1, self.cursor + step))
        self.redraw()

    def action_open(self) -> None:
        """Opens what the cursor's row opens, on a screen of its own; a row that opens nothing rings the bell."""
        opens = self.page.opens[self.cursor]
        if opens is None:
            self.app.bell()
        else:
            self.app.push_screen(DetailScreen(PageView(opens, self._cursor_style)))


class _Plain:
    """A cell of the cursor's row without colours of its own, so that the row's style, white on the accent's band,
    is all that colours it, as fzf's `strip` does for ccs's list."""

    def __init__(self, cell: RenderableType) -> None:
        self.cell = cell

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        return Measurement.get(console, options, self.cell)

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        lines = console.render_lines(self.cell, options, pad=False, new_lines=True)
        for line in lines:
            yield from Segment.remove_color(line)


def _first_table(renderable: RenderableType) -> Table | None:
    """The screen's first table: the screen itself, or the first among the parts of a group, depth first."""
    if isinstance(renderable, Table):
        return renderable
    if isinstance(renderable, Group):
        for part in renderable.renderables:
            found = _first_table(part)
            if found is not None:
                return found
    return None


class TabsScreen(Screen[None]):
    """The tabs, a page each. The active tab's page takes the keys."""

    AUTO_FOCUS = None  # the page takes the focus, not the tabs above it
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("left", "step(-1)", "Previous tab", show=False),
        Binding("right", "step(1)", "Tabs", key_display="left/right"),
        Binding("escape", "app.quit", "Quit"),
        *(Binding(str(number), f"show({number - 1})", show=False) for number in range(1, len(TABS) + 1)),
    ]

    def __init__(self, pages: Pages) -> None:
        super().__init__()
        self.pages = pages

    def compose(self) -> ComposeResult:
        with TabbedContent():
            for name in TABS:
                with TabPane(name.capitalize(), id=name):
                    yield PageView(getattr(self.pages, name), self.pages.cursor)
        yield Footer()

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        event.pane.query_one(PageView).focus()

    def action_step(self, step: int) -> None:
        tabs = self.query_one(TabbedContent)
        tabs.active = TABS[(TABS.index(tabs.active) + step) % len(TABS)]

    def action_show(self, index: int) -> None:
        self.query_one(TabbedContent).active = TABS[index]


class DetailScreen(Screen[None]):
    """A project opened from a page, on top of it; Esc goes back."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, view: PageView) -> None:
        super().__init__()
        self._view = view

    def compose(self) -> ComposeResult:
        yield self._view
        yield Footer()


class CcstatApp(App[None]):
    """The window: the tabs, with the pages opened from them on top. It paints no background and keeps the terminal's
    own colours (ansi_color, Textual's ANSI theme of the screens' appearance), as ccs's list does; the tabs and the
    footer take the screens' accent, Apple's system blue."""

    TITLE = "ccs stat"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    TabbedContent, TabbedContent > ContentSwitcher, TabPane {
        height: 1fr;
    }
    /* the keys in the footer and the bar under the active tab in the accent, as ccs's list marks the row under its
       cursor, where Textual's ANSI theme would take magenta and white */
    FooterKey .footer-key--key {
        color: $accent;
    }
    Underline > .underline--bar {
        color: $accent;
    }
    """

    def __init__(self, pages: Pages) -> None:
        super().__init__(ansi_color=True)
        self.pages = pages

    def get_default_screen(self) -> Screen[None]:
        return TabsScreen(self.pages)

    def on_mount(self) -> None:
        self.register_theme(window_theme(self.pages.theme))
        self.theme = window_theme(self.pages.theme).name


def window_theme(theme: Theme) -> WindowTheme:
    """Textual's ANSI theme of the appearance, which leaves the background and the text to the terminal, with the
    screens' accent for what Textual highlights: the active tab, the keys in the footer."""
    base = BUILTIN_THEMES[f"ansi-{theme.name}"]
    return replace(base, name=f"ccs-stat-{theme.name}", primary=theme.accent, accent=theme.accent)
