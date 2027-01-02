"""Questions to the phones and the answers that come back (ORCH-4927, moved out of relay.py).

Callers keep saying relay.<name>: relay.py imports every name of this module. What another file of the relay
client owns, and what tests replace on relay, is asked here as `relay.<name>`. `relay` is imported at the
bottom: relay.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import hashlib
import re
import time
from pathlib import Path

from orch import history, net, people, personid, review, runs, tickets
from orch.errors import LockBusy, Refused
from orch.text import at_word, clean_untrusted

PERMISSION_OPTIONS = ("Once", "Always", "No")


def question_extras(q: dict, previews: list[str] | None, scope: str | None) -> dict:
    """body.previews ({option: attachment id}) and body.scope for a question to the phones. Refused
    when an option is not one of the question's, an id is not an artifact id, or --scope is not a
    permission question (options Once, Always, No)."""
    out: dict = {}
    if previews:
        pv = {}
        for item in previews:
            opt, eq, aid = item.rpartition("=")
            opt = opt.strip()
            if not eq or opt not in q["options"]:
                opts = ", ".join(q["options"])
                raise Refused(f'--preview is "<option>=<attachment id>"; the options are: {opts}.')
            if not re.fullmatch(r"a_[0-9a-f]{12}", aid.strip()):
                raise Refused("An attachment id looks like a_ and 12 letters or digits.")
            pv[opt] = aid.strip()
        out["previews"] = pv
    if scope is not None:
        scope = " ".join(clean_untrusted(scope, 120).split())
        if not scope:
            raise Refused("--scope is empty.")
        if not all(o in q["options"] for o in PERMISSION_OPTIONS):
            raise Refused("--scope goes with a permission question: options Once, Always and No.")
        out["scope"] = scope[:120]
    return out


def _question_task(root: Path, ticket: dict, q: dict) -> dict:
    """body.task and body.about (relay-api.md 'Questions'): the task a question is about, so the phone groups
    its Review cards by ticket, then task. Only for a question on a task with text; else nothing (RULE A)."""
    cid = q.get("check")
    items = ticket.get("checklist") or []
    item = next((c for c in items if isinstance(c, dict) and c.get("id") == cid), None)
    if not isinstance(cid, str) or not re.fullmatch(r"c[0-9]{1,4}", cid) or item is None:
        return {}
    many = [c.get("text") or "" for c in items if isinstance(c, dict) and c.get("id") in tickets.checks_of(q)]
    about = relay._phone_line(root, "; ".join(many))  # one card for several steps names them all (ORCH-4722)
    return {"task": cid, "about": about} if about else {}


SPACE_NAME_MAX = 80  # message.schema.json question.space.name maxLength: a longer name would be refused (422)


def _question_space(root: Path, ticket: dict) -> dict:
    """body.space (relay-api.md 'Questions', ORCH-4413): the Space the question's ticket is in, so the phone
    shows the questions of one Space as one row and the push starts with the Space's name. The name is hidden
    and cut like the title; a ticket in no Space, or a Space that cannot be read or shown, sends nothing."""
    from orch import spaces

    sid = ticket.get("space")
    if not isinstance(sid, str) or not spaces.ID_RE.match(sid):
        return {}
    try:
        name = spaces.load(root, sid).get("name")
    except (Refused, OSError, ValueError):
        return {}
    line = relay._phone_line(root, name, SPACE_NAME_MAX) if isinstance(name, str) else None
    return {"space": {"id": sid, "name": line}} if line else {}


def _question_request_card(q: dict) -> dict:
    """body.request_card (relay-api.md 'Questions', ORCH-6261): a request from another workspace, or the
    answer to one, with what each choice does. Any other question sends nothing."""
    info = q.get("request")
    if q.get("kind") not in ("relay:request", "relay:answer", "relay:allow", "relay:loop") or not isinstance(
        info, dict
    ):
        return {}
    from orch import relayask

    card = relayask.wire_card(info)
    return {"request_card": card} if card.get("title") and card.get("notes") else {}


def _question_decision(root: Path, q: dict) -> dict:
    """body.decision_first, body.if_wait and body.facts (relay-api.md 'Questions', ORCH-2187).
    With [workflow] decision_first on, the phone draws the card as the dashboard does: "You decide" first,
    then "If you wait" and the "What matters" lines the helper gave (orch ask --if-wait --fact). Each line is
    hidden and cut like the title; one that cannot be shown safely is left out. Off: nothing (RULE A)."""
    from orch import config

    if not config.decision_first_on(root):
        return {}
    out: dict = {"decision_first": True}
    wait = q.get("if_wait")
    if isinstance(wait, str) and (line := relay._phone_line(root, wait, tickets.BECAUSE_MAX)):
        out["if_wait"] = line
    raw = q.get("facts") if isinstance(q.get("facts"), list) else []
    facts = [
        line
        for f in raw[: tickets.FACTS_MAX]
        if isinstance(f, str) and (line := relay._phone_line(root, f, tickets.BECAUSE_MAX))
    ]
    if facts:
        out["facts"] = facts
    return out


def _question_because(root: Path, q: dict) -> dict:
    """body.because (relay-api.md 'Questions', ORCH-6361): why the helper suggests the recommended option.
    Hidden and cut like the title; without a recommended option, or when unsafe to show, nothing."""
    why = q.get("because")
    if q.get("recommended") is None or not isinstance(why, str):
        return {}
    line = relay._phone_line(root, why, tickets.BECAUSE_MAX)
    return {"because": line} if line else {}


def send_question(
    root: Path,
    ticket: dict,
    q: dict,
    previews: list[str] | None = None,
    scope: str | None = None,
    *,
    card: dict | None = None,
    card_files: list[dict] | None = None,
    digest: str | None = None,
    phone_missing: int | None = None,
) -> dict:
    """card / card_files / digest: a Review stack card (phone_view.sync_cards; relay-api.md 'Review cards on
    the phone'). Each goes into the body only when given, so any other question is byte-identical (RULE A).
    phone_missing: how many of the card's pictures did not go with it (kept on the question, never sent)."""
    body = {
        "question_id": q["id"],
        "title": relay._update_title(root, ticket["id"]) or "Ticket",
        "text": q["text"],
        "options": q["options"],
        "recommended": q["recommended"],
        **question_extras(q, previews, scope),
    }
    for key, val in (("digest", digest), ("card", card), ("card_files", card_files)):
        if val is not None:
            body[key] = val
    body.update(_question_task(root, ticket, q))
    body.update(_question_because(root, q))
    body.update(_question_decision(root, q))
    body.update(_question_space(root, ticket))
    body.update(_question_request_card(q))
    to, wire = relay._question_wire(root, body)
    msg = relay._message(root, to, "question", wire, ticket["id"])
    rec = {
        "ticket": ticket["id"],
        "question_id": q["id"],
        "to": "phones",
        "question_digest": tickets.question_digest(q),  # the question as the phones were shown it
    }
    if msg.get("sent"):  # a chat text written before this never answers it (_chat_answers); a queued one
        rec["sent_at"] = tickets.now()  # gets its time when the relay takes it (_record_posted)
    if wire["options"] != q["options"]:
        rec["options"] = wire["options"]  # as the phone shows them: its pick is read back (_real_option)
    if sha := _SIGNED_QUESTIONS.pop(str(msg.get("id")), None):
        rec["question_sha256"] = sha  # a signed answer must name exactly these signed bytes
    _asked_edit(root, lambda asked: asked.__setitem__(msg["id"], rec))
    # a page says "Sent to your phone 12:31"; never blocks the send
    with contextlib.suppress(Refused, OSError):
        tickets.mark_question_sent(root, ticket["id"], q["id"], missing=phone_missing)
    # the ticket chat gets the snapshot too (a question carries none): quietly, never pushed
    with contextlib.suppress(Refused):
        relay.send_text(root, "phones", "Waiting for your answer", ticket["id"], "note", view=True)
    return msg


REVIEW_TEXT = "Is this done?"
REVIEW_OPTIONS = ["accept", "changes"]


def send_review_question(root: Path, ticket: dict, n: int, mid: str) -> dict:
    """fb8: the review question of round n to the phones (contracts/relay-api.md 'Review question'), as the
    message `mid` the round is bound to. The asked record is written BEFORE the send. A normal question with
    body.review true; the relay does not push it (the Ready-for-review text did). The title is cut, scrubbed
    and value-hidden like every ticket title for a phone (no value hider: "Ticket", fail closed)."""
    from orch import phone_results, phone_view

    qid = f"review-{n}"
    body = {
        "question_id": qid,
        "title": relay._update_title(root, ticket["id"]) or "Ticket",
        "text": REVIEW_TEXT,
        "options": REVIEW_OPTIONS,
        "recommended": None,
        "review": True,
    }
    rec = {"ticket": ticket["id"], "question_id": qid, "to": "phones", "review": True, "round": n}
    try:  # what the person is shown of the Test results card; the phone echoes it in a verdict
        body["digest"] = rec["digest"] = review.check_digest(ticket, root)
        with contextlib.suppress(Refused):  # the Check card; one that fails the wire check goes without it
            wire = review.wire_card(review.check_card(ticket, root), {})
            h = phone_results.value_hider(root)
            if h is not None and phone_view.wire_card_clean(wire, h):
                body["card"] = wire
    except (KeyError, TypeError, ValueError):
        pass  # no digest: the question goes out as before and a verdict on it is refused (fail closed)
    _asked_edit(root, lambda asked: asked.__setitem__(mid, rec))
    try:
        return relay._message(root, "phones", "question", body, ticket["id"], mid=mid)
    except Refused:
        _asked_edit(root, lambda asked: asked.pop(mid, None))
        raise


def _review_asked(root: Path, msg: dict) -> dict | None:
    asked = net.read_json(_asked_path(root), {}).get(str(msg.get("reply_to")))
    return asked if isinstance(asked, dict) and asked.get("review") is True else None


def _paired_phone(root: Path, frm: str) -> dict | None:
    """The record of a phone paired with THIS workspace (the local directory), else None."""
    for p in relay._read_dir(root).get("phones", []):
        if isinstance(p, dict) and p.get("id") == frm:
            return p
    return None


def _proposal_asked(root: Path, msg: dict) -> dict | None:
    asked = net.read_json(_asked_path(root), {}).get(str(msg.get("reply_to")))
    return asked if isinstance(asked, dict) and asked.get("proposal") is True else None


def _person_asked(root: Path, msg: dict) -> bool:
    """A question only a person decides (review, ticket proposal): never applied from an agent session."""
    body = msg.get("body")
    return (
        _review_asked(root, msg) is not None
        or _proposal_asked(root, msg) is not None
        or (isinstance(body, dict) and "verdict" in body)  # a card verdict is a person's swipe too
    )


def _asked_edit(root: Path, fn):
    """One read-modify-write of questions-sent.json under its own small lock (never held while anything else
    is called, so it nests safely inside relay.lock): fn(asked) edits the dict, returns its result."""
    with relay.locked(root, name="asked.lock"):
        asked = net.read_json(_asked_path(root), {})
        out = fn(asked)
        net.write_json(_asked_path(root), asked, True)
        return out


def _set_asked(root: Path, mid: str, **fields) -> dict:
    def edit(asked):
        rec = asked.get(mid)
        if isinstance(rec, dict):
            rec.update(fields)
        return rec if isinstance(rec, dict) else {}

    return _asked_edit(root, edit)


def ack_proposal(root: Path, mid: str, made: dict) -> None:
    """Closes the phone's proposal card when the DASHBOARD made the ticket first: the ordinary ack ("Got it:
    <title>", with the new ticket and its key), once, to where the question went. When a phone's own answer
    made it, no ack is sent: the proposal result closes the card ("Ticket made").
    Only for a proposal asked on the phones."""

    def claim(asked):
        rec = asked.get(mid)
        if not (isinstance(rec, dict) and rec.get("proposal") is True) or rec.get("acked"):
            return None
        rec["acked"] = True  # marked first: a lost ack is better than two
        return None if rec.get("phone") else str(rec.get("to") or "phones")

    if (target := _asked_edit(root, claim)) is None:
        return
    try:
        relay.send_text(root, target, f"Got it: {made['title']}"[:300], made["ticket"], "ack", mid)
    except BaseException:
        relay._set_asked(root, mid, acked=False)
        raise


def _proposal_result_text(result: dict) -> str:
    if result["result"] == "refused":
        return "Couldn't make the ticket"
    if result.get("key"):
        return f"Ticket made: {result['key']}"
    return "Already decided"


def _refusal_reason(exc: Exception) -> str:
    if getattr(exc, "needs_person", False) or str(exc).startswith("Only a person"):
        return "needs_person"
    return "unavailable"


def _send_proposal_result(root: Path, mid: str, result: dict, created_at: str) -> None:
    try:
        sent = relay._message(
            root,
            result["to"],
            "text",
            {"text": _proposal_result_text(result["body"]), "proposal_result": result["body"]},
            None,
            reply_to=mid,
            mid=result["id"],
            created_at=created_at,
        )
        if not sent.get("sent"):
            relay.log_send_failure(root, f"proposal result {result['id']} failed", "not sent")
    except (Refused, OSError) as exc:
        relay.log_send_failure(root, f"proposal result {result['id']} failed", exc)


def _apply_proposal_answer(root: Path, msg: dict, asked: dict) -> tuple[str, str | None]:
    """An answer to a ticket proposal. It acts only when ALL hold: it comes from a phone paired with this
    workspace (the relay-authenticated `from`, not group-routed), it answers THIS proposal's
    question (reply_to),
    the question is still open (first answer wins) and the proposal is not already a ticket. "make" = the
    dashboard's Make ticket (chat.make_ticket, idempotent per proposal); "not_now" = a history line. Anything
    else is a history line only. The actor is human:<stored phone name>, never taken from the body,
    never an agent."""
    from orch import chat

    frm = str(msg.get("from", ""))
    phone = relay._paired_phone(root, frm) if frm.startswith("ph_") else None
    if phone is None or msg_group(msg):
        return "ignored: only a phone paired with this workspace answers a ticket proposal", None
    ans = clean_untrusted(str(msg.get("body", {}).get("answer")), 2000).strip().casefold()
    if ans not in relay.PROPOSAL_OPTIONS:
        return "ignored: not an answer to a ticket proposal", None
    name = _phone_name(phone)
    by, via = people.phone_actor(frm) or f"human:{name or frm}", "phone"
    mid = str(msg.get("reply_to"))
    title = str(asked.get("title") or "a proposal")

    def line(text: str) -> None:
        with contextlib.suppress(Refused, OSError):
            tickets.note_history(root, tickets.ensure_general(root, by), by, text, via)

    rec = _asked_edit(root, lambda records: records.get(mid) or {})
    answer_id = str(msg["id"])
    recorded = rec.get("results", {}).get(answer_id)
    if ans == "make" and recorded and recorded["phone"] == frm:
        _send_proposal_result(root, mid, recorded["result"], recorded["created_at"])
        return "ticket proposal: result resent", None

    pend = rec.get("pending") if isinstance(rec.get("pending"), dict) else None
    mine = pend if pend and pend.get("answer") == answer_id else None

    def result(body: dict, to: str, **outcome) -> None:
        # a result reserved before making keeps its id and time: a crash between make and record resends it
        saved = {"id": (mine or {}).get("id") or relay.new_id(), "to": to, "body": body}
        created_at = (mine or {}).get("created_at") or tickets.now()
        results = dict(rec.get("results", {}))
        results[answer_id] = {"phone": frm, "result": saved, "created_at": created_at}
        relay._set_asked(root, mid, results=results, pending=None, **outcome)
        _send_proposal_result(root, mid, saved, created_at)

    state = chat.proposal_state(root, mid)
    if mine and ans == "make" and state == "made" and not rec.get("done"):
        # a crash after making and before the result was recorded: this answer made it, so it is `made`
        made = chat.make_ticket(root, mid, None, by)  # idempotent: the same ticket
        result({"result": "made", "key": made["key"]}, "phones", done="make")
        return f"made {made['key']} from a ticket proposal (via {via})", made["ticket"]
    if rec.get("done") or state in ("made", "gone"):
        line(
            f'A second answer to the ticket proposal "{title}" was ignored'
            if rec.get("done")
            else f'A phone answer to the ticket proposal "{title}" came too late and was ignored'
        )
        if ans == "make":
            # Every phone already received the made broadcast. Only its original delivery is retried.
            if any(r["result"]["body"]["result"] == "made" for r in rec.get("results", {}).values()):
                return "ignored: the ticket proposal was already decided", None
            body = {"result": "decided"}
            if state == "made":
                # The idempotent return reads the ticket's display key; suppress any new ordinary ack.
                relay._set_asked(root, mid, phone=frm)
                with contextlib.suppress(Refused, OSError):
                    body["key"] = chat.make_ticket(root, mid, None, by)["key"]
            result(body, frm, done=rec.get("done") or state)
        else:
            relay._set_asked(root, mid, done=rec.get("done") or state)
        return "ignored: the ticket proposal was already decided", None
    if ans == "not_now":
        if state == "open":
            relay._set_asked(root, mid, done="not_now")
            line(f'Not now, from the phone: the ticket proposal "{title}"')
            return relay.PROPOSAL_NOT_NOW, None
        line(f'A phone answer to the ticket proposal "{title}" came too late and was ignored')
        return "ignored: the ticket proposal was already decided", None
    reserve = {"answer": answer_id, "id": relay.new_id(), "created_at": tickets.now()}
    relay._set_asked(root, mid, phone=frm, pending=reserve)
    mine = reserve
    try:
        made = chat.make_ticket(root, mid, None, by)
    except LockBusy:
        raise
    except Refused as e:
        result({"result": "refused", "reason": _refusal_reason(e)}, frm, done="refused")
        line("A ticket proposal answer from the phone was not used: " + str(e)[:120])
        return f"not applied: {e}", None
    result({"result": "made", "key": made["key"]}, "phones", done="make")
    return f"made {made['key']} from a ticket proposal (via {via})", made["ticket"]


# ---- verdicts on cards (relay-api.md 'Review cards on the phone') ------------------------------------

REVIEW_RESULT_TEXT = {
    "applied": "Got it",
    "changed": "This changed. Look at it again",
    "decided": "Already decided",
}


def _review_result_text(body: dict) -> str:
    if body["result"] == "refused":
        return "Couldn't use your answer"
    return REVIEW_RESULT_TEXT[body["result"]]


def _one_line(text, limit: int = 400) -> str | None:
    line = " ".join(clean_untrusted(str(text), limit).split())
    return line or None


def _send_review_result(root: Path, qmid: str, ticket: str, saved: dict) -> None:
    try:
        sent = relay._message(
            root,
            saved["to"],
            "text",
            {"text": _review_result_text(saved["body"]), "review_result": saved["body"]},
            ticket,
            reply_to=qmid,
            mid=saved["id"],
            created_at=saved["created_at"],
        )
        if not sent.get("sent"):
            relay.log_send_failure(root, f"review result {saved['id']} failed", "not sent")
    except (Refused, OSError) as exc:
        relay.log_send_failure(root, f"review result {saved['id']} failed", exc)


TAKEN_BACK_REASON_MAX = 200  # relay-api.md "Question taken back"


def _taken_back_asked(root: Path, tid: str, qid: str) -> list[str]:
    """Message ids of every send of the question to the phones (a re-send has a second id)."""
    return [
        mid
        for mid, rec in net.read_json(_asked_path(root), {}).items()
        if isinstance(rec, dict)
        and rec.get("ticket") == tid
        and rec.get("question_id") == qid
        and rec.get("to") == "phones"
    ]


def send_taken_back(root: Path, tid: str, q: dict, skip: str | None = None) -> str | None:
    """Tell the phones one of our questions was taken back (relay-api.md "Question taken back"): ONE text to
    `phones`, only when the question was sent there, only while the relay add-on is on. The message id and
    time are fixed in the asked record first, so a retry (the outbox, or a new try after a crash) sends the
    same bytes. The relay refusing it (answered first, not ours, already taken back) is only logged. Called
    by the take-back command alone, when it changed something; never from anything that arrives over the
    relay. `skip`: the send a phone discarded (the relay holds that answer already). Returns the message id,
    or None when nothing is sent."""
    from orch import addons  # addons imports relay

    if "relay" not in addons.active(root) or not isinstance(q.get("taken_back"), dict):
        return None
    reason = _one_line(q["taken_back"].get("reason"), TAKEN_BACK_REASON_MAX)
    sent = [
        _send_closed(root, mid, tid, reason) for mid in _taken_back_asked(root, tid, q["id"]) if mid != skip
    ]
    return next((m for m in sent if m), None)


REASON_ANSWERED = "Answered in the workspace"  # owner 29 Nov (ORCH-2536), message-standard.md §6.2
REASON_REVIEW = "Review finished in orch"
REASON_DROPPED = "Ticket dropped"
REASON_DONE = "Ticket done"
REASON_GONE = "Ticket removed"
CLOSE_MAX = 20  # closing texts per pull: a workspace with many stale cards clears them over a few pulls
CLOSE_RETRY = 6 * 3600  # seconds before a close an older relay refused (403) is tried again
_NOT_ON_RELAY = ("phone", "subscriber", "relay")  # answers that came over the relay: it knows them already


def _close_reason(rec: dict, qmid: str, t: dict | None, reviews: dict) -> str | None:
    """Why the phone card of this asked question closes now, else None (still open, or the relay knows)."""
    if t is None:
        return REASON_GONE
    if rec.get("review"):
        cur = reviews.get(t["id"]) if isinstance(reviews, dict) else None
        live = isinstance(cur, dict) and cur.get("open") and cur.get("msg") == qmid
        return None if live and t.get("status") == "review" else REASON_REVIEW
    q = next((x for x in t.get("questions", []) if x.get("id") == rec.get("question_id")), None)
    if not isinstance(q, dict):
        return None
    if isinstance(
        q.get("taken_back"), dict
    ):  # taken back before the phones were told (or that send was lost)
        if rec.get("phone_discarded"):  # this send was discarded on a phone (ORCH-3336): the relay holds it
            return None
        return _one_line(q["taken_back"].get("reason"), TAKEN_BACK_REASON_MAX)
    if q.get("answer") is not None:
        if rec.get("chat_answer"):  # typed in the ticket's chat (ORCH-5780): the relay saw a text, no answer
            return REASON_ANSWERED
        return None if q.get("via") in _NOT_ON_RELAY else REASON_ANSWERED
    if t.get("status") == "dropped":
        return REASON_DROPPED
    if t.get("status") == "done":
        return REASON_DONE
    return None


def sync_closed(root: Path, now: float | None = None) -> list[str]:
    """Close phone cards whose question is settled here (relay-api.md "Question taken back"). The relay lists
    a question to the phones as open until a phone (or subscriber) answers it or the workspace takes it back,
    so a question answered in orch (dashboard, CLI), a review round that ended in orch (Accept, Ask for
    changes, the ticket moved on), or a question of a dropped or done ticket stayed on the phone for good.
    For each of those this sends the same one taken-back text with a fixed reason (REASON_*): never the
    answer, never a name. Once per question: the message id is fixed in the asked record before the send.
    Works on every asked record, so cards that went stale before this existed clear too, at most CLOSE_MAX
    per pull.
    Proposal questions are not closed here. Best effort; returns the message ids sent."""
    from orch import addons, phone_view  # addons imports relay

    if "relay" not in addons.active(root):
        return []
    at = time.time() if now is None else now
    reviews = phone_view.load_state(root).get("reviews") or {}
    sent: list[str] = []
    cache: dict[str, dict | None] = {}
    for qmid, rec in list(net.read_json(_asked_path(root), {}).items()):
        if len(sent) >= relay.CLOSE_MAX:
            break
        if not (
            isinstance(rec, dict)
            and rec.get("to") == "phones"
            and isinstance(rec.get("ticket"), str)
            and not rec.get("proposal")
            and not isinstance(rec.get("taken_back_msg"), dict)
            and float(rec.get("close_after") or 0) <= at
        ):
            continue
        qid = str(rec.get("question_id"))
        if not (re.fullmatch(r"q\d+", qid) or (rec.get("review") and re.fullmatch(r"review-\d{1,4}", qid))):
            continue
        tid = rec["ticket"]
        if tid not in cache:
            try:  # no such ticket any more: its card closes; a file that can't be read now waits
                cache[tid] = tickets.load(root, tid) if tickets.ticket_path(root, tid).exists() else None
            except (Refused, OSError, ValueError, KeyError):
                cache[tid] = {}
        t = cache[tid]
        if t == {}:
            continue
        reason = _close_reason(rec, qmid, t, reviews)
        if reason is not None and (mid := _send_closed(root, qmid, tid, reason, at)) is not None:
            sent.append(mid)
    return sent


def _send_closed(root: Path, qmid: str, tid: str, reason: str | None, at: float | None = None) -> str | None:
    """The one "Question taken back" text for the question we sent as message `qmid` (see send_taken_back).
    `at` given (the sweep): a 403 (an older relay that closes only plain questions), 408, 429, a 5xx or no
    status frees the record again, to be tried after CLOSE_RETRY seconds; a 409 (answered, expired or taken
    back already) is final and no failure; any other 4xx (not ours) is final, only logged. A freed send is
    kept (`taken_back_retry`) and the next try sends the very same message (id, time, reason): when the
    unclear first post was stored after all, the relay answers "duplicate" instead of a 409 for a new id."""
    if reason is None:
        return None

    def claim(asked):
        rec = asked.get(qmid)
        if not isinstance(rec, dict):
            return None
        if not isinstance(rec.get("taken_back_msg"), dict):
            old = rec.pop("taken_back_retry", None)
            if not (
                isinstance(old, dict)
                and isinstance(old.get("id"), str)
                and isinstance(old.get("created_at"), str)
                and isinstance(old.get("reason"), str)
            ):
                old = {"id": relay.new_id(), "created_at": tickets.now(), "reason": reason}
            rec["taken_back_msg"] = old
            rec.pop("close_after", None)
        return rec["taken_back_msg"]

    if (fixed := _asked_edit(root, claim)) is None:
        return None
    reason = fixed.get("reason") if isinstance(fixed.get("reason"), str) else reason
    try:
        sent = relay._message(
            root,
            "phones",
            "text",
            {"text": f"Taken back: {reason}", "taken_back": {"reason": reason}},
            tid,
            reply_to=qmid,
            mid=fixed["id"],
            created_at=fixed["created_at"],
        )
        if not sent.get("sent"):
            relay.log_send_failure(root, f"taken back {fixed['id']} not sent yet", "kept for the next try")
    except (Refused, OSError) as exc:
        status = getattr(exc, "status", None)
        if status != 409:  # 409: the relay holds the card as closed already, nothing failed (ORCH-6992)
            relay.log_send_failure(root, f"taken back {fixed['id']} failed", exc)
        final = isinstance(status, int) and 400 <= status < 500 and status not in (403, 408, 429)
        if not final:  # an older relay (403), busy (429), a server fault, a full disk: later again
            # The take-back command (`at` None) frees it too: it was left claimed for good, the sweep skips
            # a claimed record, and the phone kept the card of a question nobody waits for.
            again = (time.time() if at is None else at) + CLOSE_RETRY

            def free(asked):
                rec = asked.get(qmid)
                if isinstance(rec, dict) and rec.get("taken_back_msg") == fixed:
                    rec["taken_back_retry"] = rec.pop("taken_back_msg")
                    rec["close_after"] = again

            _asked_edit(root, free)
            return None
    return fixed["id"]


def _phone_name(phone: dict) -> str:
    """A phone's name as it may follow `human:` (the one name rule, ORCH-3473): Jürg's iPhone keeps its
    letters and its apostrophe; "" for a name with nothing left or with the shape of an id."""
    with contextlib.suppress(personid.BadName):
        return personid.clean_name(str(phone.get("name") or ""))
    return ""


def _phone_by(phone: dict, frm: str) -> str:
    if actor := people.phone_actor(frm):  # the people list is on: the phone's person, never its name
        return actor
    name = _phone_name(phone)
    return f"human:{name or frm}"


def _device_name(root: Path, msg: dict) -> str | None:
    """The name of the paired phone a message came from (ORCH-4722: "answered on Viki iPhone"), cleaned as
    everywhere; None for anything that is not a paired phone or has no name of its own."""
    frm = str(msg.get("from", ""))
    phone = relay._paired_phone(root, frm) if frm.startswith("ph_") else None
    name = " ".join(re.sub(r"[^\w.@ '-]", " ", str((phone or {}).get("name") or "")).split())[:64]
    return personid.not_an_id(name) or None


def _clean_note(v):
    """The person's words from the phone, cleaned like every phone text (strings only; shape untouched)."""
    if isinstance(v, str):
        return clean_untrusted(v, 2000)
    if isinstance(v, list):
        return [_clean_note(x) for x in v]
    if isinstance(v, dict):
        return {k: _clean_note(x) for k, x in v.items()}
    return v


def _verdict_result(root: Path, qmid: str, asked: dict, msg: dict, body: dict) -> None:
    """The ONE review_result of this question: reserved in the asked record before it is sent (same message
    id and time on a retry), never a second one for another answer of the same question."""
    answer_id, frm = str(msg["id"]), str(msg["from"])

    def reserve(asked_all):
        rec = asked_all.get(qmid)
        if not isinstance(rec, dict):
            return None
        results = rec.setdefault("vresults", {})
        if answer_id in results:
            return results[answer_id]
        if results:  # one per question
            return None
        results[answer_id] = {"to": frm, "id": relay.new_id(), "created_at": tickets.now(), "body": body}
        return results[answer_id]

    if (saved := _asked_edit(root, reserve)) is not None:
        relay._send_review_result(root, qmid, asked["ticket"], saved)


def _is_mine(rec: dict, q: dict, answer_id: str, by: str) -> bool:
    """The question was answered by THIS verdict (a crash between the write and the result): reserved in the
    asked record and written as this phone person."""
    return rec.get("vpending") == answer_id and q.get("answered_by") == by and q.get("via") == "phone"


def _verdict_summary(q: dict) -> str | None:
    # taken back: the phone is told "decided", with the reason as the summary
    if (taken := tickets.taken_back_text(q)) is not None:
        return _one_line(taken)
    dec = q.get("decision")
    return _one_line(dec["summary"]) if isinstance(dec, dict) and dec.get("summary") else None


def _apply_verdict(root: Path, msg: dict, asked: dict, final: bool = False) -> tuple[str, str | None]:
    """A phone answer with a `verdict` on a card question (q<n>) or a review question. Checked in the
    contract's order, ticket / question / card only from the asked record and the ticket, never from the
    answer: only a paired phone, not group-routed (else nothing at all, no result); already decided ->
    decided; digest -> changed; then review.decide as the person (by = the stored phone name, via phone).
    Never review.change. Exactly one review_result goes back to the answering phone.
    Voice recordings and files the person added are saved on the ticket first and named in their words
    (_verdict_files); a relay that cannot be reached raises Transient (the answer is tried again, `final` =
    the last try, which goes on without the files it could not fetch)."""
    from orch import phone_view

    tid, qmid = asked["ticket"], str(msg.get("reply_to"))
    frm, answer_id = str(msg.get("from", "")), str(msg["id"])
    phone = relay._paired_phone(root, frm) if frm.startswith("ph_") else None
    if phone is None or msg_group(msg):
        return "ignored: only a phone paired with this workspace answers a card", None
    by, via = _phone_by(phone, frm), "phone"
    is_review = asked.get("review") is True
    rec = _asked_edit(root, lambda records: records.get(qmid) or {})
    if answer_id in rec.get("vresults", {}):  # a retry: the same result again, nothing applied twice
        _verdict_result(root, qmid, asked, msg, {})
        return "card verdict: result resent", None

    def result(body: dict, note: str, applied: str | None = None):
        _verdict_result(root, qmid, asked, msg, body)
        return note, applied

    def line(text: str) -> None:
        with contextlib.suppress(Refused, OSError):
            tickets.note_history(root, tid, by, text, via)

    ran = rec.get("vran")
    if (
        isinstance(ran, dict) and ran.get("id") == answer_id
    ):  # ORCH-4802: this answer started a command already
        q = next((x for x in tickets.load(root, tid)["questions"] if x["id"] == asked["question_id"]), None)
        if q is not None and q.get("answer") is None:
            return _ran_before(root, tid, q, ran.get("attempt"), by, via, result, line)

    v = msg["body"].get("verdict")
    note = _clean_note(v.get("note")) if isinstance(v, dict) else None
    if not (isinstance(v, dict) and v.get("verdict") in review.VERDICTS and isinstance(v.get("digest"), str)):
        return result({"result": "refused", "reason": "invalid"}, "not applied: not a verdict")
    picked = v.get("picked")
    if picked is not None and not isinstance(picked, str):
        return result({"result": "refused", "reason": "invalid"}, "not applied: not a verdict")
    asked_digest = asked.get("digest") if is_review else asked.get("question_digest")
    try:
        ticket = tickets.load(root, tid)
        q = None if is_review else next(x for x in ticket["questions"] if x["id"] == asked["question_id"])
    except (Refused, OSError, ValueError, KeyError, StopIteration):
        return result(
            {"result": "refused", "reason": "unavailable"}, f"not applied: no such question on {tid}"
        )
    if not isinstance(asked_digest, str) or not asked_digest:
        return result({"result": "refused", "reason": "unavailable"}, f"not applied: {QUESTION_UNCHECKABLE}")

    usable = v["digest"] == asked_digest and (
        ticket.get("status") == "review" if is_review else q.get("answer") is None
    )
    if usable and (saved := relay._verdict_files(root, tid, answer_id, v, final)):
        # before the round closes (a fetch that has to wait comes back to this answer) and before decide
        note = relay._note_with_files(note, saved)
    if is_review:
        n = asked.get("round")
        # the round is closed by exactly one answer (compare and set); a closed, older or other round is stale
        if not phone_view.close_review(root, tid, n, qmid) or ticket.get("status") != "review":
            line("A review answer from the phone came too late and was ignored")
            return result({"result": "decided"}, f"not applied to {tid}: not the current review")
        now = review.check_digest(ticket, root)
    else:
        if q.get("answer") is not None:
            body = {"result": "applied" if _is_mine(rec, q, answer_id, by) else "decided"}
            if s := _verdict_summary(q):
                body["summary"] = s
            return result(body, f"not applied to {tid}: {q['id']} is already answered")
        now = tickets.question_digest(q)
    if v["digest"] != asked_digest or now != asked_digest:
        line("A phone answer was not used: what you saw has changed since")
        return result({"result": "changed"}, f"not applied to {tid}: the card changed")
    run_card = not is_review and isinstance(q.get("card"), dict) and q["card"].get("kind") == "run"
    if run_card and v["verdict"] == "ok":  # ORCH-848: Run it now on the phone (no reservation: a run locks)
        return _apply_run(root, tid, q, asked_digest, by, via, result, line, (qmid, answer_id))
    if not is_review:  # reserved first: a crash after the write is told apart from a computer answer
        relay._set_asked(root, qmid, vpending=answer_id)
    try:
        out = review.decide(
            root,
            tid,
            "review" if is_review else q["id"],
            v["verdict"],
            picked,
            note,
            by=by,
            via=via,
            digest=asked_digest,
            phone=frm,
            person=True,  # a paired phone, checked above (ORCH-582: may answer a draft)
            pid="p_" + answer_id[2:],
        )
    except LockBusy:
        if is_review:
            phone_view.reopen_review(root, tid, asked.get("round"), qmid)
        raise
    except review.BadVerdict as e:
        line("A phone answer was not used: " + str(e)[:120])
        return result({"result": "refused", "reason": "invalid"}, f"not applied to {tid}: {e}")
    except Refused as e:
        line("A phone answer was not used: " + str(e)[:120])
        return result({"result": "refused", "reason": _refusal_reason(e)}, f"not applied to {tid}: {e}")
    except BaseException:
        if is_review:
            phone_view.reopen_review(root, tid, asked.get("round"), qmid)
        raise
    body = {"result": "applied"}
    if s := _verdict_summary(out):
        body["summary"] = s
    if not is_review:
        relay._to_waiting_agent(root, tid, out, by)
    return result(
        body, f"{'accepted' if is_review and v['verdict'] == 'ok' else 'decided'} {tid} (via {via})", tid
    )


def _ran_before(root: Path, tid: str, q: dict, attempt, by: str, via: str, result, line):
    """A second try of a phone's Run it now whose command was already started (ORCH-4802): record what it did,
    or say that this is not known. It is never run again from the same answer."""
    from orch import runcard

    if not isinstance(attempt, dict):
        line(
            "Run it now from the phone was started but did not report back. Check what it did, then run it "
            "again from the card if needed"
        )
        return result({"result": "refused", "reason": "unavailable"}, f"not run again on {tid}")
    if not attempt.get("ok"):
        return result({"result": "refused", "reason": "unavailable"}, f"run failed on {tid}")
    try:
        runcard.record_ran(root, tid, q["id"], attempt["digest"], attempt, by, via)
    except LockBusy:
        raise
    except Refused as e:
        line("The command ran from the phone, but its card could not be answered: " + str(e)[:120])
        return result({"result": "refused", "reason": _refusal_reason(e)}, f"not answered on {tid}: {e}")
    return result({"result": "applied", "summary": runcard.OK_LABEL}, f"ran the card's command on {tid}", tid)


def _apply_run(
    root: Path, tid: str, q: dict, digest: str, by: str, via: str, result, line, sent: tuple | None = None
):
    """Run it now from a paired phone (ORCH-848): runcard.run checks the card is one of orch's own operations
    (the phone's safe list), the digest the phone was shown, and logs the attempt. A failure leaves it
    open."""
    from orch import runcard

    hooks = {}
    if sent:  # ORCH-4802: noted on the asked question before and after, so a second try never runs it again
        qmid, answer_id = sent

        def starting():
            relay._set_asked(root, qmid, vran={"id": answer_id, "attempt": None}, vpending=answer_id)

        def finished(attempt):
            with contextlib.suppress(Refused, OSError):  # not noted: the second try says it is not known
                relay._set_asked(root, qmid, vran={"id": answer_id, "attempt": attempt})

        hooks = {"starting": starting, "finished": finished}
    try:
        res = runcard.run(root, tid, q["id"], digest, by=by, person=True, via="phone", **hooks)
    except LockBusy:
        raise
    except Refused as e:
        line("Run it now from the phone was not done: " + str(e)[:120])
        return result({"result": "refused", "reason": _refusal_reason(e)}, f"not run on {tid}: {e}")
    if not res["ok"]:
        line("Run it now from the phone did not work: " + str(res.get("error"))[:120])
        # message.schema.json review_result: a refusal carries only needs_person / invalid / unavailable, no
        # summary; the error stays on the computer card (run_last).
        return result({"result": "refused", "reason": "unavailable"}, f"run failed on {tid}")
    with contextlib.suppress(Refused, OSError, StopIteration):
        done = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == q["id"])
        relay._to_waiting_agent(root, tid, done, by)
    return result({"result": "applied", "summary": runcard.OK_LABEL}, f"ran the card's command on {tid}", tid)


