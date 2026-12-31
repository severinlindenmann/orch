"""Which helper runs a restart of the computer cut (ORCH-6868). The helper watcher (tend.py) continues them.

Two traces are left:
- the computer went down hard: the run's claim record is still there, its processes are gone and it began
  before the computer started;
- the computer shut down in order: the helper was ended by a signal nobody asked orch for, and its wrapper
  gave the claim back. It leaves `.orch/run/cut/<ticket>.json` first (note), {run, mode, at, idle}. It
  counts only once the computer has started again after it, and goes when the next run on the ticket begins.

Both lie where a helper in the sandbox can write. While it is on, a run counts only when orch noted its start
outside every helper's reach (startnote), with the time and the mode noted there.

Nothing is cut where the time of the last start cannot be told (Windows)."""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

from orch import boot, runs, startnote, tickets

WITHIN = 24 * 3600  # older work is a person's to pick up again
TEXT = (
    "The computer restarted and cut your work on {}. First look at what you already did (the ticket, your "
    "files, git), then go on where you stopped. Never send, post, pay or publish anything a second time: "
    "check first whether it already went out."
)


def _idle(rec: dict) -> bool:
    """A live session that had answered and sat at its prompt."""
    return rec.get("mode") == "live" and (rec.get("live") or {}).get("state") == "idle"


def tell(root: Path, tid: str) -> bool:
    """A run is about to begin, whoever starts it: when a restart cut the one before, the helper reads
    that first (once: not while the line still waits). Never raises."""
    from orch import tend

    try:
        if find(root, tid) is None:
            return False
        t = tickets.load(root, tid)
        text = TEXT.format(t.get("key") or tid)
        if any(i.get("text") == text for i in runs.undelivered(root, tid)):
            return False
        runs.pending_add(root, tid, tend.BY, "event", text, tend.VIA, starts=False)
        return True
    except Exception:  # noqa: BLE001 - an extra line for the helper: a start never fails on it
        return False


def _path(root: Path, tid: str) -> Path:
    tickets.ticket_path(root, tid)  # id shape check
    return runs.run_dir(root) / "cut" / f"{tid}.json"


def note(root: Path, rec: dict) -> None:
    """This run ends on a signal: the computer may be shutting down. Never raises. Not for a run orch or a
    person stopped, nor for Prepare, which fails quietly."""
    if rec.get("stop_requested") or rec.get("closing") or rec.get("prepare"):
        return
    row = {"run": rec["run"], "mode": rec.get("mode"), "at": time.time(), "idle": _idle(rec)}
    with contextlib.suppress(Exception):
        runs._atomic(_path(root, rec["ticket"]), json.dumps(row) + "\n")


def forget(root: Path, tid: str) -> None:
    with contextlib.suppress(OSError):
        _path(root, tid).unlink(missing_ok=True)


def find(root: Path, tid: str, now: float | None = None) -> dict | None:
    """{"run", "mode", "at", "idle"} of the run the last restart cut on this ticket less than
    WITHIN ago, else None.
    `at`: when the run was last heard of, from its own record (the ticket's time moves with every write)."""
    now = time.time() if now is None else now
    rec = runs.read(root, tid)
    if rec:
        if rec.get("prepare") or rec.get("stop_requested") or rec.get("closing"):
            return None
        if not isinstance(rec.get("pid"), int):
            return None
        if rec.get("host") not in (None, runs.host()) or runs.snapshot(root, rec=rec).held:
            return None
        began, last, idle = runs._ts(rec.get("started_at")), runs._last_seen(rec), _idle(rec)
    else:
        try:
            rec = json.loads(_path(root, tid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(rec, dict) or not isinstance(rec.get("run"), str):
            return None
        began = last = rec["at"] if isinstance(rec.get("at"), (int, float)) else None
        idle = rec.get("idle") is True
    mode = rec.get("mode")
    if startnote.counts(root):
        noted = startnote.started(root, tid, rec["run"])
        if noted is None or not isinstance(noted.get("at"), (int, float)):
            return None
        began, mode = noted["at"], noted.get("mode")
    if began is None or last is None or not 0 <= now - last < WITHIN:
        return None
    up = boot.boot_time()  # asked last: a program is run for it on a Mac
    if up is None or began >= up:
        return None
    return {"run": rec["run"], "mode": mode, "at": last, "idle": idle}
