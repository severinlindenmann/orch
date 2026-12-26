"""Tickets: one JSON file per ticket in .orch/tickets/<id>.json.

Unknown fields are kept: a ticket is loaded as a plain dict, changed, saved whole.
"""

from __future__ import annotations

import contextlib
import contextvars
import getpass
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from orch import (
    config,
    diag,
    history,
    net,
    ownerpick,
    people,
    personid,
    procs,
    syncgate,
    term,
)
from orch.errors import LockBusy, Refused, SecretInTicket
from orch.session_ids import SESSION_ID_RE as SESSION_ID_RE
from orch.session_ids import valid_session_id
from orch.text import clean_untrusted

STATUSES = ("open", "active", "waiting", "ready", "review", "done", "dropped")
STATUS_WORDS = {
    "open": "Backlog",
    "ready": "To do",
    "active": "Working",
    "waiting": "Waiting",
    "review": "Review",
    "done": "Done",
    "dropped": "Won't do",
}


def changes_asked(t: dict) -> bool:
    """True while a person's Send back is still open: the ticket is back on the list (Ready) and a task
    made from their words (origin change_request) is neither done nor set aside. Derived, never stored:
    Undo and finishing the task clear it by themselves. A ticket index row carries the answer itself."""
    if "checklist" not in t and "changes_asked" in t:
        return bool(t["changes_asked"])
    return t.get("status") == "ready" and any(
        c.get("origin") == "change_request" and not c.get("done") and not c.get("wont_do")
        for c in t.get("checklist") or []
    )


def status_word(t: dict) -> str:
    """The word for a ticket's status; a dropped ticket another ticket replaces says Superseded; a ticket
    a person sent back and that is not yet worked says Changes asked."""
    if t.get("status") == "dropped" and t.get("superseded_by"):
        return "Superseded"
    if changes_asked(t):
        return "Changes asked"
    return STATUS_WORDS.get(t.get("status"), str(t.get("status")))


STATUS_NAMES = {**{w.lower(): k for k, w in STATUS_WORDS.items()}, "won't do": "dropped"}


def status_name(value: str) -> str:
    """The internal status for a typed word: the shown name (Working, Backlog) or the internal one."""
    v = str(value).strip().lower()
    return v if v in STATUSES else STATUS_NAMES.get(v, v)


OPEN_STATUSES = tuple(s for s in STATUS_WORDS if s not in ("done", "dropped"))
REVIEW_MESSAGE = "Moved to Review, not Done. A person marks a ticket Done."
CLOSED_ITSELF_MESSAGE = (  # ORCH-1741: merged with nothing open, or a security review with an ok
    "Done: accepted for the person at once, nothing is left for them to check. They can send it back."
)
TAIL_MAX = 2048
# C0 except tab/newline, DEL, C1 and bidi overrides: never in a recorded command or output
UNSAFE_TEXT = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
RAN_AT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
RUNS_PER_REF = 5
RUNS_PER_CHECK = 45  # notes are not capped: only people write them, orch writes the runs
SIG = re.compile(r"[0-9a-f]{16,128}")
EVIDENCE_TYPES = ("pr", "commit", "file", "url", "command", "note")
WAIT_KINDS = ("time", "ticket", "pr", "question", "external")
# ORCH-815: `orch wait <id> --on pr:<url>`: the helper watcher wakes it once the PR is merged or closed
PR_WAIT_URL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]+")
PR_FINAL = ("merged", "closed")
PATCH_FIELDS = (
    "title",
    "status",
    "waiting_on",
    "superseded_by",
    "owner",
    "due",
    "note",
    "done_when",
    "summary",
)
VIA_RE = re.compile(r"^[a-z][a-z0-9-]{1,15}$")
KIND_RE = re.compile(r"^(plain|[a-z][a-z0-9-]{1,31}:[a-z][a-z0-9-]{1,31})$")
DOING_STALE_SECONDS = 2 * 3600
MAX_PROOF_BYTES = 25 * 1024 * 1024
ROLES = ("result", "check", "support")
_WIN_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
    *(f"{d}{c}" for d in ("com", "lpt") for c in "\u00b9\u00b2\u00b3"),  # Windows reads COM¹ as COM1
}
ID_RE = re.compile(r"^t_[a-z0-9]{6,16}$")
# the ticket id of the unattributed record run (secretrun); never a real ticket
RESERVED_OUTSIDE_ID = "t_outside"
_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_day(at: str | None = None) -> str:
    """ORCH-4802: the date on this computer's clock ('2026-12-22') of a stored UTC time (left out: now).
    "Today" for a person ends at midnight here, not at UTC midnight. A text that is no time: its first ten
    characters."""
    try:
        dt = datetime.fromisoformat((at or now()).replace("Z", "+00:00"))
        return (dt.astimezone() if dt.tzinfo else dt).strftime("%Y-%m-%d")
    except (ValueError, OverflowError, OSError):  # OSError: Windows and odd or very old times
        return str(at)[:10]


def parse_time(text: str) -> str:
    """Any ISO 8601 time -> UTC RFC 3339 ending in Z. Without offset = local time (ORCH-619)."""
    t = text.strip()
    if t.endswith(("Z", "z")):
        t = t[:-1] + "+00:00"
    try:
        # a naive time is read as local by astimezone; a year no calendar holds once it is UTC (ORCH-5011)
        # isoformat, not %Y: Linux does not pad a year below 1000
        utc = datetime.fromisoformat(t).astimezone(UTC).replace(tzinfo=None)
        return utc.isoformat(timespec="seconds") + "Z"
    except (ValueError, OverflowError, OSError):
        raise Refused(f"'{text}' is not a time. Use e.g. 2026-11-05T08:00:00+01:00") from None


def agent_tool() -> str | None:
    """The agent tool this process runs under (from the environment), else None."""
    from orch import adapters

    return adapters.detect_env(os.environ)


def helper_tool() -> str | None:
    """For the actor label only: the detected agent tool, else `unknown` inside an orch run (a helper whose
    tool orch does not recognise is still a helper, never the person)."""
    return agent_tool() or ("unknown" if os.environ.get("ORCH_RUN") else None)


def acting_by_helper() -> bool:
    """This process runs under an agent tool or inside an orch run, whatever a --by says."""
    return helper_tool() is not None


def current_actor_login() -> str:
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return unicodedata.normalize("NFC", personid.login_actor(user))


def attended() -> bool:
    """A person at an interactive terminal runs this command (stdin is a terminal). Not an identity check:
    only the default label for a caller that names nobody (R4.3)."""
    return term.is_terminal(sys.stdin)


def require_human(question: str, what: str, by: str | None = None) -> None:
    """Human-only step. Under an agent it needs a yes typed at a terminal; otherwise refused (exit 2)."""
    if acting_actor(by).startswith("human:"):
        return
    if term.is_terminal(sys.stdin):
        sys.stderr.write(f"{question} [y/N] ")
        sys.stderr.flush()
        if sys.stdin.readline().strip().lower() in ("y", "yes"):
            return
        raise Refused(f"Not confirmed. {what} was not done.")
    raise Refused(f"Only a person can do this ({what}). Ask the person to run it themselves.")


def current_actor(explicit: str | None = None) -> str:
    """An explicit label, otherwise the detected helper or the person at an interactive terminal."""
    if explicit:
        who = explicit
    elif tool := helper_tool():
        who = "agent:" + tool
    elif not attended():
        who = "agent:unknown"
    else:
        try:
            user = getpass.getuser()
        except Exception:
            user = "user"
        who = personid.login_actor(user)
    who = unicodedata.normalize("NFC", who)
    if not personid.valid_actor(who):  # the one rule for a by field (ORCH-3473): any letters, never <>
        raise Refused(f"'{who}' is not a valid actor. Use agent:<tool> or human:<name>.")
    if history.is_reserved_label(who):
        raise Refused(f"'{who}' is reserved for orch's sync. Use agent:<tool> or human:<name>.")
    return who


def acting_actor(explicit: str | None = None) -> str:
    """A detected helper keeps its own identity even when a different --by was supplied."""
    tool = helper_tool()
    if tool:
        return "agent:" + str(tool)
    return current_actor(explicit)


def acting_by(args) -> str:
    return acting_actor(getattr(args, "by", None))


def tickets_dir(root: Path) -> Path:
    return root / ".orch" / "tickets"


def ticket_path(root: Path, tid: str) -> Path:
    if not isinstance(tid, str) or not ID_RE.fullmatch(tid) or tid == RESERVED_OUTSIDE_ID:
        raise Refused(f"Ticket {tid} doesn't exist. Run `orch ticket list` to see your tickets.")
    return tickets_dir(root) / f"{tid}.json"


def new_id(root: Path) -> str:
    for _ in range(100):
        tid = "t_" + "".join(secrets.choice(_ALPHABET) for _ in range(6))
        if not ticket_path(root, tid).exists():
            return tid
    raise Refused("Could not find a free ticket id. Try again.")


_KEY_RE = re.compile(r"^([A-Za-z0-9]{2,4})-([1-9][0-9]{0,8})$")
# .orch/ is kept out of git (info/exclude), so git has no copy to restore (ORCH-2111): only advice that works.
BROKEN_FIX = "fix the JSON by hand, or delete the file to drop the ticket"


def broken_file(name: str) -> str:
    """The one sentence for a ticket file that holds no valid JSON (ORCH-2019): list, show, doctor, counts,
    needs and the dashboard (ORCH-5108)."""
    return f"The ticket file .orch/tickets/{name} is broken (not valid JSON): {BROKEN_FIX}."


def broken_files(root: Path) -> list[dict]:
    """[{file, text}] of every ticket file that holds no valid JSON, text = broken_file: what a listing
    leaves out and has to say (ORCH-5108)."""
    from orch import ticketindex

    return [{"file": name, "text": broken_file(name)} for name in ticketindex.broken(root)]


def broken_ticket(root: Path, ref: str) -> dict | None:
    """Why the ticket a page asked for (an id or a key) was not found, when a broken ticket file is the
    reason: {text, sure}, in the words of `orch ticket show` (less its "can't be read": the page's title says
    that). sure is False when no broken file names the key, so it may also be a key that never existed. None
    when no ticket file is broken (ORCH-5108)."""
    from orch import ticketindex

    if _KEY_RE.match(ref):
        found = _broken_with_key(root, ref.upper())
        if found is None:
            return None
        why, name = found
        return {"text": broken_file(name) if name else str(why), "sure": name is not None}
    if f"{ref}.json" in ticketindex.broken(root):
        return {"text": broken_file(f"{ref}.json"), "sure": True}
    return None


def _broken_with_key(root: Path, want: str) -> tuple[Refused, str | None] | None:
    """Why a key was not found when some ticket files are broken: (the refusal, the file that still names the
    key), or (the refusal naming the broken files it may be in, None). Only the broken files are read, and
    only on this miss."""
    from orch import ticketindex

    bad = ticketindex.broken(root)
    if not bad:
        return None
    rx = re.compile(r'"key"\s*:\s*"' + re.escape(want) + '"', re.I)
    for name in bad:
        try:
            text = (tickets_dir(root) / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if rx.search(text):
            return Refused(f"Ticket {want} can't be read. " + broken_file(name)), name
    files = ", ".join(bad[:3]) + (f" and {len(bad) - 3} more" if len(bad) > 3 else "")
    return Refused(
        f"Ticket {want} doesn't exist here, or it is in a broken ticket file ({files}): {BROKEN_FIX}."
    ), None


def resolve(root: Path, ref, *, follow_moved: bool = False, notice=None):
    """The one place a ticket key (DM1-12, any case) becomes the ticket id. Anything else is returned as it
    is (an id, or a word the command refuses later). Old keys require explicit opt-in."""
    if not isinstance(ref, str) or not _KEY_RE.match(ref.strip()):
        return ref
    want = ref.strip().upper()
    from orch import ticketindex

    for r in ticketindex.rows(root):  # the index, not every ticket file (ORCH-521)
        if str(r.get("key") or "").upper() == want:
            return r["id"]
    if follow_moved:
        t = _moved_ticket(root, want, list_all(root))
        if t is not None:
            if notice is not None:
                notice(f"{want} moved to {t.get('key') or t['id']}")
            return t["id"]
    broken = _broken_with_key(root, want)
    if broken is not None:
        raise broken[0]
    raise Refused(f"Ticket {ref} doesn't exist. Run `orch ticket list` to see your tickets.")


def _moved_ticket(root: Path, want: str, local: list[dict]):
    """Find a unique, locally issued old key; never follow chains or cross workspaces."""
    key = _KEY_RE.fullmatch(want)
    code = config.workspace_code(root)
    alias_allowed = (
        key is not None
        and code is not None
        and key.group(1) == code.upper()
        and int(key.group(2)) <= _counter_last(root)
    )
    matches = []
    for t in local if alias_allowed else []:
        old_keys = _get(t, "ext.sync.old_keys")
        if isinstance(old_keys, list) and any(isinstance(k, str) and k.upper() == want for k in old_keys):
            matches.append(t)
    if len(matches) > 1:
        keys = ", ".join(sorted(str(t.get("key") or t["id"]) for t in matches))
        raise Refused(f"{want} is an old key claimed by several tickets: {keys}. Use a current key.")
    return matches[0] if matches else None


def resolve_cli(root: Path, ref, *, json_output: bool = False):
    """Text CLI follows moved keys visibly; JSON callers must use the current key."""
    if not json_output:
        return resolve(root, ref, follow_moved=True, notice=lambda message: print(message, file=sys.stderr))
    try:
        return resolve(root, ref)
    except Refused:
        if isinstance(ref, str) and _KEY_RE.fullmatch(ref.strip()):
            want = ref.strip().upper()
            t = _moved_ticket(root, want, list_all(root))
            if t is not None:
                current = t.get("key") or t["id"]
                raise Refused(f"{want} moved to {current}; use {current}") from None
        raise


def _counter_path(root: Path) -> Path:
    return root / ".orch" / "ticket-counter.json"


def _counter_last(root: Path) -> int:
    try:
        return int(json.loads(_counter_path(root).read_text(encoding="utf-8")).get("last", 0))
    except (OSError, ValueError, AttributeError, TypeError):
        return 0


_KEY_IN_TEXT_RE = re.compile(r'"key"\s*:\s*"[A-Za-z0-9]{2,4}-([1-9][0-9]{0,8})"')


def _highest_in_unlisted(root: Path) -> int:
    """The highest key number named in the ticket files the index has no row for (broken JSON, an odd
    shape): with a lost counter their numbers must not be handed out again. Only those files are read."""
    from orch import ticketindex

    best = 0
    for name in ticketindex.without_row(root):
        try:
            text = (tickets_dir(root) / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in _KEY_IN_TEXT_RE.finditer(text):
            best = max(best, int(m.group(1)))
    return best


def next_key(root: Path) -> str:
    """<code>-<n> for a new ticket. n is 1 + the highest number handed out (counter file or any ticket's key),
    written to the counter under one workspace lock, so no two tickets share a number and none is reused."""
    code = config.workspace_code(root) or config.set_code(root, config.suggest_code(root.resolve().name))
    with locked(root, "key"):
        p = _counter_path(root)
        last = _counter_last(root)
        from orch import ticketindex

        with ticketindex.reuse():  # one look at the ticket files for both reads (ORCH-5826)
            for t in ticketindex.rows(root):  # the keys from the index, not every ticket file (ORCH-521)
                m = _KEY_RE.match(str(t.get("key") or ""))
                if m:
                    last = max(last, int(m.group(2)))
            last = max(last, _highest_in_unlisted(root))  # a broken file still holds its number (ORCH-3978)
        n = last + 1
        tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_text(json.dumps({"last": n}) + "\n", encoding="utf-8")
            syncgate.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)
    return f"{code}-{n}"


def load_raw(root: Path, tid: str) -> dict:
    """The ticket file as it is: for the writers, which must see and keep what a peer or an agent wrote."""
    p = ticket_path(root, tid)
    if not p.exists():
        raise Refused(f"Ticket {tid} doesn't exist. Run `orch ticket list` to see your tickets.")
    return _read_ticket(p, tid)


def load(root: Path, tid: str) -> dict:
    """The ticket as it is on disk. Old fields this version no longer uses (verdicts, wont_mac, ...) stay in
    the file and are kept on every save, never dropped."""
    return load_raw(root, tid)


_SCHEMA_RE = re.compile(r"orch\.ticket/(\d+)$")


def newer_format(data: dict) -> str | None:
    m = _SCHEMA_RE.match(str(data.get("schema", "")))
    return m.group(0) if m and int(m.group(1)) > 1 else None


def _check_format(data: dict, tid: str) -> None:
    """A ticket file written by a newer orch (schema orch.ticket/<N>, N above ours) is refused with one
    plain sentence, so an older orch never edits and saves it (there is no migration code, R8.2)."""
    fmt = newer_format(data)
    if fmt:
        raise Refused(
            f"Ticket {tid} was written by a newer orch (format {fmt}). Update orch with `orch update`;"
            " the file is left as it is."
        )


_LISTS = ("checklist", "refs", "questions", "history")


def shape_problem(data: dict) -> str | None:
    """What makes a ticket file a shape this orch can't work on (a title or status that is not text, a core
    list of another type, a step, question or history line that is no object), or None. A missing title,
    status or list reads as a default (fill_missing); unknown fields and add-on data under `ext` are never a
    problem (R8.2)."""
    for key in ("title", "status"):
        if key in data and not isinstance(data[key], str):
            return f"`{key}` is not text"
    for key in _LISTS:
        if key in data and not isinstance(data[key], list):
            return f"`{key}` is not a list"
    if "ext" in data and not isinstance(data["ext"], dict):
        return "`ext` is not an object"
    for key in ("checklist", "questions", "history"):
        if not all(isinstance(x, dict) for x in data.get(key, ())):
            return f"`{key}` holds an entry that is not an object"
    return None


def fill_missing(data: dict) -> dict:
    """A title, status or core list an older or hand-written file left out reads as empty text, open or an
    empty list; a save then writes it (additive)."""
    data.setdefault("title", "")
    data.setdefault("status", "open")
    for key in _LISTS:
        data.setdefault(key, [])
    # a hand-written step or question may leave out what orch fills in later (ORCH-3721): no evidence yet,
    # not answered yet
    for item in data["checklist"] if isinstance(data["checklist"], list) else ():
        if isinstance(item, dict):
            item.setdefault("evidence", [])
            item.setdefault("text", "")
            item.setdefault("done", False)
    for q in data["questions"] if isinstance(data["questions"], list) else ():
        if isinstance(q, dict):
            q.setdefault("answer", None)
            q.setdefault("text", "")
            q.setdefault("options", [])
            q.setdefault("recommended", None)
    # ... and its id (ORCH-3855): show, answer and check looked items up by id and stopped with KeyError 'id'.
    # The next free number, in file order, so every read gives the same id until a save writes it.
    for key, prefix in (("checklist", "c"), ("questions", "q")):
        items = [x for x in data[key] if isinstance(x, dict)] if isinstance(data[key], list) else []
        for item in items:
            if not isinstance(item.get("id"), str) or not item["id"].strip():
                item["id"] = _next_id(items, prefix)
    return data


def read_text(p: Path) -> str:
    """A ticket file's text. A byte order mark (Notepad on Windows writes one) is dropped."""
    return p.read_text(encoding="utf-8-sig")


def _check_shape(data: dict, tid: str) -> None:
    why = shape_problem(data)
    if why:
        raise Refused(
            f"Ticket {tid} has a format this orch can't read ({why}): fix that field in"
            f" .orch/tickets/{tid}.json or restore the file from git; the file is left as it is."
        )


def _read_ticket(p: Path, tid: str) -> dict:
    """Read one ticket file. Invalid JSON is retried (3x, 100 ms) only while a sync gate is live (a sync step
    may be swapping the file in), then reported as "being updated"; with no sync running it is reported as a
    broken file the person fixes (ORCH-2019). Read-only: a reader never rewrites, quarantines or deletes a
    file."""
    for attempt in range(4):
        try:
            data = json.loads(read_text(p))
            if not isinstance(data, dict) or data.get("id") != tid:
                raise Refused(
                    f"Ticket {tid} is damaged: its id does not match its filename. "
                    f"Put {tid} back as its id, then try again."
                )
            _check_format(data, tid)
            _check_shape(data, tid)
            return fill_missing(data)
        except (ValueError, PermissionError) as e:  # Windows: a sharing violation while a file is swapped in
            live = syncgate.live_holder(_root_of(p)) is not None
            # on Windows a read that overlaps another writer's os.replace fails for a moment: tried again
            # like a sync step's swap (ORCH-3725)
            swap = _WINDOWS and isinstance(e, PermissionError)
            if attempt == 3 or not (live or swap):
                if isinstance(e, PermissionError):
                    raise Refused(
                        f"Ticket {tid} can't be read: another program has its file open (a sync app like"
                        " OneDrive, an editor). Wait a moment and try again."
                    ) from None
                if live:
                    raise Refused(f"Ticket {tid} is being updated. Try again in a moment.") from None
                raise Refused(f"Ticket {tid} can't be read. " + broken_file(p.name)) from None
        time.sleep(0.1)
    raise AssertionError("unreachable")


_WINDOWS = os.name == "nt"


def _root_of(p: Path) -> Path:
    return p.parent.parent.parent  # <root>/.orch/tickets/<file>


# A writer names itself (pid + start time) right after it makes its lock, so a nameless lock this old was
# left by a writer killed in between. A named lock is stale only when its holder is verifiably gone.
NAMELESS_STALE = 3.0


def break_stale(lock: Path, _depth: int = 0, after: float | None = None) -> bool:
    """Remove a lock whose writer is gone; True when this call removed it. Only one waiter at a time may do
    that: it holds a marker next to the lock (`<lock>.take`, exclusive) and judges the lock again while it
    holds it. A writer removes only its own lock, so the lock judged is the lock removed, and the lock's name
    is never free in between: a waiter that judged a dead writer's lock a moment too early finds the next
    writer's fresh lock under the marker and leaves it alone (ORCH-2369; the lock was renamed away and put
    back before, and a third writer could make its own in that gap). A waiter killed while it holds the marker
    leaves it behind; the marker is a lock like any other and is removed by the same rule.
    after: a lock with an age limit (the relay inbox, the phone view state, ORCH-2411): it is also free once
    it is older than `after` seconds, whoever is named in it (a holder that hangs never blocks for good)."""
    marker = lock.with_name(f"{lock.name}.take")
    for _ in range(2):
        try:
            fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except (FileExistsError, PermissionError):  # Windows: a marker being deleted refuses like this
            if _depth >= 2 or not break_stale(marker, _depth + 1):
                return False  # another waiter is at it right now
        except OSError:
            return False
    else:
        return False
    try:
        try:
            os.write(fd, procs.own_token().encode())
        finally:
            os.close(fd)
        holder = lock.read_text(encoding="utf-8", errors="replace").strip()
        age = time.time() - lock.stat().st_mtime
        if after is not None:
            stale = age > after or (bool(holder) and procs.owner_dead(holder))
        elif holder:
            stale = procs.owner_dead(holder)  # a live or unverifiable holder keeps it
        else:
            stale = age > NAMELESS_STALE
        if stale:
            procs.unlink(lock)
        return stale
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            procs.unlink(marker)


def left_behind(lock: Path, after: float, looked: dict[str, float]) -> bool:
    """A cheap first look at a lock with an age limit, before break_stale judges it again under the marker:
    older than `after`, or its named holder is verifiably gone (asked at most every 0.5 s per holder: a wait
    loop turns every 20 ms). A lock that cannot be read right now is not left behind."""
    try:
        age = time.time() - lock.stat().st_mtime
        holder = lock.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False
    if age > after:
        return True
    if not holder or time.monotonic() - looked.get(holder, -1.0) < 0.5:
        return False
    looked[holder] = time.monotonic()
    return procs.owner_dead(holder)


@contextlib.contextmanager
def sync_apply(root: Path, tid: str):
    """Lock a ticket (or ``key`` for the counter) for an in-process sync write.

    Call on the thread holding syncgate.hold; other writers retain the normal
    gate-before-ticket ordering. The caller checks and replaces the file while
    this context is held, without importing core lock internals. Before each
    write batch the holder checks that the gate still carries its identity;
    a thread holding no gate for `root` is refused (fail closed).
    """
    if tid != "key":
        ticket_path(root, tid)
    with locked(root, tid):
        syncgate.ensure_held(root)
        yield


def busy_text(root: Path, tid: str, wait: float) -> str:
    """A lock was held for the whole wait: the ticket by its key, and the way out of a lock nobody holds
    (`orch doctor` names an old one, cli_leave.ticket_file_checks; ORCH-5111)."""
    name = tid
    with contextlib.suppress(OSError, ValueError, AttributeError):
        name = json.loads((tickets_dir(root) / f"{tid}.json").read_text(encoding="utf-8")).get("key") or tid
    return f"Ticket {name} is busy (retried for {wait:g} s). Try again; if it stays busy, run: orch doctor"


@contextlib.contextmanager
def locked(root: Path, tid: str, wait: float = 5.0):
    """One writer at a time per ticket: an exclusive lock file next to it that names its holder. A writer
    killed mid-write leaves it behind; the next writer takes it over at once (holder gone) and removes the
    dead writer's temp file, so a killed write never blocks the ticket or leaves half a file.
    Lock order is gate -> ticket lock: a synced ticket (or the counter) waits for the sync gate BEFORE taking
    the lock and checks again after taking it, so the sync step (which holds the gate and takes this same lock
    for every file it writes) never has a writer inside a file it replaces. Never waits for the gate while
    holding the lock."""
    gated = bool(ID_RE.fullmatch(tid)) or tid == "key"  # chat / relay state is never synced
    what = f"ticket {tid}" if tid != "key" else "the ticket counter"
    lock = tickets_dir(root) / f".lock-{tid}"
    lock.parent.mkdir(parents=True, exist_ok=True)
    if gated:
        syncgate.wait_clear(root, what)
    end = time.monotonic() + wait
    token = procs.own_token().encode()  # made before the lock exists, so the lock is nameless for no time
    looked: dict[str, float] = {}  # holder -> when it was last found alive (asked again every 0.5 s)
    broke = False
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, token)
            except OSError:
                os.close(fd)
                procs.unlink(lock)
                raise
            os.close(fd)
            break
        except (
            FileExistsError,
            PermissionError,
        ) as e:  # Windows: a lock being deleted refuses with PermissionError
            if isinstance(e, PermissionError) and not os.access(lock.parent, os.W_OK):
                # a read-only folder is no busy ticket: waiting 5 s would not help (ORCH-3725)
                raise Refused(
                    f"orch can't write in {lock.parent} (the folder is read-only). Make it writable, then "
                    "try again."
                ) from None
            if time.monotonic() > end:
                raise LockBusy(busy_text(root, tid, wait)) from None
            try:
                age = time.time() - lock.stat().st_mtime
                holder = lock.read_text(encoding="utf-8").strip()
            except OSError:
                time.sleep(0.02)
                continue
            if not holder:
                stale = age > NAMELESS_STALE
            elif time.monotonic() - looked.get(holder, -1.0) < 0.5:
                stale = False
            else:
                stale = procs.owner_dead(holder)  # a writer killed mid-write: its ticket is free at once
                looked[holder] = time.monotonic()
            if stale and break_stale(lock):
                broke = True
                continue
            if time.monotonic() > end:
                raise LockBusy(busy_text(root, tid, wait)) from None
            time.sleep(0.02)
    try:
        if broke and gated:
            # we hold the lock now: a temp file of this ticket is the dead writer's, never a live one's
            for tmp in tickets_dir(root).glob(f".tmp-{tid}-*.json"):
                with contextlib.suppress(OSError):
                    procs.unlink(tmp)
        if gated and syncgate.live_holder(root) is not None:  # a gate appeared while we took the lock
            raise syncgate.busy(what)
        yield
    finally:
        with contextlib.suppress(OSError):
            if holds_lock(lock, token):
                procs.unlink(lock)


def holds_lock(lock: Path, token: bytes) -> bool:
    """Is this lock still the caller's own? A writer never removes another writer's lock. A lock that can't
    be read right now counts as its own (it made it, and nobody else removes a live writer's lock)."""
    try:
        return lock.read_bytes() == token
    except FileNotFoundError:
        return False
    except OSError:
        return True


