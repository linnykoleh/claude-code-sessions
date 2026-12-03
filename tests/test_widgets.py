"""The widgets, the theme and the console: what the charts draw at a given width, with and without colour.

Golden files hold plain text; colours are checked cell by cell on a truecolor console."""

from __future__ import annotations

import io
from datetime import date, timedelta

import pytest
from rich.text import Text

from ccstat.render.console import make_console
from ccstat.render.fmt import fmt_int
from ccstat.render.theme import get_theme
from ccstat.render.widgets import Badge, Bar, CalendarHeatmap, ColumnChart, PunchCard, SegmentedBar, Sparkline, Tile

THEME = get_theme("dark")
GRAY = "#9c9c9c"
BLUE = "#338ced"
LABEL = 5  # the weekday labels in front of the heatmap and punch card grids


class FakeTTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def plain(renderable, width: int = 60) -> str:
    """What a pipe or a NO_COLOR terminal shows."""
    out = io.StringIO()
    make_console(color="never", width=width, file=out, env={}).print(renderable)
    return out.getvalue()


def lines(renderable, width: int = 60) -> list[str]:
    return plain(renderable, width).splitlines()


def cells(renderable, width: int = 60) -> list[list[tuple[str, str | None]]]:
    """Every line as (character, colour) pairs, drawn by a truecolor console."""
    console = make_console(color="always", width=width, file=io.StringIO(), env={"COLORTERM": "truecolor"})
    out = []
    for line in console.render_lines(renderable, console.options, pad=False):
        row = []
        for segment in line:
            color = segment.style.color.name if segment.style and segment.style.color else None
            row.extend((char, color) for char in segment.text)
        out.append(row)
    return out


