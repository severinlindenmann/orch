"""One send path (message-standard.md §12.8, ORCH-2833): every outgoing chat item goes once, as `orch.msg/2`,
to a person, a chat or a workspace. The relay stores it once and fans it out to every device (phones and the
browser app), subscriber and inbox that should see it (§12.1, §12.2). The workspace never picks phone, browser
or webhook.

- `serves`: whether the relay this workspace talks to serves §12. The relay says so itself in `GET
  /v1/refresh` and `GET /v1/whoami` (`serves: ["fanout", …]`, relay-api.md "Relay fan-out"). Until it does,
  today's path stays (the v1 envelope to `phones`); the cut-over (S10, ORCH-2836) deletes that fallback and
  this check with it.
- `wire`: an outgoing message as it goes on the wire. A v1 message to `phones` or one phone becomes the v2
  item to `person` (`up`, the sender side of validate.py `ms_up`, §8); a v2 message to `phones` gets `to:
  person`.
- `send`: the one POST for a v2 item built here (state, read marks): checked, scanned,
  signed (msgtrust.seal_v2, ORCH-2743), with a `rev` above every rev seen for that item.
- in: `note_relay_state` keeps the state the relay wrote itself (the `relay` envelope field, §12.3) and its
  `rev`; `device_answer` checks a device's signed answer again before it is used (§12.3 `ms_owner_recheck`)
  and sends the owner's own state once: the same value when it agrees, its own value or `expired` when it does
  not.

Inbound content is data (R3.2). `relay` is trusted only on what the relay delivered into the inbox.
"""

from __future__ import annotations

import contextlib
import json
import re
import unicodedata
from pathlib import Path

from orch import net, tickets
from orch.errors import Refused

SCHEMA_V2 = "orch.msg/2"
PERSON = "person"
FANOUT = "fanout"  # the relay serves §12: send once to person, a chat or a workspace
CHAT_SEQ = "chat_seq"  # the relay keeps the host's `seq` on top of the signed bytes (§12.11, ORCH-3186)
PUSH_GROUP = "push_group"  # that copy may name who wrote in which group (ORCH-6914)
PUSH_COPY = "push_copy"  # the relay takes `push_envelope`, the signed words of a push (ORCH-5809)
CHAT_ITEMS = ("message", "request", "command")  # the kinds that are lines of a chat and take a `seq` (§12.11)
_PHONE = re.compile(r"ph_[a-z0-9]{10}")
_WS = re.compile(r"ws_[a-z0-9]{10}")
_CHAT = re.compile(r"c_[a-z0-9]{16}")
_MID = re.compile(r"m_[a-z0-9]{16}")
_TID = re.compile(r"t_[a-z0-9]{6,12}")
_CTRL = re.compile("[\u0000-\u0009\u000b-\u001f\u007f-\u009f​-‏  ‪-‮⁦-⁩﻿]")
_CTRL_ALL = re.compile("[\u0000-\u001f\u007f-\u009f​-‏  ‪-‮⁦-⁩﻿]")
# what a relay adds on delivery, outside the sender's signed bytes (§3.2, §12.3)
RELAY_ADDED = ("envelope", "via", "relay", "seq")
REVS_KEEP = 2000  # items whose highest rev is remembered
ASK_POST_TIMEOUT = 5  # seconds `orch ask` waits for the relay; a question that did not go waits in the outbox


# ---- what the relay serves ---------------------------------------------------------------------------------


def _serves_path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "serves.json"


def _linked(p: Path, root: Path) -> bool:
    """Never write through a link: the run folder (or the file) put somewhere else (as commands._linked)."""
    return any(x.is_symlink() for x in (root / ".orch", root / ".orch" / "run", p.parent, p))


def _write(root: Path, p: Path, d: dict) -> None:
    if not _linked(p, root):
        net.write_json(p, d)


def note_serves(root: Path, doc) -> None:
    """Remember what the relay says it serves, from a refresh snapshot or a whoami answer. A document without
    `serves` (an older relay) means: nothing of §12. Never fails the caller."""
    if not isinstance(doc, dict):
        return
    raw = doc.get("serves")
    have = (
        sorted({x for x in raw if isinstance(x, str) and re.fullmatch(r"[a-z0-9_]{1,32}", x)})
        if isinstance(raw, list)
        else []
    )
    with contextlib.suppress(OSError, Refused):
        p = _serves_path(root)
        if net.read_json(p, {}) != {"serves": have}:
            _write(root, p, {"serves": have})


def serves(root: Path, what: str = FANOUT) -> bool:
    """True when the relay said it serves `what` (fanout: §12 send once)."""
    d = net.read_json(_serves_path(root), {})
    return isinstance(d, dict) and isinstance(d.get("serves"), list) and what in d["serves"]


def is_device_target(to) -> bool:
    return to == "phones" or (isinstance(to, str) and bool(_PHONE.fullmatch(to)))


def relay_ready(root: Path) -> bool:
    """The relay add-on is on and connected: every question and result also goes to the person's devices
    (D3: always all devices, no Mobile mode; the person mutes on the phone)."""
    from orch import addons

    try:
        if "relay" not in addons.active(root):
            return False
        net.load_service(root, "relay")
    except Refused:
        return False
    return True


# ---- v1 -> v2 (the sender side of §8; validate.py ms_up) ---------------------------------------------------


def fallback_summary(text) -> str:
    """§4.3 (ms_fallback_summary): the first non-empty line without markdown marks, cut at 199 plus an
    ellipsis."""
    line = next(
        (ln.strip() for ln in unicodedata.normalize("NFC", text or "").splitlines() if ln.strip()), ""
    )
    line = _CTRL_ALL.sub("", line).lstrip("#>*- ").strip()
    if not line:
        return "(no text)"
    return line if len(line) <= 200 else line[:199] + "…"