def revision(ticket: dict) -> int:
    r = ticket.get("revision", 0)
    return r if isinstance(r, int) and not isinstance(r, bool) and r >= 0 else 0


class Conflict(Refused):
    """An edit of something a person saw that changed meanwhile: exit 2 plus revision, changed_by, current."""

    def __init__(self, message: str, extra: dict):
        super().__init__(message)
        self.extra = extra


def _conflict(root: Path, ticket: dict, what: str, current) -> Conflict:
    h = (history.lines(root, ticket) or [{}])[-1]  # the shown line: an unproven synced author is not named
    by = h.get("by", "unknown")
    when = f" at {h['at'][11:16]}" if h.get("at") else ""
    return Conflict(
        f"{what} was changed by {by}{when}.",
        {"revision": revision(ticket), "changed_by": by, "current": current},
    )


def _get(ticket: dict, path: str):
    """'checklist.c2.text' / 'title' / 'due': the value at a path (list items found by their id)."""
    cur = ticket
    for part in path.split("."):
        if isinstance(cur, list):
            cur = next((x for x in cur if isinstance(x, dict) and x.get("id") == part), None)
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


# R5.1: a shared file's key lives only in its link's fragment (`#k=<key>`, contracts/crypto.md). A ticket
# keeps the link without the key (`#k=…`, as in contracts/review/ticket.example.json): tickets go to git,
# other workspaces and the phone, the key never does. The same holds for an app's view link
# (`?token=apv_…`): the ticket keeps the address, never the token. A link copied out of a mail or a chat can
# arrive percent-encoded (`%23k%3D<key>`, also encoded twice), and a key can be pasted with no link around it:
# both are dropped too (ORCH-2208).
_LINK_KEY_RE = re.compile(r"(?:#|%(?:25)*23)k(?:=|%(?:25)*3[Dd])[A-Za-z0-9_-]{16,}")
VIEW_TOKEN_RE = re.compile(r"apv_[A-Za-z0-9_-]{16,}")
LINK_KEY_KEPT = "#k=\u2026"
LINK_SECRET_KEPT = "\u2026"


def own_link_secrets(root: Path) -> list[str]:
    """The keys and view tokens of the links THIS workspace shared (publish.share_file / deploy keep them in
    `.orch/secrets`), longest first. A ticket never holds one, with or without a link around it. Nothing is
    read in a workspace that never shared anything."""
    out: set[str] = set()
    for path in (
        net.secrets_dir(root) / "files" / "keys.json",
        net.secrets_dir(root) / "apps" / "view-tokens.json",
    ):
        saved = net.read_json(path, {}) if path.is_file() else {}
        if isinstance(saved, dict):
            out.update(v for v in saved.values() if isinstance(v, str) and len(v) >= 16)
    return sorted(out, key=lambda v: (-len(v), v))


def _drop_in_text(text: str, own: tuple | list = ()) -> str:
    if "k" in text and ("#k=" in text or "%" in text):
        text = _LINK_KEY_RE.sub(LINK_KEY_KEPT, text)
    if "apv_" in text:
        text = VIEW_TOKEN_RE.sub(LINK_SECRET_KEPT, text)
    for value in own:
        if value in text:
            text = text.replace(value, LINK_SECRET_KEPT)
    return text


def drop_link_keys(obj, own: tuple | list = ()):
    """`obj` with the key of every shared link (`#k=<key>`, also percent-encoded) replaced by `#k=…` and every
    app view token (`apv_…`) and every value in `own` (this workspace's own link keys and tokens) replaced by
    `…`, changed in place."""
    if isinstance(obj, str):
        return _drop_in_text(obj, own)
    if isinstance(obj, dict):
        for k, v in obj.items():
            obj[k] = drop_link_keys(v, own)
    elif isinstance(obj, list):
        obj[:] = [drop_link_keys(v, own) for v in obj]
    return obj


def write(root: Path, ticket: dict) -> None:
    """Lock-free atomic write (tmp + fsync + os.replace). Callers hold the lock. The temp file names the
    ticket, so the next writer cleans up after a writer that was killed before the replace."""
    drop_link_keys(ticket, own_link_secrets(root))
    settle_waits(ticket)
    p = ticket_path(root, ticket["id"])
    people.stamp_lines(root, history.created_lines(ticket))  # new lines name the person and device (list on)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".tmp-{ticket['id']}-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(ticket, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())  # a crash right after the replace never leaves an empty ticket file
        history.take_over(root, ticket["id"])  # ORCH-5391: what an older orch's record proves, once
        try:
            procs.replace(tmp, p)
            # the lines/evidence/refs core made for it (only once sync is on): recorded only after the file
            # is in place, so a refused replace leaves no record of a write that never happened (ORCH-3978)
            history.register_written(root, ticket)
        except PermissionError:
            how = "is read-only" if p.exists() and not os.access(p, os.W_OK) else "is open in another program"
            raise Refused(
                f"Ticket {ticket['id']} can't be saved: its file {how} (a sync app like OneDrive can do"
                " this). Make the file writable or close that program, then try again."
            ) from None
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


NO_WRITE = object()  # an op returns this when it changed nothing


def _wont_view(ticket: dict) -> dict:
    """The Won't do state (id, flag, reason, who, when, text): what only a person may change."""
    return {
        c.get("id"): (
            c.get("wont_do"),
            c.get("reason"),
            c.get("by") if c.get("wont_do") else None,
            c.get("at") if c.get("wont_do") else None,
            c.get("text") if c.get("wont_do") else None,
        )
        for c in ticket.get("checklist") or []
        if isinstance(c, dict) and (c.get("wont_do") or c.get("reason"))
    }


def is_person(by: str) -> bool:
    """The ONE person check for Won't do: a human actor and no agent tool in the environment."""
    return by.startswith("human:") and not agent_tool()


# `by` of a write that is not an agent-callable op: sync apply, relay/chat system lines, run bookkeeping.
# It is never an agent actor and is never guarded; it behaves exactly like an op without an actor.
SYSTEM = "system"


CLOSED_AGENT = "This ticket is closed, so the helper can't change it."


class ClosedRefused(Refused):
    """The closed-ticket agent guard said no (not a busy lock or a sync wait): dropped, never retried."""

    hint = 'orch ticket new "<title of the follow-up work>"'


def agent_actor(by: str) -> bool:
    """An agent wrote it: `by` is agent:*, or a human:* claimed from inside an agent's environment (a run sets
    ORCH_AGENT, so an agent run cannot pass for a person; the same rule as is_person). System actors (orch)
    are neither."""
    return by.startswith("agent:") or (by.startswith("human:") and bool(agent_tool()))


def _addon_keeps_its_ticket(root: Path, ticket: dict, by: str) -> bool:
    """An add-on's work can go on after its ticket is Done (a repeat survives Done, #194): an ACTIVE add-on,
    writing as agent:<its name>, still keeps up a done ticket that carries its own ext block (its record, a
    history line, opening it again for the next run). Never from inside an agent run (a run sets ORCH_AGENT),
    never on a dropped ticket, never on a ticket the add-on has no data on."""
    name = by.removeprefix("agent:")
    if by == name or ticket.get("status") != "done" or agent_tool():
        return False
    if not isinstance((ticket.get("ext") or {}).get(name), dict):
        return False
    from orch import addons  # addons is a leaf here; imported late like the other helpers

    return name in addons.active(root)


def _refuse_closed_agent(root: Path, tid: str, by: str) -> None:
    """The closed-ticket guard for a write that happens outside apply_op (a file copy): same rule, checked
    under the caller's ticket lock BEFORE anything is written."""
    if not agent_actor(by):
        return
    ticket = load_raw(root, tid)
    if ticket.get("status") in CLOSED:
        raise ClosedRefused(CLOSED_AGENT)


def apply_op(
    root: Path,
    tid: str,
    fn,
    *,
    expect: tuple[str, object] | None = None,
    if_revision: int | None = None,
    by: str,
    person_click: bool = False,
    keep_revision: bool = False,
    closed_ok=None,
):
    """person_click: a person's click on the dashboard or a phone, whatever tool started that server.
    keep_revision: a background note nobody edits on a page (where Prepare stands) keeps the revision, so
    a person's edit of what they saw is not refused as changed meanwhile (ORCH-741).
    closed_ok(ticket) -> bool: a write the closed-ticket guard lets through on a done/dropped ticket
    (switching an add-on's repeat off, #2051; taking one's own question back, ORCH-4727); checked under the
    lock on the stored ticket.
    Every attempt leaves one decision event in the debug log (diag.md): ticket.op_applied or
    ticket.op_refused (actor, op, status and revision before/after, the refusing guard; no ticket text)."""
    info: dict = {"person_click": person_click, "keep_revision": keep_revision, "closed_ok": closed_ok}
    try:
        out = _apply_op(root, tid, fn, expect, if_revision, by, info)
    except BaseException as e:
        guard = (
            "closed_ticket"
            if isinstance(e, ClosedRefused)
            else "conflict"
            if isinstance(e, Conflict)
            else type(e).__name__
        )
        diag.log(
            "ticket.op_refused", "info", root=root, ticket=tid, actor=by, op=_op_name(fn), guard=guard,
            status=info.get("status"), expected_revision=if_revision, actual_revision=info.get("revision"),
        )  # fmt: skip
        raise
    diag.log(
        "ticket.op_applied", "info", root=root, ticket=tid, actor=by, op=_op_name(fn),
        status_from=info.get("status"), status_to=info.get("status_to"),
        revision_from=info.get("revision"), revision_to=info.get("revision_to"),
        written=info.get("written", False),
    )  # fmt: skip
    if info.get("written") and by.startswith("agent:"):  # ORCH-2510: an outside session working the ticket
        from orch import holders

        holders.touch(root, tid, by)
    if info.get("status_to") in ("review", *CLOSED) and info.get("status") != info.get("status_to"):
        # ORCH-4226: a ticket a space's lead holds is let go once it is finished (after the ticket lock)
        try:
            from orch import runs  # runs imports tickets

            runs.lead_release(root, tid)
        except Exception:  # noqa: BLE001 - a finished ticket never fails here; run tend frees it later
            pass
    parent = out[0].get("parent") if isinstance(out[0], dict) else None
    if isinstance(parent, str) and info.get("status") not in CLOSED and info.get("status_to") in CLOSED:
        kids_finished(root, parent)  # ORCH-4302: the last sub-ticket sends a waiting epic to Review
    return out


def _op_name(fn) -> str:
    name = getattr(fn, "__name__", "") or "op"
    return "op" if name == "<lambda>" else name.strip("_")[:60] or "op"


def _apply_op(root: Path, tid: str, fn, expect, if_revision, by: str, info: dict):
    """The one write path: load, change and write under ONE lock, so concurrent plain ops all land on the
    latest revision. `fn(ticket)` changes the dict (no subprocess, nothing slow) and returns a result.
    Only an edit of something a person saw passes `expect=(path, old value)` or `if_revision`;
    it is refused (Conflict, exit 2) when that changed. `by` is required: the validated actor of an op an
    agent can call, or SYSTEM for any other write. It is THE guard of a closed ticket: an agent changes
    nothing in a done/dropped ticket, re-opening included, refused before `fn` runs, so nothing (ticket,
    history, ledger) is touched (#542).
    Returns (ticket, result)."""
    ticket_path(root, tid)  # id shape check, same friendly refusal
    with locked(root, tid):
        ticket = load_raw(root, tid)
        eff_status = ticket.get("status")
        info.update(status=eff_status, revision=revision(ticket))
        if (
            eff_status in CLOSED
            and agent_actor(by)
            and not _addon_keeps_its_ticket(root, ticket, by)
            and not (info.get("closed_ok") and info["closed_ok"](ticket))
        ):
            raise ClosedRefused(CLOSED_AGENT)
        if if_revision is not None and revision(ticket) != if_revision:
            raise _conflict(root, ticket, f"Ticket {tid}", {k: ticket.get(k) for k in PATCH_FIELDS})
        if expect is not None and _get(ticket, expect[0]) != expect[1]:
            parent, _, leaf = expect[0].rpartition(".")
            raise _conflict(root, ticket, parent.split(".")[-1] or leaf, _get(ticket, parent or leaf))
        was_review = ticket.get("status") == "review"
        wont_before = _wont_view(ticket)
        result = fn(ticket)
        if ticket.get("status") != eff_status and history.status_here(
            root, {"id": tid, "status": eff_status}
        ):
            # ORCH-5298: a move core makes from a status that was this computer's is this computer's too.
            # One made from a status that came through sync is not (only a status set here by hand is)
            history.created("status", ticket)
        if agent_tool() and not info.get("person_click"):
            ids = [c.get("id") for c in ticket.get("checklist") or [] if isinstance(c, dict)]
            if len(ids) != len(set(ids)):
                raise Refused("Duplicate checklist step ids are not allowed.")
            if _wont_view(ticket) != wont_before:
                # no write path run by an agent changes a person's Won't do decision
                raise Refused("Only a person marks a step as won't do, or opens it again.")
        if result is NO_WRITE:  # the op found nothing to change: no new revision, no history
            return ticket, None
        if was_review and ticket.get("status") != "review":
            # leaving Review closes the phones' review round in the same lock (fb8): an old "accept"
            # can never apply to work that came back to Review later
            from orch import phone_view  # phone_view imports tickets

            phone_view.close_rounds(root, tid)
        if not info.get("keep_revision"):
            ticket["revision"] = revision(ticket) + 1
        ticket["updated_at"] = now()
        write(root, ticket)
        info.update(status_to=ticket.get("status"), revision_to=revision(ticket), written=True)
        after = ticket.get("status")
        closed_now = after in CLOSED and eff_status not in CLOSED
        # entering Review, leaving Review for more work, or leaving Done: a review round starts or ends
        new_round = (
            not closed_now and after != eff_status and (after == "review" or eff_status in ("review", "done"))
        )
    if after != eff_status and (after == "review" or after in CLOSED or eff_status in CLOSED):
        try:  # ORCH-5103: into Review, closed or reopened: a claim made by hand is over. Not on Review ->
            # Working: that move is made by the new claim itself (mark_working)
            from orch import runs  # runs imports tickets

            runs.free_finished_hand(root, tid)
        except Exception:  # noqa: BLE001 - the status move is made; run tend still looks after the claim
            pass
    if closed_now:
        # THE one place a ticket becomes done/dropped, whatever op did it (accept, status, patch from the
        # dashboard, ...): its live agent run stops when a person closed it (#542) and its separate copy
        # goes, after the ticket lock is released. Each in its own try: one failing never skips the other.
        try:
            from orch import runs_live  # runs_live imports tickets

            runs_live.stop_closed(root, tid, by)
        except Exception:  # noqa: BLE001
            pass
        try:  # ORCH-2295: a start that waited in line for it is no longer wanted, whoever closed it
            runs_live.leave_line(root, tid)
        except Exception:  # noqa: BLE001
            pass
        try:
            from orch import worktrees  # worktrees imports tickets

            worktrees.on_closed(root, tid)
        except Exception:  # noqa: BLE001
            pass
    elif new_round:
        from orch import worktrees

        worktrees.on_status(root, tid, eff_status, after)  # the reviewed tip of a copy (never raises)
    return ticket, result


def save(root: Path, ticket: dict) -> None:
    """Write a ticket loaded earlier: refused when the file changed since (create and tests use it;
    every op goes through apply_op instead)."""
    with locked(root, ticket["id"]):
        p = ticket_path(root, ticket["id"])
        if p.exists():
            try:  # a file that cannot be read or parsed is never written over (ORCH-3978, R8.2)
                on_disk = revision(json.loads(read_text(p)))
            except ValueError:
                raise Refused(broken_file(p.name)) from None
            except OSError:
                raise Refused(f"Ticket {ticket['id']} can't be read right now. Try again.") from None
            if on_disk != revision(ticket):
                raise Refused(
                    f"Ticket {ticket['id']} changed while you worked on it. Read it again and retry."
                )
        ticket["revision"] = revision(ticket) + 1
        ticket["updated_at"] = now()
        write(root, ticket)


def list_all(root: Path, include_general: bool = False, ext: str | None = None) -> list[dict]:
    """Every ticket by creation time. The hidden General ticket of the phone conversation (flag
    `general: true`) and the hidden Manager ticket (flag `manager: true`) are left out unless include_general:
    they are not tickets anyone lists, counts or closes. `ext`: only tickets with add-on data under that name;
    a file whose text does not name it is not parsed (ORCH-603: an add-on reads its own tickets fast); with
    the ticket index only the files of tickets that carry it are read (ORCH-1621)."""
    if ext is not None:
        mine = _with_ext(root, ext, include_general)
        if mine is not None:
            return mine
    d = tickets_dir(root)
    out = []
    mark = json.dumps(ext) if ext is not None else None
    if d.is_dir():
        for p in sorted(d.glob("t_*.json")):
            try:
                text = read_text(p)
                if mark is not None and mark not in text:
                    continue
                t = json.loads(text)  # no retry: a listing never stalls on a bad file
            except (OSError, ValueError):
                continue
            if not isinstance(t, dict) or t.get("id") != p.stem:
                continue
            if ext is not None and not (isinstance(t.get("ext"), dict) and ext in t["ext"]):
                continue
            if newer_format(t) or shape_problem(t):
                continue  # a newer orch's file or a shape it can't read: not shown here, never rewritten
            if include_general or not is_hidden(t):
                out.append(fill_missing(t))
    out.sort(key=lambda t: str(t.get("created_at") or ""))  # a hand-edited null or number never breaks it
    return out


def _with_ext(root: Path, ext: str, include_general: bool) -> list[dict] | None:
    """list_all(ext=...) through the ticket index, or None without a usable one (then every file is
    looked at)."""
    from orch import ticketindex

    try:
        found = ticketindex.rows(root, include_hidden=include_general)
    except Exception:  # noqa: BLE001 - no index (or a broken one): the caller reads every file
        return None
    out = []
    for r in found:
        if ext not in (r.get("ext") or ()):
            continue
        try:
            t = load(root, r["id"])
        except Exception:  # noqa: BLE001, S112 - a ticket that cannot be read is left out
            continue
        if isinstance(t.get("ext"), dict) and ext in t["ext"]:
            out.append(t)
    return out


def is_general(root: Path, tid: str) -> bool:
    """True for the hidden General ticket (reads one file; a missing or unreadable ticket is not General)."""
    try:
        return json.loads(read_text(ticket_path(root, tid))).get("general") is True
    except (OSError, ValueError, Refused, AttributeError):
        return False


def general_id(root: Path) -> str | None:
    """The id of this workspace's hidden General ticket, or None before the first General text. Only the
    hidden tickets are read (the ticket index names them; ORCH-1621: every ticket was read, 1 s at 10,000)."""
    for t in hidden_tickets(root):
        if isinstance(t, dict) and t.get("general") is True:
            return t["id"]
    return None


def hidden_tickets(root: Path) -> list[dict]:
    """The hidden tickets (Chat, Manager, sessions) by creation time, as list_all(include_general=True) has
    them."""
    from orch import ticketindex

    return ticketindex.load_where(root, lambda r: bool(r.get("hidden")), include_hidden=True)


def is_manager(root: Path, tid: str) -> bool:
    """True for the hidden Manager ticket: the workspace's always-on helper session (ORCH-147)."""
    try:
        return json.loads(read_text(ticket_path(root, tid))).get("manager") is True
    except (OSError, ValueError, Refused, AttributeError):
        return False


def is_session(root: Path, tid: str) -> bool:
    """True for the hidden ticket of a session without a ticket (empty helper, plain terminal; ORCH-364)."""
    try:
        return json.loads(read_text(ticket_path(root, tid))).get("session") in HIDDEN_SESSIONS
    except (OSError, ValueError, Refused, AttributeError):
        return False


def manager_id(root: Path) -> str | None:
    """The id of this workspace's hidden Manager ticket, or None before the Manager was first started."""
    for t in hidden_tickets(root):
        if isinstance(t, dict) and t.get("manager") is True and t.get("general") is not True:
            return t["id"]
    return None


MANAGER_NOTE = (
    "The Manager's chat: a helper the person talks to in Focus or joins in a terminal. It looks after "
    "the workspace's tickets and helpers with the full rights of a normal helper. It closes when it is quiet."
)


def ensure_manager(root: Path, by: str) -> str:
    """The Manager ticket (flag manager: true, no display key so no number is used up), made once. Kept out of
    git like the Chat ticket: it is this computer's own session."""
    from orch import harness

    if tid := manager_id(root):
        return tid
    with locked(root, "once-manager"):  # two first calls at once make one ticket (ORCH-3725)
        if tid := manager_id(root):
            return tid
        return _make_manager(root, by, harness)


