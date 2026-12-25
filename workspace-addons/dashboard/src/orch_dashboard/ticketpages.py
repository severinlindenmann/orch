"""GET /api/tickets: one page of tickets, filtered and searched here, not in the browser (ORCH-523).

With 10,000 tickets the page cannot hold every ticket: /api/state carries the open and recently finished ones
(ORCH-522) and this answer brings the rest a page at a time (the Done group on scroll, a search over every ticket).

A page without search words is listed from the core's ticket index rows (ORCH-3569): filters, counts, order and
paging need only the row, so only the files of the tickets on the page are read (the first Tickets page read
every ticket file: 2.4 s at 3,574 tickets, about 4 s at 6,000). A search needs the texts: they are read from the
ticket files and kept in memory per file (size and change time), a request after a change reads only the files
that changed; the server reads them once in the background after start (warm). Of a ticket not on a page only its
search text and a short row stay in memory (ORCH-5741). A shown row is slim: the history is cut to its last lines
and long texts are cut; the full ticket comes with the ticket page."""

import json
import os
import re
import stat
import threading
import time
from collections import OrderedDict
from pathlib import Path

from orch.ticketindex import done_at
from orch.ticketsearch import key_match, matches
from orch.ticketsearch import needle as _needle
from orch.ticketsearch import search_text as _search_text

PAGE = 50
MAX_PAGE = 200
HISTORY_KEEP = 5
TEXT_CAP = 400
WARM_DELAY = 10.0  # seconds after the first state before the warm-up reads every ticket file
WARM_BATCH = 50  # the warm-up gives way after this many files read
WARM_PAUSE = 0.01  # seconds it gives way (6,000 tickets: about 1.2 s longer in the background)
KEEP_SHOWN = 2 * MAX_PAGE  # slim rows kept: the pages on screen, never every ticket of the workspace
REFRESH_AGE = 2.0  # a listing at most this old is used again without looking at the files
STATUSES = ("open", "ready", "active", "waiting", "blocked", "review", "done", "dropped")
_ID = re.compile(r"t_[a-z0-9]{6,16}")
# What the filters, the order and the counts of a page need of a ticket
_LITE = ("id", "key", "owner", "parent", "status", "updated_at", "done_at", "closed_at")


def _shown(root: Path, t: dict) -> dict:
    """The ticket as the CLI lists it: person fields this machine can prove, add-on keys that are on."""
    from .data import shown

    try:
        from orch.cli import visible

        t = visible(root, t)
    except ImportError:
        pass
    return shown(root, t)


def _hidden(t: dict) -> bool:
    try:
        from orch import tickets as core

        return core.is_hidden(t) or bool(core._newer_format(t))
    except ImportError:
        return t.get("general") is True or t.get("manager") is True


def _cut(text, n=TEXT_CAP) -> str:
    text = text if isinstance(text, str) else ""
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def slim(t: dict) -> dict:
    """The row the list and the board draw: the ticket without its long parts."""
    out = dict(t)
    hist = t.get("history") if isinstance(t.get("history"), list) else []
    if t.get("status") == "done" and not t.get("done_at"):  # the page's doneAt reads the history it cuts here
        at = done_at(t)  # the core's rule, the same the index row carries
        if at:
            out["done_at"] = at
    if len(hist) > HISTORY_KEEP:
        out["history"] = hist[-HISTORY_KEEP:]
        out["history_more"] = len(hist) - HISTORY_KEEP
    for k in ("note", "description"):
        if isinstance(t.get(k), str) and len(t[k]) > TEXT_CAP:
            out[k] = _cut(t[k])
    for k in ("checklist", "refs", "questions"):
        if not isinstance(out.get(k), list):
            out[k] = []
    out["slim"] = True
    return out


