"""Who a ticket's person fields show as: ONE rule for every reader (contracts/history.md).

A ticket can hold person attribution in several fields: history[].by, checklist[].evidence[].by,
checklist[].by and wont_by, questions[].answered_by, refs[].by, plan.by and
description_by. Once sync is ENABLED for a workspace (sync_enabled), a field whose value is not a plain agent
label shows as written only when this core can prove it here:

  (a) core created that exact object (a history line, a piece of evidence, a reference, a step's "doing" mark)
      on this machine: the ONE history-append point (tickets.add_history), the ONE evidence-append point
      (tickets.add_evidence), the ref-add point and the step-start point (tickets.check_start: the step's id,
      state, by and at) mark the object they create (`created`); tickets.write, the one write path, records
      the canonical digest of every marked object that is in the ticket it writes (`register_written`) in a
      local store, .orch/run/own-lines/<ticket id>.json (never synced; plain digests, no key). The
      old file is never diffed against the new one: a line core did not create in this process is never
      recorded. A store that cannot be written leaves the object unverified (fail closed); or
  (b) a question's answered_by when a line of that actor records exactly that answer.

Everything else is shown as SYNC_BY ("(synced, not verified here) " before a history text), to people and
agents alike. The stored bytes are never changed (both machines keep the same file).

A workspace where sync was never enabled is not touched: shown_ticket returns the very same object, no store
is read or written, so the output is byte-for-byte what it was without this module.

Readers never read `history` or evidence `by` themselves (tests/test_history_lint.py): they take `lines`,
`shown_ticket` or `shown_json` with the workspace root (required: a caller without one looks it up).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from orch import home as orch_home
from orch import safefile

SYNC_BY = "agent:sync"  # reserved: tickets.current_actor refuses it, only core and the sync merge write it
UNRECORDED_BY = "agent:not recorded"  # shown only, never stored: an answer orch did not record
SYNCED_UNVERIFIED = "(synced, not verified here) "
RESERVED_AGENT_LABELS = ("sync",)
OWN_LINES = (".orch", "run", "own-lines")  # local-only (run/ is never synced); one MAC'd file per ticket
SYNC_REPO = (".orch", ".git")  # the sync add-on's state repository
SYNC_RUN = (".orch", "run", "sync")  # the sync add-on's local records
# written while sync is left off, never shows use: the person's choice, the background process and the
# encrypted copy (ORCH-4876), which only sends out. A step that can fetch first writes the enabled record.
# A file missing here makes the workspace read as synced for every program that looks while it is there
# (ORCH-5394: the "Copy now" flag); the sync add-on's tests check the encrypted copy's names against it.
SYNC_CHOICE_ONLY = frozenset(
    {"idle", "settings.json", "process.json", "stop", "wake", "wakes", "loop.json", "loop.lock", "loop.log"}
    | {"copy.json", "copy-state.json", "copy-index.json", "copy.lock", "copy-asked"}
)
ENABLED_DIR = "sync-enabled"  # guarded orch home: <sha256("path:"+realpath)>.json and <sha256("ws:"+id)>.json
OWN_MAX = 20_000  # digests kept per kind and ticket (the oldest go first)
OWN_BYTES = 4 * 1024 * 1024  # a larger store file verifies nothing for THAT ticket only
_TID_RE = re.compile(r"t_[a-z0-9]{6,16}")
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
KINDS = ("lines", "evidence", "refs", "steps", "answers", "waits", "asked", "status", "review_off")
_OPTIONAL_KINDS = (
    "steps",
    "answers",
    "waits",
    "asked",
    "status",
    "review_off",
)  # in the store file only once they hold a digest
# recorded only while the ticket holds them (register_written)
_FOLLOW_KINDS = ("waits", "status", "asked", "review_off")
# ORCH-5391: in every store file this core writes. A file without it and without any of _FOLLOW_KINDS was
# written by an orch that did not record them: _made_before says what its lines prove
_TAKEN = "taken"
_REF_LOOSE = ("title", "status", "thumb")  # an add-on or a person edits these later; not part of the digest
# a step's "doing" mark (tickets.check_start), bound to the step's CONTENT (text, covers): a rewritten
# step is not the one the person started. The rest (done, evidence, ...) changes.
_STEP_MARK = ("id", "state", "by", "at", "text", "covers")
_ANSWER_MARK = (
    "id",
    "text",
    "options",
    "kind",
    "action",  # what answering does (e.g. the relay:allow message): a rewritten action was not answered
    "answer",
    "answered_by",
    "via",
)  # what an answer was given to
# a question as it was asked here (ORCH-5298): its answer, card and decision change later and are not part
_ASKED_MARK = ("id", "text", "options", "kind", "action")


def is_agent_history_author(by) -> bool:
    """Only explicit agent labels are safe as unverified attribution (orch_sync.merge has the same rule)."""
    if not isinstance(by, str) or not by.isascii() or by != unicodedata.normalize("NFKC", by):
        return False
    label = by.casefold()
    return bool(re.fullmatch(r"agent:[a-z0-9._-]{1,40}", label)) and not label[6:].startswith(
        ("relay", "phone", "ph_")
    )


def is_reserved_label(by) -> bool:
    """agent:sync (any case): only core and the sync merge give a line this label, never a real agent."""
    return isinstance(by, str) and by.casefold() in {f"agent:{x}" for x in RESERVED_AGENT_LABELS}


def needs_proof(by) -> bool:
    """A value that would be believed as written (not a plain agent label) needs proof once sync is on."""
    return not is_agent_history_author(by)


def is_person_line(line) -> bool:
    """A SHOWN line or entry (from `lines` / `shown_ticket`) is the person's: its author is human:<name>.
    Never ask this of a raw stored value."""
    by = line.get("by") if isinstance(line, dict) else line
    return isinstance(by, str) and by.startswith("human:") and len(by) > len("human:")


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _switch_lines(ticket: dict) -> list:
    from orch import tickets

    texts = (tickets.HUMAN_REVIEW_ON, tickets.HUMAN_REVIEW_OFF)
    lines = [h for h in ticket.get("history") or [] if isinstance(h, dict) and h.get("text") in texts]
    return sorted([str(h.get("at")), h["text"]] for h in lines)


def _digest(kind: str, obj) -> str | None:
    """sha256 of the canonical JSON of [kind, object]; None when it cannot be written canonically (NaN, a lone
    surrogate, ...): such an object is never verified."""
    try:
        if kind == "refs" and isinstance(obj, dict):
            obj = {k: v for k, v in obj.items() if k not in _REF_LOOSE}
        if kind == "steps" and isinstance(obj, dict):
            obj = {k: obj.get(k) for k in _STEP_MARK}
        if kind == "asked" and isinstance(obj, dict):
            obj = {k: obj.get(k) for k in _ASKED_MARK}
        if kind == "status" and isinstance(obj, dict):
            obj = {"status": obj.get("status")}  # the ticket itself: where this computer put it
        if kind == "review_off":
            # the ticket itself (ORCH-5835): off, with every line about the switch. On and off again on
            # another computer brings new lines, so an older Off from here no longer counts, also when both
            # come with one sync
            obj = {"human_review": False, "said": _switch_lines(obj)}
        if kind == "answers" and isinstance(obj, dict):
            orig, obj = obj, {k: obj.get(k) for k in _ANSWER_MARK}
            # Review stack (RULE A): bound only when present, so an answer without them keeps its digest;
            # decision.replaced_by changes later (a newer answer) and is never part of the binding
            for k in ("decision", "card", "shown", "previewed"):
                v = orig.get(k)
                if k == "decision" and isinstance(v, dict):
                    v = {a: b for a, b in v.items() if a != "replaced_by"} or None
                if v is not None:
                    obj[k] = v
        return hashlib.sha256(_canon([kind, obj]).encode("utf-8")).hexdigest()
    except (TypeError, ValueError, RecursionError):
        return None


def bound_evidence(ev, step) -> dict:
    """An evidence piece together with the content of the step it belongs to (id, text, covers): its digest
    proves the piece for THAT step as written, so a rewritten step does not keep core's evidence."""
    st = step if isinstance(step, dict) else {}
    return {"ev": ev, "step": {k: st.get(k) for k in ("id", "text", "covers")}}


