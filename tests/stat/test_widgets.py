"""The widgets: what the charts draw at a given width, with and without colour, and in a terminal of 16 colours,
where the heat levels are drawn by density.

Golden files hold plain text; colours are checked cell by cell on a truecolor console, or a 16-colour one."""

from __future__ import annotations

import io
from datetime import date, timedelta

import pytest
from rich.color import Color, ColorSystem
from rich.console import Console
from rich.text import Text

from ccs.stat.render.console import make_console
from ccs.stat.render.fmt import fmt_int
from ccs.stat.render.theme import STATUS, get_theme
from ccs.stat.render.widgets import Badge, Bar, CalendarHeatmap, ColumnChart, PunchCard, SegmentedBar, Sparkline, Tile

THEME = get_theme("dark")
GRAY = "#9c9c9c"
BLUE = "#338ced"
LABEL = 5  # the weekday labels in front of the heatmap and punch card grids
TRUECOLOR = {"COLORTERM": "truecolor"}
SIXTEEN = {"TERM": "xterm"}  # a terminal of the 16 standard colours
DENSITY = "·░▒▓█"  # the heat levels at 16 colours, from zero to the top level


def plain(renderable, width: int = 60) -> str:
    """What a pipe or a NO_COLOR terminal shows."""
    out = io.StringIO()
    make_console(color="never", width=width, file=out, env={}).print(renderable)
    return out.getvalue()


def lines(renderable, width: int = 60) -> list[str]:
    return plain(renderable, width).splitlines()


def cells(renderable, width: int = 60, env: dict[str, str] = TRUECOLOR) -> list[list[tuple[str, str | None]]]:
    """Every line as (character, colour) pairs, drawn by a truecolor console, or one that `env` describes."""
    console = make_console(color="always", width=width, file=io.StringIO(), env=env)
    out = []
    for line in console.render_lines(renderable, console.options, pad=False):
        row = []
        for segment in line:
            color = segment.style.color.name if segment.style and segment.style.color else None
            row.extend((char, color) for char in segment.text)
        out.append(row)
    return out


def sixteen(renderable, width: int = 60) -> str:
    """The text a terminal of 16 colours shows. It is rendered, never printed: rich keeps the escape codes of a style
    once it has printed it, whatever the colours of the console, so a print in 16 colours here would change what
    later tests print in 24-bit colour. test_console prints a screen in 16 colours in a process of its own."""
    console = make_console(color="always", width=width, file=io.StringIO(), env=SIXTEEN)
    assert console.color_system == "standard"
    return "".join("".join(segment.text for segment in line) + "\n"
                   for line in console.render_lines(renderable, console.options, pad=False))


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


def eight_weeks() -> CalendarHeatmap:
    """Prompts per day over 8 weeks, Monday Oct 5 to Sunday Nov 29, 2026: no data in the first week and a half,
    then zero on weekends and 1 to 23 on weekdays."""
    start, end = date(2026, 10, 5), date(2026, 11, 29)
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
    return CalendarHeatmap(days, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="prompts per day")


def test_calendar_heatmap_blank_for_no_data_dot_for_zero(golden):
    start = date(2026, 10, 5)
    text = plain(eight_weeks())
    golden("widgets_calendar_heatmap", text)
    drawn = text.splitlines()
    assert max(len(row) for row in drawn) == 53  # the legend; golden() ignores trailing spaces, so check the width

    assert drawn[0] == "prompts per day"
    assert [row[:LABEL] for row in drawn[2:9]] == ["Mon  ", "     ", "Wed  ", "     ", "Fri  ", "     ", "     "]
    assert heat_cell(drawn, start, date(2026, 10, 5)) == " "  # not in the mapping
    assert heat_cell(drawn, start, date(2026, 10, 13)) == " "  # None
    assert heat_cell(drawn, start, date(2026, 10, 17)) == "·"  # zero
    assert heat_cell(drawn, start, date(2026, 10, 19)) == "▒"  # 7 prompts, past the first quartile; no colour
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
    assert all(row[LABEL::2] == "░" * 28 for row in narrow[2:9])  # the old, zero weeks are the ones dropped
    assert narrow[1].rstrip().endswith("Nov")

    wide = lines(heatmap, width=120)
    assert len(wide[2][LABEL::2]) == 53
    assert "·" in wide[2]


