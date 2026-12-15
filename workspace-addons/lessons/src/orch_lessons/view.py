"""`orch lessons view`: the dashboard page blocks (orch.addon-view/1), read only."""

from __future__ import annotations

import json
import re

from . import store

PROMPT = "Edit lesson"
_ANGLE = re.compile(r"[<>]")  # the dashboard shows plain text only (addon-view.schema.json)
MAX_ROWS = 50  # maxItems of a list block in the view schema
TITLE = "Saved lessons"


_day = store.local_day  # one rule for the terminal and the page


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
    src = _ticket(root, r["ticket"]) if r.get("ticket") else None
    if src:
        sub += f" · from {src.get('key') or src['id']}"
    item = {
        "title": r["text"],
        "subtitle": sub,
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


def build(root, page: int = 1) -> dict:
    """W-052 (owner 28 Nov): every lesson can be reached. ORCH-3614: a view holds ONE page of the list (50 rows,
    newest first), never all of them (1,005 lessons were 817 KB, over the dashboard's 256 KB view cap). With more
    than one page the list says which page it is (`page`), and the dashboard asks for another one with
    `orch lessons view --page <k>`. Each row keeps Edit and Delete. There is no delete-many."""
    data = store.load(root)
    total = len(data["lessons"])
    pages = max(1, -(-total // MAX_ROWS))
    # a page past the end (lessons were deleted meanwhile) is the last one
    at = min(max(1, int(page or 1)), pages)
    skip = (at - 1) * MAX_ROWS
    block = {
        "type": "list",
        "title": TITLE,
        "count": total,
        "items": [_item(root, r) for r in data["lessons"][skip : skip + MAX_ROWS]],
    }
    if pages > 1:
        block["page"] = {"at": at, "of": pages, "from": skip}
    if not total:
        block["empty"] = {
            "title": "No lessons yet",
            "text": "Your helper adds a lesson when it learns something the next helper should know. Nothing to do for you.",
        }
    view = {
        "schema": "orch.addon-view/1",
        "generated_at": store.now(),
        "header": {"link": {"label": "← Add-ons", "to": "app:settings/addons"}},
        "blocks": [block],
    }
    notes = []
    if data["shown"] < total:
        notes.append("The list is too long: helpers see only the newest lessons. Shorten or delete old ones.")
        # E2E r12 #22: the notice's one button says what it does and opens the oldest lessons (a link to this page
        # becomes the notice's page button on the dashboard), never "← Add-ons"
        view["header"]["link"] = {"label": "Review old lessons", "to": "app:addon/lessons"}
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
