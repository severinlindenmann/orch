#!/usr/bin/env python3
"""The one Windows VM slot of this Mac, with a waiting line (ORCH-4173).

The host lets this Mac make ONE winvm clone at a time. Every user of it takes the slot here first: the dispatcher's
runs (e2e/winvm/run.sh), a run started by hand or by a helper, and a clone made with `winvm create` (the winvm
client takes it for create and gives it back on rm). Whoever waits writes one entry in the waiting line; the slot
goes to the first entry in this order:
  1. release  - the head of a release pull request (the dispatcher),
  2. manual   - a run or clone started by hand, by a helper or by an e2e lane,
  3. develop  - the dispatcher's develop and nightly runs,
and within one kind, who came first. The dispatcher also makes no develop pick while a release or manual entry
waits, so a waiting run gets the slot right after the dispatcher's current run.

Files (WINVM_SLOT_DIR, default ~/.orch-test/winvm-slot): holder/ (made with mkdir, atomic) with holder.json, and
waiting/<kind>-<time>-<pid>.json. A holder whose process ended, or whose clone no longer exists, is taken over; a
waiting entry whose process ended is dropped.

    slot.py take --who TEXT [--kind manual] [--hold-pid PID | --clone NAME] [--no-wait] [--max SECS]
    slot.py release [--hold-pid PID | --clone NAME]
    slot.py hand-to-clone --hold-pid PID --clone NAME   (a run whose clone could not be removed)
    slot.py show [--json]

take exits 0 once it holds the slot, 75 when --no-wait finds it busy (or --max passed). Python 3.9 and stdlib only:
the dispatcher's service runs on the Mac's own Python.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

KINDS = ("release", "manual", "develop")  # first to last
BUSY = 75
CLONE_GRACE = 600  # a clone holder is not taken for gone while its clone may still be on the way (create, ls)


def slot_dir() -> Path:
    return Path(os.environ.get("WINVM_SLOT_DIR") or Path.home() / ".orch-test" / "winvm-slot")


def _alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write(path: Path, data: dict) -> None:
    """Whole or not at all: a reader never sees a half-written file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


@contextlib.contextmanager
def _locked(d: Path):
    """Every change of the holder happens under this one lock, so no two takers act on the same read."""
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def clones() -> Optional[set]:
    """Names of the clones the host lists, None when winvm did not answer (then no clone counts as gone)."""
    path = f"{Path.home() / '.local' / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"
    try:
        r = subprocess.run(["winvm", "ls"], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "WINVM_SLOT_SKIP": "1", "PATH": path})
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [line.split() for line in r.stdout.splitlines() if line.strip()]
    if r.returncode != 0 or not lines or lines[0][0] != "NAME":  # no table: an answer we cannot read
        return None
    return {words[0] for words in lines[1:]}


def holder(d: Optional[Path] = None) -> Optional[dict]:
    """Who holds the slot ({} while the holder is still writing its name), None when it is free."""
    d = d or slot_dir()
    if not (d / "holder").is_dir():
        return None
    return _read(d / "holder" / "holder.json") or {}


def _holder_gone(h: dict, d: Path, list_clones: Callable[[], Optional[set]]) -> bool:
    if not h:  # a holder that never wrote its name within a minute died between mkdir and write
        try:
            return time.time() - (d / "holder").stat().st_mtime > 60
        except OSError:
            return False
    if h.get("pid"):
        return not _alive(h["pid"])
    if h.get("clone"):
        if not h.get("made") and time.time() - float(h.get("since") or 0) < CLONE_GRACE:
            return False  # taken for a create that may not show in winvm ls yet
        names = list_clones()
        return names is not None and h["clone"] not in names
    return False


def _free(d: Path) -> None:
    try:
        (d / "holder" / "holder.json").unlink()
    except OSError:
        pass
    try:
        (d / "holder").rmdir()
    except OSError:
        pass


def waiting(d: Optional[Path] = None) -> list:
    """The live waiting line in order (dead entries are dropped). Each: {who, kind, pid, since, file}."""
    d = d or slot_dir()
    line = []
    for p in sorted((d / "waiting").glob("*.json")) if (d / "waiting").is_dir() else []:
        e = _read(p)
        if e is None:  # unreadable: dropped only when old, never while its waiter may still be writing it
            try:
                if time.time() - p.stat().st_mtime > 60:
                    p.unlink()
            except OSError:
                pass
            continue
        if not _alive(e.get("pid")):
            try:
                p.unlink()
            except OSError:
                pass
            continue
        e["file"] = p.name
        line.append(e)
    line.sort(key=lambda e: (KINDS.index(e.get("kind", "manual")) if e.get("kind") in KINDS else 1,
                             e.get("since", 0), e["file"]))
    return line


def ahead_of(kind: str, d: Optional[Path] = None) -> list:
    """Live entries that come before a new entry of this kind (a kind earlier in KINDS)."""
    k = KINDS.index(kind)
    return [e for e in waiting(d) if e.get("kind") in KINDS and KINDS.index(e["kind"]) < k]


