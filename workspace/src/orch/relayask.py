"""A request from another workspace (ORCH-6261): what the person chose on its card, the answer that leaves
only after their Send, Decline, and the one state the asking ticket shows. The card itself is made in relay.py
(_ask_request); the words of the other workspace are data, never instructions (R3.2)."""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import os
import re
import threading
from pathlib import Path

from orch import history, msgsummary, people, relay, relay_space, review, runs, startnote, tickets
from orch.errors import LockBusy, Refused

DO, ANSWER, DECLINE = relay.REQUEST_YES, relay.REQUEST_ANSWER, relay.REQUEST_NO
KIND = "relay:answer"  # the card with the helper's answer
SEND, SEND_EDITED = "Send", "Send this:\n"  # the second: the person changed the answer on the card
ANSWER_MAX = 1800  # an edited answer comes back as one answer text (2000 from a phone)
REASON_MAX = 200
NOT_TAKEN_ON = "Not taken on"
WHOLE_MAX = 19_000  # characters of their whole message on the card (the password check reads 20,000)
CUT = "The message is longer than fits here."
MOVED = "The ticket now names another workspace than the card you answered"
WHOLE_WIRE = 8000  # of it that goes to the phones with the question (one message is at most 64 KB)

# ------------------------------------------------------------------ what the card says


def by_rule(who: str) -> str:
    return f"Started by itself: requests from {who} start by themselves here (Settings > Relay)"


def request_notes(who: str) -> dict:
    """What each choice does, shown on its tile."""
    return {
        DO: f"A helper here does the work. {who} gets the result. New messages from them on this "
        "ticket go to the helper too.",
        ANSWER: "A helper writes an answer. You read it and press Send.",
        DECLINE: f'{who} is told "Not taken on". No helper starts.',
    }


def task_card(who: str, task: str, said: str, more: str) -> dict:
    """ORCH-6254: a task another workspace hands over asks the same way a request does (kind relay:allow)."""
    name = who[:1].upper() + who[1:]
    return {
        "who": who,
        "title": f"{name} asks this workspace to do something",
        "said": f"{task}: {said}" if said else task,
        "notes": {
            DO: f"A helper here does the work with this workspace's files and tools. {name} gets the result.",
            DECLINE: f"{name} is told no. No helper starts.",
        },
        **({"more": f"({more})"} if more else {}),
    }


def task_words(card: dict) -> str:
    """The same card as plain words: for an older phone app and the terminal."""
    notes = card["notes"]
    return (
        f'New request from {card["who"]}:\n\n"{card["said"]}"'
        + (f"\n\n{card['more']}" if card.get("more") else "")
        + f"\n\n{DO}: {notes[DO]} {DECLINE}: {notes[DECLINE]}"
    )


def first_and_whole(root: Path, text) -> dict:
    """ORCH-6262: {"first": the sender's first line, "whole": the whole message as they wrote it} for the
    card, or {} when one short line is all of it. Data for a screen (shown as plain text, never drawn), with
    passwords and saved keys as [hidden]; {} too when that cannot be checked."""
    from orch import phone_results

    raw = relay.clean_untrusted(str(text or ""), tickets.LONG_TEXT_MAX).strip()
    if "\n" not in raw and len(raw) <= 300:
        return {}
    whole = phone_results.hidden(root, raw)
    if whole is None or not whole.strip():
        return {}
    first = " ".join(next(x for x in whole.splitlines() if x.strip()).split())
    first = first if len(first) <= 300 else first[:299].rstrip() + "…"
    if len(whole) <= WHOLE_MAX:
        return {"first": first, "whole": whole}
    return {"first": first, "whole": whole[: WHOLE_MAX - 1].rstrip() + "…", "cut": CUT}


def wire_card(info: dict) -> dict:
    """The card as it goes to the phones: their whole message shortened to what one message can carry."""
    card = {k: info[k] for k in ("title", "said", "more", "notes", "first", "whole", "cut") if info.get(k)}
    if len(str(card.get("whole") or "")) > WHOLE_WIRE:
        card["whole"] = str(card["whole"])[: WHOLE_WIRE - 1].rstrip() + "…"
        card["cut"] = "More of it is on the ticket in the dashboard."
    return card


# ------------------------------------------------------------------ what the person chose


def request_question(t: dict) -> dict | None:
    return next((q for q in t.get("questions") or [] if q.get("kind") == "relay:request"), None)


