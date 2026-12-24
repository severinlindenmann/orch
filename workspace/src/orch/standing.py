"""Where an unfinished ticket stands (ORCH-4982): is it built and only waits for the merge, and if it waits,
for what. The ONE rule behind these two facts, so every page that groups by them counts the same (R4.3).

Pure over a ticket dict; GitHub is not asked: a pull request's state is the one recorded on the ticket.
Neither fact is a status: nothing is stored and nothing starts or stops because of it.
"""

from __future__ import annotations

import re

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
    from orch import stuck

    if ticket.get("status") not in BUILDS or not stuck.open_pulls(ticket) or pull_trouble(ticket):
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
