"""ORCH-3060: Sorted for you in Chat (owner's pick: draft A, a quiet line under each item).

Under each thing that came in through Chat (a phone text, a workspace's message) the dashboard and the phone
show one quiet line: where it went and why, whether that was a best guess, and which helper already read it.
Move puts it somewhere else in one click and Undo puts it back. An item still in Chat with a guess nobody
answered yet gets ONE card ("Where does this go?") with the 2-3 best tickets, New ticket and Keep in Chat.

Everything here reads and writes the one stored list (inbox_sorted) and puts items on tickets the ORCH-3061
way (inbox_place.put, a person's put): no second format, no new kind of card. The card is drawn from the
list, so it is raised once per item and goes away as soon as a person decided.

Move tells the helper that had the item: not read yet = taken back from its queue (it never sees it); read
already = one short message "the person moved it, ignore it here". Only a person moves (R2: a helper
puts what is on no ticket yet: `orch chat put`).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from pathlib import Path

from orch import history, inbox_place, inbox_sorted, inbox_suggest, runs, startrule, tickets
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
    "together": "sent together with their request",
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


def options(root: Path, item: dict, every: list[dict] | None = None, memo: dict | None = None) -> list[dict]:
    """The 2-3 best open tickets for the card: the guess first, then those sharing the most words."""
    reach = inbox_suggest.reachable(root, item, every, memo)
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
        opts = options(root, item, every, cache)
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
    elif item.get("source") == "workspace" and reason == "chat" and item.get("type") == "text":
        # ORCH-5124: what another workspace wrote and orch kept in Chat (a chat line, an answer to a text
        # sent for no ticket): one quiet line with Move, so the person makes a ticket of it when it is work
        out.update(why="no ticket", best_guess=False)
    else:
        return None
    if "unsure" not in out:  # Move's suggestions: the best tickets other than where it is
        here = out["where"].get("id")
        out["options"] = [o for o in options(root, item, every, cache) if o.get("id") != here][:OPTIONS_MAX]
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


def _card(t: dict) -> dict | None:
    """The card a message may wait on: a request's, or that of a task handed over (ORCH-6417)."""
    kinds = ("relay:request", "relay:allow")
    return next((q for q in t.get("questions") or [] if q.get("kind") in kinds), None)


def _others_wait(root: Path, t: dict, qid: str, mid: str, to_words: str, held: bool) -> tuple | None:
    """ORCH-5523: a follow-up about the same ticket of theirs is held on the same 'Work on it?' card. Lets go
    of the moved item's own held pickup there, so the person's later Yes never starts it. Returns (how many
    other messages still wait, whether the moved item was waiting), or None when the list cannot be read."""
    from orch import relay  # relay imports inbox_sorted

    left = ((t.get("ext") or {}).get("relay") or {}).get("left") or []
    others: list[str] = []
    mine: list[str] = []

    def fn(data):
        def on_card(k):
            v = data.get(k)
            return isinstance(v, dict) and v.get("ticket") == t["id"] and v.get("hold") == qid

        others.extend(k for k in data if k != mid and k not in left and on_card(k))
        if on_card(mid):
            mine.append(mid)
            del data[mid]["hold"]
            data[mid]["not_started"] = f"the person moved it to {to_words}"[:200]

    try:
        with contextlib.nullcontext() if held else relay.locked(root):  # not reentrant
            relay._pickups_edit(root, fn)
    except (OSError, Refused):  # the list is busy or unreadable
        return None
    return len(others), bool(mine)


