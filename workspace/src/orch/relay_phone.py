"""Texts, files and shares from a paired phone, and what the phone hears about them (ORCH-4927, moved out of
relay.py).

Callers keep saying relay.<name>: relay.py imports every name of this module. What another file of the relay
client owns, and what tests replace on relay, is asked here as `relay.<name>`. `relay` is imported at the
bottom: relay.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
import urllib.parse
from pathlib import Path

from orch import msgsummary, net, people, runs, secretscan, tickets, toread
from orch.errors import LockBusy, Refused
from orch.text import clean_untrusted


def _by_relay(frm: str) -> str:
    return f"agent:relay from {frm}"


def _mark_described(root: Path, mid: str) -> None:
    st = _v3_state(root)
    if mid not in st["described"]:
        st["described"].append(mid)
        st["described"] = st["described"][-V3_STATE_KEEP:]
        _v3_save(root, st)


def _ticket_exists(root: Path, tid) -> bool:
    try:
        tickets.load(root, str(tid))
    except (Refused, ValueError, OSError):
        return False
    return True


def _relay_ext(root: Path, tid: str) -> dict:
    r = tickets.load(root, tid).get("ext", {}).get("relay", {})
    return r if isinstance(r, dict) else {}


def _phone_title(root: Path, text: str, frm: str) -> str:
    if len(text) > tickets.LONG_TEXT:  # a long text: its first line (the agent writes a better title later)
        text = next((x for x in clean_untrusted(text, 4000).splitlines() if x.strip()), "")
    line = " ".join(clean_untrusted(text, 400).split())[:120].strip()
    return line or f"Message from {relay.name_of(root, frm)}"


# State of the phone conversation: .orch/secrets/phone-v3.json
#   acked   message ids of phone texts that got their ack (written before the ack is sent: never twice)
#   working {message id: {ticket, to, general, kind: item|run, at}} acks waiting for "working"
#   lang    {ticket id: language of the last voice message there}
V3_STATE_KEEP = 300
WORKING_DAYS = 7


def _v3_path(root: Path) -> Path:
    return net.secrets_dir(root) / "phone-v3.json"


def _v3_state(root: Path, strict: bool = True) -> dict:
    """The phone state. A file that is there but cannot be read right now raises Transient (ORCH-3981): read
    as empty, the next save dropped the acks, the saved files and the tries, so a phone text ran twice.
    strict=False (only reads it): empty instead."""
    try:
        s = net.read_json_for_write(_v3_path(root), {})
    except OSError as e:
        if strict:
            raise relay.Transient(
                f"orch could not read the phone state just now ({e.strerror or e}); it tries again on the "
                "next pull."
            ) from None
        s = {}
    s = s if isinstance(s, dict) else {}
    for k, v in (
        ("acked", []),
        ("working", {}),
        ("lang", {}),
        ("saved", {}),
        ("tries", {}),
        ("described", []),
    ):
        if not isinstance(s.get(k), type(v)):
            s[k] = v
    return s


def _v3_save(root: Path, s: dict) -> None:
    s["acked"] = s["acked"][-V3_STATE_KEEP:]
    net.write_json(_v3_path(root), s, True)


def _num(v) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _parts(d: dict, a: str, b: str) -> tuple[float | None, float | None]:
    """Two phone numbers that are not whole (degrees, a spot on a page): in whole millionths (`lat_e6`), the
    form a phone signs, or as older phones send them (contracts/msgsig.md, Numbers with a fraction)."""
    from orch import msgsig  # here, not at the top: it loads the crypto library

    x, y = msgsig.numbers(d, a, b)
    return _num(x), _num(y)


def _line(v, n: int) -> str:
    """One line of phone-supplied free text: cleaned, whitespace collapsed (no line breaks), cut to n."""
    return " ".join(clean_untrusted(str(v), n * 2).split())[:n]


def _int_in(v, lo: int, hi: int) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else None


def _frac(v) -> int | None:
    f = _num(v)
    return round(f * 100) if f is not None and 0 <= f <= 1 else None


def _pin_line(pin: dict) -> str:
    a = pin.get("anchor") if isinstance(pin.get("anchor"), dict) else {}
    kind = a.get("type")
    if kind == "html":
        q = _line(a.get("quote") or a.get("selector") or "", 200)
        where = f'"{q}"' if q else "the page"
    elif kind == "pdf":
        page = _int_in(a.get("page"), 1, 99999)
        where = f"page {page}" if page else "a page"
    else:
        x, y = map(_frac, _parts(a, "x", "y"))
        where = f"the picture at {x}% across, {y}% down" if x is not None and y is not None else "the picture"
    said = _line(pin.get("text") or pin.get("transcript") or "", 300)
    n = _int_in(pin.get("n"), 1, 50) or "-"
    return f"  {n}. {where}: {said}".rstrip(": ")


DESCRIBE_MAX = 7500  # runs.pending_add takes 8000
LISTED = 10


def _more(n: int, what: str) -> str:
    return f"  (+{n} more {what} not shown)"


def _long_phone_text(root: Path, tid: str, mid: str, who: str, raw: str, cut: bool = False) -> str:
    """A long phone text is kept word for word as note-<hash of the message id>.md in the ticket's artifacts.
    The file is named from the message, so a file that exists means this message was handled (a retry, a
    crash in between): nothing is written twice. The history gets a short start and says where the rest is."""
    tag = hashlib.sha256(mid.encode()).hexdigest()[:8]
    done = tickets.attach(
        root, tid, "", raw.encode("utf-8"), _line(who, 100) or "phone", exact=f"note-{tag}.md"
    )["path"]
    tail = f" Text cut at {len(raw)} characters." if cut else ""
    return (
        f"{_line(raw, 300)}…\n"
        f"  (Long text, {len(raw)} characters, kept word for word in {done}.{tail} "
        "Read it, then give the ticket a short title and description.)"
    )


def _describe(root: Path, tid: str, mid: str, who: str, body: dict, final: bool = False) -> str:
    """What a phone text says in plain words for the ticket's history and the agent: the text, the voice
    transcript (and its language), saved photos and files (paths), the location with a map link and the
    feedback on a proof. Files are downloaded on the way."""
    from orch import phone_results, phone_view

    lines = []
    limit = (2 * 1024 * 1024) // 4  # characters of one long text: at most 2 MB in its note file
    raw_text = clean_untrusted(str(body.get("text") or ""), limit + 1).strip()
    if len(raw_text) > tickets.LONG_TEXT:
        try:
            lines.append(_long_phone_text(root, tid, mid, who, raw_text[:limit], len(raw_text) > limit))
        except (Refused, OSError):  # never fail the message on every retry: keep a start of it in the history
            lines.append(
                f"{_line(raw_text, 1500)}…\n"
                f"  (Long text, {len(raw_text)} characters: the full text could not be saved; shortened, "
                f"the whole message is in .orch/inbox/{mid}.json)"
            )
    else:
        text = _line(body.get("text", ""), 2000)  # one line: it cannot fake the lines orch adds below
        if text:
            lines.append(text)
    voice = body.get("voice")
    if isinstance(voice, dict):
        said = _line(voice.get("transcript", ""), 2000)
        lang = str(voice.get("lang", ""))
        lang = lang if re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", lang) else "unknown"
        lines.append(
            f'Voice message ({lang}): "{said}"' if said else "Voice message (nothing could be understood)"
        )
        if lang != "unknown":
            st = _v3_state(root)
            st["lang"][tid] = lang
            _v3_save(root, st)
    atts = body.get("attachments")
    atts = atts if isinstance(atts, list) else []
    for att in atts[:LISTED]:
        if isinstance(att, dict):
            try:
                lines.append(relay._save_phone_file(root, tid, mid, att, final))
            except relay.Transient:
                raise
            except (Refused, OSError):
                lines.append("A file could not be saved.")
    if len(atts) > LISTED:
        lines.append(_more(len(atts) - LISTED, "files"))
    loc = body.get("location")
    lat, lon = _parts(loc, "lat", "lon") if isinstance(loc, dict) else (None, None)
    if lat is not None and lon is not None:
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            label = _line(loc.get("label", ""), 100)
            q = urllib.parse.urlencode({"ll": f"{lat},{lon}", **({"q": label} if label else {})})
            lines.append(
                f"Location: {lat:.5f}, {lon:.5f}"
                + (f" ({label})" if label else "")
                + f" - https://maps.apple.com/?{q}"
            )
    fb = body.get("feedback")
    if isinstance(fb, dict):
        try:
            ticket = tickets.load(root, tid)
        except (Refused, OSError, ValueError):
            ticket = {}
        aid = str(fb.get("artifact_id", ""))
        title = _line(
            phone_view.artifact_title(root, ticket, aid, phone_results.value_hider(root)) or "", 100
        )
        title = title or "a file"
        rev = re.sub(r"[^A-Za-z0-9._:-]", "", str(fb.get("artifact_rev", "")))[:12]
        head = f"Feedback on {title}" + (f" ({rev})" if rev else "")
        if fb.get("verdict") == "approve":
            lines.append(f"{head}: \U0001f44d Looks good")
        else:
            lines.append(f"{head}: changes wanted")
        pins = [
            p for p in (fb.get("pins") if isinstance(fb.get("pins"), list) else []) if isinstance(p, dict)
        ]
        lines += [_pin_line(p) for p in pins[:LISTED]]
        if len(pins) > LISTED:
            lines.append(_more(len(pins) - LISTED, "comments"))
    first = f"From {who}: {lines[0]}" if lines else f"From {who}: (empty)"
    out = "\n".join([first, *lines[1:]])
    return (
        out
        if len(out) <= DESCRIBE_MAX
        else out[: DESCRIBE_MAX - 130].rstrip()
        + f"…\n  (the rest is not shown; shortened, the whole message is in .orch/inbox/{mid}.json)"
    )


def _ack_once(root: Path, mid: str, to: str, tid: str, general: bool, text: str) -> None:
    """The ack of a phone text, at most once (marked before it goes out: the outbox keeps it until the relay
    takes it). Not reachable now: the work goes on, nobody is blocked."""
    st = _v3_state(root)
    if mid in st["acked"]:
        return
    st["acked"].append(mid)
    _v3_save(root, st)
    with contextlib.suppress(Refused):
        if general:
            relay.send_text(root, to, text, None, "ack", mid, general=True)
        else:
            relay.send_text(root, to, text, tid, "ack", mid)


def _working_add(root: Path, mid: str, to: str, tid: str, general: bool, kind: str) -> None:
    st = _v3_state(root)
    if mid not in st["working"]:
        st["working"][mid] = {"ticket": tid, "to": to, "general": general, "kind": kind, "at": time.time()}
        _v3_save(root, st)


def _working_drop(root: Path, mid: str) -> None:
    """Take one waiting "working" note out of the phone state as it is on disk NOW. send_working saved the
    copy it read at its start after each send: what another process wrote while a send was on the network
    (a new phone text's ack, its "working" note, its saved files) was put back to the old copy."""
    st = _v3_state(root)
    if st["working"].pop(mid, None) is not None:
        _v3_save(root, st)


def send_working(root: Path) -> list[str]:
    """The "working" update for phone texts whose agent run has started: the text went into a run
    (kind item: its queued input was delivered) or the run of a new ticket exists (kind run). Once each."""
    sent = []
    for mid, w in list(_v3_state(root)["working"].items()):
        tid, ready = w.get("ticket"), False
        if time.time() - float(w.get("at", 0)) > WORKING_DAYS * 86400 or not _ticket_exists(root, tid):
            _working_drop(root, mid)
            continue
        items = runs._pending_read(root, tid)  # before the record, as in relayask._has_read
        rec = runs.read(root, tid)
        if w.get("kind") == "run":
            # ORCH-6641: a claim alone is no start: its window or its process is there, or a person claimed it
            ready = runs.snapshot(root, rec=rec).held and bool(
                rec.get("hand") or rec.get("live") or rec.get("agent_pid")
            )
        else:
            item = next((i for i in items if i["id"] == "p_" + mid[2:]), None)
            if item is None:
                _working_drop(root, mid)
                continue
            ready = bool(item.get("delivered_at"))
        ready = ready and not runs.not_there_yet(rec, items)
        if not ready:
            continue
        _working_drop(root, mid)  # first: never twice
        with contextlib.suppress(Refused):
            if w.get("general"):
                relay.send_text(root, w["to"], "Working on it", None, "working", mid, general=True)
            else:
                relay.send_text(root, w["to"], "Working on it", tid, "working", mid)
            sent.append(mid)
    return sent


def frm_of(root: Path, mid: str, who: str) -> str:
    """The sender id of a stored phone message (for the answer command), else the word phones."""
    with contextlib.suppress(Refused, OSError, ValueError):
        return str(relay.load_message(root, mid)["from"])
    return "phones"


def _chat_record(root: Path, mid: str, body: dict, frm: str | None = None, final: bool = False) -> None:
    """Keep Chat before completing intake; retry temporary failures until the last attempt."""
    from orch import chat

    spoken = body.get("voice", {}).get("transcript", "") if isinstance(body.get("voice"), dict) else ""
    text = str(body.get("text") or spoken or "")
    if not text.strip():
        return
    try:
        frm = frm or frm_of(root, mid, "")
        if re.fullmatch(r"ph_[a-z0-9]{10}", frm):
            entry = chat.record(root, mid, "you", "phone", text, phone=frm)
            # the answer runs on the model of the chat it lands in, as for a message from the dashboard
            if gid := tickets.general_id(root):
                chat._ask_model(root, gid, entry.get("chat"), text, 0)
        elif re.fullmatch(r"ws_[a-z0-9]{10}", frm):  # never "you": only a paired phone speaks as the person
            chat.record(root, mid, frm, "workspace", text)
    except (Refused, OSError, ValueError) as exc:
        busy = isinstance(exc, Refused) and str(exc).startswith("Ticket chat is busy (")
        if not final and (isinstance(exc, OSError) or busy):
            raise relay.Transient("The Chat message could not be saved.") from exc
        relay.log_send_failure(root, f"Chat message {mid} could not be saved", exc)


def _chat_answers(root: Path, tid: str, frm: str, msg: dict) -> dict | None:
    """ORCH-5780: words the person typed (or said) in a ticket's chat on the phone answer its open question,
    as "Write your own" on the card does. Before, the question stayed open and orch refused Review. Returns
    the question it answered, else None (the text is then only a text).
    Only when it is clear: a plain question that went to the phones as it is now, before the text was written
    (it may be held back for quiet hours); the ticket's only open one, or the one the text replies to; from a
    person who may answer. A text that asks something back, comments on a file, adds a workspace or holds a
    key answers nothing."""
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    voice = body.get("voice") if isinstance(body.get("voice"), dict) else {}
    words = clean_untrusted(str(body.get("text") or voice.get("transcript") or ""), 2000).strip()
    if not words or "?" in words or "feedback" in body or "team" in body or secretscan.find(words, root):
        return None
    phone = relay._paired_phone(root, frm)
    if phone is None or relay.msg_group(msg):
        return None
    ticket = tickets.load(root, tid)
    open_ = tickets.open_questions(ticket)  # noqa: SLF001 - the ones that hold Review back
    asked = net.read_json(relay._asked_path(root), {})
    if reply_to := msg.get("reply_to"):
        rec = asked.get(str(reply_to))
        qid = rec.get("question_id") if isinstance(rec, dict) and rec.get("ticket") == tid else None
        if qid not in open_:
            return None
    elif len(open_) == 1:
        qid = open_[0]
    else:
        return None
    q = next(x for x in ticket["questions"] if x["id"] == qid)
    digest = tickets.question_digest(q)
    sends = [
        mid for mid in relay._taken_back_asked(root, tid, qid) if asked[mid].get("question_digest") == digest
    ]
    written = _epoch(msg.get("created_at"))
    if not any(0 < _epoch(asked[mid].get("sent_at")) < written for mid in sends):
        return None
    if q.get("card") is not None or q.get("action") is not None:  # these are answered on the card
        return None
    by = relay._phone_by(phone, frm)
    if len(str(body.get("text") or "").strip()) > 2000:  # an answer holds 2000: say where the rest is
        words = relay._answer_text(root, tid, msg["id"], body["text"])
    try:
        people.who_sent(root, frm, "answer")
        for mid in sends:  # the relay got a text, no answer: the workspace closes the card (sync_closed)
            relay._set_asked(root, mid, chat_answer=True)  # first: a crash after the answer still closes it
        with tickets.answered_on(relay._device_name(root, msg)):
            _, q = tickets.answer(root, tid, qid, words, by, "phone", expected_question_digest=digest)
    except LockBusy:
        raise  # only busy: the text waits for the next pull, as an answer does
    except Refused:  # also a person who may write but not decide
        return None
    from orch import runs_live

    if runs_live.answer_target(root, tid, q) != tid:  # asked by a helper of another ticket (ORCH-2509)
        relay._to_waiting_agent(root, tid, q, by)
    return q


def _continue(
    root: Path,
    tid: str,
    mid: str,
    who: str,
    by: str,
    body: dict,
    general: bool,
    final: bool = False,
    *,
    frm: str | None = None,
    msg: dict | None = None,
) -> None:
    """A phone text into an existing ticket (or the General ticket): queue it for the running agent, then
    record it. Same message id twice = once. msg: the whole text; it may answer the open question."""
    if mid in _relay_ext(root, tid).get("messages", []):
        return
    text = plain = relay._describe(
        root, tid, mid, who, body, final
    )  # plain: what History shows, no agent instructions
    if general:
        text += (
            f'\n(Phone message {mid}. To make a ticket of it: orch relay topic --from {mid} "<title>". '
            # ORCH-2551: the one way to answer in Chat, the same line as the helper's first prompt. With
            # several people it reaches the phones of the person who wrote this message, nobody else's.
            f'To answer in Chat: orch chat reply "<answer>" --ticket {tid} --reply-to {mid}. '
            f"{msgsummary.HINT} "
            "You are this workspace's helper: you may make tickets, notes and answers, never sign, approve, "
            "close or delete anything.)"
        )
        _chat_record(root, mid, body, frm, final=final)
    elif frm and msg and (q := _chat_answers(root, tid, frm, msg)):
        text += f"\n(This answers your question {q['id']}: {_line(q['text'], 300)})"
    runs.pending_add(root, tid, who, "message", text, "phone", "p_" + mid[2:], phone=frm)
    if general:  # ORCH-6216: the helper starts at once, as for a text from the dashboard (ORCH-6110)
        with contextlib.suppress(OSError):
            runs.chat_poke_path(root).touch()

    def op(t):
        r = t.setdefault("ext", {}).setdefault("relay", {})
        if mid in r.get("messages", []):
            return
        r["messages"] = [*r.get("messages", []), mid][-50:]
        r["phone"] = True  # the owner wrote to it from a phone
        # a phone text is a message in the ticket's chat (General or a ticket chat); its id is the relay id
        tickets.add_history(t, by, plain, "phone", chat=True, mid=relay._line_mid({"id": mid}))
        t["waiting_on"] = None
        if general:
            return
        if t["status"] in ("done", "dropped"):
            t["status"] = "open"
            tickets.add_history(t, by, "Reopened by a text from the phone", "phone")
        elif t["status"] == "waiting":
            t["status"] = "active"

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM)


