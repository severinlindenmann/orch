"""ORCH-3060: Sorted for you in Chat (owner's pick: draft A, a quiet line under each item).

Under each thing that came in through Chat (a phone text, a workspace's message) the dashboard and the phone
show one quiet line: where it went and why, whether that was a best guess, and which helper already read it.
Move puts it somewhere else in one click and Undo puts it back. An item still in Chat with a guess nobody
answered yet gets ONE card ("Where does this go?") with the 2-3 best tickets, New ticket and Keep in Chat.

Everything here reads and writes the one stored list (inbox_sorted) and puts items on tickets the ORCH-3061
way (inbox_place.put, a person's put): no second format, no new kind of card. The card is drawn from the
list, so it is raised once per item and goes away as soon as a person decided.

Move tells the helper that had the item: not read yet = taken back from its queue (it never sees it); read
already = one short message "the person moved it, ignore it here". Only a person moves (R2: a helper uses
`orch chat put`).
"""

from __future__ import annotations

import contextlib
import hashlib
from pathlib import Path

from orch import history, inbox_place, inbox_sorted, inbox_suggest, runs, tickets
from orch.errors import Refused

OPTIONS_MAX = 3  # tickets on the card
TITLE_MAX = 80
BY = tickets.SYSTEM
VIA = "inbox"

# Plain words for the line (the reason why it is where it is). A model's guess says its own why.
WHY = {
    "named": "you named it",
    "reply": "a reply to it",
    "their_ticket": "their ticket",
    "waiting": "it was waiting on them",
    "new": "made a new ticket",
    "chat": "kept in Chat",
    "put": "moved by you",
    "guess": "best guess",
}


# ------------------------------------------------------------------ helpers


def _pid(*parts: str) -> str:
    return "p_" + hashlib.sha256(":".join(parts).encode()).hexdigest()[:16]


def _pids(mid: str, tid: str, moves: int) -> list[str]:
    """Every input id an item can have on a ticket: the relay's own (phone and workspace texts), a put's
    (inbox_place._wake) and a move back's."""
    out = [_pid(mid, tid)] + [_pid(mid, tid, "back", str(n)) for n in range(moves + 1)]
    tail = mid[2:].lower()
    if tail.replace("_", "").isalnum():
        out.insert(0, "p_" + tail)
    return out


def _title(t: dict) -> str:
    return " ".join(str(t.get("title") or "").split())[:TITLE_MAX]


def _place(t: dict | None) -> dict:
    if not t:
        return {"kind": "chat"}
    return {"kind": "ticket", "id": t["id"], "key": t.get("key") or "", "title": _title(t)}


def _load(root: Path, tid: str | None, cache: dict) -> dict | None:
    if not tid:
        return None
    if tid not in cache:
        cache[tid] = None
        with contextlib.suppress(Refused, OSError, ValueError):
            cache[tid] = tickets.load(root, tid)
    return cache[tid]


def _decided(item: dict) -> bool:
    """A person already said where the item goes (a Move, Keep in Chat, a right/wrong on its guess)."""
    lines = [item, *(item.get("earlier") or [])]
    if any(e.get("decision") == "place" and history.is_person_line(e) for e in lines):
        return True
    return (item.get("guess") or {}).get("right") is not None


def _readers(root: Path, item: dict, gid: str | None, cache: dict) -> list[dict]:
    """Where a helper already read the item: Chat and/or tickets it was on (newest place first)."""
    moves = len(item.get("earlier") or [])
    places: list[str] = []
    for e in [item, *reversed(item.get("earlier") or [])]:
        tid = (e.get("ticket") or {}).get("id") or gid
        if tid and tid not in places:
            places.append(tid)
    out = []
    for tid in places:
        with contextlib.suppress(Refused, OSError, ValueError):
            if any(runs.read_state(root, tid, _pids(item["id"], tid, moves)).values()):
                t = _load(root, tid, cache)
                out.append({"kind": "chat"} if not t or t.get("general") else _place(t))
    return out


