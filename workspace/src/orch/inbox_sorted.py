"""ORCH-3058: the one stored list of what came in, where it went and why (contracts/local-files.md "Sorted").

Every item that reaches this workspace by itself (a phone text or file, a workspace's message or file) is kept
once: its source, who sent it, its summary (orch.msg/2 §4: the sender's summary, else the first line), the
ticket it went to and the reason. The item itself stays where it already is (`.orch/inbox/<id>.json`, never
pruned); this list only adds the decision, so there is no second message format.

Plain files: `.orch/inbox/sorted/<YYYY-MM>.jsonl`, one JSON line per decision (gitignored with
`.orch/inbox/`).
The first line for an id is the arrival; a later line for the same id (a Move, a suggestion) is a newer
decision, and the newest one says where the item is now. Writing the same decision again is a no-op, so a
retried message stays one entry. Readers: `orch chat sorted` (search) and, later, the Chat stream and an
Inbox page, which read `items()`.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from orch import history, procs, tickets
from orch.text import clean_untrusted

SCHEMA = "orch.sorted/1"
DIR = ("inbox", "sorted")  # under .orch/

# Why an item went where it went. Program rules only (ORCH-2575 router and the phone text rules); later
# deciders add their own reason (a guess, a move) without changing these.
REASONS = {
    "named": "names the ticket",
    "reply": "a reply to a message sent from the ticket",
    "their_ticket": "their ticket is linked to it",
    "waiting": "the one ticket waiting on them",
    "together": "sent together with their request",
    "new": "named no ticket: a new ticket",
    "chat": "named no ticket: kept in Chat",
    "refused": "not let in",
    # ORCH-3061: put on a ticket later (inbox_place): guessed from the content, or put there by a person
    "guess": "guessed from the content",
    "put": "put here by hand",
    "space": "sorted by its space",  # ORCH-6223: inbox_space
    # ORCH-3062: one point of a call transcript (inbox_points), not on a ticket yet: it stays with the call
    "point": "a point from a call",
    # ORCH-4001: the Inbox. A drop waits there (no ticket, no helper); Delete moves it to the bin for 7 days;
    # an outside item nobody touched for 14 days goes to the bin by itself
    "drop": "waits in the Inbox",
    "deleted": "deleted (in the bin for 7 days)",
    "expired": "nobody touched it for 14 days (in the bin for 7 days)",
}
# ORCH-4001: computer = a person at this computer (CLI, dashboard); tool and mail = outside ways in
SOURCES = ("phone", "workspace", "webhook", "call", "computer", "tool", "mail", "other")
DECISIONS = ("route", "place")  # how: the router on arrival, or put on a ticket later (ORCH-3061)
# ORCH-3059: lines ABOUT an item that never move it: a guess where it belongs (a small model, or the program
# when it already knows) and a person's "right" / "wrong" for that guess. items() reads them as `guess`.
GUESS_LINES = ("suggest", "mark")
# ORCH-6223: what the Gatekeeper (inbox_keeper) found, or that a person let it through; it moves nothing
KEEPER_LINES = ("keeper",)
ABOUT_LINES = GUESS_LINES + KEEPER_LINES
GUESS_WHY_MAX = 120

# ORCH-4001: a Delete, its Undo or the 14-day clean-up says nothing about whether a guess was right
NOT_A_VERDICT = ("drop", "deleted", "expired")

SUMMARY_MAX = 200  # orch.msg/2 §4.1
NOTE_MAX = 200
_MONTH = re.compile(r"^\d{4}-\d{2}\.jsonl$")


def _dir(root: Path) -> Path:
    return root.joinpath(".orch", *DIR)


def _month_file(root: Path, at: str) -> Path:
    return _dir(root) / f"{at[:7]}.jsonl"


def _files(root: Path) -> list[Path]:
    d = _dir(root)
    if not d.is_dir() or d.is_symlink():
        return []
    return sorted(p for p in d.iterdir() if _MONTH.match(p.name) and p.is_file() and not p.is_symlink())


def _read(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue  # a line cut by a crash or a hand edit: skipped, the rest still reads
        if isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("at"), str):
            out.append(e)
    return out


def local_minute(iso: str) -> str:
    """A saved time as the person's own clock shows it, "2026-12-30 14:56", as on the Inbox page
    (ORCH-6731: the lists printed the saved world time)."""
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso[:16].replace("T", " ")


def _line(text, limit: int) -> str:
    """One line of outside text: cleaned (never instructions, R3.2), no secret (R5.2), cut."""
    from orch import phone_view

    t = " ".join(clean_untrusted(str(text or ""), limit * 4 + 64).split())
    t = phone_view.redact(t)
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def summary_of(msg: dict) -> tuple[str, str]:
    """(summary, summary_source) of a received message: the orch.msg/2 summary the sender wrote, else the
    first line of its text (§4.3), else a voice transcript, else a file's name."""
    from orch import onesend

    v2 = msg.get("v2") if isinstance(msg.get("v2"), dict) else {}
    if isinstance(v2.get("summary"), str) and v2["summary"].strip():
        return _line(v2["summary"], SUMMARY_MAX), str(v2.get("summary_source") or "sender")
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    text = str(body.get("text") or "")
    if not text.strip() and isinstance(body.get("voice"), dict):
        text = str(body["voice"].get("transcript") or "")
    if text.strip():
        return _line(onesend.fallback_summary(clean_untrusted(text, 4000)), SUMMARY_MAX), "first_line"
    if msg.get("type") == "file" and body.get("name"):
        return _line(f"File: {body['name']}", SUMMARY_MAX), "orch"
    atts = body.get("attachments") if isinstance(body.get("attachments"), list) else []
    if atts:
        return (f"{len(atts)} file" + ("s" if len(atts) != 1 else "")), "orch"
    return "(no text)", "orch"


