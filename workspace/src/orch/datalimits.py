"""Limits for orch's own data: one quiet pass a day, no AI call (ORCH-5937).

What it takes, and only that:
- run logs (`.orch/run/logs/*.log`) not written for `data.run_days` days; a bigger one than `data.run_log_mb`
  keeps its start and its end, with one line that says what was cut. Never the log of a run that still has
  its claim, and never one written to in the last hour.
- temp files of the ticket index that a killed process left (the writer removes its own otherwise).
- the details of the activity record, by the record's own settings (insights.keep_days, insights.max_mb).
  Never those of a run that still has its claim, nor of the newest run of a ticket that is Working or Waiting.
- the run files of the record that are as old and that nothing reads any more (contracts/activity.md,
  Retention): each is folded into the daily counts first, so the usage counts stay the same (#6658).

Tickets and their files are the person's: never touched. `show` only lists big files on tickets closed long
ago.
The debug log limits itself (diag.prune). An add-on limits its own data itself.

`soon` starts the pass in the background when the last one is a day old; `orch doctor data` shows,
`orch doctor data --clean` runs it now, `--clean --dry-run` only says what would go. The background pass
rests as long as it works. One that is stopped halfway goes on at the next start. Every part is on its own:
one that fails never stops the others.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import config, procs, runs

MB = 1024**2
DAY = 86400
QUIET_S = 3600  # a log written to in the last hour is left alone, whatever its claim says
ASK_EVERY = 600  # seconds between two background starts
KEEP_HEAD = MB  # of a log that is cut: its first part (how the run started)
BIG_FILE = 50 * MB
CLOSED_DAYS = 90
CLOSED = ("done", "dropped")
LISTED = 20
_LOG = re.compile(r"(t_[a-z0-9]{6,16})-[A-Za-z0-9_-]{1,64}\.log")
_TMP = re.compile(r"ticket-index\.json\.[0-9a-f]{8}\.tmp")
STATE = "data-limits.json"


def _plain(p: Path) -> os.stat_result | None:
    """The stat of a plain file (never a link, a folder or a special file), else None."""
    try:
        st = p.lstat()
    except OSError:
        return None
    return st if stat.S_ISREG(st.st_mode) else None


def _files(folder: Path, name: re.Pattern) -> list[tuple[Path, os.stat_result]]:
    if folder.is_symlink():
        return []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    found = ((folder / n, _plain(folder / n)) for n in names if name.fullmatch(n))
    return [(p, st) for p, st in found if st is not None]


def _logs(root: Path, now: float) -> tuple[list, list]:
    """(logs too old, logs too big) that no run needs, each as (path, stat)."""
    old, big = [], []
    keep, most = (
        config.data_limit(root, "data.run_days") * DAY,
        config.data_limit(root, "data.run_log_mb") * MB,
    )
    for p, st in _files(root / ".orch" / "run" / "logs", _LOG):
        age = now - st.st_mtime
        if age < QUIET_S or not (age > keep or st.st_size > most) or _claimed(root, p):
            continue
        (old if age > keep else big).append((p, st))
    return old, big


def _claimed(root: Path, log: Path) -> bool:
    """A run of this ticket still has its claim (or that cannot be told): its logs stay as they are."""
    try:
        return runs.record_path(root, _LOG.fullmatch(log.name)[1]).exists()
    except Exception:  # noqa: BLE001
        return True


def _leftovers(root: Path, now: float) -> list:
    return [(p, st) for p, st in _files(root / ".orch" / "run", _TMP) if now - st.st_mtime > DAY]


def _same(p: Path, st: os.stat_result) -> bool:
    n = _plain(p)
    return n is not None and (n.st_ino, n.st_size, n.st_mtime_ns) == (st.st_ino, st.st_size, st.st_mtime_ns)


def cut_log(p: Path, most: int) -> int:
    """Keep the first KEEP_HEAD bytes and the end of a log, whole lines, at most `most` bytes. Written
    beside it and put in its place in one step. Bytes freed."""
    size = p.stat().st_size
    head_n = min(KEEP_HEAD, most // 4)
    tail_n = most - head_n - 200  # room for the line in between
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(p, "rb") as f:
            head = f.read(head_n)
            head = head[: head.rfind(b"\n") + 1] or head
            f.seek(size - tail_n)
            tail = f.read(tail_n)
        nl = tail.find(b"\n")
        tail = tail[nl + 1 :] if 0 <= nl < len(tail) - 1 else tail
        gone = size - len(head) - len(tail)
        line = f"\n[orch cut {-(-gone // MB)} MB here: a run log keeps at most {most // MB} MB]\n".encode()
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(head + line + tail)
        st = p.stat()
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))  # its age stays, so it still goes in time
        os.replace(tmp, p)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
    return size - p.stat().st_size


def _take(root: Path, items: list, act) -> tuple[int, int]:
    """act(path) for each log under its ticket's run lock, looked at again first. (how many, bytes freed)"""
    n = freed = 0
    for p, st in items:
        try:
            with runs.locked(root, _LOG.fullmatch(p.name)[1], wait=1.0):
                if _claimed(root, p) or not _same(p, st):
                    continue
                freed += act(p, st)
                n += 1
        except Exception:  # noqa: BLE001, S112 - busy, or open in another program (Windows): the next pass
            continue
    return n, freed


