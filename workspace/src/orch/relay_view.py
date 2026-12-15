"""`orch relay view --json` (addon-view.schema.json): who this workspace can talk to and a short log of what
was sent and received. The conversations themselves are in Chat (O-26): `thread` gives Chat one workspace's.

Local files only, no network: workspaces.json, allows.json, inbox, outbox and the sent log."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
from pathlib import Path

from orch import net, relay, tickets
from orch.errors import Refused
from orch.text import at_word, clean_untrusted

SENT_LOG = ("run", "relay", "sent.jsonl")  # under .orch/, which is not tracked by git
SENT_MAX = 400  # lines kept in the sent log
# ORCH-2157: phone notes filled the 400 lines within a day, so a late reply from a workspace no longer found
# the ticket that asked. Lines to a workspace are kept 30 days on top (at most SENT_PEER_MAX of them).
SENT_PEER_DAYS = 30
SENT_PEER_MAX = 10000  # a size bound only: far above the messages a workspace sends to others in 30 days
SENT_TEXT_MAX = 20000  # a text's own limit on the wire (message.schema.json): the sent log keeps all of it
THREAD_MAX = 500  # newest relay items of one workspace's conversation in Chat (the stored thread's own cap)
MESSAGE_ID = re.compile(r"m_[a-z0-9]{16}")
KINDS = {
    "text": "Message",
    "file": "File",
    "delegate": "Task",
    "start": "Start request",
    "question": "Question",
}


def _idle_notice(idle: list[dict]) -> str:
    """ORCH-4022: the page notice for silent phones and workspaces: no id (the page hides ids, so it
    left empty brackets), no command, and short enough for the view's 200 characters (it was cut mid-word)."""
    first, more = idle[0], len(idle) - 1
    name = first["name"] if len(first["name"]) <= 30 else first["name"][:29].rstrip() + "\u2026"
    when = net.when(first["until"])
    if first["kind"] == "phone":
        word = "browser" if first.get("device") == "browser" else "phone"
        text = (
            f'The {word} "{name}" has had no contact: the relay removes it {when} unless it opens orch. '
            "After that it must be paired again."
        )
    else:
        text = (
            f'The workspace "{name}" has had no contact: the relay unlinks it {when} unless it connects. '
            "After that the admin must link it again."
        )
    tail = (
        (" 1 more is removed soon too." if more == 1 else f" {more} more are removed soon too.")
        if more
        else ""
    )
    return text + tail if len(text + tail) <= 200 else text


def plain(text, limit: int = 120) -> str:
    one = " ".join(clean_untrusted(str(text), limit * 2 + 1).replace("<", "").replace(">", "").split())
    return at_word(one, limit) or "-"


def _size(n) -> str:
    if not isinstance(n, int) or n < 0:
        return ""
    if n < 1024:
        return f"{n} B"
    return f"{n / 1024:.1f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def preview(type_: str, body: dict) -> tuple[str, str]:
    """(one line, extra for the subtitle) of a message body."""
    body = body if isinstance(body, dict) else {}
    if type_ == "file":
        return plain(body.get("name") or "(unnamed file)"), _size(body.get("size"))
    if type_ == "delegate":
        return plain(body.get("title") or body.get("text") or "A task"), ""
    if type_ == "start":
        return plain(body.get("text") or body.get("key") or "Start request"), ""
    return plain(body.get("text") or "-"), ""


AUTO_TEXTS = (
    "Tasks:",
    "Status:",
    "Ticket on your workspace",
    "Seen",
)  # sent logs from before `update` was kept


def is_update(type_: str, line: str, kind) -> bool:
    """True for automatic traffic (a status note, task progress, "Seen"), false for what a person wrote."""
    if type_ != "text":
        return False
    if kind or any(line == t or (t.endswith(":") and line.startswith(t)) for t in AUTO_TEXTS):
        return True
    # the stuck alert and the "Taken back" note are the workspace's own, whatever an old log line says
    return line.startswith("Taken back:") or re.match(r"\S+ is stuck\. ", line) is not None


SHOWN_UPDATES = ("note", "result", "failure")


def shown_update(body) -> bool:
    """ORCH-2519: a note sent to one workspace with `orch relay send --update note` is written for the person:
    it is shown in the conversation in Chat like a plain text, with its title. ORCH-2549: so is a result or a
    failure ("Finished: ...", "Not started: ..."): what became of a handed-over task is read where the task
    is. Every other update kind, a group's notes, a "Seen" and orch's own automatic lines stay automatic."""
    if not isinstance(body, dict) or {"group", "seen"} & set(body):
        return False
    upd = body.get("update")
    text = str(body.get("text") or "").strip()
    return isinstance(upd, dict) and upd.get("kind") in SHOWN_UPDATES and not is_update("text", text, None)


def note_text(body: dict, limit: int) -> str:
    """The words of a shown update note (shown_update): its title on the first line, then the text."""
    text = str(body.get("text") or "")
    upd = body.get("update") or {}
    title = upd.get("title") if upd.get("kind") == "note" else None  # a result says its task itself
    if isinstance(title, str) and title.strip() and title.strip() not in text:
        text = f"{title.strip()}\n{text}"
    return clean_untrusted(text, limit)


def wrote(body) -> str | None:
    """ORCH-2458: who wrote a text another workspace sent, as it says itself (body.via, relay-api.md "Who
    wrote a text"): "person" or "helper"; None when it does not say (an older sender). A display hint only:
    it decides whether Chat folds a long text, nothing else."""
    via = body.get("via") if isinstance(body, dict) else None
    if via == "helper":
        return "helper"
    return "person" if via == tickets.PERSON_VIA else None