def days_between(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def heat_cell(drawn: list, start: date, day: date):
    """The cell of `day` in a heatmap drawn from `start`: line 0 is the label, line 1 the months."""
    week = ((day - (start - timedelta(days=start.weekday()))).days) // 7
    return drawn[2 + day.weekday()][LABEL + 2 * week]


# Sparkline


def test_sparkline_draws_eighth_levels_and_spaces_for_missing():
    spark = Sparkline([0, 1, 2, 3, 4, 5, 6, 7, None, 7], style=GRAY, last_style=BLUE)
    assert lines(spark) == ["▁▂▃▄▅▆▇█ █"]

    row = cells(spark)[0]
    assert {color for char, color in row[:-1] if char != " "} == {GRAY}
    assert row[-1] == ("█", BLUE)

    assert lines(Sparkline([0, 1, 1000], style=GRAY)) == ["▁▂█"]  # a small value is never drawn as zero
    assert lines(Sparkline([None, None], style=GRAY)) == ["  "]


def test_sparkline_keeps_the_newest_values_when_narrow():
    values = list(range(1, 41))
    assert lines(Sparkline(values, style=GRAY), width=30) == lines(Sparkline(values[-30:], style=GRAY))
    assert lines(Sparkline(values, width=12, style=GRAY)) == lines(Sparkline(values[-12:], style=GRAY))


# Bar


def test_bar_uses_eighth_blocks():
    assert [lines(Bar(k, 8, 1, style=BLUE))[0] for k in range(9)] == [" ", "▏", "▎", "▍", "▌", "▋", "▊", "▉", "█"]
    assert lines(Bar(5, 10, 4, style=BLUE)) == ["██  "]
    assert lines(Bar(3, 8, 4, style=BLUE)) == ["█▌  "]
    assert lines(Bar(1, 1000, 4, style=BLUE)) == ["▏   "]  # above zero is never empty
    assert lines(Bar(20, 10, 3, style=BLUE)) == ["███"]
    assert lines(Bar(5, 0, 3, style=BLUE)) == ["   "]
    assert {color for char, color in cells(Bar(3, 8, 4, style=BLUE))[0] if char != " "} == {BLUE}


# ColumnChart


def test_column_chart_caps_scale_at_p95_and_marks_outliers():
    start = date(2026, 11, 1)
    values = list(range(1, 30))
    values.insert(14, 100)  # one expensive day among 1..29
    chart = ColumnChart([(start + timedelta(days=i), float(v)) for i, v in enumerate(values)], height=6,
                        theme=THEME, value_fmt=lambda v: f"{v:g}")
    out = lines(chart)
    plot = len("30 ┤")
    outlier = plot + 14

    assert len(out) == 7  # the marker row and 6 rows of columns
    assert out[0].count("▲") == 1 and out[0].index("▲") == outlier
    assert "100 Nov 15" in out[0]
    assert [row[:plot] for row in out[1:]] == ["30 ┤", "   │", "   │", "15 ┤", "   │", " 0 ┼"]
    assert all(row[outlier] == "█" for row in out[1:])  # drawn full, the ▲ says it goes on
    assert out[1][plot + 29] == "▆"  # 29 of 30: five full rows and 6/8 of the top one
    assert out[6][plot] == "▂"  # 1 of 30 is small but not zero

    colored = cells(chart)
    assert colored[0][outlier] == ("▲", THEME.accent)
    assert colored[6][plot] == ("▂", THEME.accent)
    assert colored[6][plot - 1] == ("┼", THEME.grid)


def test_column_chart_leaves_no_data_blank_and_draws_zero_as_the_lowest_block():
    day = date(2026, 11, 1)
    points = [(day, None), (day + timedelta(days=1), 0.0), (day + timedelta(days=2), 4.0)]
    out = lines(ColumnChart(points, height=2, theme=THEME, value_fmt=lambda v: f"{v:g}"))
    assert out == ["4 ┤  █", "0 ┼ ▁█"]


def test_column_chart_of_one_row_keeps_its_top_label():
    day = date(2026, 11, 1)
    points = [(day, None), (day + timedelta(days=1), 0.0), (day + timedelta(days=2), 4.0)]
    assert lines(ColumnChart(points, height=1, theme=THEME, value_fmt=lambda v: f"{v:g}")) == ["4 ┤ ▁█"]


def test_column_chart_keeps_the_newest_days_when_narrow():
    start = date(2026, 9, 1)
    points = [(start + timedelta(days=i), float(i % 7)) for i in range(90)]
    out = lines(ColumnChart(points, theme=THEME, value_fmt=lambda v: f"{v:g}"), width=60)
    assert max(len(row) for row in out) == 60
    newest = lines(ColumnChart(points[-57:], theme=THEME, value_fmt=lambda v: f"{v:g}"), width=60)
    assert out == newest  # "6 ┤" leaves 57 columns


# CalendarHeatmap


def test_calendar_heatmap_blank_for_no_data_dot_for_zero(golden):
    start, end = date(2026, 10, 5), date(2026, 11, 29)  # 8 weeks, Monday to Sunday
    days: dict[date, float | None] = {}
    for i, day in enumerate(days_between(start, end)):
        if i < 7:
            continue  # the first week is missing: no data
        if i < 10:
            days[day] = None  # outside the transcripts' coverage: no data
        elif day.weekday() >= 5:
            days[day] = 0.0
        else:
            days[day] = float((i * 7) % 23 + 1)
    heatmap = CalendarHeatmap(days, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="prompts per day")
    text = plain(heatmap)
    golden("widgets_calendar_heatmap", text)
    drawn = text.splitlines()
    assert max(len(row) for row in drawn) == 53  # the legend; golden() ignores trailing spaces, so check the width

    assert drawn[0] == "prompts per day"
    assert [row[:LABEL] for row in drawn[2:9]] == ["Mon  ", "     ", "Wed  ", "     ", "Fri  ", "     ", "     "]
    assert heat_cell(drawn, start, date(2026, 10, 5)) == " "  # not in the mapping
    assert heat_cell(drawn, start, date(2026, 10, 13)) == " "  # None
    assert heat_cell(drawn, start, date(2026, 10, 17)) == "·"  # zero
    assert heat_cell(drawn, start, date(2026, 10, 19)) == "■"
    assert "blank = no data" in drawn[9]


def test_calendar_heatmap_fits_width_by_dropping_old_weeks():
    end = date(2026, 11, 29)
    start = end - timedelta(weeks=53) + timedelta(days=1)  # 53 weeks, Monday to Sunday
    recent = end - timedelta(weeks=28)
    days = {day: (5.0 if day > recent else 0.0) for day in days_between(start, end)}  # newest 28 weeks active
    heatmap = CalendarHeatmap(days, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="prompts per day")

    narrow = lines(heatmap, width=60)
    assert max(len(row) for row in narrow) <= 60
    assert len(narrow[2][LABEL::2]) == 28
    assert all(row[LABEL::2] == "■" * 28 for row in narrow[2:9])  # the old, zero weeks are the ones dropped
    assert narrow[1].rstrip().endswith("Nov")

    wide = lines(heatmap, width=120)
    assert len(wide[2][LABEL::2]) == 53
    assert "·" in wide[2]


def test_heatmap_levels_are_quartiles_of_active_days():
    start, end = date(2026, 11, 16), date(2026, 11, 29)
    days = {day: float(i + 1) if i < 8 else 0.0 for i, day in enumerate(days_between(start, end))}
    heatmap = CalendarHeatmap(days, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="prompts")
    drawn = cells(heatmap)

    # 8 active days 1..8: quartiles 2, 4 and 6, so two days on each of the four levels
    expected = {1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 4}
    for i, day in enumerate(days_between(start, end)):
        char, color = heat_cell(drawn, start, day)
        if i < 8:
            assert (char, color) == ("■", THEME.heat[expected[i + 1]]), day
        else:
            assert char == "·", day
    legend = "".join(char for char, _ in drawn[9])
    assert "≤2" in legend and "≤4" in legend and "≤6" in legend and ">6" in legend


def test_calendar_heatmap_of_a_few_days_has_no_empty_month_row():
    start, end = date(2026, 11, 2), date(2026, 11, 4)  # Monday to Wednesday: one column, too narrow for 'Nov'
    days = {start: 2.0, start + timedelta(days=1): 0.0, end: 5.0}
    heatmap = CalendarHeatmap(days, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="prompts per day")

    assert [row.rstrip() for row in lines(heatmap)] == [
        "prompts per day",  # the weekdays follow the label, with no blank row of months between them
        "Mon  ■", "     ·", "Wed  ■", "", "Fri", "", "",
        "     · 0  ■ ≤2  ■ >2   blank = no data",
    ]
    # Three days over two weeks have two columns, room enough for the month's name: its row stays.
    sat, mon = date(2026, 11, 7), date(2026, 11, 9)
    weekend = CalendarHeatmap({sat: 1.0, sat + timedelta(days=1): 0.0, mon: 0.0}, start=sat, end=mon, theme=THEME,
                              legend_fmt=fmt_int, label="prompts per day")
    assert [row.rstrip() for row in lines(weekend)[:3]] == ["prompts per day", "     Nov", "Mon    ·"]


# PunchCard


def test_punch_card_has_7_rows_and_24_columns():
    card = PunchCard({(1, 14): 9.0, (1, 15): 3.0, (4, 9): 1.0}, theme=THEME)
    out = lines(card)
    assert len(out) == 8
    assert out[0].rstrip() == "     0     3     6     9     12    15    18    21"
    assert [row[:3] for row in out[1:]] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    grid = [row[LABEL::2] for row in out[1:]]
    assert all(len(hours) == 24 for hours in grid)
    assert grid[1][14] == grid[1][15] == grid[4][9] == "■"
    assert grid[0] == "·" * 24
    assert cells(card)[2][LABEL + 2 * 14] == ("■", THEME.heat[4])


def test_punch_card_squeezes_to_one_cell_per_hour_when_narrow():
    out = lines(PunchCard({(0, 23): 1.0}, theme=THEME), width=40)
    assert max(len(row) for row in out) <= 40
    assert out[1] == "Mon  " + "·" * 23 + "■"


# SegmentedBar


def test_segmented_bar_shares_fill_the_width():
    colors = THEME.categorical
    bar = SegmentedBar([("input", 0.001, colors[0]), ("output", 0.34, colors[1]), ("cache write", 0.0, colors[2]),
                        ("cache read", 0.659, colors[3])], 40)
    out = lines(bar)
    assert len(out[0]) == 40
    assert out[0].split(" ") == ["▏", "█" * 12, "█" * 25]  # a part with no share draws nothing
    drawn = cells(bar)[0]
    assert drawn[0] == ("▏", colors[0]) and drawn[2] == ("█", colors[1]) and drawn[-1] == ("█", colors[3])

    legend = out[1:]
    assert legend == ["■ input <1%  ■ output 34%", "■ cache read 66%"]  # whole items, wrapped at the width
    assert cells(bar)[1][0] == ("■", colors[0]) and cells(bar)[1][2] == ("i", None)


# Badge


def test_badges_have_glyph_and_word():
    statuses = ("good", "watch", "fix", "na")
    assert [lines(Badge(s))[0] for s in statuses] == ["✓ GOOD", "▲ WATCH", "✗ FIX", "· N/A"]
    glyph_colors = [cells(Badge(s))[0][0][1] for s in statuses]
    assert glyph_colors == [THEME.good, THEME.watch, THEME.fix, THEME.na]
    assert {color for _, color in cells(Badge("fix"))[0][2:]} == {None}  # the word stays in the text colour
    with pytest.raises(ValueError, match="great"):
        Badge("great")


# Tile


def test_tile_renders_title_and_lines(golden):
    spark = [3, 4, 4, 5, 7, 5, 8, 9, 7, 8, 10, 9, 7, 8, 9, 10, 8, 9, 10, 9, 8, 7, 8, 9, 10, 9, 8, 9, None, 6]
    tile = Tile("Cost", [Text("$2,841       ▲ 18% vs prev"), Sparkline(spark, style=GRAY, last_style=BLUE)],
                width=32)
    text = plain(tile)
    golden("widgets_tile", text)
    out = text.splitlines()
    assert all(len(row) == 32 for row in out)  # golden() ignores trailing spaces, so check the width

    assert out[0] == "╭ Cost " + "─" * 24 + "╮"
    assert out[1] == "│ $2,841       ▲ 18% vs prev   │"
    assert out[-1] == "╰" + "─" * 30 + "╯"


def test_tile_without_width_fits_its_content_and_crops_long_lines():
    assert lines(Tile("Sessions", [Text("236")])) == ["╭ Sessions ─╮", "│ 236" + " " * 7 + "│", "╰" + "─" * 11 + "╯"]
    out = lines(Tile("Tokens", [Text("6.6B tokens, 97% from cache")], width=20))
    assert out[1] == "│ 6.6B tokens, 97… │"


# Console and theme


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


def test_widgets_draw_nan_and_infinity_as_no_data():
    nan, inf = float("nan"), float("inf")
    assert lines(Sparkline([1, nan, inf, 2], style=GRAY)) == ["▅  █"]
    day = date(2026, 11, 2)
    chart = ColumnChart([(day, 4.0), (day + timedelta(days=1), nan), (day + timedelta(days=2), inf)], height=2,
                        theme=THEME, value_fmt=lambda v: f"{v:g}")
    assert lines(chart) == ["4 ┤█  ", "0 ┼█  "]
    heatmap = CalendarHeatmap({day: nan, day + timedelta(days=1): inf, day + timedelta(days=2): 1.0}, start=day,
                              end=day + timedelta(days=6), theme=THEME, legend_fmt=fmt_int, label="prompts")
    assert [row[LABEL] for row in lines(heatmap)[1:4]] == [" ", " ", "■"]  # one week: no row of months
    assert lines(PunchCard({(0, 0): nan, (0, 1): 1.0}, theme=THEME))[1].startswith("Mon    ■ ·")
    bar = SegmentedBar([("lost", inf, BLUE), ("kept", 1.0, GRAY), ("unknown", nan, BLUE)], 10)
    assert lines(bar) == ["█" * 10, "■ kept 100%"]


def test_widgets_never_draw_wider_than_the_console():
    day = date(2026, 1, 5)
    year = {d: float(i % 9) for i, d in enumerate(days_between(day, day + timedelta(days=330)))}
    widgets = [
        Sparkline(list(range(100)), style=GRAY),
        Bar(1, 2, 80, style=BLUE),
        ColumnChart(sorted(year.items()), theme=THEME, value_fmt=str),
        CalendarHeatmap(year, start=day, end=day + timedelta(days=330), theme=THEME, legend_fmt=fmt_int,
                        label="a long label that says what the calendar counts, per day, in the local time zone"),
        PunchCard({(d, h): float(d * h) for d in range(7) for h in range(24)}, theme=THEME),
        SegmentedBar([(f"part {i}", float(i + 1), BLUE) for i in range(6)], 80),
        Tile("Cost", [Sparkline(list(range(100)), style=GRAY)], width=80),
    ]
    for width in (60, 40):
        for widget in widgets:
            assert max(len(row) for row in lines(widget, width=width)) <= width, (width, type(widget).__name__)


def test_theme_auto_reads_colorfgbg_and_defaults_to_dark():
    assert get_theme("auto", env={}).name == "dark"
    for value, name in [("15;0", "dark"), ("0;15", "light"), ("0;7", "light"), ("7;0", "dark"),
                        ("0;default;15", "light"), ("0;8", "dark"), ("garbage", "dark")]:
        assert get_theme("auto", env={"COLORFGBG": value}).name == name, value
    assert get_theme("dark", env={"COLORFGBG": "0;15"}).name == "dark"
    assert get_theme("light", env={}).name == "light"
    with pytest.raises(ValueError, match="blue"):
        get_theme("blue")

    dark, light = get_theme("dark"), get_theme("light")
    assert dark.heat == ("#383838", "#1b64be", "#338ced", "#84b9f3", "#cce3fd")
    assert light.heat == ("#efefef", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e")
    assert dark.categorical == light.categorical == ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23")
    for theme in (dark, light):
        assert (theme.good, theme.watch, theme.fix) == ("#0aac23", "#fbb315", "#dc3c3d")
        assert set(theme.family) == {"opus", "sonnet", "haiku", "fable", "mythos", "other"}
        assert [theme.family[f] for f in ("opus", "sonnet", "haiku")] == list(theme.categorical[:3])


def test_lines_added_and_removed_take_diff_colours_not_status_colours():
    dark, light = get_theme("dark"), get_theme("light")
    assert (dark.added, dark.removed) == ("#3fb950", "#f85149")
    assert (light.added, light.removed) == ("#2da44e", "#cf222e")
    for theme in (dark, light):
        assert {theme.added, theme.removed}.isdisjoint({theme.good, theme.watch, theme.fix, theme.na})
