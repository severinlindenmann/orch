"""Which programs orch started: launch records (concept §10, owner q3).

Every tick the loop reads orch's own run records (.orch/run/tickets/t_*.json: the helper's pid and agent pid with
their start times, checked against the OS so a reused pid never counts) and walks the process table below them.
Each program found there is recorded as {pid, start, ticket, run, name}; the record outlives the run, so a program
a finished helper left behind (its parent gone, now a child of launchd/init) is still known as "started by the helper
on ORCH-1234". A record is dropped as soon as its pid is gone or its start time differs (pid reused).

Never touched, whatever a rule says: pid 0/1, Monitor itself and its parents, the helper session itself (a helper is
stopped with `orch run stop`, never killed), processes of other users, and the never list below (system programs,
the person's desktop, orch itself, shared services such as the Simulator service a second run may use).
"""

from __future__ import annotations

import contextlib
import os
import re
import time
import unicodedata
from pathlib import Path

from .sample import Proc

START_SLACK_S = 3  # ps `etime` has 1 s steps and the clock moves between reads
LEFTOVER_AFTER_S = 600  # a finished run's program counts as left over after 10 minutes

NEVER = re.compile(
    r"^(launchd|kernel_task|WindowServer|loginwindow|Finder|Dock|SystemUIServer|ControlCenter|sshd|ssh-agent|"
    r"systemd|init|dbus-daemon|Xorg|gnome-shell|explorer\.exe|csrss\.exe|winlogon\.exe|services\.exe|"
    r"lsass\.exe|svchost\.exe|smss\.exe|wininit\.exe|dwm\.exe|tmux|screen|Terminal|iTerm2|login|"
    r"com\.apple\.CoreSimulator\.CoreSimulatorService|CoreSimulatorService|orch|orch\.exe)$"
)
ORCH_ITSELF = re.compile(r"(?:^|\s)-m\s+orch(?:_[a-z_]+)?(?:\s|$)|(?:^|[\\/])orch(?:\.exe)?(?:\s|$)")


def started_at(p: Proc, now: float) -> float | None:
    return round(now - p.age_s) if p.age_s is not None else None


def _children(table: list[Proc]) -> dict[int, list[Proc]]:
    kids: dict[int, list[Proc]] = {}
    for p in table:
        kids.setdefault(p.ppid, []).append(p)
    return kids


def below(roots: list[int], table: list[Proc]) -> list[Proc]:
    kids = _children(table)
    out: list[Proc] = []
    seen = set(roots) | {0, 1}
    todo = list(roots)
    while todo:
        for k in kids.get(todo.pop(), []):
            if k.pid not in seen:
                seen.add(k.pid)
                out.append(k)
                todo.append(k.pid)
    return out


def live_runs(root: Path) -> list[dict]:
    """[{ticket, run, roots: [pid...]}] of the helper runs that are alive now (core's run records)."""
    try:
        from orch import runs
    except ImportError:
        return []
    d = runs.run_dir(root) / "tickets"
    if d.is_symlink() or not d.is_dir():
        return []
    out = []
    for f in sorted(d.glob("t_*.json")):
        if f.is_symlink():
            continue
        rec = runs.read(root, f.stem)
        if not runs.snapshot(root, rec=rec).alive:
            continue
        roots = [p for p in (rec.get("pid"), rec.get("agent_pid")) if isinstance(p, int) and p > 1]
        out.append({"ticket": rec.get("ticket") or f.stem, "run": rec.get("run"), "roots": roots})
    return out