def _is_receipt(peer, upd) -> bool:
    """The automatic "Passed on to ..." / "Delivered" text between two workspaces (an ack update)."""
    kind = upd.get("kind") if isinstance(upd, dict) else upd
    return kind == "ack" and str(peer).startswith("ws_")


def _sent_path(root: Path) -> Path | None:
    """.orch/run/relay/sent.jsonl, or None when .orch, run or relay (or the file) is a link."""
    p = root / ".orch"
    for part in SENT_LOG:
        p = p / part
        if p.is_symlink():
            return None
    return p


def record_sent(root: Path, msg: dict) -> None:
    """Remember one message this workspace sent (the relay keeps no history for us). Never fails the send."""
    if msg.get("type") not in KINDS:
        return
    line, extra = preview(msg["type"], msg.get("body"))
    entry = {"id": msg["id"], "to": msg["to"], "type": msg["type"], "at": msg["created_at"], "preview": line}
    if extra:
        entry["extra"] = extra
    if isinstance(msg.get("ticket"), str):
        entry["ticket"] = msg["ticket"][:40]  # ORCH-62: Contacts names the ticket a message was about
    about = (msg.get("body") or {}).get("title") if msg["type"] == "question" else None
    if isinstance(about, str) and about.strip():
        entry["about"] = plain(about, 80)  # the phone's title of it: already cut and value-hidden
    upd = (msg.get("body") or {}).get("update")
    if isinstance(upd, dict) and isinstance(upd.get("kind"), str):
        entry["update"] = upd["kind"][:20]  # an automatic status note, not something a person wrote
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    if (
        msg["type"] in ("text", "file")
        and str(msg["to"]).startswith("ws_")
        and "ticket" in entry
        and not {"update", "group"} & set(body)
    ):
        # ORCH-2348: a text or file of ours to one workspace about a ticket: an answer is looked for (and the
        # person asked when none comes). Never a group copy or a status note, and no line from before this.
        entry["watch"] = True
    if msg["type"] == "text" and str(msg["to"]).startswith("ws_") and not {"update", "group"} & set(body):
        # O-19 step 1 (owner, 28 Nov): the words as they were written. Chat shows a short line of a long
        # message and opens all of it; before, only the first 120 characters of what a helper sent were kept.
        full = clean_untrusted(str(body.get("text") or ""), SENT_TEXT_MAX)
        if len(full) > 120 or "\n" in full.strip():
            entry["text"] = full
        with contextlib.suppress(
            Exception
        ):  # who wrote it: a helper's long text is shown short, a person's as written
            entry["by"] = "helper" if tickets.current_actor().startswith("agent:") else "person"
    if (
        msg["type"] == "text"
        and str(msg["to"]).startswith("ws_")
        and isinstance(upd, dict)
        and upd.get("kind") in SHOWN_UPDATES
        and not {"group", "seen"} & set(body)
        and not is_update("text", line, None)
    ):
        # ORCH-2519: a note sent with `orch relay send --update note` to one workspace is written for the
        # person there: the sender keeps its words too, so the conversation shows it, its title first.
        words = str(body.get("text") or "")
        title = upd.get("title") if upd["kind"] == "note" else None  # a result says its task itself
        if isinstance(title, str) and title.strip() and title.strip() not in words:
            words = f"{title.strip()}\n{words}"
        entry["text"], entry["shown"] = clean_untrusted(words, SENT_TEXT_MAX), True
        with contextlib.suppress(Exception):
            if tickets.current_actor().startswith("agent:"):
                entry["by"] = "helper"
            elif upd["kind"] == "note":  # a result or failure not from a helper is orch's own, never "You"
                entry["by"] = "person"
    if msg["to"] == "phones" and relay.no_phone(root):
        entry["no_phone"] = True  # ORCH-2550: the Relay page says nobody's phone got it
    path = _sent_path(root)
    if path is None:
        return
    try:
        have = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        have.append(json.dumps(entry))
        net.write_atomic(path, ("\n".join(_kept(have)) + "\n").encode("utf-8"), True)
    except OSError:
        pass


def _kept(lines: list[str]) -> list[str]:
    """The last SENT_MAX lines, and before them the lines to a workspace from the last SENT_PEER_DAYS days."""
    older, recent = lines[:-SENT_MAX], lines[-SENT_MAX:]
    cut = dt.datetime.now(dt.UTC) - dt.timedelta(days=SENT_PEER_DAYS)
    keep = []
    for ln in older:
        try:
            e = json.loads(ln)
            at = dt.datetime.fromisoformat(str(e["at"]).replace("Z", "+00:00"))
        except (ValueError, KeyError, TypeError):
            continue
        if str(e.get("to", "")).startswith("ws_") and at.tzinfo is not None and at >= cut:
            keep.append(ln)
    return keep[-SENT_PEER_MAX:] + recent


def link_sent(root: Path, mid: str, ticket: str) -> dict | None:
    """ORCH-3932: give a message we sent (no ticket yet) its ticket afterwards, so an answer to it and every
    later reply find that ticket (relay._sent_ticket). Returns the entry as it is now, or None when the sent
    log has no message `mid` (gone, or never ours). The caller holds relay.lock."""
    path = _sent_path(root)
    if path is None or not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    hit = None
    for i, ln in enumerate(lines):
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("id") == mid and isinstance(e.get("to"), str):
            hit = (i, e)
    if hit is None:
        return None
    i, e = hit
    if e.get("ticket") == ticket:
        return e
    e = {**e, "ticket": ticket[:40], "linked_at": tickets.now()}
    lines[i] = json.dumps(e)
    net.write_atomic(path, ("\n".join(lines) + "\n").encode("utf-8"), True)
    return e


