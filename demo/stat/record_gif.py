"""Records the animated demo of docs/stat.md from made-up data: types `ccs stat` at a shell prompt in tmux, goes
through the tabs of its window with the keys a person presses, captures each page with its colours, and saves the
frames as an animated SVG and, when ffmpeg and Chrome (or Chromium) are installed, as a GIF of the same frames and
timing, for places that do not play an animated SVG:

    uv run python demo/stat/record_gif.py               # writes demo/stat/ccs-stat.svg and demo/stat/ccs-stat.gif
    uv run python demo/stat/record_gif.py --out /tmp/x  # somewhere else

It needs tmux, and for the GIF ffmpeg 5.1 or later and Chrome. The data is the screenshots' (render_svg.make_data):
make_demo's 120 days to Dec 2, 2026 and a month of status-line snapshots, seen at 23:30 UTC on Dec 2, 2026, in a
terminal of 110 columns with 24-bit colour and a dark background. The shell starts with an empty environment and a
'$ ' prompt, so nothing of the computer it runs on reaches the frames, and the ccs stat it runs is this checkout's.
It types the command and opens the window; each step presses its keys, waits for the page it opens and captures the
screen (tmux capture-pane -e); then Esc closes the window. The SVG shows the frames one after another with a CSS
animation, which GitHub plays in a README; block characters are drawn as rectangles, so a bar has no seams whatever
the font, with a thin gap between rows.
For the GIF, headless Chrome draws each frame to a PNG and ffmpeg joins them with one palette. Record both again
whenever a screen in them changes: they show the same frames."""

from __future__ import annotations

import argparse
import html
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from render_svg import NOW, make_data  # demo/ is the script's folder, so it is on sys.path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
COLS, ROWS = 110, 50  # the Overview tab, the tallest page below, takes 46 rows; the tabs and the footer 3 more
COMMAND = "ccs stat"  # typed at the prompt: its window opens on the Overview tab
# (keys pressed in the window, what the page then starts with, seconds it shows). The command's typing is shown at the
# end, before the loop starts over with the first page, which is also what a viewer that does not play the animation
# shows.
STEPS = [
    ((), "ccs stat · ", 6.0),  # Overview: tiles, cost per day, a year of activity, projects, models, the verdict
    (("2",), "Habits · ", 5.0),  # strengths and opportunities
    (("3",), "Projects · ", 4.0),  # what each project cost
    (("Enter",), "Project · ", 4.5),  # the costliest one, opened with Enter
    (("Escape", "4"), "Models · ", 4.0),  # back to the tabs: cost by model, kind of agent and effort
    (("5",), "Time · ", 4.5),  # a calendar of the year, prompts by weekday and hour
    (("6",), "Code · ", 4.0),  # lines added and removed per day
]
TYPING = 0.35  # seconds each frame of a command being typed shows, a word more each time
WAIT = 30.0  # seconds at most for a command to finish
CELL_W, CELL_H, FONT = 8.4, 18, 14
GAP = 2  # pixels left blank on top of a cell's block or background, so that rows read apart, as lines of text do
PAD, BAR = 16, 30  # around the screen; the bar with the three dots on top
# The background that the window's dark theme paints, so that the window needs no rectangles of its own background
# (they would show the gaps between rows on its empty lines); the text colour of rich's SVG theme.
BG, FG = "#121212", "#c5c8c6"
FONTS = "Menlo, Monaco, 'DejaVu Sans Mono', Consolas, monospace"
ANSI16 = ["#000000", "#cd3131", "#0dbc79", "#e5e510", "#2472c8", "#bc3fbc", "#11a8cd", "#e5e5e5",
          "#666666", "#f14c4c", "#23d18b", "#f5f543", "#3b8eea", "#d670d6", "#29b8db", "#ffffff"]
SGR = re.compile(r"\x1b\[([0-9;]*)m")
LEFT = "▏▎▍▌▋▊▉█"  # 1 to 8 eighths of a cell, filled from the left
LOWER = "▁▂▃▄▅▆▇"  # 1 to 7 eighths of a cell, filled from the bottom
RIGHT = {"▕": 1, "▐": 4}  # eighths of a cell, filled from the right
SHADES = {"░": 0.25, "▒": 0.5, "▓": 0.75}  # drawn as a full cell this opaque
BLOCKS = set(LEFT) | set(LOWER) | set(RIGHT) | set(SHADES)


