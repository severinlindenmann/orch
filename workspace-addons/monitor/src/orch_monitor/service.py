"""Background process: `orch monitor start|stop`. Runtime files in .orch/run/monitor/ (gitignored):
monitor.json {pid, nonce, started} written by the process itself, monitor.log. A pid from there is signalled only
when the process with that pid started at the recorded moment and runs orch_monitor for this folder."""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

from orch import runfiles
from orch.runfiles import alive, proc_start, valid_pid  # noqa: F401  (proc_start: tests)

NONCE_ENV = "ORCH_MONITOR_NONCE"


def _dir(root: Path) -> Path:
    return runfiles.run_dir(root, "monitor")


def _verified(root: Path, rec: dict | None) -> int | None:
    if not rec:
        return None
    pid, started, nonce = rec.get("pid"), rec.get("started"), rec.get("nonce")
    if not (
        valid_pid(pid)
        and isinstance(started, str)
        and started
        and isinstance(nonce, str)
        and re.fullmatch(r"[0-9a-f]{32}", nonce)
    ):
        return None
    if not alive(pid) or runfiles.proc_start(pid) != started:
        return None
    if os.name != "nt":  # POSIX: it must also be our command for this folder
        cmd = runfiles.command(pid)
        if not runfiles.runs_args(cmd, ["-m", "orch_monitor", "--dir", str(root.resolve()), "run"]):
            return None
    return pid


def running_pid(root: Path, clean: bool = True) -> int | None:
    try:
        d = _dir(root)
    except RuntimeError:
        return None
    pid = _verified(root, runfiles.read_json(d / "monitor.json"))
    if pid is None and clean:
        runfiles.remove(d / "monitor.json")  # stale or not ours: ignored, rewritten on the next start
    return pid


def announce(root: Path, port: int | None = None) -> str | None:
    """In the background process: record who we are and the page's port (only when started by `start`, which
    passed a nonce)."""
    nonce = os.environ.get(NONCE_ENV, "")
    if not re.fullmatch(r"[0-9a-f]{32}", nonce):
        return None
    me = os.getpid()
    runfiles.write_json(
        _dir(root) / "monitor.json",
        {"pid": me, "nonce": nonce, "started": runfiles.proc_start(me) or "", "port": port},
    )
    return nonce


def page_url(root: Path) -> str | None:
    """http://127.0.0.1:<port> of the running process's page, or None."""
    if not running_pid(root, clean=False):
        return None
    rec = runfiles.read_json(_dir(root) / "monitor.json") or {}
    port = rec.get("port")
    if isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536:
        return f"http://127.0.0.1:{port}"
    return None


def preferred_port() -> int | None:
    """ORCH_PREFERRED_PORT (set by `orch start`: the port this service had last time), only when valid."""
    v = os.environ.get("ORCH_PREFERRED_PORT", "")
    return int(v) if v.isdigit() and 1024 <= int(v) < 65536 else None


def forget(root: Path, nonce: str | None) -> None:
    """On exit: remove our record (only if it is still ours)."""
    if not nonce:
        return
    p = _dir(root) / "monitor.json"
    rec = runfiles.read_json(p)
    if rec and rec.get("nonce") == nonce and rec.get("pid") == os.getpid():
        runfiles.remove(p)


START_WAIT_S = 15  # a start waits this long for the loop to say it runs


def start(root: Path) -> int:
    root = root.resolve()  # --dir, cwd and ORCH_ROOT name one folder
    pid = running_pid(root)
    if pid:
        return pid
    from orch.procs import file_lock

    d = _dir(root)
    runfiles.remove(d / STOPPED)  # started again: a loop that dies from now on may be started by before-start
    # ORCH-3995: one start at a time; a second one waits for the first and takes its loop (never two loops)
    with file_lock(d / "start.lock", START_WAIT_S + 5) as got:
        pid = running_pid(root)
        if pid:
            return pid
        if not got:
            raise RuntimeError("Another start of Monitor is under way. Try again in a moment.")
        nonce = secrets.token_hex(16)
        # -P: the workspace folder is never on the import path (a planted orch_monitor.py there is not run)
        from orch.procs import (
            background_popen_kwargs,
            service_start,  # ORCH-2409: the one door for a long-running start
        )

        with runfiles.open_append(d / "monitor.log") as out:
            proc = service_start(
                root,
                [sys.executable, "-P", "-m", "orch_monitor", "--dir", str(root), "run"],
                start=subprocess.Popen,
                cwd=root,
                stdout=out,
                stderr=subprocess.STDOUT,
                env={**os.environ, "ORCH_ROOT": str(root.resolve()), NONCE_ENV: nonce},
                **background_popen_kwargs(),
            )
        end = time.time() + START_WAIT_S
        while time.time() < end:
            rec = runfiles.read_json(d / "monitor.json")
            if rec and rec.get("nonce") == nonce and _verified(root, rec):
                return rec["pid"]
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        if proc.poll() is None:
            proc.terminate()  # our own child (never a pid read from a file)
        raise RuntimeError("Monitor did not start. See .orch/run/monitor/monitor.log")


def stop(root: Path) -> str:
    """ "stopped", "not running", or "not verified" (a pid file that is not the Monitor loop: nothing is signalled)."""
    from orch.procs import stop_tree

    try:
        rec = runfiles.read_json(_dir(root) / "monitor.json")
    except RuntimeError:
        return "not verified"
    if not rec:
        return "not running"
    if not alive(rec.get("pid")):  # it already died; the stop still counts: no start brings it back (ORCH-5043)
        runfiles.remove(_dir(root) / "monitor.json")
        mark_stopped(root)
        return "not running"
    if not stop_tree(rec.get("pid"), verified=lambda: _verified(root, rec) is not None):
        runfiles.remove(_dir(root) / "monitor.json")
        return "not verified"
    runfiles.remove(_dir(root) / "monitor.json")
    mark_stopped(root)
    return "stopped"


STOPPED = "stopped-on-purpose"  # `orch monitor stop` / `orch stop`: before-start never starts it again (ORCH-3888)


def mark_stopped(root: Path) -> None:
    try:
        (_dir(root) / STOPPED).write_text(str(time.time()), encoding="utf-8")
    except (OSError, RuntimeError):
        pass


def stopped_on_purpose(root: Path) -> bool:
    try:
        return (_dir(root) / STOPPED).exists()
    except RuntimeError:
        return False