def _review_was(root: Path, tid: str, by: str) -> bool:
    """The ticket left Review by this phone's own answer (not by someone on the computer meanwhile)."""
    lines = history.lines(root, tickets.load(root, tid))
    last = next((h for h in reversed(lines) if str(h.get("text", "")).startswith("Status review ->")), {})
    return last.get("by") == by and last.get("via") == "phone"


def _answer_text(root: Path, tid: str, mid: str, value) -> str:
    """An answer as it is saved (at most 2000 characters). A longer one says that it is shortened and names
    the file with the whole of it (ORCH-7066): cut without a word, the helper asked for it again."""
    whole_answer = clean_untrusted(str(value), tickets.LONG_TEXT_MAX).strip()
    if len(whole_answer) <= 2000:
        return whole_answer
    _, path = relay.short_words(root, tid, mid, value, 1900, lines=True)  # saves the file
    return _short_answer(whole_answer, f" ({relay.shortened(path)})")


def _short_answer(whole: str, mark: str) -> str:
    """The start of a long answer and its mark. The start is as written, as a short answer is, not [hidden]:
    a key pasted there is still kept (keepkey) and taken out."""
    return at_word(whole, 1900) + mark


def _apply_review_answer(root: Path, msg: dict, asked: dict, final: bool = False) -> tuple[str, str | None]:
    """An answer to a review question. It acts only when ALL hold: it comes from a phone paired with this
    workspace (the relay-authenticated `from`, not a group-routed message), it answers THIS question message
    (reply_to is the one the round was bound to), the round is still the open current one (closed by exactly
    one answer: compare and set; leaving Review closes it too), and the ticket is still in Review. "accept"
    = the dashboard Accept; other text = "Ask for changes" with that note. Anything else is a history line
    only. The actor is human:<stored phone name>, never taken from the body. Never an agent."""
    from orch import phone_view

    # a new phone's swipe: the contract's order (Review cards on the phone)
    if "verdict" in msg.get("body", {}):
        return _apply_verdict(root, msg, asked, final)
    tid, n = asked["ticket"], asked.get("round")
    frm = str(msg.get("from", ""))
    phone = relay._paired_phone(root, frm) if frm.startswith("ph_") else None
    if phone is None or msg_group(msg):
        return "ignored: only a phone paired with this workspace answers a review question", None
    ans = clean_untrusted(str(msg.get("body", {}).get("answer")), 2000).strip()
    if not ans:
        return "ignored: an empty review answer", None
    name = _phone_name(phone)
    by, via = people.phone_actor(frm) or f"human:{name or frm}", "phone"
    if ans.casefold() == "changes":  # the option word alone says nothing to change
        with contextlib.suppress(Refused):
            tickets.note_history(root, tid, by, "Asked for changes from the phone, but without a note", via)
        return f"ignored: changes without a note on {tid}", None
    mid = str(msg.get("reply_to"))
    if not phone_view.close_review(root, tid, n, mid):
        with contextlib.suppress(Refused):
            tickets.note_history(
                root, tid, by, "A review answer from the phone came too late and was ignored", via
            )
        return f"not applied to {tid}: not the current review", None
    try:
        if ans.casefold() == "accept":
            tickets.accept_review(root, tid, by, via, person=True)  # a paired phone, checked above
            return f"accepted {tid} (via {via})", tid
        ans = _answer_text(root, tid, msg["id"], msg.get("body", {}).get("answer")).strip()
        tickets.ask_for_changes(root, tid, ans, by, via=via, phone=frm, pid="p_" + str(msg["id"])[2:])
        return f"asked for changes on {tid} (via {via})", tid
    except LockBusy:
        if tickets.load(root, tid).get("status") == "review":  # ORCH-4802: nothing applied: try again
            phone_view.reopen_review(root, tid, n, mid)
            raise
        if _review_was(root, tid, by):
            return f"answered the review of {tid} (via {via})", tid
        return f"not applied to {tid}: not the current review", None
    except Refused as e:
        with contextlib.suppress(Refused):
            tickets.note_history(
                root, tid, by, "A review answer from the phone was not used: " + str(e)[:120], via
            )
        return f"not applied to {tid}: {e}", None
    except BaseException:
        phone_view.reopen_review(root, tid, n, mid)
        raise


