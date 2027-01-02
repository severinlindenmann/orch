"""ORCH-6910: a message from the person's phone starts its helper at once and is first in line.

Such a start takes no new place under the helper limit (room), and waits first when it must wait. Pause,
usage limits, a busy computer and an add-on's wait still hold it (runs_start, runs_live).
ORCH-7021: the orch page opened through the relay counts like the app: most people answer there."""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

from orch import config, history, people, procs, tickets
from orch.errors import Refused

NEW_SECONDS = 24 * 3600  # automation starts a new phone ticket within a day (phone_tickets)
NEW_ON_PAGE = 15 * 60  # a ticket made on the page: later it is one of many, not a person who waits


def _away(by, via) -> bool:
    """Sent from the app, or by a person on the orch page through the relay (not at this computer)."""
    return via == "phone" or (via == tickets.PERSON_VIA and str(by or "").startswith("human:relay.rp_"))


def waiting(root: Path, tid: str) -> bool:
    """A message the person sent from their phone (the app or the page) in the last day waits for a helper
    here: an unread text, an answer no helper had yet, or the new ticket they made."""
    from orch import runs

    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError, AttributeError):
        since = time.time() - NEW_SECONDS

        def at_of(value) -> float:
            return runs._ts(value) or 0

        texted = {
            i["id"]
            for i in runs._pending_read(root, tid)
            if _away(i.get("by"), i.get("via")) and not i.get("delivered_at") and at_of(i.get("at")) > since
        }
        if texted and any(i["id"] in texted for i in runs.human_waiting(root, tid)):
            return True
        stored = tickets.load(root, tid)
        shown = history.acted_ticket(root, stored)  # an answer orch cannot stand behind is no person's
        raw = {q.get("id"): q for q in stored.get("questions") or []}
        worked = [r for r in stored.get("runs") or [] if isinstance(r, dict)]
        for q in shown.get("questions") or []:
            by, at, via = str(q.get("answered_by") or ""), q.get("answered_at"), q.get("via")
            if not history.is_person_line(by) or not _away(by, via) or q.get("answer") is None:
                continue
            if at_of(at) <= since:
                continue
            # given here (not only synced in), and that person and phone may still start work
            if not history.answer_proven(root, stored, raw.get(q.get("id"))) or not people.answer_still_ok(
                root, tid, q.get("id"), by, "start", via=via
            ):
                continue
            # a helper that was there at or after the answer has had it
            if all(r.get("ended") and at_of(r["ended"]) < at_of(at) for r in worked):
                return True
        relay = (stored.get("ext") or {}).get("relay") or {}
        if worked or runs.read(root, tid) is not None:
            return False
        made = at_of(stored.get("created_at"))
        if relay.get("origin") == "phone":
            return made > since
        first = next(iter(history.lines(root, stored)), {})
        if not _away(first.get("by"), first.get("via")) or made <= time.time() - NEW_ON_PAGE:
            return False
        return people.person_may(root, first["by"], "start")
    return False


def room(root: Path) -> bool:
    """A start for the phone goes over the helper limit (the one the person set, else Helpers working at
    once), but by HARD_EXTRA at most: a burst of messages never floods the computer."""
    from orch import runs_live

    live = runs_live.live_alive(root)
    most = runs_live.max_live(root) or config.auto_max(root)
    # every open session counts, also idle ones on finished tickets
    open_now = max(len(live), len(runs_live.live_all(root))) + len(runs_live.oneshot_alive(root, live))
    return open_now < most + runs_live.HARD_EXTRA


def is_first(root: Path, tid: str, items: list[dict]) -> bool:
    """Queued for the phone, and still urgent (asked again only for those: the line is read often)."""
    return any(i.get("first") for i in items) and waiting(root, tid)


def line_first(root: Path, tid: str, items: list[dict]) -> bool:
    """This start in line is for the person's phone and may go over the helper limit."""
    return is_first(root, tid, items) and room(root)


@contextlib.contextmanager
def place(root: Path, tid: str, by: str, queue):
    """runs_live.auto_place for a phone start: it takes no new place, but looks at its own ceiling (room)
    under the same lock, so two starts at the same moment never both pass it."""
    from orch import runs, runs_live

    with procs.file_lock(runs.run_dir(root) / "auto.lock") as got:
        if by in runs_live.MANAGED:
            runs_live.refuse_managed(root, tid, by)  # off or paused since the start was asked for
        if not (got and room(root)):
            why = "as many extra helpers as a phone message may start are at work"
            queue(why)
            raise runs_live.wait_in_line(root, tid, runs_live.Hold(why))
        yield
