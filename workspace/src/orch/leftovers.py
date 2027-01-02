"""ORCH-7068: what ended helpers leave behind is taken away by itself. runs_live.cleanup (every `orch run`
call), the helper watcher's pass and the once-a-minute pass of every workspace call free()."""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

from orch import procs, runs, tickets

BY = "agent:helper-watcher"


def free(root: Path, now: float | None = None) -> list[dict]:
    """ORCH-7068: what ended helpers leave goes away by itself, also where no ticket starts by itself: claims
    whose session is gone (ORCH-4073), claims that never got a process id, and the records of helpers killed
    more than a day ago (ORCH-4860). Never a claim of a running process or of another computer. Each row is
    one thing done, as `orch run tend` lists it. One broken record never stops the rest."""
    from orch import runs_live  # it imports this module

    now = time.time() if now is None else now
    out: list[dict] = []
    if procs.boxed():  # inside the sandbox no outside process can be asked after
        return out
    for rec in runs_live.records(root):
        tid = rec["ticket"]
        try:
            line = runs.stale_hand_claim(root, tid, now) or runs.stale_unbound_claim(root, tid, now)
            if line:
                # input that waits stays queued for the next start; left Working for it, the orphan sweep
                # moved the ticket minutes later saying no helper had ever started (ORCH-3558)
                runs.settle(root, tid, BY, say=False, ignore_input=True)
                with contextlib.suppress(Exception):
                    tickets.log(root, tid, line, BY)
                action = "free"
            elif runs.clear_dead(root, tid, BY, now):
                line, action = "Took a helper that ended more than a day ago off the list.", "clear"
            else:
                continue
            out.append(
                {"ticket": tid, "key": runs_live.ref(root, tid), "action": action, "done": True, "text": line}
            )
        except Exception:  # noqa: BLE001, S112 - the next pass tries it again
            continue
    return out