def update(owned: dict, runs_now: list[dict], table: list[Proc], now: float | None = None) -> dict:
    """The launch records after this tick: new programs below a live run are added, gone ones dropped, programs of
    runs that ended get `run_ended` (once). `owned` maps "pid:start" -> record."""
    now = time.time() if now is None else now
    by_pid = {p.pid: p for p in table}
    helper_pids = {r for run in runs_now for r in run["roots"]}
    live_run_ids = {run["run"] for run in runs_now}
    out: dict = {}
    for key, rec in owned.items():  # keep what still runs (same pid, same start)
        p = by_pid.get(rec.get("pid"))
        st = started_at(p, now) if p else None
        if p is None or st is None or abs(st - rec.get("start", -1e9)) > START_SLACK_S:
            continue
        if rec.get("run") not in live_run_ids and not rec.get("run_ended"):
            rec = {**rec, "run_ended": now}
        out[key] = rec
    for run in runs_now:
        for p in below(run["roots"], table):
            st = started_at(p, now)
            if st is None or p.pid in helper_pids:
                continue
            key = f"{p.pid}:{st}"
            if any(abs(st - r["start"]) <= START_SLACK_S and r["pid"] == p.pid for r in out.values()):
                continue
            out[key] = {
                "pid": p.pid,
                "start": st,
                "ticket": run["ticket"],
                "run": run["run"],
                "name": p.name,
                "seen": now,
            }
    return out


def owner_of(p: Proc, owned: dict, now: float) -> dict | None:
    st = started_at(p, now)
    if st is None:
        return None
    for rec in owned.values():
        if rec["pid"] == p.pid and abs(rec["start"] - st) <= START_SLACK_S:
            return rec
    return None


def protected(p: Proc, helper_pids: set[int], me: int | None = None) -> str | None:
    """Why this program is never touched, or None."""
    me = os.getpid() if me is None else me
    if p.pid <= 1 or p.pid == me:
        return "system"
    if p.pid in helper_pids:
        return "the helper itself (stop it with orch run stop)"
    if hasattr(os, "getuid") and p.uid is not None and p.uid != os.getuid():
        return "another user's"
    if NEVER.match(p.name):
        return "on the never list"
    if ORCH_ITSELF.search(p.args or p.name):
        return "orch itself"
    return None


# An app the person opened (owner's guard rails, ORCH-3577): a macOS app bundle's own program, or a Windows program
# installed for the person (Program Files, Store apps). Only a program with a launch record of a helper run may be
# stopped when it looks like one; a rule a person allowed wider never reaches the person's open apps.
_APP_RE = re.compile(
    r"\.app/Contents/|[A-Za-z]:\\Program Files( \(x86\))?\\|\\WindowsApps\\",
    re.IGNORECASE,
)
APP_READ = 400  # the start of the command line: the program path and its first words


def open_app(p: Proc) -> bool:
    """Does this program look like an app the person opened (or a helper program of one, e.g. a browser's renderer)?
    Read from the start of its command line, quotes and spaces in the path included; never stored. When unsure it
    says yes: a rule then leaves the program alone."""
    return bool(_APP_RE.search((p.args or p.name or "")[:APP_READ]))


def ancestors(pid: int, table: list[Proc]) -> set[int]:
    parent = {p.pid: p.ppid for p in table}
    out: set[int] = set()
    while pid in parent and pid not in out and pid > 1:
        out.add(pid)
        pid = parent[pid]
    return out


def still_same(pid: int, start: float) -> bool:
    """Right before a signal: the OS still reports this pid with this start time (pid reuse guard).

    On macOS and Linux the start is read the way the sample read it (now minus the age `ps` reports), so a clock
    that was moved or stepped since then does not hide a real program. Windows asks the system for the start time.
    """
    if os.name != "nt":
        from .sample import _out, parse_etime

        age = parse_etime(_out(["ps", "-o", "etime=", "-p", str(int(pid))], timeout=5))
        return age is not None and abs(time.time() - age - start) <= START_SLACK_S
    from calendar import timegm

    try:
        from orch.procs import pid_started
    except ImportError:
        return False
    iso = pid_started(pid)
    if not iso:
        return False
    try:
        t = timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))  # pid_started speaks UTC
    except ValueError:
        return False
    return abs(t - start) <= START_SLACK_S


