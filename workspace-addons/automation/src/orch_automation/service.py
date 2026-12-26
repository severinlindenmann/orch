"""Background process: `orch automation start|stop`. Runtime files in .orch/run/automation/ (gitignored):
automation.json {pid, nonce, started} written by the process itself, automation.log. A pid from there is signalled only
when the process with that pid started at the recorded moment and runs orch_automation for this folder."""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

from orch import runfiles
from orch.runfiles import alive, proc_start, valid_pid  # noqa: F401  (proc_start: tests)

NONCE_ENV = "ORCH_AUTOMATION_NONCE"


def _dir(root: Path) -> Path:
    return runfiles.run_dir(root, "automation")


def _judge(root: Path, rec: dict | None) -> tuple[int | None, bool]:
    """(the pid when the record names our loop for this folder, sure). sure=False: the process is alive but
    `ps` did not answer (a busy computer), so it may well be ours: nothing is signalled and nothing forgotten."""
    if not rec:
        return None, True
    pid, started, nonce = rec.get("pid"), rec.get("started"), rec.get("nonce")
    if not (
        valid_pid(pid)
        and isinstance(started, str)
        and started
        and isinstance(nonce, str)
        and re.fullmatch(r"[0-9a-f]{32}", nonce)
    ):
        return None, True
    if not alive(pid):
        return None, True
    began = runfiles.proc_start(pid)
    if began is None:
        return None, False
    if began != started:
        return None, True
    if os.name != "nt":  # POSIX: it must also be our command for this folder
        cmd = runfiles.command(pid)
        if not cmd:
            return None, False
        if not runfiles.runs_args(cmd, ["-m", "orch_automation", "--dir", str(root.resolve()), "run"]):
            return None, True
    return pid, True


def _verified(root: Path, rec: dict | None) -> int | None:
    return _judge(root, rec)[0]


CANNOT_CHECK = "The computer is too busy to check the automation process. Try again in a moment."


def running_pid(root: Path, clean: bool = True) -> int | None:
    try:
        d = _dir(root)
    except RuntimeError:
        return None
    pid, sure = _judge(root, runfiles.read_json(d / "automation.json"))
    if pid is None and clean and sure:
        runfiles.remove(d / "automation.json")  # stale or not ours: ignored, rewritten on the next start
    return pid


SECOND_WAIT = 3.0  # a restart's old loop may still be ending: the new one waits this long for the lock
SECOND = "Automation already runs in this workspace: a second one is not started. See it with: orch status"


@contextlib.contextmanager
def only_one(root: Path, wanted: bool = True):
    """ORCH-2556: one automation loop per workspace. Yields True while this process holds the workspace's
    automation lock (.orch/run/automation/run.lock; it ends with the process), False when another process
    holds it. wanted=False (a single pass): no lock, True."""
    if not wanted:
        yield True
        return
    from orch.procs import file_lock  # core's one file lock (Windows, macOS, Linux)

    with file_lock(_dir(root) / "run.lock", wait=SECOND_WAIT) as got:
        yield got


PASS_WAIT = 30.0  # a pass is short; one that could not have the lock in this time starts nothing
BUSY = (
    "Another automation pass is at work in this workspace, so this one started nothing. "
    "Run it again in a moment: orch automation run --once"
)


@contextlib.contextmanager
def one_pass(root: Path):
    """ORCH-2722: one automation pass at a time per workspace. A single pass (`run --once`) holds no loop
    lock, so it could run in the same moment as the background loop's pass: both saw the same released request
    as not started yet and each started a helper for it (nightly 30 Nov: 3 helper runs of 2). Every pass, the
    loop's and a single one, holds .orch/run/automation/pass.lock while it works, so the second pass reads
    what the first one started. Yields False when the lock could not be had within PASS_WAIT seconds (the
    caller starts nothing). The lock ends with its process."""
    from orch.procs import file_lock

    with file_lock(_dir(root) / "pass.lock", wait=PASS_WAIT) as got:
        yield got


def announce(root: Path) -> str | None:
    """In the background process: record who we are (only when started by `start`, which passed a nonce)."""
    nonce = os.environ.get(NONCE_ENV, "")
    if not re.fullmatch(r"[0-9a-f]{32}", nonce):
        return None
    me = os.getpid()
    runfiles.write_json(
        _dir(root) / "automation.json", {"pid": me, "nonce": nonce, "started": runfiles.proc_start(me) or ""}
    )
    return nonce


def forget(root: Path, nonce: str | None) -> None:
    """On exit: remove our record (only if it is still ours)."""
    if not nonce:
        return
    p = _dir(root) / "automation.json"
    rec = runfiles.read_json(p)
    if rec and rec.get("nonce") == nonce and rec.get("pid") == os.getpid():
        runfiles.remove(p)


def start(root: Path) -> int:
    root = root.resolve()  # --dir, cwd and ORCH_ROOT name one folder
    pid = running_pid(root)
    if pid:
        return pid
    d = _dir(root)
    root = root.resolve()
    nonce = secrets.token_hex(16)
    # -P: the workspace folder is never on the import path (a planted orch_automation.py there is not run)
    from orch.procs import (
        background_popen_kwargs,
        service_start,  # ORCH-2409: the one door for a long-running start
    )

    with runfiles.open_append(d / "automation.log") as out:
        proc = service_start(
            root,
            [sys.executable, "-P", "-m", "orch_automation", "--dir", str(root), "run"],
            start=subprocess.Popen,
            cwd=root,
            stdout=out,
            stderr=subprocess.STDOUT,
            env={**os.environ, "ORCH_ROOT": str(root.resolve()), NONCE_ENV: nonce},
            **background_popen_kwargs(),
        )
    end = time.time() + 15
    while time.time() < end:
        rec = runfiles.read_json(d / "automation.json")
        if rec and rec.get("nonce") == nonce and _verified(root, rec):
            return rec["pid"]
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    if proc.poll() is None:
        proc.terminate()  # our own child (never a pid read from a file)
    raise RuntimeError("Automation did not start. See .orch/run/automation/automation.log")


def stop(root: Path) -> str:
    """ "stopped", "not running", or "not verified" (a pid file that is not our scheduler: nothing is signalled)."""
    from orch.procs import stop_tree

    try:
        rec = runfiles.read_json(_dir(root) / "automation.json")
    except RuntimeError:
        return "not verified"
    if not rec:
        return "not running"
    if not alive(rec.get("pid")):  # it crashed or the computer restarted: nothing runs (ORCH-5249)
        runfiles.remove(_dir(root) / "automation.json")
        return "not running"
    pid, sure = _judge(root, rec)
    if not sure:  # it may be ours: the record stays for the next try (the CLI says so, exit 1)
        raise RuntimeError(CANNOT_CHECK)
    if not stop_tree(rec.get("pid"), verified=lambda: pid is not None):
        runfiles.remove(_dir(root) / "automation.json")
        return "not verified"
    runfiles.remove(_dir(root) / "automation.json")
    return "stopped"