def _remove(p: Path, st: os.stat_result) -> int:
    p.unlink()
    return st.st_size


def _clean_logs(root: Path, now: float) -> dict:
    old, big = _logs(root, now)
    most = config.data_limit(root, "data.run_log_mb") * MB
    n, freed = _take(root, old, _remove)
    cut, cut_freed = _take(root, big, lambda p, _st: cut_log(p, most))
    return {"count": n + cut, "freed": freed + cut_freed}


def _clean_leftovers(root: Path, now: float) -> dict:
    n = freed = 0
    for p, st in _leftovers(root, now):
        with contextlib.suppress(OSError):
            if _same(p, st):
                freed += _remove(p, st)
                n += 1
    return {"count": n, "freed": freed}


def _live(root: Path) -> dict[str, str]:
    """The runs tickets claim now, by ticket. A claim that cannot be read raises: then no detail goes in this
    pass."""
    folder = runs.run_dir(root) / "tickets"
    claims = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("t_*.json")}
    return {tid: str(c["run"]) for tid, c in claims.items() if c.get("run")}


def _held(root: Path, live: dict[str, str]) -> frozenset[str]:
    """The tickets that are worked on or wait and have no claimed run (that one is their newest, and stays
    already): the details of their newest run stay."""
    from orch import tickets

    open_ = (t["id"] for t in tickets.list_all(root) if t.get("status") in ("active", "waiting"))
    return frozenset(open_) - live.keys()


def _rester():
    """Called between small steps: after 0.2 s of work it rests as long as it worked."""
    since = time.monotonic()

    def rest():
        nonlocal since
        worked = time.monotonic() - since
        if worked >= 0.2:
            time.sleep(min(worked, 2.0))
            since = time.monotonic()

    return rest


def _clean_record(root: Path, now: float, **how) -> dict:
    from orch import cli_record

    if not any((root / ".orch" / "record" / part).is_dir() for part in ("detail", "runs")):
        return {"count": 0, "freed": 0}
    when = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    live = _live(root)
    res = cli_record.prune_details(root, when, frozenset(live.values()), held=_held(root, live), **how)
    gone = {*res["delete_detail"], *res["delete_run"]}
    return {
        "count": len(gone),
        "freed": int((res["freed_mb"] + res["runs_mb"]) * MB),
        "files": res["files"],
        "details": {
            "runs": len(res["delete_detail"]),
            "files": res["files"],
            "mb": round(res["freed_mb"], 1),
        },
        "folded": {"runs": len(res["delete_run"]), "mb": round(res["runs_mb"], 1)},
    }


PARTS = {  # name -> (words, clean)
    "logs": ("run logs", _clean_logs),
    "leftovers": ("left-over temp files", _clean_leftovers),
    "record": ("details of old runs", _clean_record),
}


# ------------------------------------------------------------------------------------------------ show


