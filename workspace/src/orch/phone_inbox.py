"""ORCH-4005: the workspace's Inbox on the phone (relay-api.md "The Inbox on the phone").

Plan: ORCH-4005 phone-inbox-plan-2026-12-17.md (its part "After the outside challenge" wins).

- **To the phone:** `body.inbox_view` on a quiet General note to ONE phone (`ph_…`): the waiting drops (newest
  first, at most GROUPS_WAITING), then the drops put today (at most GROUPS_PUT), each with its items (at most
  ITEMS), the workspace's proposal and, per phone, `done` = its last actions. At most CAP bytes. Sent when the
  view changed (at most every DEBOUNCE seconds), and at once after the phone's own action or its `load`.
- **From the phone:** `body.inbox` {do, items, ticket, title} with a client_id: put, new, back, delete,
  restore, load. Done as the phone's person (the relay's people check for texts ran first), with the
  Inbox's own rules (inbox_drop): a refusal is written into `done` for that client_id, never a chat line.
- **Who gets it:** every phone paired with this workspace whose person passes the people check for texts (the
  same rule as for its actions). Words from a drop are data, cut to one plain line.
- **Thumbs:** a picture's own small preview (the Exif thumbnail a camera writes into a JPEG) or the picture
  itself when it is small; uploaded once as a relay blob (cached). orch has no image library, so a picture
  without either shows as a tile with its name; the phone makes its own previews of what it sent itself.

State: .orch/secrets/phone-inbox.json {rev, blobs, thumbs, phones: {ph: {mark, sent, done}}}.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import filemeta, inbox_drop, macheld, net, tickets
from orch.errors import Refused
from orch.text import clean_untrusted

CAP = 16384  # the relay refuses a bigger inbox_view (compact UTF-8 JSON)
BUDGET = 15500
GROUPS_WAITING = 20
GROUPS_PUT = 5
ITEMS = 12
DONE_KEEP = 10
DEBOUNCE = 20  # seconds between two views to one phone, unless the phone asked or acted
LOAD_FLOOR = 5  # seconds: a phone's load asks for a fresh view at most this often
THUMB_MAX = 65536
THUMB_KEEP_DAYS = 30
DOS = ("put", "new", "back", "delete", "restore", "load")
_MID = re.compile(r"m_[a-z0-9]{16}")
_TID = re.compile(r"t_[a-z0-9]{6,16}")
_KEY = re.compile(r"[A-Z][A-Z0-9]{0,9}-[0-9]{1,7}")
_CID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_BAD = re.compile(
    "[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)


def _path(root: Path) -> Path:
    return net.secrets_dir(root) / "phone-inbox.json"


def _load(root: Path) -> dict:
    s = net.read_json(_path(root), {})
    if not isinstance(s, dict):
        s = {}
    for k in ("blobs", "thumbs", "phones"):
        if not isinstance(s.get(k), dict):
            s[k] = {}
    if not isinstance(s.get("rev"), int):
        s["rev"] = 0
    return s


def _save(root: Path, s: dict) -> None:
    net.write_json(_path(root), s, private=True)


def line(v, n: int) -> str:
    """One plain line of drop text: cleaned, no line breaks or direction marks, cut to n ("" when empty)."""
    out = " ".join(_BAD.sub(" ", clean_untrusted(str(v or ""), n * 2)).split())[:n].strip()
    return out


def _ticket(root: Path, tid: str | None, cache: dict) -> dict | None:
    if not tid or not _TID.fullmatch(str(tid)):
        return None
    if tid not in cache:
        try:
            t = tickets.load(root, tid)
        except (Refused, OSError, ValueError, KeyError):
            cache[tid] = None
        else:
            row = {"id": tid, "title": line(t.get("title"), 80) or str(t.get("key") or tid)}
            if t.get("key") and _KEY.fullmatch(str(t["key"])):
                row["key"] = t["key"]
            cache[tid] = row
    return cache[tid]


def _kind(it: dict) -> str:
    f = (it.get("files") or [None])[0]
    if not f:
        return "text"
    m = str(f.get("mime") or "")
    return "picture" if m.startswith("image/") else "voice" if m.startswith("audio/") else "file"


def _meta(meta: dict | None) -> dict | None:
    if not isinstance(meta, dict):
        return None
    out = {}
    if isinstance(meta.get("taken"), str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}([+-]\d{2}:\d{2}|Z)?", meta["taken"]
    ):
        out["taken"] = meta["taken"]
    p = meta.get("place")
    if (
        isinstance(p, dict)
        and isinstance(p.get("lat"), (int, float))
        and isinstance(p.get("lon"), (int, float))
    ):
        out["place"] = f"{p['lat']:.4f}, {p['lon']:.4f}"
    if cam := line(meta.get("camera"), 80):
        out["camera"] = cam
    return out or None


def exif_thumb(data: bytes) -> bytes | None:
    """The small JPEG preview a camera writes into a JPEG's Exif block (IFD1), or None."""
    got = filemeta._tiff(data[: 256 * 1024])
    if not got:
        return None
    t, bo = got
    try:
        import struct

        (first,) = struct.unpack_from(bo + "I", t, 4)
        if not 0 < first < len(t) - 2:
            return None
        (n,) = struct.unpack_from(bo + "H", t, first)
        if n > filemeta.ENTRIES:
            return None
        (nxt,) = struct.unpack_from(bo + "I", t, first + 2 + 12 * n)
        ifd1 = filemeta._ifd(t, bo, nxt)
        off, size = filemeta._num(ifd1.get(0x0201), bo), filemeta._num(ifd1.get(0x0202), bo)
    except struct.error:
        return None
    if not off or not size or size > THUMB_MAX or off + size > len(t):
        return None
    out = t[off : off + size]
    return out if out[:2] == b"\xff\xd8" else None


