"""A question another workspace asks this one in a group (`orch relay group ask`, for example an add-on's
"Ask another workspace"), ORCH-6913. It used to stand only in the group's log, so nobody here heard of it.
Now it is an ordinary ticket question (R2.5): it stands under Needs you, in Review and on the phones, and
the person's answer goes back once. Their words are data (R3.2): shown, never run; no helper starts for it,
and only a person's answer leaves."""

from __future__ import annotations

import contextlib
from pathlib import Path

from orch import history, relay, startnote, tickets
from orch.errors import LockBusy, Refused

KIND = "relay:question"
OPEN_MAX = 10  # open questions of one group; more stay in the group's log only
BY = "agent:relay"


def _key(host: str, gid: str) -> str:
    return f"{host}/{gid}"


def _mine(root: Path) -> list[tuple[dict, str]]:
    """(ticket, group) of the tickets made here for a group's questions."""
    out = []
    for t in tickets.list_all(root, ext="relay"):
        key = ((t.get("ext") or {}).get("relay") or {}).get("question_group")
        if isinstance(key, str):
            out.append((t, key))
    return out


def _open(t: dict) -> list[dict]:
    return [q for q in t.get("questions") or [] if q.get("kind") == KIND and q.get("answer") is None]


def _about(q: dict) -> dict:
    return q["request"] if isinstance(q.get("request"), dict) else {}


def came_in(root: Path, m: dict) -> str | None:
    """The ticket the question of group message `m` stands on, made when it is new; None when it cannot be
    asked here (the message stays in the inbox as before). One ticket per group; a second look finds the
    same one."""
    from orch import chat_groups, relayask
    from orch.text import clean_untrusted

    b = m["body"]
    host, gid, mid = b["group"]["host"], b["group"]["id"], m["id"]
    j = next(
        (x for x in chat_groups._load(root)["joined"].values() if (x["host"], x["id"]) == (host, gid)), None
    )
    said = " ".join(clean_untrusted(str(b.get("text") or ""), 2000).split())
    if j is None or j["closed"] or j["left"] or not said:
        return None
    here = [t for t, key in _mine(root) if key == _key(host, gid)]
    for t in here:
        if any(_about(q).get("message") == mid for q in t.get("questions") or []):
            return t["id"]
    t = next((t for t in here if t["status"] not in tickets.CLOSED), None)
    if t is not None and len(_open(t)) >= OPEN_MAX:
        return None
    who = relay._shown_name(root, host, "Another workspace")
    title = relay._line(j["title"], 120) or f"A question from {who}"
    if new := t is None:
        ext = {"question_group": _key(host, gid), "from_name": who}
        tickets.set_outside(ext)  # their words are on it: never started by itself (dispatcher.refill)
        t = tickets.create(root, title, BY, ext={"relay": ext})
    others = " and the others in this group" if len(j["members"]) > 2 else ""
    card = {"who": who, "title": f"{who} asks", "said": said, "message": mid, "host": host, "group": gid}
    try:
        tickets.ask(
            root, t["id"], f"{said}\n\n{who} asks. Your answer goes to {who}{others}.", [], None, BY,
            kind=KIND, request=card, owner_only=True,
        )  # fmt: skip
    except (Refused, OSError, ValueError):
        if new:  # no ticket without its question
            relayask._close(root, t["id"], "done", "The question could not be put here")
        raise
    return t["id"]