def _close_request(root: Path, old: dict, mid: str, to_words: str, by: str, held: bool = False) -> dict:
    """ORCH-3470: the person moved the item off the ticket orch made only for it. Its open 'Work on it?'
    question is discarded (the person's own settle) and the ticket dropped, so no Yes there starts a helper on
    an item that now lives elsewhere. ORCH-5523: while other messages wait on that card, the ticket and its
    question stay for them; the last one to leave closes it. Returns {} (nothing to do), {"closed": question
    id} or {"kept": how many wait}."""
    q = _card(old)
    if q is None or q.get("answer") is not None or old.get("status") in tickets.CLOSED:
        return {}
    own = ((old.get("ext") or {}).get("relay") or {}).get("request_message") == mid
    gone = ((old.get("ext") or {}).get("relay") or {}).get("moved_off") == q["id"]  # the request left before
    found = _others_wait(root, old, q["id"], mid, to_words, held)
    if found is None:  # the request's own card closes, as before; never a Yes that starts the moved item
        found = (0, False) if own else None
    if found is None:  # not let go now: the ticket remembers it left, and the next pass drops its hold
        # ORCH-5584: always, asking no list first (one may be unreadable, the ticket's keeps only the newest);
        # an extra mark can only hold something back for the person's OK
        def note(tk):
            r = tk.setdefault("ext", {}).setdefault("relay", {})
            r["left"] = sorted({*(r.get("left") or []), mid})

        tickets.apply_op(root, old["id"], note, by=by)
        return {}
    wait, waited = found
    if not (own or waited or (gone and not wait)):
        return {}

    def drop(tk):  # first: the marker lets Undo find it even if the discard below fails
        r = tk.setdefault("ext", {}).setdefault("relay", {})
        if own:
            r["moved_off"] = q["id"]
        else:
            r["left"] = sorted({*(r.get("left") or []), mid})
        if wait or not (own or gone):
            return
        if tk["status"] not in tickets.CLOSED:
            tk["status"], tk["waiting_on"] = "dropped", None
        tickets.add_history(tk, by, f"Dropped: {MOVED_OFF}{to_words}. Undo brings it back.")

    tickets.apply_op(root, old["id"], drop, by=by)
    if wait:
        return {"kept": wait}
    if not (own or gone):
        return {}
    tickets.discard(root, old["id"], q["id"], by, VIA)
    return {"closed": q["id"]}


def _reopen_request(root: Path, t: dict, mid: str, by: str, held: bool = False) -> str:
    """ORCH-3470: Undo of _close_request (the item moved back): the question is open again, the ticket waits
    for the person's OK, and the held pickup holds again. Returns the question id ("" when not ours)."""
    from orch import relay  # relay imports inbox_sorted

    q = _card(t)
    r = (t.get("ext") or {}).get("relay") or {}
    if q is None:
        return ""
    own = r.get("request_message") == mid and r.get("moved_off") == q["id"]
    follow_up = mid in (r.get("left") or [])  # ORCH-5523
    if not own and not follow_up:
        return ""
    if q.get("answer") is not None and q.get("taken_back") is None:
        return ""  # the person answered the card while the item was away: that answer does not start it

    def hold(data):  # first: a held pickup on a question still settled is dropped again, never started
        rec = data.get(mid)
        if not isinstance(rec, dict) or rec.get("ticket") != t["id"]:  # none, or the one of where it was
            rec = data[mid] = {
                "from": r.get("from"),
                "ticket": t["id"],
                "general": False,
                "at": tickets.now(),
                "new": True,
            }
        rec.pop("not_started", None)
        rec["hold"] = q["id"]

    with contextlib.nullcontext() if held else relay.locked(root):  # not reentrant
        relay._pickups_edit(root, hold)
    if not tickets.reopen_question(root, t["id"], q["id"], by, f"Undo: {q['id']} is open again"):
        return ""

    def mark(tk):
        rel = tk.setdefault("ext", {}).setdefault("relay", {})
        rel["left"] = [m for m in rel.get("left") or [] if m != mid]
        if not own and r.get("moved_off"):  # the request is still elsewhere: its own Undo needs this
            rel["moved_off"] = r["moved_off"]

    tickets.apply_op(root, t["id"], mark, by=by)
    return q["id"]


def _answer_for_a_wait(root: Path, item: dict, t: dict, by: str) -> bool:
    """ORCH-5722: a workspace's message a person moved onto a ticket that waits for something other than the
    person's own answer may be what it waits for: its helper gets it on the next pass, as when the same
    message lands there by its reply link. Never for a point of a call, a person who may not start work, or
    a ticket that asks its person something (their answer comes first)."""
    from orch import dispatcher, people

    return (
        item.get("source") == "workspace"
        and isinstance(item.get("from"), str)
        and not item.get("point")
        and t.get("status") == "waiting"
        and bool(t.get("waiting_on"))
        and not dispatcher._open_question(t)
        and bool(startrule.ask("peer_moved", t, sender=people.person_may(root, by, "start")))
    )


