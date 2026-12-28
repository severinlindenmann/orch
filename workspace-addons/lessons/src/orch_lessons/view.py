"""`orch lessons view`: the dashboard page blocks (orch.addon-view/1), read only."""

from __future__ import annotations

import json
import re
from datetime import date

from . import flow, journal, store

PROMPT = "Edit lesson"
_ANGLE = re.compile(r"[<>]")  # the dashboard shows plain text only (addon-view.schema.json)
MAX_ROWS = 50  # maxItems of a list block in the view schema
TITLE = "Saved lessons"
SUGGESTED = "Suggested changes"


def _day(iso: str) -> str:
    """The local day as the other pages say it: "today", "28 December", with the year when it is another one.
    The terminal keeps the full date (store.local_day). A time that cannot be read is shown as it is."""
    day = store.local_day(iso)
    try:
        d, now = date.fromisoformat(day), date.today()
    except ValueError:
        return day
    if d == now:
        return "today"
    return f"{d.day} {d:%B}" + ("" if d.year == now.year else f" {d.year}")


def _who(actor: str) -> str:
    name = actor.split(":", 1)[-1]
    return name[:1].upper() + name[1:]


def _ticket(root, tid: str) -> dict:
    """The source ticket as the dashboard links it: its key and title when the file reads, else the bare id."""
    out = {"id": tid, "title": tid}
    try:
        t = json.loads((root / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(t, dict):  # a ticket file that holds a list or a bare value: the bare id
        return out
    key, title = t.get("key"), t.get("title")
    if isinstance(key, str) and 1 <= len(key) <= 24 and not _ANGLE.search(key):
        out["key"] = key
    title = " ".join(_ANGLE.sub("", title).split())[:200] if isinstance(title, str) else ""
    if title:
        out["title"] = title
    return out


def _item(root, r: dict) -> dict:
    sub = f"Added {_day(r['at'])} by {_who(r['by'])}"
    if r["outdated"]:
        sub += f" · last reviewed {_day(store.last_checked(r))}, check it still holds"
    if r.get("times", 1) > 1:
        sub += f" · learned {r['times']} times"
    src = _ticket(root, r["ticket"]) if r.get("ticket") else None
    if src:
        sub += f" · from {src.get('key') or src['id']}"
    item = {
        "title": r["text"],
        "subtitle": sub[:200],
        "actions": [
            {
                "label": "Edit",
                "action": {
                    "op": "addon.prompt",
                    "args": {"verb": "edit", "target": r["id"], "value": r["text"], "label": PROMPT},
                },
            },
            {
                "label": "Delete",
                "tone": "bad",
                "action": {"op": "addon.act", "args": {"verb": "rm", "target": r["id"]}},
            },
        ],
    }
    if src:
        item["link"] = src["id"]
        # the row opens like an accordion: the source ticket is a real link inside it
        if src["title"] != src["id"]:
            item["tickets"] = [src]
    return item


def _suggestion(root, r: dict) -> dict:
    """One click puts the line where it belongs. It waits only here: never a question, never on Review."""
    item = _item(root, r)
    item["subtitle"] = (f"Add this line to {flow.target_name(root, r['target'])} · " + item["subtitle"])[:200]
    use = {"label": "Use it", "action": {"op": "addon.act", "args": {"verb": "use", "target": r["id"]}}}
    item["actions"] = [use, item["actions"][-1]]
    return item


def build(root, page: int = 1) -> dict:
    """W-052 (owner 28 Nov): every lesson can be reached. ORCH-3614: a view holds ONE page of the list (50 rows,
    newest first), never all of them (1,005 lessons were 817 KB, over the dashboard's 256 KB view cap). With more
    than one page the list says which page it is (`page`), and the dashboard asks for another one with
    `orch lessons view --page <k>`. Each row keeps Edit and Delete. There is no delete-many."""
    data = store.load(root)
    suggested = [r for r in data["lessons"] if flow.is_suggestion(r)]
    lessons = [r for r in data["lessons"] if not flow.is_suggestion(r)]
    total = len(lessons)
    pages = max(1, -(-total // MAX_ROWS))
    # a page past the end (lessons were deleted meanwhile) is the last one
    at = min(max(1, int(page or 1)), pages)
    skip = (at - 1) * MAX_ROWS
    block = {
        "type": "list",
        "title": TITLE,
        "count": total,
        "items": [_item(root, r) for r in lessons[skip : skip + MAX_ROWS]],
    }
    if pages > 1:
        block["page"] = {"at": at, "of": pages, "from": skip}
    if not data["lessons"]:
        block["empty"] = {
            "title": "No lessons yet",
            "text": "Your helper adds a lesson when it learns something the next helper should know. Nothing to do for you.",
        }
    view = {
        "schema": "orch.addon-view/1",
        "generated_at": store.now(),
        "blocks": [block],
    }
    if suggested:
        rows = [_suggestion(root, r) for r in suggested[:MAX_ROWS]]
        view["blocks"].insert(0, {"type": "list", "title": SUGGESTED, "count": len(suggested), "items": rows})
    if counts := flow.week(root, data["lessons"], journal.read(root)):
        view["blocks"].append({"type": "footnote", "text": counts})
    notes = []
    n = data["unreadable"]
    if n:
        what = (
            "1 lesson file could not be read and is left out"
            if n == 1
            else f"{n} lesson files could not be read and are left out"
        )
        notes.append(
            f"{what}. Fix or delete {'it' if n == 1 else 'them'} in the folder .orch/addons/lessons."
        )
    if notes:
        view["notice"] = " ".join(notes)
        view["notice_tone"] = "warn"
    return view
