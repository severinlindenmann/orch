"""A terminal screen kept in memory (ORCH-2483): what the program in a pty drew, so it can be read back.

orch's own terminal host (orch.ptyhost, the live terminal on Windows) feeds every byte the helper writes
through this, the way tmux keeps a pane: cells with their colours, the cursor, the modes the program turned
on, an alternate screen and the lines that scrolled off the top. `capture` gives the screen as text (as
`tmux capture-pane -p`, with -e its colour codes), `replay` the bytes that draw it again in a terminal that
joins later. Only what a terminal program really sends is understood; anything else is skipped, never
guessed. Standard library only, no state outside the object."""

from __future__ import annotations

import re
import unicodedata
from collections import deque

BOLD, DIM, ITALIC, UNDER, BLINK, INVERSE, HIDDEN, STRIKE = 1, 2, 4, 8, 16, 32, 64, 128
_ON = {1: BOLD, 2: DIM, 3: ITALIC, 4: UNDER, 5: BLINK, 7: INVERSE, 8: HIDDEN, 9: STRIKE}
_OFF = {21: BOLD, 22: BOLD | DIM, 23: ITALIC, 24: UNDER, 25: BLINK, 27: INVERSE, 28: HIDDEN, 29: STRIKE}
DEFAULT = (None, None, 0)  # (foreground, background, flags); a colour is None, 0-255 or (r, g, b)
BLANK = (" ", DEFAULT)

_TEXT = re.compile(r"[^\x00-\x1f\x7f]+")
_SEQ = re.compile(
    r"\x1b(?:"
    r"\[(?P<pre>[<=>?]?)(?P<par>[0-9;:]*)(?P<mid>[ -/]*)(?P<fin>[@-~])"  # CSI
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC (title, links): nothing to draw
    r"|[PX^_](?:[^\x1b]|\x1b(?!\\))*\x1b\\"  # DCS, SOS, PM, APC
    r"|[()*+#][0-~]"  # character sets, line size
    r"|(?P<esc>[0-OQ-WYZ\\`-~])"  # one-character sequences (not the starts of the ones above)
    r")",
    re.DOTALL,
)
_PARTIAL = re.compile(  # the start of a sequence whose end has not arrived yet
    r"\x1b(?:\[[<=>?]?[0-9;:]*[ -/]*|\][^\x07\x1b]*\x1b?|[PX^_](?:[^\x1b]|\x1b(?!\\))*\x1b?|[()*+#])?",
    re.DOTALL,
)
REST_MAX = 64 * 1024  # an unfinished sequence longer than this is dropped
MODES = {  # private modes a joining terminal must be told about: mode number -> name
    1: "keypad_cursor",
    1000: "mouse_standard",
    1002: "mouse_button",
    1003: "mouse_all",
    1006: "mouse_sgr",
    2004: "bracket_paste",
}


def width(ch: str) -> int:
    """Columns one character takes: 0 for a combining mark or joiner, 2 for a wide one, else 1."""
    o = ord(ch)
    if o < 0x300:
        return 1
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _colour(c, base: int) -> str:
    if isinstance(c, tuple):
        return f"\x1b[{base + 8};2;{c[0]};{c[1]};{c[2]}m"
    if c < 8:
        return f"\x1b[{base + c}m"
    if c < 16:
        return f"\x1b[{base + 60 + c - 8}m"
    return f"\x1b[{base + 8};5;{c}m"


def sgr(attr: tuple) -> str:
    """The codes that turn this style on from the default one (one code per sequence, as tmux writes them)."""
    fg, bg, flags = attr
    out = "".join(f"\x1b[{n}m" for n, bit in _ON.items() if flags & bit)
    if fg is not None:
        out += _colour(fg, 30)
    if bg is not None:
        out += _colour(bg, 40)
    return out