# ---- the words of a phone push (ORCH-3692; relay phone.rs push_words / envelope_may_ride) ---------------
# A text to the person's own phones carries whole links (A1, ORCH-3539): an app's view token, a file key.
# The relay never hands them to Apple. These twins replay contracts/vectors/push-text-v1.json.

# A link runs to the next space; a quote mark inside never ends it early (fail closed). Rust's
# char::is_whitespace does not count \x1c-\x1f, Python's \s does: those stay inside a link here too.
_PUSH_LINK = re.compile(r"https?://(?:[^\s]|[\x1c-\x1f])*", re.IGNORECASE)
_LINK_END_MARKS = ".,;:!?)]>\"'`"


def _link_kept(link: str) -> str:
    """The link without the marks that end it, never shorter than its `http://`."""
    kept = link.rstrip(_LINK_END_MARKS)
    return kept if len(kept) >= 7 else link[:7]


def _whole_addresses(summary: str) -> str:
    """The short line without the address its cut went through (ORCH-5778): a phone makes a link of what is
    left of one, and it opens nowhere (half a view token, half a file key). The whole address is in the
    details, which keep the whole text of a cut line. With nothing before it the word "link" stays."""
    if len(summary) < 200 or not summary.endswith("…"):
        return summary  # not cut (a kept `#k=…` in a short line stays as it is)
    *_, last = [None, *_PUSH_LINK.finditer(summary)]
    if last is None or last.end() < len(summary):
        return summary
    return (summary[: last.start()].rstrip(" (<[\"'") or "link") + "…"


def _push_link(m: re.Match) -> str:
    link = m.group(0)
    return "link" + link[len(_link_kept(link)) :]


def push_words(text: str) -> str:
    """What a push may say: every http(s) link reads "link" (sentence marks after it stay); an app view token
    or file key left outside a link, in any spelling, leaves only "New message"."""
    out = _PUSH_LINK.sub(_push_link, text)
    # a token or file key outside a link, in any spelling: no words at all, never a partial cut
    return "New message" if _holds_secret_mark(out) else out


_PERCENT = re.compile(rb"%([0-9A-Fa-f]{2})")


def _holds_secret_mark(s: str) -> bool:
    """An app view token or a file key in any spelling: any (ASCII) case, any `%XX` escape decoded again and
    again (`%2523k%253D`, `%61pv_`). Still changing after 8 rounds of decoding counts as a mark."""
    t = s.encode("utf-8", "surrogatepass")
    for _ in range(9):
        low = t.lower()  # bytes: ASCII only, as Rust's to_ascii_lowercase
        if b"#k=" in low or b"apv_" in low:
            return True
        u = _PERCENT.sub(lambda m: bytes([int(m.group(1), 16)]), t)
        if u == t:
            return False
        t = u
    return True


def _text_holds_link_secret(s: str) -> bool:
    if _holds_secret_mark(s):
        return True
    links = (_link_kept(m.group(0)).split("://", 1)[1] for m in _PUSH_LINK.finditer(s))
    return any(re.search(r"[?#@~]", after) for after in links)


def envelope_may_ride(env) -> bool:
    """May this envelope ride in a push? Only when it carries readable message bytes that may (below)."""
    from orch import msgsig

    try:
        return message_may_ride(msgsig.read_envelope(env).signed)
    except msgsig.SigError:
        return False


def message_may_ride(raw: bytes) -> bool:
    """The message bytes an envelope carries may go to Apple: JSON in which no text holds an app view token,
    a file key or a link with a query, fragment, user part or `~` address."""
    try:
        m = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return False

    def bad(o) -> bool:
        if isinstance(o, str):
            return _text_holds_link_secret(o)
        if isinstance(o, list):
            return any(bad(v) for v in o)
        if isinstance(o, dict):
            return any(_text_holds_link_secret(str(k)) or bad(v) for k, v in o.items())
        return False

    return not bad(m)


def rest(text, summary: str) -> str:
    """§4.3 (ms_rest): the text without the line that became the summary."""
    t = (text or "").strip()
    first = next((ln for ln in t.splitlines() if ln.strip()), "")
    if fallback_summary(first) == summary and not summary.endswith("…"):
        t = t[t.index(first) + len(first) :].strip()
    return t


def option_ids(labels) -> list[str]:
    """§7.4 (ms_option_ids): an option's id from its label, made unique with its position."""
    out: list[str] = []
    for i, o in enumerate(labels):
        base = (re.sub(r"[^a-z0-9_]", "_", str(o).lower()).strip("_") or "o")[:28]
        out.append(base if base not in out else f"{base}_{i}")
    return out