# ---- inbox --------------------------------------------------------------------------------------


# message id -> SHA-256 of a question's signed bytes, for a caller that writes its asked record after the send
# (send_question); taken out by that caller within the same call.
_SIGNED_QUESTIONS: dict[str, str] = {}


def _note_signed_question(root: Path, mid: str, env: dict) -> None:
    """Keep the SHA-256 of a question's signed bytes in its asked record, so a signed answer is acted on only
    when it names exactly this question (contracts/msgsig.md question_sha256). A record written before the
    send gets it at once; send_question picks it up from _SIGNED_QUESTIONS."""
    from orch import msgsig

    with contextlib.suppress(msgsig.SigError, KeyError, TypeError, ValueError):
        sha = hashlib.sha256(msgsig.read_envelope(env).signed).hexdigest()
        if len(_SIGNED_QUESTIONS) > 256:
            _SIGNED_QUESTIONS.clear()  # never grows: a leftover only means no hash on that record
        _SIGNED_QUESTIONS[mid] = sha
        relay._set_asked(root, mid, question_sha256=sha)


def _asked_path(root: Path) -> Path:
    return net.secrets_dir(root) / "questions-sent.json"


def asked_to_phones(root: Path, tid: str, qid: str) -> bool:
    """True when this question was also sent to the phones (only a human answers those)."""
    return any(
        a.get("ticket") == tid and a.get("question_id") == qid and a.get("to") == "phones"
        for a in net.read_json(_asked_path(root), {}).values()
        if isinstance(a, dict)
    )


