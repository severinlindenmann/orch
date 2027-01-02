"""A socket for other computers that did not open (ORCH-4446): what start, restart, `remote status` and `orch
doctor` say about it. The server writes it to `.orch/run/dashboard/problems.json` when it starts, with its pid;
orch reads the same file (orch.services.problems), so it counts only while that process is the running one."""

from __future__ import annotations

import csv
import errno
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from orch import runfiles

_run = subprocess.run  # tests replace this one, never the global
FILE = "problems.json"
WAIT = 4  # seconds for every look at who holds a port together: the start waits for it (15 s at most)
IN_USE = (errno.EADDRINUSE, 10048, 10013)  # Windows: 10048, or 10013 when the holder keeps it to itself
NO_ADDRESS = (errno.EADDRNOTAVAIL, 10049)
RESTART = "restart the dashboard: orch stop, then orch start."


def system_program(name: str) -> str | None:
    """lsof, ss, netstat or tasklist from the system's own folders only, never from PATH or the current folder:
    the server runs in the workspace, where a planted netstat.exe would be found first."""
    if os.name == "nt":
        found = [Path(runfiles.system_icacls()).with_name(f"{name}.exe")]
    else:
        found = [Path(d) / name for d in ("/usr/sbin", "/usr/bin", "/sbin", "/bin")]
    return next((str(p) for p in found if p.is_file()), None)