def up(v1: dict) -> dict | None:
    """One orch.msg/1 message as v2, exactly as validate.py `ms_up` reads it (the vectors replay this). The
    caller passes `_chat`, `_owner`, `_seq` (the rev of a snapshot) and `_sent_to` as ms_up does. None: no v2
    form."""
    b = v1.get("body", {})
    m = {
        "schema": SCHEMA_V2,
        "id": v1["id"],
        "from": v1["from"],
        "to": v1["to"],
        "chat": v1["_chat"],
        "created_at": v1["created_at"],
    }
    if v1.get("ticket"):
        m["ticket"] = {"id": v1["ticket"], "owner": v1["_owner"]}
        if v1.get("key"):
            m["ticket"]["key"] = v1["key"]
    if v1.get("reply_to"):
        m["reply_to"] = v1["reply_to"]
    t = v1["type"]
    if str(v1["from"]).startswith("webhook:"):
        m["via"] = {"by": "webhook"}
    if t == "text" and "taken_back" in b:
        if v1["from"] != v1.get("_owner"):
            return None
        st = {
            "of": v1["reply_to"],
            "value": "taken_back",
            "reason": b["taken_back"]["reason"],
            "at": v1["created_at"],
        }
        return {**m, "kind": "state", "subtype": "item", "state": st}
    if t == "text" and "ticket_view" in b:
        if v1["from"] != v1.get("_owner"):
            return None
        st = {"ticket_view": b["ticket_view"], "rev": v1["_seq"], "at": v1["created_at"]}
        return {**m, "kind": "state", "subtype": "ticket", "state": st}
    if t == "text":
        out = {
            **m,
            "kind": "message",
            "subtype": "update" if "update" in b else "note",
            "summary": fallback_summary(b.get("text", "")),
            "summary_source": "first_line",
        }
        r = rest(b.get("text", ""), out["summary"])
        if r:
            out["details"] = r[:65536]
        if "update" in b:
            out["body"] = {"update": b["update"]}
        return out
    if t == "webhook":
        return {
            **m,
            "kind": "message",
            "subtype": "note",
            "summary": fallback_summary("Webhook call: " + b.get("method", "POST")),
            "summary_source": "orch",
            "body": {"webhook": b},
        }
    if t == "file":
        att = {
            "kind": "file",
            "id": b["blob_id"],
            "name": b["name"][:200],
            "size": b["size"],
            "sha256": b["sha256"],
        }
        return {
            **m,
            "kind": "message",
            "subtype": "file",
            "summary": fallback_summary(b.get("text") or b["name"]),
            "summary_source": "first_line",
            "attachments": [att],
        }
    if t == "question":
        labels = b.get("options", [])
        opts = [
            {"id": i, "label": o[:80], **({"recommended": True} if o == b.get("recommended") else {})}
            for i, o in zip(option_ids(labels), labels, strict=False)
        ]
        req = {"options": opts, "respondents": ["human:owner"]}
        if re.fullmatch(r"q[0-9]{1,4}", b["question_id"]):
            req["question_id"] = b["question_id"]
        out = {
            **m,
            "kind": "request",
            "subtype": "review" if b.get("review") else "question",
            "summary": fallback_summary(b["text"]),
            "summary_source": "first_line",
            "request": req,
            "body": {"question_id": b["question_id"]},
        }
        r = rest(b["text"], out["summary"])
        if r:
            out["details"] = r[:65536]
        return out
    if t == "answer":
        return {
            **m,
            "kind": "message",
            "subtype": "answer",
            "summary": fallback_summary("Answer: " + b["answer"]),
            "summary_source": "orch",
            "answer": {"option": "other", "text": b["answer"], "by": b["answered_by"]},
            "body": {"question_id": b["question_id"]},
        }
    if t == "allow":
        if v1.get("_sent_to") != v1["from"]:
            return None
        st = {"of": v1["reply_to"], "value": "allowed", "where": "other_workspace", "at": v1["created_at"]}
        return {**m, "kind": "state", "subtype": "item", "state": st}
    if t in ("delegate", "start"):
        from orch import commands

        cmd = {
            "target": v1["to"],
            "title": (b.get("title") or b.get("key"))[:120],
            "task": (b.get("text") or "")[:8000],
        }
        out = {
            **m,
            "kind": "command",
            "subtype": "make_ticket" if t == "delegate" else "start_ticket",
            "summary": fallback_summary(b.get("title") or b.get("text") or b.get("key")),
            "summary_source": "first_line",
            "command": cmd,
        }
        cmd["params_sha256"] = commands.params_sha(out)
        return out
    return None


# fields of a v1 body the v2 item carries on in `body` (§8: kept as is), besides what `up` keeps
_TEXT_KEEP = (
    "speak",
    "general",
    "human_review",
    "tool_alert",
    "feedback",
    "proposal_result",
    "review_result",
)
# What a group's text to the person's devices keeps (chat-groups.md §2): the web app makes the group from it
# (ORCH-6736: dropped here since ORCH-2833, no group showed). A chosen list: never `author`, the envelope of a
# member, nor any other field of a body.
_GROUP_KEEP = (
    "group",
    "by",
    "via",
    "phone",
    "origin",
    "group_event",
    "task",
    "mentions",
    "shared_files",
    "echo_of",
)
_QUESTION_KEEP = (
    "card",
    "review",
    "round",
    "digest",
    "kind",
    "allow_question",
    "group_ref",  # ORCH-6785: the group it is asked for; only there the phone answers it on the group's card
    "preview",
    "previews",
    "scope",
    "action",
    "because",  # ORCH-6361: why the recommended option is suggested
    "space",  # ORCH-4228: the Space of the ticket, so the phone shows the question in it
    "request_card",
)


def takes_own_words(b: dict) -> bool:
    """May the person answer this question in their own words (`request.free_text`, message-standard.md §6.2)?
    Every plain question of a ticket (`q<n>`), as `orch answer` and the dashboard take them; never a review
    round, a proposal or a permission (their options are the only answers that mean something)."""
    labels = {str(o).lower() for o in b.get("options") or []}
    permission = (
        b.get("allow_question") or b.get("scope") or ("always" in labels and labels & {"once", "allow once"})
    )
    return bool(
        re.fullmatch(r"q[0-9]{1,4}", str(b.get("question_id")))
        and not b.get("review")
        and not b.get("proposal")
        and not permission
    )


def _decision_lines(b: dict) -> list[str]:
    """The "If you wait" and "What matters" lines of a decision-first question (relay.py _question_decision,
    already hidden and cut there) as plain detail lines: without them the phone applies a card blind."""
    if b.get("decision_first") is not True:
        return []
    out = []
    if isinstance(b.get("if_wait"), str) and b["if_wait"].strip():
        out.append("If you wait: " + b["if_wait"].strip())
    facts = b.get("facts") if isinstance(b.get("facts"), list) else []
    out += [f.strip() for f in facts[:4] if isinstance(f, str) and f.strip()]
    return out