def _to_group(root: Path, tid: str, msg: dict, final: bool) -> bool:
    """G8: only a reply to a group copy joins the group, its files too. Transient: the relay did not take a
    file just now, so this message comes again. Any other trouble never holds the text back."""
    from orch import chat_groups

    try:
        return chat_groups.phone_text(root, tid, msg, final)
    except relay.Transient:
        raise
    except (Refused, OSError, KeyError, TypeError, ValueError):
        return False


def _tell_not_accepted(root: Path, msg: dict, note: str) -> None:
    """A text the people list refused is never dropped in silence (ORCH-6737): the sender gets one reply to it
    with the reason, in the ticket it wrote to, else in General. The silent actions of the app (move, load,
    Inbox) get none, and a phone that is not paired any more gets nothing. Not kept in this workspace's Chat:
    Settings, People lists it under "Messages not accepted"."""
    from orch import chat, onesend

    mid, frm = msg["id"], str(msg.get("from", ""))
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    if any(k in body for k in ("move", "load", "inbox", "find")) or relay._paired_phone(root, frm) is None:
        return
    st = _v3_state(root)
    if mid in st["acked"]:
        return
    st["acked"].append(mid)
    _v3_save(root, st)
    # every paired device reads this reply (the relay's fan-out), so it names the sender, never "this" one
    kind = "browser" if people.paired_kind(root, frm) == "browser" else "phone"
    said = onesend.not_accepted(note, kind)
    said = said.replace(f"this {kind}", _line(relay.name_of(root, frm), 60) or f"one {kind}")
    out = {"text": said[:200]}
    tid = msg.get("ticket") if msg.get("ticket") and _ticket_exists(root, msg["ticket"]) else None
    if tid is None or relay._is_general(root, tid):
        tid = None
        out |= {
            "general": True,
            "day": chat.day_key(root),
            "by": relay._cfg(root)["workspace"],
            "via": "helper",
        }
    with contextlib.suppress(Refused):
        relay._message(root, frm, "text", out, tid, mid)


