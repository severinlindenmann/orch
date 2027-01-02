"""Read-only collectors for `orch diag inspect` and reports (contracts/diag.md, "inspect").

Hard rule: nothing here writes, repairs or settles anything. A collector reads files directly or calls a
function that is pure (`runs.read`, `runs.state`, `tickets.load_raw`, `record.read_run`). It never
calls a helper
that repairs as a side effect (`runs.settle_orphan`, `tickets.load` re-signs / tombstones). Tests hash
`.orch/`
before and after every collector.

Each collector returns `{collected_at, revision?, data, gaps[]}`. A collector has 5 s and `CAP_BYTES` of
output;
past that its data is replaced by a note and a gap says so. Structure only: ticket text is never
collected here
(it goes to the report's content/ part, which is opt-in).
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import platform
import shutil
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import __version__, askcheck, diag, history, procs, runs, services, ticketindex, tickets

TIME_LIMIT = 5.0
CAP_BYTES = 256 * 1024
MAX_TICKETS = 50
MAX_LOCKS = 200
HISTORY_LINES = 30


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _age(iso: str | None, now: float) -> float | None:
    try:
        return max(0.0, now - runs._parse(iso)) if iso else None
    except (ValueError, TypeError):
        return None


def _json_file(p: Path):
    try:
        if p.is_symlink():
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _scoped_tickets(root: Path, scope: dict) -> tuple[list[str], list[str]]:
    gaps: list[str] = []
    if scope.get("ticket"):
        return [scope["ticket"]], gaps
    d = tickets.tickets_dir(root)
    if d.is_symlink() or not d.is_dir():
        return [], gaps
    found = []
    for p in sorted(d.glob("*.json")):
        t = _json_file(p)
        if isinstance(t, dict) and t.get("status") == "active":  # Working
            found.append(t.get("id") or p.stem)
    if len(found) > MAX_TICKETS:
        gaps.append(f"{len(found)} tickets are Working, the first {MAX_TICKETS} are shown")
        found = found[:MAX_TICKETS]
    return found, gaps


# ---------------------------------------------------------------- the collectors


def tickets_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    ids, gaps = _scoped_tickets(root, scope)
    out: dict[str, dict] = {}
    for tid in ids:
        try:
            t = tickets.load_raw(root, tid)  # the file as it is: no verdict view, no ledger write
        except Exception as e:  # noqa: BLE001
            gaps.append(f"{tid} - {type(e).__name__}")
            continue
        hist = [
            {"at": h.get("at"), "via": h.get("via")}  # when and how; never who or what was said
            for h in history.lines(root, t)[-HISTORY_LINES:]
            if isinstance(h, dict)
        ]
        out[tid] = {
            "id": tid,
            "status": t.get("status"),
            "revision": tickets.revision(t),
            "updated_at": t.get("updated_at"),
            "created_at": t.get("created_at"),
            "age_s": _age(t.get("updated_at"), now),
            "history": hist,
            "history_total": history.length(t),
            "history_last_at": hist[-1]["at"] if hist else None,
            "open_questions": len(askcheck.open_questions(t)),  # a count only, never the words
        }
    return {"tickets": out}, gaps


def _lock_info(p: Path, now: float) -> dict:
    text = None
    with contextlib.suppress(OSError):
        text = p.read_text(encoding="utf-8")[:200]
    parts = (text or "").split()
    pid = None
    with contextlib.suppress(ValueError, IndexError):
        pid = int(parts[0])
    started = parts[1] if len(parts) > 1 and parts[1] != "-" else None
    age = None
    with contextlib.suppress(OSError):
        age = max(0.0, now - p.stat().st_mtime)
    return {
        "holder_pid": pid,
        "holder_start": started,
        "holder_dead": procs.owner_dead(text) if text else None,  # None: nobody named, cannot say
        "age_s": age,
    }


def runs_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    ids, gaps = _scoped_tickets(root, scope)
    d = runs.run_dir(root) / "tickets"
    if d.is_dir() and not d.is_symlink():
        for p in sorted(d.glob("*.json")):  # a claim whose ticket is not Working is still evidence
            if p.stem not in ids and len(ids) < MAX_TICKETS and not scope.get("ticket"):
                ids.append(p.stem)
    out: dict[str, dict] = {}
    for tid in ids:
        try:
            rec = runs.read(root, tid)
        except Exception as e:  # noqa: BLE001
            gaps.append(f"{tid} - run record {type(e).__name__}")
            continue
        if not rec:
            continue
        if scope.get("run") and rec.get("run") != scope["run"]:
            continue
        live = rec.get("live") if isinstance(rec.get("live"), dict) else {}
        lock = runs.run_dir(root) / "tickets" / f"{tid}.lock"
        out[tid] = {
            "run": rec.get("run"),
            "ticket": tid,
            "by": rec.get("by"),
            "agent": rec.get("agent"),
            "model": rec.get("model"),
            "agent_version": rec.get("agent_version"),
            "mode": rec.get("mode"),
            "no_live": rec.get("no_live"),  # why a run that could be live has no screen (ORCH-2391)
            "start_note": rec.get("start_note"),  # what the start said about how the run works
            "host": rec.get("host"),
            "folder": rec.get("folder"),
            "session": rec.get("session"),
            "parent_session": rec.get("parent_session"),
            "started_at": rec.get("started_at"),
            "last_heartbeat": rec.get("renewed_at"),
            "heartbeat_age_s": _age(rec.get("renewed_at"), now),
            "pid": rec.get("pid"),
            "elsewhere": rec.get("host") != runs.host(),  # its process cannot be looked up from here
            "pid_started": rec.get("pid_started"),
            "agent_pid": rec.get("agent_pid"),
            "agent_pid_started": rec.get("agent_pid_started"),
            "process": runs.snapshot(root, rec=rec, at=now).state,  # alive | dead | maybe-stale (pure)
            "live_state": live.get("state"),
            "live_since": live.get("since"),
            "live_age_s": _age(live.get("since"), now),
            "stop_requested": rec.get("stop_requested"),
            "exit_code": rec.get("exit_code"),
            "lock": _lock_info(lock, now) if lock.exists() else None,
            "permission_rules": "values hidden",
        }
    if out and not any(r.get("exit_code") is not None for r in out.values()):
        gaps.append("exit codes are not kept in the run record while a run holds the ticket")
    return {"runs": out, "hook_failures": _hook_failures(root)}, gaps


def _hook_failures(root: Path) -> list[dict]:
    d = root / ".orch" / "record" / "alerts"
    out: list[dict] = []
    if d.is_symlink() or not d.is_dir():
        return out
    for p in sorted(d.glob("hook-lost*.jsonl"))[-10:]:
        if p.is_symlink():
            continue
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-50:]
        except OSError:
            continue
        for ln in lines:
            with contextlib.suppress(ValueError):
                e = json.loads(ln)
                if isinstance(e, dict):
                    out.append({k: e.get(k) for k in ("at", "run", "reason", "error") if k in e})
    return out[-100:]


def services_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    rows = []
    for w in services.status():  # reads the running list; never starts or stops anything
        rows.append(
            {
                "workspace": w.get("workspace"),
                "addons": [
                    {
                        "addon": a.get("addon"),
                        "pid": a.get("pid"),
                        "alive": services.pid_alive(a["pid"]) if isinstance(a.get("pid"), int) else None,
                        "url": a.get("url"),
                        "terminal": terminal_marks(a["pid"]) if isinstance(a.get("pid"), int) else None,
                    }
                    for a in w.get("addons", [])
                ],
            }
        )
    return {"services": rows}, []


def terminal_marks(pid: int) -> list[str] | None:
    """What of a terminal app an add-on process still carries (ORCH-3317): the NAMES of its terminal variables
    (never their values) and how many of its PATH folders belong to a terminal. None when its environment
    cannot be read here (another user's process, Windows)."""
    from orch import launchenv

    env = process_env(pid)
    if env is None:
        return None
    marks = sorted(k for k in env if launchenv.TERMINAL_VARS.match(k))
    n = sum(1 for p in (env.get("PATH") or "").split(os.pathsep) if p and launchenv.terminal_dir(p))
    if n:
        marks.append(f"PATH has {n} terminal folder{'s' if n != 1 else ''}")
    return marks


def process_env(pid: int) -> dict[str, str] | None:
    """The environment a process of this user started with: /proc on Linux, KERN_PROCARGS2 on macOS."""
    import sys

    try:
        if sys.platform.startswith("linux"):
            raw = Path(f"/proc/{pid}/environ").read_bytes()
            items = raw.split(b"\0")
        elif sys.platform == "darwin":
            items = _darwin_env(pid)
            if items is None:
                return None
        else:
            return None
    except OSError:
        return None
    out = {}
    for it in items:
        k, sep, v = it.decode("utf-8", "replace").partition("=")
        if sep and k:
            out[k] = v
    return out


def _darwin_env(pid: int) -> list[bytes] | None:
    import ctypes
    import struct

    libc = ctypes.CDLL(None, use_errno=True)
    mib = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
    size = ctypes.c_size_t(0)
    if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or not size.value:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
        return None
    data = buf.raw[: size.value]
    argc = struct.unpack_from("i", data)[0]
    parts = data[4:].split(b"\0")
    i = 1  # parts[0] is the program's path, then padding NULs, then argc arguments, then the environment
    while i < len(parts) and parts[i] == b"":
        i += 1
    rest = parts[i + argc :]
    return [x for x in rest if x]


def addon_on(root: Path, name: str) -> bool:
    """True when this workspace turned the optional part `name` on (an unreadable answer is "off")."""
    try:
        from orch import addons

        return name in addons.active(root)
    except Exception:  # noqa: BLE001
        return False


UNHANDLED_S = 60 * 60  # a saved workspace message nothing handled for this long is stuck


def _unhandled_inbox(root: Path, now: float) -> dict:
    """ORCH-2157: texts and files from other workspaces saved here that nothing handled or passed on (not in
    inbox-seen.json). Ages from the saved file's time; at most 10 ids."""
    box = root / ".orch" / "inbox"
    ages: list[tuple[float, str]] = []
    if box.is_dir() and not box.is_symlink():
        try:
            seen = json.loads((root / ".orch" / "inbox-seen.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        seen = seen if isinstance(seen, dict) else {}
        for p in box.glob("m_*.json"):
            if p.stem in seen:
                continue  # handled: not read at all, so a big inbox stays cheap
            try:
                m = json.loads(p.read_text(encoding="utf-8"))
                age = max(0.0, now - p.stat().st_mtime)
            except (OSError, ValueError):
                continue
            if not isinstance(m, dict) or m.get("type") not in ("text", "file"):
                continue
            if isinstance(m.get("body"), dict) and isinstance(m["body"].get("group"), dict):
                continue  # group chat copies have their own rules (chat-groups.md)
            frm = str(m.get("from") or "")
            if not frm.startswith("ws_") or p.stem in seen or f"{frm}/{p.stem}" in seen:
                continue
            ages.append((age, p.stem))
    ages.sort(reverse=True)
    stuck = [i for age, i in ages if age > UNHANDLED_S]
    return {
        "count": len(ages),
        "stuck": len(stuck),
        "oldest_age_s": ages[0][0] if ages else None,
        "ids": stuck[:10],
    }


def queues_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    gaps: list[str] = []
    out: dict = {}
    box = root / ".orch" / "outbox"
    msgs = []
    if box.is_dir() and not box.is_symlink():
        for p in box.glob("*.json"):
            if p.name.startswith("."):  # .not-sent.json lists messages the relay refused for good: none waits
                continue
            with contextlib.suppress(OSError):
                msgs.append(max(0.0, now - p.stat().st_mtime))
    problem = None
    with contextlib.suppress(OSError):
        problem = (box / ".problem").read_text(encoding="utf-8").strip()[:200] or None
    if addon_on(root, "relay"):  # an optional part stays invisible until it is turned on (R1.1)
        out["relay_outbox"] = {
            "count": len(msgs),
            "oldest_age_s": max(msgs) if msgs else None,
            "problem": problem,
        }
        out["relay_inbox"] = _unhandled_inbox(root, now)
    pend = runs.run_dir(root) / "pending"
    n_in = {}
    if pend.is_dir() and not pend.is_symlink():
        for p in sorted(pend.glob("*.jsonl"))[:MAX_TICKETS]:
            with contextlib.suppress(OSError):
                n_in[p.stem] = sum(1 for _ in p.open("rb"))
    out["pending_input"] = n_in
    rec_pend = root / ".orch" / "record" / "pending"
    n_rec = {}
    if rec_pend.is_dir() and not rec_pend.is_symlink():
        for p in sorted(rec_pend.iterdir())[:MAX_TICKETS]:
            if p.is_dir() and not p.is_symlink():
                with contextlib.suppress(OSError):
                    n_rec[p.name] = sum(1 for _ in p.iterdir())
    out["pending_record_writes"] = n_rec
    try:
        from orch import syncgate

        holder = syncgate.live_holder(root)
        out["sync_step_running"] = holder is not None
    except Exception:  # noqa: BLE001
        out["sync_step_running"] = None
        gaps.append("sync state could not be read")
    return out, gaps


def locks_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    gaps: list[str] = []
    base = root / ".orch"
    found: list[dict] = []
    if base.is_dir() and not base.is_symlink():
        for dirpath, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = [
                d for d in dirs if d not in ("diag", "worktrees") and not (Path(dirpath) / d).is_symlink()
            ]
            for f in files:
                if f.endswith(".lock") or f == "lock":
                    p = Path(dirpath) / f
                    if p.is_symlink():
                        continue
                    found.append({"path": str(p.relative_to(root)), **_lock_info(p, now)})
                    if len(found) >= MAX_LOCKS:
                        gaps.append(f"more than {MAX_LOCKS} lock files, the rest is not listed")
                        return {"locks": found}, gaps
    return {"locks": found}, gaps


def copies_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    from orch import copy_places

    return copy_places.report(root), []


def env_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    gaps: list[str] = []
    cfg: dict = {}
    try:
        from orch import config

        for table, value in config.read(root).items():  # key names only, values are never shown
            cfg[table] = sorted(value) if isinstance(value, dict) else "set"
    except Exception as e:  # noqa: BLE001
        gaps.append(f"config could not be read: {type(e).__name__}")
    try:
        from orch import config

        enabled = config.diag_enabled(root)
    except Exception:  # noqa: BLE001
        enabled = None
    try:
        from orch import home as orch_home

        binding = orch_home.binding_state(root)  # read-only; the state only, never a folder name
    except Exception:  # noqa: BLE001
        binding = "unknown"
    return {
        "orch_version": __version__,
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "tz_offset_s": time.localtime().tm_gmtoff,
        "now": _iso(now),
        "config_keys": cfg,
        "diag_enabled": enabled,
        "workspace_folder": binding,
    }, gaps


def disk_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    u = shutil.disk_usage(root)
    return {
        "free_bytes": u.free,
        "total_bytes": u.total,
        "free_percent": round(100.0 * u.free / u.total, 1),
    }, []


def _count(v) -> int:
    return v if type(v) is int and v > 0 else 0


# Drops that are the log keeping to its own budget (contracts/diag.md, "Budgets and drops"): a busy minute,
# nothing is broken and a person can do nothing about it. Any other reason is a line the log could not write.
BUDGET_DROPS = ("source_events", "source_bytes")


def diag_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    """What the debug log itself left out: this process's counters and the `diag.dropped` events of the last
    day. `dropped_*` count every drop, `lost_*` only the ones outside the log's own budget (ORCH-3152)."""
    dropped = recent = lost = lost_recent = 0
    last = last_lost = None
    hour_ago = _iso(now - 3600)
    for e in recent_events(root, now - 86400):
        if e.get("ev") == "diag.dropped":
            kv = e.get("kv") or {}
            n = _count(kv.get("count"))
            n_lost = max(0, n - sum(_count(kv.get(f"n_{r}")) for r in BUDGET_DROPS))
            at = e.get("at") or ""
            dropped += n
            lost += n_lost
            if str(at)[:19] >= hour_ago[:19]:
                recent += n
                lost_recent += n_lost
            last = max(last or "", at) or None
            if n_lost:
                last_lost = max(last_lost or "", at) or None
    here = diag.dropped_count()
    return {
        "dropped_in_this_process": here,
        "dropped_events_24h": dropped,
        "dropped_last_hour": recent,
        "last_dropped_at": last,
        "lost_in_this_process": here - sum(diag.dropped_count(r) for r in BUDGET_DROPS),
        "lost_events_24h": lost,
        "lost_last_hour": lost_recent,
        "last_lost_at": last_lost,
        "enabled": diag.enabled(root),
    }, []


COLLECTORS = {
    "tickets": tickets_data,
    "runs": runs_data,
    "services": services_data,
    "queues": queues_data,
    "locks": locks_data,
    "copies": copies_data,
    "env": env_data,
    "disk": disk_data,
    "diag": diag_data,
}


def activity_data(root: Path, scope: dict, now: float) -> tuple[dict, list[str]]:
    """The activity record of the scoped run/ticket, through the record readers (they dedupe), with
    their gaps."""
    from orch import cli_record

    gaps: list[str] = []
    if not (scope.get("ticket") or scope.get("run")):
        return {"events": []}, ["no run or ticket in scope, the activity record was not read"]
    run_ids = [scope["run"]] if scope.get("run") else None
    try:
        known = run_ids or cli_record._known(root)
        by_run, problems = cli_record._events(root, known, scope.get("ticket"), tell=False)
    except Exception as e:  # noqa: BLE001
        return {"events": []}, [f"the activity record could not be read: {type(e).__name__}"]
    for p in problems:
        gaps.append(f"record {p.get('run')}: {p.get('reason') or p.get('status')}")
    events = [e for evs in by_run.values() for e in evs]
    return {"events": events, "runs": sorted(by_run)}, gaps


COLLECTORS["activity"] = activity_data


# ---------------------------------------------------------------- running them


def _bounded(fn, root, scope, now) -> tuple[dict | None, list[str]]:
    box: dict = {}

    def work():
        try:
            box["r"] = fn(root, scope, now)
        except BaseException as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True)  # keeps no_write
    t.start()
    t.join(TIME_LIMIT)
    if t.is_alive():
        return None, [f"took longer than {TIME_LIMIT:.0f} s, not collected"]
    if "e" in box:
        return None, [f"failed: {type(box['e']).__name__}"]
    return box["r"]


def collect(root: Path, name: str, scope: dict | None = None, now: float | None = None) -> dict:
    scope = scope or {}
    now = time.time() if now is None else now
    with ticketindex.no_write():  # read-only: not even the ticket index cache is written
        data, gaps = _bounded(COLLECTORS[name], root, scope, now)
    gaps = list(gaps)
    if data is not None and len(json.dumps(data, default=str)) > CAP_BYTES:
        data = {"truncated": True}
        gaps.append(f"more than {CAP_BYTES // 1024} KB, not kept")
    out = {"collected_at": _iso(now), "data": data if data is not None else {}, "gaps": gaps}
    if name == "tickets" and data:
        out["revision"] = {tid: t["revision"] for tid, t in data.get("tickets", {}).items()}
    return out


def collect_all(root: Path, scope: dict | None = None, now: float | None = None) -> dict[str, dict]:
    now = time.time() if now is None else now
    return {name: collect(root, name, scope, now) for name in COLLECTORS}


# ---------------------------------------------------------------- the debug log, read lazily


def recent_events(root: Path, since: float, until: float | None = None):
    """Debug-log events with `at` in [since, until], oldest file first. Files whose date is before the
    window are
    not opened. Read-only; a bad line is skipped."""
    d = root / ".orch" / "diag"
    if d.is_symlink() or not d.is_dir():
        return
    day_lo = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%d")
    day_hi = datetime.fromtimestamp(until if until else time.time() + 86400, UTC).strftime("%Y-%m-%d")
    lo, hi = _iso(since), _iso(until) if until else None
    for p in sorted(d.iterdir(), key=lambda p: p.name):
        m = diag._FILE.fullmatch(p.name)
        if not m or p.is_symlink() or not p.is_file() or not (day_lo <= m.group(1) <= day_hi):
            continue
        try:
            fh = p.open("r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for ln in fh:
                try:
                    e = json.loads(ln)
                except ValueError:
                    continue
                at = e.get("at") if isinstance(e, dict) else None
                if isinstance(at, str) and at[:19] + "Z" >= lo and (hi is None or at[:19] + "Z" <= hi):
                    yield e