def _make_manager(root: Path, by: str, harness) -> str:
    t = now()
    ticket = {
        "schema": "orch.ticket/1",
        "id": new_id(root),
        "title": "Manager",
        "manager": True,
        "status": "open",
        "note": MANAGER_NOTE,
        "created_at": t,
        "updated_at": t,
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    add_history(ticket, by, "Created", "cli", at=t)
    save(root, ticket)
    harness.protect_local(root)
    return ticket["id"]


# Sessions without a ticket (ORCH-364, draft D): the empty helper and the plain terminal, each a hidden ticket
# like the Manager's (flag session: <kind>, no display key, kept out of git). ORCH-3976: several of each, told
# apart by their number (flag number; absent = 1, the one every older workspace has).
SESSION_KINDS = ("empty", "terminal")
SESSION_TITLES = {"empty": "Empty helper", "terminal": "Plain terminal"}
SESSION_NOTES = {
    "empty": "A helper with no ticket and no task yet: it waits for the person's first message.",
    "terminal": "A plain terminal in this workspace, no helper.",
}
SESSION_MAX = 9  # sessions of one kind per workspace (ORCH-3976)
# The lead helper of a space (ORCH-4225, orch.spacelead): one hidden ticket per space, flag session: "space"
# and the space's id in `space`. Not a numbered session and not in the New menu; hidden like the others.
SPACE_LEAD = "space"
HIDDEN_SESSIONS = (*SESSION_KINDS, SPACE_LEAD)


def session_number(ticket: dict) -> int:
    """The number of a session without a ticket (1 when the ticket has none: made before ORCH-3976)."""
    n = ticket.get("number")
    return n if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= SESSION_MAX else 1


def session_title(kind: str, number: int = 1) -> str:
    """'Plain terminal', 'Plain terminal 2', ...: the first keeps its old name."""
    return SESSION_TITLES[kind] + (f" {number}" if number > 1 else "")


def sessions_of(root: Path, kind: str) -> list[dict]:
    """Every hidden ticket of a session without a ticket of this kind, by number (one per number: the
    oldest wins when a number was made twice). Only the hidden tickets are read (ORCH-5299: every ticket
    was read, for each kind and each id of `orch session list`: 3 s at 5,000 tickets, and a terminal's
    screen in the dashboard waits for that list)."""
    out: dict[int, dict] = {}
    for t in hidden_tickets(root):
        if isinstance(t, dict) and t.get("session") == kind and hidden_kind(t) == kind:
            out.setdefault(session_number(t), t)
    return [out[n] for n in sorted(out)]


def session_id(root: Path, kind: str, number: int = 1) -> str | None:
    """The id of this workspace's hidden ticket of a session without a ticket of this kind and number, or
    None."""
    for t in sessions_of(root, kind):
        if session_number(t) == number:
            return t["id"]
    return None


def ensure_session(root: Path, kind: str, by: str, number: int = 1) -> str:
    """The hidden ticket of a session without a ticket (empty helper or plain terminal) of this number, made
    once."""
    from orch import harness

    if kind not in SESSION_KINDS:
        raise Refused(f"No such session without a ticket: {kind}.")
    if not (isinstance(number, int) and 1 <= number <= SESSION_MAX):
        raise Refused(f"Sessions are numbered 1 to {SESSION_MAX}.")
    if tid := session_id(root, kind, number):
        return tid
    with locked(root, f"once-{kind}"):  # two first calls at once make one ticket (ORCH-3725)
        if tid := session_id(root, kind, number):
            return tid
        return _make_session(root, kind, by, harness, number)


def _make_session(root: Path, kind: str, by: str, harness, number: int = 1) -> str:
    t = now()
    ticket = {
        "schema": "orch.ticket/1",
        "id": new_id(root),
        "title": session_title(kind, number),
        "session": kind,
        "status": "open",
        "note": SESSION_NOTES[kind],
        "created_at": t,
        "updated_at": t,
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    if number > 1:
        ticket["number"] = number
    add_history(ticket, by, "Created", "cli", at=t)
    save(root, ticket)
    harness.protect_local(root)
    return ticket["id"]


def ensure_general(root: Path, by: str) -> str:
    """The General ticket (flag general: true, no display key so no number is used up), made once."""
    from orch import harness

    if tid := general_id(root):
        harness.protect_local(root)  # older workspaces: the Chat ticket file stays out of git from now on
        return tid
    with locked(root, "once-general"):  # two first calls at once make one ticket (ORCH-3725)
        if tid := general_id(root):
            return tid
        return _make_general(root, by, harness)


def _make_general(root: Path, by: str, harness) -> str:
    t = now()
    ticket = {
        "schema": "orch.ticket/1",
        "id": new_id(root),
        "title": "General",
        "general": True,
        "status": "open",
        "created_at": t,
        "updated_at": t,
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    add_history(ticket, by, "Created", "cli", at=t)
    save(root, ticket)
    harness.protect_local(root)
    return ticket["id"]


_FIELD_WORDS = {
    "title": "title",
    "owner": "owner",
    "due": "due date",
    "note": "note",
    "done_when": "Done when line",
    "summary": "summary",
    "status": "status",
    "waiting_on": "wait",
}


def _fields_text(raw: str) -> str | None:
    keys = [k.strip() for k in raw.split(",")]
    if any(k not in _FIELD_WORDS for k in keys):
        return None  # free text someone logged by hand: shown as written
    words = [_FIELD_WORDS[k] for k in keys]
    return "the " + (", ".join(words[:-1]) + " and " + words[-1] if len(words) > 1 else words[0])


def _parent_words(parent: dict) -> str:
    """The parent in a "Created under ..." line: its key and title (never its internal id)."""
    title = " ".join(str(parent.get("title") or "").split())
    title = title[:77] + "..." if len(title) > 80 else title
    return f"{parent.get('key') or parent['id']}" + (f" {title}" if title else "")


def history_line(text: str, checklist: list[dict] | None = None) -> str:
    """Plain words for the history lines orch itself writes (what a person reads in the CLI). The stored text
    stays as it is; anything else, such as a line someone logged by hand, is shown as written.
    checklist: the ticket's tasks, so a task line can say what the task was."""
    t = text.strip()

    def task(cid: str) -> str:
        item = next((c for c in checklist or [] if c.get("id") == cid), None)
        return f": {item['text']}" if item and item.get("text") else ""

    def addon(key: str) -> str:
        return key.replace("-", " ").capitalize()

    if re.fullmatch(r"Created under t_\w+", t):
        return "Created as a sub-ticket"  # an older line: it holds only the internal id
    if m := re.fullmatch(r"Recorded a check run for (c\d+)(?: \(exit (\d+)\))?", t):
        result = "" if m.group(2) is None else " (passed)" if m.group(2) == "0" else " (failed)"
        return "Ran a check" + task(m.group(1)) + result
    if m := re.fullmatch(r"Moved (c\d+) after c\d+", t):
        return "Moved a task" + task(m.group(1))
    if re.fullmatch(r"Asked q\d+, waiting", t):
        return "Asked a question"
    if m := re.fullmatch(r"Answered q\d+: (.*)", t, re.DOTALL):
        return f"Answered a question: {m.group(1)}"
    # the page's Close it and Reopen patch the status alone: the same words as orch ticket status (ORCH-5106)
    if m := re.fullmatch(r"(?:Status (\w+) -> |Patched status \(status \w+ -> )(\w+)\)?", t):
        return f"Moved to {STATUS_WORDS.get(m.group(2), m.group(2))}"
    if m := re.fullmatch(r"Edited ([a-z_, ]+)(?: \(was: .* \| now: .*\))?", t, re.DOTALL):
        if (f := _fields_text(m.group(1))) is not None:
            return "Changed " + f
    if m := re.fullmatch(r"Patched ([a-z_, ]+?)(?: \(status \w+ -> (\w+)\))?", t):
        if (f := _fields_text(m.group(1))) is not None:
            return (
                "Changed " + f + (f" (now {STATUS_WORDS.get(m.group(2), m.group(2))})" if m.group(2) else "")
            )
    if m := re.fullmatch(r"Added check (c\d+)", t):
        return "Added a task" + task(m.group(1))
    if m := re.fullmatch(r"Check (c\d+) done", t):
        return "Finished a task" + task(m.group(1))
    if m := re.fullmatch(r"Marked (c\d+) as won't do", t):
        return "Marked as won't do" + task(m.group(1))
    # ORCH-240: never a raw task id ("Reopened c1") in the Activity
    if m := re.fullmatch(r"Reopened (c\d+)(?: \(old evidence: .*\))?", t, re.DOTALL):
        return "Opened a task again" + task(m.group(1))
    if m := re.fullmatch(r"Renamed (c\d+)(?: \(was: .* \| now: .*\))?", t, re.DOTALL):
        return "Renamed a task" + task(m.group(1))
    if m := re.fullmatch(r"Linked (c\d+) to Done when", t):
        return "Linked a task to Done when" + task(m.group(1))
    removed = r"Removed step c\d+ '(.*)' \((?:was done|was open)(?:; evidence: .*)?\)"
    if m := re.fullmatch(removed, t, re.DOTALL):
        return f"Removed a task: {m.group(1)}"
    if re.fullmatch(r"Title changed(?: \(was: .* \| now: .*\))?", t, re.DOTALL):
        return "Changed the title"
    if m := re.fullmatch(r"Set ext\.([a-z][a-z0-9-]*)", t):
        return f"Updated {addon(m.group(1))} settings"
    if m := re.fullmatch(r"Removed ext\.([a-z][a-z0-9-]*)(\.[\w-]+)?", t):
        return f"Removed {addon(m.group(1))} settings"
    return t


# The `via` / origin word for "the person, through a UI" (contracts/chat-groups.md). The wire and the stored
# files keep this value, so old tickets, messages and peers stay readable; the only place core spells it.
PERSON_VIA = "dashboard"


def env_via() -> str:
    """Where a change comes from: ORCH_VIA (a page that runs orch sets it, e.g. dashboard), else cli."""
    v = os.environ.get("ORCH_VIA", "")
    return v if re.fullmatch(r"[a-z][a-z0-9-]{1,23}", v) else "cli"


_ADDON_NAME_RE = re.compile(r"[a-z][a-z0-9-]{1,31}")


def _env_addon(by: str) -> str | None:
    """The add-on whose command writes a line (history.md 'Add-on lines'): ORCH_ADDON of an add-on
    subprocess, only for a line that is not a person's, not from a page (ORCH_VIA) and not inside a helper
    run (ORCH_RUN)."""
    v = os.environ.get("ORCH_ADDON", "")
    if not _ADDON_NAME_RE.fullmatch(v) or os.environ.get("ORCH_VIA") or os.environ.get("ORCH_RUN"):
        return None
    return None if str(by).startswith("human:") else v


CHAT_LINE_ID_RE = re.compile(r"m_[a-z0-9]{16}")
BY_NAME_MAX = 60


def chat_line_id() -> str:
    """A new stable id for a chat line (contracts/history.md "Chat lines"), in the form of a message id."""
    return "m_" + "".join(secrets.choice(_ALPHABET) for _ in range(16))


def clean_by_name(name: str | None) -> str | None:
    """The name a person typed for a chat line: one line, 1 to 60 characters, or None. Never an identity."""
    if name is None:
        return None
    name = " ".join(clean_untrusted(str(name)).split())
    if not name:
        return None
    if len(name) > BY_NAME_MAX:
        raise Refused(f"A name has 1 to {BY_NAME_MAX} characters.")
    return name


SUMMARY_MAX = 200


def clean_summary(text: str | None) -> str | None:
    """The short line a helper gives with a long chat message (`--summary`): one line, 1 to 200 characters,
    or None. Shown in place of the long text, which opens in full; orch never writes one itself."""
    if text is None:
        return None
    from orch import msgsummary  # the one summary rule (message-standard.md 4.1)

    line = " ".join(clean_untrusted(str(text)).split())
    if not line:
        return None
    return msgsummary.check(line)


def add_history(
    ticket: dict,
    by: str,
    text: str,
    via: str | None = None,
    chat: bool = False,
    *,
    at: str | None = None,
    mid: str | None = None,
    by_name: str | None = None,
    summary: str | None = None,
    report: dict | None = None,
    moved: tuple[str, str] | None = None,
) -> None:
    """THE one point where core appends a history line (contracts/history.md). chat=True marks a real Chat or
    group message (`chat_message: true`): the only lines the Chat shows. A chat line also gets a stable `id`
    (`mid` when the message already has one, else a new one) and, when given, the name the person typed
    (`by_name`, shown as typed and never trusted; `by` stays the actor). The exact line object made here is
    marked as core's own (history.created); write records it when the ticket is written."""
    entry = {"at": at or now(), "by": by, "via": via or env_via(), "text": text, "chat_message": chat}
    if chat:
        if mid is not None and not CHAT_LINE_ID_RE.fullmatch(mid):
            raise Refused("A chat line id is m_ and 16 lowercase letters or digits.")
        entry["id"] = mid or chat_line_id()
        name = clean_by_name(by_name)
        if name:
            entry["by_name"] = name
        short = clean_summary(summary)
        if short:
            entry["summary"] = (
                short  # the writer's own short line of a long message (O-19); never made by orch
            )
    elif mid is not None or by_name is not None or summary is not None:
        raise Refused("Only a chat line carries an id, a typed name and a short line.")
    if report is not None:  # a report line in a space lead's chat (ORCH-4225, orch.spacelead)
        entry["report"] = dict(report)
    if moved is not None:  # ORCH-5448: the move of a line whose words name no "a -> b"
        entry["moved"] = {"from": moved[0], "to": moved[1]}
    addon = _env_addon(by)
    if addon:
        entry["addon"] = addon
    ticket["history"].append(entry)
    history.created("lines", entry)


def add_evidence(item: dict, evs: list[dict], *, trim: bool = False) -> None:
    """THE one point where core appends evidence to a step: each object made here is marked as core's own
    (history.created), recorded when the ticket is written. trim: recorded runs are capped (trim_runs)."""
    for ev in evs:
        history.created("evidence", ev)
    if trim:
        item["evidence"] = trim_runs([*item["evidence"], *evs])
    else:
        item["evidence"].extend(evs)


def parse_ext_args(pairs: list[str] | None, schema_for=None) -> dict[str, dict]:
    """`--ext <addon>=<json object>` (repeatable) -> {addon: object}; checked like `orch ext set`."""
    out: dict[str, dict] = {}
    for pair in pairs or []:
        addon, _, data = pair.partition("=")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", addon):
            raise Refused("--ext needs <add-on>=<json>, the add-on key is lowercase letters, digits or -.")
        try:
            obj = json.loads(data)
        except ValueError:
            obj = None
        if not isinstance(obj, dict):
            raise Refused("ext data must be a JSON object.")
        schema = schema_for(addon) if schema_for else None
        if schema is not None:
            validate_ext(schema, obj, addon)
        out[addon] = obj
    return out


def create(
    root: Path,
    title: str,
    by: str,
    parent: str | None = None,
    ext: dict[str, dict] | None = None,
    fields: dict | None = None,
    *,
    tid: str | None = None,
    title_auto: bool = False,
    plan_first: bool = False,
    epic: bool = False,
    release: bool = False,
    human_review: bool | None = None,
    waiting_on: dict | None = None,
    ready: bool = False,
    space: str | None = None,
    pinned: bool = False,
    found_on: str | None = None,
) -> dict:
    """`found_on` (ORCH-5931): the ticket whose helper made this one on the side (worklimits.finding_of).
    `space` (ORCH-4222): the space it goes in (an id or a name); a sub-ticket is always in its parent's
    space, so it inherits that one and a different one is refused.
    `ready` (ORCH-4073): made Ready (To do) in the same write, so the dispatcher starts it when its own
    start could not (a ticket in Backlog is never started by automation, ORCH-2502).
    `waiting_on` (ORCH-4060, `ticket new --start-when`): made Waiting in the same write, so it never sits
    in Backlog where Prepare would start on it.
    `human_review`: the Human review needed switch (ORCH-424); None = the workspace default (on, or off
    while the Auto Reviewer is on: config.auto_reviewer_on).
    `pinned` (ORCH-6227): the person follows this ticket (see `pinned` below); it changes nothing else.
    `title_auto`: the title is only a placeholder (first words of what a person wrote); the agent
    writes the real one (`orch ticket title`). The flag clears when anyone sets the title.
    tid lets callers persist a reserved id before this write."""
    if tid is not None:
        ticket_path(root, tid)  # validate before using the id in a lock path
    title = title.strip()
    if not title or len(title) > 200:
        raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    parent_ticket = None
    if parent is not None:
        # the parent must exist (a new ticket has no children, so no loop; set_parent checks loops later)
        parent_ticket = load(root, parent)
    space_id, space_fit = None, None
    if space is not None and str(space).strip().lower() == "auto":  # ORCH-4500: the one space it clearly fits
        from orch import spacefit

        space = None
        if parent is None:
            space_fit = spacefit.fitting(root, title + " " + str((fields or {}).get("note") or "")[:4000])
            space = space_fit["id"] if space_fit else None
    if space is not None or (parent_ticket or {}).get("space"):
        from orch import spaces

        space_id = spaces.ticket_space_on_new(root, space, parent_ticket)
    fields = fields or {}
    for k, v in fields.items():
        clean_field(k, v)
    no_secret(root, {"title": title, **{k: v for k, v in fields.items() if isinstance(v, str)}}, "ticket")
    t = now()
    ticket = {
        "schema": "orch.ticket/1",
        "id": tid if tid is not None else new_id(root),
        "key": next_key(root),
        "title": title,
        "status": "open",
        "created_at": t,
        "updated_at": t,
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    under = f" under {_parent_words(parent_ticket)}" if parent_ticket else ""
    if by == "agent:unknown" and not os.environ.get("ORCH_RUN"):
        # r12 #34: no terminal (plain SSH, a script) and no helper detected: the person who made the
        # ticket is shown as themselves, not as a helper. Making a ticket needs no human proof; the
        # human-only steps still use acting_actor, which keeps agent:unknown.
        by = current_actor_login()
    add_history(ticket, by, "Created" + under, at=t)
    if parent is not None:
        ticket["parent"] = parent
    if found_on is not None:
        ticket["found_on"] = found_on
    if space_id:
        ticket["space"] = space_id
    if space_fit:
        add_history(ticket, by, f"Added to the space {space_fit['name']} by orch", at=t)
    if title_auto:
        ticket["title_auto"] = True
    if plan_first:  # "Show plan first": the agent plans, asks "Plan ready", waits (set at creation only)
        ticket["plan_first"] = True
    if epic:  # several tickets made at once: its sub-tickets are the work, one run goes through them in order
        ticket["epic"] = True
    if (
        release
    ):  # ORCH-37: a release holds the epics and tickets that ship together (set_release changes it later)
        ticket["release"] = True
    if human_review is None:
        human_review = not config.auto_reviewer_on(root)
    if not human_review:  # ORCH-424: stored only when off; no field = on (also every older ticket)
        ticket["human_review"] = False
        history.created("review_off", ticket)  # ORCH-5835: said on this computer
        add_history(ticket, by, HUMAN_REVIEW_OFF, at=t)
    if pinned:
        ticket["pinned"] = True
        add_history(ticket, by, PINNED_ON, at=t)
    for k, v in fields.items():  # owner, due, note, done_when: part of the one "Created" line
        _set_field(ticket, k, v)
    if ticket.get("note"):  # #1812: the first note stays as it was asked; the note itself is editable
        ticket["request"] = {"note": ticket["note"]}
    if ext:  # add-on data in the same write as the ticket (no half-made ticket)
        ticket["ext"] = ext
    if waiting_on is not None:
        from orch import startwhen

        ticket["status"], ticket["waiting_on"] = "waiting", dict(waiting_on)
        history.created("waits", ticket["waiting_on"])  # ORCH-5175: set on this computer
        add_history(ticket, by, startwhen.note(waiting_on, root), at=t)
    elif ready:
        ticket["status"] = "ready"
        add_history(ticket, by, "Status open -> ready", at=t)
    history.created("status", ticket)  # ORCH-5298: made on this computer
    if tid is not None and ticket_path(root, tid).exists():
        raise Refused(f"That ticket already exists. Open it with: orch ticket show {tid}")
    save(
        root, ticket
    )  # under the ticket lock; it also refuses an id that appeared meanwhile (revision differs)
    if parent_ticket is not None and (space_id or _spaces_exist(root)):
        ticket = _follow_parent_space(root, ticket, by)
    # ORCH-3554: the files folder exists from the start, so a helper's first look at it never fails
    try:
        artifacts_dir(root, ticket["id"])
    except (Refused, OSError):
        pass  # the ticket is made; the folder comes with the first file (artifacts-dir) instead
    return ticket


def _spaces_exist(root: Path) -> bool:
    return (Path(root) / ".orch" / "spaces").is_dir()


def _follow_parent_space(root: Path, ticket: dict, by: str) -> dict:
    """ORCH-4222: the parent may have moved to another space while this sub-ticket was made; under the
    workspace's parent lock (which every space move holds) the new sub-ticket takes the parent's space now."""
    from orch import spaces

    with locked(root, "parents", wait=15.0):
        try:
            want = load(root, ticket["parent"]).get("space")
        except (Refused, OSError, ValueError):
            return ticket
        if want == ticket.get("space"):
            return ticket
        spaces.set_space_of(
            root,
            ticket["id"],
            want,
            by,
            f"Follows its parent to the space {spaces.join_words(root, want)}"
            if want
            else "Follows its parent out of its space",
        )
        return load(root, ticket["id"])


def called(ticket: dict) -> str:
    """The ticket as a person names it (WS-1), for a sentence they read; its inside id only when it has no
    short name (ORCH-5693)."""
    return ticket.get("key") or ticket["id"]


def open_questions(ticket: dict) -> list[str]:
    """Plain questions nobody answered yet (an add-on's own questions are its business). Ideas left for later
    (ORCH-2186, `left_from`) wait for the person without holding up the ticket."""
    return [
        q["id"]
        for q in ticket.get("questions") or []
        if q.get("answer") is None and q.get("kind") in (None, "plain") and not q.get("left_from")
    ]


ANSWERED_LINE = "Answered for you by the Reviewer: "


def answer_for_owner(root: Path, tid: str, qid: str, digest: str, why: str, away: bool = False) -> dict:
    """The Reviewer answers a small, routine question for the owner with the helper's recommended option,
    only while the owner turned it on (`workflow.reviewer_answers`) and only for a plain question (no card, no
    merge, not an add-on's) that is still exactly the one the Reviewer looked at (`digest`). The history says
    who did it and why: a role acting for the owner (R4.1); the owner corrects it with a message on the
    ticket.
    away: Away mode (ORCH-425) answers a plain question or a choice or plan card at once; its own rules
    (autoreview.away_answerable, with ownerpick.refuse_auto) run again inside the write."""
    from orch import autoreview

    if away and not config.away_on(root):
        raise Refused("Away mode is off here. Turn it on on the Review page.")
    if not away and not config.reviewer_answers_on(root):
        raise Refused("The Reviewer does not answer questions here. Turn it on: orch config set "
                      "workflow.reviewer_answers on")  # fmt: skip
    line = _one_line(why)

    def op(ticket):
        if ticket.get("general") is True:
            raise Refused(GENERAL_REFUSAL)
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {called(ticket)} has no question {qid}. "
                f"See its questions with: orch ticket show {called(ticket)}"
            )
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered.")
        if question_digest(q) != digest:
            raise Refused(f"{qid} changed after the Reviewer looked at it. Read it again, then answer.")
        ownerpick.refuse_card(q, person=False)  # ORCH-582: said first, in its own words
        if away:
            autoreview._away_recheck(ticket, q, root)  # noqa: SLF001 - the same rules on the fresh ticket
        elif q.get("card") is not None or q.get("action") is not None or q.get("kind") not in (None, "plain"):
            raise Refused(f"{qid} waits for the owner.")
        if q.get(autoreview.OWNER_ONLY):
            raise Refused(f"{qid} waits for the owner: only a person answers it.")
        if "said" in q:  # ORCH-2183: the quote is checked again on the fresh ticket
            from orch import cardcontext

            if cardcontext.stale(root, ticket, q) is not None:
                raise Refused(f"{qid} waits for the owner: the words it quotes changed since.")
        rec = q.get("recommended")
        if not rec or rec not in q["options"]:
            raise Refused(f"{qid} has no suggested answer.")
        answer = rec
        # Away mode, a choice card: the same decision a person's pick records
        if isinstance(q.get("card"), dict):
            from orch import review

            d = review._decision(q, review._card_of(q), "ok", rec, None)  # noqa: SLF001
            q["decision"], answer = d, review._plain_answer(q, d)  # noqa: SLF001
        q["answer"], q["answered_by"], q["via"] = answer, REVIEWER, REVIEWER_VIA
        q["answered_at"] = now()
        if "decision" in q:  # ORCH-5120: a decision has its time (`at`), as `answer` records a person's pick:
            q["at"] = q["answered_at"]  # `orch review list --answered` shows and sorts by it
        _release_wait(root, tid, ticket, qid)
        add_history(ticket, REVIEWER, f"Answered {qid}: {answer}", REVIEWER_VIA)
        said = autoreview.AUTO_ANSWERED_LINE if away else ANSWERED_LINE
        add_history(ticket, REVIEWER, said + f"{qid} = {answer} ({line})", REVIEWER_VIA)
        history.created("answers", q)
        return q

    return apply_op(root, tid, op, by=REVIEWER)[0]


def _reviewer_answer_stored(q: dict) -> bool:
    """Writer guard (ORCH-425): the stored question still holds an answer the Reviewer gave (raw bytes
    compared inside the locked write; nothing is shown)."""
    return q.get("answered_by") == REVIEWER and q.get("answer") is not None and q.get("taken_back") is None


def undo_reviewer_answer(root: Path, tid: str, qid: str, by: str) -> dict:
    """ORCH-425: a person undoes an answer the Reviewer or Away mode gave: the question is open again and
    marked
    as the owner's (never answered for them again). What the helper already did with the old answer stays: the
    caller tells the helper."""
    from orch import autoreview

    _undo_person(by)

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {called(ticket)} has no question {qid}. "
                f"Look at the ticket again to see its questions."
            )
        if not _reviewer_answer_stored(q):
            raise Refused(f"{qid} was not answered by the Reviewer, so there is nothing to undo.")
        old = q["answer"]
        for k in ("answered_at", "decision"):
            q.pop(k, None)
        q["answer"] = q["answered_by"] = q["via"] = None
        q[autoreview.OWNER_ONLY] = True
        what = _one_line(old, 80)
        add_history(ticket, by, autoreview.UNDONE_LINE + f"the Reviewer's answer on {qid} ({what}); "
                    "it waits for you again.")  # fmt: skip
        return q

    return apply_op(root, tid, op, by=by)[0]


# ORCH-4904 (owner, 22 Dec: B): orch does not ask a question of its own whose suggested answer the person
# gives nearly every time. It takes that answer itself, keeps ONE line about it (questions[].itself) and
# offers the other answer as the way back; the line is listed under Answered on Review.
ITSELF_VIA = "orch"
ITSELF_LINE = "Done by itself: "


def did_itself(
    root: Path,
    tid: str,
    line: str,
    taken: str,
    back: str,
    by: str,
    *,
    kind: str | None = None,
    action: dict | None = None,
    facts: list[str] | None = None,
    stays: bool = False,
) -> dict:
    """orch (or an add-on, `by` agent:<name>) did the suggested thing without asking: a question that is
    answered from the start, so nothing waits and nothing is sent. line: what happened, in one line;
    taken/back: the answer orch took and the one that takes it back, which only a person gives
    (take_back_itself). stays: the line is listed until itself_over, not only on its own day."""
    if not by.startswith("agent:"):
        raise Refused("Only orch itself writes a line about what it did.")
    line = " ".join(line.split())
    facts = [f for f in (" ".join(str(x or "").split()) for x in facts or []) if f]
    if not line or len(line) > 300 or len(facts) > FACTS_MAX or any(len(f) > BECAUSE_MAX for f in facts):
        raise Refused("Say what was done in one line of at most 300 characters.")
    no_secret(root, {"text": line, "facts": facts}, "question")
    entry: dict = {"text": line, "options": [taken, back], "recommended": taken, "answer": taken}
    if kind is not None:
        entry["kind"] = kind
    if action is not None:
        entry["action"] = action
    if facts:
        entry["facts"] = facts
    entry.update(asked_at=now(), asked_by=by, itself={"stays": True} if stays else {})
    return record_answered(root, tid, entry, by, ITSELF_VIA)


def itself_open(q) -> bool:
    """A line about what orch did by itself (did_itself) whose way back still works."""
    return (
        isinstance(q, dict)
        and isinstance(q.get("itself"), dict)
        and not q["itself"].get("over")
        and str(q.get("answered_by") or "").startswith("agent:")
    )


def take_back_itself(root: Path, tid: str, qid: str, by: str) -> dict:
    """The person's click on the way back (Release anyway, Undo): their answer replaces the one orch took, on
    the same question and with the same proof as any answer; the part of orch that asked acts on it."""
    _undo_person(by)

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {called(ticket)} has no question {qid}. "
                f"See it with: orch ticket show {called(ticket)}"
            )
        if not itself_open(q):
            why = (q.get("itself") or {}).get("why") if isinstance(q.get("itself"), dict) else None
            why = why or (f"the answer is {q['answer']}" if q.get("answer") else None)
            raise Refused(f"{qid} cannot be changed any more" + (f": {why}." if why else "."))
        q["answer"], q["answered_by"], q["via"] = q["options"][1], by, env_via()
        q["answered_at"] = q["at"] = now()
        q["person"] = True
        add_history(ticket, by, f"Answered {qid}: {q['answer']}", q["via"])
        history.created("answers", q)
        return q

    return apply_op(root, tid, op, by=by, person_click=True)[1]


def itself_over(root: Path, tid: str, qid: str, why: str, by: str) -> None:
    """The way back of a line makes no sense any more (the problem is fixed, the rule changed since): the
    line says why and loses its button. A line that is gone, answered by the person or over stays as it is."""

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if not itself_open(q):
            return NO_WRITE
        q["itself"] = {**q["itself"], "over": now(), "why": _one_line(why, 120)}
        return q

    apply_op(root, tid, op, by=by, closed_ok=lambda t: True, keep_revision=True)


RELEASE_KEEPER = "agent:release-keeper"  # merges a green release for the owner (review.tend_releases)
RELEASE_VIA = "release-keeper"
RELEASE_MERGED_LINE = "Merged for you (Settings: merge releases without my click): "


def merged_for_owner(root: Path, tid: str, qid: str, url: str, head: str, line: str, decision: dict) -> dict:
    """A release Merge card that review.tend_releases merged on GitHub for the owner: record it as answered
    (Merge) by the release keeper, only while the owner turned it on (`workflow.release_merge`) and only for a
    card made with `orch ask ... --merge --release` on exactly this pull request and commit. The history says
    who did it and why; the owner's own Merge click stays the default (R4.1: a role acting for the owner)."""
    if not config.release_merge_on(root):
        raise Refused("Releases merge only on your click here. Turn it on in Settings.")

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {called(ticket)} has no question {qid}. "
                f"See its questions with: orch ticket show {called(ticket)}"
            )
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered.")
        act = q.get("action")
        if not (isinstance(act, dict) and act.get("release") is True and act.get("merge") == url
                and act.get("head") == head):  # fmt: skip
            raise Refused(f"{qid} is not this release's Merge card.")
        q["answer"], q["answered_by"], q["via"] = "Merge", RELEASE_KEEPER, RELEASE_VIA
        q["answered_at"] = q["at"] = now()
        q["decision"] = dict(decision)
        _release_wait(root, tid, ticket, qid)
        add_history(ticket, RELEASE_KEEPER, RELEASE_MERGED_LINE + _one_line(line), RELEASE_VIA)
        history.created("answers", q)
        return q

    return apply_op(root, tid, op, by=RELEASE_KEEPER)[0]


# ------------------------------------------------------- plain fields (owner, due, note, done_when, summary)


# orch writes these itself
PROTECTED_FIELDS = (
    "title_auto",
    "plan_first",
    "epic",
    "release",
    "human_review",
    "pinned",
    "description",
    "description_by",
    "model",
    "kind",
)


def no_secret(root: Path, body, what: str) -> None:
    """R5.2: text a person or agent writes into a ticket runs the one scanner (secretscan) first; a hit
    refuses with the kind and the field, never the value, and nothing is written."""
    from orch import secretscan

    try:
        secretscan.refuse_if_secret_in(root, body, what, verb="saved")
    except Refused as e:
        if what != "ticket" or "could not" in str(e):  # a scan that could not run has no key to keep
            raise
        err = SecretInTicket(str(e), KEEP_AS_KEY)
        err.extra = {"code": "secret_in_ticket", "plain": str(e)}
        name = _keep_name(root, body)
        if (
            name
        ):  # the one value can be kept with one click (ORCH-3022): the name it would get, never the value
            err.extra["keep_name"] = name
        raise err from None


def _keep_name(root: Path, body) -> str | None:
    """The name Keep it as a key offers for this ticket text (keepkey.pick_name), or None. Never fails."""
    from orch import keepkey

    try:
        texts = {k: v for k, v in body.items() if isinstance(v, str)} if isinstance(body, dict) else {}
        return keepkey.pick_name(root, texts)
    except Exception:  # noqa: BLE001 - the offer is extra; the refusal stands without it
        return None


KEEP_AS_KEY = (
    "To give a helper a password or token, keep it as a key: save the ticket without it, then run "
    "orch secret add <name> --type token --ticket <ticket> and write [key <name>] in the note."
)


def clean_field(key: str, value):
    """Validate a plain field (None or empty clears it); returns the value to store."""
    if key in PROTECTED_FIELDS:
        raise Refused(f"{key} is written by orch itself (orch ticket title), not set like a field.")
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise Refused(f"{key} must be text.")
    v = value if key in ("note", "done_when") else value.strip()
    if key == "owner" and len(v) > 64:
        raise Refused("An owner is at most 64 characters.")
    if key == "note" and len(v) > 2000:
        raise Refused(
            f"A note is at most 2000 characters; this one has {len(v)}. Nothing was changed. "
            "Shorten it, or keep the full text as a file on the ticket: "
            "orch ticket attach <ticket> --name note.md < note.md"
        )
    if key == "done_when" and len(v) > 2000:
        raise Refused(
            f"The done criteria are at most 2000 characters; these have {len(v)}. Nothing was changed. "
            "Shorten them to one plain line and keep the details in the note."
        )
    if key == "summary" and len(v) > 200:
        raise Refused(
            f"A summary is at most 200 characters; this one has {len(v)}. Nothing was changed. "
            "Shorten it to one or two plain sentences; put the details in a step note "
            '(orch check note <ticket> <step> "<details>") or a file on the ticket.',
            hint='orch ticket summary <ticket> "<one or two plain sentences>"',
        )
    if key == "due":
        v = clean_due(v)
    return v


def _set_field(ticket: dict, key: str, value) -> None:
    v = clean_field(key, value)
    if v is None:
        ticket.pop(key, None)
    else:
        ticket[key] = v


