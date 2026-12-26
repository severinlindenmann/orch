"""Find a ticket from the phone (ORCH-5923, contracts/relay-api.md "Find a ticket"): the phone holds only the
newest tickets, so its search also asks the computers. The words come as a phone text (`body.find`), are
looked up in the ticket index (key, title and the first lines of the note) and answered with one
`orch.msg/2` `state` `found` to the person's devices: at most HITS_MAX tickets with id, key, title, status
and time, nothing else of them. Hidden tickets (Chat, Manager, sessions) are not in the index rows, so
they never leave this computer. A ticket found here may then be opened on that phone
(phone_view._loadable)."""

from __future__ import annotations

import contextlib
import re
import time
import unicodedata
from pathlib import Path

from orch import phone_results, phone_view, ticketindex
from orch.errors import Refused

ASKS = ["find"]  # what this orch answers when a phone asks (PATCH /v1/me `phone_asks`, chatstate._declare)
HITS_MAX = 20
CHECK_MAX = 200  # matches read again as the phone may see them (_fits); `more` counts up to here
WORDS_MAX = 200
FIND_AGE = 30  # seconds: the person has long stopped looking at the search
FOUND_KEEP = 300  # tickets a phone's searches found, kept so that it may open them later
_PHONE = re.compile(r"ph_[a-z0-9]{10}")
_CID = re.compile(r"[0-9a-fA-F-]{36}")
_TID = re.compile(r"t_[a-z0-9]{6,16}")
_KEY = re.compile(r"[A-Z][A-Z0-9]{0,9}-[0-9]{1,7}")


def plain(text) -> str:
    """Lower case without accents: "zurich" finds "Zürich"."""
    s = str(text or "")
    if s.isascii():
        return s.lower()
    split = unicodedata.normalize("NFKD", s.casefold())
    return "".join(c for c in split if not unicodedata.combining(c))


def _at(row: dict) -> str:
    """When it was finished, else when it last changed."""
    for k in ("done_at", "closed_at", "updated_at", "created_at"):
        if phone_view._TIME.fullmatch(str(row.get(k) or "")):
            return row[k]
    return ""


def matches(root: Path, words: str) -> list[dict]:
    """The index rows every word is in: the exact key first, then all words in key and title, then with the
    note; the newest first in each."""
    asked = plain(words)
    parts = asked.split()
    if not parts:
        return []
    ranked: tuple[list, list, list] = ([], [], [])
    for r in ticketindex.rows(root):
        key = plain(r.get("key"))
        head = f"{key} {plain(r.get('title'))}"
        if key and key == asked.strip():
            ranked[0].append(r)
        elif all(p in head for p in parts):
            ranked[1].append(r)
        elif r.get("note_head"):
            text = f"{head} {plain(r['note_head'])}"
            if all(p in text for p in parts):
                ranked[2].append(r)
    return [r for group in ranked for r in sorted(group, key=_at, reverse=True)]


def _fits(row: dict, parts: list[str], h) -> bool:
    """Do the words still match with every saved key and password hidden? A hit (or the count) for a hidden
    value would confirm it, a few letters at a time."""
    from orch.phone_view import redact

    def seen(text) -> str:
        return h.hide_text(redact(h.hide_text(str(text or ""))))

    note = str(row.get("note_head") or "")
    if len(note) >= ticketindex.NOTE_HEAD:  # the index cut it: half a key at the end is one no check knows
        note = h.drop_trailing_prefix(note)  # a saved key may be several words
        note = note[: -len(note.split()[-1])] if note.split() and not note[-1].isspace() else note
    key = str(row.get("key") or "")
    key = key if _KEY.fullmatch(key) else ""
    text = plain(f"{key} {seen(row.get('title'))} {seen(note)}")
    return all(p in text for p in parts)


def search(root: Path, words: str) -> dict | None:
    """{hits, more?} for the phone. None: the saved keys can't be hidden right now, so nothing leaves."""
    from orch import relay

    h = phone_results.value_hider(root)
    if h is None:
        return None
    parts = plain(words).split()
    hits: list[dict] = []
    more = 0
    for r in matches(root, words)[:CHECK_MAX]:
        if not _TID.fullmatch(str(r["id"])) or not _at(r) or not _fits(r, parts, h):
            continue
        if len(hits) == HITS_MAX:
            more += 1
            continue
        title = " ".join(phone_view._clip(r.get("title") or "", 200, h).split()) or "Ticket"
        hit = {"id": r["id"], "title": title, "status": phone_view._status(r), "at": _at(r)}
        if _KEY.fullmatch(str(r.get("key") or "")):
            hit["key"] = r["key"]
        try:  # a title that can't be shown safely keeps only its own ticket off the list
            if h.hide_json(hit) != hit:
                continue
            relay.scan_outgoing(root, hit, "request")
        except Refused:
            continue
        hits.append(hit)
    out: dict = {"hits": hits}
    if more:
        out["more"] = more
    return out