# what a standing answer rests on besides _ANSWER_MARK (tickets.standing_answer): in a second digest of its
# own, so an answer recorded before it existed stays proven and only is asked anew
_STANDS_MARK = ("because", "if_wait", "facts", "check", "checks", "said", "answered_at", "taken_back")


def _stands_digest(q) -> str | None:
    d = _digest("answers", q)
    return d and _digest("answers:stands", {"answer": d, **{k: q.get(k) for k in _STANDS_MARK}})


def _answer_digests(q) -> list[str]:
    """What the store keeps of an answer given here: what was answered, and what lets it stand again."""
    return [d for d in (_digest("answers", q), _stands_digest(q)) if d]


def _asked_digests(q) -> list[str]:
    """What the store keeps of a question asked here: its words (`asked_here`) and, for an answer orch gives
    by itself, everything the person is shown with the recommended option (`shown_here`, ORCH-5310)."""
    return [d for d in (_digest("asked", q), _shown_digest(q)) if d]


def _shown_digest(q) -> str | None:
    from orch import tickets

    d = tickets.question_digest(q)
    return None if d == tickets.QUESTION_UNENCODABLE else _digest("asked:shown", d)


def line_digest(line) -> str | None:
    return _digest("lines", line)


# ----------------------------------------------------------------------- objects core created (append points)

# (kind, id(obj)) -> obj; the reference keeps the id unique
_CREATED: dict[tuple[str, int], object] = {}
_CREATED_LOCK = threading.Lock()
_CREATED_MAX = 4096


