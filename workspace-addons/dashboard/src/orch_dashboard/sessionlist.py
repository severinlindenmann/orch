"""Earlier sessions of one ticket for the Focus pane's History tab (read-only; orch lists them).

`orch run history <ticket> --json` gives the ticket's remembered sessions (the last 10, orch.tickets.SESSIONS_KEPT);
this keeps only the fields the page shows, each checked, so nothing else of the tool's files reaches the page.
Reopening one is the `session.reopen` action (actions.py: `orch run start <ticket> --session <id>`).
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from .data import run_orch

SID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
MAX_ROWS = 20
# ORCH-3673: every Start button on the Tickets list asks for its ticket's sessions (about 40 per open), and each ask
# is a `run history` through the three read workers, so a second open within seconds waited 0.5 s behind them (and
# so did every other read). An answer is kept as long as the page itself keeps it (pages/start.js: 15 s) and only
# while the ticket file is unchanged: a start, a stop or a new session writes the ticket and is read again at once.
KEEP_SECONDS = 15.0
# ORCH-6800: a page nobody touched for a while asks again whenever it draws its Start buttons, and the tickets helpers
# work on change all the time: eight of them kept the read workers busy for 4% of a core. That page gets the kept list
# this long, changed or not; the first ask once somebody is back goes by the rule above.
KEEP_UNTOUCHED = 300.0
MAX_KEPT = 500
_KEPT: dict[tuple[str, str], tuple[float, tuple | None, dict]] = {}
_LOCK = threading.Lock()
_FORGOTTEN = [0]  # how many times a click forgot the kept lists: a read that began before one is not kept


def _s(v, n: int) -> str:
    return " ".join(v.split())[:n] if isinstance(v, str) else ""


def _mark(root: Path, tid: str) -> tuple | None:
    """The ticket file's change stamp (the sessions orch lists are recorded in it), None when it is not there."""
    try:
        st = os.stat(Path(root) / ".orch" / "tickets" / f"{tid}.json")
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _now() -> float:
    return time.monotonic()


def forget() -> None:
    """A click may start, stop or reopen a session: the next ask reads again."""
    with _LOCK:
        _FORGOTTEN[0] += 1
        _KEPT.clear()


def listing(root: Path, orch_bin: str | None, tid: str, untouched: bool = False) -> dict:
    """{"available": bool, "sessions": [{id, label, last_used, title, turns, current, reopenable}]}, newest first.
    Kept KEEP_SECONDS while the ticket file is unchanged (`untouched`, nobody uses the page: KEEP_UNTOUCHED); an answer that could not be read is never kept."""
    key, mark = (str(root), tid), _mark(root, tid)
    with _LOCK:
        hit = _KEPT.get(key)
        if hit:
            age = _now() - hit[0]
            if (untouched and age < KEEP_UNTOUCHED) or (hit[1] == mark and age < KEEP_SECONDS):
                return hit[2]
        generation = _FORGOTTEN[0]
    out = _listing(root, orch_bin, tid)
    if out["available"]:
        with _LOCK:
            if generation != _FORGOTTEN[0]:
                return out
            if len(_KEPT) >= MAX_KEPT:
                _KEPT.clear()
            _KEPT[key] = (_now(), mark, out)
    return out


TICKET = re.compile(r"t_[a-z0-9]{6,16}")
MANY_MAX = 60  # ticket ids in one read: more than one Tickets list page shows Start buttons for
MANY_WORKERS = 3  # unkept lists read side by side, as single reads went through the three read workers
_POOL = None  # one pool for every read, so two pages (or a reopen) do not each run their own three
_POOL_LOCK = threading.Lock()
UNAVAILABLE = {"available": False, "sessions": []}


def _pool():
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _POOL = ThreadPoolExecutor(max_workers=MANY_WORKERS, thread_name_prefix="sessionlist")
        return _POOL


def _safe(root: Path, orch_bin: str | None, tid: str, untouched: bool) -> dict:
    try:
        return listing(root, orch_bin, tid, untouched)
    except Exception:  # noqa: BLE001 - one ticket that cannot be listed never fails the others
        return dict(UNAVAILABLE)


def listings(root: Path, orch_bin: str | None, ids, untouched: bool = False) -> dict:
    """{ticket id: listing()} for several tickets in one read (ORCH-4273); a malformed id is left out, at most
    MANY_MAX. Kept lists answer at once; the others are read side by side, MANY_WORKERS at a time for all reads."""
    want = list(dict.fromkeys(i for i in ids if isinstance(i, str) and TICKET.fullmatch(i)))[:MANY_MAX]
    if len(want) <= 1:
        return {tid: _safe(root, orch_bin, tid, untouched) for tid in want}
    return dict(zip(want, _pool().map(lambda tid: _safe(root, orch_bin, tid, untouched), want)))


def _listing(root: Path, orch_bin: str | None, tid: str) -> dict:
    d = run_orch(orch_bin, ["run", "history", tid, "--json"], root, timeout=15.0)
    rows = d.get("sessions") if isinstance(d, dict) else None
    if not isinstance(rows, list):
        return {"available": False, "sessions": []}
    out = []
    for r in rows[:MAX_ROWS]:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not SID.fullmatch(r["id"]):
            continue
        turns = r.get("turns")
        out.append(
            {
                "id": r["id"],
                "label": _s(r.get("label"), 40),
                "last_used": _s(r.get("last_used"), 40),
                "title": _s(r.get("title"), 100),
                "turns": turns
                if isinstance(turns, int) and not isinstance(turns, bool) and turns >= 0
                else 0,
                "current": r.get("current") is True,
                "reopenable": r.get("reopenable") is True,
            }
        )
    return {"available": True, "sessions": out}