def _thumb(root: Path, it: dict, st: dict) -> dict | None:
    """{blob_id, size} of an item's preview, made and uploaded once; None when there is none."""
    from orch import phone_view

    if it.get("secret"):
        return None
    f = (it.get("files") or [None])[0]
    if not f or not str(f.get("mime") or "").startswith("image/") or not f.get("here"):
        return None
    key = f"{it['id']}/{f.get('name')}"
    have = st["thumbs"].get(key)
    if isinstance(have, dict) and time.time() - have.get("at", 0) < THUMB_KEEP_DAYS * 86400:
        return {"blob_id": have["blob_id"], "size": have["size"]} if have.get("blob_id") else None
    data = None
    with contextlib.suppress(OSError, Refused, ValueError):
        p = inbox_drop.file_path(root, it["id"], str(f.get("name")))
        size = p.stat().st_size
        if size <= THUMB_MAX and f.get("mime") in inbox_drop.INLINE:
            data = p.read_bytes()
        elif f.get("mime") == "image/jpeg":
            with open(p, "rb") as fh:
                data = exif_thumb(fh.read(256 * 1024))
    blob = phone_view._upload(root, data, st) if data else None
    if blob is None and data:
        return None  # the relay is not reachable now: try again next time
    st["thumbs"][key] = (
        {"blob_id": blob["blob_id"], "size": blob["size"], "at": time.time()} if blob else {"at": time.time()}
    )
    return {"blob_id": blob["blob_id"], "size": blob["size"]} if blob else None


def _proposal(root: Path, items: list[dict], cache: dict) -> dict | None:
    """The drop's proposal, as on the dashboard: the surest guess that names a ticket, else a guess of "no
    ticket fits" (a new ticket), else none."""
    gs = [
        it.get("guess") for it in items if it.get("where") == "waiting" and isinstance(it.get("guess"), dict)
    ]
    named = sorted(
        (g for g in gs if (g.get("ticket") or {}).get("id")), key=lambda g: -int(g.get("score") or 0)
    )
    for g in named:
        t = _ticket(root, g["ticket"]["id"], cache)
        if t is None:
            continue
        out = {
            "ticket": t,
            "sure": max(0, min(100, int(g.get("score") or 0))),
            "why": line(g.get("why"), 140),
        }
        if not out["why"]:
            out["why"] = "orch's best guess."
        return out
    if gs:
        return {"why": line(gs[0].get("why"), 140) or "No open ticket is about this."}
    return None


def _from_mac(root: Path, mid: str, name: str) -> bool:
    try:
        return macheld.file_held(root, inbox_drop.file_path(root, mid, name))
    except (OSError, Refused, ValueError):
        return True  # cannot be checked