class TicketRows:
    """Every ticket as a short row and its search text, kept per file; `rows()` reads only the files that changed
    since the last call. The slim rows a page shows come from `one()`: holding all 10,000 of them took about
    150 MB (ORCH-5741), so only the last KEEP_SHOWN stay."""

    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.Lock()
        # stem -> (stat key, short row, search text) of every ticket
        self.files: dict[str, tuple[tuple, dict | None, str]] = {}
        # stem -> (stat key, slim row) of the last pages
        self.shown: OrderedDict[str, tuple[tuple, dict | None]] = OrderedDict()
        self.shown_lock = threading.Lock()
        self.listing: list[tuple[dict, str]] = []
        self.at = 0.0
        self.read = 0  # ticket files read (tests count them)

    def _read(self, path: Path, stem: str):
        try:
            t = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None, ""
        from .data import _valid_ticket

        if not _valid_ticket(t, stem) or _hidden(t):
            return None, ""
        t = _shown(self.root, t)
        return slim(t), _search_text(t)

    def rows(self, pause: float = 0.0) -> list[tuple[dict, str]]:
        """pause: seconds to give way after every WARM_BATCH files read (the start's warm-up, so the requests of
        the first seconds are not slowed by a read of every ticket file running beside them)."""
        with self.lock:
            if self.listing and time.monotonic() - self.at < REFRESH_AGE:
                return self.listing
            folder = self.root / ".orch" / "tickets"
            seen: dict[str, tuple[tuple, dict | None, str]] = {}
            try:
                entries = list(os.scandir(folder))
            except OSError:
                entries = []
            for e in entries:
                name = e.name
                if not (name.startswith("t_") and name.endswith(".json")):
                    continue
                stem = name[:-5]
                try:
                    if not e.is_file(follow_symlinks=False):
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                key = (st.st_mtime_ns, st.st_size)
                old = self.files.get(stem)
                if old and old[0] == key:
                    seen[stem] = old
                else:
                    row, text = self._read(Path(e.path), stem)
                    seen[stem] = (key, None if row is None else {k: row.get(k) for k in _LITE}, text)
                    self.read += 1
                    if pause and self.read % WARM_BATCH == 0:
                        time.sleep(pause)
            self.files = seen
            listing = [(row, text) for _k, row, text in seen.values() if row is not None]
            listing.sort(key=_newest_first, reverse=True)
            _add_children(listing)  # after the sort: children newest first, one order on both paths
            self.listing, self.at = listing, time.monotonic()
            return listing

    def one(self, stem: str) -> dict | None:
        """The slim row of one ticket file, from the kept rows while the file is unchanged, else read now (a page
        reads only its own tickets). Never under the lock of rows(): the full read may hold it for seconds."""
        if not stem.startswith("t_") or any(c in stem for c in "/\\\0"):
            return None  # a ticket file name in the tickets folder (the index lists t_*.json), never a path
        path = self.root / ".orch" / "tickets" / f"{stem}.json"
        try:
            st = os.stat(path, follow_symlinks=False)
        except OSError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return None
        key = (st.st_mtime_ns, st.st_size)
        with self.shown_lock:
            old = self.shown.get(stem)
        if old and old[0] == key:
            row = old[1]
        else:
            row, _text = self._read(path, stem)
            self.read += 1
        with self.shown_lock:
            self.shown[stem] = (key, row)
            self.shown.move_to_end(stem)
            while len(self.shown) > KEEP_SHOWN:
                self.shown.popitem(last=False)
        return dict(row) if row is not None else None


def _newest_first(x: tuple[dict, str]) -> tuple[str, str]:
    """The list's order (reversed): last changed first, the id between tickets changed at the same time, so the
    index listing and the full read give one order."""
    return str(x[0].get("updated_at", "")), str(x[0].get("id", ""))


def _add_children(listing: list[tuple[dict, str]]) -> None:
    """Parts done and total on a parent, and the children ids (the list's tree), as the state carries them."""
    by_id = {r["id"]: r for r, _ in listing}
    by_key = {str(r.get("key")).lower(): r for r, _ in listing if r.get("key")}
    for r, _ in listing:
        r["children"], r["parts_done"], r["parts_total"] = [], 0, 0
    for r, _ in listing:
        p = r.get("parent")
        if not isinstance(p, str):
            continue
        parent = by_id.get(p) or by_key.get(p.lower())
        if parent is not None and parent is not r:
            parent["children"].append(r["id"])
            parent["parts_total"] += 1
            parent["parts_done"] += int(r.get("status") == "done")


def _done_at(row: dict) -> str:
    return str(row.get("done_at") or row.get("closed_at") or row.get("updated_at") or "")


