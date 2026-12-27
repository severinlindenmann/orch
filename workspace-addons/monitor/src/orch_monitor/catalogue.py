"""The clean catalogue: the only things Monitor may ever remove or prune (concept §5, owner q4).

Every entry is code with tests, never a path from a rule or a helper ("never user files"). Folder entries have a
fixed root, a name pattern and an age; a candidate is only ever a direct child of its root, owned by this user, not a
link or junction, not in use by a running process, and its identity (device + inode + mtime) is checked again right
before it is removed. Read-only test leftovers (pytest `garbage-*`) are made writable first, never followed through
links (core worktrees.rmtree_nofollow).

Command entries run one fixed prune command of a tool (uv, npm, simctl); they never take a path.

Measure-only entries (orch's own folder, helper copies) give sizes for suggest/tell rules and can not be cleaned.
"""

from __future__ import annotations

import contextlib
import fnmatch
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

GB = 1024**3
SIZE_BUDGET_S = 3.0  # a size walk stops after this; never walk the disk on a timer (addendum point 3)
SIZE_MAX_ENTRIES = 200_000
_UUID = re.compile(r"[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}")


@dataclass
class Candidate:
    path: str  # absolute path (folders) or the entry name (commands)
    size_bytes: int
    age_h: float
    ident: tuple | None = None  # (st_dev, st_ino, st_mtime_ns) when found


def home() -> Path:
    return Path(os.path.expanduser("~"))


def _tmp() -> Path:
    return Path(tempfile.gettempdir())


def _user() -> str:
    try:
        import getpass

        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return "user"


# (root, [(name pattern, minimum age in hours)]) - the same patterns the hand-made disk-clean.sh used, so that
# script can go (R4.6, ORCH-3562 c7). Ages are of the folder and everything in its top two levels.
def _folder_rules() -> dict[str, tuple[Path, list[tuple[str, float]]]]:
    test = home() / ".orch-test"
    return {
        "test-homes": (
            test,
            [("orch-check-*", 4), ("e2e-*", 4), ("clickthrough-*", 24), ("pr[0-9]*", 24), ("pytest-*", 24)],
        ),
        "pytest-temp": (_tmp() / f"pytest-of-{_user()}", [("pytest-*", 0.5)]),
        "vm-run-logs": (test / "winvm-runs", [("20[0-9][0-9]*", 72)]),
        # one folder per project (<name>-<28 letters>); Xcode builds it again. Its shared caches stay.
        "xcode-build-data": (
            home() / "Library" / "Developer" / "Xcode" / "DerivedData",
            [("*-" + "[a-z]" * 28, DERIVED_DAYS * 24)],
        ),
    }


DERIVED_DAYS = RUNTIME_DAYS = 14  # Xcode build data / Simulator systems not used for this long can go

COMMANDS = {
    "orch-data": "Old run logs, left-over temp files and details of old runs in this workspace, past their limit "
    "(orch doctor data).",
    "simulator-systems": f"Simulator systems not used for {RUNTIME_DAYS} days (simctl); Xcode downloads one again "
    "when it is needed.",
    "uv-cache": "Prunes the uv download cache (uv cache prune): unused packages go, nothing in use.",
    "npm-cache": "Checks and tidies the npm cache (npm cache verify): broken and unused entries go.",
    "simulators-unavailable": "Removes Simulator devices whose system is no longer installed (simctl).",
}
MEASURE_ONLY = {
    "orch-folders": "orch's own folder in this workspace (.orch): tickets, files, logs.",
    "helper-worktrees": "Copies of the project orch made for helpers.",
}
FOLDERS = {
    "test-homes": "Test folders of finished runs (~/.orch-test).",
    "pytest-temp": "Old test temp folders (pytest).",
    "vm-run-logs": "Windows test run folders older than 3 days.",
    "xcode-build-data": f"Xcode build data of projects not built for {DERIVED_DAYS} days; Xcode makes it again.",
}
ENTRIES = {**FOLDERS, **COMMANDS}  # what clean may take
ALL = {**ENTRIES, **MEASURE_ONLY}


# ---------------------------------------------------------------- helpers


