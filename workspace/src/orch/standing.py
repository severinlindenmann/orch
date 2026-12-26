"""Where an unfinished ticket stands (ORCH-4982): is it built and only waits for the merge, and if it waits,
for what. The ONE rule behind these two facts, so every page that groups by them counts the same (R4.3).

Pure over a ticket dict; GitHub is not asked: a pull request's state is the one recorded on the ticket.
Neither fact is a status: nothing is stored and nothing starts or stops because of it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

# the status of a pull request's reference -> what a helper must fix before it can merge
TROUBLE = {"checks failed": "checks", "conflict": "conflict"}
BUILDS = ("ready", "active", "review")  # Backlog is for later on purpose; Waiting has its own reason
# a step about the merge itself; one that only names the pull request ("fix the comments on the pull request")
# is still work
_MERGE_STEP = re.compile(r"\b(merged?|merge queue)\b", re.I)
_COMPUTER = re.compile(r"\bcomputer\b", re.I)


def pull_trouble(ticket: dict) -> str | None:
    """'checks' or 'conflict' when an open pull request of the ticket needs work before it can merge."""
    from orch import stuck

    urls = set(stuck.open_pulls(ticket))
    found = {
        TROUBLE.get(str(r.get("status")))
        for r in ticket.get("refs") or []
        if isinstance(r, dict) and r.get("url") in urls
    }
    return next((k for k in ("conflict", "checks") if k in found), None)


def built(ticket: dict) -> bool:
    """The work is done and only the merge is left: an open pull request, none that needs work, and no open
    step but one about the pull request itself ("pull request #12 is not merged yet")."""
    if ticket.get("status") not in BUILDS or not ticket.get("refs"):  # most tickets: nothing to look at
        return False
    from orch import stuck

    if not stuck.open_pulls(ticket) or pull_trouble(ticket):
        return False
    return all(
        c.get("done") or c.get("wont_do") or _MERGE_STEP.search(str(c.get("text") or ""))
        for c in ticket.get("checklist") or []
        if isinstance(c, dict)
    )


def wait_reason(ticket: dict) -> str | None:
    """What a Waiting ticket waits for: 'computer' (it is too busy for one more helper), 'ticket', 'tickets'
    (its own sub-tickets), 'pr', 'time', 'start' (its helper could not start), 'signin' (its account is
    logged out) or 'other'. None when it is not Waiting."""
    if ticket.get("status") != "waiting":
        return None
    w = ticket.get("waiting_on")
    if not isinstance(w, dict):
        return "other"
    if w.get("start") is True:
        return "start"
    if w.get("signin") is True:
        return "signin"
    if isinstance(w.get("hold"), str):  # an add-on held its start and says why in its own words
        return "computer" if _COMPUTER.search(str(w.get("ref") or "")) else "other"
    return w["kind"] if w.get("kind") in ("ticket", "tickets", "pr", "time") else "other"


# ---- where a ticket stands in a list (ORCH-4985): the Tickets list and `orch ticket list`

QUIET_DAYS = 7
# the places of an open ticket, in the order a list shows them, with their names (group names, not statuses)
PLACES = {
    "needs": "Needs you",
    "review": "Review",
    "active": "Being built",
    "trouble": "Pull request needs work",
    "built": "Built, waits for the merge",
    "ready": "Not started",
    "waiting": "Waiting",
    "open": "Backlog",
}


def facts(ticket: dict) -> dict:
    """What a list needs to place a ticket, from the ticket alone: {"built": True}, {"trouble": "checks" |
    "conflict"} and "pull" (the number of its open pull request), {"waits": reason}. Empty when none applies.
    A list row carries it as `stands` (it holds no links any more)."""
    out: dict = {}
    if reason := wait_reason(ticket):
        out["waits"] = reason
    if ticket.get("status") in BUILDS and ticket.get("refs"):
        from orch import stuck

        if pulls := stuck.open_pulls(ticket):
            if m := re.search(r"/pull/(\d+)", pulls[0]):
                out["pull"] = int(m.group(1))
            if trouble := pull_trouble(ticket):
                out["trouble"] = trouble
            elif built(ticket):
                out["built"] = True
    return out


def place(row: dict, busy: bool = False, asked: bool = False, status_of=None) -> str | None:
    """The one place (a key of PLACES) of an open ticket, None for a finished one. row: a ticket with `stands`
    (facts) on it; busy: a helper is alive on it; asked: a person's own start of it waits in line (more work,
    so not built); status_of: parked.lookup of all rows (a wait on a finished ticket is over). The Tickets
    page draws the same places (ticketGroupOf in tickets.js); the dashboard's tests/places.json holds the
    cases both must give."""
    status = row.get("status")
    if status in ("done", "dropped") or status not in ("open", "ready", "active", "waiting", "review"):
        return None
    w = row.get("waiting_on") if isinstance(row.get("waiting_on"), dict) else {}
    n = row.get("questions_open")
    if not isinstance(n, int):
        n = sum(1 for q in row.get("questions") or [] if isinstance(q, dict) and q.get("answer") is None)
    if n or (status == "waiting" and w.get("start") is True):
        from orch import parked

        # a parked question asks nothing now, in Backlog too (ORCH-5633)
        if not parked.why(row, status_of=status_of):
            return "needs"
    if busy and status in ("ready", "active"):  # one in Review shows its result, also while its helper ends
        return "active"
    f = row.get("stands") or {}
    if f.get("built") and not asked:
        return "built"
    if f.get("trouble"):
        return "trouble"
    return status


def cannot_start(rows: Iterable[dict]) -> dict[str, dict]:
    """The Waiting tickets that can never start by themselves -> the ticket in Backlog that holds them up:
    nothing starts a ticket in Backlog, so what waits for it, and what waits for that one, stays where it is.
    A wait on a ticket of another workspace is left out (the same number here is another ticket)."""
    from orch import tickets

    by: dict[str, dict] = {}
    for r in rows:
        for k in (r.get("id"), r.get("key")):
            if isinstance(k, str) and k:
                by[k.casefold()] = r
    out: dict[str, dict] = {}
    for r in {id(x): x for x in by.values()}.values():
        at, seen = r, set()
        while at and at.get("id") not in seen:
            seen.add(at.get("id"))
            w = at.get("waiting_on")
            if at.get("status") != "waiting" or not isinstance(w, dict) or w.get("kind") != "ticket":
                break
            if w.get("workspace") or len(tickets.waits_of(at)) > 1:  # another wait of it can still start it
                break
            at = by.get(str(w.get("ref") or "").strip().casefold())
            if at and at.get("status") == "open":
                out[r["id"]] = at
                break
    return out


def quiet_week(ticket: dict, now: datetime | None = None) -> bool:
    """Nothing happened on an open ticket for QUIET_DAYS. Not one that is meant to rest: in Backlog, waiting
    for a set time, or kept open."""
    if ticket.get("status") not in (*BUILDS, "waiting") or ticket.get("kept_open") is True:
        return False
    w = ticket.get("waiting_on")
    if ticket["status"] == "waiting" and isinstance(w, dict) and w.get("kind") == "time":
        return False
    stamps = [h.get("at") for h in ticket.get("history") or [] if isinstance(h, dict)]
    newest = None
    for text in [*stamps, ticket.get("last_at"), ticket.get("updated_at")]:
        try:
            at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            continue
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
        newest = at if newest is None or at > newest else newest
    return newest is not None and (now or datetime.now(UTC)) - newest > timedelta(days=QUIET_DAYS)