def _answer_asked(root: Path, msg: dict) -> tuple[dict | None, str]:
    """(our record of the question, '') when this answer is one we asked for, else (None, why)."""
    asked = net.read_json(_asked_path(root), {}).get(str(msg.get("reply_to")))
    frm, b = str(msg.get("from", "")), msg.get("body", {})
    if not isinstance(asked, dict):
        return None, "ignored: not an answer to a question this workspace sent"
    if not all(isinstance(asked.get(k), str) for k in ("to", "question_id")):
        return None, "ignored: unreadable record of the question"  # fail closed, never a KeyError
    if not (asked.get("proposal") is True or isinstance(asked.get("ticket"), str)):
        # only a ticket proposal is asked without a ticket (it makes one); any other record needs its ticket
        return None, "ignored: unreadable record of the question"
    # Questions to the phones: answered by a phone, or by a relay subscriber allowed to answer (sub_).
    if not (frm.startswith(("ph_", "sub_")) if asked["to"] == "phones" else frm == asked["to"]):
        return None, f"ignored: {frm} was not asked"
    if b.get("question_id") != asked["question_id"]:
        return None, "ignored: answer is for another question"
    sig = msg.get("signed")  # set only by msgtrust.check_incoming after the signature checked out
    want = asked.get("question_sha256")
    if msg.get("type") == "answer" and isinstance(sig, dict) and isinstance(want, str) and want:
        if sig.get("question_id") != asked["question_id"] or sig.get("question_sha256") != want:
            return None, "refused: the answer names another question"
    if asked.get("group"):  # a question we asked a group member: only a current member of an open group
        from orch import chat_groups

        if not msg_group(msg):
            return None, "ignored: an answer to a group question carries body.group"

        if why := chat_groups.answer_allowed(root, asked, frm):
            return None, why
    return asked, ""


