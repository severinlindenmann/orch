"""A person's own terminal on a session of orch's terminal host (ORCH-2483): `orch run attach` on Windows.

The terminal goes raw, shows the session's screen as it is and passes every key on; the window's size follows
this terminal. Ctrl+B then D leaves (as in tmux); the helper keeps running. With watch only (-r) no key and no
size is sent."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading

PREFIX = 0x02  # Ctrl+B
LEAVE = (ord("d"), ord("D"), 0x04)


def split_keys(data: bytes, armed: bool) -> tuple[bytes, bool, bool]:
    """(the bytes to send on, whether Ctrl+B was the last key, whether the person asked to leave). Ctrl+B
    twice sends one Ctrl+B on."""
    out = bytearray()
    for b in data:
        if armed:
            armed = False
            if b in LEAVE:
                return bytes(out), False, True
            out.append(b)  # Ctrl+B Ctrl+B: one Ctrl+B; any other key goes on as it is
        elif b == PREFIX:
            armed = True
        else:
            out.append(b)
    return bytes(out), armed, False


def _raw():
    """Put this terminal into raw mode; returns the call that puts it back."""
    if os.name == "nt":
        import ctypes

        k = ctypes.WinDLL("kernel32")
        k.GetStdHandle.restype = ctypes.c_void_p
        k.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        k.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        hin, hout = k.GetStdHandle(-10), k.GetStdHandle(-11)
        old_in, old_out = ctypes.c_ulong(), ctypes.c_ulong()
        k.GetConsoleMode(hin, ctypes.byref(old_in))
        k.GetConsoleMode(hout, ctypes.byref(old_out))
        k.SetConsoleMode(hin, 0x0200)  # ENABLE_VIRTUAL_TERMINAL_INPUT only: no echo, no line input, no Ctrl+C
        k.SetConsoleMode(hout, old_out.value | 0x0004 | 0x0008)  # VT processing, no automatic new line

        def back() -> None:
            k.SetConsoleMode(hin, old_in.value)
            k.SetConsoleMode(hout, old_out.value)

        return back
    import termios
    import tty

    old = termios.tcgetattr(0)
    tty.setraw(0)
    return lambda: termios.tcsetattr(0, termios.TCSADRAIN, old)


def attach(conn, target: str | None, ro: bool, relay) -> int:
    from orch import term

    if not (term.is_terminal(sys.stdin) and term.is_terminal(sys.stdout)):
        sys.stderr.write("Opening a live session needs a terminal.\n")
        return 1
    size = shutil.get_terminal_size()
    conn.send_bytes(json.dumps({"attach": target, "ro": ro, "size": [size.columns, size.lines]}).encode())
    out = sys.stdout.buffer
    back = _raw()
    done = threading.Event()

    def keys() -> None:
        armed, last = False, (size.columns, size.lines)
        try:
            while not done.is_set():
                data = os.read(0, 4096)
                if not data:
                    break
                now = shutil.get_terminal_size()
                if (now.columns, now.lines) != last and not ro:
                    last = (now.columns, now.lines)
                    conn.send_bytes(b"r" + json.dumps(list(last)).encode())
                data, armed, leave = split_keys(data, armed)
                if data and not ro:
                    conn.send_bytes(b"i" + data)
                if leave:
                    conn.send_bytes(b"q")
                    break
        except (OSError, ValueError):
            pass

    out.write(b"\x1b[?1049h")
    threading.Thread(target=keys, daemon=True).start()
    try:
        rc = relay(conn, out)
    finally:
        done.set()
        out.write(b"\x1b[0m\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?2004l\x1b[?25h\x1b[?1049l")
        out.flush()
        back()
    return rc