def test_charts_say_how_much_of_their_data_a_width_keeps():
    """ColumnChart.kept, CalendarHeatmap.kept and CalendarHeatmap.drawn_from give what the charts draw in a width, so
    that a screen can say when the newest days or weeks are all it draws."""
    day = date(2026, 1, 5)
    chart = ColumnChart([(day + timedelta(days=n), float(n)) for n in range(90)], height=2, theme=THEME,
                        value_fmt=fmt_int)
    for width in (40, 60, 120):
        assert chart.kept(width) == min(90, width - chart.label_width - 2)
        assert len(lines(chart, width)[-1]) == chart.label_width + 2 + chart.kept(width)  # the row of the axis' zero

    end = date(2026, 11, 29)  # a Sunday
    start = end - timedelta(weeks=53) + timedelta(days=1)  # 53 weeks, Monday to Sunday
    heatmap = CalendarHeatmap({start: 1.0}, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="p")
    assert (heatmap.kept(60), heatmap.kept(120)) == (28, 53) == (len(lines(heatmap, 60)[2][LABEL::2]),
                                                               len(lines(heatmap, 120)[2][LABEL::2]))
    assert (heatmap.drawn_from(60), heatmap.drawn_from(120)) == (end - timedelta(weeks=28) + timedelta(days=1), start)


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
        "Mon  ░", "     ·", "Wed  █", "", "Fri", "", "",
        "     · 0  ░ ≤2  █ >2   blank = no data",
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
    assert (grid[1][14], grid[1][15], grid[4][9]) == ("█", "▒", "░")  # without colour, by density
    assert grid[0] == "·" * 24
    assert cells(card)[2][LABEL + 2 * 14] == ("■", THEME.heat[4])


def test_punch_card_squeezes_to_one_cell_per_hour_when_narrow():
    out = lines(PunchCard({(0, 23): 1.0}, theme=THEME), width=40)
    assert max(len(row) for row in out) <= 40
    assert out[1] == "Mon  " + "·" * 23 + "░"


# 16 colours


def test_sixteen_colours_draw_density_glyphs(golden):
    # 8 active days 1..8, two on each level (the quartiles test above), then 6 days of zero
    start, end = date(2026, 11, 16), date(2026, 11, 29)
    days = {day: float(i + 1) if i < 8 else 0.0 for i, day in enumerate(days_between(start, end))}
    heatmap = CalendarHeatmap(days, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="prompts")
    drawn, colored = sixteen(heatmap).splitlines(), cells(heatmap, env=SIXTEEN)
    levels = [1, 1, 2, 2, 3, 3, 4, 4] + [0] * 6
    for day, level in zip(days_between(start, end), levels, strict=True):
        assert heat_cell(drawn, start, day) == DENSITY[level], day
        # one colour for every level, so the density alone tells them apart; zero stays muted
        assert heat_cell(colored, start, day) == (DENSITY[level], THEME.accent if level else THEME.muted), day
    assert drawn[9].rstrip() == "     · 0  ░ ≤2  ▒ ≤4  ▓ ≤6  █ >6   blank = no data"

    # The punch card takes the same glyphs; with 256 colours or more, both keep the squares of the heat ramp.
    card = PunchCard({(1, 14): 9.0, (1, 15): 3.0, (4, 9): 1.0, (4, 10): 6.0}, theme=THEME)
    grid = [row[LABEL::2] for row in sixteen(card).splitlines()[1:]]
    assert (grid[4][9], grid[1][15], grid[4][10], grid[1][14]) == ("░", "▒", "▓", "█")
    assert grid[0] == "·" * 24
    for env in (TRUECOLOR, {"TERM": "xterm-256color"}):
        assert heat_cell(cells(heatmap, env=env), start, start) == ("■", THEME.heat[1]), env
        assert cells(card, env=env)[2][LABEL + 2 * 14] == ("■", THEME.heat[4]), env

    # Blank is still no data and '·' zero, and the calendar keeps its width.
    text = sixteen(eight_weeks())
    golden("widgets_calendar_heatmap_16", text)
    assert max(len(row) for row in text.splitlines()) == 53
    assert [heat_cell(text.splitlines(), date(2026, 10, 5), day) for day in (
        date(2026, 10, 5), date(2026, 10, 13), date(2026, 10, 17))] == [" ", " ", "·"]