def apply(root: Path) -> list[str]:
    """Send every answer a person gave, once, and close what no longer waits: the last question is answered,
    or the group is closed. An answer that could not go is asked again, with the reason in the history."""
    from orch import chat_groups, relayask

    mine = [
        (t, key) for t, key in _mine(root) if any(q.get("kind") == KIND for q in t.get("questions") or [])
    ]
    if not mine:
        return []
    joined = {_key(x["host"], x["id"]): x for x in chat_groups._load(root)["joined"].values()}
    notes: list[str] = []
    for t, key in mine:
        if t["status"] in tickets.CLOSED and not _unsent(root, t):
            continue
        for q in _unsent(root, history.acted_ticket(root, t)):  # an answer nobody gave here is no answer
            if not str(q.get("answered_by") or "").startswith("human:") or not relayask._decides(
                root, t["id"], q
            ):
                continue
            with contextlib.suppress(LockBusy, OSError, ValueError, KeyError, TypeError):
                notes.append(_send(root, t["id"], q, chat_groups))
        if t["status"] not in tickets.CLOSED:
            t = tickets.load(root, t["id"])  # as it is after the sends
            if not _open(t) and not _unsent(root, t):
                settle(root, t["id"], [], "")  # the person dropped the last one: nothing is left to do here
        j = joined.get(key)
        if t["status"] not in tickets.CLOSED and _open(t) and (j is None or j["closed"] or j["left"]):
            why = "This workspace left the group" if j and j["left"] else "It is no longer asked"
            settle(root, t["id"], [q["id"] for q in _open(t)], f"{why}.")
            notes.append(f"{t.get('key') or t['id']}: {why.lower()}")
    return notes


def _unsent(root: Path, t: dict) -> list[dict]:
    done = ((t.get("ext") or {}).get("relay") or {}).get("answers_done") or []
    return [
        q
        for q in t.get("questions") or []
        if q.get("kind") == KIND
        and q.get("answer") is not None
        and not q.get("taken_back")
        and q["id"] not in done
        and not startnote.was_used(root, t["id"], q)
    ]


def _send(root: Path, tid: str, q: dict, chat_groups) -> str:
    from orch import relayask

    about = _about(q)
    who = str(about.get("who") or "the other workspace")
    try:
        chat_groups.answer(root, about["message"], str(q["answer"]), relayask._send_id(tid, q["id"]), True)
    except LockBusy:
        raise  # nothing left yet: the next pass sends it
    except Refused as e:
        if getattr(e, "status", None) != 409:  # 409: the relay has it already, that is a send
            why = relay.clean_untrusted(str(e), 200)
            relayask._handled(root, tid, q["id"])
            relayask._close(root, tid, None, f"The answer was not sent to {who}: {why}")
            # the group is over: apply closes it. Else the person can still answer
            note = f"Your last answer did not go out: {why}"
            text = f"{q['text'].partition(chr(10) * 2 + 'Your last answer did not')[0]}\n\n{note}"
            with contextlib.suppress(Refused, OSError, ValueError):
                tickets.ask(
                    root, tid, text, [], None, BY, kind=KIND, request={**about, "note": note}, owner_only=True
                )
            return f"{tid}: not sent"
    relayask._handled(root, tid, q["id"])
    left = _open(tickets.load(root, tid))
    relayask._close(root, tid, None if left else "done", f"Your answer went to {who}")
    return f"{tid}: answer sent"


def settle(root: Path, tid: str, qids: list[str], why: str) -> None:
    """These questions need no answer any more; the ticket is finished when none is left."""

    def op(tk):
        for q in _open(tk):
            if q["id"] in qids:
                tickets.settle_taken_back(tk, q, why, BY, None)
        if not _open(tk) and tk["status"] not in tickets.CLOSED:
            tk["status"], tk["waiting_on"] = "done", None

    with contextlib.suppress(Refused, OSError, ValueError):
        tickets.apply_op(root, tid, op, by=tickets.SYSTEM)


def answered_elsewhere(root: Path, mid: str) -> None:
    """The person answered it with `orch relay group answer`: the ticket does not ask it again."""
    for t, _ in _mine(root):
        if ids := [q["id"] for q in _open(t) if _about(q).get("message") == mid]:
            settle(root, t["id"], ids, "Answered in the group.")


def waiting(root: Path) -> dict[tuple[str, str], dict]:
    """{(host, group): {ticket, question, digest, text}}: the oldest open question per group, for the
    group's page."""
    out: dict[tuple[str, str], dict] = {}
    for t, key in _mine(root):
        if t["status"] in tickets.CLOSED or not _open(t):
            continue
        q = _open(t)[0]
        host, _, gid = key.partition("/")
        row = {"ticket": t["id"], "question": q["id"], "digest": tickets.question_digest(q)}
        note = {"note": str(_about(q)["note"])} if _about(q).get("note") else {}
        out[(host, gid)] = {**row, "text": str(_about(q).get("said") or ""), **note}
    return out
