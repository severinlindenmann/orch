"""ORCH-1162: stop the running helpers a removed person or a cut phone may no longer have. Moved out of
runs_live (file size); runs_live.stop_not_allowed is this function."""

from __future__ import annotations

import os
from pathlib import Path

from orch import people, tickets


def stop_not_allowed(root: Path, people_ids=(), phones=()) -> list[str]:
    """After the owner removed a person or cut a phone (ORCH-1162): stop the running helpers that this change
    concerns and that could not be started now (people.start_allowed with the run's own `by`): one a removed
    person (`people_ids`) started, and one for a ticket a cut phone (`phones`) made. Other runs are left
    alone. The run this command runs inside is never stopped from within; stop() is the identity-checked path.
    Returns the tickets stopped; never raises."""
    from orch import runs, runs_live

    done: list[str] = []
    try:
        mine = {f"human:{p}" for p in people_ids}
        for rec in runs_live.records(root):
            tid = rec.get("ticket")
            try:
                if not isinstance(tid, str) or not runs.snapshot(root, rec=rec).held:
                    continue
                by = str(rec.get("by") or "")
                origin = ((tickets.load(root, tid).get("ext") or {}).get("relay")) or {}
                from_cut = origin.get("origin") == "phone" and origin.get("from") in phones
                if by not in mine and not from_cut:
                    continue
                ok, _ = people.start_allowed(root, tid, by)
                if ok or os.environ.get("ORCH_TICKET") == tid or runs_live._inside_run(rec):
                    continue
                if runs_live.stop(root, tid):
                    done.append(tid)
            except Exception:  # noqa: BLE001 - one stuck run never keeps the others running
                continue
    except Exception:  # noqa: BLE001 - unreadable run folder: nothing stopped, the cut holds
        pass
    return done
