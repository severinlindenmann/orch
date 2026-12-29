"""`orch start` never waits without end (ORCH-6675: on a slow Windows computer it sat for minutes while the
dashboard was already up, and said nothing).

Some waits have no limit of their own (a named pipe, a file on a stalled disk, a program that keeps another's
output open), so the command as a whole is watched: each step gets LIMIT seconds. A step that takes longer
ends the command with a plain message, and where it waited is written to .orch/run/start-stuck.log. What
already started keeps running. Armed only by the command itself: the same start inside a server is not
watched."""

from __future__ import annotations

import contextlib
import faulthandler
import json
import os
import sys
import threading
from pathlib import Path

# above every limit inside a step: 180 s for the services lock, 60 s for one add-on's start
LIMIT = 240.0
SAY_LIMIT = 10.0  # for writing the message and the note

_lock = threading.Lock()
_watch: dict | None = None  # {"root", "json", "step", "timer"} while a start is watched


def step(name: str) -> None:
    """The start goes on to `name` (plain words): its time begins now. Nothing watched: does nothing."""
    with _lock:
        if _watch is None:
            return
        _watch["step"] = name
        _restart()


@contextlib.contextmanager
def armed(root: Path, as_json: bool):
    global _watch
    with _lock:
        _watch = {"root": Path(root), "json": as_json, "step": "getting ready", "timer": None}
        _restart()
    try:
        yield
    finally:
        with _lock:
            _watch["timer"].cancel()
            _watch = None


def _restart() -> None:
    if _watch["timer"] is not None:
        _watch["timer"].cancel()
    timer = threading.Timer(LIMIT, lambda: _fire(timer))
    timer.daemon = True
    _watch["timer"] = timer
    timer.start()


def _fire(timer: threading.Timer) -> None:
    with _lock:
        if _watch is not None and _watch["timer"] is timer:  # not one a step or the end has just replaced
            _give_up(_watch["root"], _watch["step"], _watch["json"])


def _took(seconds: float) -> str:
    return f"{round(seconds / 60)} minutes" if seconds >= 60 else f"{seconds:g} seconds"


def _give_up(root: Path, name: str, as_json: bool) -> None:
    """Say why and end the process. Written straight to the file descriptors: the waiting thread may hold
    Python's own lock on stdout."""
    # a full pipe or a paused console window can block the words below: the command ends all the same
    last = threading.Timer(SAY_LIMIT, os._exit, (2,))
    last.daemon = True
    last.start()
    note = root / ".orch" / "run" / "start-stuck.log"
    saved = False
    with contextlib.suppress(OSError):
        note.parent.mkdir(parents=True, exist_ok=True)
        with open(note, "w", encoding="utf-8") as f:
            f.write(f"orch start gave up while {name}. Where every thread was:\n")
            f.flush()
            faulthandler.dump_traceback(file=f, all_threads=True)
        saved = True
    text = (
        f"orch start gave up: {name} did not finish within {_took(LIMIT)}."
        " What already started keeps running. See what runs with: orch status. Then run orch start again."
        + (f" Where it waited: {note}" if saved else "")
    )
    with contextlib.suppress(OSError):
        if as_json:
            os.write(1, (json.dumps({"error": text}, ensure_ascii=False) + "\n").encode("utf-8"))
        os.write(2, f"Refused: {text}\n".encode(sys.getfilesystemencoding(), "replace"))
    os._exit(2)