def _sent(root: Path) -> list[dict]:
    out = []
    path = _sent_path(root)
    try:
        lines = path.read_text(encoding="utf-8").splitlines() if path else []
    except OSError:
        return out
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("to"), str) and e.get("type") in KINDS:
            out.append(e)
    return out


def _received(root: Path) -> list[dict]:
    out = []
    for f in (root / ".orch" / "inbox").glob("m_*.json"):
        m = net.read_json(f, None)
        if (
            isinstance(m, dict)
            and m.get("id") == f.stem
            and m.get("type") in KINDS
            and isinstance(m.get("from"), str)
        ):
            out.append(m)
    return out


def _yes(given: list[dict], peer: str, kind: str) -> str | None:
    hits = [g for g in given if g.get("peer") == peer and g.get("kind") == kind]
    if not hits:
        return None
    return "always" if any(g.get("mode", "permanent") == "permanent" for g in hits) else "once"


def _peers(root: Path) -> list[dict]:
    d = relay._read_dir(root)
    rows = []
    a = relay.allows(root)
    live = relay.live_given(root)  # an Always taken back no longer shows as Yes
    for kind, label in (("workspaces", "Workspace"), ("phones", "Your phone")):
        for w in d.get(kind, []):
            if not isinstance(w, dict) or not isinstance(w.get("id"), str):
                continue
            pid, name = w["id"], plain(w.get("name") or w["id"], 60)
            detail = [{"label": "Messages and files", "value": "Yes"}]
            pills: list[
                dict
            ] = []  # "Messages and files" is plain text in the subtitle, not a pill that looks like a button
            if kind == "workspaces":
                mine = _yes(a["received"], pid, "delegate"), _yes(a["received"], pid, "start")
                theirs = _yes(live, pid, "delegate"), _yes(live, pid, "start")
                detail += [
                    {"label": "You may give them tasks", "value": "Yes" if mine[0] else "Not yet"},
                    {"label": "You may start their work", "value": "Yes" if mine[1] else "Not yet"},
                    {
                        "label": "They may give you tasks",
                        "value": f"Yes ({theirs[0]})" if theirs[0] else "Ask each time",
                    },
                    {
                        "label": "They may start your work",
                        "value": f"Yes ({theirs[1]})" if theirs[1] else "Ask each time",
                    },
                ]
                pills += ([{"label": "Give tasks", "tone": "good"}] if mine[0] else []) + (
                    [{"label": "Start work", "tone": "good"}] if mine[1] else []
                )
            else:  # a paired phone may do all three
                pills += [{"label": "Give tasks", "tone": "good"}, {"label": "Start work", "tone": "good"}]
            if w.get("description"):
                detail.append({"label": "About", "value": plain(w["description"], 200)})
            rows.append(
                {
                    "title": name,
                    "subtitle": f"{label} · messages and files",
                    "chips": pills,
                    "detail": detail,
                    "actions": [
                        {
                            "label": "Send a message",
                            "action": {"op": "message.send", "args": {"workspace": pid}},
                        }
                    ],
                }
            )
    return rows


TRUST_STATES = ("new_key", "changed", "not_accepted", "not_valid", "withdrawn", "accepted")


def _trust_block(root: Path) -> dict | None:
    """Message keys (ORCH-1203): this workspace's own fingerprint and every contact's fingerprint and
    state, for the Contacts page's `contacts` block. The page says the words; this gives only checked
    values. None while message keys are not on this computer (the page then looks as before)."""
    try:
        from orch import msgtrust, signkey
    except ImportError:
        return None
    try:  # an odd trust store or key file hides this block, never the whole Contacts page
        items = msgtrust.contacts(root)
        me = msgtrust.own_id(root)
    except Exception:  # noqa: BLE001
        return None
    own = None
    try:
        raw = signkey.public_key(root)
        if raw:
            from orch import config

            name = config.workspace_name(root) or relay._shown_name(root, me, root.resolve().name)
            own = {"name": plain(name, 60), "fingerprint": signkey.fingerprint(raw)}
    except Exception:  # noqa: BLE001
        own = None
    rows = []
    for c in items:
        state = str(c.get("state") or "")
        if state not in TRUST_STATES or not c.get("fingerprint"):
            continue
        row = {
            "id": c["id"],
            "name": plain(c.get("name") or "", 60),
            "kind": "phone" if c.get("kind") == "phone" else "workspace",
            "state": state,
            "fingerprint": str(c["fingerprint"]),
            "held": int(c.get("held") or 0),
        }
        if not row["name"] or row["name"] == c["id"]:  # no longer listed on the relay: never a raw id
            row["name"] = "Unlisted phone" if row["kind"] == "phone" else "Unlisted workspace"
        relay_name = plain(c.get("relay_name") or "", 60)
        if relay_name == c["id"]:
            relay_name = ""
        if relay_name and relay_name != row["name"]:
            row["relay_name"] = relay_name
        old = c.get("accepted_fingerprint")
        if old and old != row["fingerprint"]:  # any state: a swapped key is always shown (review, ORCH-1203)
            row["old_fingerprint"] = str(old)
        if state == "not_valid":
            row["refused"] = int(c.get("not_valid") or 0)
        for k in ("accepted_at", "withdrawn_at"):
            if c.get(k):
                row[k] = str(c[k])[:40]
        rows.append(row)
    if not rows and not own:
        return None
    rows.sort(key=lambda r: (TRUST_STATES.index(r["state"]), r["name"].lower()))
    out: dict = {"type": "contacts", "title": "Contacts", "items": rows[:200]}
    if own:
        out["own"] = own
    return out


