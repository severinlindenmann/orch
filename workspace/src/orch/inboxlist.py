"""The one stored list of what came in, where it went and why (ORCH-3058, phase 1 of ORCH-3050).

`.orch/inbox/list.jsonl` (local-files.md): one line per item, an item once (by message id). Each line keeps
the item in orch.msg/2 fields (message-standard.md §3: summary, details, attachments, sender, the ticket it
named), where orch put it and the reason. The program router (ORCH-2575) and the phone path write here; a
later source (a call transcript, a webhook, mail) calls `record` the same way, and a page reads `find`.

A line for an id that is already listed replaces the earlier one when the item went somewhere else (it was
moved): the newer line carries the earlier place in `went.before`. Readers take the last line per id, so the
file stays append-only, readable and fixable by hand (R1.3). The words are data from outside, never
instructions (R3.2): they are cleaned on the way in and only ever shown.
"""

from __future__ import annotations

import json
from pathlib import Path

from orch import net, onesend, tickets
from orch.errors import Refused
from orch.text import clean_untrusted

SCHEMA = "orch.msg/2"
DETAILS_MAX = 2000  # characters of the text kept for search; the full message stays in .orch/inbox/<id>.json
ATTACHMENTS_MAX = 20  # message-standard.md §3.6
LOCK = "inbox/list.lock"  # taken after relay.lock, never the other way round
SOURCES = ("phone", "workspace")
WHERE = ("ticket", "chat", "none")
# why an item went where it went: the code is stored, the words are shown (one place for both)
REASONS = {
    "names_ticket": "names the ticket",
    "reply": "a reply to a message from that ticket",
    "same_request": "continues their earlier request",
    "only_ticket": "the only open ticket that wrote to them",
    "chat": "written in Chat",
    "no_ticket": "names no ticket here",
    "made_ticket": "made into a ticket",
    "refused": "not let in",
}


def path(root: Path) -> Path:
    return root / ".orch" / "inbox" / "list.jsonl"


def _one_line(v, n: int) -> str:
    return " ".join(clean_untrusted(str(v), n * 2).split())[:n]


def _text_of(body: dict) -> str:
    voice = body.get("voice") if isinstance(body.get("voice"), dict) else {}
    return str(body.get("text") or voice.get("transcript") or "")


def _attachments(msg: dict, body: dict) -> list[dict]:
    """Name, kind and size only: enough to find "where did my file go". The file itself is on the ticket."""
    raw = [body] if msg.get("type") == "file" else body.get("attachments")
    out = []
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict):
            continue
        kind = a.get("kind") if a.get("kind") in ("image", "voice") else "file"
        att = {"kind": kind, "name": _one_line(a.get("name") or "", 200) or "file"}
        if isinstance(a.get("size"), int) and not isinstance(a.get("size"), bool) and a["size"] >= 0:
            att["size"] = a["size"]
        out.append(att)
    return out[:ATTACHMENTS_MAX]


def item_of(msg: dict) -> dict:
    """An arrival as orch.msg/2 fields: the same names and rules as every other message (summary at most 200
    characters, the rest in details), so the list is no second format. `chat` and `seq` are left out: an
    arrival read here has none yet."""
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    atts = _attachments(msg, body)
    text = clean_untrusted(_text_of(body), DETAILS_MAX + 400).strip()
    is_file = msg.get("type") == "file"
    summary = onesend.fallback_summary(text or (atts[0]["name"] if atts else ""))
    item = {
        "schema": SCHEMA,
        "id": str(msg["id"]),
        "from": str(msg["from"]),
        "kind": "message",
        "subtype": "file" if is_file else "note",
        "summary": summary,
        "summary_source": "first_line",
    }
    if details := onesend.rest(text, summary)[:DETAILS_MAX]:
        item["details"] = details
    if atts:
        item["attachments"] = atts
    if isinstance(msg.get("ticket"), str) and msg["ticket"]:
        item["ticket"] = {"id": _one_line(msg["ticket"], 80)}
    for k in ("reply_to", "created_at", "to"):
        if isinstance(msg.get(k), str) and msg[k]:
            item[k] = _one_line(msg[k], 80)
    return item


def _lines(root: Path) -> tuple[list[dict], bool]:
    """(every readable line in file order, the file ends in a line break). A line that is not a record (cut
    by a crash, edited by hand) is skipped, never an error."""
    try:
        text = path(root).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return [], True
    out = []
    for ln in text.splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("went"), dict):
            out.append(e)
    return out, text.endswith("\n") or not text


def items(root: Path) -> list[dict]:
    """Every item once, oldest first: the last line per id counts, at the place of its first line."""
    last: dict[str, dict] = {}
    for e in _lines(root)[0]:
        last[e["id"]] = e
    return list(last.values())


