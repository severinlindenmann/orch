"""The lead helper of a space (ORCH-4225, plan ORCH-4202 part 2a).

One lasting helper per space, on one hidden ticket (flag session: "space", the space's id in `space`; made by
`ensure`). Like the empty helper (sessions.py) it is a normal live helper for runs, slots and the idle close,
it works in the workspace folder, and its chat is that ticket's history, so a stopped lead keeps its chat and
the next start continues the same conversation. The hidden ticket is filtered out where every hidden ticket is
(tickets.hidden_kind -> list_all, the ticket index, counts, search, Needs you, the dashboard, Usage, the
phone), never by a check of its own.

Report-back: when a ticket of the space asks a question or moves to Review or Done (tickets.ask and
tickets.set_status call tickets.space_report after their own write), `report` appends ONE report line to the
lead's history through the locked writer (tickets.apply_op -> add_history, field `report`) and queues the
same words as input for the lead's session (runs_live.send): delivered now when the lead runs, kept in its
input and given at its next start while it is stopped. A report never starts the lead. The one thing that does
is an item its space is not sure about (inbox_start, ORCH-6224), when the start rule says yes.

Questions stay on their own ticket (R2.5): a report card carries the ticket and the question id, and its
answer buttons answer that question with the normal answer of the ticket (`orch answer <ticket> <q>`, the
dashboard's answer action), never a second record. `reports` reads the question's state from the ticket
itself, so a card shows answered as soon as the ticket's question is.

First plan: a lead started on a space with nothing in it proposes a first plan as proposed to-dos
(`orch space todo ... --propose`); the person keeps or drops them (`orch space keep|drop`).
"""

from __future__ import annotations

import os
from pathlib import Path

from orch import history, runs, runs_live, spaces, tickets
from orch.errors import Refused

BY = "orch"
EVENTS = ("asked", "finished")
REPORTS_MAX = 200  # report cards `reports` gives at most (newest)
TITLE_MAX = 120


def lead_id(root: Path, sid: str) -> str | None:
    """The id of the space's hidden lead ticket, or None before the lead was first needed (the oldest wins
    when one was made twice)."""
    for t in tickets.hidden_tickets(root):
        if (
            isinstance(t, dict)
            and t.get("session") == tickets.SPACE_LEAD
            and t.get("space") == sid
            and tickets.hidden_kind(t) == tickets.SPACE_LEAD
        ):
            return t["id"]
    return None


def is_lead(ticket) -> bool:
    return isinstance(ticket, dict) and tickets.hidden_kind(ticket) == tickets.SPACE_LEAD


def _title(sp: dict) -> str:
    return f"Lead of {sp['name']}"[:TITLE_MAX]


def ensure(root: Path, sid: str, by: str) -> str:
    """The space's lead ticket, made once (two first calls at once make one ticket). Kept out of git like the
    other sessions without a ticket: it is this computer's own conversation."""
    from orch import harness

    if tid := lead_id(root, sid):
        return tid
    sp = spaces.load(root, sid)
    with tickets.locked(root, f"once-lead-{sid}"):
        if tid := lead_id(root, sid):
            return tid
        t = tickets.now()
        ticket = {
            "schema": "orch.ticket/1",
            "id": tickets.new_id(root),
            "title": _title(sp),
            "session": tickets.SPACE_LEAD,
            "space": sid,
            "status": "open",
            "note": f"The lead helper of the space {sp['name']}: its conversation, never a piece of work.",
            "created_at": t,
            "updated_at": t,
            "checklist": [],
            "refs": [],
            "questions": [],
            "history": [],
        }
        tickets.add_history(ticket, by, "Created", "cli", at=t)
        tickets.save(root, ticket)
    harness.protect_local(root)
    return ticket["id"]


def state(root: Path, sp: dict) -> dict:
    """{id, running, working, agent, model, waiting} of the space's lead: id None before it was first needed;
    working: it does something right now (a live one stays on between two messages, ORCH-6911); waiting:
    report lines it has not read yet (queued while it is stopped)."""
    tid = lead_id(root, sp["id"])
    if tid is None:
        return {"id": None, "running": False, "working": False, "agent": None, "model": None, "waiting": 0}
    from orch import chat

    on = runs.snapshot(root, tid).held
    model = None
    try:
        model = tickets.next_model(tickets.load(root, tid))
    except Exception:  # noqa: BLE001 - a broken ticket shows no model
        pass
    return {
        "id": tid,
        "running": on,
        "working": on and chat._helper_busy(root, tid),
        "agent": (runs.read(root, tid) or {}).get("agent") if on else None,
        "model": model,
        "waiting": sum(1 for i in runs.undelivered(root, tid) if i.get("kind") == "event"),
    }