def _arg(name: str) -> str:
    """A name as one shell word in a hint (quoted when it has spaces)."""
    name = plain(name, 60)
    return f'"{name}"' if any(c in name for c in " '") else name


def _stamp(iso) -> str:
    return net.when(iso) if isinstance(iso, str) else ""


def _about(root: Path, ticket, about) -> str:
    """ORCH-62: what a sent message was about, "ORCH-23 Services: ..." (the key from the local ticket, the
    title the phone was shown); "" for a message about no ticket (and for old log lines)."""
    key = ""
    if isinstance(ticket, str) and ticket:
        with contextlib.suppress(Refused, ValueError, KeyError, OSError):
            key = str(tickets.load(root, ticket).get("key") or "")
    title = plain(about, 80) if isinstance(about, str) and about.strip() else ""
    return " ".join(x for x in (key, title) if x)


def fold(rows: list[tuple[str, dict, tuple]]) -> list[tuple[str, dict]]:
    """ORCH-62: the same message sent again and again (the same words to the same place) is ONE row, the
    newest, with "N times" (rows come newest first)."""
    out: list[tuple[str, dict]] = []
    seen: dict[tuple, list] = {}
    for at, item, key in rows:
        if key in seen:
            seen[key][1] += 1
            continue
        seen[key] = [item, 1]
        out.append((at, item))
    for item, n in seen.values():
        if n > 1:
            item["subtitle"] = plain(f"{item.get('subtitle', '-')} · {n} times", 200)
    return out


def _pickup_state(root: Path, item: dict, m: dict, rec: dict | None, handled: bool) -> None:
    """#2051: a text from another workspace says where it went and which helper run took it. A file
    (ORCH-1762) keeps its name chip first."""
    keep = list(item.get("chips") or []) if m.get("type") == "file" else []
    if rec is None:
        if not handled and relay.is_peer_message(root, m):
            item["chips"] = [*keep, {"label": "Not picked up yet", "tone": "warn"}]
        return
    where = "Chat" if rec.get("general") else _about(root, rec.get("ticket"), None) or "a ticket"
    if rec.get("run"):
        run = f"Run {plain(rec['run'], 40)}, started {_stamp(rec.get('started_at')) or '-'}"
    elif rec.get("not_started"):
        run = f"No helper started: {plain(rec['not_started'], 120)}"
    elif rec.get("hold"):
        run = "Waits for your OK"
    else:
        run = "Waits for a helper"
    item["chips"] = [*keep, {"label": plain(f"Picked up · {where}", 40), "tone": "good"}]
    item["detail"] = [
        {"label": "Passed to", "value": plain(where, 120)},
        {"label": "Helper", "value": run},
    ]


def _question_state(root: Path, entry: dict) -> str:
    """Answered or Taken back once the ticket has moved on from the question, else empty (stays Question)."""
    rec = net.read_json(relay._asked_path(root), {}).get(entry.get("id"))
    if not isinstance(rec, dict) or not isinstance(rec.get("ticket"), str):
        return ""
    with contextlib.suppress(Refused, OSError, ValueError):
        for q in tickets.load(root, rec["ticket"]).get("questions") or []:
            if isinstance(q, dict) and q.get("id") == rec.get("question_id"):
                if q.get("answer") is not None:
                    return "Answered"
                return "Taken back" if isinstance(q.get("taken_back"), dict) else ""
    return ""


ANSWERED = "Answered"  # ORCH-3017: a reply of theirs names our message (reply_to)
TASK_ASKS = "Asks your helper to work on it. You decide here whether it may."


def _task_tickets(root: Path) -> dict[str, dict]:
    """Message id of a received task -> the ticket it became (ext.relay.message), else the ticket that asks
    whether it may (ext.relay.allow_message)."""
    out: dict[str, dict] = {}
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        for t in tickets.list_all(root, ext="relay"):
            r = (t.get("ext") or {}).get("relay")
            if not isinstance(r, dict):
                continue
            if isinstance(r.get("message"), str) and r.get("origin") != "phone":
                out[r["message"]] = t
            elif isinstance(r.get("allow_message"), str):
                out.setdefault(r["allow_message"], t)
    return out


def _got_task_state(root: Path, m: dict, t: dict | None, declined: dict) -> tuple[str, dict | None]:
    """ORCH-2549: what became of a task another workspace handed over, from the ticket it became here: the
    line under its title and its state, in the sender's own words (Allowed, Not started, Finished, Declined).
    While the person has not decided it stays the question it is."""
    mid = str(m["id"])
    r = (t.get("ext") or {}).get("relay") if t else None
    if not t or not isinstance(r, dict) or r.get("message") != mid:
        if mid in declined or (t and t.get("status") == "dropped"):
            return "You declined it. Nothing was started.", {"label": relay.DECLINED, "tone": "warn"}
        return TASK_ASKS, None
    key = plain(str(t.get("key") or ""), 40)
    as_ = f" as {key}" if key else ""
    if t.get("status") in ("review", "done"):
        sent = isinstance(r.get("result_sent"), str) and r["result_sent"] != "not sent"
        back = f" The result went back to {relay.name_of(root, m['from'])}." if sent else ""
        return plain(f"Your helper worked on it{as_}.{back}", 200), {"label": relay.FINISHED, "tone": "good"}
    if relay._helper_not_started(t):
        return (
            plain(f"Your helper could not start{' on ' + key if key else ''}. Start it again there.", 200),
            {"label": relay.NOT_STARTED, "tone": "warn"},
        )
    if t.get("status") == "dropped":
        return plain(f"Put aside here{as_}.", 200), None
    return plain(f"Your helper works on it{as_}.", 200), {"label": relay.ALLOWED, "tone": "good"}