def _out(argv: list[str], end: float) -> str:
    left = end - time.monotonic()
    if left <= 0:
        return ""
    exe = system_program(argv[0])
    if not exe:
        return ""
    try:
        return _run(
            [exe, *argv[1:]],
            cwd=Path(exe).parent,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=left,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def from_lsof(text: str) -> list[tuple[str, int, str]]:
    """(address, pid, program) of each listener in `lsof -Fpcn` output."""
    rows, pid, name = [], 0, ""
    for ln in text.splitlines():
        if ln[:1] == "p" and ln[1:].isdigit():
            pid, name = int(ln[1:]), ""
        elif ln[:1] == "c":
            name = ln[1:]
        elif ln[:1] == "n" and pid:
            rows.append((ln[1:].rpartition(":")[0], pid, name))
    return rows


def from_ss(text: str) -> list[tuple[str, int, str]]:
    """The same from `ss -Hltnp` (Linux); a listener of another user has no program there and is left out."""
    rows = []
    for ln in text.splitlines():
        cols = ln.split()
        hit = re.search(r'\(\("([^"]*)",pid=(\d+)', ln)
        if hit and len(cols) > 3:
            rows.append((cols[3].rpartition(":")[0].partition("%")[0], int(hit[2]), hit[1]))
    return rows


def from_netstat(text: str, port: int) -> list[tuple[str, int, str]]:
    """The same from `netstat -ano -p TCP` (Windows), without the program. A listener is the row whose other side
    is 0.0.0.0:0 (the state's word is in the system's language)."""
    rows = []
    for ln in text.splitlines():
        cols = ln.split()
        if len(cols) >= 5 and cols[2] == "0.0.0.0:0" and cols[-1].isdigit():
            addr, _, p = cols[1].rpartition(":")
            if p == str(port):
                rows.append((addr, int(cols[-1]), ""))
    return rows


def _listeners(port: int, end: float) -> list[tuple[str, int, str]]:
    if os.name == "nt":
        return from_netstat(_out(["netstat", "-ano", "-p", "TCP"], end), port)
    rows = from_lsof(_out(["lsof", "-nP", "+c", "0", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpcn"], end))
    if not rows and sys.platform.startswith("linux"):
        rows = from_ss(_out(["ss", "-Hltnp", f"sport = :{port}"], end))
    return rows


def holder(address: str, port: int, end: float) -> dict | None:
    """{"pid", "program"} of what listens on this address and port, or None when this user cannot see it. Only
    the program's name, never its command line (it can hold a secret)."""
    every = ("*", "0.0.0.0", "[::]", "::")
    rows = _listeners(int(port), end)
    hit = next((r for r in rows if r[0] == address), None) or next(
        (r for r in rows if r[0] in every or address in every), None
    )
    if hit is None:
        return None
    _, pid, name = hit
    if not name and os.name == "nt":
        row = next(
            csv.reader(_out(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], end).splitlines()), []
        )
        name = row[0] if len(row) > 1 else ""
    return {"pid": pid, "program": "".join(c for c in name if c.isprintable())[:60]}


def failed_all(rows: list[tuple[str, int, OSError]], own=None) -> list[dict]:
    end = time.monotonic() + WAIT
    return [failed(*r, end, own) for r in rows]


def failed(address: str, port: int, e: OSError, end: float | None = None, own=None) -> dict:
    """One socket that did not open, in plain words: {address, port, holder, fact, next}. `own(pid)`: that
    program is this dashboard (this process, or another one serving this workspace)."""
    codes = (e.errno, getattr(e, "winerror", None))
    who = None
    if any(c in IN_USE for c in codes):
        who = holder(address, port, time.monotonic() + WAIT if end is None else end)
        fix = "Stop that program or choose another port, then " + RESTART
        if who and own and own(who["pid"]):
            why = f"the dashboard itself (pid {who['pid']}) already listens there"
            if who["pid"] == os.getpid():
                fix = "Choose another port: orch dashboard remote on --port <number>, then " + RESTART
            else:
                fix = "Close the other one (Ctrl+C where it runs), then " + RESTART
        elif who:
            why = f"{who['program'] or 'a program'} (pid {who['pid']}) already uses it"
        else:
            why = "that port is already taken (orch cannot see by which program)"
    elif any(c in NO_ADDRESS for c in codes):
        why = "this computer does not have that address now"
        fix = "Check that the private network is connected, then " + RESTART
    else:
        why = str(e.strerror or e)
        fix = "Fix that, then " + RESTART
    return {
        "address": address,
        "port": port,
        "holder": who,
        "fact": f"The dashboard could not listen on {address}:{port} for other computers: {why}.",
        "next": fix,
    }


def bad_setting(why: str) -> dict:
    return {
        "fact": f"Other computers cannot open the dashboard: {why}",
        "next": "Set it again (orch dashboard remote on --port <number>), then " + RESTART,
    }


def save(root: Path, problems: list[dict], asked=None) -> None:
    """By the server itself at its start, also when there is none (an earlier one is over). Never stops it.
    `asked`: the (address, port) or the list of them for other computers this server started with, [] when that was
    off; None: not known."""
    d = {"pid": os.getpid(), "problems": problems}
    if asked is not None:
        d["asked"] = [list(a) for a in (asked if isinstance(asked, list) else [asked])]
    try:
        runfiles.write_json(runfiles.run_dir(root, "dashboard") / FILE, d)
    except (OSError, RuntimeError) as e:
        print(f"Could not save what did not start: {e}", flush=True)


def read(root: Path, pid: object) -> list[dict]:
    """What the running dashboard (this pid) could not open; [] when all is open or it is not known."""
    try:
        d = runfiles.read_json(runfiles.run_dir(root, "dashboard") / FILE)
    except (OSError, RuntimeError):
        return []
    if not isinstance(d, dict) or d.get("pid") != pid or not isinstance(d.get("problems"), list):
        return []
    return [
        p
        for p in d["problems"]
        if isinstance(p, dict) and isinstance(p.get("fact"), str) and isinstance(p.get("next"), str)
    ]


def needs_restart(root: Path, pid: object, want: list) -> bool:
    """The running dashboard (this pid) started before it was asked to listen on `want` ((address, port) pairs), so
    it does not listen there yet. False when that is not known (an older server did not write it)."""
    try:
        d = runfiles.read_json(runfiles.run_dir(root, "dashboard") / FILE)
    except (OSError, RuntimeError):
        return False
    if not isinstance(d, dict) or d.get("pid") != pid or not isinstance(d.get("asked"), list):
        return False
    return d["asked"] != [list(a) for a in want]


def lines(problems: list[dict]) -> list[str]:
    return [f"{p['fact']} {p['next']}" for p in problems]
