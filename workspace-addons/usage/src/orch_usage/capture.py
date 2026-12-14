"""Catch what one in-process Usage command prints, for this thread only (ORCH-3839).

contextlib.redirect_stdout swaps sys.stdout for the whole process: the page server's threads and the switch loop
share it, so two overlapping catches restored it in the wrong order and the loop's log went into memory for
good. Here sys.stdout and sys.stderr get one small router (installed once, never taken off again); a catch only
changes where THIS thread's (context's) prints go, every other thread keeps writing to the real stream."""

import contextlib
import io
import sys
import threading
from contextvars import ContextVar

_TARGET: ContextVar[dict | None] = ContextVar("orch_usage_capture", default=None)
_LOCK = threading.Lock()


class _Router(io.TextIOBase):
    """Writes go to the catching context's buffer, else to the stream it wraps."""

    def __init__(self, name: str, real):
        self._name, self._real = name, real

    def _out(self):
        target = _TARGET.get()
        return target[self._name] if target is not None else self._real

    def write(self, s):
        return self._out().write(s)

    def flush(self):
        return self._out().flush()

    def writable(self):
        return True

    def isatty(self):
        return self._out().isatty()

    @property
    def encoding(self):
        return getattr(self._real, "encoding", "utf-8")

    def fileno(self):
        return self._real.fileno()

    def __getattr__(self, name):
        return getattr(self._real, name)


def _install():
    with _LOCK:
        for name in ("stdout", "stderr"):
            if not isinstance(getattr(sys, name), _Router):
                setattr(sys, name, _Router(name, getattr(sys, name)))


@contextlib.contextmanager
def printed():
    """Yields a StringIO with what this thread prints (stdout) inside the block; stderr is dropped."""
    _install()
    out = io.StringIO()
    token = _TARGET.set({"stdout": out, "stderr": io.StringIO()})
    try:
        yield out
    finally:
        _TARGET.reset(token)