def _peer_items(
    root: Path, received: list[dict], sent: list[dict], picked: dict, handled
) -> dict[str, list[tuple[str, dict]]]:
    """Everything said with each workspace, as (time, item) pairs: a text, a file or a handed-over task, from
    `you` or `them`. What a message says about itself comes from what this workspace already records: still in
    the outbox is "Not sent yet"; sent is "Sent"; a task they must allow first is "Waiting for <Name>".
    ORCH-2348: once the other workspace's orch said so, "Delivered" or "Passed on to <ticket>"; "No answer for
    N days" when nothing came back; "Declined" when their person declined a task (ORCH-2189). `full` is the
    text as it was written (O-19); `text` its one line."""
    waiting: dict[str, list[dict]] = {}
    for m in relay.outbox_list(root):
        waiting.setdefault(str(m.get("to")), []).append(m)
    allowed = relay.allows(root)["received"]
    receipts = relay.receipts(root)
    got, got_declined = receipts["got"], receipts["declined"]
    silent: dict[str, int] = {}
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        silent = {e["id"]: e["days"] for e in relay.no_answer(root)}
    by_peer: dict[str, list[tuple[str, dict]]] = {}
    became: dict[str, dict] | None = None  # the tickets received tasks became, read once and only when needed
    # ORCH-3017: (their workspace, our message) -> the first text or file of theirs that answers it (reply_to)
    answers: dict[tuple[str, str], tuple[str, str]] = {}

    def add(peer: str, at: str, item: dict) -> None:
        by_peer.setdefault(peer, []).append((at, item))

    for m in received:
        line, extra = preview(m["type"], m.get("body"))
        body = m.get("body") if isinstance(m.get("body"), dict) else {}
        note = shown_update(body)
        if is_update(m["type"], line, body.get("update")) and not note:
            continue
        at = str(m.get("created_at") or "")
        item: dict = {"id": str(m["id"]), "who": "them", "at": _stamp(at) or "-"}
        rto = m.get("reply_to")
        if m["type"] in ("text", "file") and not note and isinstance(rto, str) and MESSAGE_ID.fullmatch(rto):
            item["reply_to"] = rto  # what it answers (the conversation links the two)
            key = (str(m["from"]), rto)
            if key not in answers or at < answers[key][1]:
                answers[key] = (str(m["id"]), at)
        if note and body["update"]["kind"] != "note":
            item["auto"] = True  # a result or failure: in the conversation, not one more row of the log
        if m["type"] == "file":
            item["file"] = {"name": line, **({"size": extra} if extra else {})}
        elif m["type"] in ("delegate", "start"):
            if became is None:
                became = _task_tickets(root)
            words, state = _got_task_state(root, m, became.get(str(m["id"])), got_declined)
            item["task"] = {"title": line, "note": words}
            if state:
                item["state"] = state
        else:
            item["text"] = line
            if note:
                item["full"] = note_text(body, SENT_TEXT_MAX)
            else:
                item["full"] = clean_untrusted(str(body.get("text") or ""), SENT_TEXT_MAX)
                if who := wrote(body):
                    item["wrote"] = who
        if m["type"] in ("text", "file"):  # where orch passed it on (#2051)
            tmp: dict = {}
            _pickup_state(root, tmp, m, picked.get(m["id"]), m["id"] in handled)
            if tmp.get("chips"):
                item["note"] = tmp["chips"][-1]["label"]
            if tmp.get("detail"):  # passed to which ticket, taken by which helper run
                item["detail"] = tmp["detail"]
        add(m["from"], at, item)
    read_at: dict[str, str] = {}
    for e in sent:
        line = plain(e.get("preview") or "-")
        if is_update(e["type"], line, e.get("update")) and e.get("shown") is not True:  # ORCH-2519: a note
            continue
        at = str(e.get("at") or "")
        item = {"id": str(e["id"]), "who": "you", "at": _stamp(at) or "-"}
        if e.get("update") in ("result", "failure"):
            item["auto"] = True
        pid = e["to"]
        name = relay.name_of(root, pid)
        if e["type"] == "file":
            item["file"] = {"name": line, **({"size": str(e["extra"])} if e.get("extra") else {})}
        elif e["type"] in ("delegate", "start"):
            task = {"title": line}
            key = _about(root, e.get("ticket"), None)
            if key:
                task["from"] = key
            item["task"] = task
        else:
            item["text"] = line
            # a line from before the whole text was kept has only its first 120 characters
            item["full"] = e["text"] if isinstance(e.get("text"), str) else line
            if not isinstance(e.get("text"), str) and line.endswith("…"):
                item["cut"] = True
        if e.get("by") in ("helper", "person"):
            item["by"] = e["by"]
        unsent = any(w.get("id") == e["id"] for w in waiting.get(pid, []))
        words = e["type"] in ("text", "file")
        answer = answers.get((pid, str(e["id"]))) if words else None
        if pid not in read_at:
            read_at[pid] = relay.read_by(root, pid) if str(pid).startswith("ws_") else ""
        if label := relay.receipt_label(got.get(e["id"])):
            if words and (answer or (read_at[pid] and at <= read_at[pid])):
                # where it went stays, under Read or Answered
                item["detail"] = [{"label": "Delivered", "value": label}]
        if unsent:
            item["state"] = {"label": "Not sent yet", "tone": "warn"}
        elif (got.get(e["id"]) or {}).get("state") == "declined":  # ORCH-2189: their person said no
            item["state"] = {"label": relay.DECLINED, "tone": "warn"}
        elif (st := (got.get(e["id"]) or {}).get("state")) in ("allowed", "failed", "result"):
            # ORCH-2530: their person allowed the task, their helper could not start, or the result came back
            item["state"] = {
                "label": relay.receipt_label(got[e["id"]]),
                "tone": "warn" if st == "failed" else "good",
            }
        elif answer:  # ORCH-3017: their reply names this message; the conversation links to it
            item["state"] = {"label": ANSWERED, "tone": "good"}
            item["answer"] = answer[0]
        elif words and read_at[pid] and at <= read_at[pid]:  # their person read up to here (or later)
            item["state"] = {"label": relay.READ, "tone": "good"}
        elif e["type"] in ("delegate", "start") and not _yes(allowed, pid, e["type"]):
            item["state"] = {"label": plain(f"Waiting for {name}", 40), "tone": "warn"}
        elif e["id"] in silent:  # ORCH-2348: the person was asked about it on the ticket
            item["state"] = {"label": f"No answer for {silent[e['id']]} days", "tone": "warn"}
        elif label := relay.receipt_label(got.get(e["id"])):
            item["state"] = {"label": label, "tone": "good"}  # what the other workspace's orch said
        else:
            item["state"] = {"label": "Sent", "tone": "good"}
        add(pid, at, item)
    return by_peer