def queue_find(root: Path, body: dict, phone: str, mid: str) -> str:
    """A phone asked for tickets with these words. Kept for sync_finds, which answers outside the relay
    lock. Only the newest search of a phone counts: the person typed on. Returns the note for the inbox."""
    find = body.get("find")
    words = find.get("words") if isinstance(find, dict) else None
    cid = body.get("client_id")
    if not (
        isinstance(words, str)
        and words.strip()
        and len(words) <= WORDS_MAX
        and isinstance(cid, str)
        and _CID.fullmatch(cid)
        and _PHONE.fullmatch(phone)
    ):
        return "refused: not a search"

    def put(st):
        finds = st.get("finds") if isinstance(st.get("finds"), dict) else {}
        st["finds"] = {**finds, phone: {"find": cid, "words": words, "message": mid, "at": time.time()}}

    phone_view.update_state(root, put)
    return "a phone searched the tickets"


def _message(own: str, cid: str, mid: str, found: dict) -> dict:
    from orch import chatstate, commands, relay

    now = chatstate._now_iso()
    return {
        "schema": chatstate.SCHEMA_V2,
        "id": relay.new_id(),
        "from": own,
        "to": "phones",  # onesend sends it once, to `person`
        "chat": commands.general_chat(own),
        "reply_to": mid,
        "created_at": now,
        "kind": "state",
        "subtype": "found",
        "state": {"at": now, "found": {"find": cid, **found}},
    }


def sync_finds(root: Path, now: float | None = None) -> int:
    """Answer the searches phones asked for (queue_find). One older than FIND_AGE is dropped; while the relay
    is away it waits for the next pull. Returns how many were answered."""
    from orch import chatstate, onesend, relay

    now = time.time() if now is None else now
    finds = phone_view.load_state(root).get("finds")
    if not isinstance(finds, dict) or not finds:
        return 0
    own = chatstate._own(root)
    phones = {p.get("id") for p in relay._read_dir(root).get("phones", [])}
    over, sent = set(), 0
    for ph, x in finds.items():
        x = x if isinstance(x, dict) else {}
        if own is None or ph not in phones or not 0 <= now - float(x.get("at") or 0) <= FIND_AGE:
            over.add(x.get("message"))
            continue
        found = search(root, str(x.get("words")))
        if found is None:
            continue  # tried again next pull, until FIND_AGE
        _may_open(root, ph, [h["id"] for h in found["hits"]], phones)  # first: the person taps at once
        try:
            onesend.send(root, _message(own, str(x.get("find")), str(x.get("message")), found))
            sent += 1
        except Refused as e:
            if relay._unreachable(e):
                break
            relay.log_send_failure(root, "tickets found for the phone", e)
        over.add(x.get("message"))

    def drop(st):  # only what was answered here: a newer search of the same phone stays
        now_there = st.get("finds") if isinstance(st.get("finds"), dict) else {}
        kept = {p: y for p, y in now_there.items() if isinstance(y, dict) and y.get("message") not in over}
        st["finds"] = kept
        if not kept:
            st.pop("finds")

    phone_view.update_state(root, drop)
    return sent


def _may_open(root: Path, phone: str, ids: list[str], phones: set) -> None:
    if not ids:
        return

    def put(st):
        old = st.get("found") if isinstance(st.get("found"), dict) else {}
        mine = old.get(phone) if isinstance(old.get(phone), list) else []
        kept = {p: v for p, v in old.items() if p in phones}
        st["found"] = {**kept, phone: list(dict.fromkeys([*ids, *mine]))[:FOUND_KEEP]}

    with contextlib.suppress(Refused):
        phone_view.update_state(root, put)


def was_found(state: dict, tid: str, phone: str) -> bool:
    """A search of this phone listed that ticket."""
    found = state.get("found")
    mine = found.get(phone) if isinstance(found, dict) else None
    return isinstance(mine, list) and tid in mine
