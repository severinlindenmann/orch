"""`orch context view`: the Context page blocks (orch.addon-view/1), read only.

Two lists: "Where does this go?" (items nobody decided on yet, each with New ticket / Add to ticket / Keep as
context) and "Context items" (the rest). A row opens to its facts, its text and its tickets."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from . import store

MAX_ROWS = 50  # maxItems of a list block in the view schema
_PLAIN = re.compile("[<>\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
ARRIVAL = "Where does this go?"
KEPT = "Context items"


def plain(value, limit: int = 200) -> str:
    """One line of plain text the dashboard can show (no < >, no control or hidden characters)."""
    text = " ".join(_PLAIN.sub(" ", str(value or "")).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _day(iso: str) -> str:
    try:
        t = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).astimezone()
        return f"{t.day} {t.strftime('%b')} {t.strftime('%H:%M')}"
    except ValueError:
        return iso[:10]


def _who(actor: str) -> str:
    if actor == "orch":
        return "orch"
    name = actor.split(":", 1)[-1]
    return name[:1].upper() + name[1:]


def _ticket(root, tid: str) -> dict:
    """A linked ticket as the dashboard shows it: key and title when its file reads, else "ticket removed"."""
    out = {"id": tid, "title": "Ticket removed"}
    try:
        t = json.loads((root / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(t, dict):
        return out
    key, title = t.get("key"), plain(t.get("title"))
    if isinstance(key, str) and 1 <= len(key) <= 24 and not _PLAIN.search(key):
        out["key"] = key
    out["title"] = title or tid
    return out


def _act(label: str, verb: str, cid: str) -> dict:
    return {"label": label, "action": {"op": "addon.act", "args": {"verb": verb, "target": cid}}}


def _add_to(cid: str, value: str) -> dict:
    """Add to ticket…: one text line for the ticket key(s), prefilled with a helper's proposal."""
    return {
        "label": "Add to ticket…",
        "action": {
            "op": "addon.prompt",
            "args": {"verb": "link", "target": cid, "value": value, "label": "Ticket key, e.g. ALTY-12"},
        },
    }


def _row(root, it, files: list[dict]) -> dict:
    h = it.header
    cid = h["id"]
    sub = [store.kind_label(h["kind"])]
    if h.get("from"):
        sub.append(plain(h["from"], 60))
    sub.append(_day(store.shown_time(it)))
    if h.get("via"):
        sub.append(f"from {plain(h.get('via_name') or 'another workspace', 40)}")
    proposed = [_ticket(root, t) for t in h.get("proposed") or []]
    linked = [_ticket(root, t) for t in h.get("tickets") or []]
    row: dict = {"title": plain(h["title"]), "subtitle": " · ".join(sub), "icon": "inbox"}
    chips = []
    if h["choice"] == "open":
        row["tone"] = "needs-you"
        row["tag"] = "open"
    elif linked:
        row["tag"] = "linked"
        chips.append({"label": f"On {len(linked)} ticket{'s' if len(linked) != 1 else ''}", "tone": "good"})
    else:
        row["tag"] = "kept"
        chips.append({"label": "Kept as context", "tone": "neutral"})
    if proposed:
        keys = ", ".join(t.get("key") or t["id"] for t in proposed)
        chips.append({"label": plain(f"Proposed: {keys}", 40), "tone": "warn"})
    if chips:
        row["chips"] = chips
    detail = []
    for label, k, n in (("From", "from", 200), ("Source", "source", 60)):
        if h.get(k):
            detail.append({"label": label, "value": plain(h[k], n)})
    if h.get("sent_at"):
        detail.append({"label": "Sent", "value": _day(h["sent_at"])})
    detail.append({"label": "Added", "value": f"{_day(h['added_at'])} by {plain(_who(h['added_by']), 60)}"})
    if h.get("via"):
        detail.append({"label": "From workspace", "value": plain(h.get("via_name") or h.get("via_from"), 80)})
    if h["choice"] != "open":
        words = {"new_ticket": "New ticket", "add_to_ticket": "Added to a ticket", "keep": "Kept as context"}
        detail.append(
            {
                "label": "Decided",
                "value": f"{words[h['choice']]} by {plain(_who(h.get('choice_by', '')), 60)}",
            }
        )
    lines = [plain(x) for x in it.text.splitlines() if x.strip()][:5]
    if lines:
        detail.append({"label": "Text", "lines": lines})
    if files:
        detail.append({"label": "Files", "lines": [plain(f["name"], 120) for f in files[:5]]})
    detail.append({"label": "Helpers read it with", "value": f"orch context show {cid}", "copy": True})
    row["detail"] = detail[:12]
    if linked:
        row["tickets"] = linked[:10]
    value = ", ".join(t.get("key") or t["id"] for t in proposed)
    if h["choice"] == "open":
        row["actions"] = [
            _act("New ticket", "new-ticket", cid),
            _add_to(cid, value),
            _act("Keep as context", "keep", cid),
        ]
    else:
        row["actions"] = [_add_to(cid, "")]
        if proposed:
            row["actions"] = [_act(f"Add to {plain(value, 20)}", "accept", cid), *row["actions"]]
            row["actions"].append(_act("Not these", "decline", cid))
    return row


def build(root) -> dict:
    data = store.load(root)
    items = data["items"]
    open_items = [i for i in items if i.header["choice"] == "open"]
    rest = [i for i in items if i.header["choice"] != "open"]

    def rows(group):
        return [_row(root, i, store.files_of(root, i.header["id"])) for i in group[:MAX_ROWS]]

    blocks = []
    if open_items:
        blocks.append(
            {
                "type": "list",
                "title": ARRIVAL,
                "count": len(open_items),
                "meta": "Only you decide",
                "items": rows(open_items),
            }
        )
    kept = {
        "type": "list",
        "title": KEPT,
        "count": len(rest),
        "items": rows(rest),
    }
    if not rest:
        kept["empty"] = (
            {
                "title": "Nothing kept yet",
                "text": "Decide on the items above; what you keep shows here.",
                "mark": "dash",
            }
            if open_items
            else {
                "title": "No context items yet",
                "text": "A helper or you adds a mail, a note or a pasted text with orch context add. "
                "You decide where each one goes.",
            }
        )
    blocks.append(kept)
    view = {
        "schema": "orch.addon-view/1",
        "generated_at": store.now(),
        "blocks": blocks,
    }
    if items:
        view["find"] = {
            "placeholder": "Find in context items",
            "filters": [
                {"label": "Waiting for you", "tag": "open"},
                {"label": "On a ticket", "tag": "linked"},
                {"label": "Kept", "tag": "kept"},
            ],
        }
    if open_items:
        n = len(open_items)
        view["header"] = {"status": {"label": f"{n} waiting for you", "tone": "needs-you"}}
    notes = []
    if len(open_items) > MAX_ROWS or len(rest) > MAX_ROWS:
        notes.append(
            f"Showing the newest {MAX_ROWS} of each list. Helpers find all of them with orch context find."
        )
    n = data["unreadable"]
    if n:
        what = (
            "1 item file could not be read and is left out"
            if n == 1
            else f"{n} item files could not be read and are left out"
        )
        notes.append(
            f"{what}. Fix or delete {'it' if n == 1 else 'them'} in the folder .orch/addons/context."
        )
    if notes:
        view["notice"] = " ".join(notes)
        view["notice_tone"] = "warn"
    return view