def _edit_snip(value, limit: int = 200) -> str:
    """The old or new text of an edited field in one short line for the Activity (ORCH-185)."""
    text = " ".join(str(value or "").split())
    if not text:
        return "(empty)"
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def edit(
    root: Path,
    tid: str,
    title: str | None,
    by: str,
    fields: dict | None = None,
    if_revision: int | None = None,
) -> dict:
    """Rename and/or set owner, due, note, done_when (`fields`)."""
    if title is not None:
        title = title.strip()
        if not title or len(title) > 200:
            raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    fields = fields or {}
    for k, v in fields.items():
        clean_field(k, v)
    no_secret(
        root,
        {"title": title, **{k: v for k, v in fields.items() if isinstance(v, str)}},
        "ticket",
    )

    def op(ticket):
        if title is not None:
            before = ticket.get("title")
            if title != before:
                ticket.pop("title_auto", None)  # a person's (or anyone's) own title is final
            ticket["title"] = title
            # ORCH-240: the Activity shows what the title was and is now
            line = "Title changed"
            if title != before:
                line += f" (was: {_edit_snip(before)} | now: {_edit_snip(title)})"
            add_history(ticket, by, line)
        was = {k: ticket.get(k) for k in fields}
        for k, v in fields.items():
            _set_field(ticket, k, v)
        if fields:
            text = "Edited " + ", ".join(sorted(fields))
            # ORCH-240: owner and due keep their old and new value too
            if len(fields) == 1 and next(iter(fields)) in ("note", "done_when", "owner", "due"):
                k = next(iter(fields))
                text += f" (was: {_edit_snip(was[k])} | now: {_edit_snip(ticket.get(k))})"  # ORCH-185
            add_history(ticket, by, text)

    return apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


def set_release(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-37: mark a ticket as a release (the epics and tickets that ship together sit under it, put there
    with set_parent) or take the mark off. Its sub-tickets stay where they are either way."""
    me = load(root, tid)
    if bool(me.get("release")) == on:
        return me  # nothing changes: no write, no history line

    def op(ticket):
        if on:
            ticket["release"] = True
        else:
            ticket.pop("release", None)
        add_history(ticket, by, "Marked as a release" if on else "No longer a release")

    return apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


def human_review(ticket: dict) -> bool:
    """ORCH-424: the Human review needed switch. On unless a person turned it off (the field is False only
    then), so a ticket made before the switch existed counts as on. While it is on, the Auto Reviewer and Away
    mode leave the ticket alone (ownerpick.refuse_auto; owner 18 Nov). The plain Reviewer ignores it."""
    return ticket.get("human_review") is not False


HUMAN_REVIEW_ON = "I review the result: on"
HUMAN_REVIEW_OFF = "I review the result: off"


def set_human_review(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-424: turn the Human review needed switch on or off. Who may turn it off is checked by the caller
    (only a person: `orch ticket edit --human-review no`, the dashboard, a paired phone)."""
    me = load(root, tid)
    if human_review(me) == on and history.review_off_here(root, me) != on:
        return me  # nothing changes, also not whether it was said here: no write, no history line

    def op(ticket):
        if on:
            ticket.pop("human_review", None)
        else:
            ticket["human_review"] = False
            history.created("review_off", ticket)  # ORCH-5835: turned off on this computer
        add_history(ticket, by, HUMAN_REVIEW_ON if on else HUMAN_REVIEW_OFF)

    return apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


PRIORITIES = ("high", "normal", "low")  # ORCH-813: the order waiting tickets start in (then the oldest first)


def priority(ticket: dict) -> str:
    """ORCH-813: the ticket's priority, high, normal or low. No field means normal (older tickets too)."""
    p = ticket.get("priority")
    return p if p in PRIORITIES else "normal"


def set_priority(root: Path, tid: str, value: str, by: str, if_revision: int | None = None) -> dict:
    """ORCH-813: set the ticket's priority. Higher priority tickets start first when helpers wait for a free
    slot (runs_live.waiting_line). Normal is stored as no field."""
    if value not in PRIORITIES:
        raise Refused("The priority is high, normal or low.")
    me = load(root, tid)
    if priority(me) == value and (if_revision is None or me.get("revision") == if_revision):
        return me  # nothing changes: no write, no history line (a stale revision is still refused below)

    def op(ticket):
        if priority(ticket) == value:
            return
        if value == "normal":
            ticket.pop("priority", None)
        else:
            ticket["priority"] = value
        add_history(ticket, by, f"Priority: {value}")

    return apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


KEPT_OPEN_ON = "Kept open"
KEPT_OPEN_OFF = "No longer kept open"


def kept_open(ticket: dict) -> bool:
    """ORCH-2581: a ticket that stays open for good (a role kept by hand). The Tickets page shows it under
    Ongoing, beside the repeating tickets, not among the work. No field means off."""
    return ticket.get("kept_open") is True


def set_kept_open(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-2581: mark a ticket as kept open, or take the mark off. Off is stored as no field."""
    me = load(root, tid)
    if kept_open(me) == on and (if_revision is None or me.get("revision") == if_revision):
        return me  # nothing changes: no write, no history line (a stale revision is still refused below)

    def op(ticket):
        if kept_open(ticket) == on:
            return
        if on:
            ticket["kept_open"] = True
        else:
            ticket.pop("kept_open", None)
        add_history(ticket, by, KEPT_OPEN_ON if on else KEPT_OPEN_OFF)

    return apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


PINNED_ON = "Pinned"
PINNED_OFF = "Unpinned"


def pinned(ticket: dict) -> bool:
    """ORCH-6227: a ticket the person follows. It is listed with the pinned ones until it is unpinned, also
    after it is closed. A pin never changes how the ticket runs or who accepts its result. No field = off."""
    return ticket.get("pinned") is True


def set_pinned(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-6227: pin a ticket or unpin it, whatever its status. Off is stored as no field."""
    me = load(root, tid)
    if pinned(me) == on and (if_revision is None or me.get("revision") == if_revision):
        return me  # nothing changes: no write, no history line (a stale revision is still refused below)

    def op(ticket):
        if pinned(ticket) == on:
            return
        if on:
            ticket["pinned"] = True
        else:
            ticket.pop("pinned", None)
        add_history(ticket, by, PINNED_ON if on else PINNED_OFF)

    return apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


PARENT_DEPTH = 50  # a parent chain longer than this is broken data: never followed further


def set_parent(root: Path, tid: str, parent: str | None, by: str, if_revision: int | None = None) -> dict:
    """ORCH-156: put a ticket that already exists under another one (an epic, a release) or take it out
    (`parent` None or empty). Refused: itself, a ticket that does not exist, or one of its own sub-tickets
    (a loop). One history line on the ticket and one on each parent it joins or leaves. One move at a time
    in the workspace: two at once (A under B, B under A) each passed the loop check (ORCH-3725)."""
    with locked(root, "parents", wait=15.0):
        return _set_parent(root, tid, parent, by, if_revision)


def _set_parent(root: Path, tid: str, parent: str | None, by: str, if_revision: int | None) -> dict:
    me = load(root, tid)
    new = None
    if isinstance(parent, str) and parent.strip():
        if parent.strip() in (me["id"], me.get("key")):
            raise Refused("A ticket cannot be part of itself.")
        new = load(root, parent.strip())
        by_id = {t["id"]: t for t in list_all(root)}
        seen, cur = set(), new
        while cur is not None and cur["id"] not in seen and len(seen) < PARENT_DEPTH:
            if cur["id"] == me["id"]:
                raise Refused(
                    f"{_parent_words(new)} is inside this ticket already, so it cannot hold this ticket."
                )
            seen.add(cur["id"])
            cur = by_id.get(str(cur.get("parent") or ""))
    old_id = me.get("parent")
    if (new["id"] if new else None) == (old_id or None):
        return me  # nothing changes: no write, no history line
    join = None
    if new is not None:  # ORCH-4222: a sub-ticket is always in its parent's space
        from orch import spaces

        join = spaces.check_new_parent(me, new)
    try:
        old = load(root, old_id) if old_id else None
    except (Refused, OSError, ValueError):
        old = None  # a parent that is gone: taking the ticket out still works

    def op(ticket):
        if new is None:
            ticket.pop("parent", None)
            add_history(ticket, by, "Taken out of " + (_parent_words(old) if old else str(old_id)))
        else:
            ticket["parent"] = new["id"]
            add_history(ticket, by, "Put under " + _parent_words(new))

    t = apply_op(root, tid, op, if_revision=if_revision, by=by)[0]
    if join:  # it joins the parent's space, with its own sub-tickets
        from orch import spaces

        sp_words = spaces.join_words(root, join)
        for kid in spaces.family_ids(root, tid):
            spaces.set_space_of(root, kid, join, by, f"Added to the space {sp_words} with its parent")
        t = load(root, tid)
    me_words = _parent_words(t)
    for other, words in ((old, f"{me_words} moved out"), (new, f"{me_words} added")):
        if other is None:
            continue
        try:  # the parent's line is a courtesy: the ticket itself is already saved
            apply_op(root, other["id"], lambda p, w=words: add_history(p, by, w), by=by)
        except (Refused, OSError, ValueError):
            pass
    if old is not None:  # ORCH-5011: its last open sub-ticket left: an epic that waited for them goes on
        kids_finished(root, old["id"])
    return t


LANE_RE = re.compile(r"^[a-z][a-z_]{0,23}$")
MAX_ORDER = 500


def set_lane_order(root: Path, lane: str, ids: list[str], by: str) -> list[dict]:
    """ORCH-156: the order of the tickets inside one board lane (To do, Backlog ...), first to last. Each
    listed ticket keeps {lane, n}; the board uses it only while the ticket is still in that lane, so a ticket
    that moves on needs no clean-up. Only tickets whose place changed are written (no history line: the order
    is how the board shows them, not news about the work). Returns the tickets that changed."""
    if not isinstance(lane, str) or not LANE_RE.match(lane):
        raise Refused("A lane is a short name such as todo or backlog.")
    if not ids:
        raise Refused("Name the tickets of the lane, first to last.")
    if len(ids) > MAX_ORDER:
        raise Refused(f"At most {MAX_ORDER} tickets can be put in order at once.")
    if len(set(ids)) != len(ids):
        raise Refused("A ticket is named twice; name each ticket once.")
    now_at = [load(root, tid).get("lane_order") for tid in ids]  # every ticket exists before any write
    changed = []
    for n, (tid, was) in enumerate(zip(ids, now_at, strict=True), start=1):
        want = {"lane": lane, "n": n}
        if was != want:
            changed.append(apply_op(root, tid, lambda t, w=want: t.__setitem__("lane_order", w), by=by)[0])
    return changed


LONG_NOTE = (
    "The full text is attached as note.md. Read it, then give this ticket a short title and description."
)
PLACEHOLDER_TITLE = 80  # characters of a person's text kept as the title until the agent writes one


_TITLE_ABBR = re.compile(
    r"(?:^|\s)(?:e\.\s?g\.|i\.\s?e\.|etc\.|z\.\s?B\.|d\.\s?h\.|u\.\s?a\.|bzw\.|vs\.|ca\.|approx\.)$", re.I
)


_TITLE_TAIL = re.compile(  # a cut never ends on a small word
    r"\s(?:and|or|but|then|for|to|of|the|a|an|with|in|on|at|by|like|und|oder|dann|für|mit|der|die|das|zu)$",
    re.I,
)


def cut_title(line: str, limit: int = PLACEHOLDER_TITLE) -> str:
    """ORCH-62: a line longer than `limit` is cut at a whole word, never right after an abbreviation such as
    "e.g." (it read like the end of a sentence), and ends with "…" so it reads as cut. The dashboard's New
    ticket dialog cuts the same way (ticketTextTitle)."""
    if len(line) <= limit:
        return line
    cut = line[: limit - 1]
    space = cut.rfind(" ")
    if line[limit - 1] != " " and space > limit / 2:
        cut = cut[:space]
    prev = None
    while prev != cut:
        prev = cut
        cut = re.sub(r"[\s,;:.\-–—(]+$", "", _TITLE_ABBR.sub("", cut))
        if len(cut) > limit / 2:
            cut = _TITLE_TAIL.sub("", cut)
    return (cut or line[: limit - 1].strip()) + "…"


def placeholder_title(text: str) -> str:
    """The first words of what a person wrote, on one line: the title until the agent writes the real one."""
    first = next((x for x in clean_untrusted(str(text), 4000).splitlines() if x.strip()), "")
    return cut_title(" ".join(first.split())).strip() or "New ticket"


def needs_agent_title(text: str) -> bool:
    """Short one-line text is its own title. A long or multi-line text gets a title from the agent."""
    lines = [x for x in clean_untrusted(str(text), 100000).splitlines() if x.strip()]
    return (
        len(lines) > 1
        or len(" ".join(lines[0].split()) if lines else "") > PLACEHOLDER_TITLE
        or len(text) > LONG_TEXT
    )


def create_from_input(
    root: Path,
    text: str,
    by: str,
    parent: str | None = None,
    fields: dict | None = None,
    ext: dict[str, dict] | None = None,
    human_review: bool | None = None,
) -> dict:
    """THE way a ticket is made from what a person wrote or said (dashboard paste box, phone text, Open
    agent): the title is the first words (a placeholder, flag `title_auto`, when the text is long or has
    several lines)
    and the agent writes the real title and the description first (runs.fresh_prompt, `orch ticket title`)."""
    return create(
        root,
        placeholder_title(text),
        by,
        parent,
        ext,
        fields,
        title_auto=needs_agent_title(text),
        human_review=human_review,
    )


def set_auto_title(root: Path, tid: str, title: str, by: str, description: str | None = None) -> dict:
    """The agent's real title (and its description, in its own field) for a placeholder ticket.
    Refused when a person set the title (or it was never a placeholder): a person's title is never
    overwritten."""
    title = title.strip()
    if not title or len(title) > 200:
        raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    if description is not None:
        clean_field("note", description)  # the same plain-text rules and 2000 characters
    no_secret(root, {"title": title, "description": description}, "ticket")  # R5.2, as tidy

    def op(ticket):
        if not ticket.get("title_auto"):
            raise Refused("This title was set by a person (or already written). It is left as it is.")
        ticket["title"] = title
        ticket.pop("title_auto", None)
        add_history(ticket, by, "Title written")
        if description:
            # The description is the agent's own field: it is never merged into the person's note (the
            # note is shown and sent to the agent as "the person's words"). Only the placeholder note goes.
            ticket["description"] = description
            ticket["description_by"] = by[:100]
            if ticket.get("note") == LONG_NOTE:
                ticket.pop("note", None)
            add_history(ticket, by, f"Description written by {by[:100]}")

    return apply_op(root, tid, op, by=by)[0]


TIDY_LINE = "Title tidied from: "
TIDY_KEPT = "Ticket tidied: the title stays"


def tidied(root: Path, ticket: dict) -> bool:
    lines = history.lines(root, ticket)
    # An unverified (synced) line shows with a display prefix; the stored text is what marks "tidied".
    texts = (str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED) for h in lines)
    return any(t.startswith((TIDY_LINE, "Ticket tidied")) for t in texts)


# Prepare on Save without starting (ORCH-738, draft ORCH-730 section 3): a prepare-only helper run fills the
# ticket and stops; the ticket stays in Backlog. `prepare` on the ticket says where that stands.
PREPARE_STATES = ("waiting", "preparing", "prepared", "not_prepared")
PREPARED_LINE = "Prepared: title, description, done-when, estimate and suggested steps"
NOT_PREPARED = "Not prepared yet"


def set_prepare(
    root: Path,
    tid: str,
    state: str,
    by: str,
    why: str | None = None,
    run: str | None = None,
    line: str | None = None,
    signin: bool = False,
) -> bool:
    """Write where the prepare run stands. signin (state waiting): it waits for the helper's sign-in, not
    for a free helper (ORCH-3774); renew.go_on prepares it once the sign-in works. Prepared and Not
    prepared yet get one history line. Only a ticket still in Backlog changes: one a person or a helper
    moved on meanwhile keeps its newer state, and an older run's result never overwrites a newer run's.
    Returns True when written."""
    if state not in PREPARE_STATES:
        raise ValueError(state)

    def op(ticket):
        if hidden_kind(ticket) or ticket.get("status") != "open":
            return NO_WRITE
        cur = ticket.get("prepare") if isinstance(ticket.get("prepare"), dict) else {}
        if run and cur.get("run") and cur["run"] != run and state in ("prepared", "not_prepared"):
            return NO_WRITE
        rec: dict = {"state": state, "at": now()}
        if run:
            rec["run"] = run
        if why:
            rec["why"] = " ".join(str(why).split())[:200]
        if signin and state == "waiting":
            if cur.get("state") == "waiting" and cur.get("signin") is True:
                return NO_WRITE  # said once
            rec["signin"] = True
        if state == "prepared":  # what Prepare left, so Start can tell what changed since (ORCH-739)
            rec["seen"] = _prepare_seen(root, ticket)
        ticket["prepare"] = rec
        if rec.get("signin"):
            history.created("waits", rec)  # ORCH-5298: it waits for the sign-in, set on this computer
        if state == "prepared":
            add_history(ticket, by, PREPARED_LINE)
        elif state == "not_prepared":
            add_history(ticket, by, f"{NOT_PREPARED}: {rec['why']}" if why else NOT_PREPARED)
        elif line:  # waiting or preparing: a line for the Activity, written with the note
            add_history(ticket, by, line)
        return True

    # waiting and preparing are a background note (with at most the line saying so): the revision stays, so a
    # person who opens the ticket right after Save can still change it (their later edit wins)
    quiet = state in ("waiting", "preparing")
    try:
        return apply_op(root, tid, op, by=SYSTEM, keep_revision=quiet)[1] is True
    except (Refused, FileNotFoundError):
        if ticket_path(root, tid).exists():
            raise
        return False


_PREPARE_FIELDS = (
    ("title", "Title"),
    ("note", "The person's note"),
    ("description", "Description"),
    ("done_when", "Done when"),
    ("due", "Due date"),
    ("owner", "Owner"),
)
_SEEN_FILES_MAX = 200
# lines that only say the work started (the Start itself), not something the helper must react to
_START_NOISE = re.compile(r"^(Status \S+ -> \S+|\S+( \S+)? started|" + re.escape(PREPARED_LINE) + r")$")


def _artifact_names(root: Path, tid: str) -> list[str]:
    """The files in the ticket's artifacts folder (relative names, sorted, capped); [] when there is none.
    Read only: never creates the folder, never follows a link."""
    d = artifacts_path(root, tid)
    try:
        if d.is_symlink() or not d.is_dir():
            return []
        names = sorted(
            p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file() and not p.is_symlink()
        )
    except OSError:
        return []
    return names[:_SEEN_FILES_MAX]


def _prepare_seen(root: Path, ticket: dict) -> dict:
    """The ticket as Prepare left it: its fields, its steps and its files (ORCH-739)."""
    seen: dict = {k: ticket.get(k) for k, _ in _PREPARE_FIELDS if ticket.get(k) not in (None, "")}
    seen["checks"] = {
        str(c.get("id")): str(c.get("text") or "")
        for c in ticket.get("checklist") or []
        if isinstance(c, dict) and c.get("id")
    }
    seen["files"] = _artifact_names(root, ticket["id"])
    seen["lines"] = history.length(ticket)  # lines from here on came after Prepare
    return seen


def _short(v: object, n: int = 300) -> str:
    s = " ".join(str(v).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def changed_since_prepare(root: Path, ticket: dict, agent: str | None = None) -> list[str] | None:
    """What changed on a prepared ticket since Prepare ended, one plain line each: a field a person edited,
    steps added, removed or reworded, new files, and what others wrote on the ticket since (answers,
    messages). [] = nothing changed; None = the ticket was never marked Prepared (no record to compare).
    agent: the helper's own label (agent:<name>), whose own lines are left out."""
    p = ticket.get("prepare") if isinstance(ticket.get("prepare"), dict) else {}
    seen = p.get("seen") if p.get("state") == "prepared" else None
    if not isinstance(seen, dict):
        return None
    out: list[str] = []
    for key, label in _PREPARE_FIELDS:
        old, new = seen.get(key), ticket.get(key)
        if old in (None, "") and new in (None, ""):
            continue
        if old == new:
            continue
        if old in (None, ""):
            out.append(f"{label} added: {_short(new)}")
        elif new in (None, ""):
            out.append(f"{label} removed (was: {_short(old)})")
        else:
            out.append(f"{label} changed from: {_short(old)} | to: {_short(new)}")
    old_checks = seen.get("checks") if isinstance(seen.get("checks"), dict) else {}
    now_checks = {
        str(c.get("id")): c for c in ticket.get("checklist") or [] if isinstance(c, dict) and c.get("id")
    }
    for cid, c in now_checks.items():
        text = str(c.get("text") or "")
        if cid not in old_checks:
            out.append(f"Step added: {cid} {_short(text, 200)}")
        elif old_checks[cid] != text:
            out.append(f"Step {cid} reworded from: {_short(old_checks[cid], 200)} | to: {_short(text, 200)}")
    for cid, text in old_checks.items():
        if cid not in now_checks:
            out.append(f"Step removed: {cid} {_short(text, 200)}")
    old_files = set(seen.get("files") or [])
    new_files = [f for f in _artifact_names(root, ticket["id"]) if f not in old_files]
    if new_files:
        shown = ", ".join(_short(f, 200) for f in new_files[:20])  # a name is one plain line, never more
        out.append("New files: " + shown + (" …" if len(new_files) > 20 else ""))
    lines = history.lines(root, ticket)
    start = seen.get("lines")
    if not isinstance(start, int) or isinstance(start, bool) or not 0 <= start <= len(lines):
        since = str(p.get("at") or "")  # no position kept (or the history was cut): by time, strictly after
        lines = [h for h in lines if isinstance(h, dict) and str(h.get("at") or "") > since]
    else:
        lines = lines[start:]
    said = []
    for h in lines:
        if not isinstance(h, dict):
            continue
        by, text = str(h.get("by") or "?"), str(h.get("text") or "")
        if (agent and by == agent) or by in (SYSTEM, "orch") or _START_NOISE.match(text):
            continue
        said.append(f"{by}: {_short(text)}")
    if said:
        out.append("Written on the ticket since:\n" + "\n".join(f"  - {s}" for s in said[-10:]))
    return out


def worked_since_prepare(root: Path, ticket: dict, agent: str | None) -> bool:
    """True once the helper (agent:<name>) wrote on the ticket after Prepare ended: the first Start after
    Prepare is over, so later runs are not told again that preparing ended or what changed (ORCH-739)."""
    p = ticket.get("prepare") if isinstance(ticket.get("prepare"), dict) else {}
    if not agent or not p.get("state"):
        return False
    lines = history.lines(root, ticket)
    seen = p.get("seen") if isinstance(p.get("seen"), dict) else {}
    start = seen.get("lines")
    if isinstance(start, int) and not isinstance(start, bool) and 0 <= start <= len(lines):
        after = lines[start:]
    else:  # Not prepared yet (no position kept): by time, strictly after
        since = str(p.get("at") or "")
        after = [h for h in lines if isinstance(h, dict) and str(h.get("at") or "") > since]
    since = str(p.get("at") or "")
    checklist = history.shown_ticket(root, ticket).get("checklist") or []  # who marked a step, as proven
    if any(  # a helper started or finished a step since Prepare ended (starting one writes no history line;
        # Prepare itself starts and finishes none, so the same second counts); a person's tick is a change
        isinstance(c, dict)
        and (c.get("state") == "doing" or c.get("done"))
        and not str(c.get("by") or "").startswith("human:")
        and str(c.get("at") or "") >= since
        for c in checklist
    ):
        return True
    return any(
        isinstance(h, dict)
        and h.get("by") == agent
        and not _START_NOISE.match(str(h.get("text") or ""))
        and not str(h.get("text") or "").startswith(NOT_PREPARED)
        for h in after
    )


def prepare_state(root: Path, ticket: dict) -> dict | None:
    """Where Prepare stands for a reader ({"state", "words", "why"?}), or None when it never ran. A ticket in
    Backlog still marked preparing or waiting whose run is gone and that waits in no line was left by a run
    that died: it reads Not prepared yet (Prepare fails quietly; Start still works)."""
    p = ticket.get("prepare")
    if not isinstance(p, dict) or p.get("state") not in PREPARE_STATES:
        return None
    state, why = p["state"], p.get("why")
    if state in ("waiting", "preparing", "not_prepared") and ticket.get("status") != "open":
        return None  # a person started the work meanwhile: Prepare is over, nothing to show
    if state == "waiting" and p.get("signin") is True and why:  # ORCH-3774: no run and no line, on purpose
        return {"state": state, "words": str(why), "signin": True}
    if state in ("waiting", "preparing"):
        from orch import runs, runs_live

        try:
            gone = not runs.snapshot(root, ticket["id"]).held and ticket["id"] not in {
                t for t, _ in runs_live.waiting_line(root)
            }
        except Exception:  # noqa: BLE001 - a reader never fails on this
            gone = False
        if gone:
            state, why = "not_prepared", "the helper stopped"
    words = {
        "waiting": "Waits in line to be prepared",
        "preparing": "Preparing",
        "prepared": "Prepared",
        "not_prepared": NOT_PREPARED,
    }[state]
    return {"state": state, "words": words, **({"why": why} if why else {})}


def _minutes_words(m: int) -> str:
    return (f"{m // 60} h" + (f" {m % 60} min" if m % 60 else "")) if m >= 60 else f"{m} min"


def _ok_minutes(m: object) -> bool:
    return isinstance(m, int) and not isinstance(m, bool) and m > 0


def _ok_cost(c: object) -> bool:
    return isinstance(c, int | float) and not isinstance(c, bool) and c >= 0


def estimate_words(est: object) -> str:
    """ "about 45 min · $2.00" for a stored estimate, "about 30-60 min · $2.00-$5.00" for a range (ORCH-740);
    "" for none."""
    if not isinstance(est, dict):
        return ""
    m, cost = est.get("minutes"), est.get("cost")
    lo_m, lo_c = est.get("minutes_low"), est.get("cost_low")
    parts = []
    if _ok_minutes(m):
        if _ok_minutes(lo_m) and lo_m < m:
            parts.append(f"{lo_m}-{m} min" if m < 120 else f"{_minutes_words(lo_m)} - {_minutes_words(m)}")
        else:
            parts.append(_minutes_words(m))
    if _ok_cost(cost):
        parts.append(f"${lo_c:,.2f}-${cost:,.2f}" if _ok_cost(lo_c) and lo_c < cost else f"${cost:,.2f}")
    return "about " + " · ".join(parts) if parts else ""


def parse_range(text: object, kind: str):
    """ "45" -> 45, "30-60" -> (30, 60) for --estimate-minutes / --estimate-cost (ORCH-740: an estimate is a
    range). Minutes are whole numbers, dollars may have cents. None stays None."""
    if text is None or isinstance(text, int | float | tuple):
        return text
    s = str(text).strip().replace("$", "").replace(" ", "").replace("–", "-")
    num = r"\d+" if kind == "minutes" else r"\d*\.?\d+"
    m = re.fullmatch(rf"({num})(?:-({num}))?", s)
    if not m:
        what = "whole minutes" if kind == "minutes" else "dollars"
        raise Refused(f"Give the estimate in {what}, one number (45) or a range (30-60).")
    conv = int if kind == "minutes" else float
    lo = conv(m.group(1))
    if m.group(2) is None:
        return lo
    hi = conv(m.group(2))
    if hi < lo:
        raise Refused("A range starts with the smaller number: 30-60, not 60-30.")
    return lo if hi == lo else (lo, hi)


def _estimate(minutes: object, cost: object) -> dict | None:
    """ORCH-189: the helper's own estimate from its first run (helper minutes, dollars at list price).
    Either may be a (low, high) range (ORCH-740): stored as minutes/cost = the high end, so every older
    reader keeps a number, and minutes_low/cost_low = the low end."""
    if minutes is None and cost is None:
        return None
    out: dict = {}
    for name, value in (("minutes", minutes), ("cost", cost)):
        if value is None:
            continue
        lo, hi = value if isinstance(value, tuple) else (None, value)
        for v in (lo, hi):
            if v is None:
                continue
            if name == "minutes" and (not isinstance(v, int) or isinstance(v, bool) or not 0 < v <= 100_000):
                raise Refused("An estimate needs whole minutes between 1 and 100000.")
            if name == "cost" and (
                not isinstance(v, int | float) or isinstance(v, bool) or not 0 <= v <= 100_000
            ):
                raise Refused("An estimated cost needs dollars between 0 and 100000.")
        if lo is not None and lo > hi:
            raise Refused("A range starts with the smaller number: 30-60, not 60-30.")
        out[name] = hi if name == "minutes" else round(float(hi), 2)
        if lo is not None and lo != hi:
            out[f"{name}_low"] = lo if name == "minutes" else round(float(lo), 2)
    return out


# ORCH-645 (owner 18 Nov): what kind of work a ticket is. The tidy helper sets it; the Reviewer accepts work
# by itself only for the kinds the workspace lists (workflow.reviewer_kinds), never a draft.
KINDS = {
    "bug": "Bug",
    "small_bug": "Small bug",
    "feature": "New feature",
    "small_feature": "Small feature",
    "draft": "Draft or design",
    "other": "Other",
}


def clean_kind(name) -> str:
    name = str(name or "").strip().lower().replace(" ", "_").replace("-", "_")
    if name not in KINDS:
        raise Refused("Pick a kind: " + ", ".join(KINDS) + ".")
    return name


def kind(ticket: dict) -> str | None:
    """The ticket's kind, or None (not set yet, or a value orch does not know)."""
    k = ticket.get("kind") if isinstance(ticket, dict) else None
    name = k.get("name") if isinstance(k, dict) else None
    return name if name in KINDS else None


# ORCH-3548: a draft ticket that goes to Review or waiting with no card for the person. Warned, never
# refused: a small look fix of kind draft still goes through.
PICK_CARD_KINDS = ("draft", "choice", "plan")
DRAFT_NO_CARD = (
    "This draft ticket has no card for the person: put the drafts or options on one card, "
    'orch ask <id> "<question>" --choose "<title>" --option "A=<name>:artifacts/<a>.png" '
    '--option "B=<name>:artifacts/<b>.png" --suggest A --then "<what you build after the pick>" '
    '(one way only: --draft "<title>" --before F --after F).'
)


def draft_without_card(ticket: dict) -> bool:
    """A ticket of kind draft with no draft, choice or plan card, open or answered (a card taken back does
    not count)."""
    if kind(ticket) != "draft":
        return False
    return not any(
        isinstance(q.get("card"), dict)
        and q["card"].get("kind") in PICK_CARD_KINDS
        and q.get("taken_back") is None
        for q in ticket.get("questions") or []
    )


def kind_by_person(ticket: dict) -> bool:
    k = ticket.get("kind")
    return kind(ticket) is not None and str(k.get("by") or "").startswith("human:")


def _set_wrong_by_helper(ticket: dict) -> bool:
    """ORCH-4726: "draft" that a helper set itself and nothing was built on yet: no draft, choice or plan card
    ever went to the person (one taken back counts too). A draft the person was shown stays theirs."""
    return str((ticket.get("kind") or {}).get("by") or "").startswith("agent:") and not any(
        isinstance(q.get("card"), dict) and q["card"].get("kind") in PICK_CARD_KINDS
        for q in ticket.get("questions") or []
    )


def _asked_kind(q: dict) -> str | None:
    """The kind a question asks to change the ticket to, in the exact words _put_kind tells helpers."""
    m = re.fullmatch(r"Change the kind to (.+?)\??", str(q.get("text") or "").strip(), re.IGNORECASE)
    return next((k for k, label in KINDS.items() if m and label.casefold() == m[1].casefold()), None)


def _kind_yes(root: Path, ticket: dict, q: dict, ans: str) -> str | None:
    """The kind a person's yes sets: only the exact question _put_kind tells helpers to ask, with a yes
    option, and only while the kind is still the one it was when the question was asked (ORCH-4726)."""
    name = _asked_kind(q)
    yeses = [
        o.strip().casefold()
        for o in q.get("options") or []
        if isinstance(o, str) and _YES.fullmatch(o.strip())
    ]
    if name is None or not yeses or ans.strip().casefold() not in {*yeses, "yes"}:
        return None
    lines = [
        str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED) for h in history.lines(root, ticket)
    ]
    asked = next(
        (i for i, x in enumerate(lines) if re.match(rf"Asked {re.escape(str(q.get('id')))}\b", x)), None
    )
    if asked is None or any(x.startswith("Kind: ") for x in lines[asked:]):
        return None
    return name


def _put_kind(ticket: dict, name: str, by: str, *, said_yes: bool = False) -> bool:
    """Set the kind (a history line); False when it already is that. A person's kind stays: only a person
    changes it. said_yes: the person just answered yes to the question for it."""
    if kind(ticket) == name:
        return False
    old = kind(ticket)
    person = said_yes or is_person(by)
    ask = (
        f'Ask instead: orch ask {ticket.get("id", "<id>")} "Change the kind to {KINDS[name]}?" '
        "--option yes --option no --recommend yes"
    )
    if not person:
        if kind_by_person(ticket):
            raise Refused(f"A person set this ticket's kind ({KINDS[old]}); only a person changes it. {ask}")
        # a helper never turns a draft the person was shown into work the Reviewer may accept
        if old == "draft" and not _set_wrong_by_helper(ticket):
            raise Refused(f"Only a person moves a ticket out of Draft or design. {ask}")
        if ticket.get("status") in ("review", "done", "dropped"):
            raise Refused(f"The work is finished: only a person changes its kind now. {ask}")
        if by.startswith(
            "human:"
        ):  # --by human:... from inside a helper: stored as the helper (never a lock)
            by = "agent:" + str(agent_tool() or "helper")
    ticket["kind"] = {"name": name, "by": by[:100]}
    add_history(ticket, by, f"Kind: {KINDS[name]}" + (f" (was: {KINDS[old]})" if old else ""))
    return True


def set_kind(root: Path, tid: str, name: str, by: str) -> dict:
    """`orch ticket kind`: change what kind of work the ticket is."""
    name = clean_kind(name)

    def op(ticket):
        if not _put_kind(ticket, name, by):
            raise Refused(f"This ticket already is: {KINDS[name]}.")

    return apply_op(root, tid, op, by=by)[0]


def tidy(
    root: Path,
    tid: str,
    title: str,
    by: str,
    fields: dict | None = None,
    description: str | None = None,
    estimate: dict | None = None,
    extra: dict | None = None,
    kind_name: str | None = None,
) -> dict:
    """Tidy a new ticket when work starts, without asking: a short clear title (the person's own words stay in
    the history: "Title tidied from: ...") and owner / due / done_when,
    filled only where still empty, and the agent's description (what and why, its own field, never the
    person's note) when there is none yet, and the helper's time and cost estimate (ORCH-189: made in the same
    first run, shown on the ticket) when there is none yet. Once; later only extra may still be added.
    extra (Prepare, ORCH-740), each filled only while empty: asked_by (who asked for the work, e.g. the sender
    of the email), maybe_same (a ticket that looks like the same work: shown, never merged) and needs_ok (what
    the plan will need the person's OK for)."""
    title = title.strip()
    est = _estimate((estimate or {}).get("minutes"), (estimate or {}).get("cost"))
    if not title or len(title) > 200:
        raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    description = (description or "").strip() or None
    if description is not None:
        clean_field("note", description)  # the same plain-text rules and 2000 characters
    fields = {k: v for k, v in (fields or {}).items() if k in ("owner", "due", "done_when") and v}
    for k, v in fields.items():
        clean_field(k, v)
    no_secret(root, {"title": title, "description": description, **fields}, "ticket")
    more = _prepare_fields(root, tid, extra or {})
    kind_name = clean_kind(kind_name) if kind_name else None

    def op(ticket):
        if tidied(root, ticket):
            # Once tidied, only the Prepare fields (a related ticket found later) may still be added.
            if not more or fields or description or est or kind_name:
                raise Refused(
                    "This ticket was already tidied. Only --maybe-same, --asked-by and --needs-ok "
                    "can still be added; leave everything else out."
                )
            added = [k for k in PREPARE_FIELDS if k in more and not ticket.get(k)]
            for k in added:
                ticket[k] = more[k]
                add_history(ticket, by, PREPARE_FIELDS[k] + ": " + _field_words(root, k, more[k]))
            if not added:
                add_history(ticket, by, "Ticket tidied: nothing to change")
            return
        old = str(ticket.get("title") or "")
        was_auto = bool(ticket.get("title_auto"))
        edited = any(  # someone renamed it after it was created: that title is theirs, tidy leaves it
            re.fullmatch(
                r"Title changed(?: \(was: .* \| now: .*\))?",
                str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED),
                re.DOTALL,
            )
            for h in history.lines(root, ticket)
        )
        if title != old and not edited:
            ticket["title"] = title
            ticket.pop("title_auto", None)
            add_history(ticket, by, TIDY_LINE + old[:200])
        elif was_auto and not edited:  # the helper kept the placeholder's words: now they are its title
            ticket.pop("title_auto", None)
        filled = [k for k in sorted(fields) if not ticket.get(k)]
        for k in filled:
            _set_field(ticket, k, fields[k])
        if filled:
            add_history(ticket, by, "Details filled in: " + ", ".join(filled))
        wrote = bool(description and not ticket.get("description"))
        if wrote:
            ticket["description"] = description
            ticket["description_by"] = by[:100]
            if was_auto and ticket.get("note") == LONG_NOTE:  # only the placeholder note goes (as `title`)
                ticket.pop("note", None)
            add_history(ticket, by, f"Description written by {by[:100]}")
        estimated = bool(est and not ticket.get("estimate"))
        if estimated:
            ticket["estimate"] = {**est, "by": by[:100], "at": now()}
            add_history(ticket, by, "Estimate: " + estimate_words(est))
        added = [k for k in PREPARE_FIELDS if k in more and not ticket.get(k)]
        for k in added:
            ticket[k] = more[k]
            add_history(ticket, by, PREPARE_FIELDS[k] + ": " + _field_words(root, k, more[k]))
        kinded = bool(kind_name and not kind(ticket) and _put_kind(ticket, kind_name, by))
        if title == old or edited:
            # no "Title tidied from" line: this line is then what marks the ticket as tidied (tidied()), or
            # every later start is told to tidy it again and a second tidy renames it
            some = filled or wrote or estimated or added or kinded
            add_history(ticket, by, TIDY_KEPT if some else "Ticket tidied: nothing to change")

    return apply_op(root, tid, op, by=by)[0]


