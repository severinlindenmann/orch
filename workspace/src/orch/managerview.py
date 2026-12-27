"""What the Manager page and the short report on Home show (ORCH-4697), in one read: `orch manager status
--json` (key `page`) and the dashboard's /api/manager. It only reads."""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

from orch import (
    managercost,
    managerearn,
    managerrights,
    managerroles,
    managerservice,
    managertasks,
    ownpasses,
    runcard,
    tickets,
)

DID_MAX = 30
LATELY = 24 * 3600  # "Done lately": the last day
EVENTS = {"question": "when a new question comes in", "state": "when a ticket moves"}


def _every(minutes: int) -> str:
    if minutes % 60:
        return f"Every {minutes} minutes"
    return "Every hour" if minutes == 60 else f"Every {minutes // 60} hours"


def acts(task: managerservice.Task) -> bool:
    """It can hand in something to do, or has a switch of its own; else it only tells."""
    return task.want is not None or task.judge or task.own is not None


def _may(root: Path, task: managerservice.Task) -> str:
    may = managerrights.level(root, task)
    return may if acts(task) or may == "off" else "tell"


def _tasks(root: Path, every: list[managerservice.Task], rows: list[dict], cost: dict) -> list[dict]:
    # a look only: what was done after a yes, or by a part of orch itself, is no look
    last = {r["task"]: r for r in rows if r.get("task") and "found" in r}
    out = []
    for t in every:
        r = last.get(t.id) or {}
        when = _every(t.every) + "".join(f", and {EVENTS[e]}" for e in t.on if e in EVENTS)
        role = {}
        if t.runs:  # it runs by itself, not by the Manager's looks, and what it costs is not in its limit
            when += ", by a repeat of this workspace" if managerroles.repeat_runs(root, t.runs) else ""
            at = ownpasses.ran_at(root, t.runs)
            role = {
                "role": True,
                "ran": managerservice._iso(at) if at else None,
                "note": managerroles.words(root, t.runs),
            }
        if t.when_words:  # the owner's own: its time in words, and when its last run was
            ran = managertasks.ran_at(root, t.id)
            when = t.when_words
            role = {"mine": True, "ran": managerservice._iso(ran) if ran else None, "note": ""}
            if cost["state"] == "off":
                role["note"] = "It needs a limit a day before it can run. Set one under Cost."
        out.append(
            {
                **role,
                "earned": managerearn.rows(root, t),
                "id": t.id,
                "title": t.title,
                "does": t.does,
                "when": when,
                "may": _may(root, t),
                "levels": list(t.levels or managerrights.LEVELS) if acts(t) else ["off", "tell"],
                "last": {"at": r.get("at"), "ok": r.get("ok") is not False, "count": r.get("count") or 0,
                         "found": [runcard.masked(root, str(x)) for x in r.get("found") or []][:10]}
                if r else None,
                "cost": cost["by_task"].get(t.id, 0),
            }
        )  # fmt: skip
    return out


def _release(root: Path) -> list[dict]:
    """The release keeper's row: what it is and when it ran. Nothing on it can be set here."""
    if (keeper := managerroles.release(root)) is None:
        return []
    hold = keeper["hold"]
    return [
        {
            "role": True,
            "ran": managerservice._iso(keeper["ran"]) if keeper["ran"] else None,
            "note": f"New releases are on hold: {runcard.masked(root, hold)}" if hold else "",
            "id": "release-keeper",
            "title": "Release keeper",
            "does": "Takes a release from checked work to your Merge card. It runs by its own repeat, as "
            "before, so it is not switched here.",
            "when": f"By its own repeat, cards on {keeper['ticket']}",
            "may": "alone",
            "levels": [],
            "last": None,
            "cost": 0,
        }
    ]


def _did(root: Path, rows: list[dict]) -> list[dict]:
    """What it did and would do, the newest first. What it asked stands under Needs you, not here."""
    undone = {r.get("undone") for r in rows if r.get("undone")}
    out = []
    for r in reversed(rows):
        if r.get("why") == "limit":
            stopped = [runcard.masked(root, str(x)) for x in r.get("stopped") or []]
            out.append({"id": "", "at": r.get("at"), "how": "limit", "limit": r.get("limit"),
                        "stopped": stopped})  # fmt: skip
        for d in reversed(r.get("did") or []):
            if d.get("how") == "asked":
                continue
            row = {k: d.get(k) for k in ("id", "how", "text", "why", "error", "ticket", "key", "title")}
            row = {k: runcard.masked(root, v) if isinstance(v, str) else v for k, v in row.items()}
            done = d.get("id") in undone
            out.append({**row, "at": r.get("at"), "undone": done, "undo": bool(d.get("undo")) and not done})
        if len(out) >= DID_MAX:
            break
    return out[:DID_MAX]


def _needs(root: Path) -> list[dict]:
    out = []
    for t, q in managerrights.questions(root):
        hidden = tickets.is_hidden(t)
        out.append(
            {
                "ticket": t["id"], "key": "" if hidden else t.get("key") or "",
                "question": q["id"], "digest": tickets.question_digest(q),
                "text": runcard.masked(root, str(q.get("text") or "")),
                "why": runcard.masked(root, str(q.get("because") or "")),
                "facts": [runcard.masked(root, str(x)) for x in q.get("facts") or []],
                "options": [str(x) for x in q.get("options") or []],
                "task": q["action"]["manager"].get("task"),
            }
        )  # fmt: skip
    return out


def view(root: Path, now: float | None = None) -> dict:
    root = Path(root)
    now = time.time() if now is None else now
    status = managerservice.status(root, now)
    state = managerservice._state(root)
    rows = managerservice.record(root)
    cost = managercost.today(root)
    did = _did(root, rows)
    every = managerservice.tasks(root)
    looks = [
        (float(r["looked"]), every[tid].every * 60)
        for tid, r in (state.get("tasks") or {}).items()
        if tid in every and isinstance(r, dict) and isinstance(r.get("looked"), (int, float))
    ]
    on = managerrights.always(root)
    chat = None
    with contextlib.suppress(tickets.Refused, OSError, ValueError):
        chat = tickets.manager_id(root)
    lately = [d for d in did if d["how"] in ("alone", "yes") and not d.get("undone")]
    return {
        **status,
        "looked_at": managerservice._iso(max(a for a, _ in looks)) if looks else None,
        "next_at": managerservice._iso(min(a + e for a, e in looks)) if looks else None,
        "chat": chat,
        "needs": _needs(root),
        "done": sum(now - managerservice._epoch(d["at"]) < LATELY for d in lately),
        "did": did,
        "tasks": [*_tasks(root, list(every.values()), rows, cost), *_release(root)],
        "levels": dict(managerrights.LEVELS),
        "proposal": managertasks.proposal(root),
        "models": dict(managertasks.MODELS),
        "always": [{"id": k, "words": w, "on": k in on} for k, w in managerrights.ALWAYS.items()],
        "cost": cost,
    }