def thread(root: Path, ws: str) -> list[dict]:
    """O-26 (owner, 28 Nov): what was said with one workspace over the relay, oldest first, for its
    conversation in Chat (chat.dm_conversation): texts, files and handed-over tasks, each {id, at, by,
    text | file | task, status?, note?, detail?, wrote?}. `by` is the workspace's id for theirs (`wrote`:
    "person" or "helper" when their text says who wrote it, ORCH-2458); for ours "helper" or "person" when the
    sent log says who wrote it, else "workspace". `text` is all of it, `cut: true` when only
    its start was kept. Local files only, nothing is written."""
    picked = {r["id"]: r for r in relay.pickups(root)}
    handled = relay.seen(root, strict=False)
    pairs = _peer_items(root, _received(root), _sent(root), picked, handled).get(ws, [])
    out = []
    for at, it in sorted(pairs, key=lambda x: x[0])[-THREAD_MAX:]:
        row: dict = {
            "id": it["id"],
            "at": at,
            "by": ws if it["who"] == "them" else it.get("by") or "workspace",
        }
        if "full" in it:
            row["text"] = it["full"]
            if it.get("cut"):
                row["cut"] = True
        for k in ("file", "task", "note", "detail", "wrote", "answer", "reply_to"):
            if k in it:
                row[k] = it[k]
        if "state" in it:
            row["status"] = it["state"]
        out.append(row)
    return out


def _log_rows(root: Path, by_peer: dict) -> list[tuple[str, dict, tuple]]:
    """The Relay page's log of what went to and came from other workspaces: one short row per message with
    its delivery state. A text opens in full on a click (W-055): the row links to it in its conversation in
    Chat, where the conversations live since O-26."""
    rows = []
    for pid, pairs in by_peer.items():
        if not str(pid).startswith("ws_"):
            continue
        name = relay.name_of(root, pid)
        for at, it in pairs:
            if it.get("auto"):
                continue  # a result or failure (ORCH-2549): the task's own row says it
            title = f"{name} → you" if it["who"] == "them" else f"you → {name}"
            item: dict = {"title": plain(title, 200)}
            chips: list[dict] = []
            if "file" in it:
                line, kind = it["file"]["name"], "file"
                size = it["file"].get("size")
                item["subtitle"] = it["at"]
                chips.append({"label": plain(f"{line} · {size}" if size else line, 40)})
            else:
                line = it["task"]["title"] if "task" in it else it.get("text") or "-"
                kind = "task" if "task" in it else "text"
                item["subtitle"] = plain(" · ".join(x for x in (it["at"], line) if x and x != "-"), 200)
                if kind == "task":
                    chips.append({"label": KINDS["delegate"]})
            if "state" in it:
                chips.append(it["state"])
                if it["state"].get("label") in (relay.READ, ANSWERED):  # ORCH-3017: where it went stays shown
                    went = [d["value"] for d in it.get("detail") or [] if d.get("label") == "Delivered"]
                    if went:
                        chips.append({"label": plain(went[0], 40), "tone": "good"})
            if "note" in it:
                tone = "good" if it["note"].startswith("Picked up") else "warn"
                chips.append({"label": plain(it["note"], 40), "tone": tone})
            if chips:
                item["chips"] = chips
            if kind == "text" and _DM_PEER.fullmatch(pid) and MESSAGE_ID.fullmatch(it["id"]):
                item["link"] = f"app:chat/{pid}/{it['id']}"
            rows.append((at, item, (title, it["who"], kind, line)))
    return rows


