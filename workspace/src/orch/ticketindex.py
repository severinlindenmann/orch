"""The ticket index: one small row per ticket, so a list does not read and parse every ticket file (ORCH-521).

Kept in `.orch/run/ticket-index.json` (this computer's own state, never synced). It is a cache, never the
truth: every call looks at each ticket file's stat (inode, size, change time) and reads again only the files
that changed, appeared or went away since the index was written. So a ticket written by `orch ticket new`,
an edit, a status move, a sync step, a peer or a hand edit is seen on the next call without any write hook,
and a crash in the middle of a write leaves at worst an old or broken index that the next call repairs. A
missing, broken or other-version index file is rebuilt from the ticket files. Writing the index back is
best effort: a read-only folder only costs the speed.

A process that lives on (the dashboard, its read workers, the automation loop) keeps what it read (`_KEPT`)
and opens only the ticket files that changed since its last look (ORCH-5741). Before, every look parsed the
whole index again and every process that saw a change wrote all of it back.

A background process (rest_between_full_looks) does not even look at every file each time: orch writes a
file by putting a new one in the old one's place, which moves the folder's own time, so while the folder
stands still the last look holds, for at most REST_MOST seconds. A file somebody edits in place by hand is
seen that much later (ORCH-5790; the owner agreed to 15 seconds). Commands look at every file as before.

A row holds what the lists need (`orch ticket list`, `orch needs`, the dashboard): see `_row`.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

VERSION = 17  # a changed row or entry shape rebuilds the index (17: asking)
NOTE_HEAD = 200
_STAMP_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")  # as orch writes times
_FILE_RE = re.compile(r"^(t_.*)\.json$", re.S)  # as tickets.list_all globs: t_*.json
_NEWER_RE = re.compile(r"orch\.ticket/(\d+)$")
_CLOSED = ("done", "dropped")
_NO_WRITE: contextvars.ContextVar[bool] = contextvars.ContextVar("ticketindex_no_write", default=False)
# inside reuse(): one look at the ticket files for every read (a dashboard state build asks seven times)
_REUSE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("ticketindex_reuse", default=None)
# {real path: (entries as in the index file, ids read since that file was read or written)}
_KEPT: dict[str, tuple[dict, frozenset]] = {}
KEEP_ROOTS = 4
WRITE_BEHIND = 50  # a copy this many tickets ahead of the file writes it: a new process reads no more
REST_MOST = 15.0  # seconds a background process may go without looking at every ticket file
# a folder changed this shortly before a look is not trusted: a second write in the same tick of the file
# system's clock would not move its time again, and another program may still be writing a file it made
SETTLED_NS = 2_000_000_000
_rest = 0.0  # this process's own: 0 = every look is a whole one
_STOOD: dict[str, tuple[tuple, float]] = {}  # {real path: (folder's mark, when the last whole look began)}


def rest_between_full_looks() -> None:
    """For a process that stays on and asks again and again (dashboard, read workers, the background passes):
    while the ticket folder stands still, its last look holds for up to REST_MOST seconds. Not on Windows."""
    global _rest
    _rest = REST_MOST if os.name != "nt" else 0.0


def _folder_mark(d: Path) -> tuple | None:
    try:
        st = os.stat(d)
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_ctime_ns)


@contextlib.contextmanager
def reuse():
    """Inside (and in threads run with a copy of this context): the ticket files are looked at once per
    workspace and every later call answers from that look (ORCH-1621: a dashboard state build read the index
    and stat'ed every ticket file seven times). Only for one read-only pass: a change made inside is not
    seen. Inside another reuse() it joins that one: the outer pass keeps its single look."""
    if _REUSE.get() is not None:
        yield
        return
    token = _REUSE.set({"lock": threading.Lock(), "files": {}, "asked": {}})
    try:
        yield
    finally:
        _REUSE.reset(token)


def once(what: str, root: Path, ask):
    """`ask()`; inside reuse() asked once per workspace and the answer kept for that pass."""
    shared = _REUSE.get()
    if shared is None:
        return ask()
    key = (what, str(root))
    if key not in shared["asked"]:
        shared["asked"][key] = ask()  # two threads at once: both ask, the answer is the same
    return shared["asked"][key]


def orch_home(root: Path) -> Path:
    """addons.home() for readers that ask once per ticket: inside one read-only pass it is worked out once.
    It looks up a dozen paths, and asking it for every ticket shown was a quarter of the processor time of a
    busy workspace's dashboard (ORCH-6800). Never for a write: those call addons.home()."""
    from orch import addons

    return once("orch-home", root, lambda: addons.home())


@contextlib.contextmanager
def no_write():
    """Inside: the index is brought up to date in memory only, never written (`orch diag` reads a workspace
    without changing a byte of it)."""
    token = _NO_WRITE.set(True)
    try:
        yield
    finally:
        _NO_WRITE.reset(token)


def index_path(root: Path) -> Path:
    return root / ".orch" / "run" / "ticket-index.json"


def _sig(st: os.stat_result) -> list[int]:
    """What tells a changed file: inode, size, modified time and, outside Windows, the change time, which no
    one can set back by hand (an in-place edit that keeps the size and resets the modified time is seen)."""
    return [st.st_ino, st.st_size, st.st_mtime_ns] + ([st.st_ctime_ns] if os.name != "nt" else [])


def _hidden(t: dict) -> str | None:
    from orch import tickets

    return tickets.hidden_kind(t)


def _newest(stamps: list[str]) -> str | None:
    """The newest of the history times, compared as times (as tickets.quiet_since does), kept as written."""
    best = None
    for text in stamps:
        try:
            at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if best is None or at > best[0]:
            best = (at, text)
    return best[1] if best else None


def _stamp(text) -> float | None:
    """Epoch seconds of a time in orch's own format (as runs._parse reads it), else None."""
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except (TypeError, ValueError):
        return None


def event_at(t: dict) -> float | None:
    """Time of the newest event of a ticket: the newest of its created, updated and history times that are in
    orch's own format (work-check, ORCH-4802). Times written as orch writes them sort as text, so usually only
    one is parsed; every other spelling is parsed on its own."""
    plain, best = [], None
    for s in (t.get("created_at"), t.get("updated_at"), *[h.get("at") for h in t.get("history") or []]):
        if isinstance(s, str) and _STAMP_RE.fullmatch(s):
            plain.append(s)
        elif (at := _stamp(s)) is not None and (best is None or at > best):
            best = at
    for s in sorted(plain, reverse=True):
        if (at := _stamp(s)) is not None:  # "2026-13-01T..." looks right and is no time: the next one
            return at if best is None else max(at, best)
    return best


def _chat_count(t: dict) -> int:
    """How many stored history lines are chat lines (ticketchats.is_chat_line on the file as written). The
    shown history only ever counts fewer, so a ticket with 0 here has no ticket chat lines."""
    from orch import ticketchats

    return sum(1 for h in t.get("history") or [] if ticketchats.is_chat_line(h))


def _failing(steps: list[dict]) -> bool:
    """An open step whose last recorded checks failed often enough to count as stuck (stuck.py)."""
    from orch import stuck

    return any(
        not x.get("done") and not x.get("wont_do") and stuck.failed_runs(x) >= stuck.FAILED_RUNS
        for x in steps
    )


_DONE_TEXT = re.compile(r"(?:->|to) done\b|^Done\b", re.IGNORECASE)


def _done_line(h: dict) -> bool:
    return h.get("kind") == "done" or bool(_DONE_TEXT.search(str(h.get("text") or "")))


def done_at(t: dict):
    """When a ticket was finished, as the Tickets page sorts its Done group: its own done_at, else for
    a done ticket the time of its last history line that moved it to done (ORCH-3569: the page lists from the
    index rows, so the row carries it); None when neither is known."""
    if t.get("done_at"):
        return t["done_at"]
    if t.get("status") != "done":
        return None
    hist = t.get("history") if isinstance(t.get("history"), list) else []
    line = next((h for h in reversed(hist) if isinstance(h, dict) and _done_line(h)), None)
    return line["at"] if line and isinstance(line.get("at"), str) else None


def _row(t: dict) -> dict:
    """The index row of one parsed ticket file."""
    from orch import parked, standing, tickets, usage

    steps = [x for x in t.get("checklist") or [] if isinstance(x, dict)]
    stamps = [h["at"] for h in t.get("history") or [] if isinstance(h, dict) and isinstance(h.get("at"), str)]
    note = t.get("note")
    work = t.get("work") if isinstance(t.get("work"), dict) else {}
    back = work.get("bring_back") if isinstance(work.get("bring_back"), dict) else {}
    waiting = t.get("waiting_on")
    decided = [  # answered with a decision: what `orch review list --answered` lists (before proof)
        q
        for q in t.get("questions") or []
        if isinstance(q, dict) and q.get("answer") is not None and isinstance(q.get("decision"), dict)
    ]
    return {
        "id": t["id"],
        "key": t.get("key"),
        "title": t.get("title"),
        "status": t.get("status"),
        "owner": t.get("owner"),
        "parent": t.get("parent"),
        "epic": t.get("epic"),
        "release": t.get("release"),
        "space": t.get("space"),  # ORCH-4222
        "created_at": t.get("created_at"),
        "updated_at": t.get("updated_at"),
        "due": t.get("due"),
        "priority": t.get("priority"),  # ORCH-813: the list shows high and low
        "pinned": tickets.pinned(t),  # ORCH-6227: listed as pinned, also when it is closed
        "revision": t.get("revision"),
        "hidden": _hidden(t),
        "questions_open": sum(
            1 for q in t.get("questions") or [] if isinstance(q, dict) and q.get("answer") is None
        ),
        "asking": parked.asking({"questions": t.get("questions")}),  # ORCH-7022, for parked.why on a row
        "itself_stays": any(  # ORCH-4904: a line about what orch did that is listed until it is over
            tickets.itself_open(q) and q["itself"].get("stays") for q in t.get("questions") or []
        ),
        "answers": len(decided),
        "answered_at": max((q["at"] for q in decided if isinstance(q.get("at"), str)), default=None),
        "waiting_on": waiting if isinstance(waiting, dict) and waiting else None,
        "waits": t.get("waits") if isinstance(t.get("waits"), list) else None,
        "stands": standing.facts(t) or None,  # ORCH-4985: built, trouble with its pull request, its wait
        "bring_back": back.get("state") == "waiting",
        "steps": {
            "done": sum(1 for x in steps if x.get("done")),
            "wont": sum(1 for x in steps if x.get("wont_do") and not x.get("done")),
            "total": len(steps),
        },
        "failing": _failing(steps),
        "started": t.get("started") is True,  # a helper started on it (ORCH-5709: stuck.gone)
        "changes_asked": tickets.changes_asked(t),  # the list says it as orch ticket show does (ORCH-5106)
        "last_at": _newest(stamps),
        "event_at": event_at(t),
        "chat_lines": _chat_count(t),
        # the add-ons with data on it: `orch ticket list --ext <name>` reads only their files (ORCH-1621)
        "ext": sorted(k for k in t["ext"] if isinstance(k, str)) if isinstance(t.get("ext"), dict) else [],
        "note_head": note[:NOTE_HEAD] if isinstance(note, str) else None,
        "done_at": done_at(t),  # the Tickets page's Done order and "since" filter (ORCH-3569)
        "closed_at": t.get("closed_at"),
        # who shares a conversation's cost and time (ORCH-5544)
        "conversations": [sid for _, sid in usage._conversations(t)],
    }


def _parse(p: Path, tid: str, size: int) -> tuple[dict | None, bool, bool | None]:
    """(row, shows sync, broken) of one ticket file. The row is None when the file is not a ticket this orch
    lists (unreadable, broken JSON, id not matching the name, a newer format): the same files list_all leaves
    out. "Shows sync" is history.doc_shows_sync of whatever JSON the file holds, as history.tickets_show_sync
    reads it (a file over 64 MB counts as not showing it there, so here too). "Broken": the file holds no
    valid JSON (a hand typo, an empty file), which the person has to fix (ORCH-2019); None when the file could
    not be opened (on Windows a new file is often held for a moment, by a virus scan or another orch)."""
    from orch import history, tickets

    try:
        text = tickets.read_text(p)
    except UnicodeDecodeError:
        return None, False, True
    except OSError:
        return None, False, None  # unknown yet (ORCH-3362): a file held for a moment is read again
    try:
        t = json.loads(text)
    except (ValueError, RecursionError):
        return None, False, True
    try:
        sync = size <= 64 * 1024 * 1024 and bool(history.doc_shows_sync(t))
    except (RecursionError, AttributeError):
        sync = False
    if not isinstance(t, dict) or t.get("id") != tid:
        return None, sync, False
    m = _NEWER_RE.match(str(t.get("schema", "")))
    if (m and int(m.group(1)) > 1) or tickets.shape_problem(t):
        return None, sync, False
    try:
        return _row(tickets.fill_missing(t)), sync, False
    except (TypeError, AttributeError, ValueError, KeyError):
        return None, sync, False  # odd field shapes (a list that is no list): no row, never a broken listing


def _read_index(root: Path) -> dict:
    try:
        data = json.loads(index_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if (
        not isinstance(data, dict)
        or data.get("version") != VERSION
        or not isinstance(data.get("files"), dict)
    ):
        return {}
    return data["files"]


_swept: set[str] = set()


def _sweep_left(p: Path) -> None:
    """Delete temp files a killed writer left next to the index (once per process and folder)."""
    if str(p) in _swept:
        return
    from orch import procs

    _swept.add(str(p))
    cutoff = time.time() - procs.STALE_TMP_SECONDS
    for old in p.parent.glob(f"{p.name}.*.tmp"):
        with contextlib.suppress(OSError):
            if old.stat().st_mtime < cutoff:
                old.unlink()


def _write_index(root: Path, files: dict) -> None:
    from orch import statefile
    from orch.errors import Refused

    p = index_path(root)
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        statefile.make_folder(root, p.parent)  # never the workspace itself: it may have been moved away
        tmp.write_text(json.dumps({"version": VERSION, "files": files}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)  # never procs.replace: a reader holding the index on Windows must not stall a list
        _sweep_left(p)
    except (OSError, Refused):
        pass  # best effort (a busy or read-only file): the next call reads the changed files again
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _fresh(root: Path) -> dict:
    """{id: {"sig", "row", "traced"}} of every ticket file, the index first brought up to date (once per
    workspace inside reuse())."""
    shared = _REUSE.get()
    if shared is None:
        return _look(root)
    key = os.path.realpath(root)
    with shared["lock"]:
        if key not in shared["files"]:
            shared["files"][key] = _look(root)
        return shared["files"][key]


def _look(root: Path) -> dict:
    d, key = root / ".orch" / "tickets", os.path.realpath(root)
    kept = _KEPT.get(key)
    began = time.monotonic()
    mark = _folder_mark(d) if _rest else None  # before the files: a later write moves it
    if kept and mark:
        stood = _STOOD.get(key)
        if stood and stood[0] == mark and began - stood[1] < _rest:
            return kept[0]
    settled = bool(mark) and time.time_ns() - mark[1] > SETTLED_NS
    old, behind = kept if kept else (_read_index(root), frozenset())
    files: dict = {}
    read: list[str] = []
    try:
        entries = list(os.scandir(d))
    except OSError:
        entries = []
    for e in entries:
        m = _FILE_RE.match(e.name)
        if not m:
            continue
        try:
            if not e.is_file():
                continue
            sig = _sig(e.stat() if os.name != "nt" else os.stat(e.path))  # DirEntry has no inode on Windows
        except OSError:
            continue
        tid = m.group(1)
        was = old.get(tid)
        if isinstance(was, dict) and was.get("sig") == sig and isinstance(was.get("traced"), bool):
            row = was.get("row", False)
            # a file left out (row None) is kept only once the index knows whether it is broken (ORCH-2019)
            if (row is None and isinstance(was.get("broken"), bool)) or (
                isinstance(row, dict) and row.get("id") == tid
            ):
                files[tid] = was
                continue
        read.append(tid)
        row, sync, broken = _parse(Path(e.path), tid, sig[1])
        files[tid] = {"sig": sig, "row": row, "traced": sync}
        if row is None and broken is not None:  # no "broken": never kept, read again next look
            files[tid]["broken"] = broken
    behind = behind.union(read, old.keys() - files.keys())
    due = not kept or len(behind) > WRITE_BEHIND or not index_path(root).exists()
    if behind and due and not _NO_WRITE.get():
        _write_index(root, files)
        behind = frozenset()
    if key not in _KEPT and len(_KEPT) >= KEEP_ROOTS:
        with contextlib.suppress(StopIteration, KeyError, RuntimeError):  # another thread may drop one too
            del _KEPT[next(iter(_KEPT))]
    _KEPT[key] = (files, behind)
    # a file that could not be opened is asked again at the next look, so that look is a whole one
    if settled and not any(f.get("row") is None and "broken" not in f for f in files.values()):
        _STOOD[key] = (mark, began)
    else:
        _STOOD.pop(key, None)
    return files


def _own(row: dict) -> dict:
    """A copy the caller may change, its lists and dicts too: the kept entries stay as they were read."""
    out = dict(row)
    for k in ("steps", "waiting_on", "waits", "ext"):  # the fields of _row that hold one
        if isinstance(out.get(k), dict | list):
            out[k] = out[k].copy()
    return out


def rows(root: Path, include_hidden: bool = False) -> list[dict]:
    """One row per ticket, by creation time (as tickets.list_all), hidden tickets (Chat, Manager, sessions)
    left out unless include_hidden. Fresh on every call. The rows are copies the caller may change."""
    found = (f["row"] for f in _fresh(root).values())
    out = [_own(r) for r in found if isinstance(r, dict) and (include_hidden or not r.get("hidden"))]
    out.sort(key=lambda r: (str(r.get("created_at") or ""), r["id"]))  # a hand-edited number too
    return out


def changed_since(root: Path, at: float, keep) -> bool:
    """A ticket whose row passes `keep(row)` was written at `at` (epoch seconds) or later. From the same look
    as rows(): no file is opened for it (needs.py: is an add-on's saved answer still right?)."""
    ns = int(at * 1e9)
    return any(
        f["sig"][2] >= ns and isinstance(f.get("row"), dict) and keep(f["row"]) for f in _fresh(root).values()
    )


def broken(root: Path) -> list[str]:
    """The file names (t_x.json) of the ticket files that hold no valid JSON, sorted: from the same look as
    rows(), so inside reuse() it costs no second pass over the files."""
    return sorted(f"{tid}.json" for tid, f in _fresh(root).items() if f.get("broken"))


def without_row(root: Path) -> list[str]:
    """The file names (t_x.json) of the ticket files that give no row: broken, odd in shape, or not read in
    this look. From the same look as rows()."""
    return sorted(f"{tid}.json" for tid, f in _fresh(root).items() if f.get("row") is None)


def unread(root: Path) -> list[str]:
    """Ids of the ticket files that could not be opened in this look (ORCH-3362): the next look reads them
    again, so a caller that keeps rows while no file changes must not keep these."""
    return sorted(tid for tid, f in _fresh(root).items() if f.get("row") is None and "broken" not in f)


def load_where(root: Path, keep, include_hidden: bool = False) -> list[dict]:
    """The stored tickets whose index row passes `keep(row)`, by creation time, as tickets.list_all reads
    them: only their files are read (ORCH-1621: a read that needs a few tickets never opens all 10,000).
    Hidden tickets (Chat, Manager, sessions) only with include_hidden. Without a usable index every ticket is
    read and its row worked out here, so the answer is the same."""
    from orch import tickets

    try:
        found = rows(root, include_hidden=include_hidden)
    except Exception:  # noqa: BLE001 - no index (or a broken one): every ticket, filtered the same way
        return [t for t in tickets.list_all(root, include_general=include_hidden) if keep(_row(t))]
    out = []
    for r in found:
        if not keep(r):
            continue
        try:
            out.append(tickets.load(root, r["id"]))
        except Exception:  # noqa: BLE001 - a ticket that cannot be read is left out (as list_all skips it)
            continue
    return out


class Kept:
    """For a loop that needs a few fields of the same tickets again and again (ORCH-5790: the pull requests
    watcher parsed every open ticket with its history each minute, also when nothing changed).
    `shape(ticket)` gives the fields; it is kept while the ticket's file stays as it was and asked again
    when it changed. One thread only; the caller does not change what it gets."""

    def __init__(self, shape):
        self.shape, self.have = shape, {}

    def read(self, root: Path, keep) -> list[dict]:
        """The shaped tickets whose index row passes `keep(row)`, hidden ones left out, by creation time."""
        from orch import tickets
        from orch.errors import Refused

        have, out = {}, []
        for tid, f in _fresh(root).items():
            row = f.get("row")
            if not isinstance(row, dict) or row.get("hidden") or not keep(row):
                continue
            was = self.have.get(tid)
            if was is None or was[0] != f["sig"]:
                try:
                    was = (f["sig"], self.shape(tickets.load(root, tid)))
                except (Refused, OSError, ValueError):
                    continue  # not readable now: left out, as in a list, and read again next time
            have[tid] = was
            out.append((str(row.get("created_at") or ""), tid, was[1]))
        self.have = have
        return [t for _, _, t in sorted(out, key=lambda x: x[:2])]


def any_shows_sync(root: Path) -> bool:
    """history.tickets_show_sync from the index: some ticket file carries sync's own traces."""
    return any(f.get("traced") for f in _fresh(root).values())


def counts(root: Path) -> dict:
    """{"total": n, "by_status": {status: n}} of the listed tickets (hidden ones left out)."""
    by: dict[str, int] = {}
    rs = rows(root)
    for r in rs:
        by[str(r.get("status"))] = by.get(str(r.get("status")), 0) + 1
    return {"total": len(rs), "by_status": by}


def children_counts(all_rows: list[dict]) -> dict[str, dict]:
    """{parent id: {"total", "closed", "open"}} in one pass (tickets.children_counts asks one parent at a
    time, which is quadratic over a big list)."""
    out: dict[str, dict] = {}
    for r in all_rows:
        parent = r.get("parent")
        if not isinstance(parent, str):
            continue
        c = out.setdefault(parent, {"total": 0, "closed": 0, "open": 0})
        c["total"] += 1
        c["closed" if r.get("status") in _CLOSED else "open"] += 1
    return out


def children(root: Path, tid: str) -> list[dict]:
    """The rows of one ticket's sub-tickets, by creation time, hidden tickets left out (as rows()). One pass
    over the look, and only these rows are copied and sorted: rows() copies and sorts every row, 13 ms at
    10,000 tickets, and every Review card asks for its sub-tickets (ORCH-4889)."""
    out = [_own(r) for r in once("parents", root, lambda: _by_parent(root)).get(tid, ())]
    out.sort(key=lambda r: (str(r.get("created_at") or ""), r["id"]))
    return out


def _by_parent(root: Path) -> dict[str, list[dict]]:
    """{parent id: its sub-tickets' rows}, hidden ones left out (200 Review cards ask in one pass)."""
    out: dict[str, list[dict]] = {}
    for f in _fresh(root).values():
        r = f["row"]
        if isinstance(r, dict) and isinstance(r.get("parent"), str) and not r.get("hidden"):
            out.setdefault(r["parent"], []).append(r)
    return out


def no_children() -> dict:
    return {"total": 0, "closed": 0, "open": 0}


def load(root: Path, ids) -> dict[str, dict]:
    """{id: ticket} of these tickets read in full, in the given order: the readers that pick from the index
    rows first and read only the files they need (ORCH-1622). A file that cannot be read, a hidden ticket or a
    newer orch's file is left out, as tickets.list_all leaves it out."""
    from orch import tickets
    from orch.errors import Refused

    out: dict[str, dict] = {}
    for tid in ids:
        if tid in out:
            continue
        try:
            t = tickets.load(root, tid)
        except (Refused, OSError, ValueError, KeyError):
            continue
        if isinstance(t, dict) and t.get("id") == tid and not tickets.is_hidden(t):
            out[tid] = t
    return out


def hidden_or_unknown(root: Path) -> tuple[list[str], list[str]]:
    """(ids of hidden tickets, ids of files the index has no row for: unreadable, broken or a newer orch's),
    from the index (ORCH-1622: harness._general_lines read every ticket file on every private write).
    A caller that must not miss a hidden ticket reads the second list in full itself."""
    hidden, unknown = [], []
    for tid, f in sorted(_fresh(root).items()):
        row = f.get("row")
        if isinstance(row, dict):
            if row.get("hidden"):
                hidden.append(tid)
        else:
            unknown.append(tid)
    return hidden, unknown