def _general_chat(own: str) -> str:
    from orch import commands

    return commands.general_chat(own)


def _ticket_chat(own: str, tid: str) -> str:
    from orch import chatstate

    return chatstate.chat_id(own, tid)


def _name_the_review(root: Path, m: dict, tid: str, b: dict) -> None:
    """ORCH-5816: two tickets in Review read as two equal "Is this done?" cards. The summary names the ticket
    (the title is hidden and cut already, relay.send_review_question) and the details say its one-line result,
    hidden the same way; a result that cannot be shown safely is left out."""
    from orch import relay

    title = str(b.get("title") or "")
    if title and title != "Ticket":
        m["summary"], m["summary_source"] = fallback_summary(f"{b['text']} {title}"), "orch"
    try:
        said = tickets.load(root, tid).get("summary")
    except (Refused, OSError, ValueError, KeyError):
        return
    if isinstance(said, str) and (line := relay._phone_line(root, said, 200)):
        m["details"] = "\n".join([*filter(None, [m.get("details")]), line])[:65536]


def to_person(root: Path, v1: dict) -> dict | None:
    """A v1 message from this workspace to `phones` or one phone, as the one v2 item to `person` (§12.1, D3:
    every device). Fields `up` drops that the views need are kept in `body`. None: this message has no v2 form
    (then it is not sent as a chat item at all; the caller keeps today's path for it)."""
    own = str(v1.get("from") or "")
    if not _WS.fullmatch(own) or not is_device_target(v1.get("to")):
        return None
    b = v1.get("body") if isinstance(v1.get("body"), dict) else {}
    tid = v1.get("ticket") if isinstance(v1.get("ticket"), str) and _TID.fullmatch(v1["ticket"]) else None
    chat = _ticket_chat(own, tid) if tid and not b.get("general") else _general_chat(own)
    if v1.get("type") not in ("text", "file", "question", "webhook"):
        return None  # hand-overs and answers go to a workspace, never to the person
    src = {**v1, "_chat": chat, "_owner": own}
    view = b.get("ticket_view") if v1.get("type") == "text" else None
    upd = b.get("update") if isinstance(b.get("update"), dict) else {}
    grouped = v1.get("type") == "text" and isinstance(b.get("group"), dict)
    if view is not None and not grouped and (not upd or upd.get("kind") == "note"):
        src["_seq"] = next_rev(root, f"ticket:{tid or chat}")  # a quiet snapshot: the ticket's state
        view = None
    elif (
        view is not None
    ):  # a result, an update or a group's file with the ticket's page: a message, the page
        # kept in body
        src["body"] = {k: v for k, v in b.items() if k != "ticket_view"}
    try:
        m = up(src)
    except (KeyError, TypeError, AttributeError, ValueError):
        return None
    if m is None:
        return None
    m["to"] = PERSON
    if isinstance(m.get("summary"), str):
        m["summary"] = _whole_addresses(m["summary"])
    if m.get("kind") == "message" and v1.get("type") == "text":
        keep = {k: b[k] for k in (*_TEXT_KEEP, *(_GROUP_KEEP if grouped else ())) if k in b}
        if view is not None:
            keep["ticket_view"] = view
        if keep:
            m["body"] = {**(m.get("body") or {}), **keep}
        text = str(b.get("text") or "")
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        if first and m.get("summary") == first and len(first) <= 200:
            m["summary_source"] = "sender"  # the writer's own first line, uncut: their summary (§4.2)
    elif v1.get("type") == "question":
        keep = {k: b[k] for k in _QUESTION_KEEP if k in b}
        if keep:
            m["body"] = {**m["body"], **keep}
        if takes_own_words(b):
            m["request"]["free_text"] = True
        if lines := _decision_lines(b):  # the phone's request card shows summary and details only (ORCH-3055)
            m["details"] = "\n".join([*filter(None, [m.get("details")]), *lines])[:65536]
        if b.get("review") is True and tid:
            _name_the_review(root, m, tid, b)
    elif v1.get("type") == "text" and "taken_back" in b:
        m["state"]["rev"] = seen_rev(root, f"item:{m['state']['of']}") + 1
        m["state"]["where"] = "workspace"
    return m


def wire(root: Path, msg: dict) -> dict:
    """What actually goes on the wire for `msg`. With the relay serving §12, everything for the person's
    devices goes once to `person` as orch.msg/2; otherwise the message is returned unchanged (today's
    path)."""
    if not is_device_target(msg.get("to")) or not serves(root):
        return msg
    if msg.get("schema") == SCHEMA_V2:
        return _ready(root, {**msg, "to": PERSON})
    if isinstance(msg.get("body"), dict) and "inbox_view" in msg["body"]:
        # no chat item (ORCH-5946): made for this one phone (another person's shows only their own drops), and
        # the Inbox tab reads it from the phone's own list, never from the feed every device gets
        return msg
    m = to_person(root, _with_whole_links(root, msg))
    return msg if m is None else _ready(root, m)


_LINE_MAX = 200  # message.schema.json: because, if_wait and each fact