def _walk(path: str, end: float, most: int) -> tuple[int, int, bool]:
    """(bytes, entries seen, seen whole) of a folder; never follows links, stops at `end` or after `most` entries."""
    total, seen = 0, 0
    stack = [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    seen += 1
                    if seen > most or time.monotonic() > end:
                        return total, seen, False
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total, seen, True


_walked: dict[str, dict[str, int]] = {}  # big folder -> {folder two levels down: bytes}, kept by the running loop


def _size(path: Path, budget: float = SIZE_BUDGET_S, remember: bool = False) -> int:
    """Bytes in a folder in a capped time, links never followed. Exact when the walk sees all of it. A folder too
    big for that is estimated: the folders two levels down are walked in random order, and their average counts
    for the ones not reached. One look sees few of them and packages differ a lot in size, so with `remember` the
    next look goes on with the others and the number gets better. Only the part seen is no size: a uv cache of
    many GB looked like 0.3 GB, so its rule never fired (23 Dec 2026)."""
    end = time.monotonic() + budget
    total, units = 0, [str(path)]
    for _ in range(2):  # only listed; what half the time does not reach stays one unit
        below: list[str] = []
        for u in units:
            if time.monotonic() > end - budget / 2:
                below.append(u)
                continue
            try:
                with os.scandir(u) as it:
                    for e in it:
                        with contextlib.suppress(OSError):
                            if e.is_dir(follow_symlinks=False):
                                below.append(e.path)
                            elif e.is_file(follow_symlinks=False):
                                total += e.stat(follow_symlinks=False).st_size
            except OSError:
                continue
        units = below
    random.shuffle(units)
    old = _walked.get(str(path), {}) if remember else {}
    known = {u: old[u] for u in units if u in old}
    if len(known) == len(units):  # all seen: start again, folders change
        known = {}
    left = SIZE_MAX_ENTRIES
    for u in units:
        if u in known:
            continue
        size, seen, whole = _walk(u, end, left)
        left -= seen
        # a part counts only when it is over the average already, or when there is nothing else
        if whole or not known or size * len(known) > sum(known.values()):
            known[u] = size
        if not whole:
            break
    if remember:
        _walked[str(path)] = known
    return total + (sum(known.values()) * len(units) // len(known) if known else 0)


def _is_link(p: Path) -> bool:
    from orch.runfiles import is_link

    return is_link(p)


def _newest_mtime(path: Path, depth: int = 2) -> float:
    newest = 0.0
    stack = [(path, 0)]
    while stack:
        d, lvl = stack.pop()
        try:
            st = d.lstat()
        except OSError:
            continue
        newest = max(newest, st.st_mtime)
        if lvl < depth and d.is_dir() and not d.is_symlink():
            with contextlib.suppress(OSError):
                stack.extend((c, lvl + 1) for c in d.iterdir())
    return newest


def _ident(p: Path) -> tuple | None:
    try:
        st = p.lstat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_mtime_ns)


def _own(p: Path) -> bool:
    try:
        return not hasattr(os, "getuid") or p.lstat().st_uid == os.getuid()
    except OSError:
        return False


def _in_use(path: Path, cwds: list[str] | None) -> bool:
    if cwds is None:
        # The list could not be read. Windows never gives one (it refuses to remove an open folder itself);
        # elsewhere lsof is missing or took too long, often under load: unknown counts as in use, never as free.
        return os.name != "nt"
    p = os.path.normcase(os.path.normpath(str(path)))
    for c in cwds:
        c = os.path.normcase(os.path.normpath(c))
        if c == p or c.startswith(p.rstrip(os.sep) + os.sep):
            return True
    return False


def process_dirs() -> list[str] | None:
    try:
        from orch.doctorpass import process_dirs as core_dirs
    except ImportError:
        return None
    return core_dirs()


# ---------------------------------------------------------------- find


def find(entry: str, root: Path | None = None, now: float | None = None, cwds: list[str] | None = None) -> list:
    """The candidates of one entry that may go now (folders), or [one candidate] when a command entry has
    something to do. Read-only."""
    now = time.time() if now is None else now
    if entry == "xcode-build-data" and _xcode_runs():
        return []
    if entry == "orch-data":
        n = _orch_data(root)
        return [Candidate(entry, n["bytes"], 0.0)] if n["count"] else []
    if entry == "simulator-systems":
        return [Candidate(entry, 0, 0.0)] if _unused_systems() else []
    if entry in FOLDERS:
        base, pats = _folder_rules()[entry]
        if not base.is_dir() or _is_link(base):
            return []
        out = []
        end = time.monotonic() + SIZE_BUDGET_S  # sizes of all candidates together; then 0 (not known)
        try:
            kids = sorted(base.iterdir())
        except OSError:
            return []
        for c in kids:
            age_need = next((a for pat, a in pats if fnmatch.fnmatchcase(c.name, pat)), None)
            if age_need is None or _is_link(c) or not c.is_dir() or not _own(c):
                continue
            age_h = (now - _newest_mtime(c)) / 3600
            if age_h < age_need or _in_use(c, cwds):
                continue
            left = end - time.monotonic()
            size = _size(c, min(0.5, left)) if left > 0 else 0
            out.append(Candidate(str(c), size, round(age_h, 1), _ident(c)))
        return out
    if entry in COMMANDS:
        size = measure(entry, root)["size_gb"]
        return [Candidate(entry, int((size or 0) * GB), 0.0)] if _tool(entry) else []
    return []


def _cache_dirs(entry: str) -> list[Path]:
    h = home()
    if entry == "uv-cache":
        out = [h / ".cache" / "uv"]
        if sys.platform == "darwin":
            out.append(h / "Library" / "Caches" / "uv")
        if os.name == "nt":
            out.append(Path(os.environ.get("LOCALAPPDATA", h / "AppData" / "Local")) / "uv" / "cache")
        return out
    if entry == "npm-cache":
        return (
            [h / ".npm" / "_cacache"]
            if os.name != "nt"
            else [Path(os.environ.get("LOCALAPPDATA", h / "AppData" / "Local")) / "npm-cache" / "_cacache"]
        )
    if entry == "simulators-unavailable":
        return [h / "Library" / "Developer" / "CoreSimulator" / "Devices"]
    return []


def measure(entry: str, root: Path | None = None) -> dict:
    """{size_gb, count, can_go_gb} of one entry (time-capped)."""
    if entry in FOLDERS:
        base, _ = _folder_rules()[entry]
        cands = find(entry, root, cwds=[])  # a size estimate only: nothing is removed here
        size = _size(base) if base.is_dir() and not _is_link(base) else 0
        return {
            "size_gb": round(size / GB, 2),
            "count": len(cands),
            "can_go_gb": round(sum(c.size_bytes for c in cands) / GB, 2),
        }
    if entry == "orch-data":
        n = _orch_data(root)
        gb = round(n["bytes"] / GB, 2)
        return {"size_gb": gb, "count": n["count"], "can_go_gb": gb}
    if entry == "simulator-systems":
        return {"size_gb": 0.0, "count": len(_unused_systems()), "can_go_gb": 0.0}
    if entry == "orch-folders" and root is not None:
        size = _size(Path(root) / ".orch")
        return {"size_gb": round(size / GB, 2), "count": 0, "can_go_gb": 0.0}
    if entry == "helper-worktrees" and root is not None:
        try:
            from orch import worktrees

            u = worktrees.usage(Path(root), seconds=SIZE_BUDGET_S)
            d = worktrees.copies_dir(Path(root)) if u.get("partial") else None
            if d is not None and not _is_link(d):  # it stopped early: its bytes are only the part it saw
                u["bytes"] = max(u["bytes"], _size(d, remember=True))
        except Exception:  # noqa: BLE001 - no copies here
            u = {"bytes": 0, "copies": 0}
        return {"size_gb": round(u.get("bytes", 0) / GB, 2), "count": u.get("copies", 0), "can_go_gb": 0.0}
    if entry in COMMANDS:
        size = sum(_size(d, remember=True) for d in _cache_dirs(entry) if d.is_dir() and not _is_link(d))
        count = 1 if size and _tool(entry) else 0
        if entry == "simulators-unavailable":
            count = len(_unavailable_sims())
            size = 0
        return {"size_gb": round(size / GB, 2), "count": count, "can_go_gb": round(size / GB, 2)}
    return {"size_gb": 0.0, "count": 0, "can_go_gb": 0.0}


def _tool(entry: str) -> str | None:
    name = {
        "uv-cache": "uv",
        "npm-cache": "npm",
        "simulators-unavailable": "xcrun",
        "simulator-systems": "xcrun",
    }.get(entry)
    if not name:
        return None
    if name == "xcrun" and sys.platform != "darwin":
        return None
    extra = os.pathsep.join(["/opt/homebrew/bin", "/usr/local/bin", str(home() / ".local" / "bin")])
    return shutil.which(name) or shutil.which(name, path=extra)


_cmd_run = subprocess.run  # tests patch this name


def _unavailable_sims() -> list[str]:
    exe = _tool("simulators-unavailable")
    if not exe:
        return []
    try:
        r = _cmd_run(
            [exe, "simctl", "list", "devices", "unavailable"],
            capture_output=True,
            text=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if "(unavailable" in ln]


def _orch_data(root: Path | None) -> dict:
    """What the core's daily clean-up would take now: {"count", "bytes"}; nothing with an older core."""
    try:
        from orch import datalimits

        return datalimits.can_go(Path(root)) if root is not None else {"count": 0, "bytes": 0}
    except Exception:  # noqa: BLE001
        return {"count": 0, "bytes": 0}


def _unused_systems() -> list[str]:
    """The Simulator systems simctl itself would delete (a dry run). An older Xcode without that: none."""
    exe = _tool("simulator-systems")
    if not exe:
        return []
    argv = [exe, "simctl", "runtime", "delete", "--notUsedSinceDays", str(RUNTIME_DAYS), "--dry-run"]
    try:
        r = _cmd_run(argv, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if _UUID.search(ln)] if r.returncode == 0 else []


def _xcode_runs() -> bool:
    """Xcode or a build runs now (or that cannot be told): its build data stays."""
    if sys.platform != "darwin":
        return False
    argv = ["/usr/bin/pgrep", "-x", "Xcode|xcodebuild|XCBBuildService|SWBBuildService"]
    try:
        r = _cmd_run(argv, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return True
    return r.returncode != 1  # 1 = nothing found


# ---------------------------------------------------------------- clean


def _make_writable(func, path, _exc):
    """rmtree's error hook: pytest's garbage-* folders are read-only; make the parent writable and retry once."""
    with contextlib.suppress(OSError):
        os.chmod(os.path.dirname(path), 0o700)
        if not os.path.islink(path):
            os.chmod(path, 0o700)
        func(path)


def _rmtree(p: Path) -> bool:
    try:
        from orch.worktrees import rmtree_nofollow

        if rmtree_nofollow(p):
            return True
    except Exception:  # noqa: BLE001, S110 - fall back to the plain walk below (also never follows links)
        pass
    if _is_link(p) or not p.is_dir():
        return False
    if sys.version_info >= (3, 12):
        shutil.rmtree(p, onexc=_make_writable)
    else:
        shutil.rmtree(p, onerror=_make_writable)
    return not p.exists()


def clean(entry: str, cands: list[Candidate], root: Path | None = None) -> list[dict]:
    """Remove exactly these candidates (checked again now) or run the entry's fixed prune command.
    [{path, ok, freed_gb, why?}]. Never raises."""
    out: list[dict] = []
    if entry == "orch-data":
        from orch import datalimits

        done = datalimits.clean(Path(root)) if root is not None else None
        if done is None:
            return [{"path": entry, "ok": False, "freed_gb": 0.0, "why": "another clean-up of it runs right now"}]
        return [{"path": entry, "ok": not done["failed"], "freed_gb": round(done["freed_mb"] / 1024, 2)}]
    if entry == "xcode-build-data" and _xcode_runs():
        return [{"path": c.path, "ok": False, "freed_gb": 0.0, "why": "Xcode is running"} for c in cands]
    if entry in FOLDERS:
        base, pats = _folder_rules()[entry]
        cwds = process_dirs()
        for c in cands:
            p = Path(c.path)
            why = None
            if p.parent != base or _is_link(base) or _is_link(p):
                why = "not a plain folder in its place"
            elif not any(fnmatch.fnmatchcase(p.name, pat) for pat, _ in pats):
                why = "not a known throwaway name"
            elif c.ident is not None and _ident(p) != c.ident:
                why = "changed since it was found"
            elif not _own(p):
                why = "not this user's"
            elif _in_use(p, cwds):
                why = "in use by a running program"
            if why:
                out.append({"path": c.path, "ok": False, "freed_gb": 0.0, "why": why})
                continue
            try:
                ok = _rmtree(p)
            except OSError as e:
                ok, why = False, type(e).__name__
            out.append(
                {
                    "path": c.path,
                    "ok": ok,
                    "freed_gb": round(c.size_bytes / GB, 2) if ok else 0.0,
                    **({"why": why or "could not remove all of it"} if not ok else {}),
                }
            )
        return out
    if entry in COMMANDS:
        exe = _tool(entry)
        if not exe:
            return [{"path": entry, "ok": False, "freed_gb": 0.0, "why": "the tool is not installed"}]
        before = measure(entry, root)["size_gb"]
        argv = {
            "uv-cache": [[exe, "cache", "prune"]],
            "npm-cache": [[exe, "cache", "verify"]],
            "simulators-unavailable": [[exe, "simctl", "delete", "unavailable"]],
            "simulator-systems": [[exe, "simctl", "runtime", "delete", "--notUsedSinceDays", str(RUNTIME_DAYS)]],
        }[entry]
        if entry == "uv-cache":  # both uv caches (the default one and ~/.cache/uv), like disk-clean.sh
            argv = [argv[0]] + [
                [exe, "cache", "prune", "--cache-dir", str(d)]
                for d in _cache_dirs(entry)
                if d.is_dir() and not _is_link(d)
            ]
        ok = True
        for a in argv:
            try:
                r = _cmd_run(a, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL, check=False)
                ok = ok and r.returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
        after = measure(entry, root)["size_gb"]
        return [{"path": entry, "ok": ok, "freed_gb": round(max(0.0, before - after), 2)}]
    return [{"path": entry, "ok": False, "freed_gb": 0.0, "why": "Monitor does not clean this"}]