# ---------------------------------------------------------------- programs of deleted copies (ORCH-4025)
# A program a helper left behind before Monitor saw it (or whose run record is gone) has no launch record. What
# still marks it: it runs from a helper copy or a test folder that was deleted since (a click-through server of a
# removed worktree, a debug relay built there). Such a program can never work again; it is left over once it is
# a child of launchd/init and older than LEFTOVER_AFTER_S. Its children go with it (stop_programs).


def copy_roots(root: Path | None = None) -> list[Path]:
    """Folders whose sub-folders are throwaway copies: orch's helper copies, test homes, ~/orch-wt."""
    home = Path(os.path.expanduser("~"))
    out = [home / ".orch-test", home / "orch-wt"]
    if root is not None:
        with contextlib.suppress(Exception):  # an older orch: the two folders above only
            from orch import worktrees

            d = worktrees.copies_dir(Path(root))
            if d is not None:
                out.append(d)
    return out


INTERPRETER = re.compile(r"^(python[0-9.]*|Python|node|bash|sh|zsh|ruby|perl|deno|bun)$")


_PROJECT_BEFORE = re.compile(r"(?:^|\s)--project(?:=|\s+)$")


def _runs_from(before: str) -> bool:
    """Is the path that follows `before` on a command line one the program runs from: the program file (nothing
    before it), the script an interpreter runs (its first argument that is not an option) or uv's --project
    folder? A file named only as data (an editor opening a file) is not. When unsure: no."""
    if not before:
        return True
    if _PROJECT_BEFORE.search(before):
        return True
    if not before[-1].isspace():
        return False  # the root is only the end of a longer path
    words = before.split()
    if not words or not all(w.startswith("-") for w in words[1:]):
        return False
    return bool(INTERPRETER.match(os.path.basename(words[0])))


def _same(name: str) -> str:
    """A folder name as a disk that ignores case and the form of umlauts compares it."""
    return unicodedata.normalize("NFC", name).casefold()


def gone_copy(args: str, roots: list[Path], listdir=os.listdir) -> str | None:
    """The deleted copy folder a program runs from (root/<name> no longer there), else None.

    The copy root is looked for in the command line as text, never in words cut at spaces (ORCH-5480): the
    system gives the line without quotes, so a folder "my home" must not read as a deleted "my", and a root
    "My Work/.orch-test" must still be found. A folder counts as deleted only when no folder that is in the root
    fits what follows on the line. When unsure: not deleted. The name given back is the first word of the
    deleted folder's name."""
    args = args or ""
    for r in roots:
        rs = str(r).rstrip(os.sep) + os.sep
        at = args.find(rs)
        there = None
        while at >= 0:
            rest = args[at + len(rs) :]
            name = re.split(r"[\s" + re.escape(os.sep) + "]", rest, maxsplit=1)[0]
            if name and name not in (".", "..") and _runs_from(args[:at]):
                if there is None:
                    try:
                        there = [_same(n) for n in listdir(str(r))]
                    except OSError:
                        break  # the root itself is missing or can not be read
                low = _same(rest)
                if not any(low.startswith(n) and (low[len(n) :][:1] in ("", os.sep) or low[len(n)].isspace())
                           for n in there):  # fmt: skip
                    return rs + name
            at = args.find(rs, at + 1)
    return None


def deleted_copy_programs(
    table: list[Proc], helper_pids: set[int], roots: list[Path], now: float, listdir=os.listdir
) -> list[tuple[Proc, str]]:
    """[(program, its deleted folder)]: children of launchd/init of this user, older than LEFTOVER_AFTER_S, not
    protected, that run from a deleted copy (their children are stopped with them, so only the top one)."""
    out = []
    for p in table:
        if p.ppid != 1 or p.age_s is None or p.age_s < LEFTOVER_AFTER_S or protected(p, helper_pids):
            continue
        gone = gone_copy(p.args, roots, listdir)
        if gone:
            out.append((p, gone))
    return out