def created(kind: str, obj) -> None:
    """Called by core's append points ONLY (tickets.add_history, tickets.add_evidence, tickets.ref_add and the
    step-start point tickets.check_start): this exact object was made by core in this call. It is recorded
    when the ticket holding it is written."""
    if kind not in KINDS or not isinstance(obj, dict):
        return
    with _CREATED_LOCK:
        if len(_CREATED) >= _CREATED_MAX:  # objects of ops that never wrote (refused): the oldest go
            for k in list(_CREATED)[: _CREATED_MAX // 2]:
                del _CREATED[k]
        _CREATED[kind, id(obj)] = obj


def created_lines(ticket: dict) -> list[dict]:
    """The history lines core made for `ticket` in this process and not yet recorded (by identity). Read only:
    tickets.write lets the people list stamp them (people.stamp) before their digest is taken."""
    lines = ticket.get("history") if isinstance(ticket, dict) else None
    if not isinstance(lines, list):
        return []
    with _CREATED_LOCK:
        if not _CREATED:
            return []
        out = []
        for h in lines:
            if h is not None and _CREATED.get(("lines", id(h))) is h:
                out.append(h)
        return out


def created_answers(ticket: dict, kind: str = "answers") -> list[dict]:
    """The answers core gave (kind "asked": the questions it asked) in this process that are in `ticket` and
    not yet written (by identity)."""
    qs = ticket.get("questions") if isinstance(ticket, dict) else None
    with _CREATED_LOCK:
        if not _CREATED or not isinstance(qs, list):
            return []
        return [q for q in qs if q is not None and _CREATED.get((kind, id(q))) is q]


def _take_created(ticket: dict) -> dict[str, list]:
    """The marked objects that are in `ticket` (by identity, never by content), removed from the marks."""
    found: dict[str, list] = {k: [] for k in KINDS}
    with _CREATED_LOCK:
        if not _CREATED:
            return found

        def take(kind, obj):
            if obj is not None and _CREATED.get((kind, id(obj))) is obj:
                del _CREATED[kind, id(obj)]
                found[kind].append(obj)
                return True
            return False

        for h in ticket.get("history") if isinstance(ticket.get("history"), list) else []:
            take("lines", h)
        for c in ticket.get("checklist") if isinstance(ticket.get("checklist"), list) else []:
            if isinstance(c, dict):
                take("steps", c)
            for ev in (c.get("evidence") if isinstance(c, dict) else None) or []:
                if take("evidence", ev):
                    found["evidence"][-1] = bound_evidence(ev, c)
        for r in ticket.get("refs") if isinstance(ticket.get("refs"), list) else []:
            take("refs", r)
        for q in ticket.get("questions") if isinstance(ticket.get("questions"), list) else []:
            take("answers", q) or take("asked", q)
        for w in _waits_in(ticket):
            take("waits", w)
        take("status", ticket)
        take("review_off", ticket)
    return found


def _waits_in(ticket: dict) -> list[dict]:
    """Every wait the ticket holds now: `waiting_on`, the `waits` list (the same object may be in both) and a
    Prepare that waits for the helper's sign-in (`prepare` with signin, ORCH-5298)."""
    ws = ticket.get("waits") if isinstance(ticket.get("waits"), list) else []
    p = ticket.get("prepare")
    prep = p if isinstance(p, dict) and p.get("signin") is True else None
    return [w for w in (ticket.get("waiting_on"), *ws, prep) if isinstance(w, dict)]


def _open_questions_in(ticket: dict) -> list[dict]:
    qs = ticket.get("questions") if isinstance(ticket.get("questions"), list) else []
    return [q for q in qs if isinstance(q, dict) and q.get("answer") is None]


def register_written(root: Path, ticket: dict) -> None:
    """tickets.write, under the ticket lock, after the file is replaced: record the objects core created for
    this ticket in this process (`created`). Only once sync is enabled. Never raises; a failure leaves them
    unverified (fail closed)."""
    try:
        if not isinstance(ticket, dict):
            return
        found = _take_created(ticket)
        if not sync_enabled(root):
            return
        # ORCH-5175: a wait counts as made here only while the ticket holds it; one that fired or was cleared
        # is forgotten, so the same wait written back through sync later is not this computer's. ORCH-5298:
        # the same for the status this computer put the ticket in and for a question while it is open.
        # ORCH-5835: and for "I review the result" off, whichever way it is turned on again
        now = {
            "waits": {d for d in (_digest("waits", w) for w in _waits_in(ticket)) if d},
            "status": {_digest("status", ticket)},
            "asked": {d for q in _open_questions_in(ticket) for d in _asked_digests(q)},
            "review_off": {_digest("review_off", ticket)} if ticket.get("human_review") is False else set(),
        }
        remember(root, ticket.get("id"), found, held_now=now)
    except Exception:  # noqa: BLE001 - recording is best effort; a missed object only shows as not verified
        pass


# ------------------------------------------------------------------------------------- sync enabled

_ENABLED: dict[str, object] = {}  # realpath -> True (for good in this process) | the state key of a "no"
_TICKET_MARKS: dict[tuple, bool] = {}  # (path, mtime_ns, size) -> the file shows sync


def _keys(root: Path) -> list[str]:
    out = ["path:" + os.path.realpath(root)]
    with contextlib.suppress(Exception):
        from orch import addons

        ws = addons.workspace_id(Path(root), create=False)
        if ws:
            out.append("ws:" + ws)
    return out


def _enabled_paths(root: Path) -> list[Path]:
    """Where the enabled record may be: per key (the workspace's real path AND its id), in the guarded home
    and in the account's default orch home (an environment that makes the guarded home refuse cannot hide a
    real install's record)."""
    names = [hashlib.sha256(k.encode()).hexdigest()[:32] + ".json" for k in _keys(root)]
    homes = []
    with contextlib.suppress(Exception):
        homes.append(orch_home.guarded_home(root))
    with contextlib.suppress(Exception):
        homes.append(orch_home.account_home() / ".orch-tool")
    return [h / ENABLED_DIR / n for h in homes for n in names]


def enabled_recorded(root: Path) -> bool:
    return any(os.path.lexists(p) for p in _enabled_paths(Path(root)))


def doc_shows_sync(doc) -> bool:
    """This ticket document carries sync's own traces (ext.sync, or a line by the reserved sync label): it was
    received through sync at some point, so it is never "locally created"."""
    if not isinstance(doc, dict):
        return False
    ext = doc.get("ext")
    hist = doc.get("history") if isinstance(doc.get("history"), list) else []
    return (isinstance(ext, dict) and "sync" in ext) or any(
        isinstance(h, dict) and is_reserved_label(h.get("by")) for h in hist
    )


def _ticket_shows_sync(p: Path) -> bool:
    try:
        st = os.lstat(p)
        key = (str(p), st.st_mtime_ns, st.st_size)
        if key in _TICKET_MARKS:
            return _TICKET_MARKS[key]
        raw = p.read_bytes() if st.st_size <= 64 * 1024 * 1024 else b""
        hit = False
        # only a skip of what cannot hold a trace: is_reserved_label is caseless (casefold), and JSON may
        # \u-escape any letter; plain ASCII without escapes casefolds as lower(), so only that is filtered
        if b"sync" in raw.lower() or b"\\u" in raw or not raw.isascii():
            hit = doc_shows_sync(json.loads(raw))
    except (OSError, ValueError, RecursionError, AttributeError):
        return False
    if len(_TICKET_MARKS) > 20_000:
        _TICKET_MARKS.clear()
    _TICKET_MARKS[key] = hit
    return hit


def tickets_show_sync(root: Path) -> bool:
    """Some ticket carries sync's own traces (ext.sync, or a line by the reserved sync label)."""
    folder = Path(root, ".orch", "tickets")
    try:
        files = sorted(folder.glob("t_*.json"))
    except OSError:
        return False
    return any(_ticket_shows_sync(p) for p in files)


def _index_shows_sync(root: Path) -> bool:
    """tickets_show_sync through the ticket index (ORCH-521): the flag is kept per ticket file and read
    again whenever that file changed, so a list does not open every ticket. Adopting (enable_sync) still
    reads every file itself."""
    from orch import ticketindex

    return ticketindex.any_shows_sync(root)


def _state_key(root: Path) -> tuple:
    out = []
    for parts in ((".orch",), (".orch", "run"), (".orch", "tickets")):
        try:
            out.append(os.lstat(Path(root, *parts)).st_mtime_ns)
        except OSError:
            out.append(None)
    return tuple(out)


def sync_run_used(root: Path) -> bool:
    """The sync add-on's local records show it was used. A folder holding only what is there while sync is
    left off (SYNC_CHOICE_ONLY) does not: nothing was ever fetched (ORCH-2114). Anything else (an empty folder
    too) or a folder that cannot be listed counts (fail closed)."""
    p = Path(root, *SYNC_RUN)
    if not os.path.lexists(p):
        return False
    try:
        if os.path.islink(p) or not p.is_dir():
            return True
        names = [n for n in os.listdir(p) if not n.startswith(".tmp-")]  # half a write, gone in a moment
    except OSError:
        return True
    return not names or not set(names) <= SYNC_CHOICE_ONLY


def sync_enabled(root: Path) -> bool:
    """Is sync enabled for this workspace (now or ever)? Any of: the sync repository (.orch/.git), the sync
    add-on's local records (.orch/run/sync, beyond a left-off choice), the enabled record (keyed by real path
    AND workspace id), or a ticket showing sync's traces. Only "none of these" is sync-free. `root` is
    required."""
    if root is None:
        raise TypeError("history.sync_enabled needs the workspace root")
    from orch import ticketindex

    # asked for every ticket whose lines are read: hundreds of times per state build (ORCH-5741)
    return ticketindex.once("sync_enabled", root, lambda: _sync_enabled(Path(root)))


def _sync_enabled(root: Path) -> bool:
    rp = os.path.realpath(root)
    if _ENABLED.get(rp) is True:
        return True
    # The two sync folders are checked every time: the cached "no" is keyed on folder times, and on Windows a
    # folder made within the same clock tick does not move them (winvm red on develop e38df1fc).
    if os.path.lexists(Path(root, *SYNC_REPO)) or sync_run_used(root):
        _ENABLED[rp] = True
        return True
    state = _state_key(root)
    if _ENABLED.get(rp) == state:
        return False
    found = enabled_recorded(root) or _index_shows_sync(root)
    _ENABLED[rp] = True if found else state
    return found


def ensure_key(root: Path) -> None:
    """The workspace's local id and key folder exist (the own-lines store lives next to them). Raises
    Refused when the guarded orch home cannot be used."""
    from orch import addons

    addons.workspace_id(Path(root), create=True)
    orch_home.key_dir(Path(root))


def enable_sync(root: Path, adopt: bool = False) -> bool:
    """The sync add-on calls this first in every repo.ensure, whatever state the repository is in (before it
    can refuse). Once per workspace and only with `adopt` (the add-on passes it for a workspace that never
    synced: no state repository, no earlier step's state): adopt the person fields already in this machine's
    tickets as its own, but NEVER when a ticket already shows sync's traces (they may hold another machine's
    lines) or the record exists; then write the record (keyed by real path and workspace id). True when this
    call adopted. Raises Refused when the record cannot be written: sync must not run without it."""

    root = Path(root)
    ensure_key(root)
    adopted = False
    if adopt and not enabled_recorded(root) and not tickets_show_sync(root):
        adopt_local_objects(root)
        adopted = True
    home = orch_home.guarded_home(root)
    folder = home / ENABLED_DIR
    orch_home._private_dir(folder, home)
    keys = _keys(root)
    record = {"schema": "orch.sync-enabled/2", "keys": keys, "at": int(time.time())}
    body = json.dumps(record) + "\n"
    for k in keys:  # one file per key: a moved folder (same id) or a new id (same folder) still finds one
        p = folder / (hashlib.sha256(k.encode()).hexdigest()[:32] + ".json")
        if not os.path.lexists(p):
            orch_home._write_private(p, body)
    _ENABLED[os.path.realpath(root)] = True
    return adopted


# ----------------------------------------------------------------------------------- own-objects store

_OWN_CACHE: dict[tuple, dict | None] = {}


def _own_path(root: Path, tid: str) -> Path:
    return Path(root, *OWN_LINES, f"{tid}.json")


def _own_record(tid: str, have: dict) -> dict:
    # "steps" is in the record (and the file) only once it holds a digest: a store written before it verifies
    kept = {k: have[k] for k in KINDS if k not in _OPTIONAL_KINDS or have.get(k)}
    return {"ticket": tid, **kept, _TAKEN: True}


def _parse_own(raw: bytes, tid: str) -> dict | None:
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("schema") != "orch.own-lines/2" or data.get("ticket") != tid:
        return None
    have = {}
    for k in KINDS:
        v = data.get(k, [] if k in _OPTIONAL_KINDS else None)
        if not isinstance(v, list) or len(v) > OWN_MAX:
            return None
        if not all(isinstance(d, str) and _DIGEST_RE.fullmatch(d) for d in v):
            return None
        have[k] = v
    have[_TAKEN] = data.get(_TAKEN) is True or any(k in data for k in _FOLLOW_KINDS)
    return have


def _read_own(root: Path, tid: str) -> dict | None:
    try:
        st = os.lstat(_own_path(root, tid))
        if st.st_size > OWN_BYTES:
            return None
        raw = safefile._read_parts(Path(root), list(OWN_LINES), [f"{tid}.json"], OWN_BYTES)
    except (OSError, safefile.TooLarge, ValueError):
        return None
    return _parse_own(raw, tid) if raw is not None else None


def _own(root: Path, tid) -> dict | None:
    """The digests this core recorded for ticket `tid`, as sets per kind: parsed once per file state. None =
    nothing verifies (no store, unreadable, oversized, MAC fails, a bad ticket id)."""
    if not isinstance(tid, str) or not _TID_RE.fullmatch(tid):
        return None
    p = _own_path(root, tid)
    try:
        st = os.lstat(p)
    except OSError:
        return None
    key = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)
    if key in _OWN_CACHE:
        return _OWN_CACHE[key]
    have = _read_own(root, tid)
    out = None
    if have is not None:
        out = {**{k: frozenset(have[k]) for k in KINDS}, _TAKEN: have[_TAKEN]}
    if len(_OWN_CACHE) > 4096:
        _OWN_CACHE.clear()
    _OWN_CACHE[key] = out
    return out


