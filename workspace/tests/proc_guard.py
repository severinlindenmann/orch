"""Programs a test left running (ORCH-4072): one implementation for every pytest tree.

On 13 Dec 53 real Monitor loops (`python -m orch_monitor --dir /private/tmp/pytest-.../...`, up to 12 h old)
ran on the Mac: tests started the loop in a temp workspace and never stopped it. Each one looked at the whole
computer on its schedule and together they drove the load to 500 on 12 cores.

`leftovers(roots, parent)` finds every program still alive at the end of a session whose command line names
one of the session's temp folders, or that is a child (or grandchild) of `parent` (this pytest process).
`sweep(...)` stops each (its process group when it leads one: a background start makes its own session) and
returns what it stopped; the caller fails the session naming them. POSIX only (ps); a no-op on Windows.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import sys
import time

WAIT_S = 3.0
# Python's own helpers, they end with the process
KEEP = ("multiprocessing.resource_tracker", "multiprocessing.forkserver")


TEMP_NAME = re.compile(r"pytest-\d+|popen-gw\d+")  # pytest's own temp folders; any other root is ignored


def _forms(roots) -> list[str]:
    out: set[str] = set()
    for r in roots or ():
        if not TEMP_NAME.fullmatch(os.path.basename(str(r).rstrip(os.sep))):
            continue  # --basetemp=. or a home folder would name the person's own programs
        for p in (str(r), os.path.realpath(r)):
            p = p.rstrip(os.sep)
            if len(p) > 4:  # never "/" or "/tmp" alone
                out.add(p)
    return sorted(out)


def _ps() -> list[tuple[int, int, int, str]]:
    """(pid, ppid, pgid, command line) of every program of this account."""
    try:
        out = subprocess.run(
            ["ps", "-axww", "-o", "pid=,ppid=,pgid=,command="],
            capture_output=True,
            text=True,
            errors="replace",  # a program may be started with bytes that are not text
            check=False,
            timeout=20,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or not all(x.isdigit() for x in parts[:3]):
            continue
        pid, ppid, pgid, cmd = int(parts[0]), int(parts[1]), int(parts[2]), parts[3] if len(parts) > 3 else ""
        if ppid == os.getpid() and cmd.startswith("ps -axww"):  # this very look
            continue
        rows.append((pid, ppid, pgid, cmd))
    return rows


def leftovers(roots=(), parent: int | None = None, rows=None) -> list[tuple[int, int, str]]:
    """[(pid, pgid, command)] of the programs left behind (never this process or its parents)."""
    if sys.platform == "win32":
        return []
    rows = _ps() if rows is None else rows
    forms = _forms(roots)
    ppid_of = {pid: ppid for pid, ppid, _, _ in rows}
    mine, p = set(), os.getpid()
    while p and p not in mine:  # this process and its parents (the xdist controller, the shell)
        mine.add(p)
        p = ppid_of.get(p, 0)
    hit: set[int] = set()
    # a whole path only: pytest-41 never matches pytest-412 of another session
    named = re.compile("|".join(re.escape(f) + r"(?=[/\\\s'\"]|$)" for f in forms)) if forms else None
    for pid, _, _, cmd in rows:
        if named and named.search(cmd):
            hit.add(pid)
    if parent:
        kids = {parent}
        grew = True
        while grew:
            more = {pid for pid, ppid, _, _ in rows if ppid in kids and pid not in kids}
            kids |= more
            grew = bool(more)
        hit |= kids - {parent}
    hit -= mine
    hit -= {pid for pid, _, _, cmd in rows if any(k in cmd for k in KEEP)}
    return [(pid, pgid, cmd) for pid, _, pgid, cmd in rows if pid in hit and pid > 1]


def _alive(pid: int) -> bool:
    with contextlib.suppress(OSError):  # our own child that ended: reap it (a zombie still answers kill 0)
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def stop(found: list[tuple[int, int, str]], wait_s: float = WAIT_S) -> None:
    """TERM each (its whole group when it leads one), then KILL what is still alive after `wait_s`."""
    mine = os.getpgid(0)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid, pgid, _ in found:
            with contextlib.suppress(OSError):
                if pgid == pid and pgid != mine:
                    os.killpg(pgid, sig)
                else:
                    os.kill(pid, sig)
        if sig == signal.SIGTERM:
            end = time.monotonic() + wait_s
            while time.monotonic() < end and any(_alive(p) for p, _, _ in found):
                time.sleep(0.1)
        if not any(_alive(p) for p, _, _ in found):
            return


def sweep(roots=(), parent: int | None = None) -> list[str]:
    """Stop the programs left behind; returns one line each ("<pid> <command>") for the failure message."""
    found = leftovers(roots, parent)
    if not found:
        return []
    stop(found)
    return [f"{pid} {cmd[:200]}" for pid, _, cmd in found]


_clock, _sleep = time.monotonic, time.sleep  # the real ones: a test may still have its own in place


# read once: a test may fake sys.platform, and its clean-up still runs on the real system (ORCH-6169)
_WINDOWS = sys.platform == "win32"


def end_own(pids, wait_s: float = 5.0, term_s: float = 6.0) -> list[int]:
    """The helpers one test started itself (ORCH-6169): wait until each has ended, then stop the ones still
    there, each with its own group. A pid that is no child of this process is never touched (only a child can
    be waited for, and its number is not given away before that). Returns the pids it had to stop."""
    if _WINDOWS:
        return []

    def running(pid: int) -> bool:
        try:
            return os.waitpid(pid, os.WNOHANG)[0] != pid
        except (ChildProcessError, OverflowError, ValueError):
            return False  # not ours, or its test waited for it already

    def left_after(left: list[int], seconds: float) -> list[int]:
        end = _clock() + seconds
        while (left := [p for p in left if running(p)]) and _clock() < end:
            _sleep(0.02)
        return left

    left = late = left_after([p for p in dict.fromkeys(pids) if isinstance(p, int) and p > 1], wait_s)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in left:
            with contextlib.suppress(OSError):
                if os.getpgid(pid) == pid:
                    os.killpg(pid, sig)
                else:
                    os.kill(pid, sig)
        left = left_after(left, term_s)
    return late


NOTE = "proc-guard-left-"


def _basetemp(session):
    factory = getattr(session.config, "_tmp_path_factory", None)
    try:
        return factory.getbasetemp() if factory else None
    except (OSError, ValueError):
        return None


def check(session, roots=()) -> None:
    """Call from pytest_sessionfinish in every process (controller and xdist workers): a worker checks its own
    children, the controller the programs that name the session's temp folder. Anything found is stopped and
    fails the session."""
    worker = hasattr(session.config, "workerinput")
    spread = bool(getattr(session.config.option, "numprocesses", None))  # the xdist controller: its workers
    left = sweep(() if worker else roots, parent=None if spread and not worker else os.getpid())
    base = _basetemp(session)
    if worker and left and base:
        # a worker's exit status is not the run's: the controller reads this note in its own sessionfinish
        with contextlib.suppress(OSError):
            (base.parent / f"{NOTE}{os.getpid()}.txt").write_text("\n".join(left), encoding="utf-8")
    if not worker and base:
        for note in sorted(base.glob(f"{NOTE}*.txt")):
            with contextlib.suppress(OSError):
                left += note.read_text(encoding="utf-8").splitlines()
                note.unlink()
    if left:
        print(
            "\nA test left programs running (stopped now): "
            + "; ".join(left)
            + ". Stop them in the test's own clean-up (a fixture that ends the process group).",
            file=sys.stderr,
        )
        session.exitstatus = 1


if __name__ == "__main__":  # by hand: python3 workspace/tests/proc_guard.py <temp folder>...
    for line in sweep(sys.argv[1:]):
        print(line)
