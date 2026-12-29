"""Scheduler files: .orch/addons/automation/state.json and runs.jsonl. Runs themselves are started by core (`orch run start`)."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import time
import tomllib
from pathlib import Path

from orch import runfiles

GITIGNORE = "state.json\nstate.lock\nruns.jsonl\nlisten.json\noutcomes.jsonl\nfindings.jsonl\n"


def sdir(root: Path) -> Path:
    """.orch/addons/automation/ A symlink anywhere on that path is refused (a repo could aim
    it at files outside); files in it are written without following symlinks (runfiles.open_append, os.replace)."""
    d = root / ".orch" / "addons" / "automation"
    for p in (root / ".orch", root / ".orch" / "addons", d):
        if p.is_symlink():
            raise RuntimeError(
                f"{p} is a symbolic link; automation does not use it. Remove it and try again."
            )
    d.mkdir(parents=True, exist_ok=True)
    gi = d / ".gitignore"
    if not gi.exists() and not gi.is_symlink():
        with runfiles.open_append(gi) as f:
            f.write(GITIGNORE)
    return d


def load_config(root: Path) -> dict:
    """The [automation] table of .orch/config.toml: interval, inbox_every, reports_every; core's [diag] report_tickets and [workflow] watchdog. The agent is [workspace] agent (core)."""
    p = root / ".orch" / "config.toml"
    # always UTF-8 (the Windows default code page would misread it), with or without a byte order mark (the
    # core reads it so too); a file that is not: the defaults
    try:
        whole = tomllib.loads(p.read_text(encoding="utf-8-sig")) if p.is_file() else {}
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError):
        whole = {}
    t = whole.get("automation")
    cfg: dict = dict(t) if isinstance(t, dict) else {}
    # core's [diag] report_tickets: new problem reports become tickets (orch diag tickets each reports_every s)
    core = whole.get("diag")
    cfg["report_tickets"] = isinstance(core, dict) and core.get("report_tickets") is True
    # core's [workflow] watchdog: a failure opens one ticket with a helper on it (orch doctor watchdog)
    flow = whole.get("workflow")
    cfg["watchdog"] = isinstance(flow, dict) and flow.get("watchdog") is True
    # or the Manager's task wants to know what it sees; core decides again whether a ticket opens
    mgr = whole.get("manager")
    if isinstance(mgr, dict) and mgr.get("on") is True and mgr.get("task_watchdog", "tell") != "off":
        cfg["watchdog"] = True
    for k, d in (("interval", 60), ("inbox_every", 60), ("reports_every", 120)):
        try:
            cfg[k] = max(1, int(cfg.get(k, d)))
        except (TypeError, ValueError):
            cfg[k] = d
    return cfg


def load_state(root: Path) -> dict:
    try:
        d = json.loads((root / ".orch" / "addons" / "automation" / "state.json").read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_for_update(d: Path) -> dict:
    """The state for a change: a missing file is empty; a file that cannot be read now is never taken for an empty
    one (writing then would drop every other ticket's state, ORCH-3789). A file that is no JSON object is kept
    next to it as state.json.broken (to fix by hand) and the state starts again."""
    p = d / "state.json"
    for attempt in range(50):
        try:
            text = p.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return {}
        except PermissionError:  # Windows: another process is replacing it right now
            if os.name != "nt" or attempt == 49:
                raise
            time.sleep(0.02)
    try:
        st = json.loads(text)
    except ValueError:
        st = None
    if isinstance(st, dict):
        return st
    _replace(p, d / "state.json.broken")
    print(
        "Automation could not read its state.json and started a new one; the old file is kept as "
        "state.json.broken in .orch/addons/automation.",
        file=sys.stderr,
    )
    return {}


def _replace(src, dst) -> None:
    """os.replace; on Windows a reader holding the target open makes it fail for a moment: try again briefly."""
    for attempt in range(50):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 49:
                raise
            time.sleep(0.02)


def save_state(root: Path, state: dict) -> None:
    d = sdir(root)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".state-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        _replace(tmp, d / "state.json")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def file_lock(path: Path, wait: float = 10.0):
    """Core's one file lock (orch.procs.file_lock: Windows, macOS, Linux); the same lock of our own when the add-on
    runs without the core installed next to it. Yields False when it could not be had within `wait` seconds."""
    try:
        from orch.procs import file_lock as core_lock
    except ImportError:
        return _own_lock(path, wait)
    return core_lock(path, wait=wait)


@contextlib.contextmanager
def _own_lock(path: Path, wait: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        end = time.monotonic() + wait
        got = False
        while not got:
            try:
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
            except OSError:
                if time.monotonic() > end:
                    break
                time.sleep(0.01)
        try:
            yield got
        finally:
            if got and os.name == "nt":
                import msvcrt

                with contextlib.suppress(OSError):
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def update_state(root: Path, tid: str, **kw) -> None:
    """Change one ticket's keys. The loop, `script run` and the dashboard all write state.json: one lock around
    read, change and replace, so no process drops another one's change (ORCH-3789)."""
    d = sdir(root)
    with file_lock(d / "state.lock") as got:
        if not got:
            raise RuntimeError("The automation state is busy in another process. Try again in a moment.")
        st = _read_for_update(d)
        mine = st.setdefault(tid, {})
        if kw and all(k in mine and mine[k] == v for k, v in kw.items()):
            return  # it says so already: the whole file was written again per ticket and pass (ORCH-5741)
        mine.update(kw)
        save_state(root, st)


def history(
    root: Path,
    tid: str,
    at: str,
    took: int,
    code: int,
    script: str | None = None,
    run: int | None = None,
    crashed: bool = False,
) -> None:
    """One line per finished run in runs.jsonl (the dashboard view reads it); a group's script adds its name, a run
    started with a number (roles.begin) its number, a helper that ended with an error `crashed`."""
    if run is None:
        cur = (load_state(root).get(tid) or {}).get("current_run") or {}
        run = cur.get("run") if cur.get("at") == at and isinstance(cur.get("run"), int) else None
    line = {
        "ticket": tid,
        "at": at,
        "took": took,
        "exit": code,
        **({"run": run} if run else {}),
        **({"script": script} if script else {}),
        **({"crashed": True} if crashed else {}),
    }
    append_run(root, line)


def append_run(root: Path, line: dict) -> None:
    """Add one line to runs.jsonl, under the lock roles.trim_runs holds while it writes the file again: a run that
    ends at that moment is not lost. A lock that cannot be had never costs the line."""
    d = sdir(root)
    with file_lock(d / "state.lock"), runfiles.open_append(d / "runs.jsonl") as f:
        f.write(json.dumps(line) + "\n")