def _phone_text(root: Path, msg: dict, final: bool = False) -> tuple[str, str]:
    """With the people list on, a text is let in only from a tied phone whose person may write; whether it
    may also start a helper is checked when that run would start (runs.human_waiting, people may-start)."""
    try:
        who = relay._people_check(root, msg, "text")
    except people.PhoneRefused as e:
        relay._sorted(
            root, msg, None, "refused", _line(relay.name_of(root, msg["from"]), 100), f"refused: {e}"
        )
        _tell_not_accepted(root, msg, f"refused: {e}")
        return f"refused: {e}", ""
    with people.acting(who):
        return _phone_text_checked(root, msg, final)


def _finished_space(root: Path, tid: str) -> str | None:
    """What the phone hears when this ticket is the chat of a Space that is finished or gone, else None."""
    from orch import phone_spaces, spacelead

    t = tickets.load(root, tid)
    return phone_spaces.FINISHED if spacelead.is_lead(t) and not phone_spaces.lead_space(root, t) else None


def _empty(body: dict) -> bool:
    """No words, recording, file, location or feedback (ORCH-7066). team: the person's Add, an action."""
    voice = body.get("voice") if isinstance(body.get("voice"), dict) else {}
    words = (body.get("text"), voice.get("transcript"))
    if any(clean_untrusted(str(w or ""), tickets.LONG_TEXT_MAX).strip() for w in words):
        return False
    return not (
        voice.get("blob_id") or any(body.get(k) for k in ("attachments", "location", "feedback", "team"))
    )