def choice(root: Path, tid: str, q: dict | None) -> str:
    """ "waiting" (no person's answer that counts), "go", "answer" or "decline". Old cards answer with the old
    words: Work on it = go; No, just answer them and anything typed = answer (with Send)."""
    if q is None or q.get("answer") is None or not str(q.get("answered_by") or "").startswith("human:"):
        return "waiting"
    said = str(q["answer"])
    if q.get("kind") == relay_space.LOOP_KIND:  # ORCH-6254: anything but Go on starts nothing
        if said != relay_space.GO:
            return "stop"
        return "go" if relay._go_counts(root, tid, q) else "waiting"
    if said == DECLINE or said.startswith(DECLINE + ":"):
        return "decline" if _decides(root, tid, q) else "waiting"  # it starts no work here
    if not relay._go_counts(root, tid, q):
        return "waiting"
    return "go" if said in relay.REQUEST_GO else "answer"


def _decides(root: Path, tid: str, q: dict) -> bool:
    return people.answer_still_ok(
        root, tid, q["id"], str(q.get("answered_by")), "decide", via=q.get("via") or "cli"
    )


def words_with(q: dict) -> str:
    """What the person typed besides a tile: their guidance for the answer, or the reason of a Decline."""
    said = str(q.get("answer") or "")
    if said.startswith(DECLINE + ":"):
        return said[len(DECLINE) + 1 :].strip()
    return "" if said in (DO, ANSWER, DECLINE, relay.REQUEST_NO_OLD) else said.strip()


def guarded(root: Path, t: dict) -> bool:
    """A request the person did not say Do it to: nothing about it leaves by a helper. With sync, an answer
    that was not given on this computer counts as none."""
    t = history.acted_ticket(root, t)
    q = request_question(t)
    if q is None:  # with the sandbox on a card taken out of the file is still waited for
        return startnote.waits_for(root, t.get("id"), startnote.REQUEST)
    return choice(root, t["id"], q) != "go"


def _their_messages(t: dict) -> set[str]:
    r = (t.get("ext") or {}).get("relay") or {}
    return {m for m in [r.get("request_message"), *(r.get("messages") or [])] if isinstance(m, str)}


_WHO: contextvars.ContextVar[str | None] = contextvars.ContextVar("orch_relayask_who", default=None)


@contextlib.contextmanager
def asked_by(who: str):
    """The relay command runs for `who` (cli_clients._proven: a person is one at a terminal or with the page's
    one-time grant; a name in --by alone is no proof)."""
    token = _WHO.set(who)
    try:
        yield
    finally:
        _WHO.reset(token)


def _is_helper() -> bool:
    return (_WHO.get() or tickets.current_actor()).startswith("agent:")


def by_person() -> bool:
    """The relay command that runs now is a person's own, by the proof of `asked_by`."""
    return not _is_helper()


def refuse_helper_send(root: Path, ticket: str | None, reply_to: str | None) -> None:
    """orch itself refuses, not only an instruction to the helper: while a request waits for an OK, was
    declined or was picked as Answer only, a helper sends nothing for that ticket, nothing that answers one
    of its messages, and nothing at all from that ticket's own run. Only orch sends the answer, after the
    person's Send. A person's own send is not touched."""
    if not _is_helper():
        return
    named = []
    for ref in (ticket, os.environ.get("ORCH_TICKET")):
        if ref:
            with contextlib.suppress(Refused, OSError, ValueError, KeyError):
                named.append(tickets.load(root, ref))
    if reply_to:
        named += [t for t in tickets.list_all(root, ext="relay") if reply_to in _their_messages(t)]
    for t in named:
        if (t.get("ext") or {}).get("relay") and guarded(root, t):
            key = t.get("key") or t["id"]
            raise Refused(
                f"{key} is a request from another workspace that your person did not say {DO} to: nothing "
                f"goes out for it from a helper. Hand in the answer for their Send: orch relay draft {key} "
                '"<answer>"'
            )


# ------------------------------------------------------------------ Answer only: the draft and the Send


def _target(root: Path, t: dict) -> tuple[str, str]:
    """(their workspace, their newest message here): only a message that is in this computer's own inbox and
    came from the workspace the ticket names (a ticket file alone never picks where words go)."""
    r = (t.get("ext") or {}).get("relay") or {}
    frm = r.get("from")
    if not startnote.goes_to(root, t["id"], frm):
        raise Refused(MOVED)
    for mid in reversed([r.get("request_message"), *(r.get("messages") or [])]):
        if (
            isinstance(frm, str)
            and isinstance(mid, str)
            and relay._asked_here(root, {"from": frm, "message": mid})
        ):
            return frm, mid
    raise Refused("This ticket holds no message from another workspace to answer.")


