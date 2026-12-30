"""The programs a limited helper leaves behind on a Mac (ORCH-6766). One that starts a session of its own
leaves the helper's process group, and once its parent ended the process tree does not name it either. It does
keep the helper's sandbox profile, so every run's profile carries a mark: two empty files in the orch home, of
which a program in it may read `yes` and not `no`. macOS answers that for any process (sandbox_check); a
program without a sandbox may read both, one of another sandbox not both that way.

A mark stays in `sandbox-procs/<id>/` until no program carries it, with the orch process that made it. `end`
ends the programs of one mark; `sweep` those of runs whose orch process is gone (stopped, crashed). Linux ends
them with the helper's process space (sandbox_linux): nothing here does anything there."""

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
    (folder / "of.json").write_text(json.dumps(of), encoding="utf-8")
    return folder


def rules(folder: Path) -> str:
    """The mark's lines of the profile; they come last, so nothing else decides about these two files."""
    from orch import sandbox_macos

    yes, no = (sandbox_macos._q(sandbox_macos._real(folder / n)) for n in ("yes", "no"))
    return f"(allow file-read* file-read-data (literal {yes}))\n(deny file-read-data (literal {no}))\n"


def carriers(folder: Path) -> list[int]:
    """Every program of this account that carries the mark, wherever it went."""
    from orch import sandbox_ps

    may = _check()
    yes, no = (os.fsencode(os.path.realpath(folder / n)) for n in ("yes", "no"))
    uid, me = os.getuid(), os.getpid()
    out = []
    for p in sandbox_ps.table():
        pid = p["pid"]
        if pid <= 1 or pid == me or p["uid"] != uid or p["stat"] == "Z":
            continue
        if may(pid, yes) == 0 and may(pid, no) == 1:
            out.append(pid)
    return out


def _signal(pids, sig: int) -> None:
    for p in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(p, sig)


def end(folder: Path, seconds: float = 5.0) -> list[int]:
    """End every program that carries the mark; what still runs after `seconds`. All are held still before
    one is ended, so none starts a further one meanwhile. The mark goes once nothing carries it."""
    until = time.monotonic() + seconds
    while left := carriers(folder):
        if time.monotonic() > until:
            return left
        held: set[int] = set()
        while set(left) - held and time.monotonic() <= until:
            _signal(set(left) - held, signal.SIGSTOP)
            held.update(left)
            left = carriers(folder)
        _signal(held, signal.SIGKILL)
        time.sleep(0.02)
    shutil.rmtree(folder, ignore_errors=True)
    return []


def _of(folder: Path) -> dict:
    try:
        got = json.loads((folder / "of.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _works(of: dict) -> bool:
    """The orch process that started the helper still runs: its run is not over."""
    from orch import runs

    return runs._running(of.get("pid"), of.get("pid_started"))


def sweep(root: Path, run: str | None = None) -> list[int]:
    """End what runs of this workspace left behind whose orch process is gone; what still runs. A run that
    goes on is not touched. `run`: only that run, which just ended: a stopped orch process is given a moment
    to be gone."""
    if sys.platform != "darwin":
        return []
    top, left = str(Path(root).resolve()), []
    try:
        folders = sorted(_home().iterdir())
    except OSError:  # none yet; or inside a sandbox, where the orch home is closed
        return []
    for folder in folders:
        of = _of(folder)
        if of.get("root") != top or (run and of.get("run") != run):
            continue
        until = time.monotonic() + (2.0 if run and of.get("pid") != os.getpid() else 0.0)
        while (works := _works(of)) and time.monotonic() < until:
            time.sleep(0.05)
        if not works:
            left += end(folder)
    return left
