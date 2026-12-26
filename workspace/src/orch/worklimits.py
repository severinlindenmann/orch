"""Never more work than can be finished (ORCH-5931, ORCH-5932; owner, 25 Dec 2026).

Four numbers in [workflow] of .orch/config.toml, each 1 to 1000 or `none` (off); helpers only lower them:

- findings_per_job (8): a finding is a ticket a helper makes while it works on another ticket, outside that
  ticket's own family (its sub-tickets are its plan, never findings). One job makes at most this many a day.
- findings_unstarted (50): with more findings than this still in Backlog or To do, no new one is made.
- review_cards (30): with this many cards waiting on Review, a helper adds no question or card of its own.
- queue_builds (30): with more pull requests than this in the merge queue, no build starts by itself. Reviews,
  cause-finding, work already begun and every start a person makes go on.

A person is never held by any of them, and neither is a helper in the Chat or the Manager.
Nothing here makes an AI call.
"""

from __future__ import annotations

import contextlib
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from orch import config, mergequeue, tickets
from orch.errors import Refused

DAY = 24 * 3600
UNSTARTED = ("open", "ready")
BUILDS = ("feature", "small_feature", "small_bug")  # kinds that end in a change, whatever the title says
# a title that says: this ticket only looks (a review, or finding a cause)
_LOOKS = re.compile(
    r"\W*((security |code |design )?review(:| of\b)|investigat\w+|research\b|look into\b|triage\b"
    r"|find (out|the (root )?cause)\b|(root )?cause of\b|why\b)",
    re.I,
)


def in_force(root: Path) -> bool:
    """Every one of the four limits is on (Usage splits work over the subscriptions only then, ORCH-5933)."""
    return all(config.work_limit(root, k) is not None for k in config.WORK_LIMITS)


# ---------------------------------------------------------------- findings


def _top(root: Path, tid: str) -> str:
    seen: set[str] = set()
    while tid not in seen:
        seen.add(tid)
        try:
            up = tickets.load(root, tid).get("parent")
        except Refused:
            break
        if not isinstance(up, str):
            break
        tid = up
    return tid


def finding_of(root: Path, job: str | None, parent: str | None) -> str | None:
    """The job a new ticket is a finding of, or None. job: the ticket of the helper run that makes it."""
    if job is None or tickets.is_hidden(tickets.load(root, job)):
        return None
    if parent is not None and _top(root, parent) == _top(root, job):
        return None
    return job


def _age(t: dict, now: float) -> float:
    try:
        return now - datetime.fromisoformat(str(t.get("created_at")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def refuse_finding(root: Path, job: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    found = [t for t in tickets.list_all(root) if isinstance(t.get("found_on"), str)]
    instead = (
        'Write it on the ticket you work on instead: orch log <id> "<what you found>". '
        "Work that belongs to that ticket goes under it: orch ticket new ... --parent <id>."
    )
    most = config.work_limit(root, "findings_per_job")
    mine = sum(1 for t in found if t["found_on"] == job and _age(t, now) < DAY)
    if most is not None and mine >= most:
        raise Refused(f"This ticket's work already made {mine} findings today, the most allowed. {instead}")
    most = config.work_limit(root, "findings_unstarted")
    left = sum(1 for t in found if t.get("status") in UNSTARTED)
    if most is not None and left > most:
        raise Refused(f"{left} findings wait and nobody started them, so no new one is made. {instead}")


# ---------------------------------------------------------------- Review cards


def cards_waiting(root: Path) -> int:
    """The questions and results waiting on Review (the page's own count)."""
    from orch import counts

    every = tickets.list_all(root)
    got = counts.needs_you(every, counts.quiet(root, every))
    return got["questions"] + got["results"]


def refuse_card(root: Path, tid: str, text: str) -> None:
    """Refuse a helper's new question or card while Review is full. The same question asked again passes: it
    adds no card."""
    most = config.work_limit(root, "review_cards")
    if most is None:
        return
    t = tickets.load(root, tid)
    if tickets.is_hidden(t) or any(
        q.get("answer") is None and q.get("text") == (text or "").strip() for q in t.get("questions") or []
    ):
        return
    n = cards_waiting(root)
    if n >= most:
        raise Refused(
            f"{n} cards already wait for the person on Review, the most allowed. Decide it yourself when it "
            "can be undone. Otherwise go on with the other steps, then ask again later: "
            f"orch wait {t.get('key') or tid} --until {datetime.now() + timedelta(days=1):%Y-%m-%dT09:00}"
        )


# ---------------------------------------------------------------- the long merge queue


def queue_length(root: Path) -> int | None:
    """Pull requests waiting to merge; None without a merge queue or when it cannot be read."""
    q = mergequeue.Queue(root)
    try:
        return len(q.waiting) if q.provider else None
    except Refused:
        return None


def is_new_build(t: dict) -> bool:
    """A ticket whose first start would make new work for the merge queue. Work already begun (a helper was on
    it, or it has a pull request) is finished, never held."""
    if t.get("started") or any(
        isinstance(r, dict) and r.get("kind") == "github-pr" for r in t.get("refs") or []
    ):
        return False
    kind = tickets.kind(t)
    if kind in BUILDS:
        return True
    return kind != "draft" and not _LOOKS.match(str(t.get("title") or ""))


def queue_long(root: Path) -> dict | None:
    """{"waiting": n, "limit": m} while builds do not start by themselves, else None."""
    most = config.work_limit(root, "queue_builds")
    n = queue_length(root) if most is not None else None
    return {"waiting": n, "limit": most} if n is not None and most is not None and n > most else None


def held_words(held: dict) -> str:
    return (
        f"{held['waiting']} pull requests wait to merge (more than {held['limit']}), so no build starts by "
        "itself; a start you make yourself still runs"
    )


def may_build(root: Path, t: dict) -> tuple[bool, str]:
    """(may orch start this ticket by itself as far as the merge queue goes, why not)."""
    held = None
    with contextlib.suppress(OSError, ValueError, KeyError):
        held = queue_long(root) if is_new_build(t) else None
    return (False, held_words(held)) if held else (True, "")