def draft(root: Path, ref: str, text: str, by: str) -> dict:
    """`orch relay draft`: the helper's answer goes on one card; the person presses Send or Change."""
    t = history.acted_ticket(root, tickets.load(root, ref))
    q = request_question(t)
    if q is None or choice(root, t["id"], q) != "answer":
        raise Refused(
            f"orch relay draft is only for a request your person picked {ANSWER} on. "
            "Else write to them with orch relay send."
        )
    body = text.strip()
    if not body:
        raise Refused('Give the answer: orch relay draft <ticket> "<answer>".')
    if len(body) > ANSWER_MAX:
        raise Refused(f"The answer is at most {ANSWER_MAX} characters. Shorten it.")
    frm, mid = _target(root, t)
    if t["ext"]["relay"].get("answered_message") == mid:
        raise Refused("Your person's answer to this message is sent already. Nothing more to hand in.")
    relay.scan_outgoing(root, {"text": body})  # a secret is refused before the person is asked
    for old in t.get("questions") or []:
        if old.get("kind") == KIND and old.get("answer") is None and not old.get("taken_back"):
            raise Refused(
                "An answer waits for your person's Send already. For a better one take it back first: "
                f'orch ask {t.get("key") or t["id"]} "A better answer follows" --take-back {old["id"]}'
            )
    who = relay._shown_name(root, frm, "the other workspace")
    title = f"The answer for {who}. {who[:1].upper()}{who[1:]} sees it only after you press {SEND}."
    notes = {
        SEND: f"{who} gets exactly this answer.",
        DECLINE: f'{who} is told "{NOT_TAKEN_ON}" instead. The answer is not sent.',
    }
    card = {"who": who, "title": title, "notes": notes, "to": frm}  # to: only there it goes (_apply_one)
    _, asked = tickets.ask(
        root, t["id"], f"{title}\n\n{body}", [SEND, DECLINE], None, by, kind=KIND, request=card
    )
    return asked


def card_words(q: dict) -> tuple[str, str] | None:
    """(title, the words under it) of a request card or an answer card for a screen, else None (an old card,
    another kind: shown as any question)."""
    info = q.get("request")
    if q.get("kind") not in ("relay:request", "relay:allow", "relay:loop", KIND) or not isinstance(
        info, dict
    ):
        return None
    title = str(info.get("title") or "A request from another workspace")
    if q["kind"] == KIND:
        return title, draft_words(q)
    said, more = str(info.get("said") or ""), str(info.get("more") or "")
    if info.get("whole") and info.get("first"):  # ORCH-6262: the first line; the whole opens under it
        said, more = str(info["first"]), ""
    return title, "\n".join(x for x in (f'"{said}"' if said else "", more) if x)


def options(q: dict) -> list:
    """What a card offers now: "Always start theirs" of a card from before ORCH-6262 is not one of them."""
    opts = list(q.get("options") or [])
    return [o for o in opts if o != relay.REQUEST_ALWAYS] if q.get("kind") == "relay:request" else opts


def whole_message(q: dict) -> str:
    """Their whole message, opened under the card's first line; "" when that line is all."""
    info = q.get("request")
    if (
        q.get("kind") not in ("relay:request", "relay:allow")
        or not isinstance(info, dict)
        or not info.get("first")
    ):
        return ""
    return str(info.get("whole") or "")


def draft_words(q: dict) -> str:
    """The answer as the card showed it (the question's own text, so the digest covers it)."""
    return str(q.get("text") or "").partition("\n\n")[2]


def _send_id(tid: str, qid: str) -> str:
    return relay._result_id(tid, "answer", 0, qid)  # one id per card: a second try is dropped by the relay


def apply_sends(root: Path) -> list[str]:
    """Send every answer a person released, once: Send sends the draft, Send this: their changed words,
    Decline declines. Words typed instead are what they want changed: the helper writes a new draft."""
    notes: list[str] = []
    for t in tickets.list_all(root, ext="relay"):
        if not any(q.get("kind") == KIND and q.get("answer") is not None for q in t.get("questions") or []):
            continue
        t = history.acted_ticket(root, t)  # an answer nobody gave here, or a helper wrote, is no click
        done = ((t.get("ext") or {}).get("relay") or {}).get("answers_done") or []
        for q in t.get("questions") or []:
            if q.get("kind") != KIND or q["id"] in done or q.get("taken_back") or q.get("answer") is None:
                continue
            if startnote.was_used(root, t["id"], q):
                continue  # `done` is in the ticket's file, which a helper writes
            if not str(q.get("answered_by") or "").startswith("human:") or not _decides(root, t["id"], q):
                continue  # not a person's click: it stays here
            with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
                notes.append(_apply_one(root, t, q))
    return notes


