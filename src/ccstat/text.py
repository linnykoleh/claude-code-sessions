"""Text from Claude Code's transcripts, made safe to print. Titles, project paths, model ids and the names of tools,
agents and commands come from transcripts, and a transcript can carry text that a repository or a web page put
there: an escape character in a title would send the terminal a sequence (set its title, clear the screen), and a
bidi control would reorder what the terminal shows. clean() turns each such character into a harmless one."""

from __future__ import annotations

REPLACEMENT = "\ufffd"
_SPACED = "\t\n\r"  # whitespace: a space keeps the words apart without breaking a line or a column
_BIDI = (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))  # Unicode's Bidi_Control set
_CONTROLS = (*range(0x20), 0x7F, *range(0x80, 0xA0), *_BIDI)  # C0, DEL, C1 and the bidi controls
_TABLE = {code: " " if chr(code) in _SPACED else REPLACEMENT for code in _CONTROLS}


def clean(value: str | None) -> str | None:
    """`value` with tabs, newlines and carriage returns as spaces, and every other control character (C0, DEL, C1)
    and bidi control (U+061C, U+200E, U+200F, U+202A–U+202E, U+2066–U+2069) as U+FFFD; None stays None. Each
    character is replaced by one, so the text keeps its length. Every character replaced is one that
    str.isprintable() rejects, so a printable string, the usual case, is checked in one pass and returned as it is."""
    if value is None or value.isprintable():
        return value
    return value.translate(_TABLE)