def remember(root: Path, tid, found: dict[str, list], held_now: dict[str, set] | None = None) -> bool:
    """Record these objects of ticket `tid` (per kind) as made by this core. The caller holds the ticket's
    lock. False when nothing could be recorded (they then show as not verified here: fail closed). A store
    that cannot be trusted is started again (what it held shows as not verified).
    held_now (the write path gives it): per kind that follows the ticket (waits, status, asked), the digests
    of what the ticket holds now; a recorded one that is not among them is forgotten."""
    if not isinstance(tid, str) or not _TID_RE.fullmatch(tid):
        return False
    new = {k: [d for d in (_digest(k, o) for o in found.get(k) or []) if d] for k in KINDS}
    new["asked"] = [d for q in found.get("asked") or [] for d in _asked_digests(q)]
    new["answers"] = [d for q in found.get("answers") or [] for d in _answer_digests(q)]
    root = Path(root)
    there = os.path.lexists(_own_path(root, tid))
    if not any(new.values()) and (held_now is None or not there):
        return True
    have = _read_own(root, tid) if there else None
    have = have or {k: [] for k in KINDS}
    merged = {k: list(dict.fromkeys([*have[k], *new[k]]))[-OWN_MAX:] for k in KINDS}
    for k in _FOLLOW_KINDS if held_now is not None else ():
        merged[k] = [d for d in merged[k] if d in held_now.get(k, ())]
    merged[_TAKEN] = True
    if merged == have:
        return True
    body = {"schema": "orch.own-lines/2", **_own_record(tid, merged)}
    p = _own_path(root, tid)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{secrets.token_hex(4)}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(body, separators=(",", ":")))
            os.replace(tmp, p)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink()
    except OSError:
        return False
    return True


# -------------------------------------------- a store from before the waits and the status (ORCH-5391)

# What a history line of core says about the ticket's status. A person or an agent put it there:
_SET_LINE = re.compile(r"(?:Status (\w+) -> (\w+)(?:: .*)?|Patched .*\(status (\w+) -> (\w+)\))")
# Core moved it on, from one of these statuses to that one (None: back to where it was before the wait):
_NOT_WAITING = ("open", "ready", "active", "review")
_MOVE_LINES = (
    (re.compile(r"(?:Waiting(?: until | on | again\b|: )|Asked q\d+, waiting|No helper started: ).*"),
     (*_NOT_WAITING, "waiting"), "waiting"),
    (re.compile(r"The \w+ is up|.{1,80} started"), ("open", "ready", "review", "waiting"), "active"),
    (re.compile(r"The helper stopped before the work was finished\..*|No helper started on it, so .*"),
     ("active",), "ready"),
    (re.compile(r"Wait cleared.*"), ("waiting",), "ready"),
    (re.compile(r"No longer waiting: .*"), ("waiting",), None),
    (re.compile(r"(?:Sent back by the (?:Auto )?Reviewer|Asked for changes): .*"),
     ("review", "done"), "ready"),
)  # fmt: skip
_ANSWERED_LINE = re.compile(r"Answered q\d+: .*", re.S)  # frees a ticket that waited, else moves nothing
# they change what the ticket waits for, not its status
_WAIT_LINE = re.compile(r"Patched .*|Wait .* removed; it still waits .*|q\d+ is settled; it still waits .*")


def _line_text(h) -> str:
    """The words core wrote. "" for a chat message: anyone's words, never a move."""
    return str(h.get("text") or "") if isinstance(h, dict) and h.get("chat_message") is not True else ""


def _moves(text: str) -> bool:
    return bool(
        _SET_LINE.fullmatch(text)
        or any(rx.fullmatch(text) for rx, _, _ in _MOVE_LINES)
        or _ANSWERED_LINE.fullmatch(text)
        or _WAIT_LINE.fullmatch(text)
    )


