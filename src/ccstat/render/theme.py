"""Colours: a dark and a light theme, chosen by --theme or, for 'auto', by the terminal's COLORFGBG, and dark
when nothing says otherwise.

The palettes passed the dataviz skill's validator (docs/research/2026-12-02-viz.md §3): one categorical set for
both backgrounds, a blue heat ramp that flips with the background, and fixed status colours. Lines added and
removed take GitHub's diff green and red, so they never read as a status. Text keeps the terminal's own colour
('default'), so a wrong guess about the background never makes text unreadable; only the marks are coloured."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

CATEGORICAL = ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23")
STATUS: Mapping[str, str] = MappingProxyType({"good": "#0aac23", "watch": "#fbb315", "fix": "#dc3c3d", "na": "#8c8c8c"})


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
    added: str  # lines added: GitHub's diff green, never the status green
    removed: str  # lines removed: GitHub's diff red, never the status red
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
    muted="#9c9c9c",
    accent="#338ced",
    grid="#474747",
    heat=("#383838", "#1b64be", "#338ced", "#84b9f3", "#cce3fd"),
    categorical=CATEGORICAL,
    good=STATUS["good"],
    watch=STATUS["watch"],
    fix=STATUS["fix"],
    na=STATUS["na"],
    added="#3fb950",
    removed="#f85149",
    family=_families("#9c9c9c"),
)

LIGHT = Theme(
    name="light",
    text="default",
    muted="#666666",
    accent="#338ced",
    grid="#c2c2c2",
    heat=("#efefef", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"),
    categorical=CATEGORICAL,
    good=STATUS["good"],
    watch=STATUS["watch"],
    fix=STATUS["fix"],
    na=STATUS["na"],
    added="#2da44e",
    removed="#cf222e",
    family=_families("#666666"),
)

THEMES: Mapping[str, Theme] = MappingProxyType({"dark": DARK, "light": LIGHT})


def get_theme(name: str = "auto", env: Mapping[str, str] = os.environ) -> Theme:
    """'dark', 'light' or 'auto'. Auto reads COLORFGBG ('fg;bg', or 'fg;default;bg' from rxvt): a background of
    7 or 15 (white) is light; any other value, or no variable, is dark."""
    if name == "auto":
        background = env.get("COLORFGBG", "").split(";")[-1].strip()
        name = "light" if background in ("7", "15") else "dark"
    try:
        return THEMES[name]
    except KeyError:
        raise ValueError(f"unknown theme: {name} (expected auto, dark or light)") from None