def _pickup_moved(
    root: Path, item: dict, left: str | None, to: dict | None, to_words: str, held: bool
) -> bool:
    """ORCH-5722: the pickup list follows a person's move of a workspace's message. `to`: the waiting ticket
    whose helper the next pass starts with it (a fresh pickup, as `orch relay move` makes one). Else the
    pickup such a move made for the ticket it now leaves (`left`) starts nothing any more.
    False: the list could not be written, so no start may be promised."""
    from orch import relay  # relay imports inbox_sorted

    mid = item["id"]

    def fn(data):
        rec = data.get(mid)
        if to is not None:
            data[mid] = {
                "from": item["from"],
                "ticket": to["id"],
                "general": False,
                "at": tickets.now(),
                "rule": "put",
            }
        elif (
            isinstance(rec, dict)
            and rec.get("ticket") == left
            and rec.get("rule") == "put"
            and not (rec.get("run") or rec.get("not_started") or rec.get("hold"))
        ):
            rec["not_started"] = f"the person moved it to {to_words}"[:200]

    with contextlib.suppress(OSError, Refused):  # the list is busy: the note is on the ticket either way
        with contextlib.nullcontext() if held else relay.locked(root):  # not reentrant
            relay._pickups_edit(root, fn)
        return True
    return False


OFF = "An inbox item moved to "
UNDONE = "Undo: the item it was made for is back"


def _own_line(e: dict) -> bool:
    """A line a New ticket and its Undo write themselves; any other but orch's own is work on it."""
    text = str(e.get("text") or "")
    return (
        e.get("by") == tickets.SYSTEM
        or text in ("Created", tickets.HUMAN_REVIEW_OFF)
        or text.startswith((OFF, f"Dropped: {MOVED_OFF}", UNDONE))
    )


def _untouched(root: Path, t: dict, mid: str) -> bool:
    """Nobody worked on the ticket New ticket made for item `mid`: not started, no step, no other item, and no
    line of a person or a helper (every write of theirs leaves one). A line whose writer is not sure counts
    as work on it: the ticket stays."""
    return (
        t.get("status") == "open"
        and not t.get("checklist")
        and set(((t.get("ext") or {}).get("relay") or {}).get("messages") or []) <= {mid}
        and all(_own_line(e) for e in history.lines(root, t))
    )


def _drop_made(root: Path, old: dict, mid: str, to_words: str, by: str) -> bool:
    """ORCH-5528: Undo of New ticket. The ticket this move made for the item (`made_for`) is dropped when the
    item leaves it, unless somebody worked on it. True when it was dropped."""
    if ((old.get("ext") or {}).get("relay") or {}).get("made_for") != mid:
        return False  # a ticket the person made, or one it was only put on
    if runs.snapshot(root, old["id"]).held or tickets.open_children(root, old["id"]):
        return False

    def drop(tk):  # looked at again under the ticket's lock
        if not _untouched(root, tk, mid):
            return tickets.NO_WRITE
        tk["status"], tk["waiting_on"] = "dropped", None
        tk["ext"]["relay"]["made_off"] = True
        line = f"Dropped: {MOVED_OFF}{to_words}. Undo brings it back."
        tickets.add_history(tk, by, line, moved=("open", "dropped"))
        return True

    return tickets.apply_op(root, old["id"], drop, by=by)[1] is True


def _reopen_made(root: Path, t: dict, by: str) -> bool:
    """ORCH-5528: the item is back on the ticket _drop_made dropped: it is open again."""

    def reopen(tk):
        r = (tk.get("ext") or {}).get("relay") or {}
        if not r.pop("made_off", None) or tk.get("status") != "dropped":
            return tickets.NO_WRITE
        tk["status"] = "open"
        tickets.add_history(tk, by, UNDONE, moved=("dropped", "open"))
        return True

    return tickets.apply_op(root, t["id"], reopen, by=by)[1] is True