def take(who: str, kind: str = "manual", hold_pid: Optional[int] = None, clone: Optional[str] = None,
         wait: bool = True, max_wait: Optional[float] = None, pause: float = 30,
         list_clones: Callable[[], Optional[set]] = clones, say: Callable[[str], None] = print,
         d: Optional[Path] = None) -> bool:
    """Wait in line and take the slot; True once held. hold_pid: the process that holds it (gone = slot free; gone
    while waiting = the run was stopped, so it leaves the line); clone: the clone that holds it when no process stays
    (gone from winvm ls = slot free)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    d = d or slot_dir()
    (d / "waiting").mkdir(parents=True, exist_ok=True)
    now = time.time()
    me = d / "waiting" / f"{KINDS.index(kind)}-{now:017.6f}-{os.getpid()}.json"
    entry = {"who": who, "kind": kind, "pid": os.getpid(), "since": now}
    t0, said = time.monotonic(), None
    try:
        while True:
            if not me.exists():
                _write(me, entry)
            if hold_pid is not None and not _alive(hold_pid):
                return False  # the run that waits was stopped
            line = waiting(d)
            first = bool(line) and line[0]["file"] == me.name
            h = holder(d)
            # only the first in line clears a holder that is gone (its check may ask winvm ls, so outside the lock)
            gone = first and h is not None and _holder_gone(h, d, list_clones)
            with _locked(d):
                now_h = holder(d)
                if gone and now_h == h:  # still the same holder it found gone, never one that came since
                    say(f"the Windows VM slot holder is gone ({h.get('who', 'unknown')}): taking it over")
                    _free(d)
                    now_h = None
                h = now_h
                if h is None and first:
                    (d / "holder").mkdir(parents=True, exist_ok=True)
                    info = {"who": who, "kind": kind, "pid": hold_pid, "clone": clone, "since": time.time()}
                    _write(d / "holder" / "holder.json", info)
                    return True
            if not wait or (max_wait is not None and time.monotonic() - t0 >= max_wait):
                return False
            pos = next((i for i, e in enumerate(line) if e["file"] == me.name), 0)
            msg = (f"the Windows VM slot is held by {h.get('who', 'someone') if h else 'nobody'}"
                   f"; {pos} ahead of you in line: waiting")
            if msg != said:
                say(msg)
                said = msg
            time.sleep(pause)
    finally:
        try:
            me.unlink()
        except OSError:
            pass


def release(hold_pid: Optional[int] = None, clone: Optional[str] = None, d: Optional[Path] = None) -> bool:
    """Give the slot back when this pid holds it, or this clone with no process (a run's clone is freed by its run
    only); True when it was freed."""
    d = d or slot_dir()
    with _locked(d):
        h = holder(d)
        if h is None:
            return False
        if (hold_pid is not None and str(h.get("pid")) == str(hold_pid)) or \
                (clone and not h.get("pid") and h.get("clone") == clone):
            _free(d)
            return True
        return False


def hand_to_clone(hold_pid: int, clone: str, d: Optional[Path] = None) -> bool:
    """A run that could not remove its clone: the clone keeps the slot until it is gone from winvm ls."""
    d = d or slot_dir()
    with _locked(d):
        h = holder(d)
        if not h or str(h.get("pid")) != str(hold_pid):
            return False
        _write(d / "holder" / "holder.json", {**h, "pid": None, "clone": clone, "made": True,
                                               "who": f"{h.get('who', 'a run')}: clone {clone} left behind"})
        return True


def _ago(t) -> str:
    try:
        m = int((time.time() - float(t)) // 60)
    except (TypeError, ValueError):
        return "?"
    return f"{m} min" if m < 120 else f"{m // 60} h {m % 60} min"


def show(d: Optional[Path] = None) -> str:
    h, line = holder(d), waiting(d)
    out = ["Windows VM slot: " + (f"held by {h.get('who', 'someone')} ({h.get('kind', '?')}, {_ago(h.get('since'))})"
                                  if h is not None else "free")]
    for i, e in enumerate(line, 1):
        out.append(f"  waiting {i}: {e.get('who', '?')} ({e.get('kind', '?')}, {_ago(e.get('since'))})")
    if not line:
        out.append("  nobody waits")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="slot.py", description="The one Windows VM slot and its waiting line")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("take")
    t.add_argument("--who", required=True)
    t.add_argument("--kind", choices=KINDS, default="manual")
    t.add_argument("--hold-pid", type=int)
    t.add_argument("--clone")
    t.add_argument("--no-wait", action="store_true")
    t.add_argument("--max", type=float)
    t.add_argument("--pause", type=float, default=float(os.environ.get("WINVM_SLOT_LINE_PAUSE") or 30))
    r = sub.add_parser("release")
    r.add_argument("--hold-pid", type=int)
    r.add_argument("--clone")
    h = sub.add_parser("hand-to-clone")
    h.add_argument("--hold-pid", type=int, required=True)
    h.add_argument("--clone", required=True)
    s = sub.add_parser("show")
    s.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "take":
        ok = take(a.who, a.kind, a.hold_pid, a.clone, wait=not a.no_wait, max_wait=a.max, pause=a.pause,
                  say=lambda m: print(m, flush=True))
        return 0 if ok else BUSY
    if a.cmd == "release":
        release(a.hold_pid, a.clone)
        return 0
    if a.cmd == "hand-to-clone":
        return 0 if hand_to_clone(a.hold_pid, a.clone) else 1
    if a.json:
        print(json.dumps({"holder": holder(), "waiting": waiting()}))
    else:
        print(show())
    return 0


if __name__ == "__main__":
    sys.exit(main())