def _with_whole_links(root: Path, msg: dict) -> dict:
    """ORCH-6867: every link of a message for the person's own devices carries its key, also in the words of a
    question, its "What matters" lines and the ticket's page (they came from the ticket file, which keeps
    links cut). Only here: an item to `person` reaches the person's own devices, a subscriber gets it without
    any key (message-standard.md §12.7, ORCH-5632). The options stay: an answer is matched by them."""
    from orch import phone_view

    body = msg.get("body")
    if not isinstance(body, dict):
        return msg
    as_is = ("options", "recommended", "previews", "ticket_view")
    out = phone_view.whole_links(root, {k: v for k, v in body.items() if k not in as_is})
    for k in ("because", "if_wait"):
        if isinstance(out.get(k), str) and len(out[k]) > _LINE_MAX:
            out[k] = body[k]  # the relay refuses a longer line, and with it the question
    if isinstance(out.get("facts"), list):
        out["facts"] = [
            w if len(w) <= _LINE_MAX else o for w, o in zip(out["facts"], body["facts"], strict=True)
        ]
    out.update({k: body[k] for k in as_is if k in body})
    if isinstance(body.get("ticket_view"), dict):
        out["ticket_view"] = phone_view.with_link_keys(root, body["ticket_view"])
    return {**msg, "body": out}


# ---- sending -----------------------------------------------------------------------------------------------


def _revs_path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "revs.json"


def _revs(root: Path) -> dict:
    d = net.read_json(_revs_path(root), {})
    return d if isinstance(d, dict) else {}


def seen_rev(root: Path, key: str) -> int:
    v = _revs(root).get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _keep_rev(d: dict, key: str, rev) -> None:
    d.pop(key, None)
    d[key] = rev
    while len(d) > REVS_KEEP:
        d.pop(next(iter(d)))


def note_rev(root: Path, key: str, rev) -> None:
    """Remember a rev seen for `key` (item:<id>, ticket:<id>): the owner's next state goes above it
    (§12.3)."""
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 0:
        return
    with tickets.locked(root, "relay-revs"):
        d = _revs(root)
        if rev > int(d.get(key) or 0):
            _keep_rev(d, key, rev)
            _write(root, _revs_path(root), d)


def next_rev(root: Path, key: str, at_least: int = 1) -> int:
    """The next rev for `key`: above every rev seen or sent for it, and at least `at_least`."""
    with tickets.locked(root, "relay-revs"):
        d = _revs(root)
        rev = max(int(d.get(key) or 0) + 1, at_least)
        _keep_rev(d, key, rev)
        _write(root, _revs_path(root), d)
    return rev


def _ready(root: Path, m: dict) -> dict:
    """Checks every v2 item built here passes before it leaves (§12.3, §12.9): no sender-set `relay` or `via`,
    a target the relay takes, and a `state` `item` rev above every rev seen or sent for that item (the same
    message again keeps the rev it got)."""
    m = {k: v for k, v in m.items() if k not in RELAY_ADDED}
    to = m.get("to")
    if not (
        to == PERSON
        or (isinstance(to, str) and _WS.fullmatch(to))
        or (to == m.get("chat") and _CHAT.fullmatch(str(to)))
    ):
        raise Refused("This item has no place to go: send it to person, its chat or a workspace.")
    st = m.get("state")
    if (
        m.get("kind") == "state"
        and m.get("subtype") == "item"
        and isinstance(st, dict)
        and _MID.fullmatch(str(st.get("of")))
    ):
        m["state"] = {**st, "rev": _claim_rev(root, f"item:{st['of']}", st.get("rev"), str(m.get("id")))}
    if isinstance(m.get("summary"), str):
        m["summary"] = _CTRL.sub("", m["summary"])
    return _numbered(root, m)


def _seq_path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "chat-seq.json"


def next_seq(last, lines) -> int:
    """§12.11 `ms_next_seq`: the last `seq` given in the chat plus one, in a ticket chat never below its chat
    lines (§6.3), so a dashboard mark in lines names a `seq` the relay knows."""
    return max(int(last or 0) + 1, int(lines or 0))


def _ticket_lines(root: Path, m: dict) -> int:
    """The chat lines of the ticket whose chat `m` is in (0 for General or a ticket of another workspace). A
    result is a line too, written only once it is sent (relay._record_phone_update): it counts already, or it
    went out with the number of the line before it (ORCH-5919)."""
    from orch import relay, ticketchats

    t = m.get("ticket") if isinstance(m.get("ticket"), dict) else {}
    tid = t.get("id")
    if not (isinstance(tid, str) and _TID.fullmatch(tid)) or m.get("chat") != _ticket_chat(
        str(m["from"]), tid
    ):
        return 0
    try:
        lines = len(ticketchats._chat_lines(root, tickets.load(root, tid)))
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return 0
    body = m.get("body") if isinstance(m.get("body"), dict) else {}
    update = body.get("update") if isinstance(body.get("update"), dict) else {}
    return lines + (update.get("kind") in relay.PHONE_CHAT_UPDATES)


def _numbered(root: Path, m: dict) -> dict:
    """§12.11 (ORCH-3186): this workspace hosts its General and ticket chats, so it numbers each chat line it
    sends to `person`, one sequence per chat. The `seq` goes outside the signed bytes (msgtrust.seal_v2), and
    only to a relay that says it keeps it (`chat_seq`): an older one compares the signed bytes exactly. State
    takes none."""
    chat = m.get("chat")
    if not (
        m.get("to") == PERSON
        and m.get("kind") in CHAT_ITEMS
        and isinstance(chat, str)
        and _CHAT.fullmatch(chat)
        and _WS.fullmatch(str(m.get("from")))
        and serves(root, CHAT_SEQ)
    ):
        return m
    lines = _ticket_lines(root, m)
    with tickets.locked(root, "relay-chat-seq"):
        d = net.read_json(_seq_path(root), {})
        d = d if isinstance(d, dict) else {}
        last = d.get(chat)
        last = last if isinstance(last, int) and not isinstance(last, bool) and last > 0 else 0
        seq = next_seq(last, lines)
        d[chat] = seq
        _write(root, _seq_path(root), d)
    return {**m, "seq": seq}