def _made_before(root: Path, tid: str) -> dict[str, list]:
    """What the store of an older orch proves about the ticket as it is on disk now (ORCH-5391): {"status":
    [ticket]} when this computer put it in the status it has, {"waits": [...]} when it set the waits it has.
    That orch recorded the history lines it made, in their order, so the newest of them that moved the ticket
    must name exactly this status or wait. A move that came through sync since, an own line that is gone, or
    words that do not name it prove nothing: the ticket stays held. Raises on what it cannot read."""
    from orch import dispatcher, tickets, triage

    doc = json.loads(tickets.ticket_path(root, tid).read_text(encoding="utf-8-sig"))
    have = _read_own(root, tid)
    if have is None or not isinstance(doc, dict) or doc.get("id") != tid:
        return {}
    lines = [h for h in doc.get("history") or [] if isinstance(h, dict)]
    by_digest = {line_digest(h): h for h in lines}
    # what core moves by itself counts only from a status that was this computer's (as status_here has it)
    core = (tickets.SYSTEM, tickets.REVIEWER, dispatcher.BY, triage.BY)
    status = before = put = last = None  # put: the line this computer's own chain of moves starts at
    for d in have["lines"]:
        h = by_digest.get(d)
        if h is None:
            status = before = put = last = None  # an own line is gone: only a later one can prove anything
            continue
        text = _line_text(h)
        if text == "Created" or text.startswith("Created under "):
            status, put = "open", h
            continue
        if not _moves(text):
            continue
        last = h
        if m := _SET_LINE.fullmatch(text):
            old, new = m.group(1) or m.group(3), m.group(2) or m.group(4)
            if h.get("by") not in core and not text.startswith(f"Status {old} -> {new}:"):
                put = h
            elif status != old:
                put = None
            status = new
            continue
        if _ANSWERED_LINE.fullmatch(text):
            status = "ready" if status == "waiting" else status
            continue
        for rx, froms, to in _MOVE_LINES:
            if rx.fullmatch(text):
                if status not in froms:
                    put = None
                if to == "waiting" and status != "waiting":
                    before = status
                status = to or before
                break

    def alone(since) -> bool:
        """No move by a line this computer did not make, at that time or later."""
        own, at = set(have["lines"]), str(since.get("at") or "")
        return not any(
            str(h.get("at") or "") >= at and _moves(_line_text(h)) and line_digest(h) not in own
            for h in lines
        )

    found: dict[str, list] = {}
    if put is not None and status == doc.get("status") and alone(put):
        found["status"] = [doc]
    if last is not None and alone(last):
        found["waits"] = _waits_named(root, doc, last)
    return found


def _waits_named(root: Path, doc: dict, line: dict) -> list[dict]:
    """The waits of the ticket when `line` is what core writes for setting exactly these; else []."""
    from orch import net, startwhen, tickets

    text, cur = _line_text(line), doc.get("waiting_on")
    if doc.get("status") != "waiting" or not isinstance(cur, dict):
        return []
    if cur == {"kind": "external", "ref": cur.get("ref"), "signin": True}:
        head = "No helper started: "
        return [cur] if text.startswith(head) and text[len(head) :][:200] == cur["ref"] else []
    ws = tickets.active_waits(doc)
    if cur not in ws:
        return []
    made = datetime.fromisoformat(str(line.get("at")).replace("Z", "+00:00")).astimezone()

    def words(w: dict) -> str:
        return f"until {net.when(w['until'], made)}" if w["kind"] == "time" else tickets.wait_words(w)

    for w in ws:
        if set(w) - ({"kind", "until"} if w["kind"] == "time" else {"kind", "ref", "on", "at", "workspace"}):
            return []  # it holds more than its line names
    new = ws[-1]  # `orch wait --also` adds at the end and names the ones it keeps
    said = startwhen.note(new, root) if new["kind"] == "ticket" else f"Waiting {words(new)}"
    if ws[:-1]:
        said += f", and {'; '.join(words(w) for w in ws[:-1])}"
    return ws if text == said or text.startswith(f"{said} (it replaced the wait ") else []


def take_over(root: Path, tid) -> None:
    """tickets.write, under the ticket lock, before the file is replaced: a store of an older orch gets the
    status and the waits it proves (_made_before), once; from then on they are recorded as they are made.
    Never raises; what cannot be read is not taken over (fail closed)."""
    try:
        # sync_enabled last: it looks through all tickets, and nearly no write has an old store (ORCH-5826)
        if (own := _own(root, tid)) is not None and not own[_TAKEN] and sync_enabled(root):
            remember(root, tid, _made_before(root, tid))
    except Exception:  # noqa: BLE001
        pass


def _recorded(root: Path, tid, kind: str, obj) -> bool:
    """Is this wait, question or status in the store of ticket `tid` as made here?"""
    own, d = _own(root, tid), _digest(kind, obj)
    if own is None or d is None:
        return False
    if not own[_TAKEN]:  # read only: the next write of the ticket keeps it (take_over)
        return d in {_digest(kind, o) for o in _made_before(root, tid).get(kind, ())}
    return d in own[kind]


def _adopt_relay_allow(root: Path, doc: dict) -> None:
    """A relay:allow question asked here before sync was on (relay writes no binding while sync-free): its
    binding to the ticket's allow_message, "applied" as the ticket says (the same trust as adopted lines)."""
    r = (doc.get("ext") or {}).get("relay") if isinstance(doc.get("ext"), dict) else None
    mid = r.get("allow_message") if isinstance(r, dict) else None
    if not isinstance(mid, str):
        return
    for q in doc.get("questions") or []:
        if isinstance(q, dict) and q.get("kind") == "relay:allow" and isinstance(q.get("id"), str):
            orch_home.relay_allow_set(
                root, doc["id"], q["id"], mid, applied=r.get("allow_applied") == q["id"]
            )


def adopt_local_objects(root: Path) -> int:
    """The one-time adoption when sync is first enabled (enable_sync, BEFORE the first fetch and only when no
    ticket shows sync's traces): the person fields already in this machine's tickets are its own. Returns how
    many tickets were adopted."""
    from orch import tickets

    root = Path(root)
    folder = tickets.tickets_dir(root)
    if not folder.is_dir():
        return 0
    n = 0
    for p in sorted(folder.glob("t_*.json")):
        tid = p.stem
        if not _TID_RE.fullmatch(tid) or p.is_symlink():
            continue
        try:
            with tickets.locked(root, tid):
                doc = json.loads(p.read_text(encoding="utf-8-sig"))
                if not isinstance(doc, dict) or doc.get("id") != tid:
                    continue
                found = {
                    "lines": [h for h in doc.get("history") or [] if isinstance(h, dict)],
                    "evidence": [
                        bound_evidence(e, c)
                        for c in doc.get("checklist") or []
                        if isinstance(c, dict)
                        for e in c.get("evidence") or []
                        if isinstance(e, dict)
                    ],
                    "answers": [
                        q
                        for q in doc.get("questions") or []
                        if isinstance(q, dict)
                        and q.get("answer") is not None
                        and q.get("answered_by") is not None
                    ],
                    "refs": [r for r in doc.get("refs") or [] if isinstance(r, dict)],
                    "steps": [c for c in doc.get("checklist") or [] if isinstance(c, dict) and "by" in c],
                    "waits": _waits_in(doc),
                    "asked": _open_questions_in(doc),
                    "status": [doc],
                    "review_off": [doc] if doc.get("human_review") is False else [],
                }
                if remember(root, tid, found):
                    n += 1
                _adopt_relay_allow(root, doc)
        except Exception:  # noqa: BLE001 - a ticket that cannot be read adopts nothing (its lines: unverified)
            continue
    return n


# ------------------------------------------------------------------------------------- decisions (b)


def _at(v) -> float | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


class _Proof:
    """Everything one read needs to judge person fields, built once per call (shown_json over many tickets
    shares it): the workspace root."""

    def __init__(self, root: Path):
        self.root = Path(root)


# ------------------------------------------------------------------------------------------- shown


def _demoted_line(h: dict) -> dict:
    out = {**h, "by": SYNC_BY, "text": SYNCED_UNVERIFIED + str(h.get("text", ""))}
    out.pop("by_name", None)  # a typed name on a line nobody here can vouch for is not shown
    return out


