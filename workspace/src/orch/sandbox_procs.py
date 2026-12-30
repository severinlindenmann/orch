"""The programs a limited helper leaves behind on a Mac (ORCH-6766). One that starts a session of its own
leaves the helper's process group, and once its parent ended the process tree does not name it either. It does
keep the helper's sandbox profile, so every run's profile carries a mark: two empty files in the orch home, of
which a program in it may read `yes` and not `no`. macOS answers that for any process (sandbox_check); a
program without a sandbox may read both, one of another sandbox not both that way.

A mark stays in `sandbox-procs/<id>/` until no program carries it, with the orch process that made it. `end`
ends the programs of one mark; `sweep` those of every run that is over: its helper ended, or its orch process
is gone (stopped, crashed). In the second case the helper itself may still work: it ends too, as its way to
the network went with that process. When nobody can tell whether something is left, that is an error, never
"nothing", and the mark stays. Linux ends all of them with the helper's process space (sandbox_linux): nothing
here does anything there."""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import secrets
import shutil
import signal
import sys
import time
from pathlib import Path

FOLDER = "sandbox-procs"
_PATH_FILTER = 1  # SANDBOX_FILTER_PATH
CLEAN = 2  # looks in a row that must find nothing
_AHEAD = 500  # process numbers `_chase` asks about, from the newest on


def _home() -> Path:
    from orch import addons

    return addons.home() / FOLDER


def _check():
    """macOS's own question "may this process read that file?"; OSError where it cannot be asked."""
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        f = lib.sandbox_check
        quiet = ctypes.c_int.in_dll(lib, "SANDBOX_CHECK_NO_REPORT").value
    except (AttributeError, ValueError) as e:
        raise OSError("orch cannot limit helpers here: this macOS has no sandbox_check.") from e
    f.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]  # the path after them is a variable argument
    f.restype = ctypes.c_int
    return lambda pid, path: f(pid, b"file-read-data", _PATH_FILTER | quiet, ctypes.c_char_p(path))


def mark(root: Path, tid: str, run: str) -> Path:
    """A new mark for a helper process about to start: its folder, with `yes` and `no` in it."""
    from orch import runs

    _check()  # refused before anything starts, not when its programs should end
    folder = _home() / secrets.token_hex(16)
    folder.mkdir(parents=True, mode=0o700)
    for name in ("yes", "no"):
        (folder / name).touch(mode=0o600)
    of = {"root": str(Path(root).resolve()), "ticket": tid, "run": run}
    of |= {"pid": os.getpid(), "pid_started": runs.pid_started(os.getpid())}
    _note(folder, of)
    return folder


def rules(folder: Path) -> str:
    """The mark's lines of the profile; they come last, so nothing else decides about these two files."""
    from orch import sandbox_macos

    yes, no = (sandbox_macos._q(sandbox_macos._real(folder / n)) for n in ("yes", "no"))
    return f"(allow file-read* file-read-data (literal {yes}))\n(deny file-read-data (literal {no}))\n"


def _asks(folder: Path):
    """Does this process carry the mark? False for one that is gone."""
    may = _check()
    for n in ("yes", "no"):
        (folder / n).touch(mode=0o600)  # about a file that is not there macOS says no for every program
    yes, no = (os.fsencode(os.path.realpath(folder / n)) for n in ("yes", "no"))
    return lambda pid: may(pid, yes) == 0 and may(pid, no) == 1


def _table() -> list[dict]:
    from orch import sandbox_ps

    if not (table := sandbox_ps.table()):
        raise OSError("orch cannot read the list of running programs")
    return table


def _look(carries) -> tuple[list[int], bool]:
    """(the programs of this account that carry the mark, wherever they went; whether those are all). It is
    all once the list holds no process that was not asked about: a program that starts itself anew all the
    time has another number whenever it is asked."""
    uid, asked, out = os.getuid(), {0, 1, os.getpid()}, []
    for _ in range(5):
        new = [p["pid"] for p in _table() if p["uid"] == uid and p["pid"] not in asked]
        if not new:
            return out, True
        asked.update(new)
        out += [pid for pid in new if carries(pid)]
    return out, False


def _chase(carries) -> None:
    """End a program that starts itself anew faster than a list is read: macOS gives out process numbers in
    order, so asking about the next ones overtakes it."""
    table = _table()
    last = max(p["start"] for p in table)
    newest = max(p["pid"] for p in table if p["start"] == last)
    for pid in range(newest, newest + _AHEAD):
        if carries(pid):
            _signal([pid], signal.SIGKILL)


def _signal(pids, sig: int) -> None:
    for p in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(p, sig)


def end(folder: Path, seconds: float = 5.0) -> list[int]:
    """The helper of this mark ended: end every program that carries it; what still runs after `seconds`. All
    are held still before one is ended, so none starts a further one meanwhile."""
    with contextlib.suppress(OSError):  # one that cannot be ended now: sweep goes on, whoever still runs
        _note(folder, {**_of(folder), "ended": True})
    carries, until, clean = _asks(folder), time.monotonic() + seconds, 0
    while clean < CLEAN:
        left, whole = _look(carries)
        late = time.monotonic() > until
        if left and late:
            return left
        if left:
            clean, held = 0, set()
            while set(left) - held and time.monotonic() <= until:
                _signal(set(left) - held, signal.SIGSTOP)
                held.update(left)
                left, _ = _look(carries)
            _signal(held, signal.SIGKILL)
            time.sleep(0.02)
        elif whole:
            clean += 1
        elif late:
            raise OSError("programs start too fast to see whether one of an ended helper is among them")
        else:
            clean = 0
            _chase(carries)
    shutil.rmtree(folder, ignore_errors=True)
    return []


def _note(folder: Path, of: dict) -> None:
    new = folder / "of.tmp"
    new.write_text(json.dumps(of), encoding="utf-8")
    new.replace(folder / "of.json")


def _of(folder: Path) -> dict:
    try:
        got = json.loads((folder / "of.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _over(of: dict) -> bool:
    """The helper ended, or the orch process that started it is gone."""
    from orch import runs

    return bool(of) and (of.get("ended") is True or not runs._running(of.get("pid"), of.get("pid_started")))


def sweep(run: str | None = None, seconds: float = 5.0) -> list[int]:
    """End what the runs that are over left behind, in whatever workspace (its folder may have moved); what
    still runs. A run that goes on is not touched. `run`: only that one, just stopped: its orch process is
    given a moment to be gone. OSError when nobody can tell, also inside a sandbox (the orch home is
    closed)."""
    if sys.platform != "darwin":
        return []
    try:
        folders = sorted(_home().iterdir())
    except FileNotFoundError:  # none yet
        return []
    left: list[int] = []
    unsure: OSError | None = None
    for folder in folders:
        of = _of(folder)
        if run and of.get("run") != run:
            continue
        until = time.monotonic() + (2.0 if run and of.get("pid") != os.getpid() else 0.0)
        while not (over := _over(of)) and time.monotonic() < until:
            time.sleep(0.05)
        if over:
            try:
                left += end(folder, seconds)
            except OSError as e:
                if folder.exists():  # else another orch ended it just now
                    unsure = e
    if unsure and not left:
        raise unsure
    return left