def _item(root: Path, it: dict, st: dict, cache: dict, thumbs: bool) -> dict:
    out: dict = {
        "id": it["id"],
        "kind": _kind(it),
        "where": "ticket" if (it.get("ticket") or {}).get("id") else "waiting",
    }
    if it.get("secret"):
        out["secret"] = True
    else:
        f = (it.get("files") or [None])[0]
        if f and (n := line(f.get("name"), 80)):
            out["name"] = n
        w = line(it.get("text") if not f else it.get("summary"), 160)
        if w and (not f or w != line(f.get("name"), 160)):
            out["words"] = w
        # mac.md §2.1: of a file from This Mac the phone gets its name only, nothing read from it
        picture = f and f.get("here") and str(f.get("mime") or "").startswith("image/")
        held = bool(picture) and _from_mac(root, it["id"], str(f.get("name")))
        if f and not held and (m := _meta(f.get("meta"))):
            out["meta"] = m
        if thumbs and not held and (th := _thumb(root, it, st)):
            out["thumb"] = th
    if out["where"] == "ticket":
        t = _ticket(root, it["ticket"]["id"], cache)
        if t is None:
            t = {"id": it["ticket"]["id"], "title": str(it["ticket"].get("key") or "a ticket")}
            if it["ticket"].get("key") and _KEY.fullmatch(str(it["ticket"]["key"])):
                t["key"] = it["ticket"]["key"]
        out["ticket"] = t
        how = it.get("reason")
        out["how"] = how if how in ("person", "guess", "agent", "named") else "person"
    return out


def _today(at: str | None) -> bool:
    return bool(at) and tickets.local_day(str(at)) == tickets.local_day()


def build(
    root: Path, phone: str, *, done: list | None = None, thumbs: bool = True, st: dict | None = None
) -> dict:
    """The phone's Inbox view (message.schema.json `inbox_view`), not yet fitted to CAP (fit does that)."""
    st = st if st is not None else _load(root)
    d = inbox_drop.listing(root, "all")
    allowed = scope(root, phone)
    if allowed is not None:  # another person's phone: only their own drops (counts follow)
        d["groups"] = [g for g in d["groups"] if g.get("source") == "phone" and g.get("from") in allowed]
        rows = [it for g in d["groups"] for it in g["items"]]
        d["counts"] = {
            "waiting": sum(1 for it in rows if inbox_drop.waits(it)),
            "put_by_itself_today": sum(
                1 for it in rows if it.get("reason") == "guess" and _today(it.get("at"))
            ),
        }
    cache: dict = {}
    waiting = [g for g in d["groups"] if any(inbox_drop.waits(it) for it in g["items"])]
    put = [
        g
        for g in d["groups"]
        if g not in waiting
        and any((it.get("ticket") or {}).get("id") and _today(it.get("at")) for it in g["items"])
    ]
    groups, by_itself = [], []
    for g in waiting[:GROUPS_WAITING] + put[:GROUPS_PUT]:
        rows = [
            it
            for it in g["items"]
            if it.get("reason") in inbox_drop.WAITING or (it.get("ticket") or {}).get("id")
        ]
        if not rows:
            continue
        items = [_item(root, it, st, cache, thumbs) for it in rows[:ITEMS]]
        row: dict = {
            "batch": g["batch"],
            "came_at": _iso(g["came_at"]),
            "source": g["source"] if g.get("source") in inbox_drop.SOURCES else "tool",
            "items": items,
        }
        if g.get("source") == "phone" and g.get("from") == phone:
            row["mine"] = True
        if n := line(g.get("from_name"), 60):
            row["from_name"] = n
        if p := _proposal(
            root, [dict(it, where=x["where"]) for it, x in zip(rows, items, strict=False)], cache
        ):
            row["proposal"] = p
        if len(rows) > ITEMS:
            row["items_more"] = len(rows) - ITEMS
        groups.append(row)
    for g in d["groups"]:
        for it in g["items"]:
            if it.get("reason") == "guess" and _today(it.get("at")) and len(by_itself) < 40:
                by_itself.append(it["id"])
    view: dict = {
        "rev": st["rev"],
        "at": _iso(tickets.now()),
        "waiting": d["counts"]["waiting"],
        "by_itself_today": d["counts"]["put_by_itself_today"],
        "groups": groups,
    }
    if by_itself:
        view["by_itself"] = by_itself
    left = max(0, len(waiting) - GROUPS_WAITING) + max(0, len(put) - GROUPS_PUT)
    if left:
        view["more"] = left
    if done:
        view["done"] = done[-DONE_KEEP:]
    return view


def _iso(at: str) -> str:
    """A time as the schema's date-time (UTC, Z)."""
    try:
        d = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return tickets.now()
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def size(view: dict) -> int:
    return len(json.dumps(view, separators=(",", ":"), ensure_ascii=False).encode())