@dataclass(frozen=True)
class Pen:
    """The attributes SGR codes set: colours (None: the terminal's own), bold, dim and reverse."""

    fg: str | None = None
    bg: str | None = None
    bold: bool = False
    dim: bool = False
    reverse: bool = False

    def colors(self) -> tuple[str, str]:
        """The colours a cell is drawn in, (text, background), with reverse video applied."""
        fg, bg = self.fg or FG, self.bg or BG
        return (bg, fg) if self.reverse else (fg, bg)


@dataclass(frozen=True)
class Cell:
    char: str  # '' for the second column of a wide character
    pen: Pen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=HERE, help="folder to write ccs-stat.svg and ccs-stat.gif to")
    args = parser.parse_args()
    if shutil.which("tmux") is None:
        sys.exit("record_gif.py needs tmux")
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ccstat-record-") as folder:
        root = Path(folder)
        frames = record(root)
        svg = args.out / "ccs-stat.svg"
        svg.write_text(animated_svg(frames), encoding="utf-8")
        print(f"{len(frames)} frames, {sum(s for _, s in frames):.1f} s -> {svg} ({svg.stat().st_size // 1024} KB)")
        gif = args.out / "ccs-stat.gif"
        reason = make_gif(frames, gif, root / "gif")
        print(f"-> {gif} ({gif.stat().st_size // 1024} KB)" if reason is None else f"no GIF: {reason}")


# --- recording ---


def record(root: Path) -> list[tuple[list[list[Cell]], float]]:
    """Makes the demo's data under `root`, runs STEPS in tmux and returns the frames: (screen, seconds)."""
    make_data(root)
    env = {"HOME": str(root / "home"), "PATH": f"{root / 'bin'}:/usr/bin:/bin", "TERM": "xterm-256color",
           "COLORTERM": "truecolor", "COLORFGBG": "15;0", "LANG": "en_US.UTF-8", "TZ": "UTC",
           "CLAUDE_CONFIG_DIR": str(root / "claude"), "CCSTAT_DATA_DIR": str(root / "data"),
           "XDG_CACHE_HOME": str(root / "cache"), "CCSTAT_NOW": NOW.isoformat(), "PYTHONPATH": str(SRC),
           "PYTHONUTF8": "1", "PS1": "$ ", "BASH_SILENCE_DEPRECATION_WARNING": "1"}
    (root / "home").mkdir()
    (root / "bin").mkdir()
    ccs = root / "bin" / "ccs"  # this checkout's ccs, by the name people type
    ccs.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -m ccs \"$@\"\n", encoding="utf-8")
    ccs.chmod(0o755)
    subprocess.run([str(ccs), "stat", "sync"], env=env, check=True)  # the archive first, so no screen waits for it
    shell = "env -i " + " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()) + " bash --norc --noprofile"
    tmux = ["tmux", "-u", "-L", "ccstat-demo", "-f", "/dev/null"]
    subprocess.run([*tmux, "new-session", "-d", "-s", "demo", "-x", str(COLS), "-y", str(ROWS), shell], check=True)
    try:
        subprocess.run([*tmux, "set-option", "-g", "status", "off"], check=True)  # the pane takes every row
        pane = Pane(tmux)
        pane.wait_for(lambda shown: shown == ["$"], "prompt")
        pane.keys(COMMAND, literal=True)  # its typing is shown at the end, before the loop starts over
        pane.wait_for(lambda shown: shown == [f"$ {COMMAND}"], f"'$ {COMMAND}'")
        pane.keys("Enter")
        frames = []
        for keys, starts, seconds in STEPS:
            for key in keys:  # one at a time: Escape and a key sent at once reach the window as Alt and that key
                pane.keys(key)
                time.sleep(0.3)
            pane.wait_for(lambda shown, starts=starts: any(line.startswith(starts) for line in shown[:3]),
                          f"the page '{starts}'")
            frames.append((pane.capture(), seconds))
        pane.keys("Escape")
        pane.wait_for(lambda shown: bool(shown) and shown[-1].rstrip() == "$", "the prompt after the window")
        pane.clear()
        frames.extend(pane.type(COMMAND))
        return frames
    finally:
        subprocess.run([*tmux, "kill-server"], check=False)