def _files_of(msg: dict) -> list[dict]:
    """The attachments as names and sizes only (§4.5: ids, never links or contents)."""
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    out: list[dict] = []
    if msg.get("type") == "file":
        f: dict = {"name": _line(body.get("name") or "file", 120)}
        if isinstance(body.get("size"), int):
            f["size"] = body["size"]
        out.append(f)
    for a in body.get("attachments") if isinstance(body.get("attachments"), list) else []:
        if isinstance(a, dict) and len(out) < 20:
            f = {"name": _line(a.get("name") or a.get("kind") or "file", 120)}
            if isinstance(a.get("size"), int):
                f["size"] = a["size"]
            out.append(f)
    return out


def source_of(msg: dict) -> str:
    """Where it came from: the relay's provenance (§3.2 via.by) when it names a known source, else the
    sender id."""
    v2 = msg.get("v2") if isinstance(msg.get("v2"), dict) else {}
    via = v2.get("via") if isinstance(v2.get("via"), dict) else {}
    if via.get("by") in SOURCES:
        return via["by"]
    frm = str(msg.get("from") or "")
    if frm.startswith("ph_"):
        return "phone"
    if frm.startswith("ws_"):
        return "workspace"
    return "other"


def record(
    root: Path,
    msg: dict,
    ticket: str | None,
    reason: str,
    *,
    from_name: str = "",
    note: str = "",
    by: str = "orch",
    decision: str = "route",
) -> dict | None:
    """Keep one decision about a received item. Idempotent: the same decision for the same id again (a retry)
    writes nothing and returns None. Never raises on a broken list: the message is handled either way."""
    if reason not in REASONS or decision not in DECISIONS:
        raise ValueError(f"unknown reason {reason!r} or decision {decision!r}")
    mid = str(msg.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", mid):
        raise ValueError("an item needs a message id")
    tid, key = None, None
    if ticket:
        tid = ticket
        with contextlib.suppress(tickets.Refused, OSError, ValueError):
            t = tickets.load(root, ticket)
            key = t.get("key") or None
            if t.get("general") is True:
                tid, key = None, None  # Chat: no ticket a person picked, reason "chat" says where
    refused = reason == "refused"
    # a sender that was not let in gets none of its words into the list: helpers may read it (R3.2)
    summary, ssrc = ("(not let in)", "orch") if refused else summary_of(msg)
    entry: dict = {
        "schema": SCHEMA,
        "id": mid,
        "at": tickets.now(),
        "source": source_of(msg),
        "from": _line(msg.get("from"), 64),
        "summary": summary,
        "summary_source": ssrc,
        "ticket": {"id": tid, "key": key} if tid else None,
        "reason": reason,
        "decision": decision,
        "by": _line(by, 80),
    }
    if from_name:
        entry["from_name"] = _line(from_name, 100)
    if msg.get("type") in ("text", "file"):
        entry["type"] = msg["type"]
    if not refused and (files := _files_of(msg)):
        entry["files"] = files
    if isinstance(msg.get("created_at"), str):
        entry["sent_at"] = _line(msg["created_at"], 40)
    if note:
        entry["note"] = _line(note, NOTE_MAX)
    return _append(root, entry, ("decision", "ticket", "reason"))


def place(
    root: Path, item: dict, ticket: dict | None, reason: str, *, by: str, attached: list[str] | None = None
) -> dict | None:
    """ORCH-3061: item (a row of items()) was put on `ticket` ({id, key}) later; this line says where it is
    now. The item's own fields are kept, so the newest line reads alone. The same again writes nothing.
    ORCH-3060: `ticket` None = a person kept it in Chat (reason "chat"). ORCH-5453: `attached` = the names its
    files got on that ticket; it belongs to this line only (a later move or Undo never carries it on)."""
    if reason not in REASONS:
        raise ValueError(f"unknown reason {reason!r}")
    entry: dict = {
        "schema": SCHEMA,
        "id": item["id"],
        "at": tickets.now(),
        "decision": "place",
        "ticket": {"id": ticket["id"], "key": ticket.get("key")} if ticket else None,
        "reason": reason,
        "by": _line(by, 80),
    }
    for k in (
        "source",
        "from",
        "from_name",
        "summary",
        "summary_source",
        "type",
        "files",
        "sent_at",
        "point",
        "text",
        "batch",
        "secret",
        "sent_for",
        "relay_message",
        "space",
        "hops",
        "mail_to",
        "mail_from",
    ):
        if k in item:
            entry[k] = item[k]
    if attached:
        entry["attached"] = list(attached)
    return _append(root, entry, ("decision", "ticket", "reason", "batch", "space"))


def add_drop(root: Path, entry: dict) -> dict | None:
    """ORCH-4001: one item dropped into the Inbox arrives (reason "drop", no ticket). `entry` holds its
    fields, already cleaned by inbox_drop. The same item again (a retry: same content hash) writes nothing;
    sent again after it went to the bin, it arrives anew (`arrival`)."""
    if not re.fullmatch(r"m_[a-z0-9]{16}", str(entry.get("id") or "")):
        raise ValueError("a drop needs an item id")
    line = {
        "schema": SCHEMA,
        "id": entry["id"],
        "at": tickets.now(),
        "decision": "route",
        "ticket": None,
        "reason": "drop",
        "by": _line(entry.get("by") or "orch", 80),
    }
    for k in (
        "source",
        "from",
        "from_name",
        "summary",
        "summary_source",
        "type",
        "files",
        "batch",
        "secret",
        "sent_for",
        "relay_message",
        "hops",
        "mail_to",
        "mail_from",
    ):
        if k in entry:
            line[k] = entry[k]
    return _append(root, line, ("decision", "ticket", "reason"))


def add_point(root: Path, item: dict) -> dict | None:
    """ORCH-3062: one point of a call (inbox_points) arrives: kept with the call (reason "point", no ticket).
    `item` holds the point's fields, already cleaned (id, source, from, from_name, summary, point, text?). The
    same point again writes nothing."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(item.get("id") or "")):
        raise ValueError("a point needs an id")
    entry: dict = {
        "schema": SCHEMA,
        "id": item["id"],
        "at": tickets.now(),
        "decision": "route",
        "ticket": None,
        "reason": "point",
        "by": "orch",
    }
    for k in ("source", "from", "from_name", "summary", "summary_source", "sent_at", "point", "text"):
        if k in item:
            entry[k] = item[k]
    return _append(root, entry, ("decision", "ticket", "reason"))


def _append(root: Path, entry: dict, same: tuple[str, ...]) -> dict | None:
    """Add one line under the list's lock. None (nothing written) when the newest line of the same kind
    (a move, or a guess line) already says the same in `same`, or the list is busy or cannot be written."""
    path = _month_file(root, entry["at"])
    kind = _kind(entry)
    try:
        with procs.file_lock(_dir(root) / ".lock", wait=5.0) as got:
            if not got:
                return None  # busy for 5 s: the item is still on its ticket; the list misses this one line
            last = _last(root, entry["id"], lambda e: _kind(e) == kind)
            if last is not None and all(last.get(k) == entry.get(k) for k in same):
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "ab") as f:
                # a line cut by a crash has no line end: start on a fresh line, so only that one line is lost
                cut = f.tell() > 0 and _last_byte(path) != b"\n"
                f.write(
                    (("\n" if cut else "") + json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
                )
                f.flush()
                os.fsync(f.fileno())
    except OSError:
        return None
    return entry


def _kind(e: dict) -> str:
    d = e.get("decision")
    return "guess" if d in GUESS_LINES else "keeper" if d in KEEPER_LINES else "move"


def keeper(root: Path, item: dict, verdict: str, reasons: list[str], *, by: str) -> dict | None:
    """ORCH-6223: keep what the Gatekeeper found for one item (safe, blocked), or a person's let_through."""
    entry = {
        "schema": SCHEMA,
        "id": item["id"],
        "at": tickets.now(),
        "decision": "keeper",
        "keeper": {"verdict": verdict, "reasons": list(reasons)},
        "by": _line(by, 80),
    }
    return _append(root, entry, ("decision", "keeper"))


def _last_byte(path: Path) -> bytes:
    with open(path, "rb") as f:
        f.seek(-1, os.SEEK_END)
        return f.read(1)


def _last(root: Path, mid: str, kind=lambda e: True) -> dict | None:
    """The newest line of a kind for an id (newest month first; a retry lands within days)."""
    for p in reversed(_files(root)):
        hits = [e for e in _read(p) if e["id"] == mid and kind(e)]
        if hits:
            return hits[-1]
    return None


def arrival(lines: list[dict]) -> int:
    """Which of an item's decisions (oldest first) is its arrival: the first, or the last time a drop was sent
    again from the bin (ORCH-5465)."""
    drops = [i for i, e in enumerate(lines) if e.get("decision") == "route" and e.get("reason") == "drop"]
    return drops[-1] if drops else 0


def items(root: Path) -> list[dict]:
    """Every item once, newest arrival first: its newest decision (where it is now) plus `came_at` (when it
    arrived) and `earlier` (the earlier decisions, oldest first)."""
    seen: dict[str, list[dict]] = {}
    for p in _files(root):
        for e in _read(p):
            seen.setdefault(e["id"], []).append(e)
    out = []
    for lines in seen.values():
        hist = [e for e in lines if e.get("decision") not in ABOUT_LINES]
        if not hist:
            continue  # a guess about an item the list does not hold (a hand edit): nothing to show
        cur = dict(hist[-1])
        cur["came_at"] = hist[arrival(hist)]["at"]
        cur["earlier"] = hist[:-1]
        if g := _guess_of(lines):
            cur["guess"] = g
        for e in lines:  # the newest wins
            if e.get("decision") == "keeper" and isinstance(e.get("keeper"), dict):
                cur["keeper"] = e["keeper"]
        out.append(cur)
    out.sort(key=lambda e: (e["came_at"], e["id"]), reverse=True)
    return out


def _guess_of(lines: list[dict]) -> dict | None:
    """The newest guess for an item, with `right`: True / False when a person said so after it, or when a
    person put the item somewhere after it (on the guessed ticket = right; for "none": a new ticket or Chat
    = right); None while nobody checked it."""
    guesses = [e for e in lines if e.get("decision") == "suggest" and isinstance(e.get("guess"), dict)]
    if not guesses:
        return None
    g = guesses[-1]
    out = {**g["guess"], "at": g["at"], "by": g.get("by", "orch")}
    if isinstance(g.get("cost_usd"), (int, float)):
        out["cost_usd"] = g["cost_usd"]
    after = [e for e in lines if e["at"] >= g["at"] and e is not g]
    marks = [e for e in after if e.get("decision") == "mark" and isinstance(e.get("right"), bool)]
    moved = [
        e
        for e in after
        if e.get("decision") not in ABOUT_LINES
        and history.is_person_line(e)
        and e.get("reason") not in NOT_A_VERDICT
    ]
    if marks:
        out["right"] = marks[-1]["right"]
        out["checked_by"] = marks[-1].get("by", "")
    elif moved:
        put = (moved[-1].get("ticket") or {}).get("id")
        want = (out.get("ticket") or {}).get("id")
        out["right"] = put == want if want else (put is None or moved[-1].get("reason") == "new")
        out["checked_by"] = moved[-1].get("by", "")
    else:
        out["right"] = None
    return out


def guess(
    root: Path,
    item: dict,
    ticket: dict | None,
    score: int,
    why: str,
    *,
    by: str = "orch",
    cost_usd: float | None = None,
    forward: list[dict] | None = None,
) -> dict | None:
    """ORCH-3059: keep a guess where an item belongs (suggest only: the item stays where it is). `ticket`
    is {id, key} or None ("no ticket fits"); `score` 0-100 how sure; `by` "orch" when the program knew
    without asking a model, else the model's line. The same guess again writes nothing."""
    entry: dict = {
        "schema": SCHEMA,
        "id": item["id"],
        "at": tickets.now(),
        "decision": "suggest",
        "source": item.get("source", "other"),
        "from": item.get("from", ""),
        "guess": {
            "ticket": {"id": ticket["id"], "key": ticket.get("key")} if ticket else None,
            "score": max(0, min(100, int(score))),
            "why": _line(why, GUESS_WHY_MAX),
        },
        "by": _line(by, 80),
    }
    if cost_usd is not None:
        entry["cost_usd"] = round(float(cost_usd), 6)
    if forward:  # ORCH-6211: the workspaces proposed to forward it to; never sent without a person
        entry["guess"]["forward"] = [{"id": w["id"], "name": _line(w["name"], 60)} for w in forward]
    return _append(root, entry, ("decision", "guess"))


def mark(root: Path, mid: str, right: bool, *, by: str) -> dict:
    """A person says the guess for item `mid` was right or wrong (the count `orch chat sorted` shows)."""
    e = next((x for x in items(root) if x["id"] == mid), None)
    if e is None:
        raise tickets.Refused(f"No item {mid} in the list. Find its id: orch chat sorted")
    if not e.get("guess"):
        raise tickets.Refused(f"Item {mid} has no guess to check. See the guesses: orch chat sorted")
    entry = {
        "schema": SCHEMA,
        "id": mid,
        "at": tickets.now(),
        "decision": "mark",
        "right": bool(right),
        "by": _line(by, 80),
    }
    return _append(root, entry, ("decision", "right")) or entry


def guess_counts(rows: list[dict]) -> dict:
    """How many guesses were right, wrong, or not checked yet."""
    out = {"right": 0, "wrong": 0, "unchecked": 0}
    for e in rows:
        g = e.get("guess")
        if g:
            out["unchecked" if g.get("right") is None else "right" if g["right"] else "wrong"] += 1
    return out


def _text_of(e: dict) -> str:
    t = e.get("ticket") or {}
    parts = [
        e.get("summary"),
        e.get("from"),
        e.get("from_name"),
        e.get("source"),
        t.get("key"),
        t.get("id"),
        REASONS.get(e.get("reason"), ""),
        e.get("note"),
        *[f.get("name") for f in e.get("files") or []],
        ((e.get("guess") or {}).get("ticket") or {}).get("key"),
        *[(e.get("point") or {}).get(k) for k in ("call", "title", "who")],
        e.get("text"),
    ]
    return " ".join(str(p) for p in parts if p).casefold()


def search(
    root: Path,
    words: str = "",
    *,
    sender: str = "",
    ticket: str = "",
    source: str = "",
    since: str = "",
    limit: int | None = 20,
) -> list[dict]:
    """Items whose text holds every word (any order, any case), filtered by sender (id or name part), ticket
    (key or id; "chat" for Chat), source and arrival day (YYYY-MM-DD and later). Newest first."""
    want = [w.casefold() for w in words.split()]
    out = []
    for e in items(root):
        if since and local_minute(e["came_at"])[:10] < since:
            continue
        if source and e.get("source") != source:
            continue
        if sender:
            s = sender.casefold()
            if s != str(e.get("from", "")).casefold() and s not in str(e.get("from_name", "")).casefold():
                continue
        if ticket:
            t = e.get("ticket") or {}
            if ticket.casefold() == "chat":
                if t:
                    continue
            elif ticket.casefold() not in (str(t.get("key", "")).casefold(), str(t.get("id", "")).casefold()):
                continue
        if want:
            hay = _text_of(e)
            if not all(w in hay for w in want):
                continue
        out.append(e)
        if limit is not None and len(out) >= limit:
            break
    return out


def where(e: dict) -> str:
    t = e.get("ticket") or {}
    if t.get("key") or t.get("id"):
        return t.get("key") or t.get("id")
    return {
        "refused": "nowhere",
        "point": "the call",
        "drop": "the Inbox",
        "deleted": "the bin",
        "expired": "the bin",
    }.get(e.get("reason"), "Chat")


def line(e: dict) -> str:
    """One plain line for `orch chat sorted`: when, from, what, where it went and why."""
    who = e.get("from_name") or e.get("from") or "?"
    files = e.get("files") or []
    n = len(files)
    extra = f" (+{n} file{'s' if n != 1 else ''})" if files and e.get("type") != "file" else ""
    n_moved = len(e.get("earlier") or [])
    moved = f", moved {n_moved} time{'s' if n_moved != 1 else ''}" if n_moved else ""
    when = local_minute(e["came_at"])
    if pt := e.get("point"):
        said = ", ".join(x for x in (pt.get("who"), pt.get("at")) if x)
        who = f"{pt.get('title') or 'call'}" + (f" ({said})" if said else "")
    out = (
        f"{when}  {e.get('source', '?')}  {who}: {e.get('summary', '')}{extra}\n"
        f"    -> {where(e)}: {REASONS.get(e.get('reason'), e.get('reason', ''))}{moved}  [{e['id']}]"
    )
    if g := e.get("guess"):
        t = g.get("ticket") or {}
        checked = {None: "not checked", True: "right", False: "wrong"}[g.get("right")]
        to = t.get("key") or t.get("id") or "no ticket"
        out += f"\n    guess: {to} ({g.get('score', 0)}%): {g.get('why', '')} ({checked})"
    return out