# ------------------------------------------------------------------ the line and the card


def options(root: Path, item: dict, every: list[dict] | None = None) -> list[dict]:
    """The 2-3 best open tickets for the card: the guess first, then those sharing the most words."""
    reach = inbox_suggest.reachable(root, item, every)
    if not reach:
        return []
    out: list[dict] = []
    want = ((item.get("guess") or {}).get("ticket") or {}).get("id")
    if want:
        out += [t for t in reach if t["id"] == want]
    for t in inbox_suggest.shortlist(item, reach):
        if len(out) >= OPTIONS_MAX:
            break
        if t not in out:
            out.append(t)
    return [_place(t) for t in out[:OPTIONS_MAX]]


def view(
    root: Path, item: dict, *, gid: str | None = None, cache: dict | None = None, every=None
) -> dict | None:
    """What Chat shows under the item, or None (nothing to say: it simply stays in Chat)."""
    cache = {} if cache is None else cache
    reason = item.get("reason")
    if reason in ("refused", "point"):
        return None
    t = _load(root, (item.get("ticket") or {}).get("id"), cache)
    if t is not None and t.get("general"):
        t = None
    moved = len(item.get("earlier") or [])
    by_you = history.is_person_line(item)
    g = item.get("guess") or {}
    out: dict = {"id": item["id"], "where": _place(t), "moved": moved, "by_you": by_you}
    if t is not None:
        best = reason == "guess" and g.get("by") == "model"
        why = WHY.get(reason, "")
        if reason == "guess":
            why = str(g.get("why") or "") or WHY["guess"]
        if by_you and reason in ("put", "chat"):
            why = WHY["put"]
        out.update(why=why, best_guess=best)
    elif g and not _decided(item):
        opts = options(root, item, every)
        if not opts:
            return None
        out.update(
            why="orch is not sure"
            if not g.get("ticket") or g.get("score", 0) < inbox_suggest.SURE
            else "best guess",
            best_guess=g.get("by") == "model",
            unsure={"options": opts, "guess_why": str(g.get("why") or "")},
        )
    elif moved and by_you:
        out.update(why="kept in Chat by you", best_guess=False)
    else:
        return None
    if "unsure" not in out:  # Move's suggestions: the best tickets other than where it is
        here = out["where"].get("id")
        out["options"] = [o for o in options(root, item, every) if o.get("id") != here][:OPTIONS_MAX]
    out["read_by"] = _readers(root, item, gid, cache)
    if moved:
        prev = item["earlier"][-1]
        pt = _load(root, (prev.get("ticket") or {}).get("id"), cache)
        out["back"] = _place(None if pt is None or pt.get("general") else pt)
    return out


def attach(root: Path, messages: list[dict]) -> list[dict]:
    """The Chat messages, each with its `sorted` line when it has one (copies; the day file is untouched)."""
    ids = {m.get("id") for m in messages if isinstance(m, dict)}
    try:
        rows = {e["id"]: e for e in inbox_sorted.items(root) if e["id"] in ids}
    except (OSError, ValueError):
        return messages
    if not rows:
        return messages
    gid, cache = tickets.general_id(root), {}
    every = None
    out = []
    for m in messages:
        item = rows.get(m.get("id")) if isinstance(m, dict) else None
        v = None
        if item is not None:
            with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
                if every is None:
                    every = tickets.list_all(root)
                v = view(root, item, gid=gid, cache=cache, every=every)
        out.append({**m, "sorted": v} if v else m)
    return out


def needs_you(messages: list[dict]) -> int:
    """How many unsure cards wait in these (attached) messages."""
    return sum(1 for m in messages if isinstance(m, dict) and (m.get("sorted") or {}).get("unsure"))


# ------------------------------------------------------------------ move