def msg_group(msg: dict) -> bool:
    return isinstance(msg.get("body"), dict) and isinstance(msg["body"].get("group"), dict)


def _answer_by(msg: dict, asked: dict | None = None, root: Path | None = None) -> tuple[str, str]:
    frm, b = str(msg.get("from", "")), msg.get("body", {})
    if frm.startswith("ph_") and (actor := people.phone_actor(frm)):
        return actor, "phone"  # the people list is on: the phone's person; body.answered_by is ignored
    by = b.get("answered_by")
    if isinstance(by, str):  # untrusted: it is pasted to the agent as "From <by>: ..."
        by = " ".join(clean_untrusted(by, 100).split())
    # Only a phone is a person. A subscriber or another workspace is another system: always agent:, never
    # human: (a person's answer starts the agent again; a peer must not decide that by its own label).
    ok_prefix = "human:" if frm.startswith("ph_") else "agent:"
    if frm.startswith("ph_") and by == f"human:{frm}" and root is not None:
        # a signed phone answer names the phone by its id (relay-api.md /v1/phone/answer): show its name
        name = (relay._paired_phone(root, frm) or {}).get("name")
        name = " ".join(clean_untrusted(name, 100).split()) if isinstance(name, str) else ""
        if personid.not_an_id(name):
            by = f"human:{name[:64]}"
    if not (isinstance(by, str) and by.startswith(ok_prefix)) or (
        asked is not None and asked.get("group") and not frm.startswith("ph_")
    ):  # we asked a group member: recorded by its id from the asked record, whatever the answer says
        shown = relay._shown_name(root, frm, frm) if root is not None and frm.startswith("ws_") else frm
        safe = " ".join(re.sub(r"[^\w.@' -]", " ", shown).split())[: 63 - len(frm)].strip()
        who = frm if not safe or shown == frm else f"{safe} {frm}"  # name + unique id
        by = f"human:{frm}" if frm.startswith("ph_") else f"agent:{who}"
    via = "phone" if frm.startswith("ph_") else "subscriber" if frm.startswith("sub_") else "relay"
    return by, via