def _claim_rev(root: Path, key: str, rev, mid: str) -> int:
    """`rev` when it is above every rev known for `key` (or this message holds it already), else the next."""
    rev = rev if isinstance(rev, int) and not isinstance(rev, bool) and rev > 0 else 0
    with tickets.locked(root, "relay-revs"):
        d = _revs(root)
        known = int(d.get(key) or 0)
        if rev > known or (rev == known and d.get("id:" + key) == mid):
            out = rev
        else:
            out = known + 1
        _keep_rev(d, key, out)
        _keep_rev(d, "id:" + key, mid)
        _write(root, _revs_path(root), d)
    return out


def signed(root: Path, m: dict) -> dict:
    """`m` with this workspace's msgsig envelope over the message itself: the one v2 signing path,
    msgtrust.seal_v2 (ORCH-2743; a relay with signed messages only refuses one without it)."""
    from orch import msgtrust

    return msgtrust.seal_v2(root, m)


def send(root: Path, m: dict) -> dict:
    """The one POST of a v2 item built here (state, read marks, owner state). The target is made `person` when
    it names a phone and the relay serves §12. Scanned for secrets (R5.2). Raises Refused as relay._api
    does."""
    from orch import relay

    out = wire(root, m) if is_device_target(m.get("to")) else _ready(root, m)
    # scanned as written, then sealed: the envelope's random signature is never read as a secret (ORCH-2973)
    relay.post_v2(root, out)
    return out


# ---- in: relay-written state and the owner's re-check (§12.3, §12.4) ---------------------------------------


def _state_path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "item-state.json"


def _items(root: Path) -> dict:
    d = net.read_json(_state_path(root), {})
    return d if isinstance(d, dict) else {}


WHERE = ("phone", "browser", "workspace", "other_workspace", "orch")
WHERE_WORDS = {
    "phone": "on the phone",
    "browser": "in the browser",
    "workspace": "in the workspace",
    "other_workspace": "in another workspace",
    "orch": "by orch",
}
VALUE_WORDS = {
    "answered": "Answered",
    "allowed": "Allowed",
    "refused": "Not allowed",
    "expired": "No longer needed",
    "taken_back": "No longer needed",
}


def note_relay_state(root: Path, m: dict) -> str:
    """A `state` `item` the relay wrote itself after a device answered or decided (D1). Only what the relay
    delivered into this inbox counts as the relay's, and only for an item this workspace owns (`from` is the
    owner). Its rev is kept so the owner's state goes above it; the view says "· sent" until
    then."""
    own = _own(root)
    st = m.get("state") if isinstance(m.get("state"), dict) else {}
    rl = m.get("relay") if isinstance(m.get("relay"), dict) else {}
    of, rev = st.get("of"), st.get("rev")
    if own is None or m.get("from") != own or not _MID.fullmatch(str(of)) or rl.get("settled") is not True:
        return "an item update this workspace did not use"
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 1:
        return "an item update this workspace could not read"
    note_rev(root, f"item:{of}", rev)
    value = str(st.get("value") or "")
    where = st.get("where") if st.get("where") in WHERE else None
    with tickets.locked(root, "relay-item-state"):
        d = _items(root)
        cur = d.get(of) if isinstance(d.get(of), dict) else {}
        if int(cur.get("rev") or 0) >= rev:
            return "an older item update: kept the newer one"
        d.pop(of, None)
        d[of] = {
            "value": value[:20],
            "where": where,
            "rev": rev,
            "from_relay": True,
            "at": str(st.get("at") or "")[:40],
        }
        while len(d) > REVS_KEEP:
            d.pop(next(iter(d)))
        _write(root, _state_path(root), d)
    words = f"{VALUE_WORDS.get(value, 'updated')} {WHERE_WORDS.get(where or '', '')}".strip()
    return f"settled by the relay: {words}"


def _owner_settled(root: Path, of: str, value: str, where: str | None, rev: int) -> None:
    with tickets.locked(root, "relay-item-state"):
        d = _items(root)
        d.pop(of, None)
        d[of] = {"value": value, "where": where, "rev": rev, "from_relay": False}
        while len(d) > REVS_KEEP:
            d.pop(next(iter(d)))
        _write(root, _state_path(root), d)


def label(root: Path, of: str) -> str | None:
    """The item's label as views show it (§12.4), e.g. "Answered on the phone · sent"; None:
    unknown."""
    cur = _items(root).get(of)
    if not isinstance(cur, dict):
        return None
    words = VALUE_WORDS.get(str(cur.get("value")), "Updated")
    where = WHERE_WORDS.get(str(cur.get("where") or ""))
    out = f"{words} {where}" if where and cur.get("value") in ("answered", "allowed", "refused") else words
    return out + (" · sent" if cur.get("from_relay") else "")


def from_relay(root: Path) -> dict[str, str]:
    """{item id: label} of every item whose state so far is only the relay's (the owner has not confirmed
    yet)."""
    return {
        of: label(root, of) or ""
        for of, cur in _items(root).items()
        if isinstance(cur, dict) and cur.get("from_relay")
    }


def question_labels(root: Path) -> dict[tuple[str, str], str]:
    """{(ticket id, question id): label} of the questions this workspace sent whose state so far is only the
    relay's (§12.4): a device answered, the relay settled it, and this workspace has not checked it yet. Views
    show the label ("Answered on the phone · sent") until the owner's own state replaces it."""
    pending = from_relay(root)
    if not pending:
        return {}
    from orch import relay

    asked = net.read_json(relay._asked_path(root), {})
    out = {}
    for of, text in pending.items():
        a = asked.get(of) if isinstance(asked, dict) else None
        if isinstance(a, dict) and isinstance(a.get("ticket"), str) and isinstance(a.get("question_id"), str):
            out[(a["ticket"], a["question_id"])] = text
    return out


