"""Make the README demo as a GIF: the frames of demo/ccs.svg, each for as long as the SVG shows it, for places that do
not play an animated SVG, such as Telegram.

    python demo/gif.py               # after demo/record.py; writes demo/ccs.gif

Needs Google Chrome or Chromium (CHROME=path picks one) and ffmpeg 5.1 or later. Each frame of the SVG becomes an SVG
of its own, Chrome takes its picture, and ffmpeg joins the pictures in one palette made from all of them, so a colour
stays the same from frame to frame.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from record import BG

HERE = Path(__file__).resolve().parent
CHROMES = ["google-chrome", "chromium", "chromium-browser",
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
# How record.py's SVG shows frame N: from A% of the animation to B%
KEYFRAME = re.compile(r"@keyframes k(\d+)\{0%\{visibility:hidden\}([\d.]+)%\{visibility:visible\}([\d.]+)%")
# One palette from all the frames, without dithering, which would make the flat colours of a terminal grainy
PALETTE = "split[a][b];[a]palettegen=max_colors=128:stats_mode=full[p];[b][p]paletteuse=dither=none"


def main() -> None:
    svg_path = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "ccs.svg"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "ccs.gif"
    chrome = next(filter(None, (shutil.which(c) for c in [os.environ.get("CHROME")] + CHROMES if c)), None)
    if not chrome or not shutil.which("ffmpeg"):
        sys.exit("demo/gif.py needs Google Chrome or Chromium (CHROME=path) and ffmpeg")
    svg = svg_path.read_text()
    width, height = (int(n) for n in re.search(r'<svg[^>]* width="(\d+)" height="(\d+)"', svg).groups())
    total = float(re.search(r"animation:([\d.]+)s", svg).group(1))
    with tempfile.TemporaryDirectory() as tmp:
        frames = stills(svg, Path(tmp))
        for name, _ in frames:
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                            f"--window-size={width},{height}", "--force-device-scale-factor=1",
                            f"--default-background-color={BG.lstrip('#')}ff",  # the corners round the window
                            f"--screenshot={tmp}/{name}.png", f"file://{tmp}/{name}.svg"],
                           check=True, capture_output=True)
        lines = []
        for name, (start, end) in frames:
            lines += [f"file '{name}.png'", f"duration {total * (end - start) / 100:.3f}"]
        lines.append(f"file '{frames[-1][0]}.png'")  # ffmpeg keeps the last duration only with the file once more
        (Path(tmp) / "list.txt").write_text("\n".join(lines) + "\n")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{tmp}/list.txt",
                        "-fps_mode", "vfr", "-vf", PALETTE, "-loop", "0", str(out)], check=True)
    print(f"{len(frames)} frames -> {out} ({out.stat().st_size // 1024} KB)")


def stills(svg: str, folder: Path) -> list:
    """An SVG for each frame of the animation that shows only that frame, as (name, (start %, end %)) in order."""
    style = re.search(r"<style>.*?</style>", svg, re.DOTALL).group(0)
    frames = []
    for n, start, end in KEYFRAME.findall(style):
        name = f"f{int(n):03d}"
        (folder / f"{name}.svg").write_text(
            svg.replace(style, f"<style>.f{{visibility:hidden}}#f{n}{{visibility:visible}}</style>"))
        frames.append((name, (float(start), float(end))))
    return frames


if __name__ == "__main__":
    main()