def _shown(proof: _Proof, t: dict) -> dict:
    tid = t.get("id")
    own = _own(proof.root, tid) or {}
    has = lambda kind, obj: (d := _digest(kind, obj)) is not None and d in own.get(kind, ())  # noqa: E731
    out = dict(t)
    changed = False

    hist = t.get("history") if isinstance(t.get("history"), list) else None
    if hist is not None and any(isinstance(h, dict) and needs_proof(h.get("by")) for h in hist):
        new_hist = []
        for h in hist:
            if isinstance(h, dict) and needs_proof(h.get("by")) and not has("lines", h):
                new_hist.append(_demoted_line(h))
                continue
            new_hist.append(h)
        if new_hist != hist:
            out["history"], changed = new_hist, True
    proven_lines = [
        h for h in (out.get("history") if isinstance(out.get("history"), list) else []) if isinstance(h, dict)
    ]

    checklist = t.get("checklist") if isinstance(t.get("checklist"), list) else None
    if checklist is not None:
        new_list = []
        for c in checklist:
            if not isinstance(c, dict):
                new_list.append(c)
                continue
            nc = c
            evs = c.get("evidence") if isinstance(c.get("evidence"), list) else None
            if evs is not None:
                # Every piece not in the own store is the sync role, with or without a `by` (an agent's too):
                # readers would otherwise give it an author (evidence_author falls back to the step's line).
                new_evs = [
                    {**e, "by": SYNC_BY}
                    if isinstance(e, dict) and not has("evidence", bound_evidence(e, c))
                    else e
                    for e in evs
                ]
                if new_evs != evs:
                    nc = {**nc, "evidence": new_evs}
            for field in ("wont_by", "by"):
                # a step mark core made here (tickets.check_start, tickets.check_wont_do); wont_by is the
                # same person as the mark's `by`
                if has("steps", c) and (field == "by" or c.get("wont_by") == c.get("by")):
                    continue
                if field in c and needs_proof(c.get(field)):
                    nc = {**nc, field: SYNC_BY}
            new_list.append(nc)
        if any(a is not b for a, b in zip(new_list, checklist, strict=True)):
            out["checklist"], changed = new_list, True

    questions = t.get("questions") if isinstance(t.get("questions"), list) else None
    if questions is not None:
        said = {(h.get("by"), h.get("text")) for h in proven_lines if not is_reserved_label(h.get("by"))}
        new_q = []
        for q in questions:
            if (
                isinstance(q, dict)
                and q.get("answered_by") is not None
                and needs_proof(q.get("answered_by"))
                and (
                    (q.get("answered_by"), f"Answered {q.get('id')}: {q.get('answer')}") not in said
                    or not has("answers", q)  # bound to the question as it was answered
                )
            ):
                q = {**q, "answered_by": SYNC_BY}
            new_q.append(q)
        if any(a is not b for a, b in zip(new_q, questions, strict=True)):
            out["questions"], changed = new_q, True

    refs_ = t.get("refs") if isinstance(t.get("refs"), list) else None
    if refs_ is not None:
        new_r = [
            {**r, "by": SYNC_BY}
            if isinstance(r, dict) and "by" in r and needs_proof(r.get("by")) and not has("refs", r)
            else r
            for r in refs_
        ]
        if any(a is not b for a, b in zip(new_r, refs_, strict=True)):
            out["refs"], changed = new_r, True

    if "description_by" in t and needs_proof(t.get("description_by")):
        out["description_by"], changed = SYNC_BY, True
    if isinstance(t.get("plan"), dict) and "by" in t["plan"] and needs_proof(t["plan"].get("by")):
        out["plan"], changed = {**t["plan"], "by": SYNC_BY}, True
    return out if changed else t


def answer_proven(root: Path, ticket, question) -> bool:
    """May an answer act as an AUTHORITY here (relay.apply_allow_answers)? Sync never enabled: yes, as before.
    Otherwise only when this core made the answer's own line here: the "Answered <id>: <answer>" line of
    exactly `answered_by` (and `via`) in this machine's own-lines store (tickets.answer registers it at core's
    append point; the phone and relay answer through it too). Any label counts only so, an agent's too: a
    peer's synced answer never decides on this machine. With the sandbox on it must also be one orch itself
    recorded (startnote.answer_here, ORCH-6679). Never raises (an error is no proof)."""
    root = _need_root(root)
    try:
        if not _noted_here(root, ticket, question):
            return False
        if not sync_enabled(root):
            return True
        if not isinstance(ticket, dict) or not isinstance(question, dict):
            return False
        by, ans = question.get("answered_by"), question.get("answer")
        if not isinstance(by, str) or ans is None or is_reserved_label(by):
            return False
        own = _own(root, ticket.get("id")) or {}
        text = f"Answered {question.get('id')}: {ans}"
        hist = ticket.get("history") if isinstance(ticket.get("history"), list) else []
        if _digest("answers", question) not in own.get("answers", ()):
            return False
        return any(
            isinstance(h, dict)
            and h.get("by") == by
            and h.get("text") == text
            and ("via" not in question or h.get("via") == question.get("via"))
            and line_digest(h) in own.get("lines", ())
            for h in hist
        )
    except Exception:  # noqa: BLE001 - fail closed
        return False


def _noted_here(root: Path, ticket, question) -> bool:
    from orch import startnote

    if not isinstance(ticket, dict) or not isinstance(question, dict):
        return not startnote.counts(root)
    return startnote.answer_here(root, ticket.get("id"), question)


def acted_ticket(root: Path, ticket):
    """The stored ticket as code that ACTS on an answer reads it (send, start, merge, deploy): shown_ticket,
    and with the sandbox on an answer orch did not record itself is no person's (ORCH-6679). Not for a screen:
    there the ticket stays as it is written."""
    shown = shown_ticket(root, ticket)
    raw = ticket.get("questions") if isinstance(ticket, dict) else None
    if not isinstance(raw, list) or not any(isinstance(q, dict) and q.get("answer") is not None for q in raw):
        return shown
    ok = [
        not isinstance(q, dict) or q.get("answer") is None or _noted_here(_need_root(root), ticket, q)
        for q in raw
    ]
    return shown if all(ok) else _without(shown, ok)


def _without(t: dict, ok: list[bool]) -> dict:
    def none(q: dict) -> dict:
        return {**{k: v for k, v in q.items() if k != "person"}, "answered_by": SYNC_BY}

    return {**t, "questions": [q if fine else none(q) for q, fine in zip(t["questions"], ok, strict=True)]}


def acted_json(root: Path, t):
    """acted_ticket for an add-on that read the ticket through the orch command (already as shown): each
    answer is looked up in the stored ticket, and must be the same there. Never raises: then none counts."""
    from orch import startnote, tickets

    qs = t.get("questions") if isinstance(t, dict) else None
    qs = qs if isinstance(qs, list) else []
    if not any(isinstance(q, dict) and q.get("answer") is not None for q in qs):
        return t
    try:
        if not startnote.counts(root) and not startnote.any_refused(root, t.get("id")):
            return t
        raw = tickets.load(root, t["id"])
        real = {q["id"]: q for q in raw["questions"] if startnote.answer_here(root, raw["id"], q)}
    except Exception:  # noqa: BLE001 - fail closed
        real = {}

    def fine(q) -> bool:
        if not isinstance(q, dict) or q.get("answer") is None:
            return True
        r = real.get(q.get("id")) or {}
        return all(r.get(k) == q.get(k) for k in ("text", "options", "kind", "action", "answer")) and (
            is_person_line({"by": r.get("answered_by")}) or not is_person_line({"by": q.get("answered_by")})
        )

    ok = [fine(q) for q in qs]
    return t if all(ok) else _without(t, ok)


