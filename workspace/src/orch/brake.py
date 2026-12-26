"""The runaway brake (R8.6): `orch pause` stops all automation in this workspace, and automatic starts have a
default cap per ticket. A person's own start is never held back, never counted."""

from __future__ import annotations

import contextlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import tickets
from orch.errors import LockBusy, Refused

CAP_PER_DAY = 20  # automatic starts per ticket in a rolling 24 hours (a default, not a setting)
WINDOW = 24 * 3600

PAUSED_REFUSAL = "Automation is paused in this workspace. Turn it back on with: orch resume."
# who: `kind:name` under the one name rule (personid, ORCH-3473): any letters, digits, space . _ @ ' -
_ACTOR = re.compile(r"[a-z]{1,8}:(?! )[\w .@'-]{1,64}(?<! )|unknown")
REASON_MAX = 200  # one short line: why it was paused (e.g. "Disk almost full: 8 GB free")


def _dir(root: Path) -> Path:
    return root / ".orch" / "run"


def _paused_path(root: Path) -> Path:
    return _dir(root) / "paused.json"


def _resumed_path(root: Path) -> Path:
    return _dir(root) / "resumed.json"


def _starts_path(root: Path) -> Path:
    return _dir(root) / "starts.json"


def _write(path: Path, data) -> None:
    from orch import runs

    runs._atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def paused(root: Path) -> dict | None:
    """The pause record ({by, at}) while automation is paused, else None."""
    d = _read(_paused_path(root))
    return d if isinstance(d, dict) else None


def clean_reason(reason: str | None) -> str | None:
    """One plain line of at most REASON_MAX characters, or None when nothing is left."""
    text = " ".join((reason or "").split())[:REASON_MAX].strip()
    return text or None


def pause(root: Path, by: str, reason: str | None = None) -> dict:
    """Pause automation. Pausing again keeps the first record (who paused it, when and why); only a person
    pausing over a pause no person set puts their name on it, so no helper lifts it afterwards (ORCH-5171)."""
    rec = paused(root)
    stamp = {"by": by, "at": datetime.now(UTC).isoformat(timespec="seconds")}
    if rec is None:
        rec = stamp
        why = clean_reason(reason)
        if why:
            rec["reason"] = why
        _write(_paused_path(root), rec)
    elif by.startswith("human:") and not str(rec.get("by") or "").startswith("human:"):
        rec = {**rec, **stamp}
        _write(_paused_path(root), rec)
    with contextlib.suppress(Exception):  # the pause holds without it: each start asks when it begins
        from orch import managerservice

        managerservice.drop_waiting(root)
    return rec


def paused_words(rec: dict) -> str:
    """'Automation is paused in this workspace[: <reason>]. Turn it back on with: orch resume.'"""
    why = clean_reason(rec.get("reason") if isinstance(rec.get("reason"), str) else None)
    if not why:
        return PAUSED_REFUSAL
    return f"Automation is paused in this workspace: {why.rstrip('.')}. Turn it back on with: orch resume."


def refuse_helper_resume(root: Path, by: str) -> None:
    """ORCH-5171: the pause is the person's brake on helpers (R8.6), so a helper never lifts a pause a person
    set. A helper is an agent tool or an orch run in the environment, or a caller that names itself
    agent:<tool>; a pause a helper set itself, it may lift."""
    rec = paused(root)
    if rec is None or not str(rec.get("by") or "").startswith("human:"):
        return
    if tickets._helper_tool() or (by.startswith("agent:") and by != "agent:unknown"):
        raise Refused(
            "A person paused automation in this workspace, so only a person turns it back on. "
            "Ask them to run orch resume, or to click Turn on in the dashboard."
        )


def resume(root: Path, by: str | None = None) -> bool:
    """Clear the pause; True when it was paused. ORCH-2556: who turned it back on and when is kept in
    .orch/run/resumed.json (with who had stopped it), so a pause that is gone can always be traced: nothing
    but this call ever lifts a pause, no update and no restart."""
    rec = paused(root)
    if rec is not None:
        note = {"by": by or "unknown", "at": datetime.now(UTC).isoformat(timespec="seconds")}
        for k in ("by", "at"):
            if isinstance(rec.get(k), str):
                note[f"paused_{k}"] = rec[k]
        with contextlib.suppress(OSError):
            _write(_resumed_path(root), note)
    _paused_path(root).unlink(missing_ok=True)
    return rec is not None