def _int(v, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def owner_key(owner: object, me: str = "", login: str = "") -> str:
    """One key per person (ORCH-1716): case does not count, and the computer's login and the placeholder "owner" are
    the person using the dashboard (me); a "kind:" prefix is dropped. The same rule as ownerKey in web/pages/tickets.js."""

    def low(v: object) -> str:
        return re.sub(r"^[a-z]+:", "", str(v or "").strip().lower()).strip()

    o, m, lg = low(owner), low(me), low(login)
    return m if m and (o == m or o == "owner" or (lg and o == lg)) else o


def _one(query: dict, name: str) -> str:
    v = query.get(name)
    return str(v[0] if isinstance(v, list) and v else v or "").strip()


def index_listing(root: Path) -> list[tuple[dict, str]] | None:
    """Every listed ticket as a short row from the core's ticket index, in the order and with the parts rows()
    gives them; None without a usable index (an older core, a broken index): the caller reads the files."""
    from .data import STATUS_ORDER, _index_rows

    try:
        rows = _index_rows(root)
    except Exception:  # noqa: BLE001 - the full read still answers
        return None
    if rows is None:
        return None
    listing = [
        ({k: r.get(k) for k in _LITE}, "")
        for r in rows
        if isinstance(r.get("id"), str)
        and isinstance(r.get("title"), str)
        and r.get("status") in STATUS_ORDER
    ]
    listing.sort(key=_newest_first, reverse=True)
    _add_children(listing)
    return listing


def page(rows: list[tuple[dict, str]], query: dict, me: str = "", login: str = "") -> dict:
    """One page of short rows (see filled) for the query (each value the first one given):
    q       search words: a ticket number or words in the title, owner, note, description, result and tasks
            with their evidence; the ticket with that number comes first
    status  comma list of statuses (default: every status but dropped)
    who     the owner, one person however it is spelled (owner_key); mine=1: the person's own (or every non-helper ticket when nobody is known)
    group   a ticket id: that ticket and its parts
    since   ISO time: finished (or changed) at or after it
    offset, limit (50, at most 200)
    The answer: {items, total, offset, next (null at the end), counts {status: n}} (counts before `status`)."""

    def one(name: str) -> str:
        return _one(query, name)

    needle = _needle(one("q"))
    wanted = {s for s in one("status").split(",") if s in STATUSES} or set(STATUSES) - {"dropped"}
    who, mine, group, since = one("who"), one("mine") == "1", one("group"), one("since")
    offset = _int(one("offset") or 0, 0, 10**7, 0)
    limit = _int(one("limit") or PAGE, 1, MAX_PAGE, PAGE)
    hits, counts = [], {}
    who_key = owner_key(who, me, login) if who else ""
    for row, text in rows:
        owner = str(row.get("owner") or "")
        if who and owner_key(owner, me, login) != who_key:
            continue
        if mine and not (owner == me if me else not owner.startswith("agent:")):
            continue
        if group and row.get("id") != group and row.get("parent") != group:
            continue
        if (
            since
            and (_done_at(row) if row.get("status") == "done" else str(row.get("updated_at") or "")) < since
        ):
            continue
        if not matches(row, text, needle):
            continue
        status = row.get("status")
        counts[status] = counts.get(status, 0) + 1
        if status in wanted:
            hits.append(row)
    if wanted == {"done"}:
        hits.sort(key=_done_at, reverse=True)
    if needle:  # many results name a number: the ticket that has it is on the first page
        hits.sort(key=lambda r: not key_match(r, needle))
    end = offset + limit
    return {
        "items": hits[offset:end],
        "total": len(hits),
        "offset": offset,
        "next": end if end < len(hits) else None,
        "counts": counts,
    }


_POOL: dict[str, TicketRows] = {}
_POOL_LOCK = threading.Lock()


def rows_for(root: Path) -> TicketRows:
    with _POOL_LOCK:
        key = str(root)
        if key not in _POOL:
            _POOL[key] = TicketRows(root)
        return _POOL[key]


def warm(root: Path, delay: float = WARM_DELAY) -> None:
    """Read every ticket once in the background (a few seconds at 10,000), so the first search waits on nothing.
    It starts `delay` seconds later and gives way between batches: the first view after a start (Home, Review, the
    Tickets list from the index) does not share the processor with it (ORCH-3569). A search before then reads
    the files itself."""

    def run():
        time.sleep(delay)
        rows_for(root).rows(WARM_PAUSE)

    threading.Thread(target=run, name="ticket-rows", daemon=True).start()


def filled(root: Path, got: dict) -> dict:
    """The page with the slim row of each of its tickets: only their files are read."""
    src, items = rows_for(root), []
    for lite in got["items"]:
        row = src.one(lite["id"])
        if row is None:  # gone or unreadable since the look: left out, as the full read leaves it out
            continue
        row.update(children=lite["children"], parts_done=lite["parts_done"], parts_total=lite["parts_total"])
        items.append(row)
    got["items"] = items
    return got


def from_index(root: Path, query: dict, me: str = "", login: str = "") -> dict | None:
    """The page for a query without search words, listed from the index rows: only the files of the tickets on
    the page are read. None when there is no usable index or a search needs the texts."""
    if _needle(_one(query, "q")):
        return None
    listing = index_listing(root)
    if listing is None:
        return None
    return filled(root, page(listing, query, me, login))


def answer(root: Path, query: dict, me: str = "", login: str = "") -> bytes:
    got = from_index(root, query, me, login)
    if got is None:
        got = filled(root, page(rows_for(root).rows(), query, me, login))
    return json.dumps(got).encode()
