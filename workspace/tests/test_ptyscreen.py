"""The in-memory terminal screen of orch's own terminal host (ORCH-2483): what a program drew is read back
the way `tmux capture-pane` gives it, so everything that reads a helper's screen works on Windows too."""

from pathlib import Path

import pytest

from orch import runs_live
from orch.ptyscreen import Screen


def test_text_cursor_and_new_lines():
    s = Screen(20, 5)
    s.feed("hello\r\nworld")
    assert s.capture() == "hello\nworld\n\n\n\n"
    assert (s.cursor_x, s.cy) == (5, 1)


def test_a_sequence_cut_in_two_parts_is_still_one():
    s = Screen(20, 3)
    s.feed("a\x1b[3")
    s.feed("1mred\x1b[0m\x1b]0;a title")
    s.feed("\x07!")
    assert s.capture() == "ared!\n\n\n"
    assert s.capture(esc=True).split("\n")[0] == "a\x1b[31mred\x1b[0m!"


def test_colours_come_back_one_code_per_sequence():
    s = Screen(40, 2)
    s.feed("\x1b[1;38;5;208mA\x1b[0;48;2;1;2;3mB\x1b[m \x1b[92mC")
    row = s.capture(esc=True).split("\n")[0]
    assert row == "\x1b[1m\x1b[38;5;208mA\x1b[0m\x1b[48;2;1;2;3mB\x1b[0m \x1b[92mC\x1b[0m"


FIX = Path(__file__).parent / "fixtures" / "claude_prompt"


@pytest.mark.parametrize(
    "name",
    ["placeholder", "after-turn", "placeholder-2.1.325", "placeholder-N", "typed", "typed-N", "typed-home"],
)
def test_a_real_tool_screen_reads_the_same_through_this_screen(name):
    """Captures of the real tool (tmux capture-pane -e): drawn on this screen and read back, core's rule
    for "the prompt box is empty" (runs_live._box_text, the invariant of fb18) gives the same verdict as on
    tmux's own capture. So orch types its notice on Windows exactly when it would on a Mac."""
    raw = (FIX / f"{name}.raw").read_text(encoding="utf-8").removesuffix("\n")
    cx, cy = (int(x) for x in (FIX / f"{name}.cursor").read_text().split())
    rows = raw.split("\n")
    s = Screen(max(len(runs_live._ANSI.sub("", r)) for r in rows) + 2, len(rows))
    s.feed("\r\n".join(rows) + f"\x1b[{cy + 1};{cx + 1}H")
    mine = s.capture(esc=True, trailing=True).removesuffix("\n")
    plain = runs_live._ANSI.sub("", raw)
    want = runs_live._box_text(plain, cy, cx, raw)
    got = runs_live._box_text(runs_live._ANSI.sub("", mine), s.cy, s.cursor_x, mine)
    assert (got == "") == (want == ""), (name, want, got)
    assert want == "" or got == want


def test_erase_move_and_overwrite():
    s = Screen(10, 3)
    s.feed("abcdefghij\x1b[1;4H\x1b[K")
    assert s.capture().split("\n")[0] == "abc"
    s.feed("\x1b[2;1Hxyz\x1b[1;1H\x1b[2J")
    assert s.capture() == "\n\n\n"


def test_long_text_wraps_and_join_puts_it_back():
    s = Screen(5, 3)
    s.feed("abcdefgh")
    assert s.capture() == "abcde\nfgh\n\n"
    assert s.capture(join=True) == "abcdefgh\n\n"


def test_rows_that_scroll_off_are_kept_as_history():
    s = Screen(10, 2)
    s.feed("one\r\ntwo\r\nthree")
    assert s.capture() == "two\nthree\n"
    assert s.capture(back=5) == "one\ntwo\nthree\n"


def test_alternate_screen_and_back():
    s = Screen(10, 2)
    s.feed("main\x1b[?1049hfull")
    assert s.alt and s.capture() == "full\n\n"
    assert s.capture(back=5) == "full\n\n"  # an alternate screen has no history of its own
    s.feed("\x1b[?1049l")
    assert not s.alt and s.capture() == "main\n\n"


def test_scroll_region_insert_and_delete_lines():
    s = Screen(5, 4)
    s.feed("a\r\nb\r\nc\r\nd\x1b[2;3r\x1b[2;1H\x1b[M")
    assert s.capture() == "a\nc\n\nd\n"
    s.feed("\x1b[L")
    assert s.capture() == "a\n\nc\nd\n"


def test_wide_and_combining_characters_take_their_columns():
    s = Screen(10, 1)
    s.feed("日本éx")
    assert s.capture() == "日本éx\n"
    assert s.cursor_x == 6


def test_modes_and_replay_for_a_page_that_joins_later():
    s = Screen(10, 2)
    s.feed("hi\x1b[?2004h\x1b[?25l\x1b[?1h")
    assert s.modes == {"bracket_paste", "keypad_cursor"} and not s.cursor
    again = Screen(10, 2)
    again.feed(s.replay())
    assert again.capture() == s.capture() and again.modes == s.modes and not again.cursor
    assert (again.cursor_x, again.cy) == (s.cursor_x, s.cy)


def test_a_smaller_and_a_larger_size():
    s = Screen(10, 3)
    s.feed("one\r\ntwo\r\nthree")
    s.resize(4, 2)
    assert s.capture() == "two\nthre\n" and s.cy == 1
    s.resize(12, 4)
    assert s.capture() == "two\nthre\n\n\n"
    s.feed("\x1b[4;12H!")  # the new corner can be written
    assert s.capture().split("\n")[3].endswith("!")


def test_a_question_about_the_cursor_is_answered():
    said = []
    s = Screen(10, 3, reply=said.append)
    s.feed("ab\x1b[6n\x1b[c")
    assert said == ["\x1b[1;3R", "\x1b[?1;2c"]


def test_unknown_or_broken_input_never_raises():
    s = Screen(8, 2)
    s.feed("\x1b[999;999H\x1b[?9001h\x1b[>4;2m\x1b[1 q\x1bPjunk\x1b\\\x1b[38;5mX\x1b[;;;mY\x00\x7f\x1b")
    assert "X" in s.capture() and "Y" in s.capture()
    s.feed("[99999Z\x1b[r\x1b[100S\x1b[100T\x1b[100@\x1b[100P\x1b[100X\x1b[5b\x1b[100L\x1b[100M")
    assert len(s.capture().split("\n")) == 3 and all(len(r.cells) == 8 for r in s.lines)
