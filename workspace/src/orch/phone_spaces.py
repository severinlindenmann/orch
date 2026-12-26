"""Spaces on the phone (ORCH-4228, relay-api.md "Spaces on the phone").

Two parts, both only while the relay is on and a phone is paired:

- The list: `PUT /v1/me/spaces` with each open Space's name, icon, goal, end date, counts and the ticket id of
  its chat. The relay hands it only to the phones that have this workspace on their list. Sent from the inbox
  pull when it changed (`sync`), as the Start tab's pins are (phone_pins).
- The chat: the lead helper's hidden ticket is a ticket chat like any other. The phone opens it with Load on
  open and writes to it with a normal ticket text; `view` builds the page: what the person wrote, what the
  lead said, and the report lines. For a day after a phone opened one, `sync_chats` sends the page again
  when it changed.

Never a to-do, a note, a file or a step: the list has no field for them and the page's lists stay empty. Every
text goes through the phone scrub and the value hider; without a hider nothing is sent (fail closed)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
from pathlib import Path

from orch import history, net, runs, session_history, spacelead, spaces, ticketindex, tickets
from orch.errors import Refused

MAX = 30  # Spaces on the list (the relay's limit), the newest
LINES = 30  # chat lines of a page (message.schema.json history_tail)
LINE_MAX = 1000
RETRY_S = 600  # after a failed send the list waits this long
FOLLOW_S = 24 * 3600  # how long a chat a phone opened is kept up to date there
LEAD = "Lead helper"
FINISHED = "This Space is finished. Open it again in the dashboard to go on."
# the relay refuses these in a line (phonespaces.rs `hidden`)
_HIDDEN = re.compile(
    r"[\x00-\x1f\x7f-\x9f\xad\u034f\u061c\u115f\u1160\u180e\u200b\u200e\u200f\u2028-\u202e\u2060-\u2069\u3164\ufeff"
    r"\U000e0000-\U000e007f]"
)
_FROM_PHONE = re.compile(r"From ([^:\n]{1,100}): ")  # how relay._describe starts a phone's text
_SECONDS = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(?:Z|\+00:00)")


def _state_path(root: Path) -> Path:
    return root / ".orch" / "run" / "spaces-push.json"


def _phones(root: Path) -> set[str]:
    """The paired phones, without one the people list cut off (the relay's list may still name it for a
    while). A damaged people list: none."""
    from orch import people, relay

    if not (net.secrets_dir(root) / "relay.json").is_file():
        return set()
    rows = relay._read_dir(root).get("phones", [])
    try:
        doc = people.load(root) or {}
    except Refused:
        return set()
    cut = {d.get("id") for d in doc.get("devices") or [] if isinstance(d, dict) and d.get("cut_at")}
    ids = {p["id"] for p in rows if isinstance(p, dict) and str(p.get("id", "")).startswith("ph_")}
    return ids - cut


def _hider(root: Path):
    from orch import phone_results

    h = phone_results.value_hider(root)
    if h is None:
        raise Refused("The saved keys cannot be read, so no Space text leaves this computer.")
    return h


def _one_line(text, n: int, h) -> str:
    from orch import phone_view

    return " ".join(_HIDDEN.sub(" ", phone_view._clip(str(text or ""), n, h)).split())


def _clean(value, clean) -> str | None:
    """An icon or end date as `spaces` allows it, else none: a bad one never holds up the other Spaces."""
    try:
        v = clean(value)
        return None if v is None or _HIDDEN.search(v) else v
    except (Refused, ValueError, TypeError, AttributeError):
        return None


# ---- the list ----------------------------------------------------------------------------------------------


def items(root: Path) -> list[dict]:
    """The open Spaces as the relay takes them, the newest MAX, oldest first."""
    open_ = spaces.list_all(root, include_finished=False)[-MAX:]
    if not open_:
        return []
    h = _hider(root)
    rows: dict[str, list[dict]] = {}
    for r in ticketindex.rows(root):
        if r.get("space"):
            rows.setdefault(r["space"], []).append(r)
    out = []
    for sp in open_:
        mine, todos = rows.get(sp["id"], []), sp.get("todos") or []
        todos = [d for d in todos if d.get("proposed") is not True]
        still = [r for r in mine if r.get("status") not in tickets.CLOSED]
        ticked = sum(1 for d in todos if d.get("done"))
        item = {
            "id": sp["id"],
            "name": _one_line(sp.get("name"), 80, h) or "Space",
            "open": len(still) + len(todos) - ticked,
            "done": len(mine) - len(still) + ticked,
            "working": sum(1 for r in still if runs.snapshot(root, r["id"]).held),
            # the chat exists from now on, so the person can write first (a lead is only started by a message)
            "chat": spacelead.ensure(root, sp["id"], spacelead.BY),
        }
        if icon := _clean(sp.get("icon"), spaces.clean_icon):
            item["icon"] = icon
        if goal := _one_line(sp.get("goal"), 300, h):
            item["goal"] = goal
        if ends := _clean(sp.get("ends"), spaces.clean_ends):
            item["ends"] = ends
        if not _sendable(root, item):  # it looks like a key: only this text stays here, the others go
            item.pop("goal", None)
            if not _sendable(root, item):
                item["name"] = "Space"
        out.append(item)
    return out


def _sendable(root: Path, item: dict) -> bool:
    from orch import relay

    try:
        relay.scan_outgoing(root, item)
    except Refused:
        return False
    return True


def sync(root: Path) -> bool | None:
    """From each inbox pull: send the list when it differs from the last one the relay took. An empty list
    goes only to clear one sent before. After a failure (an older relay has no such address) it waits RETRY_S.
    None when nothing had to go; never raises."""
    try:
        if not _phones(root):
            return None
        state = net.read_json(_state_path(root), {})
        state = state if isinstance(state, dict) else {}
        tried = state.get("tried")
        if isinstance(tried, (int, float)) and 0 <= time.time() - tried < RETRY_S:
            return None
        rows = items(root)
        sha = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
        if state.get("sha") == sha or (not rows and not state.get("sha")):
            return None
        return _put(root, rows, sha, state)
    except Exception:  # noqa: BLE001 - the phone's list never breaks an inbox pull
        return None


def _put(root: Path, rows: list[dict], sha: str, state: dict) -> bool:
    from orch import relay

    ok = False
    try:
        relay.scan_outgoing(root, {"items": rows})
        cfg = net.load_service(root, "relay")
        net.call_json(
            "PUT",
            cfg["url"] + "/v1/me/spaces",
            net.auth_headers(cfg),
            {"items": rows},
            timeout=5,
            retry=False,
        )
        ok = True
    except Refused as e:
        if (
            "tried" not in state and getattr(e, "status", None) != 404
        ):  # one line per streak; 404: older relay
            relay.log_send_failure(root, "Spaces to the phones", e)
    # `sha` stays the list the relay has: a list that failed is not taken for sent
    new = {"sha": sha} if ok else {**state, "tried": int(time.time())}
    net.write_json(_state_path(root), new)
    return ok


# ---- the chat ----------------------------------------------------------------------------------------------


def lead_space(root: Path, ticket) -> dict | None:
    """The open Space this ticket is the lead chat of, else None."""
    if not spacelead.is_lead(ticket):
        return None
    try:
        sp = spaces.load(root, str(ticket.get("space") or ""))
    except Refused:
        return None
    return None if sp.get("finished_at") else sp


def _session(ticket: dict) -> dict | None:
    """The session in use: the newest one the lead's ticket remembers."""
    known = [s for s in ticket.get("sessions") or [] if isinstance(s, dict) and s.get("id")]
    return max(known, key=lambda s: str(s.get("last_used") or ""), default=None)