def _applied_ticket(root: Path, msg: dict) -> str | None:
    """The ticket this answer was written into (by this message), else None. Read-only."""
    asked, _ = relay._answer_asked(root, msg)
    if not asked or asked.get("proposal") is True:
        return None  # a ticket proposal has no ticket to look in (its answer makes one)
    by, via = relay._answer_by(msg, asked, root)
    try:
        q = next(
            x for x in tickets.load(root, asked["ticket"])["questions"] if x["id"] == asked["question_id"]
        )
    except (Refused, StopIteration, ValueError, KeyError):
        return None
    if (
        asked.get("group")
        and q.get("answer")
        != _answer_text(root, asked["ticket"], msg["id"], msg.get("body", {}).get("answer")).strip()
    ):
        return None  # a second, different answer from a member is not the first one again
    return (
        asked["ticket"]
        if q.get("answer") is not None and q.get("answered_by") == by and q.get("via") == via
        else None
    )


QUESTION_UNCHECKABLE = "This question was changed after it was sent; answer the new version."


def _note_group_refusal(root: Path, msg: dict, why: str, asked: dict | None = None) -> None:
    """A refused answer to a group question we asked is never silent: one line in the ticket's history. Only
    the member we asked, for a still unanswered question of that ticket (nobody else can write into it)."""
    if asked is None:
        asked = net.read_json(_asked_path(root), {}).get(str(msg.get("reply_to")))
    if not (isinstance(asked, dict) and asked.get("group") and str(msg.get("from")) == asked.get("to")):
        return
    from orch import group_authors

    group_authors.note_answer_refused(root, asked, msg, why)


