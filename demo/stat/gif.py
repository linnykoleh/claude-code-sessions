"""Make the GIF of the board of `ccs stat` for the README: its pages on made-up data, in the dark theme and then the
light one, each a few seconds, with a short fade between them.

    python demo/stat/gif.py          # writes demo/stat/board.gif

Needs Google Chrome or Chromium (CHROME=path picks one) and ffmpeg 5.1 or later. The made-up data is demo/stat/
make_demo.py's, as of its own day, so the GIF comes out the same each time. Chrome takes a picture of each page (the
page reads its name after '#', and Chrome's preferred colour scheme picks the theme, as Auto follows the system), and
ffmpeg fades one picture into the next and makes one palette of them all.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHROMES = ["google-chrome", "chromium", "chromium-browser",
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
TODAY = date(2026, 12, 2)  # make_demo's day
WIDTH, HEIGHT, SHOWN = 1440, 1000, 1200  # the window, and the width of the GIF
FADE = 0.5  # seconds
FRAMES = [  # page, theme, seconds on screen
    ("overview", "dark", 3.5), ("projects", "dark", 2.5), ("usage", "dark", 3.0), ("insights", "dark", 3.0),
    ("overview", "light", 3.0), ("usage", "light", 3.0),
]
SCHEME = {"dark": 0, "light": 1}  # Blink's preferredColorScheme


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "board.gif"
    chrome = next(filter(None, (shutil.which(c) for c in [os.environ.get("CHROME")] + CHROMES if c)), None)
    if not chrome or not shutil.which("ffmpeg"):
        sys.exit("demo/stat/gif.py needs Google Chrome or Chromium (CHROME=path) and ffmpeg")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        page = board(folder)
        for n, (name, theme, _) in enumerate(FRAMES):
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                            f"--window-size={WIDTH},{HEIGHT}", "--force-device-scale-factor=1",
                            f"--blink-settings=preferredColorScheme={SCHEME[theme]}",
                            f"--screenshot={folder}/{n}.png", f"{page.as_uri()}#{name}"],
                           check=True, capture_output=True)
        inputs: list[str] = []
        for n, (_, _, seconds) in enumerate(FRAMES):
            inputs += ["-loop", "1", "-t", f"{seconds:.2f}", "-i", f"{folder}/{n}.png"]
        steps, offset, last = [], 0.0, "0:v"
        for n in range(1, len(FRAMES)):
            offset += FRAMES[n - 1][2] - FADE
            steps.append(f"[{last}][{n}:v]xfade=transition=fade:duration={FADE}:offset={offset:.2f}[f{n}]")
            last = f"f{n}"
        graph = ";".join(steps) + (f";[{last}]fps=12,scale={SHOWN}:-1:flags=lanczos,split[a][b];"
                                   "[a]palettegen=max_colors=256:stats_mode=full[p];[b][p]paletteuse=dither=none")
        subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-loop", "0", str(out)],
                       check=True)
    print(f"{len(FRAMES)} pages -> {out} ({out.stat().st_size // 1024} KB)")


def board(folder: Path) -> Path:
    """The board of make_demo's data, written in `folder` as `ccs stat --no-open` writes it, as of make_demo's day."""
    sys.path.insert(0, str(HERE))
    from make_demo import make_demo

    make_demo(folder / "claude", today=TODAY, priced_cost_state=True)
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(folder / "claude"), "CCSTAT_DATA_DIR": str(folder / "data"),
           "XDG_CACHE_HOME": str(folder / "cache"), "CCSTAT_NOW": f"{TODAY.isoformat()}T18:00:00+00:00"}
    subprocess.run([sys.executable, "-m", "ccs", "stat", "--no-open", "--tz", "UTC"], env=env, cwd=ROOT, check=True,
                   capture_output=True)
    return folder / "cache" / "ccstat" / "ccstat-board.html"


if __name__ == "__main__":
    main()