def _keep_empty(root: Path, msg: dict, who: str, by: str) -> tuple[str, str]:
    """An empty message: one line in the history of its ticket, else of General. No input, no reopen, no new
    ticket: nothing for a helper to start on. The note must not read as one that starts one (automation)."""
    mid, frm = msg["id"], msg["from"]
    tid = msg.get("ticket") if msg.get("ticket") and _ticket_exists(root, msg["ticket"]) else None
    tid = tid or relay._joined_topic(root, msg) or tickets.ensure_general(root, by)

    def op(t):
        r = t.setdefault("ext", {}).setdefault("relay", {})
        if mid in r.get("messages", []):
            return tickets.NO_WRITE
        r["messages"] = [*r.get("messages", []), mid][-50:]
        line = f"From {who}: (empty)"
        tickets.add_history(t, by, line, "phone", chat=True, mid=relay._line_mid({"id": mid}))

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM)
    _ack_once(root, mid, frm, tid, relay._is_general(root, tid), "Got it")
    return f"empty message, kept on {tid}; nothing started", tid


def _phone_text_checked(root: Path, msg: dict, final: bool = False) -> tuple[str, str]:
    """Act on a text from a phone (under relay.lock). General (body.general) goes to the hidden General
    ticket, a text naming a local ticket continues it, any other makes a new ticket. Every phone text gets
    an ack (reply_to = its id) and later a "working" update. Idempotent by message id.
    Returns (note, ticket id)."""
    mid, frm = msg["id"], msg["from"]
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    who = _line(relay.name_of(root, frm), 100) or _line(frm, 100)
    # ORCH-5510: who the phone's own actions are recorded as, the same value its answers get (the person
    # with the people list on, never a name that reads as an id); `who` is only the name shown
    person = relay._phone_by(relay._paired_phone(root, frm) or {}, frm)
    if "move" in body:  # ORCH-3430: the person's Move on the phone, never a message in Chat
        return _phone_move(root, msg, person), ""
    if body.get("load") is True:  # ORCH-3541: Load on open, never a message in Chat; answered by sync_loads
        from orch import phone_view

        return phone_view.queue_load(root, str(msg.get("ticket") or ""), frm, mid, body.get("load_file")), ""
    if "find" in body:  # ORCH-5923: a search on the phone, never a message in Chat; answered by sync_finds
        from orch import phone_find

        return phone_find.queue_find(root, body, frm, mid), ""
    if "inbox" in body:  # ORCH-4005: the person's action in the phone's Inbox tab, never a message in Chat
        from orch import phone_inbox

        return phone_inbox.act(root, msg, person), ""
    if body.get("drop") is True:  # ORCH-4001: a share into the Inbox: it waits there, no helper reads it
        return _phone_drop(root, msg, who, person, final)
    by = _by_relay(frm)
    if _empty(body):
        return _keep_empty(root, msg, who, by)
    # A phone may address General by ticket id instead of body.general; both belong in the Chat day log.
    general = (body.get("general") is True and not msg.get("ticket")) or relay._is_general(
        root, msg.get("ticket")
    )
    tid = relay._ticket_by_message(root, mid)
    if tid is not None and _relay_ext(root, tid).get("message") != mid:
        # a re-run of a text that continued a ticket: only an ack that did not go out is still sent
        _ack_once(root, mid, frm, tid, general, "Got it")
        if not general:
            _to_group(root, tid, msg, final)  # and a file the relay did not take the first time
        return f"added to {tid}", tid
    if tid is not None and (st := _v3_state(root)) and mid in st["described"] and mid in st["acked"]:
        # the listener made this ticket already (_take_texts): nothing twice, and a place the person gave the
        # text meanwhile stays
        return f"new ticket {tid}", tid
    if tid is None and general:
        tid = tickets.ensure_general(root, by)
        _continue(root, tid, mid, who, by, body, True, final, frm=frm)
        _working_add(root, mid, frm, tid, True, "item")
        _ack_once(root, mid, frm, tid, True, "Got it")
        relay._sorted(root, msg, tid, "chat", who)
        return "General conversation", tid
    joined = None
    if tid is None and not general and body.get("join") is True and not msg.get("ticket"):
        # ORCH-3546: one more take of a new topic this phone started (reply_to), sent before our ack. It
        # goes on the ticket that text started. Not made yet (it failed for now, or waits its turn): this
        # one waits too; on the last try it becomes a ticket of its own, so nothing is lost.
        joined = relay._joined_topic(root, msg)
        if joined is None and not final:
            raise relay.Transient("The new topic this take belongs to has no ticket here yet.")
    if tid is None and (joined or (msg.get("ticket") and _ticket_exists(root, msg["ticket"]))):
        tid = joined or msg["ticket"]
        if (
            closed := _finished_space(root, tid)
        ) is not None:  # ORCH-4228: a Space's chat ends with the Space
            _ack_once(root, mid, frm, tid, False, closed)
            return "refused: the Space is finished", ""
        _continue(root, tid, mid, who, by, body, False, final, frm=frm, msg=msg)
        _working_add(root, mid, frm, tid, False, "item")
        _ack_once(root, mid, frm, tid, False, "Got it")
        relay._sorted(root, msg, tid, "named", who)
        from orch import chat_groups

        # ORCH-1175: the person's Add from the ticket chat on the phone (body.team, set only on phone texts)
        added = False
        with contextlib.suppress(Refused, OSError, KeyError, TypeError, ValueError):
            added = bool((chat_groups.phone_team(root, tid, msg, person) or {}).get("added"))
        if _to_group(root, tid, msg, final or isinstance(body.get("team"), dict)):  # an Add has no second try
            return f"added to {tid} and the group", tid
        return (f"added to {tid}; added a workspace to its chat" if added else f"added to {tid}"), tid
    if tid is None:
        spoken = body.get("voice", {}).get("transcript", "") if isinstance(body.get("voice"), dict) else ""
        said = str(body.get("text") or spoken or "")
        # ORCH-424: the person's Human review needed choice on the phone; no field = the workspace default
        review = body["human_review"] if isinstance(body.get("human_review"), bool) else None
        # in the same write as the ticket: a stop in between never leaves one the next try would not find
        ext = {"relay": {"origin": "phone", "from": frm, "message": mid}}
        t = (
            tickets.create_from_input(root, said, by, ext=ext, human_review=review)
            if said.strip()
            else tickets.create(root, _phone_title(root, said, frm), by, ext=ext, human_review=review)
        )
        tid = t["id"]
    if mid not in _v3_state(root)["described"]:
        # also the retry of a message whose files could not be fetched the first time (Transient)
        text = relay._describe(root, tid, mid, who, body, final)
        tickets.apply_op(
            root,
            tid,
            lambda t: tickets.add_history(t, by, text, "phone", chat=True, mid=relay._line_mid({"id": mid})),
            by=by,
        )
        toread.phone_ticket(root, tid, mid)
        _mark_described(root, mid)
        _working_add(root, mid, frm, tid, False, "run")
    _ack_once(root, mid, frm, tid, False, f"Got it: {tickets.load(root, tid)['title']}"[:300])
    relay._sorted(root, msg, tid, "new", who)
    return f"new ticket {tid}", tid


