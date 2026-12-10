"""The board's page: board.html beside this module, with the data of metrics.board in it as JSON. The page loads
nothing: its one style sheet and one script are admitted by their hashes in its Content-Security-Policy, and the
data is a JSON block, which runs nothing. Every text from the archive reaches the page through the script's
textContent, never as markup."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).with_name("board.html")


def render_board(data: dict[str, Any]) -> str:
    page = TEMPLATE.read_text(encoding="utf-8")
    # '<' as <, so no text can end the block (</script>) or open a comment in it
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    csp = "default-src 'none'; " + "; ".join(
        f"{kind}-src 'sha256-{_hash(body)}'"
        for kind, body in (("style", _inline(page, "style")), ("script", _inline(page, "script"))))
    return page.replace("{{CSP}}", csp).replace("{{DATA}}", blob)


def _inline(page: str, tag: str) -> str:
    """The text of the page's one <style>, or of its one <script> that runs."""
    (body,) = re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.DOTALL)
    return body


def _hash(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