# Prepare (ORCH-740, accepted draft ORCH-730 2a/2b): what the helper fills besides tidy's fields.
PREPARE_FIELDS = {"asked_by": "Asked by", "maybe_same": "Maybe the same as", "needs_ok": "Needs your OK for"}
PREPARED_PREFIX = "Prepared:"
FOUND_MAX_SOURCES = 20
FOUND_MAX_FACTS = 10
# One limit each for the fields of What I found; orch.limits names them next to the command (ORCH-3557)
EVIDENCE_SUMMARY_MAX = 200  # one line on a finished step (`orch check done --summary`)
FOUND_NAME_MAX, FOUND_LINK_MAX, FOUND_LINES_MAX, FOUND_WHY_MAX, FOUND_FACT_MAX = 120, 500, 300, 200, 300


def _plain(value: object, what: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Refused(f"{what} must be text.")
    v = " ".join(value.split())
    if len(v) > limit:
        raise Refused(f"{what} is at most {limit} characters; this one has {len(v)}. Shorten it.")
    return v


def _prepare_fields(root: Path, tid: str, extra: dict) -> dict:
    """Check tidy's Prepare fields before anything is written: plain text with limits, maybe_same a real
    ticket other than this one (open or closed), no secret in any of them (R5.2)."""
    out: dict = {}
    if extra.get("asked_by"):
        out["asked_by"] = _plain(extra["asked_by"], "Asked by", 100)
    if extra.get("needs_ok"):
        out["needs_ok"] = _plain(extra["needs_ok"], "Needs your OK for", 300)
    if extra.get("maybe_same"):
        ref = str(extra["maybe_same"]).strip()
        try:
            other = load(root, resolve(root, ref))["id"]
        except (Refused, OSError, ValueError, KeyError):
            raise Refused(
                f"No ticket {ref} here: name an existing ticket for --maybe-same (orch ticket list)."
            ) from None
        if other == resolve(root, tid):
            raise Refused("A ticket cannot be the same as itself: leave --maybe-same out.")
        out["maybe_same"] = other
    if out:
        from orch import secretscan

        secretscan.refuse_if_secret_in(root, {k: v for k, v in out.items()}, "ticket", verb="saved")
    return out


def _field_words(root: Path, key: str, value: str) -> str:
    if key == "maybe_same":
        with contextlib.suppress(Exception):
            o = load(root, value)
            return f"{o.get('key') or value} {o.get('title', '')}".strip()
    return value


def _found_text(value: object, what: str, limit: int, *, optional: bool = False) -> str | None:
    if optional and (value is None or (isinstance(value, str) and not value.strip())):
        return None
    return _plain(value, what, limit)


def clean_found(data: object) -> dict:
    """The "What I found" part (ORCH-740) as a helper gives it, checked whole before anything is written:
    {"sources": [{"name", "link"?, "lines"} or {"name", "link"?, "could_not_open": "<why>"}], "facts": [...]}.
    Returns the stored shape (sources with opened true/false)."""
    if not isinstance(data, dict):
        raise Refused('What I found must be a JSON object: {"sources": [...], "facts": [...]}.')
    unknown = sorted(set(data) - {"sources", "facts"})
    if unknown:
        raise Refused(f"What I found takes only sources and facts, not {', '.join(unknown)}.")
    sources, facts = data.get("sources") or [], data.get("facts") or []
    if not isinstance(sources, list) or not isinstance(facts, list):
        raise Refused("sources and facts must be lists.")
    if not sources:
        raise Refused(
            "What I found needs at least one source: every link, file or message the ticket points to, "
            "read or not."
        )
    if len(sources) > FOUND_MAX_SOURCES:
        raise Refused(f"What I found keeps at most {FOUND_MAX_SOURCES} sources; this has {len(sources)}.")
    if len(facts) > FOUND_MAX_FACTS:
        raise Refused(f"What I found keeps at most {FOUND_MAX_FACTS} key facts; this has {len(facts)}.")
    out_sources = []
    for i, src in enumerate(sources, 1):
        if not isinstance(src, dict):
            raise Refused(f"Source {i} must be an object with name and lines (or could_not_open).")
        bad = sorted(set(src) - {"name", "link", "lines", "could_not_open"})
        if bad:
            raise Refused(f"Source {i} takes name, link, lines or could_not_open, not {', '.join(bad)}.")
        rec: dict = {"name": _plain(src.get("name"), f"Source {i} name", FOUND_NAME_MAX)}
        link = _found_text(src.get("link"), f"Source {i} link", FOUND_LINK_MAX, optional=True)
        if link:
            rec["link"] = link
        why = _found_text(
            src.get("could_not_open"), f"Source {i} could_not_open", FOUND_WHY_MAX, optional=True
        )
        lines = _found_text(src.get("lines"), f"Source {i} lines", FOUND_LINES_MAX, optional=True)
        if why and lines:
            raise Refused(f"Source {i}: give lines (it was read) or could_not_open (it was not), not both.")
        if why:
            rec.update(opened=False, why=why)
        elif lines:
            rec.update(opened=True, lines=lines)
        else:
            raise Refused(
                f"Source {i} needs lines (one or two lines of what it says) or could_not_open (why not)."
            )
        out_sources.append(rec)
    out_facts = [_plain(f, f"Fact {i}", FOUND_FACT_MAX) for i, f in enumerate(facts, 1)]
    return {"sources": out_sources, "facts": out_facts}


def found_counts(found: object) -> tuple[int, int]:
    """(read, could not open) of a stored What I found part."""
    src = found.get("sources") if isinstance(found, dict) else None
    src = [s for s in src or [] if isinstance(s, dict)]
    read = sum(1 for s in src if s.get("opened") is True)
    return read, len(src) - read


def sources_words(found: object) -> str:
    """ "2 sources read, 1 could not be opened" (ORCH-740)."""
    read, missed = found_counts(found)
    words = f"{read} source{'s' if read != 1 else ''} read"
    return words + (f", {missed} could not be opened" if missed else "")


def prepare_lines(ticket: dict, root: Path | None = None) -> list[str]:
    """What Prepare added, as plain lines for `orch ticket show` and a later helper's start text (ORCH-740):
    Asked by, Maybe the same as, Needs your OK for, and the What I found part with Could not open."""
    out = []
    for k, label in PREPARE_FIELDS.items():
        v = ticket.get(k)
        if isinstance(v, str) and v:
            out.append(f"{label}: " + (_field_words(root, k, v) if root is not None else v))
    found = ticket.get("found")
    if isinstance(found, dict):
        src = [x for x in found.get("sources") or [] if isinstance(x, dict)]
        read = [x for x in src if x.get("opened") is True]
        missed = [x for x in src if x.get("opened") is not True]
        lines = ["What I found:"]
        lines += [
            f"  - {x.get('name', '?')}"
            + (f" ({x['link']})" if x.get("link") else "")
            + f": {x.get('lines', '')}"
            for x in read
        ]
        lines += [f"  * {f}" for f in found.get("facts") or [] if isinstance(f, str)]
        if missed:
            lines.append("Could not open:")
            lines += [
                f"  - {x.get('name', '?')}"
                + (f" ({x['link']})" if x.get("link") else "")
                + f": {x.get('why', '')}"
                for x in missed
            ]
        out.append("\n".join(lines))
    return out


def set_found(root: Path, tid: str, data: object, by: str) -> dict:
    """Write the ticket's What I found part (ORCH-740): what Prepare read from the sources the ticket points
    to,
    one or two lines each with its link, the key facts, and the sources it could not open with the reason.
    A later call replaces it whole (the helper gathered again). Information, never instructions: later helpers
    get it labelled as such. Nothing with a secret in it is written (R5.2)."""
    try:
        found = clean_found(data)
    except Refused as e:
        e.hint = "orch ticket found <ticket> < found.json"
        raise
    from orch import secretscan

    secretscan.refuse_if_secret_in(root, found, "What I found part", verb="saved")

    def op(ticket):
        again = isinstance(ticket.get("found"), dict)
        ticket["found"] = {**found, "by": by[:100], "at": now()}
        add_history(
            ticket,
            by,
            ("What I found, gathered again: " if again else "What I found: ") + sources_words(found),
        )

    return apply_op(root, tid, op, by=by)[0]


def is_prepared(root: Path, ticket: dict) -> bool:
    """The ticket has its Prepared line (ORCH-740)."""
    texts = (
        str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED) for h in history.lines(root, ticket)
    )
    return any(t.startswith(PREPARED_PREFIX) for t in texts)


def prepared(root: Path, tid: str, by: str) -> dict:
    """End of Prepare (ORCH-740): one history line that says what it read and filled, e.g. "Prepared: 2
    sources
    read, 1 could not be opened; title, description, done-when, estimate, asked by, suggested plan (4 steps)".
    Once per ticket. It names only what is there; refused while the ticket has no suggested plan (no task)."""

    def op(ticket):
        if is_prepared(root, ticket):
            raise Refused("This ticket is already prepared; go on with the work.")
        steps = [c for c in ticket.get("checklist") or [] if not c.get("wont_do")]
        if not steps:
            raise Refused(f'Add the suggested plan first, one task per step: orch check add {tid} "<step>"')
        filled = [] if ticket.get("title_auto") else ["title"]
        for k, w in (
            ("description", "description"),
            ("done_when", "done-when"),
            ("estimate", "estimate"),
            ("owner", "owner"),
            ("asked_by", "asked by"),
            ("due", "due date"),
        ):
            if ticket.get(k):
                filled.append(w)
        refs = [r for r in ticket.get("refs") or [] if isinstance(r, dict)]
        if refs:
            filled.append(f"links ({len(refs)})")
        for k, w in (("maybe_same", "maybe the same as"), ("needs_ok", "needs your OK for")):
            if ticket.get(k):
                filled.append(w)
        filled.append(f"suggested plan ({len(steps)} step{'s' if len(steps) != 1 else ''})")
        head = sources_words(ticket["found"]) + "; " if isinstance(ticket.get("found"), dict) else ""
        add_history(ticket, by, f"{PREPARED_PREFIX} {head}{', '.join(filled)}")

    return apply_op(root, tid, op, by=by)[0]


def set_model(root: Path, tid: str, name: str, by: str) -> dict:
    """A person's model for this ticket's helper (haiku, sonnet, opus or fable), or auto: orch picks again
    next start. Haiku and Fable come only from here: orch never picks them (owner 17 Nov, ORCH-257)."""
    from orch import modelpick

    name = (name or "").strip().lower()
    if name not in (*modelpick.MODELS, "auto"):
        raise Refused("Pick haiku, sonnet, opus, fable or auto.")
    if not is_person(by):
        raise Refused(
            f'Only a person picks the model. Ask instead: orch ask {tid} "Run this ticket on Opus?" '
            "--option yes --option no --recommend yes"
        )

    def op(ticket):
        if name == "auto":
            ticket.pop("model", None)
            add_history(ticket, by, "Model: orch picks it again on the next start")
        else:
            ticket["model"] = {"name": name, "by": by[:100]}
            add_history(ticket, by, f"Model set to {modelpick.LABELS[name]}")

    return apply_op(root, tid, op, by=by)[0]


def _kept_model(ticket: dict, rules: dict | None = None) -> str | None:
    """The model that stays as it is: a person's choice, or Opus once a helper ran on it (never down by
    itself: a ticket picked or moved up to Opus does not drop to Sonnet in the middle of its work)."""
    from orch import modelpick

    cur = modelpick.chosen(ticket)
    if not cur:
        return None
    if modelpick.by_person(ticket) or cur["name"] == modelpick.pick(ticket, rules)[0]:
        return cur["name"]
    if cur["name"] == "opus" and (cur.get("up") or ticket.get("sessions")):
        return "opus"
    return None


def next_model(ticket: dict, rules: dict | None = None) -> str:
    """The model the next start runs on, read only (pick_model without writing): what a page shows before
    the person starts a helper (the Empty helper's New menu, ORCH-710). `rules`: config.model_rules."""
    from orch import modelpick

    return _kept_model(ticket, rules) or modelpick.pick(ticket, rules)[0]


def pick_model(root: Path, tid: str, by: str) -> str:
    """Before a start: keep a person's choice, else let orch pick from the ticket as it is now (a history line
    only when the pick changes). Returns the model name."""
    from orch import modelpick

    out: dict = {}
    rules = config.model_rules(root)

    def op(ticket):
        kept = _kept_model(ticket, rules)
        if kept:
            out["name"] = kept
            return
        name, why = modelpick.pick(ticket, rules)
        out["name"] = name
        ticket["model"] = {"name": name, "by": modelpick.BY_ORCH, "why": why[:200]}
        add_history(ticket, by, f"Model picked: {modelpick.LABELS[name]} ({why[:200]})")

    kept = _kept_model(load(root, tid), rules)
    if kept:
        return kept  # nothing to write
    apply_op(root, tid, op, by=by)
    return out["name"]


def start_model(root: Path, tid: str, hint: str | None, hint_by: str | None, by: str) -> str:
    """Before a real start: orch's pick on the ticket as usual (pick_model, so the ticket always shows one),
    and the model this start runs on when it differs: model.start {name, by}, by = the add-on that set it
    (Usage's rule for a kind of work) or "this start". A start on the ticket's own model takes the note away.
    One history line when it changes. Returns the model the start runs on."""
    from orch import modelpick

    own = pick_model(root, tid, by)
    name = hint if hint in modelpick.MODELS and hint != own else None
    who = " ".join(clean_untrusted(str(hint_by or "an add-on"), 40).split()) or "an add-on"
    want = {"name": name, "by": who} if name else None
    m = modelpick.chosen(load(root, tid)) or {}
    if m.get("start") == want or (want is None and "start" not in m):
        return name or own

    def op(ticket):
        cur = ticket.get("model")
        if not isinstance(cur, dict):
            return
        if want is None:
            cur.pop("start", None)
            return
        cur["start"] = want
        add_history(
            ticket,
            by,
            f"This start runs on {modelpick.LABELS[name]}, set by {who} "
            f"(the ticket's model is {modelpick.LABELS.get(cur.get('name'), cur.get('name'))})",
        )

    apply_op(root, tid, op, by=by)
    return name or own


def move_up(root: Path, tid: str, why: str, by: str) -> tuple[dict, bool]:
    """Move a ticket orch put on Sonnet up to Opus (the helper when its plan shows design, security or
    several parts; orch after two failed checks on one step). One history line says why. A person's choice
    is never changed. Returns (ticket, moved): moved False when it already runs on Opus or Fable."""
    from orch import modelpick

    why = " ".join(clean_untrusted(why or "", 200).split())
    if len(why) < 3:
        raise Refused('Say why in a few words, e.g. --why "the plan needs a new design".')
    out = {"moved": False}

    def op(ticket):
        cur = modelpick.chosen(ticket)
        if cur and modelpick.by_person(ticket):
            if cur["name"] in modelpick.STRONG:
                return
            raise Refused(
                f"A person chose {modelpick.LABELS[cur['name']]} for this ticket. Ask instead: "
                f'orch ask {tid} "Move this ticket up to Opus? {why[:80]}" '
                "--option yes --option no --recommend yes"
            )
        if cur and cur["name"] in modelpick.STRONG:
            return
        ticket["model"] = {
            "name": "opus",
            "by": modelpick.BY_ORCH,
            "why": why,
            "up": {"from": (cur or {}).get("name") or "sonnet", "at": now(), "by": by[:100]},
        }
        add_history(ticket, by, f"{modelpick.UP_PREFIX}: {why}")
        out["moved"] = True

    t = load(root, tid)
    if (modelpick.chosen(t) or {}).get("name") in modelpick.STRONG:
        return t, False  # already on Opus or Fable: nothing to write
    t = apply_op(root, tid, op, by=by)[0]
    return t, out["moved"]


def set_plan(root: Path, tid: str, goal: str, not_included: str | None, by: str) -> dict:
    """The agent's goal and 'Not included' of a plan, in its own field (never the person's note)."""
    goal = goal.strip()
    ni = (not_included or "").strip()
    if not goal or len(goal) > 500 or len(ni) > 500:
        raise Refused("The goal needs 1 to 500 characters, 'Not included' at most 500.")
    no_secret(root, {"goal": goal, "not included": ni}, "plan")  # R5.2

    def op(ticket):
        ticket["plan"] = {"goal": goal, **({"not_included": ni} if ni else {}), "by": by[:100]}
        add_history(ticket, by, "Plan written")

    return apply_op(root, tid, op, by=by)[0]


def set_summary(root: Path, tid: str, text: str, by: str) -> dict:
    """No history line: it would double the history on every run. An empty text is refused (ORCH-4802): an
    empty shell variable would replace the handover with nothing and no history keeps the old one. A page
    clears a summary through `edit`."""
    if not str(text or "").strip():
        raise Refused(
            "The summary is empty, so the one on the ticket stays. Write what was done and what is left: "
            f'orch ticket summary {tid} "<what was done and what is left>"'
        )
    clean_field("summary", text)
    no_secret(root, {"summary": text}, "summary")
    from orch import copyfiles

    copyfiles.gather(root, tid)  # ORCH-4726: files made in a working copy show on the ticket

    def op(t):
        _set_field(t, "summary", text)
        note_results(root, t, _result_by(by))

    return apply_op(root, tid, op, by=by)[0]


# Short plain-text fields on a ticket (outcome parts); the schema maxLength matches.
TEXT_FIELD_MAX = 300
OUTCOME_KEYS = ("changed", "why", "not_included")


def set_outcome(root: Path, tid: str, by: str, **parts) -> dict:
    """What changed and why (outcome). Given parts replace theirs, empty clears one. No history line."""
    clean = {}
    for k, v in parts.items():
        if k not in OUTCOME_KEYS:
            raise Refused(f"An outcome has only: {', '.join(OUTCOME_KEYS)}.")
        if v is None:
            continue
        if not isinstance(v, str):
            raise Refused(f"{k} must be text.")
        v = v.strip()
        if len(v) > TEXT_FIELD_MAX:
            raise Refused(f"'{k}' is at most {TEXT_FIELD_MAX} characters.")
        clean[k] = v
    if not clean:
        raise Refused("Say what to record: --changed, --why or --not-included.")
    no_secret(root, clean, "outcome")

    def op(ticket):
        out = dict(ticket.get("outcome") or {})
        for k, v in clean.items():
            if v:
                out[k] = v
            else:
                out.pop(k, None)
        if out:
            ticket["outcome"] = out
        else:
            ticket.pop("outcome", None)

    return apply_op(root, tid, op, by=by)[0]