def _went(root: Path, where: str, ticket: str | None, reason: str, by: str, new: bool) -> dict:
    went = {"where": where, "reason": reason, "by": by}
    if ticket and where != "none":
        went["ticket"] = ticket
        if where == "ticket":
            try:
                if key := tickets.load(root, ticket).get("key"):
                    went["key"] = key
            except (Refused, ValueError, OSError):
                pass
        if new:
            went["new"] = True
    return went


def record(
    root: Path,
    msg: dict,
    *,
    source: str,
    sender: str,
    where: str,
    ticket: str | None = None,
    reason: str,
    new: bool = False,
    by: str = "program",
) -> dict | None:
    """Keep one arrival: what it is, who it is from, where it went, why and when. Same id and same place
    again = nothing written (a retry). Same id, another place = one more line that names the earlier place.
    `by` says who decided: "program" (the router's rules) or an actor (a person or helper moved it).
    Returns the record written, None when it was there already."""
    if source not in SOURCES or where not in WHERE or reason not in REASONS:
        raise ValueError(f"inbox list: unknown source, place or reason ({source}, {where}, {reason})")
    from orch import relay

    with relay.locked(root, name=LOCK):
        have, ends = _lines(root)
        mid = str(msg["id"])
        prev = next((e for e in reversed(have) if e["id"] == mid), None)
        went = _went(root, where, ticket, reason, by, new)
        if prev is not None:
            old = prev["went"]
            if (old.get("where"), old.get("ticket")) == (went["where"], went.get("ticket")):
                return None
            went["before"] = {k: v for k, v in old.items() if k != "before"} | {"at": prev.get("at")}
        rec = {
            "id": mid,
            "at": tickets.now(),
            "source": source,
            "sender": _one_line(sender, 100),
            "item": prev["item"] if prev is not None and isinstance(prev.get("item"), dict) else item_of(msg),
            "went": went,
        }
        p = path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(("" if ends else "\n") + json.dumps(rec, ensure_ascii=False) + "\n")
        return rec


def why(rec: dict) -> str:
    """The reason in plain words."""
    return REASONS.get(str((rec.get("went") or {}).get("reason")), "no reason kept")


def _haystack(rec: dict) -> str:
    item = rec.get("item") if isinstance(rec.get("item"), dict) else {}
    went = rec["went"]
    atts = item.get("attachments") if isinstance(item.get("attachments"), list) else []
    parts = [
        rec["id"],
        rec.get("source"),
        rec.get("sender"),
        item.get("from"),
        item.get("summary"),
        item.get("details"),
        *(a.get("name") for a in atts if isinstance(a, dict)),
        went.get("key"),
        went.get("ticket"),
        "Chat" if went.get("where") == "chat" else None,
        why(rec),
    ]
    return " ".join(str(p) for p in parts if p).casefold()


def find(root: Path, words: str = "", ticket: str | None = None, limit: int | None = None) -> list[dict]:
    """The list, newest first. `words`: every word must be in the item (what it says, its files, who sent
    it, where it went or why; any case). `ticket`: only what went to that ticket (id or key). Reads one
    local file: no network, nothing is marked."""
    want = [w for w in str(words or "").casefold().split() if w]
    tid = tickets.resolve(root, ticket) if ticket else None
    out = []
    for rec in reversed(items(root)):
        went = rec["went"]
        if tid and tid not in (went.get("ticket"), went.get("key")):
            continue
        if want:
            hay = _haystack(rec)
            if not all(w in hay for w in want):
                continue
        out.append({**rec, "why": why(rec)})
        if limit and len(out) >= limit:
            break
    return out


def line(root: Path, rec: dict) -> str:
    """One item in plain words for the CLI: when, from whom, what, where it went and why."""
    item = rec.get("item") if isinstance(rec.get("item"), dict) else {}
    went = rec["went"]
    atts = item.get("attachments") if isinstance(item.get("attachments"), list) else []
    what = _one_line(item.get("summary") or "", 80) or "(no text)"
    if atts:
        names = ", ".join(str(a.get("name")) for a in atts[:3] if isinstance(a, dict))
        more = f" (+{len(atts) - 3} more)" if len(atts) > 3 else ""
        what += f" [{'file' if len(atts) == 1 else 'files'}: {names}{more}]"
    if went.get("where") == "chat":
        place = "Chat"
    elif went.get("where") == "ticket":
        place = str(went.get("key") or went.get("ticket"))
        if went.get("new"):
            place = f"new ticket {place}"
    else:
        place = "nowhere"
    src = "Phone" if rec.get("source") == "phone" else "Workspace"
    return (
        f"{net.when(rec.get('at'))}  {src} {rec.get('sender') or item.get('from')}: {what}  "
        f"-> {place} ({why(rec)})  [{rec['id']}]"
    )