def answer_stands_here(root: Path, ticket, question) -> bool:
    """May this answer count for the same question asked again (tickets.standing_answer)? Sync never enabled:
    yes, as before. Otherwise only when it was given on this computer and everything it rests on (the reasons,
    facts and steps the person saw, and when they answered) is as it was then. Never raises (an error is no
    proof)."""
    root = _need_root(root)
    try:
        if not _noted_here(root, ticket, question):
            return False
        if not sync_enabled(root):
            return True
        if not isinstance(ticket, dict) or not isinstance(question, dict):
            return False
        d = _stands_digest(question)
        return d is not None and d in (_own(root, ticket.get("id")) or {}).get("answers", ())
    except Exception:  # noqa: BLE001 - fail closed
        return False


def wait_here(root: Path, ticket, wait) -> bool:
    """May this wait start a helper by itself on this computer (ORCH-5175)? Sync never enabled: yes, as
    before. Otherwise only a wait core set on this computer (`orch wait`, a new ticket's start-after, a
    patch) and the ticket still holds: one that arrived or changed through sync starts nothing here until a
    person sets it here again or starts the ticket. Never raises (an error is no proof)."""
    root = _need_root(root)
    try:
        if not sync_enabled(root):
            return True
        if not isinstance(ticket, dict) or not isinstance(wait, dict):
            return False
        return _recorded(root, ticket.get("id"), "waits", wait)
    except Exception:  # noqa: BLE001 - fail closed
        return False


def asked_here(root: Path, ticket, question) -> bool:
    """Was this question asked on this computer (ORCH-5298)? Sync never enabled: yes, as before. Otherwise
    only a question core's ask point made here, as it was asked (id, words, options, kind, action) and not
    answered or taken back here since: one that arrived, was rewritten or was opened again through sync is
    nobody's here, so nothing may start a helper for it by itself.
    Never raises (an error is no proof)."""
    return _made_here(root, ticket, "asked", question)


def shown_here(root: Path, ticket, question) -> bool:
    """May orch answer this question for the owner by itself (ORCH-5310)? As `asked_here`, and everything the
    person is shown, the recommended option too (tickets.question_digest), is still as it was asked here: sync
    may not change which answer is given. Never raises (an error is no proof)."""
    root = _need_root(root)
    try:
        if not sync_enabled(root):
            return True
        if not asked_here(root, ticket, question):
            return False
        d = _shown_digest(question)
        return d is not None and d in (_own(root, ticket.get("id")) or {}).get("asked", ())
    except Exception:  # noqa: BLE001 - fail closed
        return False


def status_here(root: Path, ticket) -> bool:
    """Did this computer put the ticket in the status it has (ORCH-5298)? Sync never enabled: yes, as before.
    Otherwise only when it was made here, a person or an agent set that status here (`orch ticket status`, a
    patch), or core moved it there from a status that was this computer's. A ticket that arrived through
    sync, or whose status sync changed, is not: orch starts no helper on it by itself until a person sets its
    status here or starts it. Never raises (an error is no proof)."""
    return _made_here(root, ticket, "status", ticket)


def review_off_here(root: Path | None, ticket) -> bool:
    """Was "I review the result" turned off on this computer (ORCH-5835)? Sync never enabled: the switch as it
    is. Otherwise only when it was turned off here (or the ticket was made here with it off) and not on again
    here since: a switch another computer turned off lets no Auto Reviewer in here. Never raises (an error is
    no proof)."""
    root = _need_root(root)
    try:
        if not sync_enabled(root):
            return isinstance(ticket, dict) and ticket.get("human_review") is False
    except Exception:  # noqa: BLE001 - fail closed
        return False
    return _made_here(root, ticket, "review_off", ticket)


def _made_here(root: Path, ticket, kind: str, obj) -> bool:
    root = _need_root(root)
    try:
        if not sync_enabled(root):
            return True
        if not isinstance(ticket, dict) or not isinstance(obj, dict):
            return False
        return _recorded(root, ticket.get("id"), kind, obj)
    except Exception:  # noqa: BLE001 - fail closed
        return False


def _need_root(root) -> Path:
    if root is None:
        raise TypeError("orch.history needs the workspace root (look it up; never None)")
    return Path(root)


def shown_ticket(root: Path, ticket, _proof: _Proof | None = None):
    """The ticket to SHOW or give to an agent: every person field this core cannot prove here is SYNC_BY (a
    history text gets "(synced, not verified here) " in front), and with the sandbox on an answer orch did not
    record is UNRECORDED_BY. A copy; the input is never changed. Nothing to say: the very same object.
    Idempotent."""
    root = _need_root(root)
    if not isinstance(ticket, dict):
        return ticket
    out = ticket
    if sync_enabled(root):
        try:
            out = _shown(_proof or _Proof(root), ticket)
        except Exception:  # noqa: BLE001 - never show a person we could not check: every one demoted
            out = _all_demoted(ticket)
    return _unrecorded(root, out, ticket)


_ANSWERED = re.compile(r"\s*Answered\s+([^\s:]+)\s*:", re.I)


def _claims(root: Path, by) -> bool:
    """Reads as a person: also a bare name, no name at all (a page then says "You"), and an agent orch does
    not know (a page shows "agent:Anna" as Anna)."""
    if by in (UNRECORDED_BY, "agent:unknown") or is_reserved_label(by):
        return False
    if needs_proof(by):
        return True
    from orch import adapters

    label = by[6:]
    if label in adapters.builtin_names():
        return False
    try:
        adapters.load(label, root)
    except Exception:  # noqa: BLE001 - not an agent of this workspace
        return True
    return False


def _unrecorded(root: Path, shown: dict, raw: dict) -> dict:
    """While the sandbox is on a helper may have written an answer into a ticket's file (ORCH-6769): one orch
    did not record is nobody's, and neither is the history line that says a person gave it."""
    from orch import startnote

    qs, was, hist = shown.get("questions"), raw.get("questions"), shown.get("history")
    qs = qs if isinstance(qs, list) else []
    was = was if isinstance(was, list) and len(was) == len(qs) else qs
    hist = hist if isinstance(hist, list) else []

    def persons(q) -> bool:
        return (
            isinstance(q, dict)
            and q.get("answer") is not None
            and (q.get("person") is True or _claims(root, q.get("answered_by")))
        )

    def answer_line(h) -> str | None:
        found = _ANSWERED.match(str(h.get("text", ""))) if isinstance(h, dict) else None
        return found[1] if found and _claims(root, h.get("by")) else None

    if not (any(map(persons, qs)) or any(map(answer_line, hist))) or not startnote.shown_counts(root):
        return shown
    notes = startnote.notes_of(root, raw.get("id"))
    new, bad, good = [], 0, {}
    for q, old in zip(qs, was, strict=True):
        try:
            fine = not persons(q) or startnote.recorded(notes, old)
        except Exception:  # noqa: BLE001 - nobody can tell: no person's
            fine = False
        if not fine:
            bad += 1
            q = {k: v for k, v in q.items() if k not in ("person", "via", "device")}
            q["answered_by"] = UNRECORDED_BY
        elif isinstance(old, dict) and old.get("answer") is not None:
            good[str(old.get("id"))] = old
        new.append(q)
    lines = [
        {
            **{k: v for k, v in h.items() if k not in ("by_name", "person", "via", "device")},
            "by": UNRECORDED_BY,
        }
        if (qid := answer_line(h)) is not None and not startnote.line_recorded(notes, qid, h, good.get(qid))
        else h
        for h in hist
    ]
    if not bad and all(a is b for a, b in zip(lines, hist, strict=True)):
        return shown
    out = {**shown}
    if qs:
        out["questions"] = new
    if hist:
        out["history"] = lines
    return out