_DM_PEER = re.compile(r"ws_[a-z0-9]{10}")


def view(root: Path) -> dict:
    now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    out: dict = {"schema": "orch.addon-view/1", "generated_at": now, "blocks": []}
    try:
        net.load_service(root, "relay")
    except Refused:
        # D5 (26 Nov): what happened and what to do, one button to the place that connects it (the dashboard
        # draws the header link as the notice's button); RP8: the page says Relay.
        out["notice"] = "Relay is not connected yet. Paste the text from your admin to connect it."
        out["notice_tone"] = "warn"
        out["header"] = {"link": {"label": "Connect Relay", "to": "app:settings/phone"}}
        out["blocks"] += [
            {
                "type": "list",
                "title": "Recent messages",
                "span": "half",
                "items": [],
                "empty": {
                    "title": "No messages yet",
                    "text": "Messages to and from other workspaces show here once Relay is connected.",
                },
            },
            {
                "type": "list",
                "title": "Workspaces",
                "span": "half",
                "count": 0,
                "items": [],
                "empty": {
                    "title": "No workspaces yet",
                    "text": "The workspaces your admin connects to you show here once Relay is connected.",
                },
            },
        ]
        return out
    with contextlib.suppress(Exception):  # the admin's settings changed: pick them up now
        relay.auto_refresh(root)
    relay.send_waiting(root)  # ORCH-2312: the open page sends what waits; no `orch relay` command needed
    peers = _peers(root)
    waiting = len(relay.outbox_list(root))
    if waiting:
        s = "s" if waiting != 1 else ""
        problem = relay.outbox_problem(root)
        out["notice"] = (
            f"{waiting} message{s} {'waits' if waiting == 1 else 'wait'} to be sent: {problem}"
            if problem
            else f"The relay can't be reached. You can keep writing. {waiting} message{s} "
            + (
                "waits here and goes out by itself."
                if waiting == 1
                else "wait here and go out by themselves."
            )
            + " Nothing is lost."
        )
        out["notice_tone"] = "warn"
        out["header"] = {"status": {"label": "Waiting to send", "tone": "warn"}}
        out["button"] = {"label": "Try now", "action": {"op": "addon.refresh"}}
    elif idle := relay.idle_notices(root):  # ORCH-2798: a phone or workspace is removed soon for silence
        out["notice"] = _idle_notice(idle)
        out["notice_tone"] = "warn"
        out["header"] = {"status": {"label": "Connected", "tone": "good"}}
    else:
        out["notice"] = "Connected. Write to the workspaces your admin connected."
        out["notice_tone"] = "good"  # the page shows the pill instead of a banner for this one
        out["header"] = {"status": {"label": "Connected", "tone": "good"}}
    rows: list[tuple[str, dict, tuple]] = []

    updates: list[tuple[str, dict, tuple]] = []

    def row(
        at: str,
        who: str,
        arrow: str,
        type_: str,
        line: str,
        extra: str,
        to_phones: bool = False,
        auto: bool = False,
        about: str = "",
        state: str = "",
    ) -> tuple[str, dict, tuple]:
        if auto and re.fullmatch(r"Tasks:\s*-?", line):
            line = "No tasks yet"  # an empty task list is said in words, never as a bare "Tasks:"
        if arrow == "in":
            title = f"{who} → you"
        elif to_phones and about:  # the workspace's own note: lead with the ticket, not with who sent it
            title, about = about, ""
        elif (
            to_phones
        ):  # the workspace's own updates ("Ready for your review"), not something the person typed
            title = "Helper → your phone"
        else:
            title = f"you → {who}"
        if about and not (re.match(r"[A-Z]+-\d+ ?", about) and line.startswith(about.split(" ", 1)[0])):
            # never "ORCH-261: ORCH-261 is stuck"
            line = f"{about}: {line}"
        item: dict = {"title": plain(title, 200)}
        if type_ == "file":
            item["subtitle"] = _stamp(at) or "-"
            item["chips"] = [{"label": plain(f"{line} · {extra}" if extra else line, 40)}]
        else:
            item["subtitle"] = plain(" · ".join(x for x in (_stamp(at), line) if x), 200)
            if type_ != "text":
                item["chips"] = [{"label": state or KINDS[type_]}]
        return at, item, (title, arrow, type_, line, extra)

    picked = {r["id"]: r for r in relay.pickups(root)}
    handled = relay.seen(root, strict=False)
    got, gave = _received(root), _sent(root)
    # O-26: the conversations with workspaces are in Chat; this page keeps the connection, who is connected
    # and a short log of what was sent and received
    rows += _log_rows(root, _peer_items(root, got, gave, picked, handled))
    for m in got:
        line, extra = preview(m["type"], m.get("body"))
        upd = (m.get("body") or {}).get("update") if isinstance(m.get("body"), dict) else None
        auto = is_update(m["type"], line, upd)
        if not auto and str(m["from"]).startswith("ws_"):
            continue  # in the log rows above
        if _is_receipt(m["from"], upd):
            continue  # said on the message it is about (ORCH-2348), not once more as an update
        r = row(
            str(m.get("created_at") or ""),
            relay.name_of(root, m["from"]),
            "in",
            m["type"],
            line,
            extra,
            auto=auto,
        )
        if not auto:
            _pickup_state(root, r[1], m, picked.get(m["id"]), m["id"] in handled)
        (updates if auto else rows).append(r)
    for e in gave:
        line = plain(e.get("preview") or "-")
        auto = is_update(e["type"], line, e.get("update"))
        if not auto and str(e["to"]).startswith("ws_"):
            continue
        if _is_receipt(e["to"], e.get("update")):
            continue  # the receipt orch gave by itself: nothing a person needs to read
        settled = _question_state(root, e) if e["type"] == "question" else ""
        r = row(
            str(e.get("at") or ""),
            relay.name_of(root, e["to"]),
            "out",
            e["type"],
            line,
            str(e.get("extra") or ""),
            e["to"] == "phones",
            auto,
            _about(root, e.get("ticket"), e.get("about")),
            settled,
        )
        if e.get("no_phone") is True and not auto and not settled:
            # ORCH-2550: said where the person looks, with the step (not on a question answered elsewhere)
            r[1]["chips"] = [*r[1].get("chips", []), {"label": relay.NO_PHONE_CHIP, "tone": "warn"}]
            what = "question" if e["type"] == "question" else "message"
            r[1]["detail"] = [{"label": "Not on a phone", "value": relay.NO_PHONE.format(what)}]
        (updates if auto else rows).append(r)
    rows.sort(key=lambda r: r[0], reverse=True)
    updates.sort(key=lambda r: r[0], reverse=True)
    rows = fold(rows)
    updates = fold(updates)  # one note per ticket and wording, the newest
    shown = [r for _, r in rows[:20]]
    if updates:  # one quiet row at the end: the automatic notes stay behind a click
        shown.append(
            {
                "title": plain(f"Show updates ({len(updates)})", 60),
                "subtitle": "Status changes and progress notes",
                "detail": [
                    {"label": plain(it.get("subtitle", "-").split(" · ")[0], 30), "value": it["title"]}
                    if " · " not in it.get("subtitle", "")
                    else {
                        "label": plain(it["subtitle"].split(" · ", 1)[0], 30),
                        "value": plain(f"{it['title']}: {it['subtitle'].split(' · ', 1)[1]}", 200),
                    }
                    for _, it in updates[:12]
                ],
            }
        )
    trust = _trust_block(root)
    if trust:
        out["blocks"].append(trust)
    if peers:
        out["header"]["link"] = {"label": "Open Chat", "to": "app:chat"}  # where the conversations are
    out["blocks"].append(
        {
            "type": "list",
            "title": "Recent messages",
            **({"meta": "Open a message to read all of it"} if any("link" in r for r in shown) else {}),
            "span": "half",
            "items": shown,
            "more": max(0, len(rows) - 20),
            "empty": {
                "title": "No messages yet",
                "text": (
                    "Send one from the phone or from another workspace."
                    if peers
                    else "Your admin chooses who you can write to. Nothing to do until then."
                ),
                "button": {"label": "Open Relay settings", "to": "app:settings/phone"},
            },
        }
    )
    # phones sit in the same list: its title says so (report r-1130-1253-ws-6)
    phones = any(p["subtitle"].startswith("Your phone") for p in peers)
    out["blocks"].append(
        {
            "type": "list",
            "title": "Workspaces and phones" if phones else "Workspaces",
            "span": "half",
            "count": len(peers),
            "items": peers[:50],
            "empty": {
                "title": "No workspaces yet",
                "text": "Your admin chooses who you can write to.",
                "link": {"label": "Open Relay settings", "to": "app:settings/phone"},
            },
        }
    )
    return out


