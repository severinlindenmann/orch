"""ORCH-6223: what another workspace sent, on its way to a space: how often it was passed on by itself
and the Inbox as the place where a rule or a person takes it from. A part of relay.py, in its own file."""

from __future__ import annotations

import contextlib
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
    A message their person wrote starts the count again."""
    from orch import relay_view

    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    if relay_view.wrote(body) == "person":
        return 0
    n, rt = hops(body), msg.get("reply_to")
    if isinstance(rt, str) and rt:
        mine = next((e for e in reversed(relay_view._sent(root)) if e.get("id") == rt), None)
        if mine is not None and mine.get("to") == msg.get("from"):
            n = max(n, hops(mine) + 1)
    return n


def too_often(n: int) -> bool:
    """Passed on by itself more than twice: it waits for a person."""
    from orch import inbox_space

    return n > inbox_space.HOPS_MAX


def looped(root: Path, msg: dict) -> bool:
    return too_often(passed(root, msg))


def next_hops(root: Path, to: str, ticket: str | None, reply_to: str | None) -> int:
    """body.hops of a message a helper sends the workspace `to`: one more than what it answers (the newest one
    this ticket got from them, else the one `reply_to` names). 0: it answers nothing from them, or a person
    did something on the ticket since (then this is their talk, not one that runs by itself). Refused while
    the talk waits for the person, or was stopped by them."""
    from orch import relay, tickets

    chain, tid = None, None
    if ticket:
        with contextlib.suppress(Refused, OSError, ValueError, KeyError):
            tid = tickets.resolve(root, ticket)
            chain = _chains((tickets.load(root, tid).get("ext") or {}).get("relay") or {}).get(to)
    n, at = 0, ""
    if chain and (_recent(chain.get("at")) or too_often(hops({"hops": chain.get("n")}))):  # a stop never ages
        n, at = hops({"hops": chain.get("n")}), str(chain.get("at"))
    elif reply_to:
        with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
            msg = relay.load_message(root, reply_to)
            if msg.get("from") == to:
                seen = next((r for r in relay.pickups(root) if r.get("id") == reply_to), {})
                n, at = passed(root, msg), str(seen.get("at") or msg.get("created_at") or "")
                tid = tid or seen.get("ticket")  # in Chat too: what a person wrote there since counts
    if not at or (tid and _person_since(root, tid, at)):
        return 0
    if too_often(n):  # a helper that already runs would else go on with them past the card
        raise Refused(
            "Not sent: this talk with the other workspace went on by itself more than twice, so it waits for "
            f"your person ({GO} on the ticket, or a message from them there). Go on with work that needs no "
            "answer from them."
        )
    return min(n + 1, 99)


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
    from orch import history, runs, tickets

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        if runs.person_wrote_since(root, tid, at):
            return True
        return any(
            str(q.get("answered_by") or "").startswith("human:")
            and str(q.get("answered_at") or "") >= at
            and not (q.get("kind") == LOOP_KIND and q.get("answer") != GO)  # Stop here is no word to go on
            for q in history.shown_ticket(root, tickets.load(root, tid)).get("questions") or []
        )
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
