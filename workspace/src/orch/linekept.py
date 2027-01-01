"""ORCH-7011: a start in line that was asked for over a wait (on a time, a ticket or a pull request) keeps its
place: it remembers that wait (over_wait), and runs_live._waits_for_later then lets the line start it."""

from __future__ import annotations

import contextlib
from pathlib import Path

from orch import runs, runs_live, startnote, tickets


def wait_of(root: Path, tid: str) -> dict | None:
    """What the ticket waits on right now, else None."""
    with contextlib.suppress(Exception):
        t = tickets.load(root, tid)
        if t.get("status") == "waiting" and isinstance(t.get("waiting_on"), dict):
            return dict(t["waiting_on"])
    return None


def keep_asked(root: Path, tid: str) -> None:
    """`orch run start` put its start in line and said it starts by itself. A helper's too keeps that place
    over a wait the ticket is already in, as a direct start goes over it (a person's start is marked in
    runs_live._queue_for_slot)."""
    with runs.locked(root, tid):
        items = runs._pending_read(root, tid)
        mine = [i for i in items if i.get("via") == "slots" and not i.get("delivered_at")]
        mine = startnote.line(root, tid, mine)
        over = wait_of(root, tid)
        if not mine or not over:
            return
        later = runs_live._waits_for_later(root, tid, mine)
        for i in mine:
            i["over_wait"] = over
        by_id = {i["id"]: i for i in mine}
        runs._pending_write(root, tid, [by_id.get(i.get("id"), i) for i in items])
        startnote.queued(root, tid, mine)
    if later:  # said once: from now on it no longer waits for later
        with contextlib.suppress(Exception):
            tickets.log(root, tid, runs_live.START_KEPT, "orch")