def fit(view: dict) -> dict:
    """Cut a view to BUDGET: first the words of items, then groups put today, then the oldest waiting groups
    (counted in `more`)."""
    v = json.loads(json.dumps(view))
    if size(v) <= BUDGET:
        return v
    for g in v["groups"]:
        for it in g["items"]:
            if "words" in it:
                it["words"] = it["words"][:60]
    while size(v) > BUDGET and v["groups"]:
        put = [i for i, g in enumerate(v["groups"]) if all(it["where"] == "ticket" for it in g["items"])]
        v["groups"].pop(put[-1] if put else -1)
        v["more"] = v.get("more", 0) + 1
    return v


def scope(root: Path, phone: str) -> set[str] | None:
    """Whose drops this phone may see and act on: None = the whole Inbox (no people list, or the phone is the
    owner's); else the phones of the same person (a person sees only their own drops, never mail, webhooks or
    another person's pictures and places)."""
    from orch import people

    try:
        doc = people.load(root)
    except people.Broken:
        return {phone}  # fail closed: only this phone's own drops
    if people.owner_phone(doc, phone, root):
        return None
    if (theirs := people.relay_phones_of(root, doc, phone)) is not None:
        return set(theirs)  # the relay says this phone is a member's: only that person's own drops
    if doc is None:
        return {phone}  # not the owner's after all: fail closed
    d = people._device(doc, phone)
    pid = (d or {}).get("person")
    owner = people.owner(doc)
    if pid and owner and owner.get("id") == pid:
        return None
    mine = {phone}
    for x in doc.get("devices") or []:
        if pid and x.get("person") == pid and not x.get("cut_at") and isinstance(x.get("id"), str):
            mine.add(x["id"])
    return mine


def phones(root: Path) -> list[str]:
    """The phones paired here whose person may act on the Inbox (the people check for texts)."""
    from orch import people, relay

    out = []
    for p in relay._read_dir(root).get("phones", []):
        ph = p.get("id") if isinstance(p, dict) else None
        if not isinstance(ph, str) or not ph.startswith("ph_"):
            continue
        try:
            people.who_sent(root, ph, "text", paired=True)
        except people.PhoneRefused:
            continue
        out.append(ph)
    return out


def _words(view: dict) -> str:
    n = view["waiting"]
    return "Inbox: nothing waiting" if not n else f"Inbox: {n} waiting"


def send(root: Path, only: set[str] | None = None, force: bool = False) -> list[str]:
    """Send each phone its Inbox view when it changed (at most every DEBOUNCE seconds; `force`: now). Marked
    before it goes out, so a view is never sent twice. Returns the phones sent to."""
    from orch import relay

    targets = [p for p in phones(root) if only is None or p in only]
    if not targets:
        return []
    st = _load(root)
    seen = {k: dict(st[k]) for k in ("blobs", "thumbs")}  # as on disk when this run started
    out = []
    for ph in targets:
        mine = st["phones"].get(ph) if isinstance(st["phones"].get(ph), dict) else {}
        if not force and time.time() - mine.get("sent", 0) < DEBOUNCE:
            continue
        view = fit(build(root, ph, done=mine.get("done") or [], st=st))
        if not view["groups"] and not mine.get("mark") and not force:
            continue  # an empty Inbox the phone never saw: it shows the empty state by itself
        mark = hashlib.sha256(
            json.dumps({k: v for k, v in view.items() if k not in ("rev", "at")}, sort_keys=True).encode()
        ).hexdigest()[:16]
        if mark == mine.get("mark") and not force:
            continue
        now = _fresh(root, st)
        st["rev"] = now["rev"] = max(st["rev"], now["rev"]) + 1
        view["rev"] = st["rev"]
        kept = now["phones"].get(ph) if isinstance(now["phones"].get(ph), dict) else {}
        now["phones"][ph] = {**kept, "mark": mark, "sent": time.time()}
        _save(root, now)  # first: never twice (an unreachable relay keeps it in the outbox)
        body = {"text": _words(view), "general": True, "update": {"kind": "note"}, "inbox_view": view}
        try:
            relay._message(root, ph, "text", body)
            out.append(ph)
        except (Refused, OSError, ValueError) as exc:
            relay.log_send_failure(root, "the Inbox view for a phone", exc)
    now = _fresh(root, st)  # the uploads build() made for a view that was not sent are kept too
    if (now["blobs"], now["thumbs"]) != (seen["blobs"], seen["thumbs"]):
        _save(root, now)
    return out