def _phone_drop(root: Path, msg: dict, who: str, by: str, final: bool) -> tuple[str, str]:
    """ORCH-4001: a phone's share (body.drop) becomes Inbox items, never a text in Chat: no helper sees it
    until a person puts it on a ticket (or the person picked a ticket in the share sheet). Files are kept as
    they are. A file that cannot be fetched yet is tried again (Transient); the last try goes on without
    it."""
    from orch import inbox_drop

    mid, frm = msg["id"], msg["from"]

    def fetch(att):
        try:
            return relay._fetch_blob(root, att.get("blob_id"), att.get("size"), att.get("sha256"))
        except relay.Transient:
            if not final:
                raise
            return None

    try:
        r = inbox_drop.from_phone(root, msg, who, fetch, final, by=by)
    except (relay.Transient, LockBusy):  # the list is busy: the next pull saves it
        raise
    except Refused as e:  # e.g. the Inbox is full today: the phone hears why, nothing is kept
        _ack_once(root, mid, frm, "", True, f"Not saved in the Inbox: {e}"[:300])
        return f"refused: {e}", ""
    n = len(r["items"])
    put = r.get("put") or {}
    if put.get("put"):
        text = f"On {put['key']}: {n} item{'s' if n != 1 else ''}"
    else:
        text = f"In the Inbox: {n} item{'s' if n != 1 else ''}"
        if why := r.get("put_refused"):  # kept, but not on the ticket the person picked: said why
            text += f". {why}"
    _ack_once(root, mid, frm, put.get("ticket") or "", not put.get("put"), text)
    queued = put.get("started") == "queued"
    with contextlib.suppress(Refused, OSError, ValueError):
        from orch import phone_inbox

        phone_inbox.send(root, only={frm}, force=True)  # ORCH-4005: the phone's Inbox tab shows it at once
    # ORCH-6254: "added to" is what starts a helper for a phone text (loop._handle): the same for a share
    return (f"added to {put['ticket']}" if queued else text), put.get("ticket") or ""