def _own(root: Path) -> str | None:
    try:
        w = net.load_service(root, "relay").get("workspace")
    except Refused:
        return None
    return w if isinstance(w, str) and _WS.fullmatch(w) else None


def device_signature(root: Path, m: dict) -> str:
    """'ok' when a device's v2 write carries an envelope made with a key this workspace accepted for that
    device and the signed bytes say exactly what the message says (relay-api.md "Device signature"); else why
    not."""
    from orch import msgsig, msgtrust

    frm = str(m.get("from") or "")
    if not _PHONE.fullmatch(frm):
        return "not_a_device"
    env = m.get("envelope")
    if not isinstance(env, dict):
        return "missing_signature"
    try:
        e = msgsig.read_envelope(env)
        keys = msgtrust._accepted(msgtrust._load(root), frm)
    except (msgsig.SigError, Refused, OSError, ValueError):
        return "bad_envelope"
    key = next((k for k in keys if msgsig.key_id(k) == e.key_id), None)
    if key is None:
        return "unknown_key"
    if not msgsig.verify_raw(key, msgsig.signature_input("msg", e.signed), e.sig):
        return "bad_signature"
    try:
        said = msgsig.read_strict_json(e.signed)
    except (msgsig.SigError, ValueError):
        return "bad_signature"
    got = {k: v for k, v in m.items() if k not in RELAY_ADDED}
    sub = str(m.get("subtype") or "")
    part, signed_part = got.get(sub), said.get(sub) if isinstance(said, dict) else None
    if isinstance(part, dict) and isinstance(signed_part, dict) and "by" not in signed_part and "by" in part:
        # §12.3: the relay sets the answer's or decision's `by` from the sign-in (the device's person), after
        # the device signed; it must be exactly that person, everything else as signed
        if part["by"] != f"human:{frm}":
            return "signed_mismatch"
        got = {**got, sub: {k: v for k, v in part.items() if k != "by"}}
    st, signed_st = got.get("state"), said.get("state") if isinstance(said, dict) else None
    if sub == "grant" and isinstance(st, dict) and isinstance(signed_st, dict):
        g, signed_g = st.get("grant"), signed_st.get("grant")
        if isinstance(g, dict) and isinstance(signed_g, dict) and "taken_back_by" in g:
            # §6.5: who took an Always back is the sign-in; the relay sets it after the device signed
            if g["taken_back_by"] != f"human:{frm}":
                return "signed_mismatch"
            g = {k: v for k, v in g.items() if k != "taken_back_by"}
            if "taken_back_by" in signed_g:
                g["taken_back_by"] = signed_g["taken_back_by"]
            got = {**got, "state": {**st, "grant": g}}
    if said != got:
        return "signed_mismatch"
    return "ok"


CHECK_FAILED = "Could not check who answered"
NOT_ACCEPTED = "The workspace did not accept it"
_PEOPLE = "Settings, People"


def not_accepted(note: str, where: str = "phone") -> str:
    """The reason the device shows under "No longer needed" (ORCH-3014, R8.4): when the people list refused
    the answer (relay._apply_answer's note "refused: <why>"), NOT_ACCEPTED plus why, in the device's own word,
    and who can change it, where somebody can. Any other note: NOT_ACCEPTED alone."""
    if not note.startswith("refused: "):
        return NOT_ACCEPTED
    why = note[len("refused: ") :].strip()
    if where == "browser":
        why = why.replace("phone", "browser")
    if "cut off" in why and "damaged" not in why:
        why += f"; the owner can change that in {_PEOPLE}"
    elif "no access" in why or "only an owner" in why:
        why += "; the relay's admin can change that"  # the right is the relay's (ORCH-6954)
    return f"{NOT_ACCEPTED}: {why}."[:200]


def _where_of(m: dict) -> str:
    via = m.get("via") if isinstance(m.get("via"), dict) else {}
    return "browser" if via.get("by") == "browser" else "phone"


def owner_state(
    root: Path, of: str, value: str, where: str, reason: str | None = None, chat=None, ticket=None
) -> dict | None:
    """Send the owner's state of one item once, to `person` (§12.3), with a rev above every rev seen. Best
    effort: None when it could not go now (the relay's own state stands meanwhile)."""
    from orch import relay

    own = _own(root)
    if own is None:
        return None
    st = {
        "of": of,
        "value": value,
        "rev": seen_rev(root, f"item:{of}") + 1,
        "at": tickets.now(),
        "where": where,
    }
    st["by"] = "orch"
    if reason:
        st["reason"] = reason[:200]
    m = {
        "schema": SCHEMA_V2,
        "id": relay.new_id(),
        "from": own,
        "to": PERSON,
        "chat": chat if isinstance(chat, str) and _CHAT.fullmatch(chat) else _general_chat(own),
        "created_at": tickets.now(),
        "kind": "state",
        "subtype": "item",
        "state": st,
    }
    if isinstance(ticket, dict):
        m["ticket"] = ticket
    try:
        m = _ready(root, m)
        _owner_settled(root, of, value, where, m["state"]["rev"])
        return send(root, m)
    except Refused as e:
        relay.log_send_failure(root, "the owner's state of an answer", e)
        return None