NEW_CONTACT_DAYS = 3


def needs(root: Path, now: dt.datetime | None = None) -> list[dict]:
    """Home rows (contracts/needs.schema.json) for a workspace the admin paired and this one took in on its
    first message (RP3 A): one quiet line each, for three days; OK puts it off for the day. No network."""
    from orch import msgtrust

    now = now or dt.datetime.now(dt.UTC)
    rows = []
    try:
        known = msgtrust.contacts(root)
    except Refused:  # turned on but not connected to a relay yet: nobody new, and nothing wrong to say
        return []
    for c in known:
        if c.get("kind") == "phone" and c.get("state") == "changed":
            name = plain(c.get("name") or "Your device", 60)
            rows.append(
                {
                    "id": f"relay:device-key:{c['id']}",
                    "source": "relay",
                    "kind": "relay:device-key",
                    "ticket": None,
                    "title": f"Check {name} in Contacts",
                    "text": f"{name} paired again and cannot answer yet. Open Relay, Contacts to accept it.",
                    "tone": "warn",
                    "since": c.get("accepted_at") or now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "actions": [{"label": "Later", "later": True}],
                }
            )
            continue
        if (
            c.get("kind") != "workspace"
            or c.get("accepted_by") != "relay-pairing"
            or c.get("state") != "accepted"
        ):
            continue
        try:
            since = dt.datetime.fromisoformat(str(c.get("accepted_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if since.tzinfo is None or not dt.timedelta(0) <= now - since <= dt.timedelta(days=NEW_CONTACT_DAYS):
            continue
        name = plain(c.get("name") or "Another workspace", 60)
        rows.append(
            {
                "id": f"relay:new-contact:{c['id']}",
                "source": "relay",
                "kind": "relay:new-contact",
                "ticket": None,
                "title": f"New contact: {name}",
                "text": f"New contact: {name}, connected by your admin. Their messages are in Chat.",
                "tone": "warn",
                "since": since.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "actions": [{"label": "OK", "later": True}],
            }
        )
    return rows