class Pane:
    """The tmux pane the shell runs in."""

    def __init__(self, tmux: list[str]) -> None:
        self.tmux = tmux

    def keys(self, *keys: str, literal: bool = False) -> None:
        subprocess.run([*self.tmux, "send-keys", "-t", "demo", *(["-l"] if literal else []), *keys], check=True)

    def text(self) -> list[str]:
        """The screen's lines as plain text, without the blank ones at the end."""
        out = subprocess.run([*self.tmux, "capture-pane", "-p", "-t", "demo"], check=True, capture_output=True,
                             text=True).stdout
        return out.rstrip("\n").split("\n") if out.strip() else []

    def wait_for(self, done: Callable[[list[str]], bool], what: str) -> None:
        """Waits until the screen's text is `done`, then a moment more for the terminal to settle."""
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            if done(self.text()):
                time.sleep(0.2)
                return
            time.sleep(0.05)
        sys.exit(f"no {what} in {WAIT:.0f} s; the screen:\n" + "\n".join(self.text()))

    def clear(self) -> None:
        """An empty screen with the prompt on top."""
        self.keys("clear", "Enter")
        self.wait_for(lambda shown: shown == ["$"], "empty screen")

    def type(self, command: str) -> list[tuple[list[list[Cell]], float]]:
        """Types `command` a word at a time, a frame after each; the last frame shows a little longer."""
        frames = []
        words = command.split(" ")
        for k, word in enumerate(words):
            self.keys(word if k == 0 else " " + word, literal=True)
            typed = "$ " + " ".join(words[:k + 1])
            self.wait_for(lambda shown, typed=typed: shown == [typed], f"'{typed}'")
            frames.append((self.capture(), TYPING * (2 if k == len(words) - 1 else 1)))
        return frames

    def capture(self) -> list[list[Cell]]:
        """The screen with its colours; -N keeps the spaces at the ends of the lines, which the window paints."""
        out = subprocess.run([*self.tmux, "capture-pane", "-e", "-N", "-p", "-t", "demo"], check=True,
                             capture_output=True, text=True).stdout
        return parse(out)


# --- ANSI screen -> cells ---


def parse(screen: str) -> list[list[Cell]]:
    """The screen as rows of cells, ROWS of them; a wide character takes two cells, the second empty."""
    rows = []
    pen = Pen()
    for line in screen.split("\n")[:ROWS]:
        row: list[Cell] = []
        pos = 0
        for match in [*SGR.finditer(line), None]:
            for char in line[pos:match.start() if match else len(line)]:
                if unicodedata.category(char) == "Cc":
                    continue  # an escape code other than colour: nothing to draw, and no XML may hold it
                row.append(Cell(char, pen))
                if unicodedata.east_asian_width(char) in "WF":
                    row.append(Cell("", pen))
            if match:
                pen = apply(pen, match.group(1))
                pos = match.end()
        rows.append(row)
    return rows + [[] for _ in range(ROWS - len(rows))]


def apply(pen: Pen, params: str) -> Pen:
    """The pen after the SGR codes `params` (as '1;38;2;51;140;237')."""
    codes = [int(p) if p else 0 for p in params.split(";")]
    i = 0
    while i < len(codes):
        c = codes[i]
        if c == 0:
            pen = Pen()
        elif c in (1, 2, 7):
            pen = replace(pen, **{{1: "bold", 2: "dim", 7: "reverse"}[c]: True})
        elif c == 22:
            pen = replace(pen, bold=False, dim=False)
        elif c == 27:
            pen = replace(pen, reverse=False)
        elif 30 <= c <= 37 or 90 <= c <= 97:
            pen = replace(pen, fg=ANSI16[c - 30 if c < 90 else c - 82])
        elif 40 <= c <= 47 or 100 <= c <= 107:
            pen = replace(pen, bg=ANSI16[c - 40 if c < 100 else c - 92])
        elif c in (39, 49):
            pen = replace(pen, **{"fg" if c == 39 else "bg": None})
        elif c in (38, 48) and i + 1 < len(codes):
            color = None
            if codes[i + 1] == 5 and i + 2 < len(codes):
                color, i = xterm256(codes[i + 2]), i + 2
            elif codes[i + 1] == 2 and i + 4 < len(codes):
                color, i = "#{:02x}{:02x}{:02x}".format(*codes[i + 2:i + 5]), i + 4
            pen = replace(pen, **{"fg" if c == 38 else "bg": color})
        i += 1
    return pen


