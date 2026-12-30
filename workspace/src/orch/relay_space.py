"""ORCH-6223: what another workspace sent, on its way to a space: how often it was passed on by itself
and the Inbox as the place where a rule or a person takes it from. A part of relay.py, in its own file."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from orch.errors import Refused


def hops(body: dict) -> int:
    """How often a message was passed on by itself (body.hops); anything odd counts as none."""
    n = body.get("hops")
    return min(n, 99) if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


CHAIN_S = 12 * 3600  # a send of a ticket counts on from what it received this long ago at most
GO, STOP = "Go on", "Stop here"  # the question on a ticket where the talk waits (kind LOOP_KIND)
LOOP_KIND = "relay:loop"


def passed(root: Path, msg: dict) -> int:
    """ORCH-6254: how often the talk a received message is part of went on by itself: what it says (body.hops)
    or, when it answers a message of ours, one more than ours said (a sender with an older orch says nothing).
    A message their person wrote starts the count again, and so does a said 0: a person there let the talk go
    on (ORCH-6416). Like body.via it is the sender's word: it never frees a talk that waits here (waits)."""
    from orch import relay_view

    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    if relay_view.wrote(body) == "person":
        return 0
    said = body.get("hops")
    if isinstance(said, int) and not isinstance(said, bool) and said == 0:
        return 0
    n, rt = hops(body), msg.get("reply_to")
    if isinstance(rt, str) and rt:
        mine = next((e for e in reversed(relay_view._sent(root)) if e.get("id") == rt), None)
        if mine is not None and mine.get("to") == msg.get("from"):
            n = max(n, hops(mine) + 1)
    return n


def moved(root: Path, msg: dict, old: str, tid: str) -> int:
    """The count of a message a helper moves from ticket `old` to `tid`: moving it frees nothing. As if it
    arrived now, plus a talk that waits where it was; a person who acted there since has let it go."""
    frm = msg["from"]
    if _count_of(root, old, frm) == -1:
        return waits(root, tid, frm)
    return max(passed(root, msg), waits(root, old, frm), waits(root, tid, frm))


def too_often(n: int) -> bool:
    """Passed on by itself more than twice: it waits for a person."""
    from orch import inbox_space

    return n > inbox_space.HOPS_MAX


def looped(root: Path, msg: dict) -> bool:
    return too_often(passed(root, msg))


def next_hops(root: Path, to: str, ticket: str | None, reply_to: str | None) -> int | None:
    """body.hops of a message a helper sends the workspace `to`: one more than what it answers (the newest one
    this ticket got from them, else the one `reply_to` names). 0: a person did something on the ticket since
    (then this is their talk, not one that runs by itself); the message says so, so the other side starts
    again too (ORCH-6416). None: it answers nothing from them, the message says nothing. Refused while the
    talk waits for the person, or was stopped by them."""
    from orch import relay

    seen = next((r for r in relay.pickups(root) if r.get("id") == reply_to), {}) if reply_to else {}
    # also the run's own ticket and the one their message landed on: leaving --ticket out frees nothing
    refs = dict.fromkeys(x for x in (ticket, os.environ.get("ORCH_TICKET"), seen.get("ticket")) if x)
    counts = [c for ref in refs if (c := _count_of(root, ref, to)) is not None]
    if not counts and reply_to:
        with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
            msg = relay.load_message(root, reply_to)
            at, tid = str(seen.get("at") or msg.get("created_at") or ""), seen.get("ticket") or ticket
            if msg.get("from") == to and at:
                counts = [-1 if tid and _person_since(root, tid, at) else passed(root, msg)]
    if not counts:
        return None
    if max(counts) < 0:
        return 0
    n = max(counts)
    if too_often(n):  # a helper that already runs would else go on with them past the card
        raise Refused(
            "Not sent: this talk with the other workspace went on by itself more than twice, so it waits for "
            f"your person ({GO} on the ticket, or a message from them there). Go on with work that needs no "
            "answer from them."
        )
    return min(n + 1, 99)


def _count_of(root: Path, ref: str, ws: str) -> int | None:
    """The count of the talk with `ws` on a ticket;
    -1 when a person here did something since, None: no talk."""
    from orch import tickets

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        tid = tickets.resolve(root, ref)
        c = _chains((tickets.load(root, tid).get("ext") or {}).get("relay") or {}).get(ws)
        if c is None:
            return None
        n, at = hops({"hops": c.get("n")}), str(c.get("at") or "")
        if _recent(at) or too_often(n):  # a stop never ages
            return -1 if _person_since(root, tid, at) else n
    return None