def resumed(root: Path, now: float | None = None) -> dict | None:
    """The last `orch resume` ({by, at, paused_by, paused_at}) while it is under a day old and automation is
    not paused again, else None."""
    d = _read(_resumed_path(root))
    if not isinstance(d, dict) or not isinstance(d.get("at"), str) or paused(root) is not None:
        return None
    for k in ("by", "paused_by"):  # a file edited by hand: only a plain actor is ever printed
        if not (isinstance(d.get(k), str) and _ACTOR.fullmatch(d[k])):
            d[k] = "unknown" if k == "by" else None
    try:
        age = (time.time() if now is None else now) - datetime.fromisoformat(d["at"]).timestamp()
    except ValueError:
        return None
    return d if age < WINDOW else None


def resumed_words(rec: dict, root: Path | None = None) -> str:
    """'Automation was turned back on by <who> on <day, time>[ (<who> had stopped it)]. ...'
    With `root`, a sign-in id or a person id reads as the person's name (people.show), never the raw id."""

    def who(by: str) -> str:
        if root is None:
            return by
        from orch import people

        return people.show(root, by)

    when = datetime.fromisoformat(rec["at"]).astimezone().strftime("%d %b %H:%M")
    line = f"Automation was turned back on by {who(rec['by'])} on {when}"
    if rec.get("paused_by"):
        line += f" ({who(rec['paused_by'])} had stopped it)"
    return line + ". Pause it again with: orch pause"


def is_person(by: str) -> bool:
    return tickets._is_person(by)  # the one person check: human:<name> and no agent tool in the environment


def _load(now: float, root: Path) -> tuple[dict, dict]:
    data = _read(_starts_path(root))
    data = data if isinstance(data, dict) else {}
    starts = data.get("starts") if isinstance(data.get("starts"), dict) else {}
    capped = data.get("capped") if isinstance(data.get("capped"), dict) else {}
    starts = {
        t: [x for x in v if isinstance(x, (int, float)) and now - x < WINDOW]
        for t, v in starts.items()
        if isinstance(v, list)
    }
    capped = {t: x for t, x in capped.items() if isinstance(x, (int, float)) and now - x < WINDOW}
    return starts, capped


def count_start(root: Path, tid: str, by: str) -> None:
    """An automatic start that really began (a session or a step runs now): one more toward the daily cap.
    A start refused because a helper already works, or one that waits in line, is not counted (#1293)."""
    if is_person(by):
        return
    # the helper runs already: a count lock that stays busy past its wait skips this count, never the start
    with contextlib.suppress(LockBusy), _counting(root):
        now = time.time()
        starts, capped = _load(now, root)
        starts[tid] = [*starts.get(tid, []), now]
        _write(_starts_path(root), {"starts": starts, "capped": capped})


def _counting(root: Path):
    """One reader-writer of starts.json at a time: two automatic starts at once each read the same count and
    one was lost, so the cap could be passed (ORCH-3725)."""
    return tickets._locked(root, "brake-starts")


def check_start(root: Path, tid: str, by: str, count: bool = True) -> None:
    """Called by runs.start before anything is planned: refuse an automatic start while paused or over the
    cap; with count, count an automatic start that goes ahead (runs.start counts later, with count_start,
    once the start really began). A person's start passes untouched."""
    from orch import crashstop

    if is_person(by):
        with contextlib.suppress(Exception):  # ORCH-4721: a person's start ends the stop after two crashes
            crashstop.clear(root, tid)
        return
    rec = paused(root)
    if rec is not None:
        raise Refused(paused_words(rec))
    if crashstop.held(root, tid):
        raise Refused(crashstop.REFUSED)
    msg = (
        f"This ticket already ran {CAP_PER_DAY} times on its own today; "
        "start it yourself or wait until tomorrow."
    )
    with _counting(root):
        now = time.time()
        starts, capped = _load(now, root)
        mine = starts.get(tid, [])
        over = len(mine) >= CAP_PER_DAY
        first = over and tid not in capped  # one history line the first time the cap is hit
        if first:
            capped[tid] = now
            _write(_starts_path(root), {"starts": starts, "capped": capped})
        elif not over and count:
            starts[tid] = [*mine, now]
            _write(_starts_path(root), {"starts": starts, "capped": capped})
    if first:  # after the count lock: the ticket's own lock is never taken inside it
        with contextlib.suppress(Exception):
            tickets.log(root, tid, msg, "agent:automation")
    if over:
        raise Refused(msg)
