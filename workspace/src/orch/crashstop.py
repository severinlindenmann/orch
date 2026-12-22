"""Stop after two crashes in a row (ORCH-4721).

A helper that ends with an error was started again by whatever asked next (a repeat, the line, a wait that
fired, the watcher), and crashed again: ten times in three minutes on one ticket. After LIMIT crashes in a row
no automatic start goes through for that ticket: it is Waiting with the reason, said once. What a person does
goes on at once: their own Start, or a message or answer they send after the last crash. A run that ended well
starts the count again, a run that worked LONG_RUN before it crashed counts as the first one, and after a day
one automatic start is tried again (a daily repeat is never dead for good).

Not a crash: a stop by a person or by orch, a signal, a usage limit (limitstop), and the hidden sessions
(Chat, the Manager), which are never held.
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

LIMIT = 2
LONG_RUN = 10 * 60  # a run that worked this long before it crashed is no loop: the count starts at one
HOLD = 24 * 3600
# exit codes of a tool that was closed by a signal it handled (hang-up, Ctrl-C, terminate): not a crash
SIGNAL_CODES = (129, 130, 143)
REFUSED = (
    "The helper crashed twice in a row, so orch does not start it again by itself. Press Start to try again."
)


def _path(root: Path) -> Path:
    return root / ".orch" / "run" / "crashes.json"


def _read(root: Path) -> dict:
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _row(data: dict, tid: str, now: float) -> tuple[int, float]:
    """(crashes in a row, time of the last one); (0, 0) when there is none or it is over a day old."""
    r = data.get(tid) or {}
    n, at = r.get("n"), r.get("at")
    if not isinstance(n, int) or not isinstance(at, (int, float)) or not 0 <= now - at < HOLD:
        return 0, 0.0
    return n, float(at)


def _change(root: Path, tid: str, n: int, now: float) -> None:
    from orch import runs

    data = {k: v for k, v in _read(root).items() if _row({k: v}, k, now)[0]}
    data.pop(tid, None)
    if n:
        data[tid] = {"n": n, "at": now}
    runs._atomic(_path(root), json.dumps(data, indent=1) + "\n")


def note(root: Path, tid: str, started_at: str | None, by: str) -> bool:
    """A run of the ticket crashed. True when that makes LIMIT in a row: the ticket now waits for a person."""
    from orch import runs, tickets

    if tickets.hidden_kind(tickets.load(root, tid)) is not None:
        return False
    now = time.time()
    long_run = False
    with contextlib.suppress(TypeError, ValueError):
        long_run = bool(started_at) and now - runs._parse(started_at) >= LONG_RUN
    with tickets._locked(root, "crash-count"):
        before = 0 if long_run else _row(_read(root), tid, now)[0]
        _change(root, tid, before + 1, now)
    if before + 1 < LIMIT:
        return False
    if before + 1 == LIMIT:  # said once, however often a person tries again
        tickets.log(root, tid, REFUSED, "orch")
    tickets.wait_for_start(root, tid, REFUSED, by)
    return True


def clear(root: Path, tid: str) -> None:
    """A run ended well, or a person started the ticket: the count starts again."""
    from orch import tickets

    if tid not in _read(root):
        return
    with tickets._locked(root, "crash-count"):
        _change(root, tid, 0, time.time())


def held(root: Path, tid: str) -> bool:
    """No automatic start of this ticket now: it crashed LIMIT times in a row and no person wrote since."""
    from orch import runs

    n, at = _row(_read(root), tid, time.time())
    if n < LIMIT:
        return False
    for i in runs.human_waiting(root, tid):
        with contextlib.suppress(KeyError, TypeError, ValueError):
            if runs._parse(i["at"]) >= int(at):  # whole seconds: the same second counts as after it
                return False
    return True