def _apply_one(root: Path, t: dict, q: dict) -> str:
    tid, said = t["id"], str(q["answer"])
    key = t.get("key") or tid
    to = (q.get("request") or {}).get("to")
    if to != t["ext"]["relay"].get("from") and (to or startnote.counts(root)):
        # the ticket's file changed since the person was asked (no `to`: a card from an older orch)
        _handled(root, tid, q["id"])
        line = f"Nothing was sent: {MOVED[0].lower()}{MOVED[1:]}"
        _close(root, tid, None, line)
        return f"{key}: not sent"
    if said == SEND or said.startswith(SEND_EDITED.strip()):
        frm, mid = _target(root, t)
        body = draft_words(q) if said == SEND else said[len(SEND_EDITED.strip()) :].strip()
        who = relay._shown_name(root, frm, "the other workspace")
        try:
            with relay.own_send():
                relay.send_text(
                    root, frm, body, tid, reply_to=mid, mid=_send_id(tid, q["id"]), request_state="answered"
                )
        except LockBusy:
            raise  # nothing left yet: the next pass sends it
        except Refused as e:
            if getattr(e, "status", None) != 409:  # 409: the relay has it already, that is a send
                why = relay.clean_untrusted(str(e), 200)
                _handled(root, tid, q["id"])
                _close(root, tid, None, f"The answer was not sent to {who}: {why}")
                return f"{key}: not sent"
        _handled(root, tid, q["id"], mid)  # after the send: its fixed id makes a second try the same message
        _close(root, tid, "done", f"Answered: your answer went to {who}")
        return f"{key}: answer sent"
    if said == DECLINE:
        _handled(root, tid, q["id"])
        decline(root, t, "")
        return f"{key}: declined"
    _handled(root, tid, q["id"])
    text = (
        "Your person read your answer and wants it changed. Nothing was sent. Their words:\n"
        f'{said}\nWrite it again: orch relay draft {key} "<answer>"'
    )
    runs.pending_add(root, tid, str(q["answered_by"]), "message", text, "relay")
    return f"{key}: the answer is written again"


def _handled(root: Path, tid: str, qid: str, answered: str | None = None) -> None:
    def op(tk):
        r = tk.setdefault("ext", {}).setdefault("relay", {})
        if answered:  # their message this answer went to: a late second draft for it is refused
            r["answered_message"] = answered
        r["answers_done"] = [*(r.get("answers_done") or []), qid][-20:]

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM)
    startnote.answer_used(root, tid, qid)


def _close(
    root: Path, tid: str, status: str | None, line: str, reason: str | None = None, untold=False
) -> None:
    def op(tk):
        if untold:  # the page must not say they were told
            tk.setdefault("ext", {}).setdefault("relay", {})["declined_untold"] = True
        if reason:  # the page shows it in place of "Add a reason"
            tk.setdefault("ext", {}).setdefault("relay", {})["declined_reason"] = reason
        if status and tk["status"] not in tickets.CLOSED:
            tk["status"], tk["waiting_on"] = status, None
        tickets.add_history(tk, "agent:relay", line, "relay")

    with contextlib.suppress(Refused, OSError, ValueError):
        tickets.apply_op(root, tid, op, by=tickets.SYSTEM)


# ------------------------------------------------------------------ what the helper reads, what goes to them


def answer_only_input(root: Path, t: dict, mid: str, q: dict) -> str:
    """The line a helper gets for a request picked as Answer only (it stands after their message)."""
    key = t.get("key") or t["id"]
    text = (
        f"Your person picked {ANSWER} for the request {mid}: take on no work for it and change nothing. "
        "Write the answer, hand it in for their Send and stop (do not move the ticket to Review): "
        f'orch relay draft {key} "<answer>". Do not send it yourself; orch refuses that.'
    )
    if words := words_with(q):
        text += f"\nYour person added: {words}"
    return text + msgsummary.reply_hint()


def _of_workspace(root: Path, msg: dict) -> bool:
    """A request, or a task handed over, whose sender hears where it stands. Not a group's (it has its own
    lines) and not a command in the new format (commands.py says it)."""
    if msg.get("type") in ("delegate", "start"):
        return relay._from_workspace(root, msg) and not isinstance(msg.get("v2"), dict)
    return relay.is_peer_message(root, msg)


def _tell_state(root: Path, mid: str, tid: str, state: str, words: str) -> None:
    """Tell them once where their request stands (an older orch shows Delivered)."""
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        msg = relay.load_message(root, mid)
        if _of_workspace(root, msg):
            step = f"/{state}"
            relay._give_receipt(root, msg, tid, False, passed=False, words=words, step=step, state=state)


def _message_here(root: Path, mid: str) -> bool:
    try:
        return _of_workspace(root, relay.load_message(root, mid))
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return False