def start(root: Path, ref, by: str, *, model: str | None = None, agent: str | None = None) -> dict:
    """Start the space's lead (or go to it when it runs): {space, lead, started, notes}. A finished space
    has no lead. model: the person's pick for the start; a running lead keeps its model."""
    from orch import adapters

    sp = spaces.resolve(root, ref)
    if sp.get("finished_at"):
        raise Refused(f"{sp['name']} is finished. Open it again first: orch space reopen {sp['id']}")
    if agent:
        adapters.load(agent, root)  # refuses a tool nobody knows, before anything starts
    tid = ensure(root, sp["id"], by)
    notes: list[str] = []
    started = False
    if not runs.snapshot(root, tid).held:
        if model:
            t = tickets.load(root, tid)
            if model != tickets.next_model(t):
                tickets.set_model(root, tid, model, by)
        r = runs.start(root, tid, by, mode="live", agent=agent)
        started, notes = True, list(r.get("notes") or [])
    return {"space": sp["id"], "lead": state(root, sp), "started": started, "notes": notes}


def stop(root: Path, ref, by: str) -> dict:
    """Stop the space's lead. Its chat stays; reports from now on wait for its next start. Every ticket it
    holds is let go at once (ORCH-4337), not only when its lease runs out."""
    from orch import spaces_work

    sp = spaces.resolve(root, ref)
    tid = lead_id(root, sp["id"])
    stopped = bool(tid and runs.snapshot(root, tid).held and runs_live.stop(root, tid, hold=True))
    released = spaces_work.release(root, sp["id"], [], by)
    return {"space": sp["id"], "lead": state(root, sp), "stopped": stopped, "released": released}


# ---- report-back -------------------------------------------------------------------------------------------


def _key(t: dict) -> str:
    return t.get("key") or t["id"]


def _question(t: dict, qid: str | None) -> dict | None:
    return next((q for q in t.get("questions") or [] if q.get("id") == qid), None) if qid else None


def _words(t: dict, event: str, q: dict | None) -> str:
    title = " ".join(str(t.get("title") or "").split())[:TITLE_MAX]
    if event == "asked":
        text = " ".join(str((q or {}).get("text") or "").split())[:300]
        return f"{_key(t)} {title} asks: {text}"
    done_n, total = tickets.checks_done(t)
    steps = f" ({done_n} of {total} steps done)" if total else ""
    where = "Review" if t.get("status") == "review" else "Done"
    return f"{_key(t)} {title} is finished and in {where}{steps}."


def _report_id(t: dict, event: str, qid: str | None) -> str:
    """The same event of the same ticket is reported once (a retried write, two hooks)."""
    return f"{event}:{t['id']}:{qid if event == 'asked' else t.get('updated_at')}"


def report(root: Path, ticket: dict, event: str, *, qid: str | None = None) -> dict | None:
    """One report line in the lead's chat for an event of a space's ticket; None when there is nothing to
    report (no space, a hidden ticket, the lead itself asking, a finished space, the same report again)."""
    if event not in EVENTS:
        raise Refused(f"A report is one of: {', '.join(EVENTS)}.")
    sid = ticket.get("space")
    if not sid or tickets.is_hidden(ticket):
        return None
    try:
        sp = spaces.load(root, sid)
    except Refused:
        return None
    if sp.get("finished_at"):
        return None
    q = _question(ticket, qid)
    if event == "asked" and q is None:
        return None
    lead = ensure(root, sid, BY)
    if os.environ.get("ORCH_TICKET") == lead:
        return None  # the lead asked on a space ticket itself: it knows
    rid = _report_id(ticket, event, qid)
    text = _words(ticket, event, q)
    card = {"id": rid, "event": event, "ticket": ticket["id"]}
    if qid:
        card["question"] = qid
    made: list[bool] = []

    def op(t):
        if any(isinstance(h.get("report"), dict) and h["report"].get("id") == rid for h in _own_lines(t)):
            return tickets.NO_WRITE
        tickets.add_history(t, BY, f"Report: {text}", "space", report=card)
        made.append(True)

    tickets.apply_op(root, lead, op, by=BY)
    if not made:
        return None
    try:  # delivered now when the lead runs; else it waits in the lead's input for its next start
        runs_live.send(root, lead, BY, f"Report from your space: {text}", "event")
    except Exception:  # noqa: BLE001 - the line is in the chat; the nudge is extra
        pass
    return card