def waits(root: Path, tid: str, ws: str) -> int:
    """The count of a talk with `ws` that waits for (or was stopped by) the person here, else 0."""
    n = _count_of(root, tid, ws) or 0
    return n if too_often(n) else 0


def _chains(r: dict) -> dict[str, dict]:
    c = r.get("chain")
    return {k: v for k, v in c.items() if isinstance(v, dict)} if isinstance(c, dict) else {}


def count(r: dict, frm: str, n: int) -> None:
    """Keep on the ticket (its ext.relay) how far the talk with `frm` got: one count per workspace, so a third
    one's message never frees a talk that waits. At most 20, the newest."""
    from orch import tickets

    kept = [(k, v) for k, v in _chains(r).items() if k != frm]
    r["chain"] = dict([*kept, (frm, {"n": n, "at": tickets.now()})][-20:])


def _recent(at) -> bool:
    from orch import relay

    age = relay._age_seconds(at)
    return age is not None and age <= CHAIN_S


def _person_since(root: Path, tid: str, at: str) -> bool:
    """A person who may decide here wrote or answered on the ticket since: not a Decline or Stop here, and on
    the card of a talk that waits only a Go on that counts (relayask.choice)."""
    from orch import history, relay, relayask, review, runs, tickets

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        if runs.person_wrote_since(root, tid, at):
            return True
        t = history.acted_ticket(root, tickets.load(root, tid))
        for q in t.get("questions") or []:
            if review.applies_now(t, q) is not q:
                continue  # they changed this answer: the newer one is in the list too
            by, said = str(q.get("answered_by") or ""), str(q.get("answer") or "")
            if not by.startswith("human:") or str(q.get("answered_at") or "") < at:
                continue
            if q.get("kind") == LOOP_KIND:
                if relayask.choice(root, tid, q) == "go":
                    return True
            elif q.get("kind") in relay.PERSON_KINDS and (said.startswith(relayask.DECLINE) or said == "no"):
                continue
            elif relay._go_counts(root, tid, q):
                return True
    return False


def ask_to_go_on(root: Path, tid: str, who: str, said: str, by: str) -> str | None:
    """The talk with the workspace `who` went on by itself too often: one card on the ticket with their last
    words, never a second while one is open. Returns its id: the message is held on it, as a request is on its
    card (relay.apply_request_answers), so only a person's Go on lets a helper start."""
    from orch import tickets

    for q in tickets.load(root, tid).get("questions") or []:
        if q.get("kind") == LOOP_KIND and q.get("answer") is None and not q.get("taken_back"):
            return q["id"]
    title = f"{who[:1].upper()}{who[1:]} and your helper answered each other without you"
    notes = {
        GO: "A helper reads their message and may answer.",
        STOP: "No helper starts. Their message stays on the ticket.",
    }
    for words in (said, ""):  # words that look like a password are left out, so the card can still be asked
        card = {"who": who, "title": title, "said": words, "notes": notes}
        text = title + (f':\n\n"{words}"' if words else ".")
        text += f"\n\n{GO}: {notes[GO]} {STOP}: {notes[STOP]}"
        try:
            _, q = tickets.ask(root, tid, text, [GO, STOP], None, by, kind=LOOP_KIND, request=card)
            return q["id"]
        except Refused:
            continue
    return None  # it could not be asked: no helper starts, their message is on the ticket


def drop(root: Path, msg: dict, who: str, words: str) -> tuple[str, None] | None:
    """ORCH-6223: a new request of a workspace that fits a person's rule goes to the Inbox for that space, and
    so does one passed on by itself too often (it waits there for a person). Only from a workspace that may
    give tasks: any other keeps the OK card."""
    from orch import inbox_drop, inbox_space, relay

    mid, frm = msg["id"], msg["from"]
    if not relay.may_give_tasks(root, frm):
        return None
    n = passed(root, msg)
    if not too_often(n):
        cfg = inbox_space.settings(root)
        ruled = inbox_space.rule_for(cfg, {"source": "workspace", "from": frm})
        if not ruled or msg.get("type") == "file":
            return None
    if msg.get("type") == "file":
        return relay._peer_file_drop(root, msg, who, words)
    r = inbox_drop.drop(
        root,
        [],
        text=words,
        source="workspace",
        frm=frm,
        from_name=who,
        by=relay._by_relay(frm),
        batch=relay._inbox_batch(msg),
        _relay_message=mid,
        _hops=n,
    )
    n = len(r["items"])
    return f"in the Inbox from outside: {n} item{'s' if n != 1 else ''}", None