def mark_accepted(root: Path, mid: str, tid: str) -> None:
    """ORCH-6311: the person said yes, no helper has started yet. tell_working says the rest."""
    _tell_state(root, mid, tid, "accepted", "Delivered")


def request_state(root: Path, tid: str, rec: dict) -> str | None:
    """ "waiting", "accepted" (no helper has read it yet, ORCH-6311) or None (no request's ticket)."""
    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        if rec.get("hold"):
            return "waiting"
        if rec.get("not_started"):  # a closing word: noted, no helper will read it
            return None
        t = tickets.load(root, tid)
        r = (t.get("ext") or {}).get("relay") or {}
        if r.get("request_message") and (rec.get("new") or request_question(t)):
            return "accepted"
    return None


def _accepted(root: Path) -> list[dict]:
    return [r for r in relay.pickups(root, tasks=True) if r.get("accepted") and not r.get("hold")]


def tell_working_soon(root: Path) -> None:
    """tell_working beside a starting helper: its first words never wait for the relay."""
    if _accepted(root):
        threading.Thread(target=tell_working_quietly, args=(root,), name="orch-tell-working").start()


def tell_working_quietly(root: Path) -> None:
    with contextlib.suppress(Exception):  # the next pass tells it
        tell_working(root)


def _has_read(root: Path, tid: str, mid: str, run) -> bool:
    """A helper is on the ticket and has the message. A start marks what it is given as read before it is
    known to work, so a start that may still fail does not count (runs.not_there_yet)."""
    # The input first, in ONE read, then the record (ORCH-6641): this runs beside starts, and a run that
    # ends drops its record before it gives its input back
    items = runs._pending_read(root, tid)
    rec = runs.read(root, tid)
    if not rec or not runs.snapshot(root, rec=rec).held:
        return False
    if runs.not_there_yet(rec, items):
        return False
    pid = "p_" + mid[2:]
    # no such input there (the message was moved and got a new one): the run that took it counts
    return next((bool(i.get("delivered_at")) for i in items if i["id"] == pid), bool(run))


def tell_working(root: Path) -> None:
    """ORCH-6311: Working goes out once a helper here has read the request, not when the person says yes: the
    start can wait for the next pass, a place in the line or the end of a pause. Asked when a helper takes its
    input, when the automation names a run and on every pass; without such a request it is one file read."""
    waiting = _accepted(root)
    over: dict[str, str] = {}
    for r in waiting:
        mid, tid = r["id"], r["ticket"]
        try:
            t = tickets.load(root, tid)
        except (Refused, OSError, ValueError, KeyError):
            over[mid] = tid  # its ticket is gone
            continue
        closed = t.get("status") in tickets.CLOSED
        # ORCH-6417: a line on a task they handed over goes with the task: kept until that is finished
        on_task = bool(((t.get("ext") or {}).get("relay") or {}).get("message"))
        if on_task and r.get("run") and t.get("status") in ("review", "done"):
            _tell_state(root, mid, tid, "done", "Done")
            if f"{mid}/done" not in relay.receipts(root)["given"] and _message_here(root, mid):
                continue  # a file was busy: asked again on the next pass
        elif not closed and _has_read(root, tid, mid, r.get("run")):
            _tell_state(root, mid, tid, "working", "Working on it")
            if f"{mid}/working" not in relay.receipts(root)["given"] and _message_here(root, mid):
                continue  # a file was busy: asked again on the next pass
            if on_task:
                continue
        elif not closed:
            continue
        over[mid] = tid
    if not over:
        return

    def fn(data):
        for mid in over:
            if isinstance(data.get(mid), dict):
                data[mid].pop("accepted", None)
                if data[mid].get("shadow") and data[mid].get("run"):
                    del data[mid]  # a task that is settled needs no row (toread)

    with relay.locked(root):
        relay._pickups_edit(root, fn)


def decline(root: Path, t: dict, reason: str) -> str:
    """The fixed line "Not taken on", with the reason if one was given, and the ticket is closed. A plain text
    (an older orch shows it as their answer), marked so a newer one says Declined."""
    try:
        frm, mid = _target(root, t)
    except Refused as e:  # nobody to tell safely, the ticket still closes
        why = MOVED if str(e) == MOVED else "Their message is no longer on this computer"
        line = f"Declined. {why}, so they were not told"
        _close(root, t["id"], "dropped", line, untold=True)
        return line
    reason = " ".join(reason.split())[:REASON_MAX]
    body = NOT_TAKEN_ON + (f"\nReason: {reason}" if reason else "")
    who = relay._shown_name(root, frm, "the other workspace")
    line, untold = f"Declined: {who} was told {NOT_TAKEN_ON}", False
    try:
        with relay.own_send():
            relay.send_text(
                root,
                frm,
                body,
                t["id"],
                reply_to=mid,
                mid=_send_id(t["id"], "decline"),
                request_state="declined",
            )
    except (Refused, LockBusy) as e:
        if getattr(e, "status", None) != 409:
            line, untold = f"Declined. {who} could not be told: {relay.clean_untrusted(str(e), 200)}", True
    _close(root, t["id"], "dropped", line, untold=untold)
    return line