def _own_lines(t: dict) -> list[dict]:
    """The lead ticket's lines inside the write op, to find a report written before (only the report ids,
    never an author)."""
    hist = t.get("history")
    return [h for h in hist if isinstance(h, dict)] if isinstance(hist, list) else []


def reports(root: Path, ref, limit: int = 50) -> dict:
    """The report cards of the space's lead chat, newest last: {space, lead, cards}. Each card: {id, event,
    at, text, ticket: {id, key, title, status}, question: {id, text, options, recommended, answered,
    answer, said} | None}. The question is read from its own ticket now, so a card shows the answer as soon as
    the ticket's question has one; the card's buttons answer it there (orch answer <ticket> <q>)."""
    sp = spaces.resolve(root, ref)
    lead = lead_id(root, sp["id"])
    cards: list[dict] = []
    if lead is not None:
        lines = [
            h for h in history.lines(root, tickets.load(root, lead)) if isinstance(h.get("report"), dict)
        ]
        for h in lines[-max(1, min(limit, REPORTS_MAX)) :]:
            r = h["report"]
            cards.append(_card(root, r, h))
    return {"space": sp["id"], "lead": state(root, sp), "cards": cards}


def _card(root: Path, r: dict, line: dict) -> dict:
    card = {
        "id": r.get("id"),
        "event": r.get("event"),
        "at": line.get("at"),
        "text": str(line.get("text") or "").removeprefix("Report: "),
        "ticket": None,
        "question": None,
    }
    try:
        t = tickets.load(root, str(r.get("ticket")))
    except Exception:  # noqa: BLE001 - a deleted ticket keeps its card, without buttons
        return card
    card["ticket"] = {"id": t["id"], "key": t.get("key"), "title": t.get("title"), "status": t.get("status")}
    q = _question(t, r.get("question"))
    if q is not None:
        card["question"] = {
            "id": q["id"],
            "text": q.get("text"),
            "options": list(q.get("options") or []),
            "recommended": q.get("recommended"),
            "answered": q.get("answer") is not None,
            "answer": q.get("answer"),
            # the answer with the words typed with it, which can overrule the pick (ORCH-6526)
            "said": tickets.answer_words(q) if q.get("answer") is not None else None,
        }
    return card


# ---- the lead's start text ---------------------------------------------------------------------------------


def _empty(sp: dict, root: Path) -> bool:
    return not sp["todos"] and not spaces.tickets_of(root, sp["id"])


def prompt(root: Path, ticket: dict, news: str = "") -> str:
    """What a fresh lead starts with: its space, its job, the report-back and, for an empty space, the first
    plan to propose."""
    tid = ticket["id"]
    sid = str(ticket.get("space") or "")
    try:
        sp = spaces.load(root, sid)
    except Refused:
        sp = {"id": sid, "name": sid, "todos": []}
    about = [f'You are the lead helper of the space "{sp["name"]}" ({sid}).']
    if sp.get("ends"):
        about.append(f"It ends on {sp['ends']}.")
    out = [
        " ".join(about),
        f"This hidden ticket ({tid}) is only your conversation: never add tasks to it, never finish it or "
        "move its status. Read .agents/skills/orch/SKILL.md and its page topics/spaces.md first. "
        "The person talks to you here. Answer short and in plain words, in the person's language.",
        f"See the space: orch space show {sid}. Keep its plan current: to-dos with orch space todo / done, "
        "tickets with orch space add / move (stages now, next, later, idea). Work you do on one of its "
        "tickets is tracked on THAT ticket with the normal orch check commands; small things stay to-dos.",
        "Helpers sent off on the space's tickets report back to you: a line 'Report from your space: ...' "
        "comes in when one asks a question or finishes. A question stays on its own ticket: never answer it "
        "for the person; tell them in one line, they answer it on the card. Look at a finished ticket and "
        "move the plan on.",
        "Ask before anything the orch skill's ask list names (cannot be undone, costs money, production, "
        "deletes real data, visible outside).",
    ]
    if _empty(sp, root) and sid:
        out.append(
            "The space is new and still empty. Propose a first plan now: 3 to 8 short to-dos from its name, "
            f'goal and notes, each with orch space todo {sid} "<to-do>" --stage now|next|later --propose. '
            "The person keeps or drops them. Then say in two lines what you proposed and wait."
        )
    if news:
        out.append("New since you last looked:\n" + news)
    from orch import spacebrief

    part = spacebrief.text(root, ticket, out)  # its goal and all of its notes
    if part:
        out.insert(1, part)
    return "\n\n".join(out)[:12000]