def move(root: Path, mid: str, to: str, *, by: str, title: str = "", held: bool = False) -> dict:
    """A person moves item `mid` to a ticket (key or id), to "chat" (Keep in Chat) or to "new" (a new ticket
    named `title`, else the item's summary). Returns {id, from, to, changed, old_helper, started, why_not} and
    `made` ("dropped" or "open again") when the ticket New ticket made went with it."""
    if not str(by).startswith("human:"):
        raise Refused(
            "Only a person moves an item. A helper puts one that is on no ticket yet: "
            "orch chat put <id> <ticket>"
        )
    item = inbox_place._item(root, mid)
    cache: dict = {}
    gid = tickets.general_id(root)
    old = _load(root, (item.get("ticket") or {}).get("id"), cache)
    if old is not None and old.get("general"):
        old = None
    if to == "new":
        name = " ".join(str(title or item.get("summary") or "From the inbox").split())[:200]
        from orch import inbox_drop

        ext = {} if inbox_drop.is_own(item) else {"relay": inbox_drop.mark_outside({})}
        ext.setdefault("relay", {})["made_for"] = mid  # ORCH-5528: Undo finds the ticket it made
        to = tickets.create(root, name, by, ext=ext)["id"]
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
    # a workspace's text starts its helper only through its row in the pickup list, whose gates it keeps
    peer = {"kind": "peer_text", "msg": mid} if item.get("source") == "workspace" else None
    wake = None  # ORCH-5722: the waiting ticket whose helper the next pass starts with the item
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
            with contextlib.suppress(Refused, OSError, ValueError):
                if _reopen_request(root, target, mid, by, held):
                    res["request"] = "open again"
            with contextlib.suppress(Refused, OSError, ValueError):
                if _reopen_made(root, target, by):
                    res["made"] = "open again"
            moves = len(item.get("earlier") or [])
            if any(runs.read_state(root, target["id"], _pids(mid, target["id"], moves)).values()):
                what = inbox_sorted._line(item.get("summary"), 120)
                note = f'The person moved the inbox item "{what}" back here.'
            else:
                msg = inbox_place._message(root, mid)
                names = [p.name for p in inbox_place._saved_files(root, mid)]
                note = inbox_place._note(item, inbox_place._words(item, msg), "person", names)
            with contextlib.suppress(Refused, OSError):
                pid = _pid(mid, target["id"], "back", str(moves))
                runs.pending_add(root, target["id"], BY, "message", note, VIA, pid, wake=peer)
        else:
            p = inbox_place.put(root, mid, target["id"], how="person", by=by)
            res["started"] = p.get("started", "")
            if p.get("why_not"):
                res["why_not"] = p["why_not"]
            if p.get("put") and not res["started"] and _answer_for_a_wait(root, item, target, by):
                # the ticket waits and this may be its answer: queued for its helper (the id a put's wake
                # has, so a move away takes it back); the pickup is made last, below
                msg = inbox_place._message(root, mid)
                names = [f.name for f in inbox_place._saved_files(root, mid)]
                note = inbox_place._note(item, inbox_place._words(item, msg), "person", names)
                with contextlib.suppress(Refused, OSError):
                    pid = _pid(mid, target["id"])
                    runs.pending_add(root, target["id"], BY, "message", note, VIA, pid, wake=peer)
                    wake = target
    res["changed"] = True
    if not same:
        before = old["id"] if old is not None else gid
        if before:
            res["old_helper"] = _let_go(root, before, item, _words_for(target))
        if old is not None:
            with contextlib.suppress(Refused, OSError, ValueError):
                tickets.log(root, old["id"], f"{OFF}{_words_for(target)} ({mid}).", by)
            with contextlib.suppress(Refused, OSError, ValueError):
                done = _close_request(root, tickets.load(root, old["id"]), mid, _words_for(target), by, held)
                if done:
                    res["request"] = "closed" if "closed" in done else "kept"
                    res["request_ticket"] = old.get("key") or old["id"]
                if done.get("kept"):
                    res["request_waiting"] = done["kept"]
            with contextlib.suppress(Refused, OSError, ValueError):
                if _drop_made(root, old, mid, _words_for(target), by):
                    res["made"] = "dropped"
    if item.get("source") == "workspace" and (wake is not None or not same):
        # last: after the request ticket it left let go of its own pickup
        listed = _pickup_moved(
            root, item, old["id"] if old is not None else gid, wake, _words_for(target), held
        )
        if wake is not None and listed:
            res["started"], _ = "next", res.pop("why_not", None)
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
    elif res.get("request") == "kept":
        n = res["request_waiting"]
        more = "1 more message waits" if n == 1 else f"{n} more messages wait"
        out += f" {res['request_ticket']} stays open: {more} there for your answer."
    elif res.get("request") == "open again":
        out += " Its Work on it question is open again."
    if res.get("made") == "dropped":
        out += f" {res['from']['key'] or res['from']['id']} was made only for it: it is dropped."
    elif res.get("made") == "open again":
        out += " That ticket is open again."
    if res.get("started") == "next":
        out += f" {to['key'] or to['id']} was waiting: its helper gets this next."
    elif res.get("why_not"):
        out += f" No helper started: {res['why_not']}."
    back = res["from"]
    undo = "chat" if back["kind"] == "chat" else back["key"] or back["id"]
    return out + f" Undo: orch chat move {res['id']} {undo}"