def send_reason(root: Path, ref: str, reason: str) -> str:
    """`orch relay reason`, the person's own line after Decline ("Add a reason" on the card)."""
    if _is_helper():
        raise Refused("Only your person adds a reason to a Decline.")
    t = history.acted_ticket(root, tickets.load(root, ref))
    q = request_question(t)
    declined = choice(root, t["id"], q) == "decline" or any(
        x.get("kind") == KIND and x.get("answer") == DECLINE and _decides(root, t["id"], x)
        for x in t.get("questions") or []
        if str(x.get("answered_by") or "").startswith("human:")
    )
    reason = " ".join(reason.split())[:REASON_MAX]
    if not declined:
        raise Refused("A reason goes with a declined request.")
    if not reason:
        raise Refused('Give the reason: orch relay reason <ticket> "<one line>".')
    frm, mid = _target(root, t)
    relay.send_text(
        root,
        frm,
        f"{NOT_TAKEN_ON}\nReason: {reason}",
        t["id"],
        reply_to=mid,
        mid=_send_id(t["id"], "reason-" + hashlib.sha256(reason.encode()).hexdigest()[:8]),
        request_state="declined",
    )
    line = f"Reason sent to {relay._shown_name(root, frm, 'the other workspace')}"
    _close(root, t["id"], None, line, reason)
    return "Reason sent."


# ------------------------------------------------------------------ the asking side: one state

# what may come from them; "failed" is ours
STATES = ("waiting", "accepted", "working", "answered", "done", "declined")
_RANK = {"waiting": 0, "accepted": 1, "working": 2, "answered": 3, "done": 3, "declined": 4, "failed": 0}
NOT_DELIVERED = "Could not be delivered"


def note_state(root: Path, m: dict) -> None:
    """Under relay.lock: a message that says where our request stands (body.request_state). Only for a message
    we sent to exactly that workspace; only the fixed words; never back from Answered or Done to Working."""
    body = m.get("body")
    state = body.get("request_state") if isinstance(body, dict) else None
    reply = m.get("reply_to")
    if not isinstance(reply, str) or not re.fullmatch(r"m_[a-z0-9]{16}", reply):
        return
    if state is None and isinstance(body, dict) and not body.get("update"):
        # their helper wrote back while it works, with no state: that is an answer to what we asked
        if (relay.receipts(root)["request"].get(reply) or {}).get("state") in (
            "waiting",
            "accepted",
            "working",
        ):
            state = "answered"
    if state not in STATES:
        return
    sent = relay._receipt_for(root, m)
    if sent is not None:
        put_state(root, sent, state)


def put_state(root: Path, sent: dict, state: str) -> None:
    """Under relay.lock: where the message `sent` (a line of the sent log) stands, kept with the receipts
    and on the ticket it was about (ext.relay.sent_states, one history line per change)."""
    mid, changed = sent["id"], []

    def keep(data):
        old = data["request"].get(mid)
        if isinstance(old, dict) and (
            old.get("state") == state or _RANK.get(old.get("state"), 0) > _RANK[state]
        ):
            return
        data["request"][mid] = {"state": state, "at": tickets.now(), "from": sent["to"]}
        changed.append(1)

    relay._receipts_edit(root, keep)
    tid = sent.get("ticket")
    if not changed or not isinstance(tid, str):
        return
    who = relay._shown_name(root, sent["to"], "the other workspace")
    label, tone = state_label({"state": state}, who)

    def op(t):
        r = t.setdefault("ext", {}).setdefault("relay", {})
        rows = [x for x in r.get("sent_states") or [] if isinstance(x, dict) and x.get("id") != mid]
        said = str(sent.get("preview") or "")[:120]
        r["sent_states"] = [*rows, {"id": mid, "to": who, "said": said, "state": label, "tone": tone}][-10:]
        tickets.add_history(t, relay.RECEIPT_BY, f"{who}: {label}", "relay")

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        tickets.apply_op(root, tid, op, by=tickets.SYSTEM)


