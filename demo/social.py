"""Make the repository's social preview, the picture a link to it shows in a chat: the list of `ccs` and, over it, the
board of `ccs stat`, both on made-up data.

    uv run python demo/social.py     # after demo/record.py; writes demo/social-preview.png

Needs Google Chrome or Chromium (CHROME=path picks one). The list is the first frame of demo/ccs.svg, the board the
Overview page of the one demo/stat/gif.py takes its pictures of. GitHub has no API for the preview: upload the file by
hand in the repository's Settings, General, Social preview (at most 1 MB).
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from gif import CHROMES, stills
from record import FG

HERE = Path(__file__).resolve().parent
WIDTH, HEIGHT, SCALE = 1280, 640, 2  # GitHub's size for a preview, and the picture's pixels for each of its pixels
PAGE = """<!doctype html><meta charset="utf-8"><style>
body {{ margin: 0; width: {width}px; height: {height}px; overflow: hidden; position: relative; color: {fg};
  background: linear-gradient(135deg, #1b1c24, #262838); font-family: -apple-system, "Helvetica Neue", sans-serif }}
h1 {{ position: absolute; left: 56px; top: 40px; margin: 0; font-size: 46px; line-height: 56px; color: #fff }}
p {{ position: absolute; left: 56px; top: 100px; margin: 0; font-size: 22px; line-height: 30px; color: #868b96 }}
.window {{ position: absolute; overflow: hidden; border-radius: 10px; box-shadow: 0 16px 48px #000a, 0 0 0 1px #fff2 }}
.list {{ left: 56px; top: 160px; width: 1168px; height: 510px }}
.list img {{ width: 1168px; display: block }}
.board {{ left: 640px; top: 312px; width: 600px; height: 417px }}
.board iframe {{ border: 0; width: 1440px; height: 1000px; transform: scale(.4167); transform-origin: 0 0 }}
</style>
<h1>claude-code-sessions</h1>
<p>Find and resume any Claude Code session, from any project. See where your usage goes.</p>
<div class="window list"><img src="{list}"></div>
<div class="window board"><iframe src="{board}#overview"></iframe></div>
"""


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "social-preview.png"
    chrome = next(filter(None, (shutil.which(c) for c in [os.environ.get("CHROME")] + CHROMES if c)), None)
    if not chrome:
        sys.exit("demo/social.py needs Google Chrome or Chromium (CHROME=path)")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        first = stills((HERE / "ccs.svg").read_text(), folder)[0][0]
        board = stat_gif().board(folder)
        page = folder / "page.html"
        page.write_text(PAGE.format(width=WIDTH, height=HEIGHT, fg=FG, list=f"{first}.svg", board=board.as_uri()))
        subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        f"--window-size={WIDTH},{HEIGHT}", f"--force-device-scale-factor={SCALE}",
                        "--blink-settings=preferredColorScheme=0",  # the board in its dark theme
                        f"--screenshot={out.resolve()}", page.as_uri()], check=True, capture_output=True)
    print(f"{out} ({out.stat().st_size // 1024} KB)")


def stat_gif():
    """demo/stat/gif.py, loaded by its path: its name is this folder's gif.py's too, and `stat` is Python's own."""
    spec = importlib.util.spec_from_file_location("stat_gif", HERE / "stat" / "gif.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    main()