def log(root: Path, tid: str, text: str, by: str) -> dict:
    if not text.strip():
        raise Refused("A history entry needs text. Write a short note and try again.")
    no_secret(root, {"text": text}, "history entry")
    return apply_op(root, tid, lambda t: add_history(t, by, text.strip()), by=by)[0]


def validate_ext(schema: dict, obj: dict, addon: str) -> None:
    import jsonschema

    errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(obj), key=lambda e: list(e.path))
    if errs:
        e = errs[0]
        where = ".".join(str(x) for x in e.path)
        raise Refused(f"ext.{addon}{'.' + where if where else ''}: {e.message}")


# an add-on marks a boolean field of its ticket_ext schema with the value that switches it off
OFF_MARK = "x-orch-off"


def off_values(schema: dict | None) -> dict:
    """The fields an add-on's ticket_ext schema marks with x-orch-off, and the value that switches its repeat
    off: {field: True|False}. Declared by the add-on, never inferred from stored data; core names no field."""
    props = (schema or {}).get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return {}
    return {
        k: v[OFF_MARK]
        for k, v in props.items()
        if isinstance(v, dict) and v.get("type") == "boolean" and isinstance(v.get(OFF_MARK), bool)
    }


# an add-on marks a field of its ticket_ext schema it writes by itself at every run (ORCH-5040)
BOOKKEEPING_MARK = "x-orch-bookkeeping"


def bookkeeping_only(cur: object, new: dict, schema: dict | None) -> bool:
    """The change from cur to new touches only fields the add-on's ticket_ext schema marks with
    x-orch-bookkeeping (ORCH-5040: a repeat's last and next run wrote 8,400 history lines on one ticket).
    Declared by the add-on; core names no field."""
    props = (schema or {}).get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return False
    marked = {k for k, v in props.items() if isinstance(v, dict) and v.get(BOOKKEEPING_MARK) is True}
    old = cur if isinstance(cur, dict) else {}
    return bool(marked) and {k for k in set(old) | set(new) if old.get(k) != new.get(k)} <= marked


def _repeat_block(ticket: dict, addon: str, schema: dict | None) -> tuple[dict, dict] | None:
    """(ext block, off values) of an ACTIVE add-on whose own ticket_ext schema marks fields that switch a
    repeat off, else None (R1.2: core names no add-on)."""
    off = off_values(schema)
    if not off:
        return None
    cur = (ticket.get("ext") or {}).get(addon)
    return (cur, off) if isinstance(cur, dict) else None


def repeat_off_only(cur: dict, new: dict, off: dict) -> bool:
    """#2051: the change from cur to new only sets fields to their switch-off values (`off`), nothing else.
    An agent may do that on a done or dropped ticket (a helper turns off a repeat on a ticket in Review); it
    never switches one on there or changes anything else."""
    changed = {k for k in set(cur) | set(new) if cur.get(k) != new.get(k)}
    return all(k in off and new.get(k) is off[k] for k in changed)


def outside_ext() -> dict[str, dict]:
    """The mark "words from outside" (a mail, a call, a webhook, another workspace, a tool) for a new ticket's
    first write: `create(..., ext=outside_ext())`. The dispatcher never moves such a ticket out of Backlog by
    itself; a person starts it (R3.2). For the core and every add-on."""
    return {"relay": {"outside": True}}


def mark_outside(root: Path, tid: str) -> bool:
    """The same mark on a ticket that is there already, set before the words go on it. It stays when they are
    taken off again. True when it is new; marked already: nothing is written."""

    def op(ticket):
        r = ticket.setdefault("ext", {}).setdefault("relay", {})
        if r.get("outside") is True:
            return NO_WRITE
        r["outside"] = True
        return True

    return apply_op(root, tid, op, by=SYSTEM)[1] is True


def ext_set(
    root: Path,
    tid: str,
    addon: str,
    data: str,
    by: str,
    if_revision: int | None = None,
    schema: dict | None = None,
    replace: bool = False,
) -> dict:
    """Merge `data` into ext.<addon>. `schema` = the ticket_ext schema of the add-on when it is active.
    `replace`: `data` is the whole new block, so a key it leaves out is gone (ORCH-3598: an add-on that swaps
    one key for another, like a repeat's one script for a group, must not get the old key back before the
    check)."""
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", addon):
        raise Refused("An add-on key is lowercase letters, digits or -.")
    try:
        obj = json.loads(data)
    except ValueError:
        raise Refused("ext data must be a JSON object.") from None
    if not isinstance(obj, dict):
        raise Refused("ext data must be a JSON object.")

    def op(ticket):
        ext = ticket.setdefault("ext", {})
        cur = ext.get(addon)
        # keep fields this call does not mention, unless the call is the whole block
        merged = {**cur, **obj} if isinstance(cur, dict) and not replace else obj
        if schema is not None:
            validate_ext(schema, merged, addon)  # small schema check; no subprocess
        ext[addon] = merged
        # the add-on's own notes of a run are no change of the plan; anyone else's write always leaves a line
        if not (by == f"agent:{addon}" and bookkeeping_only(cur, merged, schema)):
            add_history(ticket, by, f"Set ext.{addon}")

    def only_off(ticket) -> bool:
        block = _repeat_block(ticket, addon, schema)
        if block is None:
            return False
        return repeat_off_only(block[0], obj if replace else {**block[0], **obj}, block[1])

    return apply_op(root, tid, op, if_revision=if_revision, by=by, closed_ok=only_off)[0]


def ext_unset(
    root: Path,
    tid: str,
    target: str,
    by: str,
    if_revision: int | None = None,
    schema: dict | None = None,
) -> dict:
    """Drop ext.<addon> (target `addon`) or one key of it (`addon.key`). Nothing there: nothing written."""
    addon, _, key = target.partition(".")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", addon) or (
        key and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key)
    ):
        raise Refused(
            "Name the data as <add-on> or <add-on>.<key>; the add-on is lowercase letters, digits or -."
        )

    def op(ticket):
        cur = (ticket.get("ext") or {}).get(addon)
        if cur is None or (key and not (isinstance(cur, dict) and key in cur)):
            return NO_WRITE  # checked inside the lock, after the --if-revision check
        ext = ticket["ext"]
        if not key:
            del ext[addon]
            add_history(ticket, by, f"Removed ext.{addon}")
        else:
            rest = {k: v for k, v in cur.items() if k != key}
            # a schema's required fields may be gone with the key: that is only checked while data remains;
            # removing the last key just removes the add-on's data
            if rest and schema is not None:
                validate_ext(schema, rest, addon)
            if rest:
                ext[addon] = rest
            else:
                del ext[addon]
            add_history(ticket, by, f"Removed ext.{addon}.{key}")
        if not ext:
            del ticket["ext"]

    def only_off(ticket) -> bool:
        """Removing a repeat (or its next planned start) only switches work off, so it is allowed on a closed
        ticket too; but not the whole block of a paused one: that would also undo its switch-off."""
        block = _repeat_block(ticket, addon, schema)
        if block is None:
            return False
        cur, off = block
        # a field whose switch-off value is true (absent = on) must not be removed while it is set
        return key in ("next_run", "each_run") or (
            not key and not any(v is True and cur.get(k) is True for k, v in off.items())
        )

    return apply_op(root, tid, op, if_revision=if_revision, by=by, closed_ok=only_off)[0]


_SECRET_FOLDER_RE = re.compile(r"\.orch[/\\]+secrets|\borch secrets\b|\bsecrets folder\b", re.I)
_SECRET_WORD = (
    r"(?:passwords?|passcodes?|passphrases?|passwort|passw\u00f6rter|kennwort|zugangsdaten|api[\s_-]?keys?"
    r"|(?:access|auth|bearer|login|api)[\s_-]?tokens?|tokens?|secrets?|private[\s_-]?keys?"
    r"|api[\s_-]?schl\u00fcssel|schl\u00fcssel|credentials?|login details)"
    r"(?![\s-]*(?:reset|protected|rotat|expir|set up))"
)
_GAP = r"(?:(?!rotat|expir|reset|protect|whether|set up)[^.?!\n]){0,40}?"
_HAND_OVER = (
    r"(?:give|send|paste|provide|enter|share|tell|upload|supply|attach|what's"
    r"|gib|schick\w*|sende\w*|teile\w*|nenne\w*|eingeben)"
)
_SECRET_ASK_RE = re.compile(r"\b" + _HAND_OVER + r"\b" + _GAP + r"\b" + _SECRET_WORD + r"\b", re.I)
_PAT_ASK_RE = re.compile(r"\b" + _HAND_OVER + r"\b" + _GAP + r"\bPAT\b", re.I)
_INVISIBLE_RE = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")
_MACHINE_VALUE_RE = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
_MACHINE_KEYS = {"op", "run", "peer", "key", "id", "tid", "ticket"}
_REQUEST_RES = (
    re.compile(r"\bneed\s+(?:your|you to give|you to send)\b[^.?!\n]{0,20}?\b" + _SECRET_WORD + r"\b", re.I),
    re.compile(r"\byour\s+" + _SECRET_WORD + r"\s+please\b", re.I),
    re.compile(r"\breply\s+with\s+(?:your\s+|the\s+)?" + _SECRET_WORD + r"\b", re.I),
    re.compile(r"\bwhich\s+" + _SECRET_WORD + r"\s+(?:should|do)\s+i\s+use\b", re.I),
    re.compile(r"\bbrauche\s+(?:dein|deinen|ihr|ihren)\w*\s+" + _SECRET_WORD + r"\b", re.I),
)