def _all_demoted(t: dict) -> dict:
    out = dict(t)
    if isinstance(t.get("history"), list):
        out["history"] = [
            _demoted_line(h) if isinstance(h, dict) and needs_proof(h.get("by")) else h for h in t["history"]
        ]
    if isinstance(t.get("checklist"), list):
        out["checklist"] = [
            {
                **c,
                **{f: SYNC_BY for f in ("by", "wont_by") if f in c and needs_proof(c.get(f))},
                "evidence": [
                    {**e, "by": SYNC_BY} if isinstance(e, dict) else e for e in c.get("evidence") or []
                ],
            }
            if isinstance(c, dict)
            else c
            for c in t["checklist"]
        ]
    for field, key in (("questions", "answered_by"), ("refs", "by")):
        if isinstance(t.get(field), list):
            out[field] = [
                {**x, key: SYNC_BY}
                if isinstance(x, dict) and x.get(key) is not None and needs_proof(x[key])
                else x
                for x in t[field]
            ]
    if "description_by" in t:
        out["description_by"] = SYNC_BY if needs_proof(t.get("description_by")) else t["description_by"]
    if isinstance(t.get("plan"), dict) and "by" in t["plan"] and needs_proof(t["plan"].get("by")):
        out["plan"] = {**t["plan"], "by": SYNC_BY}
    return out


def lines(root: Path, ticket) -> list:
    """The ticket's history as shown (shown_ticket). [] for anything that is not a ticket with a history."""
    shown = shown_ticket(root, ticket)
    hist = shown.get("history") if isinstance(shown, dict) else None
    return hist if isinstance(hist, list) else []


def made_here(root: Path, tid, lines) -> list[bool]:
    """For each history line: did this core write exactly that line on this computer? The page offers to run a
    command only from such a line (ORCH-4701). The own-lines store answers it; sync never enabled: every line
    in the file was written here. What cannot be read counts as not from here (fail closed)."""
    lines = lines if isinstance(lines, list) else []
    try:
        root = _need_root(root)
        if not sync_enabled(root):
            return [isinstance(h, dict) for h in lines]
        own = (_own(root, tid) or {}).get("lines", ())
        return [isinstance(h, dict) and (d := _digest("lines", h)) is not None and d in own for h in lines]
    except Exception:  # noqa: BLE001 - never vouch for a line that could not be checked
        return [False] * len(lines)


def mark_made_here(root: Path, t: dict) -> list:
    """`made_here: true` on each agent chat line of this (shown) ticket that this core wrote here and that did
    not come in through the relay or the phone; a mark the file brought is taken off first."""
    rows = t.get("history") if isinstance(t.get("history"), list) else []
    rows = [{k: v for k, v in h.items() if k != "made_here"} if isinstance(h, dict) else h for h in rows]
    t["history"] = [
        {**h, "made_here": True}
        if ok
        and h.get("chat_message") is True
        and is_agent_history_author(h.get("by"))
        and str(h.get("by")).casefold() != SYNC_BY
        and h.get("via") not in ("relay", "phone")
        else h
        for h, ok in zip(rows, made_here(root, t.get("id"), rows), strict=True)
    ]
    return t["history"]


def last_chat_id(ticket) -> str | None:
    """The id of the stored ticket's newest chat line (a message id, never an author), or None."""
    hist = ticket.get("history") if isinstance(ticket, dict) else None
    for e in reversed(hist if isinstance(hist, list) else []):
        if isinstance(e, dict) and e.get("chat_message") is True:
            return e.get("id") if isinstance(e.get("id"), str) else None
    return None


def length(ticket) -> int:
    """How many history lines the stored ticket has (a position, never an author)."""
    hist = ticket.get("history") if isinstance(ticket, dict) else None
    return len(hist) if isinstance(hist, list) else 0


def _is_ticket(data) -> bool:
    return (
        isinstance(data, dict) and isinstance(data.get("id"), str) and isinstance(data.get("history"), list)
    )


def shown_json(root: Path, data, _proof: _Proof | None = None, _depth: int = 0):
    """JSON an agent or a person reads (`orch ticket show --json`, `list --json`, ...): every ticket in `data`
    (a ticket, or one inside a list or a dict) through shown_ticket. Other data is returned as it is."""
    from orch import startnote

    root = _need_root(root)
    if _depth > 64 or not (sync_enabled(root) or startnote.shown_counts(root)):
        return data
    proof = _proof or _Proof(root)
    if _is_ticket(data):
        return shown_ticket(root, data, proof)
    if isinstance(data, list):
        return [shown_json(root, x, proof, _depth + 1) for x in data]
    if isinstance(data, dict):
        return {k: shown_json(root, v, proof, _depth + 1) for k, v in data.items()}
    return data


def shown_item(root: Path, ticket, field: str, item):
    """One step, question or ref of `ticket` (field "checklist", "questions" or "refs") as shown_ticket shows
    it: for a command that outputs the bare item (`orch check ... --json`, `orch answer --json`, `orch ref add
    --json`), which shown_json cannot tell from other data. The item need not be in the ticket any more (a
    removed ref): it is proven against the ticket's id and history all the same."""
    root = _need_root(root)
    if not isinstance(ticket, dict) or not isinstance(item, dict) or not sync_enabled(root):
        return item
    shown = shown_ticket(root, {**ticket, field: [item]})
    got = shown.get(field) if isinstance(shown, dict) else None
    return got[0] if isinstance(got, list) and got else item


def evidence_author(ticket: dict, check: dict, ev: dict) -> str:
    """ "person" or "agent" for one piece of evidence of a SHOWN ticket: its own `by`, else the author of the
    step's "Check <id> done" line."""
    by = ev.get("by") if isinstance(ev, dict) else None
    if not by:
        hist = ticket.get("history") if isinstance(ticket.get("history"), list) else []
        line = next(
            (
                h
                for h in reversed(hist)
                if isinstance(h, dict) and h.get("text") == f"Check {check.get('id')} done"
            ),
            None,
        )
        by = line.get("by") if line else ""
    return "person" if is_person_line(by) else "agent"


def here() -> Path:
    """The workspace of this command when a caller holds no root: ORCH_ROOT, else the nearest folder with
    .orch above the current folder, else the current folder (sync_enabled then answers for that folder)."""
    with contextlib.suppress(OSError, ValueError, RuntimeError):
        env = os.environ.get("ORCH_ROOT")
        start = Path(env).resolve() if env else Path.cwd().resolve()
        return next((p for p in (start, *start.parents) if (p / ".orch").is_dir()), start)
    return Path.cwd()


def args_root(args) -> Path:
    """The root a CLI command runs in (cli.run sets args.orch_root), looked up when a caller set none."""
    root = getattr(args, "orch_root", None)
    return Path(root) if root is not None else here()
