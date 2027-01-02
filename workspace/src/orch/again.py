"""Writing in a finished or closed ticket's chat starts its work again (ORCH-7040, the owner's pick on
ORCH-7008; replaces the rule of 22 December that a closed ticket can only be read).

- `start`: the person's words are one chat line on the ticket, the ticket leaves Review, Done or Won't do in
  the same write, and the words wait for its helper (the caller starts one, as for every ticket chat line).
- A closed ticket never goes on where its work was merged: its old copy goes the regular way first
  (worktrees.remove), a branch left from a merged pull request is set aside, and the helper is told to hand
  over a new pull request.
- `talk`: one chat line and nothing else; `start` with that line's id starts the work after all.
- `undo`: takes back exactly the start: the helper stops, the message is no longer waiting for it, and the
  ticket is where it was. The chat line stays. Refused once the helper finished a step, asked something or
  linked something: that cannot be taken back from here, and Stop is the honest button then.

`ticket["again"]` holds what Undo needs: {id, at, by, from, superseded_by?, done, refs, asked}.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from orch import chat, runs, runs_live, tickets
from orch.errors import Refused

FINISHED = ("review", *tickets.CLOSED)
TOO_LATE = (
    "This can't be undone any more: {why}. Press Stop to stop the helper; what it did stays on the ticket."
)
STOPPED_LATE = "This can't be undone any more: {why}. The helper is stopped; what it did stays on the ticket."
NEW_ROUND = (
    "This ticket was finished and closed. The person's next message starts its work again. Add a task for "
    "what they ask now. Its earlier work was handed over: never go on on the earlier branch or its pull "
    "request. Work in a new copy on a new branch from the newest version (`orch copy make`), push it under a "
    "new name, and open a new pull request."
)


def _person(by: str | None) -> str:
    who = tickets.current_actor(by)
    if not who.startswith("human:") or tickets.agent_tool():
        raise Refused("Only a person starts a finished ticket again by writing in its chat.")
    return who


def _done_steps(t: dict) -> int:
    return sum(1 for c in t.get("checklist") or [] if isinstance(c, dict) and c.get("done"))


def _asked(t: dict) -> int:
    return len(t.get("questions") or [])


def talk(root: Path, ref: str, text: str, by: str | None = None, by_name: str | None = None) -> dict:
    """Words in a finished or closed ticket's chat that ask for nothing ("thanks"): one chat line, no helper
    is told and none starts. `start` with this line's id starts the work after all."""
    text = chat._ticket_text(text)
    who = _person(by)
    t = chat._chat_ticket(root, ref)
    if t.get("status") not in FINISHED:
        return chat.say_ticket(root, t["id"], text, who, by_name)
    mid = tickets.chat_line_id()
    tickets.apply_op(
        root,
        t["id"],
        lambda tk: tickets.add_history(
            tk, who, text, tickets.PERSON_VIA, chat=True, mid=mid, by_name=by_name
        ),
        by=who,
    )
    from orch import ticketchats

    ticketchats.mark_acted(root, t["id"], line_id=mid)
    return {"id": mid, "ticket": t["id"], "key": t.get("key") or t["id"], "talk": True}


def _line_text(root: Path, t: dict, mid: str, who: str) -> str:
    """The words of a message that stands in the chat: only this person's own, written on this computer
    (a line that came with a synced or edited ticket file never becomes an order to a helper)."""
    from orch import history

    e = next((e for e in history.lines(root, t) if isinstance(e, dict) and e.get("id") == mid), None)
    if (
        e
        and e.get("chat_message") is True
        and e.get("by") == who
        and history.made_here(root, t["id"], [e])[0]
    ):
        return chat._ticket_text(e.get("text"))
    raise Refused("That message can't start the work from here. Write it again.")


