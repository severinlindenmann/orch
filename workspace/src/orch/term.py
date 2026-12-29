"""Is a person at this terminal? The one place orch asks (never call .isatty() elsewhere).

On Windows `isatty()` is also true for the NUL device, which is what a scheduled task, a CI runner or an
agent tool often gives as stdin: orch would then wait for an answer nobody can type. There a stream counts
only when it is a real console (GetConsoleMode works on its handle)."""

from __future__ import annotations

import contextlib
import sys


def is_terminal(stream) -> bool:
    if stream is None:
        return False
    try:
        if not stream.isatty():
            return False
    except (AttributeError, OSError, ValueError):
        return False
    if sys.platform != "win32":
        return True
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return True  # a stand-in stream (tests) that says it is a terminal
    return _windows_console(fd)


@contextlib.contextmanager
def hidden(stream):
    """While it runs, what is typed or pasted at this terminal is not shown (a key, also one of several lines,
    which getpass cannot take). A stream that is no terminal, or a terminal that refuses, is read as it is."""
    back = None
    if is_terminal(stream):
        with contextlib.suppress(AttributeError, OSError, ValueError, ImportError):
            back = (_windows_echo_off if sys.platform == "win32" else _echo_off)(stream.fileno())
    try:
        yield back is not None
    finally:
        if back is not None:
            back()


def _echo_off(fd: int):
    import termios

    try:
        old = termios.tcgetattr(fd)
        new = termios.tcgetattr(fd)
        new[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSAFLUSH, new)
    except termios.error:
        return None
    return lambda: termios.tcsetattr(fd, termios.TCSADRAIN, old)


def _windows_echo_off(fd: int):
    import ctypes
    import msvcrt

    kernel32, handle, mode = ctypes.windll.kernel32, msvcrt.get_osfhandle(fd), ctypes.c_uint32()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return None
    echo = 0x0004  # ENABLE_ECHO_INPUT
    if not kernel32.SetConsoleMode(handle, mode.value & ~echo):
        return None
    return lambda: kernel32.SetConsoleMode(handle, mode.value)


def _windows_console(fd: int) -> bool:
    import ctypes
    import msvcrt

    try:
        handle = msvcrt.get_osfhandle(fd)
    except OSError:
        return False
    mode = ctypes.c_uint32()
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