# ------------------------------------------------------------------ the phone (ORCH-3430)

PHONE_SORTED_MAX = 2048  # bytes of compact UTF-8 JSON (message.schema.json `sorted`, the relay's cap)
PHONE_LINE = 120  # characters of a title or why on the wire
_KEY = re.compile(r"[A-Z0-9]{2,4}-[1-9][0-9]{0,8}")


def _wire_place(p: dict, line, fallback: bool = False) -> dict | None:
    """A `place` for the phone. `line` makes one plain line of a title (or None when it cannot be cleared: the
    option is left out; the place the item is on falls back to its key)."""
    if (p or {}).get("kind") != "ticket" or not p.get("id"):
        return {"kind": "chat"}
    key = str(p.get("key") or "")
    key = key if _KEY.fullmatch(key) else ""
    title = line(str(p.get("title") or "")) or (fallback and (key or "a ticket")) or None
    if not title:
        return None
    out = {"kind": "ticket", "ticket": p["id"], "title": title[:PHONE_LINE]}
    if key:
        out["key"] = key
    return out


def phone_sorted(view: dict | None, line, *, sent_before: bool = False) -> tuple[str, dict] | None:
    """What the phone that wrote an item gets for the Chat line `view` (relay-api.md "Sorted for you on the
    phone"): (body.text, body.sorted), or None when there is nothing to send. A line that had something to
    say once and has nothing now becomes "In Chat" with no why, so the phone takes its line away."""
    if view is None:
        return ("In Chat", {"where": {"kind": "chat"}}) if sent_before else None
    where = _wire_place(view.get("where") or {}, line, fallback=True)
    out: dict = {"where": where}
    if why := line(str(view.get("why") or "")):
        out["why"] = why[:PHONE_LINE]
    out["best_guess"] = bool(view.get("best_guess"))
    raw = view.get("options") or []
    if view.get("unsure"):
        out["unsure"] = True
        raw = (view["unsure"].get("options") if isinstance(view["unsure"], dict) else None) or []
    opts = [
        o
        for o in (_wire_place(p, line) for p in raw if isinstance(p, dict))
        if o and o.get("kind") == "ticket"
    ]
    if opts:
        out["options"] = opts[:OPTIONS_MAX]

    def size() -> int:
        return len(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode())

    while size() > PHONE_SORTED_MAX and out.get("options"):
        out["options"].pop()
        if not out["options"]:
            del out["options"]
    if size() > PHONE_SORTED_MAX:
        out.pop("why", None)
        out["where"] = _wire_place(view.get("where") or {}, lambda t: None, fallback=True)
    if out.get("unsure"):
        text = "Where does this go?"
    elif where["kind"] == "ticket":
        text = f"Added to {where.get('key') or where['title']}"[:200]
    else:
        text = "Kept in Chat" if out.get("why") else "In Chat"
    return text, out