_WEBHOOK_FROM = re.compile(r"webhook:wh_[a-z0-9]{10}")


def is_inbox_webhook(m: dict) -> bool:
    """ORCH-4006: a call to an Inbox address (`orch relay webhook new --inbox`): made by the relay itself (a
    sender cannot write `from` webhook:... nor the body; the caller's bytes are only the file), one file."""
    body = m.get("body")
    return (
        m.get("type") == "webhook"
        and bool(_WEBHOOK_FROM.fullmatch(str(m.get("from") or "")))
        and isinstance(body, dict)
        and body.get("inbox") is True
        and isinstance(body.get("file"), dict)
    )


def _inbox_batch(msg: dict) -> str:
    """The Inbox group of one relay message: a re-run after a crash finds the same group (as a share)."""
    key = f"{msg.get('from')}/{msg.get('id')}"
    return "b_" + hashlib.sha256(key.encode()).hexdigest()[:16]


def _webhook_drop(root: Path, msg: dict, final: bool) -> tuple[str, str]:
    """ORCH-4006: the file of an Inbox address call becomes an Inbox item from outside (source webhook): it
    never reaches a helper; the ticket the address was made for is a proposal only. The file is kept byte for
    byte (checked against the size and sha256 the relay measured). A file that cannot be fetched yet is tried
    again (Transient); the last try keeps the words alone."""
    from orch import inbox_drop

    body, frm = msg["body"], msg["from"]
    f = body["file"]
    size = f.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= inbox_drop.FILE_MAX:
        raise Refused("the file is empty or over 25 MB")
    try:
        raw = relay._fetch_blob(root, f.get("blob_id"), size, f.get("sha256"))
    except relay.Transient:
        if not final:
            raise
        raw = None
    name = str(f.get("name") or "file")
    text = str(body.get("text") or "")
    files = [(name, raw)] if raw is not None else []
    if raw is None:
        text = (
            text + "\n" if text else ""
        ) + f"A file that could not be fetched: {inbox_drop._safe_name(name)}"
    tid = msg.get("ticket") if isinstance(msg.get("ticket"), str) else None
    if tid and not tickets.resolve(root, tid):
        tid = None  # a ticket that is gone: the drop still waits in the Inbox
    r = inbox_drop.drop(
        root,
        files,
        text=text,
        source="webhook",
        frm=frm,
        ticket=tid,
        by=_by_relay(frm),
        batch=_inbox_batch(msg),
        _sent_for=tid,
    )
    n = len(r["items"])
    out = f"in the Inbox from outside: {n} item{'s' if n != 1 else ''}"
    if r.get("proposed"):
        out += f", proposed for {r['proposed']}"
    return out, ""