def xterm256(n: int) -> str:
    if n < 16:
        return ANSI16[n]
    if n < 232:
        levels = [0, 95, 135, 175, 215, 255]
        n -= 16
        return f"#{levels[n // 36]:02x}{levels[n // 6 % 6]:02x}{levels[n % 6]:02x}"
    gray = 8 + 10 * (n - 232)
    return f"#{gray:02x}{gray:02x}{gray:02x}"


# --- cells -> SVG ---


def size() -> tuple[float, float]:
    return PAD * 2 + COLS * CELL_W, BAR + PAD * 2 + ROWS * CELL_H


def svg_open(*, rounded: bool) -> str:
    width, height = size()
    corners = ' rx="10"' if rounded else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
            f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="{FONTS}" font-size="{FONT}">'
            "<style>g rect{shape-rendering:crispEdges}</style>"  # no seams between the blocks of a bar
            f'<rect width="100%" height="100%"{corners} fill="{BG}"/>'
            + "".join(f'<circle cx="{PAD + 6 + 20 * k}" cy="{BAR // 2 + 2}" r="6" fill="{c}"/>'
                      for k, c in enumerate(["#ff5f57", "#febc2e", "#28c840"])))


def animated_svg(frames: list[tuple[list[list[Cell]], float]]) -> str:
    """The frames one after another, each shown for its seconds, in a loop; frame 0 where nothing plays."""
    total = sum(seconds for _, seconds in frames)
    css, groups, start = [], [], 0.0
    for i, (rows, seconds) in enumerate(frames):
        a, b = 100 * start / total, 100 * (start + seconds) / total
        css.append(f"#f{i}{{animation-name:k{i}}}@keyframes k{i}{{0%{{visibility:hidden}}"
                   f"{a:.3f}%{{visibility:visible}}{b:.3f}%{{visibility:hidden}}}}")
        groups.append(f'<g class="f" id="f{i}">{draw(rows)}</g>')
        start += seconds
    return (svg_open(rounded=True)
            + f"<style>.f{{visibility:hidden;animation:{total:.1f}s step-end infinite}}#f0{{visibility:visible}}"
            + "".join(css) + "</style>" + "".join(groups) + "</svg>\n")


def still_svg(rows: list[list[Cell]]) -> str:
    """One frame, with square corners, for a PNG."""
    return svg_open(rounded=False) + f"<g>{draw(rows)}</g></svg>\n"


def draw(rows: list[list[Cell]]) -> str:
    """The cells as SVG: a rectangle for each run of a background, block characters as rectangles of their
    share of the cell, and each run of other characters in one style as a text stretched to its cells."""
    parts = []
    for r, row in enumerate(rows):
        top = BAR + PAD + r * CELL_H
        for start, end, bg in runs(row, lambda cell: cell.pen.colors()[1]):
            if bg != BG:
                parts.append(rect(start, top + GAP, (end - start) * CELL_W, CELL_H - GAP, bg))
        for start, end, key in runs(row, mark_key):
            if key[0] == "block":
                parts.extend(blocks(row, start, end, top, key[1]))
            elif key[0] == "text":
                parts.append(text(row, start, end, top, key))
    return "".join(parts)


def runs(row: list[Cell], key: Callable[[Cell], object]) -> list[tuple[int, int, object]]:
    """(start, end, key) for each run of neighbouring cells with the same key; the empty second cell of a wide
    character goes with the first."""
    out: list[tuple[int, int, object]] = []
    for col, cell in enumerate(row):
        k = out[-1][2] if cell.char == "" and out else key(cell)
        if out and out[-1][2] == k and out[-1][1] == col:
            out[-1] = (out[-1][0], col + 1, k)
        else:
            out.append((col, col + 1, k))
    return out


def mark_key(cell: Cell) -> tuple:
    fg, _ = cell.pen.colors()
    if cell.char in BLOCKS:
        return ("block", fg)
    if not cell.char.strip():
        return ("space",)
    wide = unicodedata.east_asian_width(cell.char) in "WF"
    return ("text", fg, cell.pen.bold, cell.pen.dim, wide)


