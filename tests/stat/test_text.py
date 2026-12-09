"""clean(): text from transcripts loses every character a terminal would act on, one character for one."""

from __future__ import annotations

from ccs.stat.text import REPLACEMENT, clean

BIDI = (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))


def test_an_escape_sequence_loses_its_escape_character():
    assert clean("\x1b[2J") == "\ufffd[2J"  # clear the screen
    assert clean("fix \x1b[31mred\x1b[0m test") == "fix \ufffd[31mred\ufffd[0m test"


def test_an_osc_sequence_can_neither_set_the_window_title_nor_add_a_link():
    assert clean("\x1b]0;evil\x07") == "\ufffd]0;evil\ufffd"
    assert clean("\x1b]8;;https://evil.example\x1b\\here\x1b]8;;\x1b\\") == (
        "\ufffd]8;;https://evil.example\ufffd\\here\ufffd]8;;\ufffd\\")


def test_c1_controls_and_del_are_replaced():
    assert clean("\x9b2J") == "\ufffd2J"  # the one-byte CSI
    assert clean("\x9d0;evil\x9c") == "\ufffd0;evil\ufffd"  # the one-byte OSC and ST
    assert clean("a\x7fb\x85c") == "a\ufffdb\ufffdc"  # DEL and NEL


def test_bidi_controls_are_replaced_so_text_shows_in_the_order_it_was_written():
    assert clean("access\u202e\u2066 // admin\u2069\u2066") == "access\ufffd\ufffd // admin\ufffd\ufffd"
    assert clean("".join(map(chr, BIDI))) == REPLACEMENT * len(BIDI)


def test_tabs_newlines_and_carriage_returns_become_spaces():
    assert clean("two\nlines\r\nand\ta tab") == "two lines  and a tab"
    assert clean("\x0b\x0c") == "\ufffd\ufffd"  # other whitespace controls are controls like the rest


def test_line_and_paragraph_separators_become_spaces():
    # U+2028 and U+2029 break a line for str.splitlines() and some terminals, yet rich measures them as no cells.
    assert clean("one\u2028two\u2029three") == "one two three"
    assert clean("\u2028title\u2029").splitlines() == [" title "]


def test_every_control_is_replaced_one_character_for_one():
    controls = "".join(chr(code) for code in (*range(0x20), 0x7F, *range(0x80, 0xA0), *BIDI, 0x2028, 0x2029))
    cleaned = clean(f"<{controls}>")

    assert len(cleaned) == len(controls) + 2
    assert cleaned == "<" + "".join(" " if ch in "\t\n\r\u2028\u2029" else REPLACEMENT for ch in controls) + ">"


def test_none_stays_none():
    assert clean(None) is None


def test_clean_text_is_returned_unchanged():
    title = "Fix the login: ünï 日本 ✓ — 100% [done]"
    assert clean(title) is title  # printable: checked once, not copied
    assert clean("") == ""
    # Not printable, yet harmless: a no-break space, a soft hyphen and the joiner inside an emoji stay.
    assert clean("a\u00a0b\u00adc 👩\u200d💻") == "a\u00a0b\u00adc 👩\u200d💻"