SORTED_DAYS = 3  # the phone's General texts of the last days get their "where it went" line (ORCH-3430)
SORTED_MAX = 20  # newest items looked at per sync
SORTED_KEEP = 300  # lines remembered as sent


def _phone_move(root: Path, msg: dict, by: str) -> str:
    """ORCH-3430: a phone's Move (body.move {item, to}) of one of its own General texts, done as that
    phone's person (`by`) like `orch chat move` (R2: a person's move). The phone gets the new line at once;
    a Move that is refused (the ticket was closed meanwhile) gets its line again with the reason, so the
    phone stops waiting and says why (ORCH-5510). Returns the note."""
    from orch import inbox_chat, inbox_sorted, phone_inbox

    mv = msg["body"].get("move")
    item = mv.get("item") if isinstance(mv, dict) else None
    to = mv.get("to") if isinstance(mv, dict) else None
    if not (
        isinstance(item, str)
        and re.fullmatch(r"m_[a-z0-9]{16}", item)
        and isinstance(to, str)
        and re.fullmatch(r"t_[a-z0-9]{6,16}|chat|new", to)
    ):
        return "refused: not a move"
    row = next((e for e in inbox_sorted.items(root) if e["id"] == item), None)
    if row is None or row.get("from") != msg["from"] or not _sorted_general(row):
        return "refused: a move only of this phone's own texts in Chat"
    try:
        r = inbox_chat.move(root, item, to, by=by, held=True)  # under relay.lock
    except Refused as e:
        send_sorted(root, only={item}, why="Not moved: " + phone_inbox.plain_refusal(str(e)))
        return f"refused: {e}"
    send_sorted(root, only={item})
    return inbox_chat.text(r)


def _sorted_general(row: dict) -> bool:
    """The item came in as a phone's text in General (its first line kept it in Chat)."""
    first = (row.get("earlier") or [row])[0]
    return row.get("source") == "phone" and first.get("reason") == "chat"