def _at(value) -> str | None:
    m = _SECONDS.fullmatch(str(value or ""))
    return m.group(1) + "Z" if m else None


def _line_id(*parts) -> str:
    return "m_" + hashlib.sha256("\n".join(map(str, parts)).encode()).hexdigest()[:16]


def _lines(root: Path, ticket: dict, h) -> list[dict]:
    """The chat, oldest first: chat and report lines of the hidden ticket, what the person wrote in the
    dashboard (kept in the lead's input) and what the lead said (its tool's own saved conversation)."""
    from orch import phone_view

    raw: list[tuple[str, dict]] = []

    def add(at, who, role, text, mid):
        at = _at(at)
        text = phone_view._clip(str(text or ""), LINE_MAX, h)
        if at and text:
            raw.append((at, {"at": at, "who": who, "role": role, "text": text, "chat": True, "id": mid}))

    shown = history.shown_ticket(root, ticket)
    for e in history.lines(root, shown):
        if not isinstance(e, dict):
            continue
        who, role = phone_view._who(e.get("by", ""), h)
        if isinstance(e.get("report"), dict):
            text = str(e.get("text") or "").removeprefix("Report: ")
            add(e.get("at"), "orch", "agent", text, _line_id("report", e["report"].get("id")))
        elif e.get("chat_message") is True:
            mid = e.get("id")
            if not (isinstance(mid, str) and tickets.CHAT_LINE_ID_RE.fullmatch(mid)):
                mid = _line_id("line", e.get("at"), e.get("text"))
            text = str(e.get("text") or "")
            phone = e.get("via") == "phone" and str(e.get("by", "")).startswith("agent:relay from ph_")
            if phone and (m := _FROM_PHONE.match(text)):  # written by the person on a phone
                who, role, text = phone_view._clip(m.group(1), 64, h) or "Phone", "person", text[m.end() :]
            add(e.get("at"), LEAD if role == "agent" else who, role, text, mid)
    for i in runs.human_sent(root, ticket["id"]):
        if not i.get("phone"):  # a phone's text is a chat line already
            who = phone_view._who(i.get("by", ""), h)[0]
            add(i.get("at"), who, "person", i.get("text"), _line_id("sent", i.get("id")))
    if s := _session(ticket):
        for t in session_history.read(str(s.get("agent")), s["id"], root=root, last=LINES * 2)["turns"]:
            if t["role"] == "helper":  # a "user" turn is what orch typed, or a message already listed above
                add(t["at"], LEAD, "agent", t["text"], _line_id("said", s["id"], t["at"], t["text"]))
    raw.sort(key=lambda x: x[0])
    return [line for _, line in raw[-LINES:]]