def start(
    root: Path,
    ref: str,
    text: str,
    by: str | None = None,
    by_name: str | None = None,
    line: str | None = None,
) -> dict:
    """The person's words in the chat of a ticket in Review, Done or Won't do: its work starts again. On any
    other ticket it is a plain chat line (chat.say_ticket): somebody opened it meanwhile. line: the words are
    a message that stands in the chat already (`talk`)."""
    who = _person(by)
    t = chat._chat_ticket(root, ref)
    text = _line_text(root, t, line, who) if line else chat._ticket_text(text)
    if line and t.get("status") not in FINISHED:
        raise Refused("The work goes on already.")
    tid, was = t["id"], t.get("status")
    if was not in FINISHED:
        return chat.say_ticket(root, tid, text, who, by_name)
    if was in tickets.CLOSED:
        from orch import worktrees

        worktrees.new_round(root, tid)  # while it is still closed: nothing unsaved is ever removed
    mid = line or tickets.chat_line_id()

    def op(ticket):
        old = ticket.get("status")
        if old != was:
            raise Refused("This ticket changed a moment ago. Look at it again, then send your message.")
        keep = {"id": mid, "at": tickets.now(), "by": who, "from": old, "done": _done_steps(ticket),
                "refs": len(ticket.get("refs") or []), "asked": _asked(ticket)}  # fmt: skip
        if ticket.get("superseded_by"):
            keep["superseded_by"] = ticket.pop("superseded_by")
        ticket["again"] = keep
        ticket["status"] = "ready"
        ticket["waiting_on"] = None
        ticket.pop("waits", None)
        if not line:
            tickets.add_history(ticket, who, text, tickets.PERSON_VIA, chat=True, mid=mid, by_name=by_name)
        tickets.add_history(ticket, who, f"Status {old} -> ready")

    tickets.apply_op(root, tid, op, by=who)
    from orch import ticketchats, worktrees

    worktrees.note_start(root, tid, mid)
    ticketchats.mark_acted(root, tid, line_id=mid)
    key = t.get("key") or tid
    hint = chat.ticket_hint(key)
    if was in tickets.CLOSED:
        hint = NEW_ROUND + "\n\n" + hint
    runs.pending_add(root, tid, "orch", "event", hint, "chat")
    sent = runs_live.send(root, tid, who, text, pid=chat.input_id(mid))
    return {"id": mid, "ticket": tid, "key": key, "send": sent, "again": {"id": mid, "from": was}}


def why_not(t: dict, mid: str) -> str:
    """Why the start by the line `mid` cannot be undone any more; "" when it can."""
    a = t.get("again")
    if not isinstance(a, dict) or a.get("id") != mid or a.get("from") not in FINISHED:
        return "something newer happened on this ticket"
    if t.get("status") in FINISHED:
        return "the helper finished already"
    if _done_steps(t) > a.get("done", 0):
        return "the helper finished a step"
    if len(t.get("refs") or []) > a.get("refs", 0):
        return "the helper linked something it made"
    return "the helper asked you something" if _asked(t) > a.get("asked", 0) else ""


def _forget_input(root: Path, tid: str, mid: str) -> bool:
    """The message and orch's hint before it no longer wait, and the same message can be sent
    again. True when a helper had read it."""
    pid = chat.input_id(mid)
    with runs.locked(root, tid):
        items = runs._pending_read(root, tid, True)
        at = next((i for i, x in enumerate(items) if x["id"] == pid), None)
        if at is None:
            return True
        read = bool(items[at].get("delivered_at"))
        gone = {pid}
        if at and items[at - 1].get("via") == "chat" and items[at - 1].get("by") == "orch":
            gone.add(items[at - 1]["id"])
        keep = [x for x in items if x["id"] not in gone]
        runs._pending_write(root, tid, keep)
        rec = runs.read(root, tid)
        if rec is not None and rec.get("pending") and not any(not x.get("delivered_at") for x in keep):
            rec["pending"] = False
            runs._write(root, rec)
    return read


def undo(root: Path, ref: str, mid: str, by: str | None = None) -> dict:
    """Take back the start that the chat line `mid` made: see the module's first lines."""
    who = _person(by)
    t = chat._chat_ticket(root, ref)
    from orch import worktrees

    tid = t["id"]
    if why := why_not(t, mid):
        raise Refused(TOO_LATE.format(why=why))
    if worktrees.made_since(root, tid, mid):
        raise Refused(TOO_LATE.format(why="the helper changed files"))
    runs_live.leave_line(root, tid)
    stopped = runs_live.stop(root, tid, hold=True)

    def op(ticket):
        if why := why_not(ticket, mid) or ("the helper changed files" if changed else ""):
            raise Refused(STOPPED_LATE.format(why=why))  # it made something while it was being stopped
        a = ticket.pop("again")
        old, ticket["status"] = ticket["status"], a["from"]
        ticket["waiting_on"] = None
        ticket.pop("waits", None)
        if a.get("superseded_by"):
            ticket["superseded_by"] = a["superseded_by"]
        tickets.add_history(ticket, who, f"Status {old} -> {a['from']}")

    changed = worktrees.made_since(root, tid, mid)
    try:
        t = tickets.apply_op(root, tid, op, by=who)[0]
        read = _forget_input(root, tid, mid)
    finally:
        with contextlib.suppress(Exception):
            runs_live.clear_held(root, tid)  # taken back or not: a later message starts a helper as usual
    return {
        "ticket": tid,
        "key": t.get("key") or tid,
        "status": t["status"],
        "stopped": stopped,
        "read": read,
    }