def _size(folder: Path, end: float) -> tuple[int, bool]:
    """(bytes, seen whole): links never followed; stops at `end`."""
    total, stack = 0, [str(folder)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if time.monotonic() > end:
                        return total, False
                    with contextlib.suppress(OSError):
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total, True


def big_ticket_files(root: Path, now: float) -> list[dict]:
    """Files over BIG_FILE on tickets closed for CLOSED_DAYS, biggest first. Only listed: the person's."""
    from orch import ticketindex, tickets

    out = []
    for t in tickets.list_all(root):
        if t.get("status") not in CLOSED:
            continue
        at = ticketindex.event_at(t)
        if at is None or now - at < CLOSED_DAYS * DAY:
            continue
        stack = [root / ".orch" / "tickets" / t["id"]]
        while stack:
            d = stack.pop()
            if d.is_symlink():
                continue
            with contextlib.suppress(OSError):
                for e in os.scandir(d):
                    if e.is_dir(follow_symlinks=False):
                        stack.append(Path(e.path))
                    elif (
                        e.is_file(follow_symlinks=False)
                        and (n := e.stat(follow_symlinks=False).st_size) > BIG_FILE
                    ):
                        path = Path(e.path).relative_to(root).as_posix()
                        out.append({"ticket": t.get("key") or t["id"], "path": path, "mb": round(n / MB)})
    return sorted(out, key=lambda r: -r["mb"])


def can_go(root: Path, now: float | None = None) -> dict:
    """What the next pass takes of the logs and the leftovers: {"count", "bytes"}. Cheap and read-only (the
    record's details are not counted: that needs a look into every run)."""
    now = time.time() if now is None else now
    old, big = _logs(root, now)
    left = _leftovers(root, now)
    most = config.data_limit(root, "data.run_log_mb") * MB
    size = sum(st.st_size for _, st in old + left) + sum(st.st_size - most for _, st in big)
    return {"count": len(old) + len(big) + len(left), "bytes": size}


def show(root: Path, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    base = root / ".orch"
    folders = []
    for name, label in (
        ("tickets", "Tickets and their files"),
        ("record", "Activity record"),
        ("run", "Runs and their logs"),
        ("cache", "Search index and other caches"),
        ("diag", "Debug log and problem reports"),
        ("addons", "Add-ons"),
    ):
        if (base / name).is_dir() and not (base / name).is_symlink():
            size, whole = _size(base / name, time.monotonic() + 5)
            folders.append({"folder": name, "label": label, "mb": round(size / MB), "whole": whole})
    go = can_go(root, now)
    return {
        "folders": folders,
        "can_go": {"count": go["count"], "mb": round(go["bytes"] / MB)},
        "big_files": big_ticket_files(root, now),
        "limits": {k: config.data_limit(root, k) for k in config.DATA_KEYS}
        | {
            "insights.keep_days": config.record_keep_days(root),
            "insights.max_mb": config.record_max_mb(root),
        },
        "last": last(root),
    }


def text(res: dict) -> str:
    out = ["orch's own data in this workspace:"]
    for f in res["folders"]:
        out.append(f"  {f['label']}: {'' if f['whole'] else 'more than '}{f['mb']} MB")
    lim = res["limits"]
    out.append(
        f"Kept: run logs {lim['data.run_days']} days and at most {lim['data.run_log_mb']} MB each; details "
        f"of runs {lim['insights.keep_days']} days and at most {lim['insights.max_mb']} MB; search index at "
        f"most {lim['data.search_index_mb']} MB. Tickets and their files stay."
    )
    n = res["can_go"]
    out.append(
        f"Can go now: {n['count']} old or too big logs and temp files, {n['mb']} MB (once a day by itself)."
        if n["count"]
        else "No old logs or temp files to clean."
    )
    big = res["big_files"]
    if big:
        out.append(f"Big files on tickets closed for {CLOSED_DAYS} days or more (never removed by orch):")
        out += [f"  {b['ticket']}  {b['mb']} MB  {b['path']}" for b in big[:LISTED]]
        if len(big) > LISTED:
            out.append(f"  and {len(big) - LISTED} more")
    return "\n".join(out)


# ------------------------------------------------------------------------------------------------ the pass


def _state(root: Path) -> Path:
    return runs.run_dir(root) / STATE


def last(root: Path) -> dict | None:
    try:
        doc = json.loads(_state(root).read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) and isinstance(doc.get("t"), int | float) else None
    except (OSError, ValueError):
        return None


def due(root: Path, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    was = last(root)
    return was is None or not 0 <= now - was["t"] < DAY  # a time in the future is not believed


def clean(root: Path, now: float | None = None, only_due: bool = False) -> dict | None:
    """One pass over every part. None: another one runs now. `only_due`: {"skipped": True} when today's is
    done."""
    now = time.time() if now is None else now
    with procs.file_lock(runs.run_dir(root) / "data-limits.lock", wait=0.5) as got:
        if not got:
            return None
        if only_due and not due(root, now):
            return {"skipped": True}
        parts, failed = {}, []
        for name, (_words, act) in PARTS.items():
            try:
                gentle = {"rest": _rester()} if only_due and name == "record" else {}
                r = act(root, now, **gentle)
                parts[name] = {"count": r["count"], "freed_mb": round(r["freed"] / MB, 1)}
            except Exception as e:  # noqa: BLE001 - never stops the other parts
                failed.append({"part": name, "why": type(e).__name__})
        doc = {
            "t": now,
            "at": datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "parts": parts,
            "failed": failed,
            "count": sum(p["count"] for p in parts.values()),
            "freed_mb": round(sum(p["freed_mb"] for p in parts.values()), 1),
        }
        with contextlib.suppress(OSError):  # a full disk: what was freed is freed; the next pass writes it
            runs._atomic(_state(root), json.dumps(doc) + "\n")
    from orch import diag

    diag.log(
        "data.cleaned", "info", root=root, count=doc["count"], freed_mb=doc["freed_mb"], failed=len(failed)
    )
    return doc


def dry_run(root: Path, now: float | None = None) -> dict:
    """What `clean` would take now, part by part. Removes nothing."""
    now = time.time() if now is None else now
    logs = can_go(root, now)
    out = {"dry_run": True, "logs": {"count": logs["count"], "mb": round(logs["bytes"] / MB, 1)}}
    try:
        r = _clean_record(root, now, dry_run=True)
        nothing = {"runs": 0, "files": 0, "mb": 0.0}
        out["record"] = r.get("details", nothing) | {"folded": r.get("folded", {"runs": 0, "mb": 0.0})}
    except Exception as e:  # noqa: BLE001 - as in `clean`: a part that cannot be told never hides the other
        out["record"] = {"failed": type(e).__name__}
    return out


def dry_run_text(res: dict) -> str:
    logs, rec = res["logs"], res["record"]
    out = [
        "Nothing was removed. The next clean-up would take:",
        f"  old or too big logs and temp files: {logs['count']} ({logs['mb']} MB)",
    ]
    if "failed" in rec:
        return "\n".join([*out, "  details of old runs: could not be read. Try again later."])
    out.append(f"  details of old runs: {rec['runs']} runs, {rec['files']} files ({rec['mb']} MB)")
    if rec["folded"]["runs"]:
        out.append(
            f"  activity of old runs on closed tickets: {rec['folded']['runs']} runs "
            f"({rec['folded']['mb']} MB); the usage counts keep them"
        )
    return "\n".join(out)


def clean_text(doc: dict | None) -> str:
    if doc is None:
        return "Another clean-up of orch's data runs right now. Try again in a minute."
    if doc.get("skipped"):
        return "Today's clean-up is done already."
    done = [f"{p['count']} {PARTS[k][0]} ({p['freed_mb']} MB)" for k, p in doc["parts"].items() if p["count"]]
    out = f"Cleaned: {', '.join(done)}." if done else "Nothing to clean."
    if doc["failed"]:
        names = ", ".join(PARTS[f["part"]][0] for f in doc["failed"])
        out += f" Could not clean: {names}. orch tries again tomorrow."
    return out


def soon(root: Path, now: float | None = None) -> bool:
    """Start one pass in the background when the last one is a day old. Never waits, never raises."""
    try:
        if os.environ.get("ORCH_NO_HEALTH_CHECK") or os.environ.get("ORCH_NO_DETACHED_CLEAN"):  # tests
            return False
        now = time.time() if now is None else now
        if not runs.run_dir(root).is_dir() or not due(root, now) or procs.bg_depth() >= 1:
            return False
        mark = runs.run_dir(root) / "data-limits-asked"
        with contextlib.suppress(OSError):
            if 0 <= now - mark.stat().st_mtime < ASK_EVERY:
                return False
        mark.touch()
        os.utime(mark, (now, now))
        return procs.background_start(
            root,
            procs.orch_python_argv("doctor", "data", "--clean", "--due", "--json"),
            cwd=Path(os.path.realpath(tempfile.gettempdir())),
            env={**os.environ, "ORCH_ROOT": str(root)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        )
    except Exception:  # noqa: BLE001 - a clean-up that cannot start never holds up a page or a run
        return False