def _let_go(root: Path, tid: str, item: dict, to_words: str) -> str:
    """The helper that had the item: not read = take it back; read = tell it to ignore it. Returns what
    happened: "taken back", "told" or ""."""
    moves = len(item.get("earlier") or [])
    state = runs.read_state(root, tid, _pids(item["id"], tid, moves))
    for pid, read in state.items():
        if not read:
            with contextlib.suppress(Refused, OSError):
                runs.pending_discard(root, tid, pid)
    if not any(state.values()):
        return "taken back" if state else ""
    what = inbox_sorted._line(item.get("summary"), 120)
    note = (
        f'The person moved the inbox item "{what}" to {to_words}. Ignore it here; it is not part of this '
        "ticket any more."
    )
    with contextlib.suppress(Refused, OSError):
        runs.pending_add(root, tid, BY, "message", note, VIA, _pid(item["id"], tid, "gone", str(moves)))
    return "told"


def _words_for(t: dict | None) -> str:
    return "Chat" if t is None else f"{t.get('key') or t['id']} ({_title(t)})"


MOVED_OFF = "the item it was made for moved to "


def _request_q(t: dict, mid: str) -> dict | None:
    """The 'Work on it?' question of the ticket orch made only for item `mid` (a workspace's new request)."""
    r = (t.get("ext") or {}).get("relay") or {}
    if r.get("request_message") != mid:
        return None
    return next((q for q in t.get("questions") or [] if q.get("kind") == "relay:request"), None)


def _close_request(root: Path, old: dict, mid: str, to_words: str, by: str) -> str:
    """ORCH-3470: the person moved the item off the ticket orch made only for it. Its open 'Work on it?'
    question is discarded (the person's own settle) and the ticket dropped, so no Yes there starts a helper on
    an item that now lives elsewhere. Returns the question id ("" when there was nothing open)."""
    q = _request_q(old, mid)
    if q is None or q.get("answer") is not None or old.get("status") in tickets.CLOSED:
        return ""
    tickets.discard(root, old["id"], q["id"], by, VIA)

    def drop(tk):
        tk.setdefault("ext", {}).setdefault("relay", {})["moved_off"] = q["id"]  # Undo knows it by this
        if tk["status"] not in tickets.CLOSED:
            tk["status"], tk["waiting_on"] = "dropped", None
        tickets.add_history(tk, by, f"Dropped: {MOVED_OFF}{to_words}. Undo brings it back.")

    tickets.apply_op(root, old["id"], drop, by=by)
    return q["id"]


def _reopen_request(root: Path, t: dict, mid: str, by: str) -> str:
    """ORCH-3470: Undo of _close_request (the item moved back): the question is open again, the ticket waits
    for the person's OK, and the held pickup holds again. Returns the question id ("" when not ours)."""
    from orch import relay  # relay imports inbox_sorted

    q = _request_q(t, mid)
    r = (t.get("ext") or {}).get("relay") or {}
    if q is None or r.get("moved_off") != q["id"] or not q.get("taken_back"):
        return ""
    if not tickets.reopen_question(root, t["id"], q["id"], by, f"Undo: {q['id']} is open again"):
        return ""

    def unmark(tk):
        ((tk.get("ext") or {}).get("relay") or {}).pop("moved_off", None)

    tickets.apply_op(root, t["id"], unmark, by=by)

    def hold(data):
        rec = data.get(mid)
        if not isinstance(rec, dict):
            rec = data[mid] = {
                "from": r.get("from"),
                "ticket": t["id"],
                "general": False,
                "at": tickets.now(),
                "new": True,
            }
        rec.pop("not_started", None)
        rec["hold"] = q["id"]

    with contextlib.suppress(Refused, OSError), relay.locked(root):
        relay._pickups_edit(root, hold)
    return q["id"]