# another workspace's work starts or goes on here, words leave to it, or a helper's sandbox opens
# (ORCH-4383): only a person who may start work
PERSON_KINDS = (
    "relay:allow",
    "relay:request",
    "relay:answer",
    "relay:loop",
    "relay:question",
    "sandbox:allow",
)


def _phone_action(root: Path, asked: dict | None) -> str:
    """What answering this question does, for the rights check: a relay:allow lets another workspace start
    work here, a Merge card merges; every other answer only decides."""
    try:
        t = tickets.load(root, str((asked or {}).get("ticket")))
        q = next(x for x in t["questions"] if x.get("id") == (asked or {}).get("question_id"))
    except (Refused, StopIteration, ValueError, KeyError, TypeError, OSError):
        return "answer"
    # these let another workspace's work start here, or words leave to it: only the person
    if q.get("kind") in PERSON_KINDS:
        return "allow"
    return "merge" if review.merge_url(q) else "answer"


def _ask_again(root: Path, asked: dict | None, mid: str = "") -> None:
    """A refused phone answer may have used up the relay's one answer to that question message, so the
    question goes to the phones again (a new message) and a phone that may decide can still answer it (#2285):
    a plain question as itself, a card with its card, a review as the next round. A ticket proposal is bound
    to its message (the dashboard card stays); group questions are not ours to resend."""
    from orch import phone_view

    if not isinstance(asked, dict) or asked.get("group") or asked.get("proposal"):
        return
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError, StopIteration):
        t = tickets.load(root, str(asked["ticket"]))
        if asked.get("review"):
            # closing the refused round (only when it is still the one bound to this message) lets the
            # review sync send the next round while the ticket stays in Review
            if (
                phone_view.close_review(root, t["id"], asked.get("round"), mid)
                and t.get("status") == "review"
            ):
                phone_view.sync_reviews(root)
            return
        q = next(x for x in t["questions"] if x.get("id") == asked["question_id"])
        if q.get("answer") is not None:
            return
        if isinstance(q.get("card"), dict):
            phone_view.send_card_again(root, t, q)
        elif q.get("kind") in (None, "plain", *PERSON_KINDS):
            relay.send_question(root, t, q)


def _first_refusal(root: Path, asked: dict | None, phone: str, mid: str) -> bool:
    """True the first time `phone` is refused on this question (any review round of a ticket counts as one).
    A question goes to every phone, the refused one too, so it is asked again once per phone at most."""

    def same(rec) -> bool:
        return (
            isinstance(rec, dict)
            and rec.get("ticket") == asked.get("ticket")
            and bool(rec.get("review")) == bool(asked.get("review"))
            and (bool(asked.get("review")) or rec.get("question_id") == asked.get("question_id"))
        )

    def edit(sent) -> bool:
        if any(same(rec) and phone in (rec.get("refused") or []) for rec in sent.values()):
            return False
        if isinstance(rec := sent.get(mid), dict):
            rec["refused"] = [*(rec.get("refused") or []), phone]
        return True

    return isinstance(asked, dict) and _asked_edit(root, edit)


def _open(root: Path, asked: dict | None) -> bool:
    try:
        t = tickets.load(root, str((asked or {}).get("ticket")))
        q = next(x for x in t["questions"] if x.get("id") == (asked or {}).get("question_id"))
    except (Refused, StopIteration, ValueError, KeyError, TypeError, OSError):
        return False
    return q.get("answer") is None


def _people_check(root: Path, msg: dict, action: str):
    """The people check for a message from a phone (who_sent): (person, device), None when the list is off
    (nothing changes), or raises people.PhoneRefused (noted, never applied)."""
    frm = str(msg.get("from", ""))
    try:
        return people.who_sent(root, frm, action, paired=relay._paired_phone(root, frm) is not None)
    except people.PhoneRefused as e:
        people.note_refused(root, frm, str(e))
        raise


def _apply_answer(root: Path, msg: dict, final: bool = False) -> tuple[str, str | None]:
    """(note, ticket id when the answer was applied). Only for a question this workspace sent. A phone
    verdict whose files the relay cannot serve just now raises Transient (`final` = the last try).
    With the people list on, a phone's answer is let in only for a tied phone whose person may decide (and
    start work, for a Merge card or an allow), before anything is written or the question is used up."""
    if str(msg.get("from", "")).startswith("ph_"):
        asked, _ = relay._answer_asked(root, msg)
        action = _phone_action(root, asked)
        try:
            who = _people_check(root, msg, action)
        except people.PhoneRefused as e:
            # only when another paired phone may do it (ORCH-6954): sent back to the refused phone alone, the
            # question came back unanswered for ever
            frm, mid = str(msg.get("from", "")), str(msg.get("reply_to") or "")
            if people.someone_else_may(root, frm, action) and _first_refusal(root, asked, frm, mid):
                _ask_again(root, asked, mid)
            return f"refused: {e}", None
        # a relay person's phone is remembered for every answer, to check what takes effect later. Only while
        # the question is open: a late second answer never replaces the record of the one that counts
        if who is not None and (action == "allow" or who[0].startswith("relay.")) and _open(root, asked):
            people.remember_answer(root, str(asked["ticket"]), str(asked["question_id"]), who[1])
        with people.acting(who), tickets.answered_on(_device_name(root, msg)):
            return _apply_answer_checked(root, msg, final)
    with tickets.answered_on(_device_name(root, msg)):
        return _apply_answer_checked(root, msg, final)


def _real_option(root: Path, asked: dict, answer: str) -> str:
    """The option behind a pick that the phone showed with a password hidden (_question_wire)."""
    shown = asked.get("options")
    if not isinstance(shown, list) or answer not in shown:
        return answer
    t = tickets.load(root, str(asked["ticket"]))
    q = next((x for x in t["questions"] if x.get("id") == asked["question_id"]), {})
    real = q.get("options") or []
    return real[shown.index(answer)] if len(real) == len(shown) else answer


def _apply_answer_checked(root: Path, msg: dict, final: bool = False) -> tuple[str, str | None]:
    asked, why = relay._answer_asked(root, msg)
    if not asked:
        _note_group_refusal(root, msg, why)
        return why, None
    if not str(msg.get("from", "")).startswith("ph_") and _phone_action(root, asked) == "allow":
        # ORCH-5815: a subscriber may answer a plain question, never let another workspace's work start here
        return f"ignored: only a person answers {asked['question_id']}", None
    if asked.get("review") is True:
        return _apply_review_answer(root, msg, asked, final)
    if asked.get("proposal") is True:
        return _apply_proposal_answer(root, msg, asked)
    if msg.get("body", {}).get("discard") is True:
        return _apply_discard(root, msg, asked)
    if "verdict" in msg.get("body", {}):
        return _apply_verdict(root, msg, asked, final)
    if (card := relay._card_plain(root, msg, asked)) is not None:
        return card
    if asked.get("group") and asked.get("for_person") is True:
        # ORCH-5171: a helper handed this question on; only the person's answer closes it
        from orch import chat_groups

        chat_groups.note_answer_for_person(root, asked, msg)
        return f"kept as a note on {asked['ticket']}: only the person answers {asked['question_id']}", None
    by, via = relay._answer_by(msg, asked, root)
    try:
        digest = asked.get("question_digest")
        if not isinstance(digest, str) or not digest:  # no digest of the question as sent: never unchecked
            raise Refused(QUESTION_UNCHECKABLE)
        if via != "phone":  # another workspace's or system's words, not the person's
            tickets.mark_outside(root, asked["ticket"])
        t, q = tickets.answer(
            root,
            asked["ticket"],
            asked["question_id"],
            _real_option(
                root, asked, _answer_text(root, asked["ticket"], msg["id"], msg.get("body", {}).get("answer"))
            ),
            by,
            via,
            expected_question_digest=digest,
            # ORCH-4383: a paired phone (its envelope, not a word in it); a draft keeps its own card answer
            person=via == "phone" and _phone_action(root, asked) == "allow",
        )
    except LockBusy:
        raise  # ORCH-4802: not refused, only busy: the answer waits for the next pull
    except Refused as e:
        if _applied_ticket(root, msg):  # a crash after the write, before "seen": same answer, nothing to redo
            return f"answered {asked['question_id']} on {asked['ticket']} (via {via})", asked["ticket"]
        if asked.get("group"):
            from orch import chat_groups

            _note_group_refusal(root, msg, f"not applied: {e}", asked)  # a first answer that fails a check
            chat_groups.note_answer_kept(root, asked, msg)  # a later answer is kept as a note
        return f"not applied to {asked['ticket']}: {e}", None
    relay._to_waiting_agent(root, t["id"], q, by)
    return f"answered {asked['question_id']} on {asked['ticket']} (via {via})", asked["ticket"]


