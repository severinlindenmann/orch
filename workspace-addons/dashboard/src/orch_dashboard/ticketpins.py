"""What the person has already seen on the tickets they pinned (ORCH-6227).

The pin itself is a field of the ticket (`pinned`, the core's). When the person last looked at a pinned ticket is
kept here, .orch/run/dashboard/ticket-pins.json, so every browser of this workspace's dashboard shows the same
"New". Local, never synced; it holds only ticket ids and times. Written only by the dashboard's ticket.seen op.

    {"seen": {"t_7k3f9q": "2026-12-26T09:12:00Z"}}

A pinned ticket nobody looked at yet counts as seen up to the moment it was pinned: what came before is known.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from .sessionprefs import _replace

KEEP = 1000  # tickets kept; the oldest go first
TID = re.compile(r"t_[a-z0-9]{6,16}")
_LOCK = threading.Lock()


class BadSeen(ValueError):
    pass


def _path(root: Path) -> Path:
    return root / ".orch" / "run" / "dashboard" / "ticket-pins.json"


def _time(value) -> bool:
    if not isinstance(value, str) or len(value) > 40:
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def read(root: Path) -> dict[str, str]:
    """{ticket id: when it was last looked at}; a missing or broken file is empty."""
    try:
        d = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    seen = d.get("seen") if isinstance(d, dict) else None
    return {k: v for k, v in seen.items() if TID.fullmatch(k) and _time(v)} if isinstance(seen, dict) else {}


def set_seen(root: Path, changes, back: bool = False) -> dict[str, str]:
    """{ticket id: time, or None to forget it}; returns what is kept now. A time only moves forward (a browser tab
    left open knows an older one), except with `back`: the person pressed Undo."""
    if not isinstance(changes, dict) or not changes or len(changes) > KEEP:
        raise BadSeen("Say which tickets were seen.")
    for tid, at in changes.items():
        if not TID.fullmatch(tid) or not (at is None or _time(at)):
            raise BadSeen("Say which tickets were seen, and when.")
    with _LOCK:
        d = read(root)
        for tid, at in changes.items():
            was = d.pop(tid, None)
            if at is not None and was and not back and _when(was) > _when(at):
                at = was
            if at is not None:
                d[tid] = at  # newest last
        d = dict(list(d.items())[-KEEP:])
        p = _path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps({"seen": d}, indent=1), encoding="utf-8")
        _replace(tmp, p)
    return d


def mark(root: Path, tickets: list[dict]) -> None:
    """Add "pin_seen" to every pinned ticket: when it was last looked at, else when it was pinned."""
    pinned = [t for t in tickets if t.get("pinned") is True]
    if not pinned:
        return
    from orch import history  # here, not on top: the page's own start runs before orch is on the path

    seen = read(root)
    for t in pinned:
        lines = history.lines(root, t)
        at = next((h.get("at") for h in reversed(lines) if h.get("text") == "Pinned"), None)
        at = at if _time(at) else t.get("created_at")
        last = seen.get(t["id"])
        # pinned again after it was last looked at: what came before that pin is not new
        t["pin_seen"] = last if last and (not _time(at) or _when(last) > _when(at)) else at


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value)
