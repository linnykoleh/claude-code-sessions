"""Colours: a dark and a light theme, chosen by --theme or, for 'auto', by the terminal's background: COLORFGBG when
the terminal sets it, else the colour the terminal answers to OSC 11, and dark when neither says.

The colours are Apple's system colours, as ccs's list takes Apple's system blue for the row under the cursor: blue
for the accent and a heat ramp of it that flips with the background, one categorical set for both backgrounds
(blue, orange, teal, purple, pink, green), green, yellow and red for the statuses, and Apple's grays for what is
secondary. Lines added and removed take the green and red of the appearance, the light one's darker, as Apple's
higher-contrast variants are. Text keeps the terminal's own colour ('default'), and no screen paints a background,
so the screens sit on the terminal's own; only the marks are coloured."""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

# Apple's system blue, orange, teal, purple, pink and green: each reads on a dark and on a light background
CATEGORICAL = ("#0a84ff", "#ff9f0a", "#30b0c7", "#bf5af2", "#ff375f", "#34c759")
# Apple's system green, yellow, red and gray. Yellow, not orange, for watch: in 16 colours orange would become the
# red of fix, and the four keep four colours there (render.widgets.Badge).
STATUS: Mapping[str, str] = MappingProxyType({"good": "#34c759", "watch": "#ffcc00", "fix": "#ff3b30", "na": "#8e8e93"})
# A terminal's reply to OSC 11: 'ESC ] 11 ; rgb:RRRR/GGGG/BBBB' ended by BEL or ST, each part of 1 to 4 hex digits
# as X11 writes colours; some terminals give an alpha part too ('rgba:RRRR/GGGG/BBBB/AAAA').
OSC11_REPLY = re.compile(r"\x1b\]11;rgba?:([0-9a-f]{1,4})/([0-9a-f]{1,4})/([0-9a-f]{1,4})(?:/[0-9a-f]{1,4})?"
                         r"(?:\x07|\x1b\\)", re.IGNORECASE)
# The relative luminance above which black text has more contrast than white (WCAG 2), where (Y + 0.05) / 0.05 =
# 1.05 / (Y + 0.05): a background past it is light. #767676 is the first gray past it.
LIGHT_ABOVE = math.sqrt(1.05 * 0.05) - 0.05  # 0.179


@dataclass(frozen=True)
class Theme:
    """The colours for one background.

    heat[0] is the spec's empty step. The terminal does not draw it: a zero cell there is '·' in `muted`, since a
    dot in heat[0] all but vanishes on its own background. heat[0] is reserved for the HTML report (T24)."""

    name: str  # 'dark' | 'light'
    text: str  # labels and values
    muted: str  # axis labels, legends, secondary text
    accent: str  # a single series, the latest point
    grid: str  # axes
    heat: tuple[str, str, str, str, str]  # the empty step (HTML report only), then four levels from low to high
    categorical: tuple[str, ...]  # up to 6 series, always in this order; fold the rest into a gray "other"
    good: str
    watch: str
    fix: str
    na: str
    added: str  # lines added: the appearance's green
    removed: str  # lines removed: the appearance's red
    family: Mapping[str, str] = field(hash=False)  # model family → colour; anything else takes family["other"]


def _families(other: str) -> Mapping[str, str]:
    """A model's colour follows its family, never its rank, so a filter never repaints the models left."""
    opus, sonnet, haiku, fable, mythos, _ = CATEGORICAL
    return MappingProxyType(
        {"opus": opus, "sonnet": sonnet, "haiku": haiku, "fable": fable, "mythos": mythos, "other": other}
    )


DARK = Theme(
    name="dark",
    text="default",
    muted="#98989d",  # systemGray
    accent="#0a84ff",  # systemBlue
    grid="#48484a",  # systemGray3
    heat=("#3a3a3c", "#0a5ec2", "#0a84ff", "#5eb1ff", "#b8dcff"),
    categorical=CATEGORICAL,
    good=STATUS["good"],
    watch=STATUS["watch"],
    fix=STATUS["fix"],
    na=STATUS["na"],
    added="#30d158",  # systemGreen
    removed="#ff453a",  # systemRed
    family=_families("#98989d"),
)

LIGHT = Theme(
    name="light",
    text="default",
    muted="#6e6e73",  # Apple's secondary gray on white
    accent="#007aff",  # systemBlue
    grid="#c7c7cc",  # systemGray4
    heat=("#e5e5ea", "#99c9ff", "#409cff", "#007aff", "#0050a8"),
    categorical=CATEGORICAL,
    good=STATUS["good"],
    watch=STATUS["watch"],
    fix=STATUS["fix"],
    na=STATUS["na"],
    added="#248a3d",  # systemGreen, higher contrast
    removed="#d70015",  # systemRed, higher contrast
    family=_families("#6e6e73"),
)

THEMES: Mapping[str, Theme] = MappingProxyType({"dark": DARK, "light": LIGHT})


def get_theme(name: str = "auto", env: Mapping[str, str] = os.environ, *,
              ask: Callable[[Mapping[str, str]], str | None] | None = None) -> Theme:
    """'dark', 'light' or 'auto'. Auto reads COLORFGBG ('fg;bg', or 'fg;default;bg' from rxvt): a background of
    7 or 15 (white) is light and any other number dark. When it gives no number, or is not set, the terminal is
    asked for its background colour (OSC 11, render.console.ask_background); with no answer either, it is dark.
    `ask` asks in its place: it takes `env` and returns the terminal's reply or None, as commands._common.theme_for's
    does only when the command's console draws colour, and as a test's does without a terminal."""
    if name == "auto":
        name = _colorfgbg(env) or parse_osc11((ask or _ask_terminal)(env)) or "dark"
    try:
        return THEMES[name]
    except KeyError:
        raise ValueError(f"unknown theme: {name} (expected auto, dark or light)") from None


def parse_osc11(reply: str | None) -> str | None:
    """'light' or 'dark' for the background colour in a terminal's reply to OSC 11: light when its relative
    luminance is past LIGHT_ABOVE. None when the reply holds no colour: no reply, a cut one, or only the reply to
    DA1 of a terminal that does not know OSC 11."""
    match = OSC11_REPLY.search(reply or "")
    if match is None:
        return None
    red, green, blue = (_linear(int(part, 16) / (16 ** len(part) - 1)) for part in match.groups())
    return "light" if 0.2126 * red + 0.7152 * green + 0.0722 * blue > LIGHT_ABOVE else "dark"


def _colorfgbg(env: Mapping[str, str]) -> str | None:
    """'light' or 'dark' by the background number at the end of COLORFGBG; None without a number there."""
    background = env.get("COLORFGBG", "").split(";")[-1].strip()
    if not background.isdigit():
        return None
    return "light" if background in ("7", "15") else "dark"


def _linear(channel: float) -> float:
    """An sRGB channel, 0 to 1, in linear light, as WCAG 2 computes luminance."""
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _ask_terminal(env: Mapping[str, str]) -> str | None:
    from .console import ask_background  # it brings in rich, which a theme alone does not need

    return ask_background(env)