def _as_v1_answer(root: Path, m: dict) -> dict | None:
    """The device's v2 answer in the form today's answer path reads (relay._apply_answer): the option id back
    to the label of the question this workspace sent, `other` as the typed words. None: not one of our
    requests."""
    from orch import relay

    asked = net.read_json(relay._asked_path(root), {}).get(str(m.get("reply_to")))
    a = m.get("answer") if isinstance(m.get("answer"), dict) else {}
    if not isinstance(asked, dict):
        return None
    if asked.get("review") is True or asked.get("proposal") is True:
        # ORCH-5607: a review round ("review-N") and a ticket proposal (no ticket) are no ticket question:
        # their words are fixed, and relay._apply_answer hands them to the review or the proposal path
        labels = relay.REVIEW_OPTIONS if asked.get("review") is True else relay.PROPOSAL_OPTIONS
    else:
        try:
            t = tickets.load(root, str(asked.get("ticket")))
            q = next(x for x in t["questions"] if x.get("id") == asked.get("question_id"))
        except (Refused, OSError, ValueError, KeyError, StopIteration):
            return None
        labels = [str(o) for o in (asked.get("options") or q.get("options") or [])]  # as they were sent
    by_id = dict(zip(option_ids(labels), labels, strict=False))
    text = by_id.get(str(a.get("option"))) if a.get("option") != "other" else a.get("text")
    if asked.get("review") is True and text == "changes" and str(a.get("text") or "").strip():
        text = a["text"]  # Ask for changes: the person's words are the note (a bare "changes" is none)
    if not isinstance(text, str) or not text.strip():
        return None
    body = m.get("body") if isinstance(m.get("body"), dict) else {}
    # Discard (message-standard.md §6.2): the same path as a Discard on the older route (relay._apply_discard)
    discard = {"discard": True} if a.get("option") == "other" and body.get("discard") is True else {}
    return {
        "schema": "orch.msg/1",
        "id": m["id"],
        "from": m["from"],
        "to": m.get("to"),
        "type": "answer",
        "created_at": m.get("created_at"),
        "reply_to": m["reply_to"],
        "ticket": asked.get("ticket"),
        "body": {
            "question_id": asked.get("question_id"),
            "answer": text,
            "answered_by": f"human:{m['from']}",
            **discard,
        },
    }


def counts(root: Path, answer) -> str:
    """The reason of an `answered` that stands over a device's own answer (message-standard.md §12.3): one
    line, 200 characters at most. A password or key in it is hidden first, before anything is cut, so the
    state is never refused for it (R5.2)."""
    from orch import relay

    said = "The answer that counts: "
    words = " ".join(relay.chat_wire(root, PERSON, str(answer))[1].split())
    room = 200 - len(said)
    return said + (words if len(words) <= room else words[: room - 1].rstrip() + "…")


def _other_answer(root: Path, v1: dict, answer) -> str | None:
    """The reason that names our answer to a device that gave another one, only when its person may answer
    here (the same checks as an answer that is applied); None: the same answer, or nothing to tell."""
    from orch import people, relay

    asked, _ = relay._answer_asked(root, v1)
    if asked is None or relay._real_option(root, asked, v1["body"]["answer"]) == str(answer):
        return None
    try:
        relay._people_check(root, v1, relay._phone_action(root, asked))
    except people.PhoneRefused:
        return None
    return counts(root, answer)


def device_answer(root: Path, m: dict) -> tuple[str, str | None]:
    """A device's signed answer the relay handed on (§12.3): checked again here before it is used, then the
    owner's state goes out once. (note, ticket id when the answer was applied)."""
    from orch import relay

    if not serves(root):
        return "an answer in the new format before the relay fans out: not used", None
    of = str(m.get("reply_to") or "")
    if not _MID.fullmatch(of):
        return "an answer to nothing this workspace asked", None
    chat = m.get("chat")
    tk = m.get("ticket") if isinstance(m.get("ticket"), dict) else None
    why = device_signature(root, m)
    if why != "ok":
        owner_state(root, of, "expired", "orch", CHECK_FAILED, chat, tk)
        return f"not used: {CHECK_FAILED.lower()} ({why})", None
    v1 = _as_v1_answer(root, m)
    if v1 is None:
        owner_state(root, of, "expired", "orch", NOT_ACCEPTED, chat, tk)
        return f"not used: {NOT_ACCEPTED.lower()}", None
    asked = net.read_json(relay._asked_path(root), {}).get(of) or {}
    try:
        t = tickets.load(root, str(asked.get("ticket")))
        q = next(x for x in t["questions"] if x.get("id") == asked.get("question_id"))
    except (Refused, OSError, ValueError, KeyError, StopIteration):
        q = {}
    if q.get("answer") is not None:  # answered here first: the workspace's value stands
        where = "phone" if q.get("via") == "phone" else "workspace"
        # after a tie the device still shows its own answer: name the one that counts (ORCH-5371)
        owner_state(root, of, "answered", where, _other_answer(root, v1, q["answer"]), chat, tk)
        return "already answered here: the workspace's answer stands", None
    note, tid = relay._apply_answer(root, v1)
    if tid and v1["body"].get("discard"):  # closed without an answer: every place says why
        owner_state(root, of, "taken_back", _where_of(m), tickets.DISCARDED, chat, tk)
    elif tid or note == relay.PROPOSAL_NOT_NOW:  # "Not now" makes no ticket and is still the person's answer
        owner_state(root, of, "answered", _where_of(m), None, chat, tk)
    else:
        owner_state(root, of, "expired", "orch", not_accepted(note, _where_of(m)), chat, tk)
    return note, tid


def checked_decision(root: Path, m: dict) -> str | None:
    """A device's v2 decision on a command: None when its signature checks with a key accepted here;
    else why not (§12.3: an Allow runs
    nothing without this check; commands.decide then refuses the command and tells the devices)."""
    why = device_signature(root, m)
    if why == "ok":
        return None
    return f"a decision that is not used: {CHECK_FAILED.lower()} ({why})"