def state_label(rec, name: str) -> tuple[str, str] | None:
    """(words, tone) of a request state we got, or None."""
    state = rec.get("state") if isinstance(rec, dict) else None
    return {
        "waiting": (f"Waiting for an OK in {name}", "warn"),
        "accepted": ("Accepted, not started yet", "good"),
        "working": (f"Working in {name}", "good"),
        "answered": ("Answered", "good"),
        "done": ("Done", "good"),
        "declined": ("Declined", "warn"),
        "failed": (NOT_DELIVERED, "warn"),
    }.get(state)


# ------------------------------------------------------------------ a person's answer takes effect


def _say_not_applied(root: Path, tid: str, q: dict) -> None:
    who = people.show(root, str(q.get("answered_by") or ""))
    line = (
        f"Not applied: {who} (or that phone) may not decide and start work here. Someone who may: press Start"
    )

    def op(tk):
        said = (str(h.get("text") or "") for h in history.lines(root, tk))
        if line in (x.removeprefix(history.SYNCED_UNVERIFIED) for x in said):
            return tickets.NO_WRITE
        tickets.add_history(tk, "agent:relay", line, "relay")

    with contextlib.suppress(Refused, OSError, ValueError):
        tickets.apply_op(root, tid, op, by=tickets.SYSTEM)


def apply_answers(root: Path) -> list[str]:
    """ORCH-2575 / ORCH-6261: settle every new request that waits for the person's OK, once. Do it: the
    helper is started by the next automation pass. Answer only: it is started to write the answer, which
    leaves after the person's Send. Decline (or the ticket closed): no helper. Only a person's answer counts
    (proven when sync is on); a helper, the Reviewer or a script never answers it for them. Also sends the
    answers a person released."""
    tell_working_quietly(root)  # before the early ways out below
    notes = apply_sends(root)
    held = [r for r in relay.pickups(root) if r.get("hold")]
    if not held:
        return notes
    decided: dict[str, tuple[str, str | None]] = {}
    cards: dict[str, tuple[dict, dict]] = {}
    old_always: set[str] = set()
    turned_down: dict[str, str] = {}  # a line on a task the person declined: its ticket
    for r in held:
        try:
            t = history.acted_ticket(root, tickets.load(root, r["ticket"]))
        except (Refused, ValueError, OSError):
            decided[r["id"]] = ("drop", "its ticket is gone")
            continue
        q = next((x for x in t.get("questions") or [] if x.get("id") == r["hold"]), None)
        if q is not None and q.get("kind") == relay_space.LOOP_KIND:
            q = review.applies_now(t, q)  # changed before it took effect: the newest answer
        if t.get("status") in ("done", "dropped"):
            decided[r["id"]] = ("drop", "the ticket was closed")
            if (
                q is not None
                and q.get("kind") == "relay:allow"
                and relay.allow_choice(q.get("answer")) == "no"
            ):
                turned_down[r["id"]] = t["id"]
        elif r["id"] in (((t.get("ext") or {}).get("relay") or {}).get("left") or []):
            decided[r["id"]] = ("drop", "the person moved it")  # ORCH-5582
        elif q is None or q.get("taken_back"):
            decided[r["id"]] = ("drop", "its question is gone")
        elif q.get("kind") == "relay:allow":  # ORCH-6417: a line on a task that waits goes on with the task
            if relay._waiting_task(root, t) is None:
                decided[r["id"]] = ("go", None)
                cards[r["id"]] = (t, q)
        elif q.get("answer") is None:
            continue
        elif not str(q.get("answered_by") or "").startswith("human:"):
            continue  # not a person's answer: it stays held
        else:
            what = choice(root, t["id"], q)
            if what == "waiting":
                _say_not_applied(root, t["id"], q)  # said once; it stays held
                continue
            if q["answer"] == relay.REQUEST_ALWAYS:  # a card from before ORCH-6262: this one only, and say so
                old_always.add(t["id"])
            decided[r["id"]] = (what, None)
            cards[r["id"]] = (t, q)
    if not decided:
        return notes

    not_passed: set[str] = set()
    for mid, (what, _) in decided.items():
        if what == "answer":  # before the hold goes: the helper never starts without this line
            t, q = cards[mid]
            text = answer_only_input(root, t, mid, q)
            pid = "p_" + relay._result_id(t["id"], "answer-only", 0, mid)[2:]  # two passes at once: one line
            try:
                runs.pending_add(root, t["id"], str(q["answered_by"]), "message", text, "relay", pid)
            except (Refused, OSError, ValueError) as e:  # a file busy, the disk full: held, tried again
                relay.log_send_failure(root, "handing a request to the helper that answers it", e)
                not_passed.add(mid)
    decided = {mid: d for mid, d in decided.items() if mid not in not_passed}

    def fn(data):
        for mid, (what, why) in decided.items():
            rec = data.get(mid)
            if not isinstance(rec, dict) or not rec.get("hold"):
                continue
            rec.pop("hold", None)
            if what in ("go", "answer") and cards[mid][1].get("kind") != relay_space.LOOP_KIND:
                rec["accepted"] = True  # until a helper read it (tell_working)
            if what == "drop":
                rec["not_started"] = why
            elif what == "decline":
                rec["not_started"] = "declined"
            elif what == "stop":  # ORCH-6254: the person ended the talk; nobody is told, the ticket stays
                rec["not_started"] = "your person stopped it here"
            said = {"go": "helper starts", "answer": "a helper writes the answer", "decline": "declined"}
            said["stop"] = "stopped"
            notes.append(f"{mid}: {said.get(what) or why}")

    with relay.locked(root):
        relay._pickups_edit(root, fn)
    for tid in old_always:
        line = "Only this request starts. To start every later one by itself: Settings > Relay"
        with contextlib.suppress(Refused, OSError, ValueError):
            tickets.apply_op(
                root,
                tid,
                lambda tk, line=line: tickets.add_history(tk, "agent:relay", line, "relay"),
                by=tickets.SYSTEM,
            )
    for mid, tid in turned_down.items():
        _tell_state(root, mid, tid, "declined", relay.DECLINED)
    declined: set[str] = set()
    for mid, (what, _) in decided.items():
        if what in ("go", "answer") and cards[mid][1].get("kind") != relay_space.LOOP_KIND:
            mark_accepted(root, mid, cards[mid][0]["id"])
        elif what == "decline" and cards[mid][0]["id"] not in declined:
            t, q = cards[mid]
            declined.add(t["id"])
            with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
                decline(root, t, words_with(q))
    return notes