class Row:
    __slots__ = ("cells", "used", "wrapped")

    def __init__(self, cols: int, fill: tuple = BLANK):
        self.cells = [fill] * cols
        self.used = 0  # cells up to here were written (the rest never was)
        self.wrapped = False  # the text goes on in the next row

    def text(self, esc: bool, trailing: bool) -> str:
        cells = self.cells[: self.used] if trailing else self.cells
        if not trailing:
            n = len(cells)
            while n and cells[n - 1][0] in (" ", "") and cells[n - 1][1] == DEFAULT:
                n -= 1
            cells = cells[:n]
        if not esc:
            return "".join(c for c, _ in cells)
        out, cur = [], DEFAULT
        for ch, attr in cells:
            if attr != cur:
                out.append("\x1b[0m" if attr == DEFAULT or cur != DEFAULT else "")
                out.append(sgr(attr))
                cur = attr
            out.append(ch)
        if cur != DEFAULT:
            out.append("\x1b[0m")
        return "".join(out)


class Screen:
    def __init__(self, cols: int = 80, rows: int = 24, history: int = 2000, reply=None):
        self.cols, self.rows = max(1, cols), max(1, rows)
        self.reply = reply  # called with the answer to a question the program asked (where is the cursor)
        self.history: deque[Row] = deque(maxlen=history)
        self._reset()
        self._rest = ""

    def _reset(self) -> None:
        self.lines = [Row(self.cols) for _ in range(self.rows)]
        self.cx = self.cy = 0
        self.attr = DEFAULT
        self.top, self.bottom = 0, self.rows - 1
        self.alt = False
        self.cursor = True
        self.wrap = True
        self.insert = False
        self.keypad = False
        self.modes: set[str] = set()
        self._saved = (0, 0, DEFAULT)
        self._main: tuple | None = None

    # ------------------------------------------------------------ reading

    @property
    def cursor_x(self) -> int:
        return min(self.cx, self.cols - 1)

    def capture(self, esc: bool = False, trailing: bool = False, join: bool = False, back: int = 0) -> str:
        """The visible rows as text, one per line (as `tmux capture-pane -p`): esc keeps the colours,
        trailing the spaces a row was written with, join puts a wrapped line back together, back adds that
        many rows that scrolled off the top (none on an alternate screen)."""
        rows = list(self.lines)
        if back > 0 and not self.alt:
            rows = list(self.history)[-back:] + rows
        out, part = [], ""
        for r in rows:
            if join and r.wrapped:
                part += r.text(esc, True)
                continue
            out.append(part + r.text(esc, trailing or bool(part)))
            part = ""
        if part:
            out.append(part)
        return "".join(ln + "\n" for ln in out)

    def replay(self, back: int = 0) -> str:
        """What a terminal that joins now must draw to show this screen: the rows, the modes, the cursor."""
        lines = self.capture(esc=True, trailing=True, back=back).removesuffix("\n").split("\n")
        out = "\x1b[0m\x1b[H\x1b[2J\x1b[3J" + ("\x1b[?1049h\x1b[H" if self.alt else "")
        out += "\r\n".join(ln + "\x1b[0m" for ln in lines)
        out += "".join(f"\x1b[?{n}h" for n, name in MODES.items() if name in self.modes)
        out += ("\x1b=" if self.keypad else "") + ("\x1b[4h" if self.insert else "")
        out += "" if self.wrap else "\x1b[?7l"
        return (
            out + f"\x1b[{self.cy + 1};{self.cursor_x + 1}H" + ("\x1b[?25h" if self.cursor else "\x1b[?25l")
        )

    # ------------------------------------------------------------ size

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = max(1, cols), max(1, rows)
        for group in (self.lines, self._main[0] if self._main else []):
            for r in group:
                if cols > len(r.cells):
                    r.cells += [BLANK] * (cols - len(r.cells))
                else:
                    del r.cells[cols:]
                    r.used = min(r.used, cols)
        while len(self.lines) > rows:  # shorter: empty rows below the cursor go first, then the top rows
            if self.cy < len(self.lines) - 1 and not self.lines[-1].used:
                self.lines.pop()
            else:
                gone = self.lines.pop(0)
                if not self.alt:
                    self.history.append(gone)
                self.cy = max(0, self.cy - 1)
        while len(self.lines) < rows:
            self.lines.append(Row(cols))
        if self._main:
            main = self._main[0]
            del main[rows:]
            while len(main) < rows:
                main.append(Row(cols))
        self.cols, self.rows = cols, rows
        self.top, self.bottom = 0, rows - 1
        self.cx, self.cy = min(self.cx, cols), min(self.cy, rows - 1)

    # ------------------------------------------------------------ writing

    def feed(self, text: str) -> None:
        buf = self._rest + text
        self._rest = ""
        i, n = 0, len(buf)
        while i < n:
            m = _TEXT.match(buf, i)
            if m:
                self._put(m.group())
                i = m.end()
                continue
            c = buf[i]
            if c != "\x1b":
                self._control(c)
                i += 1
                continue
            m = _SEQ.match(buf, i)
            if m is None:
                if n - i <= REST_MAX and _PARTIAL.fullmatch(buf, i):
                    self._rest = buf[i:]
                    return
                i += 1
                continue
            i = m.end()
            if m.group("fin"):
                self._csi(m.group("pre"), m.group("par"), m.group("mid"), m.group("fin"))
            elif m.group("esc"):
                self._esc(m.group("esc"))

    def _blank(self) -> tuple:
        return BLANK if self.attr[1] is None else (" ", (None, self.attr[1], 0))

    def _put(self, text: str) -> None:
        for ch in text:
            w = width(ch)
            if w == 0:
                if self.cx > 0:
                    row = self.lines[self.cy]
                    at = min(self.cx, self.cols) - 1
                    while at > 0 and row.cells[at][0] == "":
                        at -= 1
                    row.cells[at] = (row.cells[at][0] + ch, row.cells[at][1])
                continue
            if self.cx + w > self.cols:
                if self.wrap:
                    self.lines[self.cy].wrapped = True
                    self._index()
                    self.cx = 0
                else:
                    self.cx = max(0, self.cols - w)
            row = self.lines[self.cy]
            if self.insert:
                row.cells[self.cx : self.cx] = [self._blank()] * w
                del row.cells[self.cols :]
            row.cells[self.cx] = (ch, self.attr)
            if w == 2 and self.cx + 1 < self.cols:
                row.cells[self.cx + 1] = ("", self.attr)
            self.cx += w
            if self.cx > row.used:
                row.used = min(self.cx, self.cols)

    def _control(self, c: str) -> None:
        if c == "\r":
            self.cx = 0
        elif c in "\n\x0b\x0c":
            self.lines[self.cy].wrapped = False
            self._index()
        elif c == "\b":
            self.cx = max(0, min(self.cx, self.cols - 1) - 1)
        elif c == "\t":
            self.cx = min(self.cols - 1, (min(self.cx, self.cols - 1) // 8 + 1) * 8)

    def _index(self) -> None:
        if self.cy == self.bottom:
            self._scroll_up(1)
        elif self.cy < self.rows - 1:
            self.cy += 1

    def _scroll_up(self, n: int) -> None:
        for _ in range(min(n, self.bottom - self.top + 1)):
            gone = self.lines.pop(self.top)
            if self.top == 0 and not self.alt:
                self.history.append(gone)
            self.lines.insert(self.bottom, Row(self.cols, self._blank()))

    def _scroll_down(self, n: int) -> None:
        for _ in range(min(n, self.bottom - self.top + 1)):
            self.lines.pop(self.bottom)
            self.lines.insert(self.top, Row(self.cols, self._blank()))

    def _esc(self, c: str) -> None:
        if c == "7":
            self._saved = (self.cx, self.cy, self.attr)
        elif c == "8":
            self.cx, self.cy, self.attr = self._saved
            self.cy = min(self.cy, self.rows - 1)
        elif c == "D":
            self._index()
        elif c == "E":
            self._index()
            self.cx = 0
        elif c == "M":
            if self.cy == self.top:
                self._scroll_down(1)
            elif self.cy > 0:
                self.cy -= 1
        elif c == "c":
            self._reset()
        elif c in "=>":
            self.keypad = c == "="

    def _erase(self, row: Row, a: int, b: int) -> None:
        blank = self._blank()
        for x in range(max(0, a), min(b, self.cols)):
            row.cells[x] = blank
        if b >= self.cols and blank == BLANK:
            row.used = min(row.used, max(0, a))
            row.wrapped = False
        elif blank != BLANK:
            row.used = max(row.used, min(b, self.cols))

    def _csi(self, pre: str, par: str, mid: str, fin: str) -> None:
        if mid or pre in ("<", "="):
            return
        try:
            nums = [int(p.split(":")[0]) if p.split(":")[0] else 0 for p in par.split(";")] if par else []
        except ValueError:
            return
        n = nums[0] if nums and nums[0] else 1
        cx = min(self.cx, self.cols - 1)
        row = self.lines[self.cy]
        if pre == ">":
            if fin == "c" and self.reply:
                self.reply("\x1b[>0;0;0c")
            return
        if fin in "hl":
            for p in nums:
                self._mode(pre == "?", p, fin == "h")
        elif pre == "?" and fin not in "JK":
            if fin == "n" and nums[:1] == [6] and self.reply:
                self.reply(f"\x1b[?{self.cy + 1};{cx + 1}R")
        elif fin == "m":
            self._sgr(par)
        elif fin == "A":
            self.cy = max(self.top if self.cy >= self.top else 0, self.cy - n)
        elif fin in "Be":
            self.cy = min(self.bottom if self.cy <= self.bottom else self.rows - 1, self.cy + n)
        elif fin in "Ca":
            self.cx = min(self.cols - 1, cx + n)
        elif fin == "D":
            self.cx = max(0, cx - n)
        elif fin == "E":
            self.cy, self.cx = min(self.rows - 1, self.cy + n), 0
        elif fin == "F":
            self.cy, self.cx = max(0, self.cy - n), 0
        elif fin in "G`":
            self.cx = min(self.cols, n) - 1
        elif fin == "d":
            self.cy = min(self.rows, n) - 1
        elif fin in "Hf":
            col = nums[1] if len(nums) > 1 and nums[1] else 1
            self.cy, self.cx = min(self.rows, n) - 1, min(self.cols, col) - 1
        elif fin == "J":
            mode = nums[0] if nums else 0
            if mode == 0:
                self._erase(row, cx, self.cols)
                for r in self.lines[self.cy + 1 :]:
                    self._erase(r, 0, self.cols)
            elif mode == 1:
                for r in self.lines[: self.cy]:
                    self._erase(r, 0, self.cols)
                self._erase(row, 0, cx + 1)
            elif mode == 2:
                for r in self.lines:
                    self._erase(r, 0, self.cols)
            elif mode == 3:
                self.history.clear()
        elif fin == "K":
            mode = nums[0] if nums else 0
            a, b = ((cx, self.cols), (0, cx + 1), (0, self.cols))[mode] if mode in (0, 1, 2) else (0, 0)
            self._erase(row, a, b)
        elif fin == "X":
            self._erase(row, cx, min(self.cols, cx + n))
        elif fin == "@":
            row.cells[cx:cx] = [self._blank()] * min(n, self.cols - cx)
            del row.cells[self.cols :]
            row.used = min(self.cols, max(row.used, cx) + n)
        elif fin == "P":
            n = min(n, self.cols - cx)
            del row.cells[cx : cx + n]
            row.cells += [self._blank()] * n
            row.used = max(cx, row.used - n) if row.used > cx else row.used
        elif fin in "LM" and self.top <= self.cy <= self.bottom:
            top, self.top = self.top, self.cy
            (self._scroll_down if fin == "L" else self._scroll_up_quiet)(n)
            self.top, self.cx = top, 0
        elif fin == "S":
            self._scroll_up(n)
        elif fin == "T":
            self._scroll_down(n)
        elif fin == "r":
            top = n - 1
            bottom = (nums[1] if len(nums) > 1 and nums[1] else self.rows) - 1
            if 0 <= top < bottom < self.rows:
                self.top, self.bottom = top, bottom
            else:
                self.top, self.bottom = 0, self.rows - 1
            self.cx = self.cy = 0
        elif fin == "s":
            self._saved = (self.cx, self.cy, self.attr)
        elif fin == "u":
            self._esc("8")
        elif fin == "b" and cx > 0:
            last = row.cells[cx - 1][0]
            if last:
                self._put(last * min(n, self.cols * self.rows))
        elif fin == "n" and self.reply:
            if nums[:1] == [6]:
                self.reply(f"\x1b[{self.cy + 1};{cx + 1}R")
            elif nums[:1] == [5]:
                self.reply("\x1b[0n")
        elif fin == "c" and self.reply and not (nums and nums[0]):
            self.reply("\x1b[?1;2c")

    def _scroll_up_quiet(self, n: int) -> None:
        """Delete lines at the cursor: the rows go, they are not kept as scrollback."""
        for _ in range(min(n, self.bottom - self.top + 1)):
            self.lines.pop(self.top)
            self.lines.insert(self.bottom, Row(self.cols, self._blank()))

    def _mode(self, private: bool, p: int, on: bool) -> None:
        if not private:
            if p == 4:
                self.insert = on
            return
        if p in MODES:
            (self.modes.add if on else self.modes.discard)(MODES[p])
        elif p == 7:
            self.wrap = on
        elif p == 25:
            self.cursor = on
        elif p in (47, 1047, 1049) and on != self.alt:
            if on:
                self._main = (self.lines, self.cx, self.cy, self.attr, self.top, self.bottom)
                self.lines = [Row(self.cols) for _ in range(self.rows)]
                self.cx = self.cy = 0
                self.top, self.bottom = 0, self.rows - 1
            elif self._main:
                self.lines, self.cx, self.cy, self.attr, self.top, self.bottom = self._main
                self._main = None
                self.cy = min(self.cy, self.rows - 1)
            self.alt = on

    def _sgr(self, par: str) -> None:
        fg, bg, flags = self.attr
        parts = par.split(";") if par else ["0"]
        i = 0
        while i < len(parts):
            sub = parts[i].split(":")
            try:
                p = int(sub[0]) if sub[0] else 0
            except ValueError:
                return
            i += 1
            if p == 0:
                fg, bg, flags = DEFAULT
            elif p in _ON:
                flags |= _ON[p]
            elif p in _OFF:
                flags &= ~_OFF[p]
            elif 30 <= p <= 37:
                fg = p - 30
            elif 40 <= p <= 47:
                bg = p - 40
            elif 90 <= p <= 97:
                fg = p - 90 + 8
            elif 100 <= p <= 107:
                bg = p - 100 + 8
            elif p == 39:
                fg = None
            elif p == 49:
                bg = None
            elif p in (38, 48):
                if len(sub) > 1:  # 38:2::r:g:b or 38:5:n
                    args = [s for s in sub[1:] if s != ""]
                else:
                    kind = parts[i : i + 1]
                    take = 4 if kind == ["2"] else 2 if kind == ["5"] else 0
                    args = parts[i : i + take]
                    i += take
                try:
                    vals = [int(a) for a in args]
                except ValueError:
                    return
                col = None
                if vals[:1] == [5] and len(vals) >= 2 and 0 <= vals[1] <= 255:
                    col = vals[1]
                elif vals[:1] == [2] and len(vals) >= 4:
                    col = tuple(max(0, min(255, v)) for v in vals[-3:])
                if col is not None:
                    if p == 38:
                        fg = col
                    else:
                        bg = col
        self.attr = (fg, bg, flags)