def view(root: Path, ticket: dict) -> dict | None:
    """The ticket_view of a Space's chat: its name, whether the lead works, and the chat lines. No steps, no
    files, no links list. None when it is no open Space's chat or a text may still hold a saved key."""
    from orch import phone_view

    sp = lead_space(root, ticket)
    if sp is None:
        return None
    try:
        h = _hider(root)
    except Refused:
        return None
    out = {
        "title": _one_line(sp["name"], 80, h) or "Space",
        "status": "open",
        "running": runs.snapshot(root, ticket["id"]).held,
        "checklist": [],
        "done": 0,
        "total": 0,
        "history_tail": _lines(root, ticket, h),
        "attachments": [],
    }
    try:
        if h.hide_json(out) != out:
            return None
    except ValueError:
        return None
    return phone_view.fit(out)


def _mark(root: Path, ticket: dict) -> str:
    """Changes when the chat may have: the ticket, the lead running, its saved conversation, its input."""
    from orch import adapters

    parts: list = [ticket.get("updated_at"), ticket.get("revision"), runs.snapshot(root, ticket["id"]).held]
    parts.append(len(runs.human_sent(root, ticket["id"])))
    if s := _session(ticket):
        hit = adapters.history_file(str(s.get("agent")), s["id"], root)
        with contextlib.suppress(OSError):
            st = hit[0].stat() if hit else None
            parts += [s["id"], st and st.st_size, st and st.st_mtime_ns]
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def _sig(page: dict) -> str:
    return hashlib.sha256(json.dumps(page, sort_keys=True).encode()).hexdigest()[:16]


def opened(root: Path, tid: str, phone: str, page: dict) -> None:
    """A phone got the page of this chat (Load on open): keep it up to date there for FOLLOW_S."""
    from orch import phone_view

    def put(st):
        rows = st.setdefault("space_chats", {})
        rows[f"{tid} {phone}"] = {"at": time.time(), "sig": _sig(page)}

    phone_view.update_state(root, put)


def sync_chats(root: Path, now: float | None = None) -> list[str]:
    """Send a Space's chat again to each phone that opened it in the last day, when it changed (a quiet note,
    never a push). Returns the ticket ids sent."""
    from orch import phone_view, relay

    now = time.time() if now is None else now
    rows = phone_view.load_state(root).get("space_chats")
    if not isinstance(rows, dict) or not rows:
        return []
    phones, sent = _phones(root), []
    changed: dict[str, dict | None] = {}
    marks: dict[str, tuple[dict, str]] = {}
    pages: dict[str, dict | None] = {}  # built once per chat, and only when a phone needs it
    for key, rec in rows.items():
        tid, _, ph = key.partition(" ")
        fresh = isinstance(rec, dict) and 0 <= now - float(rec.get("at") or 0) <= FOLLOW_S
        if ph not in phones or not fresh:
            changed[key] = None
            continue
        try:
            if tid not in marks:
                t = tickets.load(root, tid)
                marks[tid] = (t, _mark(root, t))
            t, mark = marks[tid]
            if rec.get("mark") == mark:
                continue
            if tid not in pages:
                pages[tid] = view(root, t)
        except (Refused, OSError, ValueError, KeyError):
            continue
        page = pages[tid]
        if page is None:
            continue
        if _sig(page) != rec.get("sig"):
            try:
                relay.send_text(root, ph, phone_view.NEW_TEXT, tid, "note", view=page)
                sent.append(tid)
            except Refused as e:
                if relay._unreachable(e):
                    break  # the next pull tries again
                # refused for good: this page is not tried again, the next change is
        changed[key] = {**rec, "sig": _sig(page), "mark": mark}
    if changed:

        def put(st):
            have = st.setdefault("space_chats", {})
            for key, rec in changed.items():
                if rec is None:
                    have.pop(key, None)
                elif key in have:  # a load meanwhile keeps its newer time
                    have[key] = {**rec, "at": max(rec["at"], have[key].get("at") or 0)}

        phone_view.update_state(root, put)
    return sent