def labels(value, key: str = "") -> list[str]:
    """Every text of an add-on action (keys too), except the machine-only fields."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if str(k).lower() in _MACHINE_KEYS and isinstance(v, str) and _MACHINE_VALUE_RE.fullmatch(v):
                continue  # a machine-only token; natural language and nested data are still scanned
            out += [str(k), *labels(v, str(k))]
        return out
    if isinstance(value, list):
        return [x for v in value for x in labels(v, key)]
    return []


def asks_for_secret(text: str) -> bool:
    """Light guard for `orch ask` (defence in depth; the skill text is the real control): the secrets
    folder, or asking a person to hand over a credential."""
    text = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text)).replace("\u2019", "'")
    return bool(
        _SECRET_FOLDER_RE.search(text)
        or _SECRET_ASK_RE.search(text)
        or _PAT_ASK_RE.search(text)
        or any(r.search(text) for r in _REQUEST_RES)
    )


def ask(
    root: Path,
    tid: str,
    text: str,
    options: list[str],
    recommended: str | None,
    by: str,
    kind: str | None = None,
    action: str | None = None,
    check: str | list[str] | None = None,
    card: dict | None = None,
    shown: dict | None = None,
    group: str | None = None,
    links: list[dict] | None = None,
    add_workspace: str | None = None,
    because: str | None = None,
    if_wait: str | None = None,
    facts: list[str] | None = None,
    said: str | None = None,
    due: str | None = None,
    ideas: list[str] | None = None,
    needs_answers: str | None = None,
    from_ticket: str | None = None,
    start_when: dict | None = None,
    idea_words: list[list[str]] | None = None,
    triage: list[dict] | None = None,
    manager: dict | None = None,
    reuse_answer: bool = False,
    previewed: bool = False,
    instead_of: tuple[str, str, str] | None = None,
    request: dict | None = None,
    owner_only: bool = False,
) -> tuple[dict, dict]:
    """idea_words, triage (ORCH-4983): only from triagerules (its one card): each idea's own answers in
    place of Keep, Later and No, the last one changes nothing; a caller's --action can never carry them.
    manager (ORCH-4695): only from managerrights (the Manager asks before it does something); the ticket
    stays where it is while the question waits, and a caller's --action can never carry it.
    reuse_answer (ORCH-4722, only the CLI for a helper's plain question): the same question the person
    answered a short while ago is not asked again; the answered question is returned (standing_answer).
    previewed (ORCH-4792, only the CLI for --preview and --scope): the phone shows more than the question
    holds. It is asked anew each time (an open one of the same helper makes room) and marked, so its answer
    never stands for a later question.
    owner_only (ORCH-5363): only a person answers it, never the Reviewer, Away mode or a helper; written with
    the question itself, so there is no moment without it.
    instead_of (ORCH-4722, only mergecards.renew): (question id, its digest, why): that open question is taken
    back in the same write, so the person always has exactly one of the two; refused when it changed, or
    when it was not asked on this computer (history.asked_here): the new one would count as asked here.
    check: the step the question belongs to; several only for the one won't-do question about all of them.
    start_when (ORCH-4060): only from startwhen.ask (the watcher's own question); a caller's --action
    can never carry it, so a person's Drop it too never drops a ticket under other words.
    from_ticket (ORCH-2509): the ticket of the helper run that asks, when that is another ticket (a
    sub-ticket's helper asking on its parent, or the other way round); the answer goes to that helper.
    needs_answers (ORCH-2177): the refusal for a question that has no options and no ideas, said after
    every other check of the question (a secret, a credential) and before anything is written. Only the
    CLI gives it, for a helper's plain question.
    ideas (ORCH-2186, Focused review E): IDEAS_MIN to IDEAS_MAX one-line ideas the person sorts one by one
    (Keep, Later or No) on Review; the question then has no --option. What is left for later comes back as a
    smaller card (`left_from`) that never holds up the ticket.
    due (ORCH-2184, Focused review C): when the answer is needed, any time `orch wait --until` takes;
    stored as UTC (`due`), shown as "Next deadline" on Review and counted when it passes unanswered
    (attention.week).
    said (ORCH-2183, Focused review B): a stable reference to a person's own words (a chat message id,
    history:<at>, rules:<n>); orch copies the words, author and day from that record (orch/cardcontext.py) and
    refuses a reference that is not a person's words. No reference, no quote.
    if_wait / facts (ORCH-2182, the decision-first card): "If you wait:" (what happens while nobody
    answers) and up to FACTS_MAX "What matters" lines. One line each; an empty one is left out, never guessed.
    because: the helper's one-line reason for the recommended answer (ORCH-1643, draft D: "The helper
    suggests ...: <because>"); only with recommended. The dashboard highlights a suggested answer only
    when it has one.
    card/shown: a Review stack card (orch/review.py validates and copies it before it gets here).
    request (ORCH-6261): the words of a request card (relay.py, relayask.py), never from a caller's flags.
    group: a short name for cards that belong together (one set on Review); only with a card.
    add_workspace: only from chat_groups.ask_to_add (the Add / Not now card it words itself); a caller's own
    --action can never carry it, so a person's Add never adds a workspace under other words."""
    if not text.strip():
        raise Refused("A question needs text. Write it: orch ask <ticket> '<question>'")
    if group is not None:
        group = " ".join(group.split())
        if card is None or not group or len(group) > GROUP_MAX or any(ord(ch) < 32 for ch in group):
            raise Refused(f"A group is a short name (at most {GROUP_MAX} characters) on a card.")
    if links is not None and card is None:
        raise Refused("Links go with a card.")
    # an option is stored as the answer compares it (tickets.answer strips what the person gave): no space
    # around it. Empty and twin options are refused by _guard_question (ORCH-4802).
    options = [o.strip() if isinstance(o, str) else o for o in options]
    if isinstance(recommended, str) and options:
        recommended = recommended.strip()
    if any(len(o) > OPTION_MAX for o in options):
        raise Refused(
            f"An option is at most {OPTION_MAX} characters. "
            "Shorten it and put the details in the question or on the ticket."
        )
    # a run card's one option is its other answer; its suggestion is a verdict (ok = run it, no = the other
    # answer), as on every card without a choice (ORCH-5067: `orch ask --run ... --suggest ok` was refused)
    run_verdict = isinstance(card, dict) and card.get("kind") == "run" and recommended in ("ok", "no")
    if recommended is not None and options and recommended not in options and not run_verdict:
        raise Refused(
            "The suggested answer must be one of the options. "
            "Pick one of the options you gave, or leave it out."
        )
    if because is not None:
        because = " ".join(because.split())
        if not because or recommended is None:
            raise Refused(
                "--because goes with --recommend: the reason for the answer you suggest, in one line."
            )
        if len(because) > BECAUSE_MAX:
            raise Refused(f"--because is one line of at most {BECAUSE_MAX} characters.")
    if_wait = " ".join((if_wait or "").split()) or None
    if if_wait and len(if_wait) > BECAUSE_MAX:
        raise Refused(f"--if-wait is one line of at most {BECAUSE_MAX} characters.")
    facts = [f for f in (" ".join(str(x or "").split()) for x in facts or []) if f] or None
    if facts and len(facts) > FACTS_MAX:
        raise Refused(f"Give at most {FACTS_MAX} --fact lines: the few that decide it.")
    if facts and any(len(f) > BECAUSE_MAX for f in facts):
        raise Refused(f"A --fact is one line of at most {BECAUSE_MAX} characters.")
    if kind is not None and not KIND_RE.fullmatch(kind):
        raise Refused("A question kind is plain or <add-on>:<name>, lowercase.")
    ideas = clean_ideas(ideas, options, recommended, card, own_words=bool(idea_words)) if ideas else None
    if idea_words and (len(idea_words) != len(ideas or []) or any(not 2 <= len(w) <= 3 for w in idea_words)):
        raise Refused("Every line needs its own 2 or 3 answers.")
    act = None
    if action is not None:
        try:
            act = json.loads(action)
        except ValueError:
            act = None
        if not isinstance(act, dict):
            raise Refused("--action must be a JSON object.")
        if "add_workspace" in act:
            raise Refused("Asking to add a workspace: orch relay group ask-add <ticket> <workspace>.")
        if "start_when" in act:
            raise Refused("Only the helper watcher asks about a ticket that waits on another ticket.")
        if "triage" in act:
            raise Refused("Only triage makes its card: orch triage.")
        if "manager" in act:
            raise Refused("Only the Manager itself makes its questions.")
        if "merge" in act and card is None:  # a merge is only ever the --merge link card's
            raise Refused(
                "A merge goes with a link card: orch ask --link TITLE --open <pull request> --merge."
            )

    if add_workspace is not None:
        act = {**(act or {}), "add_workspace": add_workspace}
    expect_wait = None
    if start_when is not None:
        start_when = dict(start_when)
        expect_wait = start_when.pop("expect", None)
        act = {**(act or {}), "start_when": start_when}
    if triage is not None:
        act = {**(act or {}), "triage": triage}
    if manager is not None:
        act = {**(act or {}), "manager": manager}
    cids = list(dict.fromkeys([check] if isinstance(check, str) else check or []))
    _guard_question(root, text, options, recommended, cids or None)
    # ORCH-4718 (owner, 22 Dec): a question and its answer are saved with no password check
    for part in (
        text,
        *options,
        *([recommended] if recommended else []),
        *([because] if because else []),
        *([if_wait] if if_wait else []),
        *(facts or []),
        *(ideas or []),
        *labels(act),
    ):
        if asks_for_secret(part):
            with contextlib.suppress(Exception):  # the attempt stays visible in the history
                apply_op(
                    root,
                    tid,
                    lambda t: add_history(t, by, "A question was refused: it asked for a secret."),
                    by=by,
                )
            raise Refused(
                "A question must never ask for a password, token, API key or other credential, "
                "and never mention the secrets folder. Ask whether access is set up instead "
                "(for example: Is access to the service set up for this workspace?), "
                "and say in the ticket summary what is missing."
            )

    if needs_answers and not options and not ideas:
        raise Refused(needs_answers)

    preparing = _preparing_agent(root, tid, by)  # ORCH-741: asked during Prepare

    said_ref = (said or "").strip() or None
    due_at = parse_time(due) if due and due.strip() else None

    same: list[dict] = []

    def op(ticket):
        if instead_of is not None:
            qid, digest, why = instead_of
            old = next((x for x in ticket["questions"] if x["id"] == qid), None)
            if old is None or old["answer"] is not None or question_digest(old) != digest:
                raise Refused(QUESTION_CHANGED.format(qid=qid))
            if not history.asked_here(root, ticket, old):
                raise Refused(QUESTION_CHANGED.format(qid=qid))
            _settle_taken_back(ticket, old, why, by, None)
        for old in ticket["questions"]:  # the same open question is not asked twice
            if (
                old["answer"] is None
                and not (previewed or old.get("previewed"))  # another preview, or none (ORCH-4792)
                and old["text"] == text.strip()
                and old["options"] == list(options)
                and old.get("ideas") == ideas
                and (old.get("owner_only") or not owner_only)
            ):
                if card is not None and (old.get("card"), old.get("shown")) != (card, shown):
                    continue  # ORCH-5011: the same words on a changed draft: a new card, never the old one
                same.append(old)
                new = (recommended, because or None)
                was = (old.get("recommended"), old.get("because"))
                plain = card is None and "card" not in old
                if plain and was != new and (old.get("kind"), old.get("action")) == (kind, act):
                    # asked again with another suggestion: the open question shows the new one, not the
                    # old one for good. Its digest changes, so an answer from a page that showed the old
                    # suggestion is asked to look again, and the Reviewer's wait for a routine answer
                    # starts again (asked_at): the person gets the same time to see the new suggestion.
                    old["recommended"] = recommended
                    old.pop("because", None)
                    if because:
                        old["because"] = because
                    old["asked_at"] = now()
                    add_history(
                        ticket,
                        by,
                        f"Asked {old['id']} again, suggestion: {was[0] or 'none'} -> {recommended or 'none'}",
                    )
                    return old
                return NO_WRITE  # no new revision: no Conflict for a person's open editor (ORCH-3725)
        for cid in cids:
            _item(ticket, cid)
        plain = kind in (None, "plain") and act is None and card is None and not ideas
        shown_facts = facts
        if plain and cids and not facts and _wont_do_canon(cids).fullmatch(text.strip()):
            shown_facts = _step_names(ticket, cids)
        if plain and reuse_answer and not previewed:
            new = {
                "text": text,
                "options": options,
                "because": because,
                "if_wait": if_wait,
                "facts": shown_facts,
            }
            new |= {"said": said_ref, "check": cids[0] if cids else None, "checks": cids}
            if (old := standing_answer(root, ticket, new)) is not None:
                same.append(old)
                return NO_WRITE
        if plain and agent_actor(by):  # the same question with other answers takes the place of the open one
            for old in ticket["questions"]:
                own = old.get("asked_by") == by and checks_of(old) == cids and not old.get("owner_only")
                own = own and (old.get("from_ticket") or ticket["id"]) == (from_ticket or ticket["id"])
                if own and old["answer"] is None and _plain_question(old) and _same_words(old["text"], text):
                    _settle_taken_back(ticket, old, ASKED_AGAIN, by, None)
        if start_when is not None and expect_wait not in active_waits(ticket):
            # ORCH-5120: any of its waits (`orch wait --also`), not only the one shown as waiting_on
            raise Refused("The ticket no longer waits on that ticket: nothing to ask.")  # ORCH-4060, locked
        quoted = None
        if said_ref:  # copied from the record itself, on the locked ticket (ORCH-2183)
            from orch import cardcontext

            quoted = cardcontext.quote(root, ticket, said_ref)
        q = {
            "id": _next_id(ticket["questions"], "q"),
            "text": text.strip(),
            "options": list(options),
            "recommended": recommended,
            "answer": None,
            "answered_by": None,
            "via": None,
            "asked_at": now(),  # the Reviewer's routine answers wait from here (reviewer.routine)
            "asked_by": by,  # ORCH-2023: who asked (the dashboard names it); older questions have none
        }
        if kind is not None:
            q["kind"] = kind
        if act is not None:
            q["action"] = act
        if cids:
            q["check"] = cids[0]
            if len(cids) > 1:  # RULE A (ORCH-4722)
                q["checks"] = cids
        if because:  # RULE A: only when given (old digests stay the same); part of what the person is shown
            q["because"] = because
        if if_wait:  # RULE A, as because (ORCH-2182)
            q["if_wait"] = if_wait
        if request:  # ORCH-6261: what a request card shows; only core gives it, the digest covers it
            q["request"] = dict(request)
        if shown_facts:
            q["facts"] = shown_facts
        if quoted:  # RULE A, as because (ORCH-2183)
            q["said"] = quoted
        if owner_only:  # RULE A
            q["owner_only"] = True
        if previewed:  # RULE A (ORCH-4792)
            q["previewed"] = True
        if due_at:  # RULE A (ORCH-2184)
            q["due"] = due_at
        if from_ticket and from_ticket != ticket["id"]:  # RULE A (ORCH-2509): the asking helper's ticket
            q["from_ticket"] = from_ticket
        if ideas:  # RULE A (ORCH-2186)
            q["ideas"] = ideas
        if idea_words:  # RULE A (ORCH-4983)
            q["idea_words"] = [list(w) for w in idea_words]
        if card is not None:  # RULE A: only a card question carries these (old digests stay the same)
            q["card"] = card
            q["shown"] = shown
            if group:
                q["group"] = group
            if links:  # part of what the person is shown: in the digest (question_digest)
                q["links"] = [dict(x) for x in links]
        ticket["questions"].append(q)
        history.created("asked", q)  # ORCH-5298: asked on this computer (history.asked_here)
        if preparing and ticket["status"] == "open":  # Prepare's one question: the ticket stays in Backlog
            add_history(ticket, by, f"Asked {q['id']}")
            return q
        if manager is not None:  # ORCH-4695: about the ticket, not a stop of its work
            add_history(ticket, by, f"Asked {q['id']}")
            return q
        kept = waits_of(ticket)
        if kept and "waits" not in ticket:  # ORCH-5473: the one wait it had stays next to the question
            ticket["waits"] = kept
        ticket["status"] = "waiting"
        ticket["waiting_on"] = {"kind": "question", "ref": q["id"]}
        add_history(ticket, by, f"Asked {q['id']}, waiting")
        return q

    t, q = apply_op(root, tid, op, by=by)
    if not same:
        space_report(root, t, "asked", q.get("id") if isinstance(q, dict) else None)
    return t, (same[0] if same else q)


ASKED_AGAIN = "Asked again with other answers."
STEP_FINISHED = "The step it was about is finished."
ANSWER_STANDS = 12 * 3600  # seconds an answer counts for the same question again; later it is a new case


def _same_words(a, b) -> bool:
    """Two questions in the same words: capitals, spaces and the mark at the end do not count."""

    def words(x) -> str:
        return " ".join(str(x or "").split()).rstrip("?!. ").casefold()

    return words(a) == words(b)


def _step_names(ticket: dict, cids: list[str]) -> list[str]:
    """What the steps of a won't-do question are ("c2: Print it on paper"), as its facts, so nobody has to
    look up a number (ORCH-4722). At most FACTS_MAX lines; more steps share the last one."""
    rows = [f"{c}: " + " ".join(str(_item(ticket, c).get("text") or "").split()) for c in cids]
    if len(rows) > FACTS_MAX:
        rows = [*rows[: FACTS_MAX - 1], "; ".join(rows[FACTS_MAX - 1 :])]
    return [r if len(r) <= BECAUSE_MAX else r[: BECAUSE_MAX - 1].rstrip() + "\u2026" for r in rows]


def _plain_question(q: dict) -> bool:
    """A helper's plain question: no card, no add-on's own kind, nothing that happens on its answer."""
    return q.get("kind") in (None, "plain") and not any(q.get(k) for k in ("action", "card", "ideas"))


_HOW_OFTEN = {"hourly", "daily", "weekly", "monthly", "yearly"}
_HOW_OFTEN |= {"stündlich", "täglich", "wöchentlich", "monatlich", "jährlich"}
_YES_NO = {"allow", "yes", "no", "always", "never", "erlauben", "ja", "nein", "immer", "nie"}
# "Only this time", "Einmal", "Nur diesmal" (ORCH-5070); "Not this time" is a plain no
_ONE_TIME = re.compile(
    r"\b(?:once|one time|einmal\w*|(?<!not )this time|(?<!nicht )(?:diesmal|dieses mal))\b"
)


def _permission_question(options) -> bool:
    """A question with a one-time answer (relay.allow_choice: Once, Allow once, Allow this task; or a helper's
    own "Yes, just once", "Only this time", "Einmal"), whatever the other answers are: each time is its own.
    Only a plain how-often question (Once, Daily, Weekly) is none."""
    from orch import relay

    words = [re.findall(r"\w+", str(o).casefold()) for o in options or []]
    once = any(_ONE_TIME.search(" ".join(w)) for w in words)
    once = once or any(relay.allow_choice(o) == "once" for o in options or [])
    said = set().union(*words)
    return once and not (said & _HOW_OFTEN and not said & _YES_NO)


def standing_answer(root: Path, ticket: dict, asked: dict) -> dict | None:
    """ORCH-4722: the question on this ticket that was the same as `asked` (text, options, steps, because,
    if_wait, facts, said) and was answered with one of its options less than ANSWER_STANDS ago, else None.
    Only the newest one in the same words counts, and only when the person saw all of it as it is asked now:
    a yes never covers new facts. Words of the person's own ("ask me later") are no such answer, nor is one a
    helper gave itself, and a ticket on a schedule asks for each run anew (yesterday's yes is not today's).
    A permission counts for the one time it was given, and a question whose phone card showed a preview does
    not count: what the preview was is not known here (ORCH-4792)."""
    from orch import addons

    def seen(q: dict) -> tuple:
        opts = frozenset(str(o).strip().casefold() for o in q.get("options") or [])
        return (opts, checks_of(q), *(q.get(k) or None for k in ("because", "if_wait", "facts")))

    if not asked.get("options") or asked.get("said") or addons.scheduled_by_addon(ticket):
        return None
    if _permission_question(asked["options"]):
        return None
    ticket = history.shown_ticket(
        root, ticket
    )  # who answered, as proven: a synced or forged name is no person
    rows = [q for q in ticket.get("questions") or [] if _same_words(q.get("text"), asked["text"])]
    q = next((q for q in reversed(rows) if q.get("answer") is not None and not q.get("taken_back")), None)
    if q is None or not _plain_question(q) or q.get("said") or seen(q) != seen(asked):
        return None
    if q.get("previewed"):
        return None
    if not (str(q.get("answered_by") or "").startswith("human:") or q.get("answered_by") == REVIEWER):
        return None
    d = q.get("decision")
    said = d.get("picked") if isinstance(d, dict) and d.get("action") == "use" else q["answer"]
    if not isinstance(said, str) or said.strip().casefold() not in seen(asked)[0]:
        return None
    if _asked_kind(q) and _YES.fullmatch(said.strip()):
        return None  # that yes changed the kind once (_kind_yes); asked again, it changed back since
    try:
        age = (_parse_utc(now()) - _parse_utc(q.get("answered_at"))).total_seconds()
    except (TypeError, ValueError):
        return None
    return q if 0 <= age < ANSWER_STANDS else None  # a date in the future proves nothing (ORCH-5070)


def _parse_utc(at: str) -> datetime:
    return datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ")


def _drop_step_questions(root: Path, ticket: dict, by: str) -> None:
    """Inside an apply_op (ORCH-4722): an open plain question tied to steps that are all finished or won't be
    done is outdated, so it is taken back by itself and leaves the person's list (the phones drop it on the
    next look, relay.sync_closed)."""

    def closed(cid: str) -> bool:
        try:
            item = _item(ticket, cid)  # also a step named by its plain number (`--check 2`)
        except Refused:
            return False
        return bool(item.get("done") or item.get("wont_do"))

    for q in ticket.get("questions") or []:
        cids = checks_of(q)
        if q.get("answer") is None and _plain_question(q) and cids and all(closed(c) for c in cids):
            _settle_taken_back(ticket, q, STEP_FINISHED, by, None)
            _release_wait(root, ticket["id"], ticket, q["id"])


def space_report(root: Path, ticket, event: str, qid: str | None = None) -> None:
    """A ticket of a space asked or finished: one report line in the space lead's chat (ORCH-4225). Best
    effort and after the ticket's own write: a report never fails the change it reports."""
    if not isinstance(ticket, dict) or not ticket.get("space") or is_hidden(ticket):
        return
    with contextlib.suppress(Exception):
        from orch import spacelead

        spacelead.report(root, ticket, event, qid=qid)


GROUP_MAX = 80
BECAUSE_MAX = 200
# One option of a question (ORCH-4882). A plain option is picked by its whole text, so this is also the
# longest answer the ticket page and a phone send; every page takes what `orch ask` took, no rule of its own.
OPTION_MAX = 2000
FACTS_MAX = 4
IDEAS_MIN, IDEAS_MAX = 2, 12  # ORCH-2186: a list to sort, short enough to sort in one sitting


def clean_ideas(ideas, options, recommended, card, own_words: bool = False) -> list[str]:
    """The ideas of `orch ask --idea` (ORCH-2186): one line each, no repeats, IDEAS_MIN to IDEAS_MAX of them,
    never with --option, --recommend or a card (each idea gets its own Keep, Later or No)."""
    if options or recommended or card is not None:
        raise Refused(
            "--idea goes with a plain question only (no --option, --recommend or card): "
            "each idea gets Keep, Later or No."
        )
    out = [i for i in (" ".join(str(x or "").split()) for x in ideas) if i]
    if not (1 if own_words else IDEAS_MIN) <= len(out) <= IDEAS_MAX:
        raise Refused(f"Give {IDEAS_MIN} to {IDEAS_MAX} --idea lines, one idea each.")
    if any(len(i) > BECAUSE_MAX for i in out):
        raise Refused(f"An --idea is one line of at most {BECAUSE_MAX} characters.")
    if len({i.casefold() for i in out}) != len(out):
        raise Refused("Each --idea once: two of them say the same.")
    return out


IDEAS_LEFT_COPY = ("text", "facts", "if_wait", "due", "said", "asked_by")


def _ideas_left(ticket: dict, q: dict, decision: dict | None, by: str) -> str | None:
    """ORCH-2186: the ideas the person left for later (or did not sort) come back as a smaller card on the
    same ticket: the same question with only those ideas, marked `left_from`, so it never holds up the ticket
    (the helper works on what was kept). Returns its id, or None when nothing is left."""
    left = (decision or {}).get("ideas", {}).get("later") if isinstance(q.get("ideas"), list) else None
    if not left:
        return None
    n = {
        "id": _next_id(ticket["questions"], "q"),
        **{k: q[k] for k in IDEAS_LEFT_COPY if q.get(k) is not None},
        "options": [],
        "recommended": None,
        "answer": None,
        "answered_by": None,
        "via": None,
        "asked_at": now(),
        "ideas": list(left),
        "left_from": q["id"],
    }
    ticket["questions"].append(n)
    k = len(left)
    add_history(ticket, by, f"{k} idea{'' if k == 1 else 's'} left for later")
    return n["id"]


QUESTION_UNENCODABLE = "unencodable"  # never equal to a sha256 hex: an answer expecting it is always refused


def question_digest(q) -> str:
    """sha256 of what a person is shown of a question (id, text, options, kind, action, recommended).
    A question that cannot be encoded gives QUESTION_UNENCODABLE, which no answer is accepted against."""
    if not isinstance(q, dict):
        return QUESTION_UNENCODABLE
    shown = {k: q.get(k) for k in ("id", "text", "options", "kind", "action", "recommended")}
    for k in (
        "card",
        "shown",
        "links",
        "because",
        "if_wait",
        "facts",
        "said",
        "due",
        "ideas",
        "idea_words",
        "checks",
        "request",
    ):  # RULE A: only when present, so a question without them keeps its digest
        if q.get(k) is not None:
            shown[k] = q[k]
    try:
        canon = json.dumps(shown, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()
    except (TypeError, ValueError, UnicodeError):
        return QUESTION_UNENCODABLE


def _release_wait(root: Path, tid: str, ticket: dict, qid: str) -> None:
    """A question is settled (answered or taken back): a ticket that waited on it stops waiting."""
    from orch import runs  # runs imports tickets

    w = ticket.get("waiting_on")
    if w and w.get("kind") == "question" and w.get("ref") == qid:
        still = open_questions(ticket)
        if still:  # more questions wait: the ticket keeps waiting, on the oldest of them
            ticket["waiting_on"] = {"kind": "question", "ref": still[0]}
        else:
            ticket["waiting_on"] = None
            if ticket["status"] == "waiting":  # Working only while an agent runs; else Ready to go on
                chat = hidden_kind(ticket) is not None  # the Chat and Manager tickets are never Working
                ticket["status"] = "ready" if chat or not runs.snapshot(root, tid).held else "active"
                _keep_waits_after_question(ticket, qid, root)


def _keep_waits_after_question(ticket: dict, qid: str, root: Path) -> None:
    """ORCH-5473: the settled question woke the ticket like any one of its waits (wake_wait): the other
    waits stay, said in the history, and count again when the run ends. A start-when question was about
    its own wait on the other ticket: that one ends with the answer, as it always did."""
    q = next((x for x in ticket.get("questions") or [] if x.get("id") == qid), None)
    act = q.get("action") if isinstance(q, dict) and isinstance(q.get("action"), dict) else {}
    sw = act.get("start_when") if isinstance(act.get("start_when"), dict) else None
    left = [
        w
        for w in waits_of(ticket)
        if not (sw and w.get("kind") == "ticket" and str(w.get("ref") or "") == str(sw.get("ref") or ""))
    ]
    if not left:
        ticket.pop("waits", None)
        return
    ticket["waits"], ticket[AFTER_RUN] = left, True
    still = "; ".join(wait_words(w, root) for w in left)
    add_history(ticket, SYSTEM, f"{qid} is settled; it still waits {still}")


def _start_when_again(ticket: dict, q: dict) -> str | None:
    """ORCH-5397: the question about a dropped or unknown ticket (orch/startwhen.py) answered with words that
    are none of its answers. Nothing may happen then: the ticket was freed for any answer, went to To do and
    orch started it by itself, against words like "No, leave it for now". The same question is asked again
    in the same write, so the ticket never stops waiting and keeps its other waits. Returns the line for the
    ticket, or None when this is not that case (the answer then frees the ticket as before)."""
    from orch import startwhen

    act, w = q.get("action"), ticket.get("waiting_on")
    if (
        q.get("kind") != startwhen.QUESTION_KIND
        or not isinstance(act, dict)
        or "start_when" not in act
        or q["answer"] in q["options"]
        or ticket.get("status") != "waiting"
        or not isinstance(w, dict)
        or (w.get("kind"), w.get("ref")) != ("question", q["id"])
    ):
        return None
    n = {
        "id": _next_id(ticket["questions"], "q"),
        **{k: q[k] for k in ("text", "options", "recommended", "kind", "action", "asked_by") if k in q},
        "answer": None,
        "answered_by": None,
        "via": None,
        "asked_at": now(),
    }
    ticket["questions"].append(n)
    history.created("asked", n)  # asked on this computer, as the first one (ORCH-5298)
    ticket["waiting_on"] = {"kind": "question", "ref": n["id"]}
    return startwhen.nothing_started(ticket, n)


PICKED_UP = "Picked up the answer to "


def new_answers(root: Path, ticket: dict) -> list[dict]:
    """R2.6: answers an agent has not picked up yet. An answer is new until a `PICKED_UP` line names it or an
    agent other than the one who answered writes to the ticket after it (the agent then went on with it)."""
    ticket = history.shown_ticket(root, ticket)
    hist = [h for h in history.lines(root, ticket) if isinstance(h, dict)]
    out = []
    for q in ticket.get("questions") or []:
        at = q.get("answered_at") if isinstance(q, dict) else None
        if q.get("answer") is None or not isinstance(at, str) or taken_back_text(q) is not None:
            continue
        if any(
            h.get("text") == PICKED_UP + str(q.get("id"))
            or (
                str(h.get("by") or "").startswith("agent:")
                and h.get("by") != q.get("answered_by")
                and str(h.get("at") or "") > at
            )
            for h in hist
        ):
            continue
        out.append(q)
    return out


def _stale_question_wait(ticket: dict) -> str | None:
    """The question id a `waiting_on` still points at although it is answered or gone, else None."""
    w = ticket.get("waiting_on")
    if not isinstance(w, dict) or w.get("kind") != "question":
        return None
    q = next((x for x in ticket.get("questions") or [] if x.get("id") == w.get("ref")), None)
    return str(w.get("ref")) if q is None or q.get("answer") is not None else None


def needs_pick_up(root: Path, ticket: dict, by: str, mark: bool = True) -> bool:
    """Cheap in-memory test: would pick_up_answers write anything? (a read path calls it before any lock)"""
    if ticket.get("status") in CLOSED:
        return False
    if _stale_question_wait(ticket) is not None:
        return True
    return mark and str(by).startswith("agent:") and bool(new_answers(root, ticket))


def pick_up_answers(root: Path, tid: str, by: str, mark: bool = True) -> dict:
    """R2.6: an agent picks up the new answers (one PICKED_UP line each; mark=False: none), and a `waiting_on`
    that still points at an answered question clears (or moves to the oldest open one) as an answer would."""

    def op(ticket):
        if ticket.get("status") in CLOSED:
            return NO_WRITE
        changed = False
        if (stale := _stale_question_wait(ticket)) is not None:
            _release_wait(root, tid, ticket, stale)
            changed = True
        if mark and str(by).startswith("agent:"):
            for q in new_answers(root, ticket):
                add_history(ticket, by, PICKED_UP + str(q["id"]))
                changed = True
        return None if changed else NO_WRITE

    return apply_op(root, tid, op, by=by)[0]


TAKEN_BACK = "Taken back: "
MAX_TAKE_BACK_REASON = 300


def taken_back_text(q: dict) -> str | None:
    """ "Taken back: <reason>" for a taken-back question, else None. The one place that word is built."""
    tb = q.get("taken_back") if isinstance(q, dict) else None
    if not isinstance(tb, dict):
        return None
    return TAKEN_BACK + " ".join(str(tb.get("reason") or "").split())


def refuse_if_taken_back(q: dict) -> None:
    """The one check every answer path makes (CLI, dashboard, phone, card): taken back stays closed."""
    if (text := taken_back_text(q)) is not None:
        raise Refused(f"This question was taken back: {text[len(TAKEN_BACK) :]}")


def _refuse_owner_only(q: dict, person: bool) -> None:
    """ORCH-5363: a question marked owner_only is settled by a person's own click or terminal only."""
    if q.get("owner_only") and not person:
        raise Refused(f"{q['id']} waits for the owner: only a person answers it.")


def _settle_taken_back(ticket: dict, q: dict, reason: str, by: str, via: str | None) -> None:
    """The one place a question becomes taken back (the caller releases the wait or sets a new one)."""
    q["taken_back"] = {"at": now(), "by": by, "reason": reason}
    q["answer"], q["answered_by"], q["via"] = TAKEN_BACK + reason, by, via or env_via()
    add_history(ticket, by, TAKEN_BACK + reason)


def take_back(
    root: Path,
    tid: str,
    qid: str,
    reason: str,
    by: str,
    via: str | None = None,
    expected_question_digest: str | None = None,
) -> tuple[dict, dict, bool]:
    """A helper takes back its own question that no longer matters. The question stays in the ticket, settled
    (`taken_back` {at, by, reason}; `answer` is "Taken back: <reason>", so every reader that lists open
    questions drops it), one history line, and a `waiting_on` that pointed at it clears.
    Returns (ticket, question, changed). changed is False when the same reason was given before (a no-op).
    The phone message that removes the card hooks in here (G3b): it needs only tid and q["id"].
    expected_question_digest: the question as the person was shown it (a phone's Discard, ORCH-3336); checked
    under the ticket lock, the same as `answer`, so an edit in between is never settled unseen."""
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise Refused('A reason is needed: orch ask <ticket> --take-back q3 "why it no longer matters".')
    if len(reason) > MAX_TAKE_BACK_REASON:
        raise Refused(f"Keep the reason to one short line (at most {MAX_TAKE_BACK_REASON} characters).")

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(f"Ticket {called(ticket)} has no question {qid}. See the open ones: orch needs.")
        if (old := q.get("taken_back")) is not None:
            if isinstance(old, dict) and old.get("reason") == reason:
                return NO_WRITE
            refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered, so it cannot be taken back.")
        cli = (via or env_via()) == "cli"
        _refuse_owner_only(q, by.startswith("human:") and not (cli and agent_tool()))
        if expected_question_digest is not None and (
            expected_question_digest == QUESTION_UNENCODABLE or question_digest(q) != expected_question_digest
        ):
            raise Refused(QUESTION_CHANGED.format(qid=qid))
        _settle_taken_back(ticket, q, reason, by, via)
        _release_wait(root, tid, ticket, qid)
        return q

    def own(ticket) -> bool:  # ORCH-4727: who asked may settle its own open question on a closed ticket too
        return any(
            q.get("id") == qid and q.get("asked_by") == by and q.get("answer") is None
            for q in ticket.get("questions") or []
        )

    t, q = apply_op(root, tid, op, by=by, closed_ok=own)
    if q is None:  # NO_WRITE: the same reason again
        q = next(x for x in t["questions"] if x["id"] == qid)
        return t, q, False
    return t, q, True


def end_manager_question(root: Path, tid: str, qid: str, reason: str, by: str) -> bool:
    """ORCH-4695: the Manager's own open question ends by itself (managerrights.settle), and no other one can
    end here. False when it is answered or settled already."""

    def ours(q) -> bool:
        act = q.get("action") if isinstance(q, dict) else None
        return isinstance(act, dict) and "manager" in act and q.get("id") == qid and q.get("answer") is None

    def op(ticket):
        q = next((x for x in ticket["questions"] if ours(x)), None)
        if q is None:
            return NO_WRITE
        _settle_taken_back(ticket, q, reason, by, None)
        return True

    closed_ok = lambda ticket: any(ours(q) for q in ticket.get("questions") or [])  # noqa: E731
    return apply_op(root, tid, op, by=by, closed_ok=closed_ok)[1] is True


def reopen_question(root: Path, tid: str, qid: str, by: str, line: str) -> bool:
    """ORCH-3470: Undo of the person's discard that came with a Chat move off the ticket made for an item: the
    question is open again, unanswered, and the ticket waits on it. Returns False when there was nothing to
    undo (not settled that way, or gone)."""

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None or q.get("taken_back") is None and q.get("answer") is not None:
            return NO_WRITE  # gone, or answered by a person: nothing to undo
        q.pop("taken_back", None)
        ticket.get("ext", {}).get("relay", {}).pop("moved_off", None)
        q["answer"], q["answered_by"], q["via"] = None, None, None
        ticket["status"] = "waiting"
        ticket["waiting_on"] = {"kind": "question", "ref": qid}
        add_history(ticket, by, line)
        return q

    _, q = apply_op(root, tid, op, by=by)
    return q is not None


DISCARDED = "Discarded by the person"
QUESTION_CHANGED = "{qid} changed after it was shown. Look at the question again, then answer."


def discard(
    root: Path,
    tid: str,
    qid: str,
    by: str,
    via: str | None = None,
    expected_question_digest: str | None = None,
) -> tuple[dict, dict, bool]:
    """ORCH-3069: the person settles an open question that no longer matters (answered another way, the work
    was done elsewhere) without the helper doing anything. The same settle as a helper's take-back: the
    question stays in the ticket as "Taken back: Discarded by the person", a wait on it clears, and the ticket
    can move on. Only a person discards; a helper takes back its own question. `via`: where it came from (the
    phone, ORCH-3336), else ORCH_VIA or cli. Returns (ticket, question, changed)."""
    if not str(by).startswith("human:"):
        raise Refused(
            "Only the person discards a question. A helper takes back its own: "
            'orch ask <ticket> --take-back q3 "why it no longer matters".'
        )
    return take_back(root, tid, qid, DISCARDED, by, via, expected_question_digest)


IN_CONVERSATION = "Answered in the conversation: "
IN_CONVERSATION_VIA = "conversation"


def answered_in_conversation(root: Path, tid: str, qid: str, words: str, by: str) -> dict:
    """The person answered the helper in its own window instead of on the open card (owner, ORCH-267): the
    helper writes their words on the card and it closes. It is shown as theirs only through the helper: the
    answer reads "Answered in the conversation: <words>", answered_by stays the helper, via is "conversation".
    A card that does something on its answer (merge, start a run, release) is refused: the person answers that
    one on the card. Returns the question."""
    words = " ".join(str(words or "").split())
    if not words:
        raise Refused(
            'Write down what the person said: orch ask <ticket> --in-conversation q3 "<their words>".'
        )
    if len(words) > MAX_TAKE_BACK_REASON:
        raise Refused(f"Keep it to one short line (at most {MAX_TAKE_BACK_REASON} characters).")

    if str(by).startswith("human:"):
        raise Refused(
            "Only the helper writes down an answer from the conversation; a person answers on the card."
        )

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(f"Ticket {called(ticket)} has no question {qid}. See the open ones: orch needs.")
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(
                f"{qid} is already answered. See the ticket for the answer: orch ticket show {called(ticket)}"
            )
        if q.get("action") or q.get("kind") not in (None, "plain"):
            raise Refused(f"{qid} does something when it is answered: the person answers it on the card.")
        _refuse_owner_only(q, False)
        ownerpick.refuse_card(q, False)  # ORCH-5011: a draft is the person's own pick, as in `answer`
        if isinstance(q.get("card"), dict) and q["card"].get("kind") == "run":
            from orch import runcard

            raise Refused(runcard.OK_REFUSAL)  # only the run itself answers a run card (ORCH-848)
        at = now()
        q["in_conversation"] = {"at": at, "by": by}
        q["answer"], q["answered_by"], q["via"], q["answered_at"] = (
            IN_CONVERSATION + words,
            by,
            IN_CONVERSATION_VIA,
            at,
        )
        _release_wait(root, tid, ticket, qid)
        add_history(ticket, by, f"{qid} answered in the conversation: {words}")
        return q

    return apply_op(root, tid, op, by=by)[1]


_DEVICE: contextvars.ContextVar[str | None] = contextvars.ContextVar("orch_answer_device", default=None)


@contextlib.contextmanager
def answered_on(device: str | None):
    """The name of the phone the answers written inside came from (ORCH-4722): kept on the question as
    `device`, so the ticket says whose phone it was. Set only by the relay client, from its phone list."""
    token = _DEVICE.set(device or None)
    try:
        yield
    finally:
        _DEVICE.reset(token)


def answered_device(q: dict) -> str | None:
    """The phone's name to show beside who answered, None when there is none."""
    d = q.get("device")
    return d if isinstance(d, str) and d else None


def _device_of(by: str, via: str) -> str | None:
    """The phone's name for this answer; None when `by` is that name already (nothing to add)."""
    d = _DEVICE.get() if via == "phone" else None

    def bare(x: str) -> str:
        return re.sub(r"[^\w]+|_+", " ", x).strip().casefold()

    return d if d and bare(d) != bare(by.partition(":")[2]) else None


def answer(
    root: Path,
    tid: str,
    qid: str,
    text: str,
    by: str,
    via: str,
    *,
    expected_question_digest: str | None = None,
    decision: dict | None = None,
    person: bool = False,
    ran: bool = False,
) -> tuple[dict, dict]:
    """ran: only orch.runcard.run sets it, after it ran a run card's command for the person (ORCH-848); a
    run card's "I ran it" (or any yes) is refused without it, from every other caller.
    decision: the Review stack's structured answer (orch/review.py); `answer` is then its plain summary.
    person: a signed-in person on the dashboard (a one-time person grant) or a paired phone; only then is a
    draft card answered (ORCH-582, orch/ownerpick.py), whatever `by` and `via` say.
    expected_question_digest: question_digest of the question as the person was shown it; the answer is
    refused when the question is no longer that one, or could not be encoded. None: not checked (a caller that
    kept no digest, e.g. a relay record from before digests)."""
    if not VIA_RE.fullmatch(via):
        raise Refused("via must be a short word (a-z, 0-9, -), e.g. cli or dashboard.")
    if not text.strip():
        raise Refused("An answer needs text. Write it: orch answer <ticket> <question> '<answer>'")
    text = text.strip()

    person_click = by.startswith("human:") and (via != "cli" or not agent_tool())
    kept = None  # ORCH-5203: the name of the key a person pasted into this answer, kept for the ticket
    if person_click and decision is None:
        from orch import keepkey

        found = keepkey.in_answer(root, text)
        if found and _new_to_question(root, tid, qid, found[1]):
            if keepkey.keep_answer(root, found[0], found[1], tid, by):
                kept, text = found[0], found[2]  # the ticket, its history and the helper see the name only

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {called(ticket)} has no question {qid}. "
                f"See its questions with: orch ticket show {called(ticket)}"
            )
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered.")
        if isinstance(q.get("card"), dict) and not str(by).startswith("human:"):
            raise Refused(
                "This card waits for the owner; only they answer it. Wait for it with: orch review wait <id>"
            )
        _refuse_owner_only(q, person_click)
        ownerpick.refuse_card(q, person and str(by).startswith("human:"))
        if not ran and _claims_ran(q, text, decision):
            from orch import runcard

            raise Refused(runcard.OK_REFUSAL)
        if decision is None and isinstance(q.get("action"), dict) and "merge" in q["action"]:
            raise Refused(f"{qid} merges a pull request: answer it on the card (Merge or Not now).")
        if isinstance(q.get("action"), dict) and "add_workspace" in q["action"] and not person_click:
            raise Refused(f"{qid} adds a workspace to the chat: only the person answers it (Add or Not now).")
        if isinstance(q.get("action"), dict) and "triage" in q["action"] and not person_click:
            raise Refused(f"{qid} is the person's own pick for each ticket: only the person answers it.")
        if isinstance(q.get("action"), dict) and "manager" in q["action"] and not person_click:
            raise Refused(f"{qid} lets the Manager do something: only the person answers it.")
        if expected_question_digest is not None and (
            expected_question_digest == QUESTION_UNENCODABLE or question_digest(q) != expected_question_digest
        ):
            raise Refused(QUESTION_CHANGED.format(qid=qid))
        ans = text
        for opt in q["options"]:  # an option matches case-insensitively: store its spelling; else free text
            if isinstance(opt, str) and opt.strip().casefold() == ans.casefold():
                ans = opt  # also an option stored with a space around it (asked before ask() stripped them)
                break
        if q.get("kind") == "update:request" and ans not in q["options"]:
            # orch acts on this answer by itself: other words would be read as a no (ORCH-5608)
            raise Refused(f"{qid} takes one of its answers only. Answer with: {' / '.join(q['options'])}")
        q["answer"], q["answered_by"], q["via"] = ans, by, via
        q["answered_at"] = now()  # when, whatever `via` says (a page shows "Answered on your phone 12:34")
        q.pop("device", None)
        if device := _device_of(by, via):
            q["device"] = device
        if person_click:  # a person's own click or terminal, not a helper writing human:<name> (usage:rule)
            q["person"] = True
        else:
            q.pop("person", None)
        if decision is not None:
            q["decision"], q["at"] = dict(decision), now()
        again = _start_when_again(ticket, q)
        if again is None:
            _release_wait(root, tid, ticket, qid)
        add_history(ticket, by, f"Answered {qid}: {ans}", via)
        if again is not None:
            add_history(ticket, "orch", again)
        if kept:
            add_history(
                ticket,
                by,
                f"Kept {kept} as a key for this ticket: the answer says [key {kept}] where it was. "
                f"The helper uses it with: orch secret env {kept} -- <command>",
            )
        _ideas_left(ticket, q, decision, by)
        history.created("answers", q)  # the answer point: this question, as answered, is core's own
        # A click on the dashboard or a phone is a person even when that server was started from a helper's
        # session (its environment then shows an agent tool, which only says who runs the CLI). #1354.
        if person_click and wont_do_yes(q, ans):
            for cid in checks_of(q):
                try:
                    item = _item(ticket, cid)
                except Refused:
                    continue  # ORCH-5120: the step was removed meanwhile: the answer is kept, nothing to mark
                if not item.get("done") and not item.get("wont_do"):
                    _mark_wont_do(ticket, item["id"], by, f"Answered yes to {qid}")
            _drop_step_questions(root, ticket, by)
        if person_click and (to := _kind_yes(root, ticket, q, ans)):
            _put_kind(ticket, to, by, said_yes=True)
        return q

    adding = person_click and _asks_to_add(root, tid, qid)
    if adding:
        from orch import (
            chat_groups,
        )  # saved before the answer: a crash after it still adds (on the next sync)

        chat_groups.note_add(root, tid, qid, by)
    try:
        res = apply_op(root, tid, op, by=by, person_click=person_click)
    except BaseException:
        if adding:
            chat_groups.add_done(root, tid, qid)
        if kept and not _answer_names(root, tid, qid, kept):  # written already: the key stays
            keepkey.drop_answer(root, kept, resolve(root, tid))
        raise
    q = res[1] if isinstance(res, tuple) else res
    if str(by).startswith("human:") and isinstance(q, dict):
        from orch import ticketchats  # answering is reading (ORCH-3018): read up to the question, everywhere

        ticketchats.mark_acted(root, tid, at=q.get("asked_at") or q.get("at"))
    if isinstance(q, dict) and isinstance(q.get("action"), dict) and "add_workspace" in q["action"]:
        from orch import chat_groups  # the person's Add on an ask-to-add card adds the workspace

        chat_groups.add_from_answer(root, tid, q, by)
        chat_groups.add_done(root, tid, qid)
    if (
        isinstance(q, dict)
        and isinstance(q.get("action"), dict)
        and "start_when" in q["action"]
        and q.get("kind") == "wait:start-when"
    ):
        from orch import startwhen  # ORCH-4060: Start anyway, Drop it too, Remove the wait

        startwhen.after_answer(root, tid, q, by)
    if isinstance(q, dict) and isinstance(q.get("action"), dict) and "triage" in q["action"]:
        from orch import triagerules  # ORCH-4983: the person's pick for each line of triage's card

        triagerules.after_answer(root, tid, q, by)
    if isinstance(q, dict) and isinstance(q.get("action"), dict) and "manager" in q["action"]:
        from orch import managerrights  # ORCH-4695: on a yes the facts are checked again, then it is done

        managerrights.after_answer(root, tid, q, by)
        if isinstance(res, tuple):
            res = (load(root, tid), q)
    return res


def _new_to_question(root: Path, tid: str, qid: str, value: str) -> bool:
    """Is `qid` there, still without an answer, and without `value` in its own text or options? Asked before
    a pasted key is kept for it (ORCH-5203): a key the question shows is on the ticket already."""
    try:
        t = load(root, resolve(root, tid))
    except (Refused, OSError, ValueError):
        return False
    q = next((x for x in t.get("questions", []) if x.get("id") == qid), None)
    if not isinstance(q, dict) or q.get("answer") is not None:
        return False
    return value not in json.dumps(q, ensure_ascii=False)


def _answer_names(root: Path, tid: str, qid: str, name: str) -> bool:
    """Does the saved answer of `qid` say [key <name>]? Unreadable counts as yes: a key is never lost."""
    try:
        t = load(root, resolve(root, tid))
    except (Refused, OSError, ValueError):
        return True
    q = next((x for x in t.get("questions", []) if x.get("id") == qid), None)
    return f"[key {name}]" in str((q or {}).get("answer") or "")


def _asks_to_add(root: Path, tid: str, qid: str) -> bool:
    try:
        t = load(root, tid)
    except (Refused, OSError, ValueError):
        return False
    q = next((x for x in t.get("questions", []) if x.get("id") == qid), None)
    return isinstance(q, dict) and isinstance(q.get("action"), dict) and "add_workspace" in q["action"]


def _claims_ran(q: dict, text: str, decision: dict | None) -> bool:
    """A run card (ORCH-848) answered yes in any form other than the run itself: "I ran it", an approve or
    use decision, or anything that is not one of its other answers (no_label, its options)."""
    card = q.get("card")
    if not (isinstance(card, dict) and card.get("kind") == "run"):
        return False
    if isinstance(decision, dict):
        said = " ".join(str(decision.get("summary") or text).split()).casefold()
        return decision.get("action") in ("approve", "use", "use_with_changes") or "ran it" in said

    def norm(v: str) -> str:
        return " ".join(v.split()).casefold()

    from orch import runcard

    said = norm(text)
    no = card.get("no_label")
    # the one other answer: orch's own words (runcard.NO_LABELS), never the question's options or free text
    return not (isinstance(no, str) and no in runcard.NO_LABELS and said == norm(no))


def mark_question_sent(root: Path, tid: str, qid: str, by: str = "orch", missing: int | None = None) -> None:
    """Record when a question went to the person's phones (questions[].sent_at, once): one quiet write under
    the ticket lock; a question that is gone or already marked changes nothing. `missing` (a card): how many
    of its pictures did not go to the phones (questions[].phone_missing, left out at 0; a card sent again
    updates it)."""

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            return NO_WRITE
        n = missing if isinstance(missing, int) and not isinstance(missing, bool) and missing > 0 else 0
        if q.get("sent_at") and q.get("phone_missing", 0) == n:
            return NO_WRITE
        q.setdefault("sent_at", now())
        if n:
            q["phone_missing"] = n
        else:
            q.pop("phone_missing", None)
        return q

    apply_op(root, tid, op, by=by)


def record_answered(
    root: Path, tid: str, entry: dict, by: str, via: str, *, replaces: str | None = None, person: bool = False
) -> dict:
    """Append one already-answered questions[] entry (a Review stack decision that was not an open question:
    a Test results card, or a changed answer). Nothing is overwritten: with `replaces` the old entry only gets
    decision.replaced_by. One apply_op, one history line "Answered <qid>: <summary>"."""
    if not VIA_RE.fullmatch(via):
        raise Refused("via must be a short word (a-z, 0-9, -), e.g. cli or dashboard.")
    if not isinstance(entry.get("answer"), str) or not entry["answer"].strip():
        raise Refused("An answer needs text. Write it: orch answer <ticket> <question> '<answer>'")
    if isinstance(entry.get("card"), dict) and not str(by).startswith("human:"):
        raise Refused(
            "This card waits for the owner; only they answer it. Wait for it with: orch review wait <id>"
        )
    ownerpick.refuse_card(entry, person and str(by).startswith("human:"))
    person_click = str(by).startswith("human:") and (via != "cli" or not agent_tool())  # as answer()

    def op(ticket):
        old = None
        if replaces is not None:
            old = next((x for x in ticket["questions"] if x["id"] == replaces), None)
            if old is None or old.get("answer") is None:
                raise Refused(f"Ticket {tid} has no answered question {replaces}.")
            if (old.get("decision") or {}).get("replaced_by"):
                raise Refused(f"{replaces} was already replaced by a newer answer.")
        q = {
            "answer": None,
            "answered_by": None,
            "via": None,  # fixed key order, like ask()
            **{k: v for k, v in entry.items() if k not in ("id", "answered_by", "via", "at")},
        }
        q = {"id": _next_id(ticket["questions"], "q"), **q}
        q["answer"], q["answered_by"], q["via"], q["at"] = entry["answer"], by, via, now()
        q["answered_at"] = q["at"]
        if replaces is not None:
            q["decision"] = {**(q.get("decision") or {}), "replaces": replaces, "replaced_by": None}
            old["decision"] = {**(old.get("decision") or {}), "replaced_by": q["id"]}
        ticket["questions"].append(q)
        add_history(ticket, by, f"Answered {q['id']}: {q['answer']}", via)
        history.created("answers", q)
        if old is not None and person_click:
            _follow_changed_answer(ticket, old, q, by)
        return q

    return apply_op(root, tid, op, by=by, person_click=person_click)[1]


def patch(root: Path, tid: str, if_revision: int, data: str, by: str, *, person: bool = False) -> dict:
    """Atomic change of several fields; refused (exit 2 + current values) when `revision` changed."""
    try:
        obj = json.loads(data)
    except ValueError:
        raise Refused('A patch is a JSON object, e.g. \'{"title": "New"}\'.') from None
    if not isinstance(obj, dict) or not obj:
        raise Refused("A patch is a JSON object with at least one field.")
    if "status" in obj:
        from orch import chat

        if chat.is_helper(root):
            raise Refused("The Chat helper does not change a ticket's status.")
    bad = sorted(set(obj) - set(PATCH_FIELDS))
    if bad:
        raise Refused(f"A patch can change only: {', '.join(PATCH_FIELDS)} (not {bad[0]}).")
    if "title" in obj:
        t = obj["title"]
        if not isinstance(t, str) or not t.strip() or len(t.strip()) > 200:
            raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    for k in ("owner", "due", "note", "done_when", "summary"):
        if k in obj:
            clean_field(k, obj[k])
    texts = {
        k: obj[k] for k in ("title", "owner", "note", "done_when", "summary") if isinstance(obj.get(k), str)
    }
    if texts:  # R5.2: the same texts `orch ticket edit` scans; a patch of the status alone scans nothing
        no_secret(root, texts, "ticket")
    _no_secret_in_wait(root, obj.get("waiting_on"))  # as given: its shape is checked just below
    w = obj.get("waiting_on")
    if "waiting_on" in obj and w is not None:
        if not isinstance(w, dict) or set(w) - {"kind", "until", "ref"}:
            raise Refused("waiting_on is {kind, until} or {kind, ref}, or null.")
        w = waiting_value(str(w.get("kind")), w.get("ref"), w.get("until"))
        if w["kind"] == "ticket":
            try:  # a ticket that is not known here is taken, as before (the watcher asks about it later)
                itself = resolve(root, w["ref"]) == load(root, tid)["id"]
            except Refused:
                itself = False
            if itself:  # ORCH-5120: as `orch wait` refuses it (startwhen.check): nothing would ever wake it
                raise Refused("A ticket cannot wait on itself. Pick the other ticket it should start after.")
    if obj.get("superseded_by") and obj.get("status", "dropped") != "dropped":
        raise Refused("superseded_by goes with the status dropped (Won't do).")
    other = superseded_value(root, tid, obj.get("superseded_by")) if "superseded_by" in obj else None

    def op(ticket):
        if other and "status" not in obj and ticket["status"] != "dropped":
            raise Refused("superseded_by goes with the status dropped (Won't do).")
        if "title" in obj:
            if obj["title"].strip() != ticket.get("title"):
                ticket.pop("title_auto", None)
            ticket["title"] = obj["title"].strip()
        status = obj.get("status", ticket["status"])
        if status not in STATUSES:
            raise Refused(f"Status must be one of: {', '.join(STATUSES)}. Pick one of them and try again.")
        actor = by
        if "status" in obj:
            status, actor = finish_status(root, ticket, status, by, person)
            if status in ("open", "ready") and not actor.startswith("agent:"):
                ticket.pop("started", None)
        for k in ("owner", "due", "note", "done_when", "summary"):
            if k in obj:
                _set_field(ticket, k, obj[k])
        if "waiting_on" in obj:
            if w is not None and status != "waiting":
                # ORCH-5120: it was dropped in silence two lines below, and the patch still said "changed"
                raise Refused(
                    'waiting_on goes with the status waiting: add "status": "waiting" to the patch.'
                )
            ticket["waiting_on"] = w
            history.created("waits", w)  # ORCH-5175: set on this computer (None is not recorded)
        if status != "waiting":
            ticket["waiting_on"] = None
        if status in ("open", "ready"):  # ORCH-4656: moved out of waiting by hand: no wait comes back
            ticket.pop("waits", None)
        _keep_superseded(ticket, status, other, "superseded_by" in obj)
        old, ticket["status"] = ticket["status"], status
        if "status" in obj:
            history.created("status", ticket)  # ORCH-5298: set on this computer
        note = f" (status {old} -> {status})" if old != status else ""
        add_history(ticket, actor, "Patched " + ", ".join(sorted(obj)) + note)
        if status == "done" and old != "done":
            _note_agent_finish(ticket, actor)
        if status in ("review", "done") and old not in ("review", "done"):
            moved["finished"] = True

    moved: dict = {}
    t = apply_op(root, tid, op, if_revision=if_revision, by=by)[0]
    if moved:  # as set_status does: the space's lead hears of a finish, however it was made
        space_report(root, t, "finished")
    return t


# ---------------------------------------------------------------- agent sessions (used by the run lane)


OWN_SESSIONS_MAX = 500


def adopt_own_sessions(root: Path) -> None:
    """Run the one-time adoption of this machine's existing sessions now (if it hasn't run yet). The sync
    add-on calls this before its first fetch, so synced tickets can never take part in the adoption."""
    if not tickets_dir(root).is_dir():  # nothing to adopt; don't create the folder (the lock lives there)
        marker = root / ".orch" / "run" / "own-sessions.adopted"
        if not marker.exists():
            net.write_json(marker, {"adopted": True})
        return
    _own_sessions(root)


def _own_sessions(root: Path) -> list[dict]:
    """Read local ownership, adopting pre-record sessions once under the writer's lock."""
    with locked(root, "own-sessions"):
        return _own_sessions_locked(root)


def _own_sessions_locked(root: Path) -> list[dict]:
    """Caller holds own-sessions. After adoption, absent or corrupt records grant nothing."""
    path = root / ".orch" / "run" / "own-sessions.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        entries = []
    entries = [
        s
        for s in (entries if isinstance(entries, list) else [])
        if isinstance(s, dict)
        and valid_session_id(s.get("id"))
        and all(
            isinstance(s.get(k), str) and s[k] for k in ("id", "agent", "host", "ticket_id", "first_seen")
        )
    ]
    marker = path.with_name("own-sessions.adopted")
    if not marker.exists():
        from orch import harness, runs

        host, first_seen = runs.host(), now()
        owned = {(s["id"], s["agent"], s["host"], s["ticket_id"]) for s in entries}
        adopted = []
        # Shared tickets cannot establish local ownership, even when the hostname matches.
        # General/Chat tickets also use sessions_for and therefore have session semantics.
        candidates = []
        for p in sorted(tickets_dir(root).glob("t_*.json")):
            try:
                ticket = load(root, p.stem)  # refuses embedded id / trusted filename mismatches
            except (OSError, ValueError, Refused):
                continue
            sessions = ticket.get("sessions")
            if not isinstance(sessions, list) or not sessions:
                continue
            candidates.append((p, sessions))
        tracked = harness.tracked_ticket_paths(root) if candidates else set()
        for p, sessions in candidates:
            if tracked is None or p.relative_to(root).as_posix().casefold() in tracked:
                continue  # git failures grant no ownership
            for s in sessions:
                if (
                    not isinstance(s, dict)
                    or s.get("host") != host
                    or not valid_session_id(s.get("id"))
                    or not isinstance(s.get("agent"), str)
                    or not config.NAME_RE.fullmatch(s["agent"])
                ):
                    continue
                key = (s["id"], s["agent"], host, p.stem)
                if key not in owned:
                    adopted.append(
                        {
                            "id": s["id"],
                            "agent": s["agent"],
                            "host": host,
                            "ticket_id": p.stem,
                            "first_seen": first_seen,
                        }
                    )
                    owned.add(key)
        # Keep valid old ownership preferentially when migration reaches the cap.
        merged = {(s["id"], s["agent"], s["host"], s["ticket_id"]): s for s in adopted + entries}
        entries = list(merged.values())[-OWN_SESSIONS_MAX:]
        net.write_json(path, entries)
        net.write_json(marker, {"adopted": True})
    return entries


def _record_own_session(root: Path, tid: str, agent: str, sid: str, host: str) -> None:
    with locked(root, "own-sessions"):
        entries = _own_sessions_locked(root)
        entry = next(
            (
                s
                for s in entries
                if (s["id"], s["agent"], s["host"], s["ticket_id"]) == (sid, agent, host, tid)
            ),
            {"id": sid, "agent": agent, "host": host, "ticket_id": tid, "first_seen": now()},
        )
        entries = [s for s in entries if s != entry]
        entries.append(entry)
        # atomic temp + replace in net (never through a link); only tickets.write replaces files in here
        net.write_json(root / ".orch" / "run" / "own-sessions.json", entries[-OWN_SESSIONS_MAX:])


SESSIONS_KEPT = 10  # sessions remembered per ticket, the ones in use included (owner's choice, ORCH-363)


def _keep_last_sessions(sessions: list) -> None:
    """Forget the oldest replaced sessions so a ticket remembers at most SESSIONS_KEPT (the ones in use always
    stay; only the ids are forgotten here: the tool's own conversation file is never touched)."""
    earlier = [
        (e.get("last_used") or "", -j, i)  # same time: the earlier place in a list is the newer one
        for i, s in enumerate(sessions)
        if isinstance(s, dict)
        for j, e in enumerate(s.get("earlier") or [])
        if isinstance(e, dict)
    ]
    room = max(0, SESSIONS_KEPT - len(sessions))
    if len(earlier) <= room:
        return
    drop = {(i, -nj) for _, nj, i in sorted(earlier, reverse=True)[room:]}
    for i, s in enumerate(sessions):
        if isinstance(s, dict) and s.get("earlier"):
            s["earlier"] = [e for j, e in enumerate(s["earlier"]) if (i, j) not in drop]
            if not s["earlier"]:
                del s["earlier"]


def record_session(root: Path, tid: str, agent: str, sid: str, host: str) -> dict:
    """Remember the agent session for this agent and machine (updates last_used when it is known)."""
    if not valid_session_id(sid):
        raise Refused(
            "Invalid session id: use 1-128 letters, digits, underscores or hyphens, "
            "starting with a letter or digit."
        )

    def op(t):
        sessions = t.setdefault("sessions", [])
        for s in sessions:
            if s.get("agent") == agent and s.get("host") == host:
                if s.get("id") != sid and valid_session_id(s.get("id")):
                    # keep the replaced conversation so a person can read or continue it later
                    old = [e for e in s.get("earlier") or [] if isinstance(e, dict) and e.get("id") != sid]
                    old.insert(0, {"id": s["id"], "last_used": s.get("last_used")})
                    s["earlier"] = old
                elif s.get("earlier"):
                    s["earlier"] = [e for e in s["earlier"] if e.get("id") != sid]
                s["id"], s["last_used"] = sid, now()
                s.pop("ended", None)
                s.pop("picked", None)
                break
        else:
            sessions.append({"agent": agent, "id": sid, "host": host, "last_used": now()})
            if len(sessions) > 32:
                sessions.sort(key=lambda s: s.get("last_used", ""))
                del sessions[0 : len(sessions) - 32]
        _keep_last_sessions(sessions)

    ticket = apply_op(root, tid, op, by=SYSTEM)[0]
    _record_own_session(root, tid, agent, sid, host)
    return ticket


RUNS_KEPT = 50
RUN_ID_RE = re.compile(r"r_[a-z0-9_]{6,32}")


def _run_entry(ticket: dict, run: str) -> dict | None:
    rs = ticket.get("runs")
    if not isinstance(rs, list):
        return None
    return next((r for r in rs if isinstance(r, dict) and r.get("id") == run), None)


def run_started(root: Path, tid: str, run: str, agent: str) -> None:
    """A helper run began on the ticket: one record in `runs` (history.md 'Runs'), once per run id."""
    if not RUN_ID_RE.fullmatch(run or ""):
        return

    def op(t):
        if _run_entry(t, run) is not None:
            return NO_WRITE
        rs = t["runs"] if isinstance(t.get("runs"), list) else []
        rs.append({"id": run, "agent": agent, "started": now()})
        t["runs"] = rs[-RUNS_KEPT:]

    apply_op(root, tid, op, by=SYSTEM, keep_revision=True)


def run_ended(root: Path, tid: str, run: str, ended: str | None = None, failed: bool = False) -> None:
    """The run ended: its record gets the end time and its whole working minutes (ORCH-4717: a live session
    that stood open over night is not work); the time from start to end where the agent tool keeps no
    conversation. A run with no record (it never got going) or one that ended already is left alone.
    ended: when it ended, when that is not now. failed: it ended with an error (ORCH-5458)."""
    ended, minutes = ended or now(), None
    with contextlib.suppress(Exception):  # read before the ticket's lock is taken: a long file takes a moment
        from orch import usage

        t = load(root, tid)
        r = _run_entry(t, run)
        if r is not None and not r.get("ended"):
            start, end = (
                datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()
                for x in (r["started"], ended)
            )
            minutes = max(0, round((end - start) / 60))
            worked = usage.worked_seconds(root, t, start, end)
            if worked is not None:
                minutes = min(minutes, round(worked / 60))

    def op(t):
        r = _run_entry(t, run)
        if r is None or r.get("ended"):
            return NO_WRITE
        r["ended"] = max(ended, str(r.get("started") or ""))  # last seen before its first line: not before it
        if minutes is not None:
            r["minutes"] = minutes
        if failed:
            r["failed"] = True

    apply_op(root, tid, op, by=SYSTEM, keep_revision=True)


def _note_run_task(t: dict, cid: str) -> None:
    """`orch check done` inside a helper run (ORCH_RUN): the step goes on that run's record of this ticket."""
    r = _run_entry(t, os.environ.get("ORCH_RUN", ""))
    if r is None or r.get("ended"):
        return
    tasks = r["tasks"] if isinstance(r.get("tasks"), list) else []
    if cid not in tasks and len(tasks) < 200:
        r["tasks"] = [*tasks, cid]


def end_sessions(root: Path, tid: str, keep_picked: bool = False) -> None:
    """ORCH-4721: the ticket is finished, so its conversations are over: the next start is fresh from the
    ticket. keep_picked: not one a person just picked to go on with (session_history.reopen)."""

    def op(t):
        if hidden_kind(t):
            return NO_WRITE  # Chat and the Manager keep their conversation
        rows = [
            s
            for s in t.get("sessions") or []
            if isinstance(s, dict) and not s.get("ended") and not (keep_picked and s.get("picked"))
        ]
        if not rows:
            return NO_WRITE
        for s in rows:
            s["ended"] = now()
            s.pop("picked", None)

    apply_op(root, tid, op, by=SYSTEM, keep_revision=True)


def pick_session(root: Path, tid: str, agent: str, sid: str, host: str) -> None:
    """A person picked this conversation to go on with: the next start continues it, finished or not."""
    record_session(root, tid, agent, sid, host)

    def op(t):
        for s in t.get("sessions") or []:
            if s.get("agent") == agent and s.get("host") == host and s.get("id") == sid:
                s["picked"] = True

    apply_op(root, tid, op, by=SYSTEM, keep_revision=True)


def session_row(ticket: dict, agent: str, host: str) -> dict:
    """The ticket's `sessions` row of this agent on this machine ({} when there is none)."""
    return next(
        (
            s
            for s in ticket.get("sessions") or []
            if isinstance(s, dict) and s.get("agent") == agent and s.get("host") == host
        ),
        {},
    )


def sessions_for(root: Path, tid: str, ticket: dict, agent: str, host: str) -> str | None:
    """Resume local sessions for the trusted file/resolve id, never the peer-controlled ticket id."""
    owned = {(s["id"], s["agent"], s["host"], s["ticket_id"]) for s in _own_sessions(root)}
    for s in ticket.get("sessions") or []:
        if (
            isinstance(s, dict)
            and valid_session_id(s.get("id"))
            and s.get("agent") == agent
            and s.get("host") == host
            and (s["id"], agent, host, tid) in owned
        ):
            return s.get("id")
    return None


from orch.tickets_files import (  # noqa: E402, F401
    _CHANGED_CACHE,
    _WORK_FIELDS,
    ATTACH_AUDIO,
    ATTACH_IMAGES,
    ATTACH_MAX,
    ATTACH_ORIGINALS,
    ATTACH_REFUSED,
    ATTACH_TEXT,
    FEEDBACK_DIR,
    FOUND_FILE,
    LONG_TEXT,
    LONG_TEXT_FIELD,
    LONG_TEXT_MAX,
    PASTED_NAME,
    REQUEST_FILES_MAX,
    RESULT_LINE,
    RESULT_LINES_MAX,
    _add_request_file,
    _art_rel,
    _attach_file,
    _attach_write,
    _files_dir_raw,
    _is_found_copy,
    _name_chars,
    _nofollow_link,
    _open_artifacts_fd,
    _plain_place,
    _proof_name,
    _proof_source,
    _publish,
    _result_by,
    _same_bytes,
    _stat_key,
    _sweep_parts,
    _too_big,
    already_in_results,
    artifacts_dir,
    artifacts_dir_raw,
    artifacts_list,
    artifacts_path,
    attach,
    attach_check,
    attach_file,
    attach_name,
    check_attach,
    files_dir,
    files_dir_locked,
    names_file,
    note_results,
    other_files,
    own_copy,
    proof_changed,
    proof_present,
    proof_source,
    remove_attached,
    size_text,
)
from orch.tickets_status import (  # noqa: E402, F401
    _DUE_TIME,
    ACCEPTED_LINE,
    AFTER_RUN,
    AGENT_FINISH_TEXT,
    AUTO_SENT_BACK_LINE,
    CHANGES_LINE,
    CLOSED,
    DRAFT_TO_CHECK,
    DUE_MSG,
    GENERAL_REFUSAL,
    GENERAL_REFUSED,
    KIDS_DONE,
    KIDS_MESSAGE,
    KIDS_WAIT,
    MANAGER_REFUSAL,
    NO_PICTURE_LINE,
    NOT_STARTED_TEXT,
    PAST_WAIT_GRACE,
    PREPARE_NO_STATUS,
    PULL_WAIT_MESSAGE,
    QUIET_HOURS,
    RECHECK_HINT,
    RECHECK_TEXT,
    REVIEWER,
    REVIEWER_VIA,
    SENT_BACK_LINE,
    SESSION_REFUSAL,
    STOPPED_TEXT,
    STUCK_HOURS,
    WAITING_NO_REASON,
    _check_not_too_early,
    _check_pr_wait,
    _check_proof,
    _check_result_pictures,
    _check_waits_on_something,
    _clean_no_picture,
    _clear_one,
    _finish_target,
    _hidden_refusal,
    _keep_superseded,
    _new_wait,
    _no_secret_in_wait,
    _note_agent_finish,
    _one_line,
    _preparing_agent,
    _undo_person,
    _utc,
    _wait_id,
    _waits_on_open_kids,
    _waits_on_open_pulls,
    _when_words,
    accept_for_owner,
    accept_review,
    accepted_by_reviewer,
    active_waits,
    agent_stopped,
    ask_for_changes,
    children_counts,
    children_of,
    children_wait,
    clean_due,
    clear_wait_if,
    due_label,
    finish_status,
    hidden_kind,
    is_hidden,
    kids_count,
    kids_finished,
    kids_open_text,
    kind_label,
    mark_working,
    note_history,
    open_children,
    overdue,
    plain_wait,
    pr_ref,
    quiet_label,
    quiet_since,
    reads_a_pull,
    recheck_hint,
    resume_after_start_wait,
    set_status,
    settle_waits,
    stuck_why,
    superseded_value,
    undo_reviewer_accept,
    undo_reviewer_send_back,
    unmerged_pulls,
    unmerged_text,
    wait_for_signin,
    wait_for_start,
    wait_head,
    wait_words,
    waiting_value,
    waits_for_kids,
    waits_of,
    wake_wait,
)
from orch.tickets_status import wait as wait  # noqa: E402
from orch.tickets_steps import (  # noqa: E402, F401
    _ABBR,
    _EVIDENCE_FIELD_WORDS,
    _EVIDENCE_NOT_SCANNED,
    _EVIDENCE_REF_WORDS,
    _NEGATIVE_LEAD,
    _REMOVED_STEP,
    _RUN_KEYS,
    _SKIP_RE,
    _TEST_WORD_RE,
    _WONT_WORDS_RE,
    _YES,
    WONT_DO_AGENT,
    _asks_to_leave_out,
    _check_can_finish,
    _check_record_fields,
    _clean_covers,
    _clear_doing,
    _failed_twice,
    _follow_changed_answer,
    _git_head,
    _guard_question,
    _is_run,
    _item,
    _latest,
    _mark_wont_do,
    _next_id,
    _next_step_id,
    _open_wont_do,
    _output_tail,
    _person_only,
    _ran_at_ok,
    _refuse_if_wont_do,
    _up_after_failures,
    _wont_do_canon,
    _wont_do_steps,
    answered_wont_do_yes,
    canon,
    check_add,
    check_done,
    check_edit,
    check_exists,
    check_move,
    check_note,
    check_record,
    check_remove,
    check_reopen,
    check_start,
    check_stop,
    check_takes_evidence,
    check_wont_do,
    checks_done,
    checks_of,
    checks_split,
    covered,
    doing_stale,
    done_when_parts,
    ev_failed,
    evidence_hints,
    is_guard,
    loosely_named,
    merge_refresh,
    norm_words,
    parse_evidence,
    progress_text,
    proof_label,
    proof_state,
    ref_add,
    ref_remove,
    ref_set,
    refuse_secret_in_evidence,
    sentences,
    trim_runs,
    wont_do_from_yes,
    wont_do_yes,
)