def discard_question(
    root: Path,
    tid: str,
    qid: str,
    by: str,
    via: str | None = None,
    skip: str | None = None,
    expected_question_digest: str | None = None,
) -> tuple[dict, dict, bool]:
    """The one Discard (ORCH-3069, R4.3): `orch answer <ticket> q3 --discard` (and the dashboard through it)
    and a phone's Discard (ORCH-3336). The question reads "Taken back: Discarded by the person", the phones
    drop the card (`skip`: the send the phone answered), the helper is told and none is started (ORCH-3443).
    Returns (ticket, question, changed). `expected_question_digest`: the question as the phone showed it,
    checked under the ticket lock."""
    from orch import runs_live

    t, q, changed = tickets.discard(root, tid, qid, by, via, expected_question_digest)
    if skip:  # the close sweep leaves that one send alone; other sends of the question still close
        relay._set_asked(root, skip, phone_discarded=True)
    if changed:
        send_taken_back(root, t["id"], q, skip)
        with contextlib.suppress(Refused):  # saved; the helper hears of it, none is started (ORCH-3443)
            runs_live.tell_discarded(root, t["id"], q, by)
    return t, q, changed


def _apply_discard(root: Path, msg: dict, asked: dict) -> tuple[str, str | None]:
    """A phone's Discard (relay-api.md "Discard on the phone"): only a person on a phone, only a q<n> question
    of a ticket, only the question as it was sent (its digest); then the path of `orch answer --discard`."""
    frm = str(msg.get("from", ""))
    phone = relay._paired_phone(root, frm) if frm.startswith("ph_") else None
    if phone is None or msg_group(msg):  # the same rule as a card or verdict: a phone paired with us
        return "ignored: only a person on a paired phone discards a question", None
    qid = str(asked.get("question_id"))
    if asked.get("review") or asked.get("proposal") or not re.fullmatch(r"q\d{1,4}", qid):
        return "ignored: only a question of a ticket can be discarded", None
    by, via = _phone_by(phone, frm), "phone"
    tid = str(asked["ticket"])
    try:
        t = tickets.load(root, tid)
        q = next((x for x in t["questions"] if x.get("id") == qid), None)
        if q is None:
            raise Refused(f"Ticket {tickets.called(t)} has no question {qid}.")
        digest = asked.get("question_digest")
        reply_to = str(msg.get("reply_to") or "")
        if not isinstance(digest, str) or not digest or tickets.question_digest(q) != digest:
            # the relay's one answer to that send is used up: the new version goes to the phones again
            _ask_again(root, asked, reply_to)
            raise Refused(QUESTION_UNCHECKABLE)
        try:  # the digest again under the ticket lock: an edit since the check is never discarded unseen
            discard_question(root, tid, qid, by, via, reply_to, digest)
        except LockBusy:
            raise
        except Refused as e:
            if str(e) == tickets.QUESTION_CHANGED.format(qid=qid):
                _ask_again(root, asked, reply_to)
            raise
    except LockBusy:
        raise
    except Refused as e:
        return f"not applied to {tid}: {e}", None
    return f"discarded {qid} on {tid} (via {via})", tid


def _card_plain(root: Path, msg: dict, asked: dict) -> tuple[str, str | None] | None:
    """An answer WITHOUT a verdict (an old phone) to a card question: None when the question has no card
    (today's path goes on). With a card: an answer that is exactly an option id of a choice card = ok with
    that pick; any other text = talk with that text as the words. The same
    review.decide as a verdict, no review_result (relay-api.md)."""
    try:
        q = next(
            x for x in tickets.load(root, asked["ticket"])["questions"] if x["id"] == asked["question_id"]
        )
    except (Refused, OSError, ValueError, KeyError, StopIteration):
        return None
    if not isinstance(q.get("card"), dict):
        return None
    frm = str(msg.get("from", ""))
    phone = relay._paired_phone(root, frm) if frm.startswith("ph_") else None
    if phone is None or msg_group(msg):
        return "ignored: only a phone paired with this workspace answers a card", None
    ans = clean_untrusted(str(msg.get("body", {}).get("answer")), 2000).strip()
    if not ans:
        return "ignored: an empty answer", None
    by, via = _phone_by(phone, frm), "phone"
    pick = ans in review._option_ids(q, q["card"])
    if not pick:
        ans = _answer_text(root, asked["ticket"], msg["id"], msg.get("body", {}).get("answer")).strip()
    try:
        out = review.decide(
            root,
            asked["ticket"],
            q["id"],
            "ok" if pick else "talk",
            ans if pick else None,
            None if pick else {"words": {"text": ans}},
            by=by,
            via=via,
            digest=asked.get("question_digest"),
            person=True,  # a paired phone, checked above (ORCH-582: may answer a draft)
        )
    except LockBusy:
        raise
    except Refused as e:
        return f"not applied to {asked['ticket']}: {e}", None
    relay._to_waiting_agent(root, asked["ticket"], out, by)
    return f"answered {q['id']} on {asked['ticket']} (via {via})", asked["ticket"]


def _drop_pasted_key(root: Path, m: dict) -> None:
    """ORCH-5203: a phone's answer held a key and orch kept it: the saved message (and `m` itself, which
    `orch relay inbox` prints) says [key <name>] instead. Only after the answer is on the ticket, so a key
    that could not be kept is never lost."""
    from orch import keepkey

    try:
        asked = net.read_json(_asked_path(root), {}).get(str(m.get("reply_to"))) or {}
        t = tickets.load(root, str(asked.get("ticket")))
        q = next(x for x in t["questions"] if x.get("id") == asked.get("question_id"))
        kept = str(q.get("answer") or "")

        def as_saved(s: str) -> str:  # no write, no lock: a busy ticket must never leave the key in the file
            whole = clean_untrusted(s, tickets.LONG_TEXT_MAX).strip()
            if len(whole) > 2000:
                whole = _short_answer(whole, kept[kept.rfind(" (shortened, ") :])
            return tickets.drop_link_keys(whole)

        clean = keepkey.without_answer_key(m, kept, as_saved)
        if clean is not None:
            m.clear()
            m.update(clean)
            net.write_json(root / ".orch" / "inbox" / f"{m['id']}.json", m)
    except (Refused, OSError, ValueError, KeyError, TypeError, StopIteration) as e:
        relay.log_send_failure(root, "taking a key out of a saved answer", e)


def _to_waiting_agent(root: Path, tid: str, q: dict, by: str) -> None:
    """An agent runs on the ticket: the answer goes into its answer queue, like `orch answer` (live: pasted
    when it is idle). A phone's answer is a person's; another workspace's (agent:<name>) goes in too, since
    the agent here is still waiting for it. The answer is saved either way: a busy run only delays it."""
    from orch import runs_live

    with contextlib.suppress(Refused, OSError):
        if by.startswith("human:"):
            runs_live.pass_answer(root, tid, q, by)
        elif (rec := runs.read(root, tid)) and runs.snapshot(root, rec=rec).alive:
            said = tickets.answer_words(q)
            runs_live.send(
                root, tid, by, f"Answer to your question {q['id']} ({q['text']}): {said}", "answer"
            )


def _store_allow(root: Path, msg: dict) -> str:
    b = msg["body"]
    if b.get("mode") == "permanent":
        relay.edit_allows(
            root,
            lambda a: a["received"].append(
                {"token": b["token"], "peer": msg["from"], "kind": b["kind"], "key": b.get("key")}
            ),
        )
        return "permanent allow saved"
    return "one-time allow (nothing to keep)"


from orch import relay  # noqa: E402  (see the module text above)