def _fresh(root: Path, st: dict) -> dict:
    """The file as it is now, plus the uploads this run made. send() saves from this and never from the
    copy it read at its start: building and posting a view takes a while, and a `done` another process
    wrote meanwhile (_done, a phone's action) must not be put back to the old copy."""
    now = _load(root)
    for k in ("blobs", "thumbs"):
        now[k].update(st[k])
    return now


def _done(root: Path, phone: str, row: dict) -> None:
    st = _load(root)
    mine = st["phones"].get(phone) if isinstance(st["phones"].get(phone), dict) else {}
    done = [d for d in mine.get("done") or [] if d.get("client_id") != row["client_id"]] + [row]
    st["phones"][phone] = {**mine, "done": done[-DONE_KEEP:]}
    _save(root, st)


def act(root: Path, msg: dict, by: str) -> str:
    """A phone's `body.inbox` (the relay checked its shape; checked again here): done as that phone's person
    (`by`, from relay._phone_by).
    The phone gets a fresh view at once, its `done` naming the client_id. Returns the note."""
    body = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    a = body.get("inbox") if isinstance(body.get("inbox"), dict) else {}
    phone, cid = str(msg.get("from") or ""), body.get("client_id")
    do = a.get("do")
    items = a.get("items") if isinstance(a.get("items"), list) else []
    if not (isinstance(cid, str) and _CID.fullmatch(cid)) or do not in DOS:
        return "refused: not an Inbox action"
    if (
        (do == "load") != (not items)
        or len(items) > 40
        or not all(isinstance(m, str) and _MID.fullmatch(m) for m in items)
    ):
        return "refused: not an Inbox action"
    mine = (_load(root)["phones"].get(phone) or {}) if do else {}
    if isinstance(mine, dict) and any(d.get("client_id") == cid for d in mine.get("done") or []):
        # the same action again (a retry whose answer was lost): never act twice, send the answer again
        with contextlib.suppress(Refused, OSError, ValueError):
            send(root, only={phone}, force=True)
        return f"Inbox {do}: already done"
    if do == "load" and isinstance(mine, dict) and time.time() - mine.get("sent", 0) < LOAD_FLOOR:
        return "Inbox load: sent just now"
    allowed = scope(root, phone)
    if allowed is not None and items:  # another person's phone acts only on drops of their own phones
        from orch import inbox_sorted

        rows = {e["id"]: e for e in inbox_sorted.items(root)}
        if any(
            (rows.get(m) or {}).get("source") != "phone" or rows[m].get("from") not in allowed for m in items
        ):
            _done(
                root,
                phone,
                {"client_id": cid, "ok": False, "words": "Only your own drops can be put from here."},
            )
            with contextlib.suppress(Refused, OSError, ValueError):
                send(root, only={phone}, force=True)
            return "refused: not this person's drops"
    row: dict = {"client_id": cid, "ok": True}
    cache: dict = {}
    try:
        if do == "put":
            tid = a.get("ticket")
            if not (isinstance(tid, str) and _TID.fullmatch(tid)):
                raise Refused("Pick a ticket.")
            r = inbox_drop.put(root, items, tid, how="person", by=by)
            if t := _ticket(root, r.get("ticket") or tid, cache):
                row["ticket"] = t
        elif do == "new":
            r = inbox_drop.new(root, items, title=line(a.get("title"), 120), by=by)
            if t := _ticket(root, r.get("ticket"), cache):
                row["ticket"] = t
        elif do == "back":
            inbox_drop.back_to_inbox(root, items, by=by)
        elif do == "delete":
            inbox_drop.delete(root, items, by=by)
        elif do == "restore":
            inbox_drop.restore(root, items, by=by)
    except Refused as e:
        row = {"client_id": cid, "ok": False, "words": line(plain_refusal(str(e)), 200) or "Not done."}
    if do != "load":
        _done(root, phone, row)
    with contextlib.suppress(Refused, OSError, ValueError):
        send(root, only={phone}, force=True)
    return f"Inbox {do}: " + ("done" if row["ok"] else "refused: " + row.get("words", ""))


def plain_refusal(text: str) -> str:
    """A refusal for the phone in its own words: never the command the computer's words point to."""
    if "doesn't exist" in text or text.startswith("No ticket "):
        return "That ticket is not here any more."
    if "No Inbox item" in text:
        return "Some of these are not in the Inbox any more."
    first = re.split(r"(?<=\.)\s|: orch |`", text)[0].strip()
    return (first.rstrip(".") + ".") if first else "Not done."
