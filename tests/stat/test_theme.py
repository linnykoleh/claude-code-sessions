"""The themes and how --theme auto picks one: from COLORFGBG, else from the terminal's reply to OSC 11, else dark.

No test here asks a real terminal: each passes its own `ask` in place of render.console.ask_background."""

from __future__ import annotations

import pytest

from ccs.stat.render.theme import get_theme, parse_osc11

BEL, ST, ESC = "\x07", "\x1b\\", "\x1b"
DA1 = ESC + "[?62;22c"  # the reply to DA1 that follows the reply to OSC 11


def reply(color: str, end: str = BEL) -> str:
    """What a terminal answers to OSC 11: 'ESC ] 11 ; <color>' and BEL or ST."""
    return f"{ESC}]11;{color}{end}"


def no_answer(env) -> None:
    return None


def test_osc11_reply_is_parsed_to_light_or_dark():
    assert parse_osc11(reply("rgb:ffff/ffff/ffff")) == "light"
    assert parse_osc11(reply("rgb:0000/0000/0000", ST)) == "dark"
    assert parse_osc11(reply("rgb:fdfd/f6f6/e3e3") + DA1) == "light"  # Solarized light, then the DA1 reply
    assert parse_osc11(reply("rgb:0000/2b2b/3636") + DA1) == "dark"  # Solarized dark
    assert parse_osc11(reply("rgb:1e1e/1f1f/2929", ST) + DA1) == "dark"
    # One to four hex digits a part, each scaled by its own length; upper case too; an alpha part is ignored.
    assert parse_osc11(reply("rgb:fd/f6/e3")) == parse_osc11(reply("rgb:F/F/F")) == "light"
    assert parse_osc11(reply("rgb:2/2/3")) == parse_osc11(reply("rgba:0000/0000/0000/ffff")) == "dark"
    # Light is where black text has more contrast than white (WCAG 2): #767676 is the first gray past it.
    assert parse_osc11(reply("rgb:7676/7676/7676")) == "light"
    assert parse_osc11(reply("rgb:7575/7575/7575")) == "dark"
    assert parse_osc11(reply("rgb:00/ff/00")) == "light"  # green counts most: luminance 0.72
    assert parse_osc11(reply("rgb:00/00/ff")) == "dark"  # blue least: 0.07
    # No colour in it: no reply, the DA1 reply alone (a terminal without OSC 11), a cut or foreign reply.
    for text in (None, "", DA1, ESC + "]11;rgb:ffff/ffff/ff", reply("rgb:ffff/ffff"), reply("#ffffff"),
                 reply("rgb:fffff/ffff/ffff"), ESC + "]10;rgb:ffff/ffff/ffff" + BEL):
        assert parse_osc11(text) is None, repr(text)


def test_theme_auto_asks_the_terminal_when_colorfgbg_does_not_say():
    asked = []

    def white(env):
        asked.append(dict(env))
        return reply("rgb:ffff/ffff/ffff") + DA1

    assert get_theme("auto", env={"TERM": "xterm"}, ask=white).name == "light"
    assert asked == [{"TERM": "xterm"}]  # the terminal is asked with the environment the theme is chosen in
    assert get_theme("auto", env={"COLORFGBG": "0;default"}, ask=white).name == "light"  # no number: ask
    assert get_theme("auto", env={"COLORFGBG": "garbage"}, ask=white).name == "light"
    assert get_theme("auto", env={}, ask=lambda env: reply("rgb:0000/0000/0000")).name == "dark"
    assert get_theme("auto", env={}, ask=no_answer).name == "dark"  # no answer: dark

    asked.clear()
    assert get_theme("auto", env={"COLORFGBG": "15;0"}, ask=white).name == "dark"  # COLORFGBG says: no question
    assert get_theme("dark", env={}, ask=white).name == "dark"
    assert get_theme("light", env={}, ask=white).name == "light"
    assert asked == []


def test_theme_auto_reads_colorfgbg_and_defaults_to_dark():
    assert get_theme("auto", env={}, ask=no_answer).name == "dark"
    for value, name in [("15;0", "dark"), ("0;15", "light"), ("0;7", "light"), ("7;0", "dark"),
                        ("0;default;15", "light"), ("0;8", "dark"), ("garbage", "dark")]:
        assert get_theme("auto", env={"COLORFGBG": value}, ask=no_answer).name == name, value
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