def move(root: Path, mid: str, to: str, *, by: str, title: str = "") -> dict:
    """A person moves item `mid` to a ticket (key or id), to "chat" (Keep in Chat) or to "new" (a new ticket
    named `title`, else the item's summary). Returns {id, from, to, changed, old_helper, started, why_not}."""
    if not str(by).startswith("human:"):
        raise Refused("Only a person moves an item. A helper uses: orch chat put <id> <ticket>")
    item = inbox_place._item(root, mid)
    cache: dict = {}
    gid = tickets.general_id(root)
    old = _load(root, (item.get("ticket") or {}).get("id"), cache)
    if old is not None and old.get("general"):
        old = None
    if to == "new":
        name = " ".join(str(title or item.get("summary") or "From the inbox").split())[:200]
        to = tickets.create(root, name, by)["id"]
    if to == "chat":
        target = None
    else:
        tid = tickets.resolve(root, to)
        if not tid:
            raise Refused(f"No ticket {to}. Find it: orch ticket list")
        target = tickets.load(root, tid)
        if target.get("general"):
            target = None
    res: dict = {
        "id": mid,
        "from": _place(old),
        "to": _place(target),
        "changed": False,
        "old_helper": "",
        "started": "",
        "request": "",
    }
    same = (old or {}).get("id") == (target or {}).get("id")
    if same and not (target is None and item.get("guess") and not _decided(item)):
        res["why_not"] = "it is there already"
        return res
    if target is None:
        inbox_sorted.place(root, item, None, "chat", by=by)
    else:
        had = mid in (((target.get("ext") or {}).get("relay") or {}).get("messages") or [])
        if had:
            # moved back to where it was: the list says so, its helper gets it again (a short note when it had
            # read it before, else the whole item: its queued input was taken back on the way out)
            inbox_sorted.place(root, item, {"id": target["id"], "key": target.get("key")}, "put", by=by)
            if _reopen_request(root, target, mid, by):
                res["request"] = "open again"
            moves = len(item.get("earlier") or [])
            if any(runs.read_state(root, target["id"], _pids(mid, target["id"], moves)).values()):
                what = inbox_sorted._line(item.get("summary"), 120)
                note = f'The person moved the inbox item "{what}" back here.'
            else:
                msg = inbox_place._message(root, mid)
                names = [p.name for p in inbox_place._saved_files(root, mid)]
                note = inbox_place._note(item, inbox_place._words(item, msg), "person", names)
            with contextlib.suppress(Refused, OSError):
                runs.pending_add(
                    root, target["id"], BY, "message", note, VIA, _pid(mid, target["id"], "back", str(moves))
                )
        else:
            p = inbox_place.put(root, mid, target["id"], how="person", by=by)
            res["started"] = p.get("started", "")
            if p.get("why_not"):
                res["why_not"] = p["why_not"]
    res["changed"] = True
    if not same:
        before = old["id"] if old is not None else gid
        if before:
            res["old_helper"] = _let_go(root, before, item, _words_for(target))
        if old is not None:
            with contextlib.suppress(Refused, OSError, ValueError):
                tickets.log(root, old["id"], f"An inbox item moved to {_words_for(target)} ({mid}).", by)
            with contextlib.suppress(Refused, OSError, ValueError):
                if _close_request(root, tickets.load(root, old["id"]), mid, _words_for(target), by):
                    res["request"] = "closed"
                    res["request_ticket"] = old.get("key") or old["id"]
    return res


def text(res: dict) -> str:
    """Plain words for `orch chat move`."""
    to = res["to"]
    where = "Chat" if to["kind"] == "chat" else f"{to['key'] or to['id']} ({to['title']})"
    if not res["changed"]:
        return f"{res['id']} is in {where} already."
    out = f"Moved {res['id']} to {where}."
    if res["old_helper"] == "told":
        out += " The helper that read it was told to ignore it."
    elif res["old_helper"] == "taken back":
        out += " Its helper had not read it yet: taken back."
    if res.get("request") == "closed":
        key = res["request_ticket"]
        out += f" {key} was made only for it: its Work on it question is closed and it is dropped."
    elif res.get("request") == "open again":
        out += " Its Work on it question is open again."
    if res.get("why_not"):
        out += f" No helper started: {res['why_not']}."
    back = res["from"]
    undo = "chat" if back["kind"] == "chat" else back["key"] or back["id"]
    return out + f" Undo: orch chat move {res['id']} {undo}"