# ------------------------------------------------------------------ the person's yes starts the helper


def _take_task(root: Path, t: dict, q: dict) -> str:
    """The task of a relay:allow card, once this computer has the person's yes for it: it gets its ticket and
    goes on the list of what a helper has to read, as the automation's look into the inbox does it."""
    from orch import toread
    from orch.text import outside_prompt

    mid, _ = relay._task_allow(root, t, q)
    if not mid:
        return t["id"]
    msg = relay.load_message(root, mid)
    if msg.get("type") not in ("delegate", "start") or not str(msg.get("from", "")).startswith("ws_"):
        return t["id"]
    if isinstance(msg.get("v2"), dict) or mid in relay.seen(root) or not relay._allowed_or_made(root, msg):
        return t["id"]
    text = str((msg.get("body") or {}).get("text") or "")
    note = outside_prompt(msg["type"], text) if text else ""
    return toread.take(root, "peer_task", mid, note)["ticket"] or t["id"]


def start_answered(root: Path, tid: str, q: dict, by: str) -> dict | None:
    """ORCH-6913: a person answered another workspace's request, task or held talk. The answer takes effect
    and the helper it lets go starts now, with or without the automation and also while the relay is away.
    Nothing here decides who may: the answer counts by the same checks as on the automation's pass
    (apply_answers, relay.apply_allow_answers), and only what those let go is on the list (toread.rows).
    What stays (a full line, a refused start) waits there as before; the automation is woken for it."""
    from orch import groupquestions, runs_live, startrule, toread

    if q.get("kind") == groupquestions.KIND:
        with contextlib.suppress(Refused, OSError):
            groupquestions.apply(root)
        return None
    try:
        for settle in (relay.apply_allow_answers, apply_answers):
            with contextlib.suppress(Refused, OSError):
                settle(root)
        if q.get("kind") == "relay:allow":
            with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
                tid = _take_task(root, tickets.load(root, tid), q)
                apply_answers(root)  # a line they wrote on the waiting task goes with it (ORCH-6417)
        row = next(iter(toread.rows(root, relay=True, only=tid)), None)
        if row is None or row["running"]:
            return None  # nothing was let go, or the helper at work reads it as its input
        t = tickets.load(root, tid)
        ids = [
            i["id"]
            for i in row["items"]
            if i["kind"] in ("peer_text", "peer_task")
            and startrule.ask(i["kind"], t, sender=True, switch=not i["off"])
        ]
        if not ids or runs_live._answer_held(root, tid):
            return None
        res = runs_live._start_for_answer(root, tid, by)
        if res:
            toread.mark(root, tid, ids, "taken", run=res.get("run"))
        return res
    finally:
        with contextlib.suppress(OSError):
            runs.wake_path(root).parent.mkdir(parents=True, exist_ok=True)
            runs.wake_path(root).touch()