def send_sorted(root: Path, only: set[str] | None = None, why: str = "") -> list[str]:
    """ORCH-3430: under each General text a phone sent, the phone shows where it went and why (relay-api.md
    "Sorted for you on the phone"): the dashboard's Chat line (inbox_chat.view) goes to that phone as one
    quiet General note whenever it changed. Once per change (marked before it goes out). `why` (with
    `only`): the reason a Move was refused; the line as it is goes out again with it, every time, and stays
    until the line itself changes. Returns the item ids sent."""
    from orch import inbox_chat, inbox_sorted

    st = _v3_state(root)
    sent_map = st["sorted"] if isinstance(st.get("sorted"), dict) else {}
    cutoff = time.time() - SORTED_DAYS * 86400
    rows = []
    for e in inbox_sorted.items(root):  # newest first
        if only is not None:  # a Move's answer: whatever the item's age
            if e["id"] not in only:
                continue
        elif len(rows) >= SORTED_MAX or _epoch(e.get("came_at")) < cutoff:
            break
        if _sorted_general(e) and re.fullmatch(r"ph_[a-z0-9]{10}", str(e.get("from") or "")):
            rows.append(e)
    if not rows:
        return []
    gid, cache, every = tickets.general_id(root), {}, tickets.list_all(root)
    out = []
    for e in rows:
        mid = e["id"]
        try:
            v = inbox_chat.view(root, e, gid=gid, cache=cache, every=every)
        except (Refused, OSError, ValueError, KeyError, TypeError):
            continue

        def line(t):
            return relay._phone_line(root, t, inbox_chat.PHONE_LINE)

        # with a reason the phone has a line from now on, so the mark is of the line a later sync would send
        wire = inbox_chat.phone_sorted(v, line, sent_before=bool(why) or mid in sent_map)
        if wire is None:
            continue
        mark = hashlib.sha256(json.dumps(wire, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        if why:
            wire = inbox_chat.phone_sorted({**(v or {}), "why": why}, line, sent_before=True)
        elif sent_map.get(mid) == mark:
            continue
        st = _v3_state(root)  # fresh: another writer may have changed the state meanwhile
        sent_map = st["sorted"] if isinstance(st.get("sorted"), dict) else {}
        sent_map.pop(mid, None)
        sent_map[mid] = mark
        st["sorted"] = dict(list(sent_map.items())[-SORTED_KEEP:])
        _v3_save(root, st)  # first: never twice (an unreachable relay keeps it in the outbox)
        text, sorted_ = wire
        body = {"text": text, "general": True, "update": {"kind": "note"}, "sorted": sorted_}
        try:
            relay._message(root, e["from"], "text", body, None, mid)
            out.append(mid)
        except (Refused, OSError, ValueError) as exc:  # unpaired or refused: only this line is missing
            relay.log_send_failure(root, f"the Chat line for phone text {mid}", exc)
    return out


def _epoch(at) -> float:
    from datetime import datetime

    with contextlib.suppress(TypeError, ValueError):
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    return 0.0


def topic(root: Path, mid: str, title: str, by: str) -> dict:
    """`orch relay topic --from <message id> "<title>"`: a phone text (usually in General) becomes a normal
    ticket with that message as its first input. The ack names the new ticket and its key (reply_to = the
    message), so the phone shows "<key> started"."""
    msg = relay.load_message(root, mid)
    if msg.get("type") != "text" or not str(msg.get("from", "")).startswith("ph_"):
        raise Refused(f"{mid} is not a text from a phone.")
    frm = msg["from"]
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    who = _line(relay.name_of(root, frm), 100) or _line(frm, 100)
    for t in tickets.list_all(root):
        if _relay_ext(root, t["id"]).get("message") == mid:
            if mid in _v3_state(root)["described"]:
                raise Refused(f"That message already started {t.get('key') or t['id']}.")
            # started but never finished (an error half way): finish it now
            tid = t["id"]
            text = relay._describe(root, tid, mid, who, body, True)
            tickets.apply_op(
                root, tid, lambda tk, text=text: tickets.add_history(tk, by, text, "phone"), by=by
            )
            _mark_described(root, mid)
            st = _v3_state(root)
            st["acked"].append(mid)
            _v3_save(root, st)
            ack = relay.send_text(root, frm, f"Got it: {t['title']}"[:300], tid, "ack", mid)
            return {"ticket": tid, "key": t.get("key"), "message": ack}
    title = " ".join(clean_untrusted(title, 400).split())[:200].strip()
    if not title:
        raise Refused("A topic needs a title.")
    t = tickets.create(root, title, by)
    tid = t["id"]
    tickets.ext_set(root, tid, "relay", json.dumps({"origin": "phone", "from": frm, "message": mid}), by)
    text = relay._describe(root, tid, mid, who, body, True)
    tickets.apply_op(root, tid, lambda t: tickets.add_history(t, by, text, "phone"), by=by)
    toread.phone_ticket(root, tid, mid)
    _mark_described(root, mid)
    st = _v3_state(root)
    st["acked"].append(mid)  # this ack names the ticket; the General "Got it" is not sent again
    _v3_save(root, st)
    ack = relay.send_text(root, frm, f"Got it: {title}"[:300], tid, "ack", mid)
    relay._sorted(root, msg, tid, "new", who, "made a ticket from Chat", by=by)
    return {"ticket": tid, "key": t.get("key"), "message": ack}


from orch import relay  # noqa: E402  (see the module text above)