def rect(col: float, top: float, width: float, height: float, fill: str, opacity: float = 1.0) -> str:
    x = PAD + col * CELL_W
    extra = f' fill-opacity="{opacity}"' if opacity < 1 else ""
    return f'<rect x="{x:.1f}" y="{top:.1f}" width="{width:.1f}" height="{height:.1f}" fill="{fill}"{extra}/>'


def blocks(row: list[Cell], start: int, end: int, top: float, fill: str) -> list[str]:
    """The block characters of a run, its full blocks side by side as one rectangle."""
    out = []
    col = start
    while col < end:
        stop = col
        while stop < end and row[stop].char == "█":
            stop += 1
        if stop > col:
            out.append(rect(col, top + GAP, (stop - col) * CELL_W, CELL_H - GAP, fill))
            col = stop
        else:
            out.append(block(row[col].char, col, top, fill))
            col += 1
    return out


def block(char: str, col: int, top: float, fill: str) -> str:
    """A block character as the part of its cell it fills, below the gap on top."""
    height = CELL_H - GAP
    if char in LEFT:
        return rect(col, top + GAP, CELL_W * (LEFT.index(char) + 1) / 8, height, fill)
    if char in LOWER:
        part = height * (LOWER.index(char) + 1) / 8
        return rect(col, top + CELL_H - part, CELL_W, part, fill)
    if char in RIGHT:
        width = CELL_W * RIGHT[char] / 8
        return rect(col + 1 - width / CELL_W, top + GAP, width, height, fill)
    return rect(col, top + GAP, CELL_W, height, fill, SHADES[char])


def text(row: list[Cell], start: int, end: int, top: float, key: tuple) -> str:
    _, fill, bold, dim, wide = key
    chars = "".join(cell.char for cell in row[start:end])
    attrs = f'x="{PAD + start * CELL_W:.1f}" y="{top + CELL_H * 0.75:.1f}" fill="{fill}"'
    if not wide:  # stretched to its cells, so a run lines up with the grid whatever the font's widths
        attrs += f' textLength="{(end - start) * CELL_W:.1f}" lengthAdjust="spacingAndGlyphs"'
    if bold:
        attrs += ' font-weight="bold"'
    if dim:
        attrs += ' opacity="0.6"'
    return f'<text xml:space="preserve" {attrs}>{html.escape(chars, quote=False)}</text>'


# --- frames -> GIF ---


def make_gif(frames: list[tuple[list[list[Cell]], float]], gif: Path, folder: Path) -> str | None:
    """Writes the frames as a GIF with their timing; the reason when it cannot (None when it did)."""
    chrome = find_chrome()
    if shutil.which("ffmpeg") is None or chrome is None:
        return "it needs ffmpeg and Chrome or Chromium (set CHROME to its path if it is elsewhere)"
    folder.mkdir()
    width, height = size()
    listing = ["ffconcat version 1.0"]
    for i, (rows, seconds) in enumerate(frames):
        page, png = folder / f"frame{i:03d}.svg", folder / f"frame{i:03d}.png"
        page.write_text(still_svg(rows), encoding="utf-8")
        subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                        "--no-default-browser-check", f"--user-data-dir={folder / 'chrome'}",
                        "--force-device-scale-factor=1", f"--window-size={width:.0f},{height:.0f}",
                        f"--screenshot={png}", page.as_uri()], check=True, capture_output=True)
        listing += [f"file '{png.name}'", f"duration {seconds}"]
    listing.append(f"file 'frame{len(frames) - 1:03d}.png'")  # without the last file again, its duration is lost
    (folder / "frames.txt").write_text("\n".join(listing) + "\n", encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "frames.txt",
                    "-filter_complex", "split[a][b];[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=none",
                    "-fps_mode", "vfr", "-loop", "0", str(gif.resolve())], cwd=folder, check=True)
    return None


def find_chrome() -> str | None:
    """$CHROME, else Chrome or Chromium on PATH, else in macOS's Applications."""
    candidates = [os.environ.get("CHROME", ""), *(shutil.which(name) or "" for name in (
        "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    return next((c for c in candidates if c and Path(c).is_file()), None)


if __name__ == "__main__":
    main()