def test_without_colour_the_heat_levels_are_drawn_by_density():
    """A pipe, NO_COLOR, --color never and a dumb terminal draw no colour at all, so the calendar, the punch card and
    the legend tell the levels apart as 16 colours do, by density: · ░ ▒ ▓ █. So does a console that keeps a colour
    system but drops its colours (no_color)."""
    start, end = date(2026, 11, 16), date(2026, 11, 29)
    days = {day: float(i + 1) if i < 8 else 0.0 for i, day in enumerate(days_between(start, end))}
    heatmap = CalendarHeatmap(days, start=start, end=end, theme=THEME, legend_fmt=fmt_int, label="prompts")
    card = PunchCard({(1, 14): 9.0, (1, 15): 3.0, (4, 9): 1.0, (4, 10): 6.0}, theme=THEME)
    out = io.StringIO()
    Console(file=out, width=60, no_color=True, color_system="truecolor", force_terminal=True).print(heatmap)

    for drawn in (lines(heatmap), out.getvalue().replace("\x1b[0m", "").splitlines()):
        levels = [1, 1, 2, 2, 3, 3, 4, 4] + [0] * 6
        for day, level in zip(days_between(start, end), levels, strict=True):
            assert heat_cell(drawn, start, day) == DENSITY[level], day
        assert drawn[9].rstrip() == "     · 0  ░ ≤2  ▒ ≤4  ▓ ≤6  █ >6   blank = no data"
    grid = [row[LABEL::2] for row in lines(card)[1:]]
    assert (grid[4][9], grid[1][15], grid[4][10], grid[1][14]) == ("░", "▒", "▓", "█")
    assert grid[0] == "·" * 24


def test_sixteen_colours_keep_the_words_of_statuses():
    for status, word in (("good", "✓ GOOD"), ("watch", "▲ WATCH"), ("fix", "✗ FIX"), ("na", "· N/A")):
        assert sixteen(Badge(status)) == word + "\n"  # the word says it, whatever colour the glyph gets
        assert cells(Badge(status), env=SIXTEEN)[0][:2] == [(word[0], STATUS[status]), (" ", None)]
    # and the glyphs get four different colours of the 16, the ones rich prints in their place
    standard = {Color.parse(color).downgrade(ColorSystem.STANDARD).number for color in STATUS.values()}
    assert len(standard) == 4 and standard <= set(range(16))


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


# Any widget


def test_widgets_draw_nan_and_infinity_as_no_data():
    nan, inf = float("nan"), float("inf")
    assert lines(Sparkline([1, nan, inf, 2], style=GRAY)) == ["▅  █"]
    day = date(2026, 11, 2)
    chart = ColumnChart([(day, 4.0), (day + timedelta(days=1), nan), (day + timedelta(days=2), inf)], height=2,
                        theme=THEME, value_fmt=lambda v: f"{v:g}")
    assert lines(chart) == ["4 ┤█  ", "0 ┼█  "]
    heatmap = CalendarHeatmap({day: nan, day + timedelta(days=1): inf, day + timedelta(days=2): 1.0}, start=day,
                              end=day + timedelta(days=6), theme=THEME, legend_fmt=fmt_int, label="prompts")
    assert [row[LABEL] for row in lines(heatmap)[1:4]] == [" ", " ", "░"]  # one week: no row of months
    assert lines(PunchCard({(0, 0): nan, (0, 1): 1.0}, theme=THEME))[1].startswith("Mon    ░ ·")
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
