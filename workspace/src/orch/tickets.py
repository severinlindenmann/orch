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
import shlex
import stat
import sys
import tempfile
import time
import unicodedata
import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import (
    config,
    diag,
    history,
    macheld,
    net,
    ownerpick,
    people,
    personid,
    procs,
    saferead,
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


def checks_done(ticket: dict) -> tuple[int, int]:
    c = ticket.get("checklist", [])
    return sum(1 for x in c if x.get("done") or x.get("wont_do")), len(c)


def checks_split(ticket: dict) -> tuple[int, int, int]:
    """(done with proof, won't do, total): a ticket's steps, declined ones counted apart."""
    c = ticket.get("checklist", [])
    return (
        sum(1 for x in c if x.get("done")),
        sum(1 for x in c if x.get("wont_do") and not x.get("done")),
        len(c),
    )


def progress_text(ticket: dict) -> str:
    """'2 of 4 done', or '3 done, 1 won't do' when steps were declined: never '4 of 4' for work not done."""
    done, wont, total = checks_split(ticket)
    if not total:
        return ""
    return f"{done} done, {wont} won't do" if wont else f"{done} of {total} done"


def _latest(evs: list[dict], key: str) -> dict | None:
    """The newest command evidence that carries `key` (a recorded run; later ones replace earlier ones)."""
    return next((e for e in reversed(evs) if e.get("type") == "command" and e.get(key) is not None), None)


_RUN_KEYS = frozenset({"exit", "ran_at", "files_sig"})  # what marks command evidence as a recorded run


def ev_failed(evs: list[dict]) -> bool:
    """A recorded failure: the newest recorded run says exit != 0. No exit recorded = unknown, never
    failed."""
    ev = _latest(evs, "exit")
    return ev is not None and type(ev["exit"]) is int and ev["exit"] != 0


def norm_words(text: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text.lower()).split())


def covered(part: str, cover: str) -> bool:
    """One contains the other at word boundaries (the shorter one at least 3 characters)."""
    a, b = norm_words(part), cover
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 3 and f" {short} " in f" {long_} "


def loosely_named(part: str, texts: list[str]) -> bool:
    """A task text names a Done when part by meaning, not link: at least 70% of the part's words (3+ letters,
    at least 3 of them) are in that one task's text. Lets a reworded Done when keep its finished tasks."""
    words = {w for w in norm_words(part).split() if len(w) >= 3}
    if len(words) < 3:
        return False
    return any(len(words & set(norm_words(t).split())) * 10 >= len(words) * 7 for t in texts)


_NEGATIVE_LEAD = frozenset(
    {"nothing", "no", "not", "never", "without", "nobody", "none", "dont", "doesnt", "isnt"}
)


def is_guard(part: str) -> bool:
    """A part that says what must NOT happen ("nothing changed on the server"): no task can cover it, so it
    is never asked for (ORCH-3271)."""
    words = norm_words(part.replace("'", "").replace("\u2019", "")).split()
    return bool(words) and words[0] in _NEGATIVE_LEAD


# A dot that ends no sentence, with the space and the character after it: "order no. 4711", "e.g. Inter".
_ABBR = re.compile(
    r"(?<!\w)(?:(?:e\.\s?g|i\.\s?e|z\.\s?B|d\.\s?h|u\.\s?a|bzw|vs|ca|approx|Dr|Mr|Mrs|Ms|Prof|St)\.\s+."
    r"|(?:no|nos|nr|art|fig|p|pp|vol|ch)\.\s+\d)$",
    re.I,
)


def sentences(text: str) -> list[str]:
    """The sentences of a text; the dot of an abbreviation ends none (ORCH-5160)."""
    out, start = [], 0
    for m in re.finditer(r"(?<=[.!?])\s+", text):
        if not _ABBR.search(text[: m.end() + 1]):
            out.append(text[start : m.start()])
            start = m.end()
    return [*out, text[start:]]


def done_when_parts(done_when: str) -> list[str]:
    """done_when split into its parts: one per line, ';' or sentence end. Plain and cheap on purpose."""
    parts = []
    for line in done_when.splitlines():
        for chunk in line.split(";"):
            parts += sentences(chunk.strip())
    return [p.strip() for p in parts if norm_words(p)]


def proof_state(ticket: dict, root: Path | None = None, cache: bool = False) -> dict:
    """Honest proof summary of a ticket. Reads files only (files_sig), runs nothing from the ticket.
    per_item: id -> passed | failed | changed | note | missing.
    failed = the newest recorded run (`orch check record`) has exit != 0 (also on a task not done);
    done + any proof that is not a note = passed; done + note proof only = note; not done = missing.
    changed (done, needs `root`): the newest recorded run has a files_sig and files_sig(root) is different now
    (a stored flag is never trusted). The current signature is computed at most once per call, only when a
    recorded signature exists; `cache` reuses it for a few seconds (polled pages).
    uncovered: the parts of done_when that no task `covers` (Won't do tasks cover nothing, as on the Review
    card; a part is covered when a task's covers text
    and the part contain one another, ignoring case and punctuation, or when one task's own text holds
    70% of the part's words); one hint when done_when cannot be
    split and nothing is linked. level: ok | note | warn | fail, so views never parse `line`."""
    from orch import filesig

    items = [c for c in ticket.get("checklist") or [] if isinstance(c, dict) and isinstance(c.get("id"), str)]
    per: dict[str, str] = {}
    current: list = []

    def moved(ev: dict) -> bool:
        if root is None:
            return False
        if not current:
            current.append(filesig.cached_sig(root) if cache else filesig.files_sig(root))
        return current[0] is not None and current[0] != ev["files_sig"]

    for c in items:
        evs = [e for e in c.get("evidence") or [] if isinstance(e, dict)]
        # the newest recorded run decides; one without a fingerprint (git slow or missing) is unknown, so an
        # older run's fingerprint never makes a fresh run look "changed"
        sig_ev = next((e for e in reversed(evs) if e.get("type") == "command" and _RUN_KEYS & e.keys()), None)
        if ev_failed(evs):
            per[c["id"]] = "failed"
        elif not c.get("done"):
            per[c["id"]] = "missing"
        elif sig_ev is not None and isinstance(sig_ev.get("files_sig"), str) and moved(sig_ev):
            per[c["id"]] = "changed"
        elif any(e.get("type") != "note" for e in evs):
            per[c["id"]] = "passed"
        else:
            per[c["id"]] = "note" if evs else "missing"
    done_when = ticket.get("done_when")
    # a Won't do task covers nothing: the Review card (review.check_parts) shows its part as missing, so the
    # check at the move to Review must not count it either (ORCH-4425)
    covers = [
        norm_words(c["covers"]) for c in items if isinstance(c.get("covers"), str) and not c.get("wont_do")
    ]
    # a finished task with evidence that the helper linked to a part proves it, in any words
    for c in items:
        if c.get("done") and c.get("evidence") and isinstance(c.get("proves"), list):
            covers += [norm_words(q) for q in c["proves"] if isinstance(q, str)]
    covers = [c for c in covers if c]
    uncovered: list[str] = []
    if isinstance(done_when, str) and done_when.strip():
        parts = done_when_parts(done_when)
        texts = [c["text"] for c in items if isinstance(c.get("text"), str) and not c.get("wont_do")]
        uncovered = [
            p
            for p in parts
            if not is_guard(p) and not any(covered(p, c) for c in covers) and not loosely_named(p, texts)
        ]
        if not parts and not covers:
            uncovered = ["Done when isn't linked to tasks"]
    n = {k: list(per.values()).count(k) for k in ("passed", "failed", "changed", "note")}

    def plural(count: int, word: str) -> str:
        return f"{count} {word}" + ("" if count == 1 else "s")

    if n["failed"]:
        line, level = f"{plural(n['failed'], 'task')} failed", "fail"
    elif n["changed"]:
        line, level = "Changes haven't been checked yet", "warn"
    elif uncovered:
        count = len(uncovered)
        one = count == 1 or uncovered == ["Done when isn't linked to tasks"]
        noun = "1 part" if one else f"{count} parts"
        line = f'{noun} of "Done when" {"has" if one else "have"} no task'
        level = "warn"
    elif n["passed"] or n["note"]:
        bits = ([f"{plural(n['passed'], 'task')} with evidence"] if n["passed"] else []) + (
            [plural(n["note"], "note")] if n["note"] else []
        )
        line, level = " · ".join(bits), "ok" if n["passed"] else "note"
    else:
        line, level = "No evidence yet", "note"
    return {"per_item": per, "uncovered": uncovered, "line": line, "level": level}


def _git_head(root: Path) -> str | None:
    """The workspace folder's HEAD commit, or None (no git, no commit, git unhappy). Read-only, short."""
    try:
        from orch import safegit

        rc, out, _ = safegit.run(
            ["rev-parse", "--verify", "-q", "HEAD^{commit}"], root, 3, read_only=True, filters=False
        )
    except Exception:  # noqa: BLE001 - a suggestion only: no git means no commit suggestion
        return None
    return out if rc == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out or "") else None


def called(ticket: dict) -> str:
    """The ticket as a person names it (WS-1), for a sentence they read; its inside id only when it has no
    short name (ORCH-5693)."""
    return ticket.get("key") or ticket["id"]


def evidence_hints(root: Path | None, ticket: dict, cids: list[str]) -> list[str]:
    """One ready-to-run `orch check done` line per step that is done without evidence (R2.2, R2.7). The ref is
    a suggestion only: the pull request linked on the ticket, else the last commit here, else a note to fill
    in. The agent checks it fits the step before running it."""
    pr = sha = None
    if root is not None:
        from orch import reviewer

        try:
            pr = next(iter(reviewer.pr_urls(root, ticket)), None)
        except Exception:  # noqa: BLE001 - a suggestion only
            pr = None
        sha = None if pr else _git_head(root)
    ref = f"--pr {pr}" if pr else f"--commit {sha}" if sha else '--note "<what shows it is done>"'
    key = ticket.get("key") or ticket.get("id") or "<ticket>"
    return [f"  orch check done {key} {cid} {ref}" for cid in cids]


def _check_can_finish(ticket: dict, root: Path | None = None) -> None:
    open_ = [c["id"] for c in ticket["checklist"] if not c.get("done") and not c.get("wont_do")]
    if open_:
        raise Refused(
            f"Not done: {', '.join(open_)} is not checked yet. Finish it, then check it with evidence.",
            hint=f'orch check done <ticket> {open_[0]} --note "<what you did and what shows it>"',
        )
    bad = [c["id"] for c in ticket["checklist"] if not c.get("evidence") and not c.get("wont_do")]
    if bad:
        hints = evidence_hints(root, ticket, bad)
        source = "" if hints[0].endswith('"<what shows it is done>"') else " (a suggestion: check it fits)"
        raise Refused(
            f"Not done: {', '.join(bad)} is checked without evidence. "
            f"Add evidence that fits each step{source}:\n" + "\n".join(hints)
        )
    no_summary = not str(ticket.get("summary") or "").strip()
    if no_summary and ticket.get("status") not in ("review", "done"):
        # a ticket already in Review is accepted as it is: the summary was due when it got there
        raise Refused(
            "Not done: the ticket has no summary yet. Write it and finish in one command "
            "(at most 200 characters): "
            'orch ticket status <ticket> done --summary "<what was done and what is left>"'
        )


def reads_a_pull(ticket: dict) -> bool:
    """A review ticket orch made itself (a security review, the Reviewer's second look): the pull request it
    links is the one it reads, never its own work."""
    from orch import lookreview, secreview  # both import this module

    return str(ticket.get("title") or "").startswith((secreview.TITLE.split("#")[0], lookreview.TITLE))


def unmerged_pulls(ticket: dict) -> list[str]:
    """ORCH-5893: the ticket's linked pull requests still to be merged, as orch last saw them: its
    work has not arrived, so it is not Done yet. None for a review orch made itself (reads_a_pull): that merge
    waits for the review. One GitHub does not find is nothing to wait for."""
    if reads_a_pull(ticket):
        return []
    out: list[str] = []
    for r in ticket.get("refs") or []:
        if not isinstance(r, dict) or r.get("kind") != "github-pr":
            continue
        m = PR_WAIT_URL.match(str(r.get("url") or "").strip())
        if m and r.get("status") not in (*PR_FINAL, "not found") and m.group(0) not in out:
            out.append(m.group(0))
    return out


def unmerged_text(urls: list[str]) -> str:
    """ "pull request #12 is not merged yet", or how many."""
    if len(urls) == 1:
        return f"pull request #{urls[0].rsplit('/', 1)[-1]} is not merged yet"
    return f"{len(urls)} pull requests are not merged yet"


PULL_WAIT_MESSAGE = (
    "Not merged yet, so not Done: the ticket waits for the pull request and a helper finishes it after the "
    "merge. Nothing more to do now."
)


def _waits_on_open_pulls(root: Path, ticket: dict, by: str) -> bool:
    """ORCH-6147: a helper finished a ticket whose pull request is still open. It is not Done (ORCH-5893), so
    orch sets the wait itself (True): a refusal that only named `orch wait` came after instructions that say
    to queue the pull request and finish. Refused as before when nothing here can wake that wait."""
    pulls = unmerged_pulls(ticket)
    if not pulls:
        return False
    try:
        _check_pr_wait(root, ticket, pulls[0])
    except Refused:
        pass
    else:
        wait_for = {"kind": "pr", "ref": pulls[0]}
        if ticket.get("waiting_on") != wait_for:  # asked again while it waits: no second line
            ticket.pop("waits", None)
            ticket["waiting_on"] = wait_for
            history.created("waits", wait_for)  # ORCH-5175: set on this computer
            number = pulls[0].rsplit("/", 1)[-1]
            add_history(ticket, by, f"{by} sent it on; it waits for pull request #{number}")
        return True
    key = ticket.get("key") or ticket.get("id") or "<ticket>"
    # ORCH-6229: nothing can wake a pull request wait here, so never advise one: orch would refuse it
    later = f"orch wait {key} --until <time>"
    merged = f"orch ref set {key} {pulls[0]} --status merged"
    raise Refused(
        f"Not done: {unmerged_text(pulls)}, and nothing here tracks that. Wait for a time: {later}. "
        f"Merged or closed already: {merged}",
        hint=f"{later}\nMerged or closed already: {merged}",
    )


def open_questions(ticket: dict) -> list[str]:
    """Plain questions nobody answered yet (an add-on's own questions are its business). Ideas left for later
    (ORCH-2186, `left_from`) wait for the person without holding up the ticket."""
    return [
        q["id"]
        for q in ticket.get("questions") or []
        if q.get("answer") is None and q.get("kind") in (None, "plain") and not q.get("left_from")
    ]


def _check_not_too_early(root: Path, ticket: dict) -> None:
    """An agent never finishes a ticket while its own question is open or a person's new input has not
    reached it yet: that work is not done (round 8 Nov: "never close a ticket too early")."""
    open_ = open_questions(ticket)
    if open_:
        raise Refused(
            f"Not done: {', '.join(open_)} is not answered yet. Wait for the answer.",
            hint="orch ticket status <ticket> waiting\n"
            f'The question no longer matters: orch ask <ticket> --take-back {open_[0]} "<why>"',
        )
    from orch import runs  # runs imports tickets

    tid = ticket["id"]
    if runs.unread_for_finish(root, tid):
        ref, rec = ticket.get("key") or tid, runs.read(root, tid)
        if rec and os.environ.get("ORCH_RUN") == rec.get("run"):
            raise Refused(
                f"Not done: new input for {ref} has not reached you yet; read it with: orch run input {ref}"
            )
        raise Refused(
            f"Not done: new input for {ref} has not been read yet; you can read it with: "
            f"orch run input {ref} and then go on."
        )


GENERAL_REFUSAL = "The Chat is not a ticket: it is never finished, dropped or reopened."
MANAGER_REFUSAL = "The Manager is not a ticket: it is never finished, dropped or reopened."
SESSION_REFUSAL = "A session without a ticket is not a ticket: it is never finished, dropped or reopened."


def hidden_kind(ticket: dict) -> str | None:
    """'general' (Chat), 'manager', or a session without a ticket ('empty' helper, 'terminal'; ORCH-364) for
    the hidden tickets that hold a conversation, never a piece of work: no status moves, never Working. None
    for every other ticket."""
    if ticket.get("general") is True:
        return "general"
    if ticket.get("manager") is True:
        return "manager"
    if ticket.get("session") in HIDDEN_SESSIONS:
        return str(ticket["session"])
    return None


def is_hidden(ticket) -> bool:
    """A hidden ticket (Chat, Manager, a session without a ticket): never in the ticket list."""
    return isinstance(ticket, dict) and hidden_kind(ticket) is not None


def _hidden_refusal(ticket: dict) -> str:
    kind = hidden_kind(ticket)
    return (
        MANAGER_REFUSAL
        if kind == "manager"
        else SESSION_REFUSAL
        if kind in HIDDEN_SESSIONS
        else GENERAL_REFUSAL
    )


GENERAL_REFUSED = (
    "open",
    "review",
    "done",
    "dropped",
    "active",
)  # finish, reopen, Working; waiting and ready stay


DRAFT_TO_CHECK = "a ticket with a draft, mockup or design waits for the owner's review"


PREPARE_NO_STATUS = (
    "This ticket is being prepared: Prepare never changes its status. It stays in Backlog until a person "
    "starts it."
)


def _preparing_agent(root: Path, tid: str, by: str, person: bool = False) -> bool:
    """A helper (not a person) acts on a ticket a prepare-only run works on now (ORCH-741)."""
    if person or not (agent_tool() or by.startswith("agent:")):
        return False
    from orch import prepare

    return prepare.running_prepare(root, tid)


def finish_status(
    root: Path, ticket: dict, status: str, by: str, person: bool = False, no_picture: str | None = None
) -> tuple[str, str]:
    """_finish_target, then ORCH-4328: an agent's visual work moves to Review only with a picture of the
    result (never the person's own picture or a before picture)."""
    old = ticket.get("status")
    target, actor = _finish_target(root, ticket, status, by, person)
    if target in ("review", "done") and actor.startswith("agent:") and old not in ("review", "done"):
        _check_result_pictures(root, ticket, actor, no_picture)
        _check_proof(root, ticket, actor)
    elif no_picture is not None:
        _clean_no_picture(no_picture)
    return target, actor


def _clean_no_picture(reason: str) -> str:
    from orch import pictures

    if reason not in pictures.NO_PICTURE:
        raise Refused("--no-picture is one of: " + ", ".join(pictures.NO_PICTURE) + ".")
    return reason


def _check_result_pictures(root: Path, ticket: dict, by: str, no_picture: str | None) -> None:
    """ORCH-4328 (owner picked plan A on ORCH-3588): refused (exit 2) when the work is visual and no task or
    card shows the result; `--no-picture ci-only|not-visible-yet` lets it through with that reason in red on
    Review. Pictures on no task are named only in that refusal (ORCH-4726): once a task shows the result, the
    others are on the Files tab and need no warning."""
    from orch import pictures

    if no_picture is not None:
        _clean_no_picture(no_picture)
    res = pictures.check(root, ticket)
    key = ticket.get("key") or ticket["id"]
    if res["visual"] and not res["results"]:
        if not no_picture:
            raise Refused(pictures.refusal(res, key))
        kind = kind_label(ticket)
        same = sum(
            1
            for t in list_all(root)
            if t.get("id") != ticket["id"] and isinstance(t.get("no_picture"), dict) and kind_label(t) == kind
        )
        ticket["no_picture"] = {"reason": no_picture, "by": by[:100], "at": now()}
        count = f" ({same + 1} {kind} tickets without one so far)" if same else ""
        add_history(ticket, by, f"{NO_PICTURE_LINE}{pictures.NO_PICTURE[no_picture]}{count}")
        return
    if res["results"]:
        ticket.pop("no_picture", None)


def _check_proof(root: Path, ticket: dict, by: str) -> None:
    """ORCH-4329 stage 1: the must-proofs of the kind of work. Missing ones send the work back at once
    (exit 2, one round on the counter the reviewers share); out of rounds it goes on with the points marked.
    The points land on the ticket for its Review card either way."""
    from orch import proofcheck, reviewer

    if proofcheck.by_program(root, ticket, by):
        ticket.pop("proof_check", None)  # never an older check's points on the card
        return
    res = proofcheck.check(root, ticket)
    tid = ticket["id"]
    done = reviewer.rounds(root, tid)
    if res["missing"] and not reviewer.out_of_rounds(done):
        n = reviewer.add_round(root, tid)  # its own file: kept although the move is refused
        raise Refused(proofcheck.refusal(res, ticket.get("key") or tid, n), hint=proofcheck.hint(res, ticket))
    ticket["proof_check"] = proofcheck.record(ticket, res, now(), done if res["missing"] else 0)
    text = res["line"]
    if res["missing"]:
        said = reviewer.sent_back_text(done)
        text += f" {said[:1].upper()}{said[1:]}: it is yours now."
    add_history(ticket, by, text[: proofcheck.LINE_MAX])


NO_PICTURE_LINE = "No picture of the result: "


def kind_label(ticket: dict) -> str:
    k = kind(ticket)
    return KINDS[k] if k else "unsorted"


def _waits_on_open_kids(root: Path, ticket: dict, by: str) -> bool:
    """ORCH-4302: a helper finished a ticket whose sub-tickets are still open: it stays in sight and waits for
    them (True); the last sub-ticket sends it on (kids_finished)."""
    kids = kids_count(root, ticket["id"])
    if not kids["open"]:
        return False
    if not waits_for_kids(ticket):  # asked again while it waits: no second line
        ticket["waiting_on"] = {"kind": "tickets", "ref": ticket["id"]}
        add_history(ticket, by, f"{by} sent it on; {KIDS_WAIT.format(**kids)}")
    return True


def _finish_target(root: Path, ticket: dict, status: str, by: str, person: bool = False) -> tuple[str, str]:
    """person: a signed-in person (the dashboard's one-time grant); only then does a ticket that carries a
    draft become Done (ORCH-582). An agent's Done goes to Review instead, also with agents may finish on."""
    if status != ticket.get("status") and _preparing_agent(root, ticket["id"], by, person):
        raise Refused(PREPARE_NO_STATUS)  # every status write of set_status and patch passes here
    if hidden_kind(ticket) and status in GENERAL_REFUSED:  # the ONE status guard (agent, person, wrapper)
        raise Refused(_hidden_refusal(ticket))
    if agent_tool():  # an agent in the environment counts as an agent whatever --by says
        by = "agent:" + str(agent_tool())
    if status == "done" and ticket["status"] != "done" and ownerpick.carries_draft(ticket):
        if by.startswith("agent:"):
            _check_not_too_early(root, ticket)
            _check_can_finish(ticket, root)
            if _waits_on_open_kids(root, ticket, by):  # ORCH-4615: a draft epic waits like any other
                return "waiting", by
            line = f"{by} finished the work and sent it to Review: {DRAFT_TO_CHECK}"
            add_history(ticket, by, line, moved=(ticket["status"], "review"))
            return "review", by
        ownerpick.refuse_ticket(ticket, person)
    if status in ("done", "review") and by.startswith("agent:") and ticket["status"] != status:
        _check_not_too_early(root, ticket)
        if status == "done":
            _check_can_finish(ticket, root)
        if _waits_on_open_kids(root, ticket, by):
            return "waiting", by
    if status == "waiting" and by.startswith("agent:") and not hidden_kind(ticket):
        _check_waits_on_something(root, ticket)
    if status == "done" and by.startswith("agent:"):
        _check_can_finish(ticket, root)
        if not config.agents_may_finish(root):
            line = f"{by} finished the work and sent it to Review"
            add_history(ticket, by, line, moved=(ticket["status"], "review"))
            return "review", by
        if ticket["status"] != "done":
            if _waits_on_open_pulls(root, ticket, by):  # ORCH-5893: only here it would really be Done
                return "waiting", by
    return status, by


WAITING_NO_REASON = (
    "Waiting needs something to wait on, or the person sees Waiting with no reason. "
    "Blocked or need an answer: "
    'orch ask {key} "<what blocks you and what you need>" --option "<answer>" --option "<other answer>" '
    '--recommend "<answer>". Waiting for a time: orch wait {key} --until {time}.'
)


def _check_waits_on_something(root: Path, ticket: dict) -> None:
    """ORCH-602: an agent moves its ticket to Waiting only with a question, a time or a thing to wait on.
    A helper blocked by its tool's sandbox set Waiting with only a summary line (ORCH-548, ORCH-549, 18 Nov):
    the ticket sat in Waiting with no card and no reason shown. A person may still set Waiting by hand."""
    if ticket.get("waiting_on") or open_questions(ticket):
        return
    from orch import watch  # it imports tickets

    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT09:00")
    raise Refused(
        watch.waiting_hint(root, ticket)
        + WAITING_NO_REASON.format(key=ticket.get("key") or ticket.get("id") or "<id>", time=tomorrow)
    )


AGENT_FINISH_TEXT = "finished by the helper (helpers may finish is on)"


def _note_agent_finish(ticket: dict, actor: str) -> None:
    """The ticket is becoming Done: when an agent does it (only with `agents_may_finish`, decided in
    finish_status), the history says why it could."""
    if actor.startswith("agent:"):
        add_history(ticket, actor, AGENT_FINISH_TEXT)


def note_history(root: Path, tid: str, by: str, text: str, via: str | None = None) -> None:
    """One history line, nothing else changes (e.g. a phone answer that was too late)."""
    apply_op(root, tid, lambda ticket: add_history(ticket, by, text, via), by=by)


def accept_review(
    root: Path, tid: str, by: str, via: str = "phone", *, person: bool = False, open_kids: int = 0
) -> dict:
    """A person accepts a ticket in Review: Review -> Done, like the dashboard's Accept. Refused for an agent
    (an agent in the environment, or any `by` that is not human:) and when the ticket is not in Review, so a
    second accept is refused. The relay's phone path calls it for an answer to the current review question
    (relay._apply_review_answer). person: a signed-in person or a paired phone; a ticket that carries a draft
    is accepted only then, checked under the ticket's lock (ORCH-582). open_kids: how many open sub-tickets
    the person was shown on the button they pressed; another number than now is refused (ORCH-4615)."""
    if not by.startswith("human:") or agent_tool():
        raise Refused("Only a person can accept.")

    def op(ticket):
        if hidden_kind(ticket):
            raise Refused(_hidden_refusal(ticket))
        if ticket["status"] != "review":
            raise Refused(
                "This ticket is not waiting for your review. See what is: orch ticket list --status review"
            )
        ownerpick.refuse_ticket(ticket, person)
        kids = kids_count(root, ticket["id"])
        if kids["open"] != open_kids:
            raise Refused(
                f"{kids_open_text(kids)}. Look at the card again, then answer."
                if kids["open"]
                else "Its sub-tickets are finished now. Look at the card again, then answer."
            )
        ticket["status"] = "done"
        ticket["waiting_on"] = None
        add_history(ticket, by, "Status review -> done", via)
        if kids["open"]:
            add_history(ticket, by, f"Closed with {kids_open_text(kids)}; they stay open", via)

    return apply_op(root, tid, op, by=by)[0]  # apply_op takes the copy away (worktrees.on_closed)


REVIEWER = "agent:reviewer"  # the Reviewer role (reviewer.py): acts for the owner, never as a person
REVIEWER_VIA = "reviewer"
ACCEPTED_LINE = "Accepted for you by the Reviewer: "
SENT_BACK_LINE = "Sent back by the Reviewer: "
AUTO_SENT_BACK_LINE = "Sent back by the Auto Reviewer: "  # autoreview.py writes it; runs: seen input
CHANGES_LINE = "Asked for changes: "  # how a person's change request reads in History (runs: seen input)


def accepted_by_reviewer(root: Path, ticket: dict) -> bool:
    """Done, and the line that made it Done is the Reviewer's (the owner may still send it back)."""
    if ticket.get("status") != "done":
        return False
    for h in reversed(history.lines(root, ticket)):
        if isinstance(h, dict) and re.fullmatch(r"Status \w+ -> done", str(h.get("text", ""))):
            return h.get("by") == REVIEWER
    return False


def accept_for_owner(
    root: Path, tid: str, reasons: str, auto: str | None = None, if_revision: int | None = None
) -> dict:
    """The Reviewer accepts a ticket in Review for the owner (Review -> Done), only while the owner turned it
    on (`workflow.reviewer`), every task is done with evidence and no question waits. The history says who did
    it and why: a role acting for the owner, not a second approver (R4.1). The owner can send it back.
    auto: the Auto Reviewer's point-by-point line (ORCH-425): then its switch or Away mode must be on, the
    ticket
    must still be the revision it looked at, and ownerpick.refuse_auto runs inside the write."""
    from orch import autoreview

    if auto is not None and not autoreview.active(root):
        raise Refused("The Auto Reviewer is off here. Turn it on on the Review page.")
    if auto is None and not config.reviewer_on(root):
        raise Refused("The Reviewer is off here. Turn it on: orch config set workflow.reviewer on")
    why = _one_line(reasons)

    def op(ticket):
        if hidden_kind(ticket):
            raise Refused(_hidden_refusal(ticket))
        if ticket["status"] != "review":
            raise Refused("This ticket is not in Review any more. Look at it again to see where it is now.")
        ownerpick.refuse_ticket(
            ticket, person=False
        )  # ORCH-582: a draft is the owner's, never the Reviewer's
        if auto is not None:
            ownerpick.refuse_auto(ticket, root)  # Human review needed on: never the Auto Reviewer's
        _check_can_finish(ticket, root)
        if open_questions(ticket):
            raise Refused("A question on this ticket still waits for an answer.")
        kids = kids_count(root, ticket["id"])
        if kids["open"]:  # ORCH-4615: only a person closes a ticket over its open sub-tickets
            raise Refused(f"{kids_open_text(kids)}: only a person closes it before they are finished.")
        ticket["status"] = "done"
        ticket["waiting_on"] = None
        if auto is not None:
            add_history(ticket, REVIEWER, auto, REVIEWER_VIA)
        add_history(ticket, REVIEWER, "Status review -> done", REVIEWER_VIA)
        line = autoreview.AUTO_ACCEPTED_LINE if auto is not None else ACCEPTED_LINE
        add_history(ticket, REVIEWER, line + why, REVIEWER_VIA)

    return apply_op(root, tid, op, by=REVIEWER, if_revision=if_revision)[0]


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


def _undo_person(by: str) -> None:
    if not by.startswith("human:") or agent_tool():
        raise Refused("Only a person can undo what the Reviewer did.")


def undo_reviewer_accept(root: Path, tid: str, by: str) -> dict:
    """ORCH-425: a person undoes the Reviewer's accept: Done -> Review, with Human review needed on, so
    neither
    the Auto Reviewer nor Away mode accepts it again (the plain Reviewer looks at it again only when it
    changes).
    Refused when the ticket is no longer Done by the Reviewer's line (a person decided since)."""
    from orch import autoreview

    _undo_person(by)

    def op(ticket):
        if not accepted_by_reviewer(root, ticket):
            raise Refused("This ticket is not Done by the Reviewer any more, so there is nothing to undo.")
        ticket["status"] = "review"
        ticket.pop("human_review", None)
        add_history(ticket, by, "Status done -> review")
        add_history(ticket, by, autoreview.UNDONE_LINE + "the Reviewer's accept; back in Review for you, "
                    "with “I review the result” on.")  # fmt: skip

    return apply_op(root, tid, op, by=by)[0]


def undo_reviewer_send_back(root: Path, tid: str, cid: str, by: str) -> dict:
    """ORCH-425: a person undoes the Reviewer's send-back before a helper took it: the Reviewer's task goes
    (the
    history keeps it), the ticket is in Review again with Human review needed on. The caller took the queued
    note away (autoreview._undo_send_back)."""
    from orch import autoreview

    _undo_person(by)

    def op(ticket):
        item = next((c for c in ticket["checklist"] if c.get("id") == cid), None)
        was = ticket["status"]
        if item is None or item.get("done") or was not in ("ready", "open"):
            raise Refused("A helper already took what the Reviewer asked, so it cannot be undone.")
        ticket["checklist"] = [c for c in ticket["checklist"] if c.get("id") != cid]
        ticket["status"] = "review"
        ticket.pop("human_review", None)
        add_history(ticket, by, f"Status {was} -> review")
        what = _one_line(item.get("text"), 120)
        add_history(ticket, by, autoreview.UNDONE_LINE + f"the Reviewer's send-back ({what}); "
                    "back in Review for you, with “I review the result” on.")  # fmt: skip

    return apply_op(root, tid, op, by=by)[0]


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


def _one_line(text: str, limit: int = 300) -> str:
    return " ".join(str(text or "").split())[:limit]


def ask_for_changes(
    root: Path,
    tid: str,
    text: str,
    by: str,
    *,
    via: str | None = None,
    phone: str | None = None,
    pid: str | None = None,
    guard=None,
    if_revision: int | None = None,
    line: str | None = None,
    extra: str | None = None,
) -> dict:
    """A person sends a Review ticket back with a note, in ONE step: the note becomes a task, the ticket is
    Ready (Working only when a run claims it) and the note is queued as the person's own input, so the
    automation host starts exactly one run for it (a person's pending input is what starts runs; #287).
    A ticket the Reviewer accepted for the person (Done) can be sent back the same way.
    The Reviewer itself (by REVIEWER) sends a Review ticket back once when work is missing (reviewer.py).
    The Auto Reviewer (ORCH-425) passes `guard` (ownerpick.refuse_auto, run inside the write), the revision it
    looked at, its own history `line` and its point-by-point line (`extra`)."""
    role = by == REVIEWER
    if (guard or if_revision is not None or line or extra) and not role:
        raise Refused("Only the Reviewer sends back this way.")
    if not role and (not by.startswith("human:") or agent_tool()):
        raise Refused("Only a person can ask for changes.")
    note = (text or "").strip()
    if not note:
        raise Refused("Say what should change.")
    if len(note) > 2000:
        raise Refused("A note for changes is at most 2000 characters.")
    from orch import phone_results

    short = phone_results.cut_hidden(root, note, 200)

    def may_send_back(ticket) -> bool:
        return ticket["status"] == "review" or (not role and accepted_by_reviewer(root, ticket))

    def op(ticket):
        if not may_send_back(ticket):
            raise Refused("This ticket is not waiting for your review.")
        if guard is not None:
            guard(ticket)
        item = {"id": _next_step_id(root, ticket), "text": note, "done": False, "evidence": []}
        if not role:
            item["origin"] = "change_request"  # structured: the dashboard shows "You asked: <note>"
        ticket["checklist"].append(item)
        ticket["status"] = "ready"  # any wait the ticket has is not this review's: left as it is
        if extra:
            add_history(ticket, by, extra, REVIEWER_VIA)
        said = line or (SENT_BACK_LINE if role else CHANGES_LINE)
        add_history(ticket, by, said + short, REVIEWER_VIA if role else via)

    from orch import runs  # runs imports tickets

    if not may_send_back(load(root, tid)):
        raise Refused("This ticket is not waiting for your review.")
    # Queue the note first, then commit the ticket: a failure of either leaves nothing half done.
    item = runs.pending_add(
        root,
        tid,
        by,
        "event" if role else "message",
        note,
        REVIEWER_VIA if role else via or env_via(),
        pid,
        phone=phone,
    )
    try:
        return apply_op(root, tid, op, by=SYSTEM, if_revision=if_revision)[0]
    except BaseException:
        runs.pending_discard(root, tid, item["id"])
        raise


def mark_working(root: Path, tid: str, by: str, agent_label: str) -> None:
    def op(ticket):
        if hidden_kind(ticket):
            return NO_WRITE
        was_started = ticket.get("started") is True
        ticket["started"] = True
        w = ticket.get("waiting_on") or {}
        if ticket["status"] not in ("open", "ready", "review") and not (
            ticket["status"] == "waiting"
            and (w.get("start") is True or w.get("signin") is True or isinstance(w.get("hold"), str))
        ):  # a start that was waiting for a sign-in (wait_for_start, wait_for_signin) or held by an add-on
            # (startask.hold, ORCH-4047) is Working again
            return NO_WRITE if was_started else None
        ticket["status"] = "active"
        ticket["waiting_on"] = None
        add_history(ticket, by, f"{agent_label} started")

    try:
        apply_op(root, tid, op, by=SYSTEM)
    except (Refused, FileNotFoundError):
        if ticket_path(root, tid).exists():
            raise


STOPPED_TEXT = "The helper stopped before the work was finished. Continue goes on where it left off."
# ORCH-235: a ticket moved to Working by hand that no helper ever started is To do again,
# without claiming one ran
NOT_STARTED_TEXT = "No helper started on it, so it is back in To do. Press Start to begin."


def agent_stopped(
    root: Path, tid: str, by: str, still_running=None, say: bool = True, text: str | None = None
) -> bool:
    """No agent works on the ticket any more: a Working ticket is Ready again (Working is shown only while
    an agent runs). still_running() is asked under the ticket lock, so a run that started meanwhile wins.
    Returns True when the ticket was moved."""

    def op(ticket):
        if hidden_kind(ticket):
            return NO_WRITE
        if ticket["status"] != "active" or (still_running is not None and still_running()):
            return NO_WRITE
        left = waits_of(ticket)
        if left:  # ORCH-4656: one of several waits woke it; the run ended, it waits on the others again
            ticket["status"], ticket["waiting_on"] = "waiting", wait_head(left)
            add_history(ticket, by, "Waiting again " + "; ".join(wait_words(w, root) for w in left))
            return True
        if ticket.get("checklist") and children_wait(root, ticket):
            # ORCH-4615: its own steps are done and only its sub-tickets are open: it waits for them. As Ready
            # the dispatcher started a helper on it again and again with nothing to do.
            ticket["status"], ticket["waiting_on"] = "waiting", {"kind": "tickets", "ref": ticket["id"]}
            kids = kids_count(root, ticket["id"])
            add_history(ticket, by, f"The helper stopped; {KIDS_WAIT.format(**kids)}")
            return True
        ticket["status"] = "ready"
        ticket["waiting_on"] = None
        if say:
            add_history(ticket, by, text or STOPPED_TEXT)
        return True

    try:
        return apply_op(root, tid, op, by=SYSTEM)[1] is True
    except (Refused, FileNotFoundError):
        if ticket_path(root, tid).exists():
            raise
        return False


def wait_for_start(root: Path, tid: str, reason: str, by: str) -> None:
    """The agent is not up (it needs a sign-in, or failed to start): the ticket is Waiting with that reason,
    never Working. Only a Working ticket is moved."""

    def op(ticket):
        if ticket["status"] != "active":
            return NO_WRITE
        ticket["status"] = "waiting"
        ref = (reason.strip() or "The helper did not start")[:200]
        ticket["waiting_on"] = {"kind": "external", "ref": ref, "start": True}
        history.created("waits", ticket["waiting_on"])  # ORCH-5298: set on this computer (renew.go_on asks)
        if by.startswith("agent:") and by[6:].strip():  # ORCH-4159: the page names the helper that ran
            ticket["waiting_on"]["agent"] = by[6:].strip()[:60]
        add_history(ticket, by, "Waiting: the helper is not up")

    try:
        apply_op(root, tid, op, by=SYSTEM)
    except (Refused, FileNotFoundError):
        if ticket_path(root, tid).exists():
            raise


def wait_for_signin(root: Path, tid: str, line: str, by: str) -> bool:
    """ORCH-3774: a start that did not happen because the helper tool is signed out (an answer that would
    start it): the ticket is Waiting with one plain line, the same word on its page, the list and the CLI,
    and goes on by itself once the sign-in works (renew.go_on). Done and Working tickets are left alone.
    Returns True when it was moved."""

    def op(ticket):
        if hidden_kind(ticket) or ticket["status"] not in ("open", "ready", "review", "waiting"):
            return NO_WRITE
        w = ticket.get("waiting_on") or {}
        if ticket["status"] == "waiting" and not (w.get("start") is True or w.get("kind") == "question"):
            return NO_WRITE  # a dated or outside wait keeps its own reason; one for the sign-in is said once
        ticket["status"] = "waiting"  # never "start": nothing failed to start, nothing was started
        ticket["waiting_on"] = {"kind": "external", "ref": line[:200], "signin": True}
        history.created("waits", ticket["waiting_on"])  # ORCH-5298: set on this computer (renew.go_on asks)
        add_history(ticket, by, f"No helper started: {line}")
        return True

    try:
        return apply_op(root, tid, op, by=SYSTEM)[1] is True
    except (Refused, FileNotFoundError):
        if ticket_path(root, tid).exists():
            raise
        return False


def resume_after_start_wait(root: Path, tid: str, by: str) -> None:
    """The agent is up now: a ticket that wait_for_start put in Waiting is Working again."""

    def op(ticket):
        w = ticket.get("waiting_on") or {}
        if ticket["status"] != "waiting" or (w.get("start") is not True and w.get("signin") is not True):
            return NO_WRITE
        ticket["status"] = "active"
        ticket["waiting_on"] = None
        add_history(ticket, by, "The helper is up")

    try:
        apply_op(root, tid, op, by=SYSTEM)
    except (Refused, FileNotFoundError):
        if ticket_path(root, tid).exists():
            raise


RECHECK_TEXT = "Please run the checks again and record them with orch check record."  # as the dashboard's
RECHECK_HINT = "Run the checks again and record them with orch check record."  # next step, never a refusal


def recheck_hint(root: Path, tid: str, status: str, by: str) -> str | None:
    """An agent sends a ticket to Review while a step's proof is changed or failed: the move goes through, and
    the command prints this as its next step. Never a block, never a loop."""
    if status != "review" or not (agent_tool() or by.startswith("agent:")):
        return None
    t = load(root, tid)
    if t.get("status") == "review" or hidden_kind(t):
        return None
    if not {"changed", "failed"} & set(proof_state(t, root)["per_item"].values()):
        return None
    return RECHECK_HINT


def superseded_value(root: Path, tid: str, other) -> str | None:
    """The ticket that replaces `tid` (Superseded: Won't do because another ticket does the work). Its id,
    from an id or a key; None clears. Refused for the ticket itself or a ticket that does not exist."""
    if other is None or other == "":
        return None
    if not isinstance(other, str):
        raise Refused("superseded_by is a ticket id or key, or null.")
    oid = resolve(root, other.strip())
    if not isinstance(oid, str) or not ID_RE.fullmatch(oid) or not ticket_path(root, oid).is_file():
        raise Refused(f"Ticket {other} doesn't exist. Run `orch ticket list` to see your tickets.")
    if oid == tid:
        raise Refused("A ticket cannot replace itself.")
    return oid


def _keep_superseded(ticket: dict, status: str, other: str | None, given: bool) -> None:
    """superseded_by lives only on a dropped ticket: any other status clears it."""
    if status != "dropped":
        ticket.pop("superseded_by", None)
    elif given:
        if other:
            ticket["superseded_by"] = other
        else:
            ticket.pop("superseded_by", None)


def set_status(
    root: Path,
    tid: str,
    status: str,
    by: str,
    superseded_by: str | None = None,
    *,
    person: bool = False,
    no_picture: str | None = None,
) -> dict:
    status = status_name(status)
    if status not in STATUSES:
        raise Refused(f"Status must be one of: {', '.join(STATUSES)}. Pick one of them and try again.")
    if superseded_by is not None and status != "dropped":
        raise Refused("--superseded-by goes with the status dropped (Won't do).")
    other = superseded_value(root, tid, superseded_by) if superseded_by is not None else None
    from orch import copyfiles

    copyfiles.gather(root, tid)  # ORCH-4726: files made in a working copy show on the ticket

    def op(ticket):
        target, actor = finish_status(root, ticket, status, by, person, no_picture)
        _keep_superseded(ticket, target, other, superseded_by is not None)
        if other and target == "dropped":
            add_history(ticket, actor, f"Superseded by {other}")
        if target in ("open", "ready") and not actor.startswith("agent:"):
            ticket.pop("started", None)
        if target in ("open", "ready"):  # ORCH-4656: moved out of waiting by hand: no wait comes back
            ticket.pop("waits", None)
        elif target == "active" and ticket["status"] == "waiting" and waits_of(ticket):
            ticket[AFTER_RUN] = True  # woken (the time pass: --clear --until, then active): the rest stay
        if target != "waiting":
            ticket["waiting_on"] = None
        elif isinstance(ticket.get("waiting_on"), dict):
            ticket["waiting_on"].pop("start", None)  # a person's choice: no hook turns it back
        old = ticket["status"]
        ticket["status"] = target
        history.created("status", ticket)  # ORCH-5298: set on this computer (history.status_here)
        if old != target and target == status:
            add_history(ticket, actor, f"Status {old} -> {target}")
        if target == "done" and old != "done":
            _note_agent_finish(ticket, actor)
        if target in ("review", "done") and old not in ("review", "done"):
            moved["finished"] = True
            if actor.startswith("agent:") and isinstance(ticket.get("proof_check"), dict):
                moved["challenge"] = True  # ORCH-4329: checked by the program, so the challenger looks too
        note_results(root, ticket, _result_by(by))

    moved: dict = {}
    t = apply_op(root, tid, op, by=by)[0]  # apply_op takes the copy away of a done/closed ticket
    if moved:
        space_report(root, t, "finished")
    if moved.get("challenge"):
        from orch import challenger

        with contextlib.suppress(Exception):  # its own process; a start problem never holds the move
            challenger.start(root, t["id"])
    return t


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


DUE_MSG = "due must be a date like 2026-11-10 or a time like 18:30."
_DUE_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?|(\d{1,2}:\d{2})")


def clean_due(text: str, today: str | None = None) -> str:
    """One spelling in the `due` field: `YYYY-MM-DD` (a day) or `YYYY-MM-DDTHH:MM` (local wall time, no
    zone). Input also takes `YYYY-MM-DD HH:MM` and `HH:MM` (= today, local). Anything else is refused."""
    m = _DUE_TIME.fullmatch(text.strip())
    if not m:
        raise Refused(DUE_MSG)
    day, hm, only = m.groups()
    if only:
        day, hm = today or datetime.now().strftime("%Y-%m-%d"), only
    try:
        datetime.strptime(day, "%Y-%m-%d")
        if hm:
            datetime.strptime(hm, "%H:%M")
    except ValueError:
        raise Refused(DUE_MSG) from None
    return f"{day}T{int(hm[:-3]):02d}:{hm[-2:]}" if hm else day


def _when_words(at: datetime, now: datetime) -> str:
    """A local time in plain words: "18:30" (today), "Mon 18:30" (within a week), "1 Dec 2026, 18:30".
    Same wording as the dashboard helper `whenWords` (web/helpers.js)."""
    gap = (at.date() - now.date()).days
    hm = at.strftime("%H:%M")
    if gap == 0:
        return hm
    if abs(gap) < 7:
        return f"{at.strftime('%a')} {hm}"
    return f"{at.day} {at.strftime('%b %Y')}, {hm}"


def due_label(due: str | None, status: str = "open", now: datetime | None = None) -> str | None:
    """The plain words for a due WITH a time: "Due 18:30" (today), "Due Mon 16 Nov, 18:30" (another day),
    "Late since 18:30" (past, ticket still active). None for no due or a date-only due (callers keep their day
    wording). Same wording as the dashboard helper `dueWords` (web/helpers.js)."""
    if not due or "T" not in str(due):
        return None
    try:
        at = datetime.strptime(str(due), "%Y-%m-%dT%H:%M")
    except ValueError:
        return None
    now = now or datetime.now()
    late = at < now and status not in ("done", "dropped")
    words = _when_words(at, now)
    if 0 < abs((at.date() - now.date()).days) < 7:  # ORCH-240: which Monday? the day of the month too
        words = f"{at.strftime('%a')} {at.day} {at.strftime('%b')}, {at.strftime('%H:%M')}"
    return f"{'Late since' if late else 'Due'} {words}"


QUIET_HOURS = 6  # a working ticket with no history line for this long is "quiet" (fixed, no setting: R4.4)


def quiet_since(ticket: dict, now: datetime | None = None) -> str | None:
    """G2: the UTC time (`YYYY-MM-DDTHH:MM:SSZ`) of the newest history line (else updated/created time) when
    the ticket is Working (status active) and that is more than QUIET_HOURS ago; otherwise None. Read-only,
    computed from the history: nothing is stored. The one place the dashboard and the CLI both ask."""
    if ticket.get("status") != "active":
        return None
    stamps = [
        h.get("at")
        for h in ticket.get("history") or []
        if isinstance(h, dict) and isinstance(h.get("at"), str)
    ] or [v for v in (ticket.get("updated_at"), ticket.get("created_at")) if isinstance(v, str)]
    newest = None
    for text in stamps:
        try:
            at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if newest is None or at > newest[0]:
            newest = (at, text)
    if newest is None:
        return None
    if (now or datetime.now(UTC)) - newest[0] <= timedelta(hours=QUIET_HOURS):
        return None
    return newest[0].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


STUCK_HOURS = (
    24  # a question unanswered or a Working ticket without news this long counts as stuck (fixed: R4.4)
)


def overdue(ticket: dict, now: datetime | None = None) -> bool:
    """Past its due date (local time like the due itself): a date-only due from the next day on, a due with a
    time from that minute on; never for a finished or dropped ticket."""
    due = ticket.get("due")
    if not isinstance(due, str) or not due or ticket.get("status") in ("done", "dropped"):
        return False
    now = now or datetime.now()
    try:
        if "T" in due:
            return datetime.strptime(due, "%Y-%m-%dT%H:%M") < now.replace(tzinfo=None)
        return datetime.strptime(due, "%Y-%m-%d").date() < now.date()
    except ValueError:
        return False


def _utc(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def stuck_why(ticket: dict, now: datetime | None = None) -> str | None:
    """ORCH-189, the one Stuck rule beside a stuck helper (which only the run knows): "question" when a
    question has waited more than STUCK_HOURS, "quiet" when a Working ticket had no news that long, "overdue"
    past its due date; None otherwise and for finished, dropped or in-Review tickets. Read-only, nothing is
    stored."""
    status = ticket.get("status")
    if status in ("done", "dropped", "review"):
        return None
    if now is None:
        utc_now, local = datetime.now(UTC), None
    elif now.tzinfo is None:  # a plain time is taken as UTC here and as local time for the due date
        utc_now, local = now.replace(tzinfo=UTC), now
    else:
        utc_now, local = now.astimezone(UTC), now.astimezone().replace(tzinfo=None)
    limit = timedelta(hours=STUCK_HOURS)
    for q in ticket.get("questions") or []:
        if not isinstance(q, dict) or q.get("answer") is not None or q.get("taken_back"):
            continue
        sent = _utc(q.get("asked_at") or q.get("sent_at") or q.get("at"))
        if sent is not None and utc_now - sent > limit:
            return "question"
    since = quiet_since(ticket, utc_now)
    if since and utc_now - (_utc(since) or utc_now) > limit:
        return "quiet"
    if overdue(ticket, local):
        return "overdue"
    return None


def quiet_label(since: str | None, now: datetime | None = None) -> str | None:
    """The words "Quiet since 09:20" (local time; "Mon 09:20" on another day). None when not quiet.
    Same words as the dashboard helper `quietWords`."""
    if not since:
        return None
    try:
        at = datetime.fromisoformat(since.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return None
    return f"Quiet since {_when_words(at, now or datetime.now())}"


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


_PICKED_ACTIONS = ("use", "use_with_changes", "approve")


def picked_card(ticket: dict) -> dict | None:
    """ORCH-5511: the ticket's newest draft or choice card (not taken back, not replaced by a newer answer)
    when the person picked on it: an option, with or without changes, or yes to the one draft. None while
    that card is open or was answered with no (none of these, send back): a new card is right then."""
    for q in reversed(ticket.get("questions") or []):
        if (
            not isinstance(q, dict)
            or not isinstance(q.get("card"), dict)
            or q["card"].get("kind") not in ("draft", "choice")
            or q.get("taken_back") is not None
        ):
            continue
        decision = q.get("decision") if isinstance(q.get("decision"), dict) else {}
        if decision.get("replaced_by"):
            continue
        return q if q.get("answer") is not None and decision.get("action") in _PICKED_ACTIONS else None
    return None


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


_REMOVED_STEP = re.compile(r"Removed step c([0-9]+) ")


def _next_id(items: list[dict], prefix: str) -> str:
    nums = [int(i["id"][1:]) for i in items if re.fullmatch(prefix + r"[0-9]+", str(i.get("id", "")))]
    return f"{prefix}{max(nums, default=0) + 1}"


def _next_step_id(root: Path, ticket: dict) -> str:
    """The next step id, never one a removed step had (ORCH-3725): its history lines would read as the new
    step. The removal's own history line keeps the number."""
    gone = [
        int(m.group(1))
        for h in history.lines(root, ticket)
        if isinstance(h, dict) and (m := _REMOVED_STEP.match(str(h.get("text", ""))))
    ]
    nxt = _next_id(ticket["checklist"], "c")
    return f"c{max(int(nxt[1:]), max(gone, default=0) + 1)}"


# ---------------------------------------------------------------- checklist


def _item(ticket: dict, cid: str) -> dict:
    """The task named `cid`. A plain number N is the task c<N> (checks are named c1, c2, ...)."""
    cid = str(cid)
    ids = [c["id"] for c in ticket["checklist"]]
    if cid not in ids and cid.isdecimal() and f"c{int(cid)}" in ids:
        cid = f"c{int(cid)}"
    item = next((c for c in ticket["checklist"] if c["id"] == cid), None)
    if item is None:
        have = f" This ticket has {ids[0]}..{ids[-1]}." if ids else " This ticket has no checks yet."
        raise Refused(
            f"Ticket {called(ticket)} has no check {cid}. Checks are named c1, c2, ...{have} "
            f"Run `orch ticket show {called(ticket)}` to see them."
        )
    return item


def proof_label(ev: dict) -> str:
    """Short name of one piece of proof: title, else file name, else the ref; plus its result text."""
    if ev.get("title"):
        label = str(ev["title"])
    elif ev.get("type") == "file":
        label = str(ev.get("ref", "")).replace("\\", "/").rsplit("/", 1)[-1]
    else:
        label = str(ev.get("ref", ""))
    if ev.get("text"):
        label += f" ({ev['text']})" if ev.get("type") == "file" else f" · {ev['text']}"
    return label


def _clean_covers(covers: str | None) -> str | None:
    """`covers`: the quoted part of done_when a task covers, 1 to 300 characters; None = not given."""
    if covers is None:
        return None
    line = " ".join(covers.split())
    if not 1 <= len(line) <= TEXT_FIELD_MAX:
        raise Refused(f"--covers is a short quote of 'Done when' (1 to {TEXT_FIELD_MAX} characters).")
    return line


def check_add(root: Path, tid: str, text: str, by: str, covers: str | None = None) -> tuple[dict, dict]:
    if not text.strip():
        raise Refused("A checklist item needs text. Say what to do: orch check add <ticket> '<text>'")
    covers = _clean_covers(covers)
    no_secret(root, {"text": text, "covers": covers}, "task")

    def op(ticket):
        item = {"id": _next_step_id(root, ticket), "text": text.strip(), "done": False, "evidence": []}
        if covers:
            item["covers"] = covers
        ticket["checklist"].append(item)
        add_history(ticket, by, f"Added check {item['id']}")
        return item

    return apply_op(root, tid, op, by=by)


def parse_evidence(raw: str) -> dict:
    try:
        ev = json.loads(raw)
    except ValueError:
        raise Refused('Evidence must be JSON, e.g. \'{"type":"pr","ref":"PR #88"}\'.') from None
    if not isinstance(ev, dict) or ev.get("type") not in EVIDENCE_TYPES:
        raise Refused(f"Evidence type must be one of: {', '.join(EVIDENCE_TYPES)}.")
    if not isinstance(ev.get("ref"), str) or not ev["ref"].strip():
        raise Refused(
            "Evidence needs a ref (PR, commit, file, URL, command or note text). Add one and run it again."
        )
    if "role" in ev and ev["role"] not in ROLES:
        raise Refused(f"An evidence role is one of: {', '.join(ROLES)}.")
    if "text" in ev and not isinstance(ev["text"], str):
        raise Refused("Evidence text must be a string.")
    if "summary" in ev:
        raw = ev["summary"]
        line = " ".join(raw.split()) if isinstance(raw, str) else ""
        if not 1 <= len(line) <= EVIDENCE_SUMMARY_MAX or not line.isprintable():
            raise Refused(
                f"A step summary (--summary) is one line of 1 to {EVIDENCE_SUMMARY_MAX} printable "
                f"characters; this one has {len(line)}"
                + ("" if line.isprintable() else " and a control character")
                + ". Shorten it and put the details in --note."
            )
        ev["summary"] = line
    _check_record_fields(ev)
    return ev


def _ran_at_ok(v) -> bool:
    if not isinstance(v, str) or not RAN_AT.fullmatch(v):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _check_record_fields(ev: dict) -> None:
    """Optional fields of a recorded check (`orch check record`): exit, ran_at, files_sig, output_tail.
    Data only."""
    if "exit" in ev and (type(ev["exit"]) is not int or not -255 <= ev["exit"] <= 255):
        raise Refused("A recorded exit code is a whole number from -255 to 255.")
    if "ran_at" in ev and not _ran_at_ok(ev["ran_at"]):
        raise Refused("ran_at is a UTC time like 2026-11-09T14:30:00Z.")
    if "files_sig" in ev and not (isinstance(ev["files_sig"], str) and SIG.fullmatch(ev["files_sig"])):
        raise Refused("files_sig is a hex string of 16 to 128 characters.")
    if "output_tail" in ev and not (
        isinstance(ev["output_tail"], str) and len(ev["output_tail"]) <= TAIL_MAX
    ):
        raise Refused(f"output_tail is text of at most {TAIL_MAX} characters.")
    for k in ("ref", "output_tail"):
        if isinstance(ev.get(k), str) and UNSAFE_TEXT.search(ev[k]):
            raise Refused(f"{k} must not contain control or direction-changing characters.")


def canon(entry) -> str:
    return json.dumps(entry, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _is_run(e) -> bool:
    return isinstance(e, dict) and e.get("type") == "command" and _ran_at_ok(e.get("ran_at"))


def trim_runs(evidence: list) -> list:
    """Recorded runs (command evidence with a well-formed ran_at, see _ran_at_ok): keep the newest
    RUNS_PER_REF per command text and at most RUNS_PER_CHECK runs per check, oldest runs dropped first, so a
    loop of `orch check record` cannot grow a ticket without bound. Order of runs: (ran_at, canonical JSON).
    Notes and every other kind of proof are never dropped because of runs. The sync add-on's merge has the
    same rule (orch_sync.merge.trim_runs, parity-tested) so every replica ends with the same entries."""
    key = lambda i: (evidence[i]["ran_at"], canon(evidence[i]))  # noqa: E731
    by_ref: dict[str, list[int]] = {}
    for i, e in enumerate(evidence):
        if _is_run(e):
            by_ref.setdefault(str(e.get("ref")), []).append(i)
    drop: set[int] = set()
    for idx in by_ref.values():
        idx.sort(key=key)
        drop.update(idx[:-RUNS_PER_REF])
    live = sorted((i for idx in by_ref.values() for i in idx if i not in drop), key=key)
    drop.update(live[:-RUNS_PER_CHECK])  # over the cap only the oldest runs go; other proof is never touched
    return [e for i, e in enumerate(evidence) if i not in drop]


def _clear_doing(item: dict) -> None:
    for k in ("state", "by", "at"):
        item.pop(k, None)


# how an evidence field reads in a refusal; `ref` reads by the evidence type
_EVIDENCE_REF_WORDS = {
    "note": "note",
    "command": "command",
    "url": "link",
    "pr": "pull request",
    "commit": "commit",
    "file": "file name",
}
_EVIDENCE_FIELD_WORDS = {"output_tail": "output", "summary": "summary", "title": "title", "text": "text"}
# fields parse_evidence checks against a fixed shape (a list, an int, a time, hex), so they hold no free text.
# `by` and `at` are NOT here: a caller can set them (--evidence JSON) and nothing checks their shape.
_EVIDENCE_NOT_SCANNED = {"type", "role", "exit", "ran_at", "files_sig"}


def refuse_secret_in_evidence(root: Path, evidence: list) -> None:
    """R5.2 (#942): evidence can leave this computer later (sync, the relay, a phone, a share), so every
    evidence write runs the one scanner first. `evidence`: evidence objects or their JSON text (anything else
    is left to parse_evidence). A hit refuses with the kind and the field, never the value; nothing is
    written. Strict: saved keys that cannot be compared refuse too (the send-only skip is not for writes)."""
    from orch import secretscan

    for raw in evidence:
        ev = raw
        if isinstance(raw, str):
            try:
                ev = json.loads(raw)
            except ValueError:
                ev = raw  # not JSON: still scanned as text, parse_evidence refuses it afterwards
        if not isinstance(ev, dict):
            secretscan.refuse_if_secret_in(root, {"evidence": str(ev)}, "evidence", verb="saved", strict=True)
            continue
        body = {}
        for k, v in ev.items():
            if k in _EVIDENCE_NOT_SCANNED and not isinstance(v, (dict, list)):
                continue
            word = (
                _EVIDENCE_REF_WORDS.get(str(ev.get("type")), "text")
                if k == "ref"
                else _EVIDENCE_FIELD_WORDS.get(k, k)
            )
            key = word
            while key in body:  # never overwrite a field already in the body: every value is scanned
                key += " "
            body[key] = v
        secretscan.refuse_if_secret_in(root, body, "evidence", verb="saved", strict=True)


def check_done(
    root: Path, tid: str, cid: str, evidence: list[str], by: str, proves: list[str] | None = None
) -> tuple[dict, dict]:
    """`proves`: quoted parts of Done when this finished task shows; the evidence decides, not the wording."""
    proved = [q for q in (_clean_covers(p) for p in proves or []) if q]
    ticket = load(root, tid)  # a missing ticket is reported before anything else
    if not evidence:
        name = ticket.get("key") or tid
        raise Refused(
            "A task is done only with evidence. Say what shows it, for example "
            f'orch check done {name} {cid} --note "what you did" or --file <file> '
            "(also --url, --command, --pr, --commit)."
        )
    refuse_secret_in_evidence(root, evidence)
    if proved:
        no_secret(root, {"proves": "\n".join(proved)}, "task")  # R5.2: kept on the step like its text
    evs = [parse_evidence(e) for e in evidence]
    _item(ticket, cid)
    from orch import copyfiles

    copyfiles.gather(root, ticket["id"])  # ORCH-4726: files made in a working copy show on the ticket

    def op(t):
        item = _item(t, cid)
        _refuse_if_wont_do(item, tid, cid)
        for ev in evs:
            ev["by"], ev["at"] = by, now()  # the core sets who and when, whatever the item says
        add_evidence(item, evs)
        item["done"] = True
        if proved:
            item["proves"] = list(dict.fromkeys([*item.get("proves", []), *proved]))
        _clear_doing(item)
        note_results(root, t, _result_by(by))
        add_history(t, by, f"Check {item['id']} done")
        _note_run_task(t, item["id"])
        _drop_step_questions(root, t, by)
        return item

    return apply_op(root, tid, op, by=by)


WONT_DO_AGENT = (
    "Only a person marks a step as won't do. Ask them, and say where the step would run if they say no: "
    'orch ask {tid} "Mark step {cid} as won\'t do?" --option yes '
    '--option "No, run it in CI" --check {cid}'
    ' (several steps: one question, "Mark steps c2 and c3 as won\'t do?" with --check c2 --check c3)'
)

_TEST_WORD_RE = re.compile(
    r"\b(test|tests|tested|testing|pytest|try[- ]?out|trial|experiment)\b", re.IGNORECASE
)


def _guard_question(
    root: Path, text: str, options: list[str], recommended: str | None, check: list[str] | None
) -> None:
    """Two plain refusals (ORCH-332). A question never offers a protected (production) machine for a test.
    A question that asks whether to skip a step must name where it would run if the answer is no (a bare
    yes/no was once read as "run it now, on production")."""
    said = [" ".join(str(o).split()).casefold() for o in options or []]
    if "" in said:
        raise Refused("An answer option is empty. Give every --option the words the person should read.")
    if len(set(said)) != len(said):  # ORCH-4802: two equal buttons ask nothing
        raise Refused("Two answer options read the same. Give each --option its own words.")
    parts = [text, *options, *([recommended] if recommended else [])]
    machines = config.protected_machines(root)
    if machines:
        from orch import protected

        names = protected.expand(machines)

        def find(blob: str) -> str | None:
            blob = blob.lower()
            return next(
                (
                    n
                    for n in sorted(names)
                    if re.search(rf"(?<![a-z0-9.-]){re.escape(n)}(?![a-z0-9.-])", blob)
                ),
                None,
            )

        offered = find(" ".join(parts[1:]))  # an option or the recommended answer
        mentioned = find(text) if _TEST_WORD_RE.search(text) else None
        deploy = re.search(r"\b(release|deploy|deployment|ship)\b", text, re.IGNORECASE)
        hit = mentioned or (offered if not deploy else None)
        if hit:
            raise Refused(
                f"{hit} is a protected machine (production): a question never offers it for a test or as a "
                "place to run something. Offer the CI job or a throwaway server, or skip the step."
            )
    if (
        check is not None
        and _asks_to_leave_out(text, check)
        and options
        and all(o.strip().lower() in {"yes", "no", "y", "n"} for o in options)
    ):
        raise Refused(
            "A question about skipping a step must say where it would run if the answer is no. "
            'Use options such as yes and "No, run it in CI", not a bare yes and no.'
        )
    if (
        check is not None
        and _asks_to_leave_out(text, check)
        and any(isinstance(o, str) and _YES.fullmatch(o.strip()) for o in options or [])
        and not _wont_do_canon(check).fullmatch(text.strip())
    ):
        steps = _wont_do_steps(check)
        # ORCH-3942: only these exact words mark the step on a yes (wont_do_yes); any other wording was taken
        # and its yes then left the step open without a word.
        raise Refused(
            f"A yes marks {steps} as won't do only when the question is exactly "
            f'"Mark step{"s" if len(check) > 1 else ""} {steps} as won\'t do?". '
            f"Ask it in those words; give the reason in the no option or first in a note on the step "
            f'(orch check note <ticket> {check[0]} "<why>").'
        )
    if check and len(check) > 1 and not _wont_do_canon(check).fullmatch(text.strip()):
        raise Refused(
            "--check more than once goes only with the question "
            f'"Mark steps {_wont_do_steps(check)} as won\'t do?". Tie any other question to one step.'
        )


def _refuse_if_wont_do(item: dict, tid: str, cid: str) -> None:
    if item.get("wont_do"):
        raise Refused(f"{cid} was marked won't do by a person. Only a person opens it again.")


def _person_only(by: str, item: dict, tid: str, cid: str) -> None:
    """A step marked Won't do is a person's decision: only a person edits, removes or reopens it."""
    if item.get("wont_do") and not is_person(by):
        _refuse_if_wont_do(item, tid, cid)


def check_wont_do(root: Path, tid: str, cid: str, by: str, reason: str | None = None) -> tuple[dict, dict]:
    """A person decides a step will not be done. Person only, enforced here like accept_review: `by` must be
    human: and no agent tool may be in the environment; an agent can only ask (orch ask ...). The step stays
    done=false (it is not done) and counts as resolved. It is stored plain: wont_do, wont_by, wont_at. Calling
    again changes the reason."""
    if not is_person(by):
        raise Refused(WONT_DO_AGENT.format(tid=tid, cid=cid))
    why = " ".join((reason or "").split())
    if len(why) > 200 or (why and not why.isprintable()):
        raise Refused("The reason is one line of at most 200 characters.")
    no_secret(root, {"reason": why}, "task")  # R5.2

    def op(t):
        item = _mark_wont_do(t, cid, by, why)
        _drop_step_questions(root, t, by)
        return item

    return apply_op(root, tid, op, by=by)


def _mark_wont_do(t: dict, cid: str, by: str, why: str = "") -> dict:
    """Inside an apply_op: mark step `cid` won't do for the person `by` (check_wont_do, or their yes to a
    "won't do?" question tied to the step)."""
    item = _item(t, cid)
    if item.get("done"):
        raise Refused(f"{item['id']} is already done. Open it again first.")
    item["evidence"] = []
    _clear_doing(item)
    item["wont_do"] = True
    if why:
        item["reason"] = why
    else:
        item.pop("reason", None)
    item.update({"by": by, "at": now(), "wont_by": by, "wont_at": now()})
    history.created("steps", item)  # the step mark is core's own (like check_start)
    add_history(t, by, f"Marked {item['id']} as won't do")
    return item


def _open_wont_do(t: dict, item: dict, by: str) -> dict:
    """Inside an apply_op: a won't-do step is open again (check_reopen, or a yes changed to a no)."""
    for k in ("wont_do", "reason", "wont_by", "wont_at"):
        item.pop(k, None)
    _clear_doing(item)
    add_history(t, by, f"Reopened {item['id']}")
    return item


def answered_wont_do_yes(q: dict) -> bool:
    """This answered entry is a yes to its won't-do question: the option picked on a card or on Review
    (decision.picked), else the plain answer."""
    d = q.get("decision") or {}
    said = (
        d.get("picked") if d.get("action") == "use" and isinstance(d.get("picked"), str) else q.get("answer")
    )
    return isinstance(said, str) and wont_do_yes(q, said)


def wont_do_from_yes(ticket: dict, q: dict) -> dict | None:
    """The step that is won't do BECAUSE of a yes to `q` or to an answer `q` replaced (its reason is that
    yes), else None. A step the person marked themselves, or gave their own reason, is not this one."""
    qs = {x.get("id"): x for x in ticket.get("questions") or [] if isinstance(x, dict)}
    ids, x = set(), q
    while isinstance(x, dict) and x.get("id") not in ids:
        ids.add(x.get("id"))
        x = qs.get((x.get("decision") or {}).get("replaces"))
    for c in ticket.get("checklist") or []:
        if isinstance(c, dict) and c.get("id") == q.get("check") and c.get("wont_do"):
            return c if c.get("reason") in {f"Answered yes to {i}" for i in ids} else None
    return None


def _follow_changed_answer(ticket: dict, old: dict, new: dict, by: str) -> None:
    """Inside an apply_op, ORCH-5491: a changed answer to "Mark step cN as won't do?" moves the step with it.
    A new yes marks it; a yes changed to another answer opens it again, when it is won't do because of that
    yes (wont_do_from_yes)."""
    if answered_wont_do_yes(new):
        item = next((c for c in ticket.get("checklist") or [] if c.get("id") == new.get("check")), None)
        if item is not None and not item.get("done") and not item.get("wont_do"):
            _mark_wont_do(ticket, item["id"], by, f"Answered yes to {new['id']}")
    elif answered_wont_do_yes(old) and (item := wont_do_from_yes(ticket, old)) is not None:
        _open_wont_do(ticket, item, by)


_YES = re.compile(r"yes(?:\s*:.*)?", re.IGNORECASE | re.DOTALL)  # "yes", or "Yes: <why>" (#2309)


_WONT_WORDS_RE = re.compile(
    r"\b(?:won['\u2019]?t[ _-](?:be )?do(?:ne)?|will not (?:be )?do(?:ne)?)\b", re.IGNORECASE
)
_SKIP_RE = re.compile(r"\bskip(?:ped|ping)?\b", re.IGNORECASE)


def _asks_to_leave_out(text: str, cids: list[str]) -> bool:
    """A question that asks to leave its step out (the guards in _guard_question): "won't do" in any of the
    usual words, or "skip" together with the step itself ("c3", "step 3", "this step", "this item"). "Should
    the wizard skip the intro page?" is about the product, not the step (ORCH-5467)."""
    if _WONT_WORDS_RE.search(text):
        return True
    numbers = "|".join(re.escape(c.removeprefix("c")) for c in cids)
    step = rf"\b(?:(?:this|these) (?:step|item|task)s?|c\d+|(?:step|item|task)s? (?:{numbers}))\b"
    return bool(_SKIP_RE.search(text) and re.search(step, text, re.IGNORECASE))


def checks_of(q: dict) -> list[str]:
    """The steps a question belongs to: `checks` (one won't-do card for several, ORCH-4722), else `check`."""
    many = q.get("checks")
    if isinstance(many, list) and many and all(isinstance(c, str) for c in many):
        return list(many)
    return [q["check"]] if isinstance(q.get("check"), str) else []


def _wont_do_steps(cids: list[str]) -> str:
    """ "c2", "c2 and c3", "c2, c3 and c4"."""
    return cids[0] if len(cids) == 1 else ", ".join(cids[:-1]) + " and " + cids[-1]


def _wont_do_canon(cids: list[str]) -> re.Pattern:
    """The one won't-do question a yes counts for (WONT_DO_AGENT's words), for exactly these steps."""
    steps = re.escape(_wont_do_steps(cids))
    return re.compile(
        rf"Mark step{'s' if len(cids) > 1 else ''} {steps} as won['\u2019]t do\??", re.IGNORECASE
    )


def wont_do_yes(q: dict, ans: str) -> bool:
    """A person's yes to exactly the question WONT_DO_AGENT tells helpers to ask ("Mark step c2 as won't do?",
    tied to that step, with a yes option). ORCH-267: the yes marks the step; no second click. Only that exact
    wording counts, so a helper cannot word another question so that its yes also drops a step. A yes option
    is "yes" or "Yes: <why>"; the answer is that option (or a plain yes)."""
    cids, text = checks_of(q), q.get("text")
    if not cids or not isinstance(text, str) or q.get("card") is not None:  # ORCH-5881: never a card
        return False
    canon = _wont_do_canon(cids)
    yeses = [
        o.strip().casefold()
        for o in q.get("options") or []
        if isinstance(o, str) and _YES.fullmatch(o.strip())
    ]
    said = ans.strip().casefold()
    return bool(canon.fullmatch(text.strip())) and bool(yeses) and (said in yeses or said == "yes")


def _output_tail(root: Path, source: str | None, tid: str | None = None) -> str | None:
    """The last TAIL_MAX characters of a plain log file inside the workspace, or inside this ticket's own
    working copy (ORCH-2511: a helper that works in the copy writes its logs there; the copy only, never
    another ticket's), control characters removed. Only read as text, never run. All file rules live in
    saferead.safe_read_tail (no stdin, no dotfiles, no links) and hold inside the copy as well."""
    if source is None:
        return None
    base = root
    own = own_copy(root, tid) if tid else None
    if own is not None:
        real = Path(os.path.realpath(Path.cwd() / source))  # where the file really is (a link is followed)
        if real.is_relative_to(own) and not real.is_relative_to(Path(root).resolve()):
            base = own
    data = saferead.safe_read_tail(base, source, 8192)
    if macheld.file_held(root, Path.cwd() / source):  # mac.md §2.1: the whole file, not only its end
        raise Refused(f"The output file: {macheld.KEPT_TEXT}")
    return clean_untrusted(data.decode("utf-8", "replace"), 100_000)[-TAIL_MAX:]


def check_record(
    root: Path,
    tid: str,
    cid: str,
    cmd: str,
    exit_code: int | None,
    output: str | None,
    by: str,
) -> tuple[dict, dict]:
    """Record that a command ran for a task: ONE `command` evidence with exit, ran_at, files_sig (when
    the folder
    is under git) and the output tail. It only stores what the agent says; `cmd` and the output are data,
    never
    run. The task is not marked done (that stays `orch check done`)."""
    from orch import filesig

    line = " ".join(clean_untrusted(cmd or "", 500).split())
    if not line:
        raise Refused('Say what ran, e.g. --cmd "uv run pytest -q".')
    # a wrong ticket or task is refused before anything is read; so is a step a person set aside
    _refuse_if_wont_do(_item(load(root, tid), cid), tid, cid)
    ev: dict = {"type": "command", "ref": line}
    if exit_code is not None:
        ev["exit"] = exit_code
    ev["ran_at"] = now()
    sig = filesig.files_sig(root)
    if sig:
        ev["files_sig"] = sig
    tail = _output_tail(root, output, tid)
    if tail:
        ev["output_tail"] = tail
    refuse_secret_in_evidence(root, [{"type": "command", "ref": cmd}, ev])  # as given and as it would be kept
    parse_evidence(json.dumps(ev))  # same checks as every proof
    ev["by"], ev["at"] = by, now()

    def op(t):
        item = _item(t, cid)
        _refuse_if_wont_do(item, tid, cid)  # as check_note: its run would read as a failed task
        add_evidence(item, [ev], trim=True)
        add_history(
            t,
            by,
            f"Recorded a check run for {item['id']}"
            + (f" (exit {exit_code})" if exit_code is not None else ""),
        )
        return item

    t, item = apply_op(root, tid, op, by=by)
    if exit_code and _failed_twice(item):
        _up_after_failures(root, tid, item)
    return t, item


def check_note(root: Path, tid: str, cid: str, text: str, by: str) -> tuple[dict, dict]:
    """ORCH-2513: a note on a step that is still open (a hand-over, what is left, where to look): ONE `note`
    evidence. The step is not marked done (that stays `orch check done`), and a done step keeps its state."""
    if not isinstance(text, str) or not text.strip():
        raise Refused('Say what the note is, e.g. orch check note <id> <step> "what is left to do".')
    raw = json.dumps({"type": "note", "ref": text.strip()})
    _item(load(root, tid), cid)  # a wrong ticket or step is refused before anything else
    refuse_secret_in_evidence(root, [raw])
    ev = parse_evidence(raw)  # same checks as every proof
    ev["by"], ev["at"] = by, now()

    def op(t):
        item = _item(t, cid)
        _refuse_if_wont_do(item, tid, cid)
        add_evidence(item, [ev])
        add_history(t, by, f"Note on {item['id']}")
        return item

    return apply_op(root, tid, op, by=by)


def _failed_twice(item: dict) -> bool:
    """The step's last two recorded check runs both failed (a non-zero exit)."""
    runs_ = [e for e in item.get("evidence") or [] if e.get("type") == "command" and "exit" in e]
    return len(runs_) >= 2 and all(e.get("exit") not in (0, None) for e in runs_[-2:])


def _up_after_failures(root: Path, tid: str, item: dict) -> None:
    """Two failed checks on one step: a ticket orch put on Sonnet moves up to Opus by itself. Never fails
    the record (a person's choice stays; a live session switches at its next turn end)."""
    from orch import modelpick, runs_live

    t = load(root, tid)
    cur = modelpick.chosen(t)
    if not cur or cur["name"] not in modelpick.SMALL or modelpick.by_person(t):
        return
    step = " ".join(str(item.get("text") or "").split())[:80]
    why = f'two checks failed on the step "{step}"' if step else "two checks failed on one step"
    with contextlib.suppress(Refused):
        t, moved = move_up(root, tid, why, "orch")
        if moved:
            with contextlib.suppress(Exception):
                runs_live.switch_model(root, tid, "opus", "orch")


def check_exists(root: Path, tid: str, cid: str) -> None:
    _item(load(root, tid), cid)


def check_takes_evidence(
    root: Path, tid: str, cid: str, evidence: list[str], proves: list[str] | None = None
) -> None:
    """Before `orch check done` copies a file: the step exists, no person set it aside, every other evidence
    of the call is well-formed and `proves` holds no secret. A refusal after the copy left the file in
    evidence/ with no step."""
    _refuse_if_wont_do(_item(load(root, tid), cid), tid, cid)
    no_secret(root, {"proves": "\n".join(proves or [])}, "task")
    for e in evidence:
        parse_evidence(e)


def check_edit(
    root: Path,
    tid: str,
    cid: str,
    text: str | None,
    by: str,
    if_revision: int | None = None,
    was: str | None = None,
    covers: str | None = None,
) -> tuple[dict, dict]:
    if text is None and covers is None:
        raise Refused("Say the new text or --covers.")
    if text is not None and not text.strip():
        raise Refused("A checklist item needs text. Say what to do: orch check add <ticket> '<text>'")
    covers = _clean_covers(covers)
    no_secret(root, {"text": text, "covers": covers}, "task")  # R5.2, as check_add

    def op(t):
        item = _item(t, cid)
        _person_only(by, item, tid, cid)
        if text is not None:
            before = item.get("text")
            item["text"] = text.strip()
            # ORCH-240: the Activity shows the old and the new task text
            add_history(
                t, by, f"Renamed {item['id']} (was: {_edit_snip(before)} | now: {_edit_snip(item['text'])})"
            )
        if covers is not None:
            item["covers"] = covers
            if text is None:
                add_history(t, by, f"Linked {item['id']} to Done when")
        return item

    expect = None
    if was is not None:  # ORCH-5120: the step as stored (c1), also when it was named by its number (1)
        expect = (f"checklist.{_item(load(root, tid), cid)['id']}.text", was)
    return apply_op(root, tid, op, expect=expect, if_revision=if_revision, by=by)


def check_move(root: Path, tid: str, cid: str, after: str, by: str) -> tuple[dict, dict]:
    def op(t):
        item = _item(t, cid)
        other = _item(t, after)  # ORCH-5120: either may be named by its plain number
        if other is item:
            raise Refused("A check cannot follow itself.")
        t["checklist"].remove(item)
        t["checklist"].insert(t["checklist"].index(other) + 1, item)
        add_history(t, by, f"Moved {item['id']} after {other['id']}")
        return item

    return apply_op(root, tid, op, by=by)


def check_remove(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    """Allowed, except a Won't do step: that is a person's decision (decided under the lock). The history line
    keeps the step text and its proof."""

    def op(t):
        item = _item(t, cid)
        _person_only(by, item, tid, cid)  # an agent cannot delete a person's decision
        t["checklist"].remove(item)
        proof = ", ".join(proof_label(e) for e in item.get("evidence", []))
        state = "was done" if item.get("done") else "was open"
        add_history(
            t,
            by,
            # the id as stored: _next_step_id reads this line, so the number is never handed out again
            f"Removed step {item['id']} '{item['text']}' ({state}"
            + (f"; evidence: {proof})" if proof else ")"),
        )
        return item

    return apply_op(root, tid, op, by=by)


def check_reopen(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    """Open again; the old proof stays in the history line. A Won't do step is a person's decision: only a
    person undoes it. Decided HERE, under the ticket lock, on the ticket as it is now (no check-then-act
    gap, and a ticket that cannot be read refuses)."""

    def op(t):
        item = _item(t, cid)
        if item.get("wont_do"):
            _person_only(by, item, tid, cid)
            return _open_wont_do(t, item, by)
        proof = ", ".join(proof_label(e) for e in item.get("evidence", []))
        item["done"] = False
        item["evidence"] = []
        _clear_doing(item)
        add_history(t, by, f"Reopened {item['id']}" + (f" (old evidence: {proof})" if proof else ""))
        return item

    return apply_op(root, tid, op, by=by)


def check_start(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    """Mark a step as being worked on; the mark on any other step goes."""

    def op(t):
        item = _item(t, cid)
        if item.get("done"):
            raise Refused(f"{cid} is already done. Reopen it first: orch check reopen {tid} {cid}")
        _refuse_if_wont_do(item, tid, cid)
        for c in t["checklist"]:
            _clear_doing(c)
        item.update({"state": "doing", "by": by, "at": now()})
        history.created("steps", item)  # the step-start point: this mark is core's own (like evidence)
        return item

    return apply_op(root, tid, op, by=by)


def check_stop(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    def op(t):
        item = _item(t, cid)
        _clear_doing(item)
        return item

    return apply_op(root, tid, op, by=by)


def doing_stale(root: Path, ticket: dict, item: dict, at: float | None = None) -> bool:
    """A 'doing' mark that is older than 2 h, or while a run record exists without a live process."""
    try:
        age = (at or time.time()) - datetime.strptime(item["at"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=UTC
        ).timestamp()
    except (KeyError, ValueError):
        return True
    if age > DOING_STALE_SECONDS:
        return True
    if not ID_RE.match(str(ticket.get("id", ""))):
        return False  # never build a path from anything that is not a ticket id
    rec = root / ".orch" / "run" / "tickets" / f"{ticket['id']}.json"
    if rec.is_file():
        from orch import services

        try:
            pid = json.loads(rec.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError, AttributeError):
            return False
        return not services.pid_alive(pid)
    return False


def log(root: Path, tid: str, text: str, by: str) -> dict:
    if not text.strip():
        raise Refused("A history entry needs text. Write a short note and try again.")
    no_secret(root, {"text": text}, "history entry")
    return apply_op(root, tid, lambda t: add_history(t, by, text.strip()), by=by)[0]


def ref_add(
    root: Path, tid: str, target: str, by: str, kind: str | None = None, title: str | None = None, kinds=()
) -> tuple[dict, dict, bool]:
    from orch import refs

    t = load(root, tid)
    value = refs.detect(root, t["id"], target, kind, title, kinds)
    no_secret(root, {k: v for k, v in value.items() if isinstance(v, str)}, "reference")
    identity = {k: v for k, v in value.items() if k != "title" and (k != "kind" or "url" not in value)}
    added = True
    result = None

    def op(ticket):
        nonlocal added, result
        values = refs.local_refs_to_write(root, ticket["id"]) if value.get("local") else ticket["refs"]
        result = next((r for r in values if all(r.get(k) == v for k, v in identity.items())), None)
        if result is not None:
            added = False
            if value.get("kind") == "url" and kind is None:
                value["kind"] = result["kind"]
            if all(result.get(k) == v for k, v in value.items()):
                return NO_WRITE
            result.update(value)
            verb = "Changed link"
        else:
            result = {**value, "at": now(), "by": by}
            values.append(result)
            history.created("refs", result)  # the ref-add point: this exact object is core's
            verb = "Added link"
        if value.get("local"):
            refs.write_local(root, ticket["id"], values)
            return NO_WRITE
        add_history(ticket, by, f"{verb} {refs.target(result)}")
        return result

    t, _ = apply_op(root, t["id"], op, by=by)
    return t, result, added


def ref_remove(root: Path, tid: str, target: str, by: str) -> tuple[dict, dict]:
    from orch import refs

    t = load(root, tid)
    wanted = None
    if not target.isdecimal():
        try:
            wanted = refs.detect(root, t["id"], target, check_exists=False)
        except Refused:  # a file that became a link is refused by detect: match its stored text instead
            import posixpath

            text = target.replace("\\", "/")
            line = re.fullmatch(r"(.+):([0-9]+)", text)
            wanted = dict(path=posixpath.normpath(line[1] if line else text))
            if line:
                wanted["line"] = int(line[2])
    result = None

    def op(ticket):
        nonlocal result
        values = refs.numbered({"refs": ticket["refs"] + refs.local_refs(root, ticket["id"])})
        result = next(
            (
                r
                for n, r in values
                if isinstance(r, dict)
                and (
                    n == int(target)
                    if target.isdecimal()
                    else all(r.get(k) == v for k, v in wanted.items() if k != "kind")
                )
            ),
            None,
        )
        if result is None:
            raise Refused(f"{ticket.get('key') or ticket['id']} has no link {target}.")
        if result.get("local"):
            local = refs.local_refs_to_write(root, ticket["id"])
            local.remove(result)
            refs.write_local(root, ticket["id"], local)
            return NO_WRITE
        ticket["refs"].remove(result)
        add_history(ticket, by, f"Removed link {refs.target(result)}")
        return result

    t, _ = apply_op(root, t["id"], op, by=by)
    return t, result


def ref_set(root: Path, tid: str, target: str, status: str, by: str) -> tuple[dict, dict, bool]:
    """Record the state of a web reference as the helper last saw it: `status` and `seen_at`; `at` and `by`
    keep who added it. `status` is a lower-case word (refs.STATUS_RE) or "" to clear it. Returns
    (ticket, reference, changed); nothing is written when the state is already that."""
    from orch import refs

    status = status.strip()
    if status and not refs.STATUS_RE.fullmatch(status):
        raise Refused("A state is a short lower-case word such as open, closed, merged or in review.")
    t = load(root, tid)
    key = t.get("key") or t["id"]
    wanted = None
    if not target.isdecimal():
        try:
            wanted = refs.detect(root, t["id"], target, check_exists=False)
        except Refused:
            wanted = None
    result, changed = None, False

    def op(ticket):
        nonlocal result, changed
        values = refs.numbered({"refs": ticket["refs"] + refs.local_refs(root, ticket["id"])})
        result = next(
            (
                r
                for n, r in values
                if isinstance(r, dict)
                and (
                    n == int(target)
                    if target.isdecimal()
                    else wanted is not None and all(r.get(k) == v for k, v in wanted.items() if k != "kind")
                )
            ),
            None,
        )
        if result is None:
            raise Refused(f"{key} has no link {target}. See them: orch ref list {key}")
        if "url" not in result or result.get("local"):
            raise Refused("That link is not a web address. Only web links have a state.")
        old = result.get("status") or ""
        if old == status:
            return NO_WRITE
        changed = True
        if status:
            result["status"] = status
        else:
            result.pop("status", None)
        result["seen_at"] = now()
        name = refs.ref_name(result, root)
        add_history(ticket, by, f"Link {name}: status {old or 'none'} -> {status or 'none'}")
        return result

    t, _ = apply_op(root, t["id"], op, by=by)
    return t, result, changed


def merge_refresh(
    root: Path, tid: str, addon: str, out: dict, by: str, schema: dict | None
) -> tuple[dict, list]:
    """Merge what an add-on's refresh act printed: links matched by url change only title, status and thumb;
    ext only under the add-on's own name (checked with its schema). One history line per change.
    Returns (ticket, changes) with changes = [{what, url?, field, old, new}]."""
    from orch import refs

    if not isinstance(out, dict):
        raise Refused(f"The {addon} add-on did not say what to update.")
    upd = out.get("refs") or []
    ext = out.get("ext") or {}
    if not isinstance(upd, list) or not isinstance(ext, dict) or set(ext) - {addon}:
        raise Refused(f"The {addon} add-on may only update refs and ext.{addon}.")
    mine = ext.get(addon) or {}
    if not isinstance(mine, dict):
        raise Refused(f"The {addon} add-on sent ext.{addon} that is not an object.")

    def op(t):
        changes = []
        for u in upd:
            if not isinstance(u, dict) or not isinstance(u.get("url"), str):
                continue
            cur = next((ln for ln in t["refs"] if isinstance(ln, dict) and ln.get("url") == u["url"]), None)
            if cur is None:
                continue
            name = refs.one_line(cur.get("title") or refs.short_url(cur["url"]))
            for f in ("title", "status", "thumb"):
                v = u.get(f)
                if f not in u or v == cur.get(f):
                    continue
                if v is not None and not isinstance(v, str):
                    continue
                if f == "title" and v is not None:
                    v = refs.one_line(v) or None
                    if v == cur.get(f):
                        continue
                if f == "status" and v is not None and not refs.STATUS_RE.fullmatch(v):
                    continue
                if f == "thumb" and v is not None and not re.fullmatch(r"artifacts/[A-Za-z0-9_.-]{1,100}", v):
                    continue
                changes.append(
                    {"what": "link", "url": cur["url"], "name": name, "field": f, "old": cur.get(f), "new": v}
                )
                if v is None:
                    cur.pop(f, None)
                else:
                    cur[f] = v
        if mine:
            old = (t.get("ext") or {}).get(addon)
            old = old if isinstance(old, dict) else {}
            merged = {**old, **mine}
            if schema is not None:
                validate_ext(schema, merged, addon)
            for k, v in mine.items():
                if old.get(k) != v:
                    changes.append({"what": "ext", "name": k, "field": k, "old": old.get(k), "new": v})
            if merged != old:
                t.setdefault("ext", {})[addon] = merged
        if not changes:
            return NO_WRITE
        for c in changes:
            what = f"{c['name']} {c['field']}" if c["what"] == "link" else c["field"]
            old, new = (refs.one_line("-" if v in (None, "") else v, 120) for v in (c["old"], c["new"]))
            add_history(t, by, f"{addon} refresh: {what} {old} -> {new}")
        return changes

    t, changes = apply_op(root, tid, op, by=by)  # an agent can run an add-on refresh: its real actor
    return t, changes or []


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


PAST_WAIT_GRACE = 300  # seconds: "until now" from a script, and clocks a little apart


def waiting_value(kind: str, ref: str | None = None, until: str | None = None) -> dict:
    if kind not in WAIT_KINDS:
        raise Refused(f"A wait kind is one of: {', '.join(WAIT_KINDS)}.")
    if kind == "time":
        if not isinstance(until, str) or not until.strip():  # a patch can carry any JSON value (ORCH-5011)
            raise Refused("Waiting for a time needs until, e.g. 2026-11-05T08:00:00+01:00.")
        w = {"kind": "time", "until": parse_time(until)}
        if ref is not None:  # ORCH-235: what it waits for, as a person wrote it (optional)
            if not isinstance(ref, str) or len(ref.strip()) > 200:
                raise Refused("The reason of a wait has at most 200 characters.")
            if ref.strip():
                w["ref"] = ref.strip()
        return w
    if not isinstance(ref, str) or not ref.strip() or len(ref.strip()) > 200:
        raise Refused(f"Waiting on {kind} needs a ref (1 to 200 characters).")
    if kind == "pr":
        m = PR_WAIT_URL.match(ref.strip())
        if not m or ref.strip()[m.end() : m.end() + 1] not in ("", "/", "?", "#"):  # never .../pull/9oops
            raise Refused(
                "Waiting on a pull request needs its address: pr:https://github.com/<owner>/<repo>/pull/<n>"
            )
        return {"kind": "pr", "ref": m.group(0)}
    return {"kind": kind, "ref": ref.strip()}


def _no_secret_in_wait(root: Path, w: dict | None) -> None:
    """R5.2: what a wait names is ticket text, whatever its kind: the outside thing and the reason of a time
    are free words, and a patch takes any words as a ticket or a question too."""
    if isinstance(w, dict) and isinstance(w.get("ref"), str):
        no_secret(root, {"reason": w["ref"]}, "wait")


def pr_ref(ticket: dict, url: str) -> dict | None:
    """The ticket's web reference to this pull request."""
    for r in ticket.get("refs") or []:
        u = r.get("url") if isinstance(r, dict) else None
        if isinstance(u, str) and (m := PR_WAIT_URL.match(u.strip())) and m.group(0).lower() == url.lower():
            return r
    return None


def _check_pr_wait(root: Path, ticket: dict, url: str) -> dict | None:
    """Refuse a wait that no active reference provider can wake, or that is finished already. Returns the
    link the wait has to add when the ticket has none (ORCH-6111), else None."""
    from orch import addons, refs

    key = ticket.get("key") or ticket["id"]
    readers = {n: m for n, m in addons.active_manifests(root).items() if m.get("background")}
    if not any(
        refs.kind_for(url, [k]) == k["kind"] and set(PR_FINAL).issubset(k["statuses"])
        for k in refs.kinds_of(readers)
    ):
        raise Refused(
            "Nothing here tracks whether this pull request is merged or closed. Wait for a time instead "
            "(--until)."
        )
    r = pr_ref(ticket, url)
    if r is None:
        # a second link would queue it on a merge-when-green ticket and hold this one back from Done
        for t in list_all(root):
            if t["id"] != ticket["id"] and t["status"] != "dropped" and pr_ref(t, url):
                other = t.get("key") or t["id"]
                raise Refused(
                    f"{other} already links {url}. Wait for that ticket: orch wait {key} --on ticket:{other}"
                )
        return refs.detect(root, ticket["id"], url, kinds=refs.kinds_of(readers))
    if (r.get("status") or "") in PR_FINAL:
        raise Refused(f"{url} is {r['status']} already: nothing to wait for, go on with {key}.")


def wait(
    root: Path,
    tid: str,
    until: str | None,
    on: str | None,
    by: str,
    clear: bool = False,
    event: str | None = None,
    workspace: str | None = None,
    also: bool = False,
    agent: str | None = None,
) -> dict:
    """Generic waiting: the core records waiting_on and never promises that something wakes the ticket.
    event (ORCH-4060): for a wait on a ticket, review (the default) or done; see orch/startwhen.py.
    workspace (ORCH-4062): the ticket is one of that connected workspace; it is asked by relay (orch/watch.py)
    to tell this workspace when the event happens.
    also (ORCH-4656): keep the waits the ticket has and add this one (`waits`); without it the new wait
    replaces them. clear with --until/--on removes only that wait; the ticket keeps waiting on the others.
    agent (ORCH-4850): the helper tool the person picked for the start this wait ends in."""
    if event is not None and not (isinstance(on, str) and on.startswith("ticket:")):
        raise Refused("--event goes with --on ticket:<key>.")
    if workspace is not None and not (isinstance(on, str) and on.startswith("ticket:")):
        raise Refused("--workspace goes with --on ticket:<key>.")
    if also and clear:
        raise Refused("--also adds a wait; --clear takes waits away. Use one of them.")
    if clear and (until or on):
        return _clear_one(root, tid, until, on, workspace, by)
    if clear:
        from orch import runs  # runs imports tickets

        # ORCH-4047: a cleared wait hands the ticket back to the dispatcher (To do); Working only while a
        # helper still runs on it, else it showed Working with no run and nothing ever started it
        back = "active" if runs.snapshot(root, load(root, tid)["id"]).held else "ready"

        def op(ticket):
            from orch import parked

            ticket.pop("waits", None)  # ORCH-4656: --clear clears every wait
            w, still = ticket.get("waiting_on"), open_questions(ticket)
            if (
                still
                and ticket["status"] == "waiting"
                and isinstance(w, dict)
                and w.get("kind") in parked.KINDS
            ):
                # ORCH-2431: brought back from parking with a question still open: it waits on that again
                ticket["waiting_on"] = {"kind": "question", "ref": still[0]}
                add_history(ticket, by, "Wait cleared")
                return
            ticket["waiting_on"] = None
            if ticket["status"] == "waiting":
                ticket["status"] = back
            add_history(ticket, by, "Wait cleared")

        return apply_op(root, tid, op, by=by)[0]
    w, note, link = _new_wait(root, tid, until, on, event, workspace)
    _no_secret_in_wait(root, w)
    if agent:
        w["agent"] = agent

    if _preparing_agent(root, tid, by):
        raise Refused(PREPARE_NO_STATUS)

    replaced: dict = {}
    kept: dict = {}

    def op2(ticket):
        from orch import parked

        replaced.clear()  # apply_op may run it again on a newer revision
        kept.clear()
        history.created("waits", w)  # ORCH-5175: this wait is set on this computer (history.wait_here)
        if link is not None and pr_ref(ticket, w["ref"]) is None:  # the same write as the wait
            ref = {**link, "at": now(), "by": by}
            ticket["refs"].append(ref)
            history.created("refs", ref)
            add_history(ticket, by, f"Added link {link['url']}")
        old = waits_of(ticket)
        cur = ticket.get("waiting_on")
        if isinstance(cur, dict) and plain_wait(cur) and cur not in old:
            old = [*old, cur]
        # ORCH-6250: a helper's wait never parks an open question (only the person does): the ticket goes on
        # waiting on the question and keeps the wait beside it, as wait-then-ask does (ORCH-5473)
        still = open_questions(ticket)
        asked = None
        if still and agent_actor(by) and w["kind"] in parked.KINDS and ticket["status"] != "open":
            on_q = isinstance(cur, dict) and cur.get("kind") == "question" and cur.get("ref") in still
            asked = cur if on_q else {"kind": "question", "ref": still[0]}
            kept["question"] = asked["ref"]
        if also:
            # set rules: one time wait at most (a new time replaces the old one), one entry per thing
            gone = [x for x in old if x.get("kind") == "time" and w["kind"] == "time" and x != w]
            keep = [x for x in old if x not in gone and _wait_id(x) != _wait_id(w)]
            ws = [*keep, w]
            ticket["waits"] = ws
            ticket["waiting_on"] = asked or wait_head(ws)
            ticket["status"] = "waiting"
            line = note + (f", and {'; '.join(wait_words(x, root) for x in keep)}" if keep else "")
            if gone:
                replaced["words"] = "; ".join(wait_words(x, root) for x in gone)
                line += f" (it replaced the wait {replaced['words']}: a ticket keeps one time)"
            add_history(ticket, by, line)
            return
        ticket.pop("waits", None)
        if asked:
            ticket["waits"] = [w]
        ticket["waiting_on"] = asked or w
        ticket["status"] = "waiting"
        gone = [x for x in old if _wait_id(x) != _wait_id(w)]
        if gone:
            # ORCH-4626: the waits it replaces are said, never dropped in silence (--also keeps them)
            replaced["words"] = "; ".join(wait_words(x, root) for x in gone)
            add_history(ticket, by, f"{note} (it replaced the wait {replaced['words']})")
        else:
            add_history(ticket, by, note)

    load(root, tid)
    out = apply_op(root, tid, op2, by=by)[0]
    if link is not None:
        out = {**out, "added_link": link["url"]}
    if replaced:
        out = {**out, "replaced_wait": replaced["words"]}
    if kept:
        out = {**out, "kept_question": kept["question"]}
    if w.get("workspace"):  # after the wait is kept: the watch goes (or waits in the outbox)
        from orch import watch

        line = watch.send_watch(root, tid, w)
        if line:
            out = {
                **load(root, tid),
                "watch_note": line,
                **({"kept_question": kept["question"]} if kept else {}),
            }
    return out


def _new_wait(
    root: Path, tid: str, until: str | None, on: str | None, event: str | None, workspace: str | None
) -> tuple[dict, str, dict | None]:
    """The wait `orch wait` asks for, checked, its history line and the link it has to add."""
    if bool(until) == bool(on):
        raise Refused("Use exactly one of --until <time> or --on <kind>:<ref>.")
    if until:
        w = waiting_value("time", until=until)
        from .net import when as _local_when

        # ORCH-4802: a wait that is over already is a mistyped date. Only `orch wait` asks: a stored one
        # stays editable
        oldest = datetime.now(UTC) - timedelta(seconds=PAST_WAIT_GRACE)
        if w["until"] < oldest.strftime("%Y-%m-%dT%H:%M:%SZ"):
            here = datetime.now().astimezone()
            raise Refused(
                f"{_local_when(w['until'])} is in the past (now: {here:%a %d %b %Y %H:%M}). "
                "Give a time that is still to come."
            )
        return w, f"Waiting until {_local_when(w['until'])}", None
    kind, sep, ref = on.partition(":")
    if not sep or kind not in WAIT_KINDS or kind == "time":
        raise Refused("--on needs <kind>:<ref>, kind ticket, pr, question or external. For a time: --until.")
    w = waiting_value(kind, ref)
    link = _check_pr_wait(root, load(root, tid), w["ref"]) if kind == "pr" else None
    note = f"Waiting on {kind} {w['ref']}"
    if kind == "ticket" and workspace is not None:  # ORCH-4062: a ticket of another workspace
        from orch import startwhen, watch

        w = watch.value(root, w["ref"], workspace, event or startwhen.DEFAULT)
        note = watch.note(root, w)
    elif kind == "ticket":  # ORCH-4060: an event, and no wait that can never fire right
        from orch import startwhen

        startwhen.check(root, load(root, tid)["id"], w["ref"], event or startwhen.DEFAULT)
        w = startwhen.value(w["ref"], event or startwhen.DEFAULT)
        note = startwhen.note(w, root)
    return w, note, link


def _clear_one(
    root: Path, tid: str, until: str | None, on: str | None, workspace: str | None, by: str
) -> dict:
    """ORCH-4656: `orch wait <id> --clear --until <t>|--on <kind:ref>`: only that wait goes (a time wait by
    its kind: there is one at most); the ticket keeps waiting on the others, or is cleared when none left."""
    if until and on:
        raise Refused("Use one of --until or --on with --clear.")
    if until:

        def match(x):
            return x.get("kind") == "time"
    else:
        kind, sep, ref = (on or "").partition(":")
        if not sep or kind not in WAIT_KINDS or kind in ("time", "question"):
            raise Refused("--on needs <kind>:<ref>, kind ticket, pr or external. For a time: --until.")
        ref = waiting_value(kind, ref)["ref"]
        if workspace is not None:  # named as a person names it: the wait keeps the workspace's id
            from orch import relay

            with contextlib.suppress(Refused):  # an id as it is, also when it left the relay's list
                workspace = relay.resolve(root, workspace)

        def match(x):
            return (
                x.get("kind") == kind
                and str(x.get("ref") or "").casefold() == ref.casefold()
                and (workspace is None or x.get("workspace") == workspace)
            )

    t = load(root, tid)
    ws = waits_of(t)
    if not any(match(x) for x in ws):
        raise Refused(
            f"{t.get('key') or t['id']} does not wait on that. It waits "
            + ("; ".join(wait_words(x, root) for x in ws) if ws else "on nothing")
            + "."
        )

    def held(ticket) -> bool:
        """ORCH-5120: it waits on something `orch wait` did not set (an open question, its sub-tickets, a
        held start): that wait stays when the last plain wait goes."""
        cur = ticket.get("waiting_on")
        return ticket.get("status") == "waiting" and isinstance(cur, dict) and not plain_wait(cur)

    if all(match(x) for x in ws) and not held(t):
        return wait(root, tid, None, None, by, clear=True)

    def op(ticket):
        left = [x for x in waits_of(ticket) if not match(x)]
        gone = [x for x in waits_of(ticket) if match(x)]
        if not gone:
            return NO_WRITE
        cur = ticket.get("waiting_on")
        if not left and not held(ticket):
            raise Refused("The ticket changed meanwhile. Run it again.")  # the full clear is another write
        ticket["waits"] = left  # an empty list goes in the write (settle_waits)
        if left and ticket["status"] == "waiting" and (not isinstance(cur, dict) or plain_wait(cur)):
            ticket["waiting_on"] = wait_head(left)
        add_history(
            ticket,
            by,
            f"Wait {'; '.join(wait_words(x, root) for x in gone)} removed; it still waits "
            + "; ".join(wait_words(x, root) for x in (left or [cur])),
        )

    return apply_op(root, tid, op, by=by)[0]


def _wait_id(w: dict) -> tuple:
    """What a wait waits for (kind and time or ref), without when it was set."""
    return (w.get("kind"), w.get("until") if w.get("kind") == "time" else w.get("ref"), w.get("workspace"))


def plain_wait(w) -> bool:
    """A wait a person or helper set with `orch wait` (a time, a ticket, a pull request, something outside);
    not a question, an epic's sub-tickets or a start that core holds (sign-in, a failed start, an add-on)."""
    return (
        isinstance(w, dict)
        and w.get("kind") in ("time", "ticket", "pr", "external")
        and w.get("start") is not True
        and w.get("signin") is not True
        and not isinstance(w.get("hold"), str)
    )


def waits_of(ticket: dict) -> list[dict]:
    """ORCH-4656: every wait the ticket keeps. Several (`orch wait --also`) are in `waits`; there they stay
    while a run that one of them woke works (status not Waiting), and count again once it ends. One wait is
    only `waiting_on`, as before (every older reader and writer keeps working)."""
    ws = ticket.get("waits")
    if isinstance(ws, list) and ws:
        return [w for w in ws if plain_wait(w)]
    w = ticket.get("waiting_on")
    return [w] if ticket.get("status") == "waiting" and plain_wait(w) else []


def active_waits(ticket: dict) -> list[dict]:
    """The waits that can wake the ticket now: it is Waiting on them, not on a question or a held start."""
    if ticket.get("status") != "waiting" or not plain_wait(ticket.get("waiting_on")):
        return []
    return waits_of(ticket)


def wait_head(ws: list[dict]) -> dict:
    """The one wait shown as `waiting_on`: the time, else the newest."""
    return next((w for w in ws if w.get("kind") == "time"), ws[-1])


AFTER_RUN = "waits_after_run"  # set by a wake that kept the other waits: they count again after the run


def settle_waits(ticket: dict) -> None:
    """In the one write path (ORCH-4656): `waiting_on` follows `waits`. Review, Done and Dropped clear them;
    a writer that only knows `waiting_on` (an older orch, a sync, a park) and set another wait replaced them
    all, as a ticket with one wait always did. A list of one stays: the wait left after one fired."""
    if "waits" not in ticket:
        return
    ws = ticket.get("waits")
    ws = [w for w in ws if plain_wait(w)] if isinstance(ws, list) else []
    cur, status = ticket.get("waiting_on"), ticket.get("status")
    if (
        not ws
        or status in ("review", *CLOSED)
        or (plain_wait(cur) and cur not in ws)
        or (status != "waiting" and ticket.get(AFTER_RUN) is not True)
    ):  # the last: not Waiting, and no wake of one of them kept the rest (an older orch cleared the wait)
        ticket.pop("waits", None)
        ticket.pop(AFTER_RUN, None)
        return
    if status == "waiting":
        ticket.pop(AFTER_RUN, None)
    if ticket.get("status") == "waiting" and (cur is None or plain_wait(cur)):
        ticket["waiting_on"] = wait_head(ws)
    ticket["waits"] = ws


def wait_words(w: dict, root: Path | None = None) -> str:
    """A wait in plain words: 'until Wed 23 Dec 08:55' or 'on external wh_ab12'. root: the workspace, so a
    ticket of it is named by its key, not its internal id (ORCH-5106)."""
    if w.get("kind") == "time":
        from .net import when as _local_when

        try:
            return f"until {_local_when(w.get('until'))}"
        except Exception:  # noqa: BLE001 - a stored time that does not parse is shown as it is
            return f"until {w.get('until')}"
    ref = w.get("ref") or ""
    if root is not None and w.get("kind") == "ticket" and not w.get("workspace"):
        with contextlib.suppress(Refused, ValueError, OSError):
            ref = load(root, ref).get("key") or ref
    elif root is not None and w.get("kind") == "ticket":  # ORCH-5820: whose ticket it is
        from orch import watch

        ref = watch.other_words(root, w)
    return f"on {w.get('kind')} {ref}".strip()


def clear_wait_if(root: Path, tid: str, expected: dict, by: str, line: str = "Wait cleared") -> bool:
    """Compare-and-clear under the ticket lock (ORCH-4060): clear the wait only while the ticket still
    waits on exactly `expected`. True for the one call that cleared it, so a start that follows happens
    once, however many passes or clicks race for it. Like `wait --clear` (ORCH-4047) the ticket is back in
    To do unless a helper still runs on it. ORCH-4656: with several waits only `expected` goes; the others
    stay on the ticket and count again when the run it woke ends."""
    from orch import runs  # runs imports tickets

    back = "active" if runs.snapshot(root, load(root, tid)["id"]).held else "ready"

    def op(ticket):
        if ticket.get("status") != "waiting" or expected not in active_waits(ticket):
            return NO_WRITE
        left = [x for x in waits_of(ticket) if x != expected]
        if left:
            ticket["waits"], ticket[AFTER_RUN] = left, True
        else:
            ticket.pop("waits", None)
        ticket["waiting_on"] = None
        ticket["status"] = back
        still = "; ".join(wait_words(x, root) for x in left)
        add_history(ticket, by, line + (f" (it still waits {still})" if left else ""))
        return True

    return apply_op(root, tid, op, by=by)[1] is True


wake_wait = clear_wait_if  # the one compare-and-remove every waker uses (ORCH-4656)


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


# ---------------------------------------------------------------- proof files


def _name_chars(name: str) -> str:
    """R1.6 (ORCH-2455): letters and digits of any script stay (Frühling, Crème, 東京; NFC, so a decomposed
    macOS name keeps one ü), with combining marks for scripts that need them; `.`, `_`, ` ` and `-` stay;
    every other character (path and shell characters, look-alike slashes, symbols) becomes `_`."""
    return "".join(
        ch
        if ch in "._ -" or unicodedata.category(ch)[0] in "LN" or unicodedata.category(ch) in ("Mn", "Mc")
        else "_"
        for ch in unicodedata.normalize("NFC", name)
    )


def _proof_name(name: str) -> str:
    n = _name_chars(name).strip(" .") or "file"
    if n.split(".")[0].lower() in _WIN_RESERVED:
        n = "_" + n
    return n[:120]


def size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    if n >= 1024:
        return f"{round(n / 1024)} KB"
    return f"{n} B"


def _too_big(name: str) -> str:
    return f"{name} is too big. An evidence file can be at most 25 MB. Use --url or --note."


def attach_file(
    root: Path,
    tid: str,
    path: str,
    title: str | None,
    role: str | None,
    summary: str | None = None,
    *,
    by: str,
) -> dict:
    """Copy a workspace file into the ticket's evidence/ folder (gate -> ticket lock held for the copy).
    An agent actor is refused on a closed ticket before anything is written (#542)."""
    ticket_path(root, tid)
    with locked(root, tid):
        _refuse_closed_agent(root, tid, by)
        return _attach_file(root, tid, path, title, role, summary)


def _plain_place(p: Path) -> bool:
    """A file the attach hint may name: an ordinary one. Never one in or behind a hidden folder (.ssh, .git,
    another workspace's .orch, the orch home), as written and with links followed."""
    from orch import addons

    real = Path(os.path.realpath(p))
    if not real.is_file() or any(x.startswith(".") for q in (p, real) for x in q.parts):
        return False
    return not any(real.is_relative_to(h) for h in addons.home_candidates(include_real=True))


def own_copy(root: Path, tid: str) -> Path | None:
    """The resolved folder of THIS ticket's own working copy (worktrees.path_for), or None when there is none
    (no copy, not made by orch, a link). Never another ticket's or workspace's copy."""
    from orch import addons, worktrees

    try:
        want = worktrees.path_for(addons.workspace_id(root) or "", tid, addons.home(root))
        if want.is_symlink() or not want.is_dir() or not worktrees.is_orch_copy(want):
            return None
        return Path(os.path.realpath(want))
    except (Refused, OSError, RuntimeError, ValueError):
        return None


def _proof_source(root: Path, tid: str, path: str) -> Path:
    """The file a `--file` names, as a full path. ORCH-6123: when nothing is there from the current folder,
    the spellings a card takes work too: artifacts/<name> is this ticket's own file, and .orch/tickets/...
    counts from the workspace folder (a helper often stands in a repository below it)."""
    given = Path(os.path.expanduser(path))
    if not given.is_absolute() and not os.path.exists(given):
        other = None
        if given.parts[:1] == ("artifacts",):
            other = artifacts_path(root, tid).joinpath(*given.parts[1:])
        elif given.parts[:2] == (".orch", "tickets"):
            other = Path(root) / given
        if other is not None and os.path.exists(other):
            given = other
    return Path(os.path.abspath(given))


def _attach_file(
    root: Path, tid: str, path: str, title: str | None, role: str | None, summary: str | None = None
) -> dict:
    """Copy a workspace file into .orch/tickets/<tid>/evidence/ and return the evidence entry for it.
    Only regular files inside the workspace, no link followed anywhere on the way, at most 25 MB."""
    load(root, tid)
    if role is not None and role not in ROLES:
        raise Refused(f"An evidence role is one of: {', '.join(ROLES)}.")
    if title is not None and not 1 <= len(title.strip()) <= 120:
        raise Refused("An evidence title needs 1 to 120 characters.")
    refuse_secret_in_evidence(
        root,
        [{"type": "file", "ref": os.path.basename(path), "title": title or "", "summary": summary or ""}],
    )
    if summary:  # checked before anything is copied
        summary = parse_evidence(json.dumps({"type": "file", "ref": "x", "summary": summary}))["summary"]
    base = Path(os.path.realpath(root))
    given = _proof_source(root, tid, path)
    rel = None
    src_base = base
    for b in (Path(os.path.abspath(root)), base):
        try:
            rel = given.relative_to(b)
            break
        except ValueError:
            continue
    if rel is None:  # a helper works in this ticket's own copy: files from THAT copy (only) count too
        own = own_copy(root, tid)
        if own is not None:
            for b in (Path(os.path.abspath(own)), own):
                try:
                    rel, src_base = given.relative_to(b), own
                    break
                except ValueError:
                    continue
    outside = "evidence files must be inside this workspace or this ticket's own working copy."
    inside = Refused(outside)
    if rel is None and _plain_place(given):  # ORCH-4719: the copy that works
        name = shlex.quote(given.name)
        raise Refused(
            outside,
            hint=f"orch ticket attach <ticket> --name {name} < {shlex.quote(str(given))}\n"
            "Then give the path it prints with --file.",
        )
    if rel is None or ".." in rel.parts:
        raise inside
    cur = src_base
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise Refused("evidence files cannot be refs. Give the real file.")
    low = tuple(x.lower() for x in rel.parts)
    if low[:2] == (".orch", "secrets") or ".git" in low:
        raise inside
    if not cur.exists():
        raise Refused(f"{path} doesn't exist. Check the path and try again.")
    if not cur.is_file():
        raise Refused(f"{path} is not a file. Give the path of one file.")
    cur_src = cur
    size = cur_src.stat().st_size
    if size > MAX_PROOF_BYTES:
        raise Refused(
            f"{cur_src.name} is {size_text(size)}. "
            "An evidence file can be at most 25 MB. Use --url or --note."
        )
    dest_dir = base / ".orch" / "tickets" / tid / "evidence"
    cur = base
    for part in (".orch", "tickets", tid, "evidence"):
        cur = cur / part
        if cur.is_symlink():
            raise Refused("The evidence folder of this ticket is a link. orch will not copy into it.")
        if cur.exists() and not cur.is_dir():
            raise Refused("The evidence folder of this ticket is blocked by a file. Move that file away.")
        if not cur.exists():
            cur.mkdir()
    real_dir = Path(os.path.realpath(dest_dir))
    if real_dir != dest_dir or not str(real_dir).startswith(str(base / ".orch" / "tickets") + os.sep):
        raise Refused("The evidence folder of this ticket is not inside this workspace.")
    try:
        src_fd = os.open(cur_src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise Refused("evidence files cannot be refs. Give the real file.") from None
    with os.fdopen(src_fd, "rb") as src:
        if os.fstat(src.fileno()).st_size > MAX_PROOF_BYTES:
            raise Refused(_too_big(cur_src.name))
        data = src.read(MAX_PROOF_BYTES + 1)  # bounded: a file that grows while we copy is refused too
    if len(data) > MAX_PROOF_BYTES:
        raise Refused(_too_big(cur_src.name))
    from orch import secretscan

    try:
        secretscan.refuse_if_secret(  # R5.2 (#942); the file's name: value shapes, code (ORCH-2511)
            data, "evidence file", root, verb="saved", strict=True, name=cur_src.name
        )
    except Refused as e:  # every place at once, not one per try (ORCH-4719)
        e.hint = f"orch secret scan {shlex.quote(str(cur_src))} --json"
        raise
    name = _proof_name(cur_src.name)
    dest, n = dest_dir / name, 1
    while True:
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
            break
        except FileExistsError:
            # ORCH-3940: the same file proved on another step is the copy already there (one file on the
            # ticket, not "name-2" beside it); a different file of that name gets the next free name
            if _same_bytes(dest, data):
                fd = None
                break
            n += 1
            stem, dot, ext = name.rpartition(".")
            dest = dest_dir / (f"{stem}-{n}.{ext}" if dot and stem else f"{name}-{n}")
    if fd is not None:
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(data)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(dest)
            raise
    ev = {
        "type": "file",
        "ref": dest.relative_to(base).as_posix(),
        "text": size_text(size),
        "source": rel.as_posix(),
    }
    if title:
        ev["title"] = title.strip()
    if role:
        ev["role"] = role
    if summary:
        ev["summary"] = summary
    return ev


def proof_present(root: Path, ev: dict) -> bool:
    """False for a copied proof file that is not on this computer (evidence/ is not in git)."""
    ref = str(ev.get("ref", ""))
    if ev.get("type") != "file" or not ref.startswith(".orch/tickets/") or "/evidence/" not in ref:
        return True
    return (root / ref).is_file()


def _same_bytes(path: Path, data: bytes) -> bool:
    """True when `path` is a plain file (no link followed) holding exactly `data`. A pipe or device is never
    opened (opening a pipe would wait for ever)."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return False
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return False
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode) or os.fstat(f.fileno()).st_size != len(data):
            return False
        return f.read(len(data) + 1) == data


def proof_source(root: Path, tid: str, ev: dict) -> bytes | None:
    """The file a copied proof was made from (`source`), as it is on disk now: read from this ticket's own
    working copy when it has the file, else from the workspace. None when there is no such file or source."""
    from orch import safefile

    src = ev.get("source") if ev.get("type") == "file" else None
    if not isinstance(src, str) or not src or "\x00" in src:
        return None
    own = own_copy(root, tid)
    for base in (own, root) if own is not None else (root,):
        try:
            data = safefile.open_file_ref(base, src, MAX_PROOF_BYTES)
        except (OSError, ValueError, safefile.TooLarge):
            continue
        if data is not None:
            return data
    return None


_CHANGED_CACHE: dict = {}  # (copy path, source text, tid) -> (stat key, changed)


def _stat_key(p: Path):
    try:
        st = os.stat(p, follow_symlinks=False)
    except (OSError, ValueError):
        return None
    # identity and ctime too: a file swapped in with the same size and copied mtime is still a different file
    return st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino, st.st_ctime_ns


def proof_changed(root: Path, tid: str, ev: dict) -> bool:
    """True when the file a copied proof was made from is still there but differs from the copy (ORCH-1874):
    the copy is what the step proved, the file on disk is what the person gets now. Files are read again only
    when one of them changed on disk (a page is polled)."""
    from orch import safefile

    ref, src = str(ev.get("ref", "")), ev.get("source")
    head = f".orch/tickets/{tid}/evidence/"
    if ev.get("type") != "file" or not ref.startswith(head) or not isinstance(src, str) or not src:
        return False
    own = own_copy(root, tid)
    stats = (_stat_key(root / ref), own, *(_stat_key(b / src) for b in ((own, root) if own else (root,))))
    key = (str(root), ref, src)
    hit = _CHANGED_CACHE.get(key)
    if hit is not None and hit[0] == stats:
        return hit[1]
    changed = False
    try:
        copy = safefile._read_parts(
            root, [".orch", "tickets", tid, "evidence"], ref[len(head) :].split("/"), MAX_PROOF_BYTES
        )
    except (OSError, ValueError, safefile.TooLarge):
        copy = None
    if copy is not None:
        now = proof_source(root, tid, ev)
        changed = now is not None and now != copy
    if len(_CHANGED_CACHE) > 512:
        _CHANGED_CACHE.clear()
    _CHANGED_CACHE[key] = (stats, changed)
    return changed


# ---------------------------------------------------------------- artifacts


def artifacts_path(root: Path, tid: str) -> Path:
    """.orch/tickets/<id>/artifacts/ : where the files a ticket produces go (next to evidence/)."""
    load(root, tid)
    return tickets_dir(root) / tid / "artifacts"


def files_dir(root: Path, tid: str) -> Path:
    """.orch/tickets/<id>/files/ : files people send to the ticket (from the phone), created. A link anywhere
    on the way is refused. Only the creation is guarded; to WRITE a file there use files_dir_locked."""
    ticket_path(root, tid)
    with locked(root, tid):
        return _files_dir_raw(root, tid)


@contextlib.contextmanager
def files_dir_locked(root: Path, tid: str):
    """The files folder for one write: the gate check and the ticket lock are held for the whole `with`."""
    ticket_path(root, tid)
    with locked(root, tid):
        yield _files_dir_raw(root, tid)


def _files_dir_raw(root: Path, tid: str) -> Path:
    load(root, tid)
    cur = root / ".orch"
    for part in ("tickets", tid, "files"):
        cur = cur / part
        if cur.is_symlink():
            raise Refused("The files folder of this ticket is a link. orch will not use it.")
        if cur.exists() and not cur.is_dir():
            raise Refused("The files folder of this ticket is blocked by a file. Move that file away.")
        if not cur.exists():
            cur.mkdir()
    return cur


def artifacts_dir(root: Path, tid: str) -> Path:
    """The ticket's artifacts folder, created (guarded by the sync gate). A link anywhere on the way is
    refused. Agents write files there with plain file I/O: not gated (a merge skips a changed path)."""
    ticket_path(root, tid)
    with locked(root, tid):
        return artifacts_dir_raw(root, tid)


def artifacts_dir_raw(root: Path, tid: str, sub: tuple = ()) -> Path:
    d = artifacts_path(root, tid).joinpath(*sub)
    cur = root / ".orch"
    for part in ("tickets", tid, "artifacts", *sub):
        cur = cur / part
        if cur.is_symlink():
            raise Refused("The artifacts folder of this ticket is a link. orch will not use it.")
        if cur.exists() and not cur.is_dir():
            raise Refused("The artifacts folder of this ticket is blocked by a file. Move that file away.")
        if not cur.exists():
            cur.mkdir()
    return d


# What a person may attach to a ticket from the dashboard or the phone: text, pictures and voice recordings.
# Never a page or a program that runs: html, xml, svg and scripts are not accepted.
# (The dashboard's actions.py mirrors these limits to refuse early; orch here is the one that decides.)
ATTACH_TEXT = frozenset({"txt", "md", "csv", "tsv", "json", "log", "yml", "yaml", "toml", "ini"})
ATTACH_IMAGES = {
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "gif": (b"GIF87a", b"GIF89a"),
    "webp": (b"RIFF",),
}
# A voice note recorded in the browser (ORCH-422): Chrome and Edge record webm, Firefox ogg,
# Safari mp4 (kept as m4a).
# Each is checked by its first bytes like a picture; nothing in it runs.
ATTACH_AUDIO = {
    "webm": (b"\x1a\x45\xdf\xa3",),
    "ogg": (b"OggS",),
    "m4a": (),  # an mp4 box: "ftyp" at byte 4 (checked below)
    "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    "wav": (b"RIFF",),
}
# A document (ORCH-2437, ORCH-2742): a PDF, a presentation, a document, a spreadsheet, made by a helper or
# brought by the person (New ticket, a ticket's Add file). `orch ticket attach` keeps the original as it is;
# the helper reads it from the ticket's artifacts/ folder. Nothing in it runs here: orch never opens it, the
# dashboard only lists it and hands it out as a download. Each is checked by its first bytes. Only `orch
# ticket attach` takes these (`originals=True`); what a phone or another workspace sends stays text, pictures
# and voice.
# The old binary Office files (doc, xls, ppt) and macro files (docm, pptm, ...) are not taken: they carry
# macros; save them as docx, xlsx or pptx.
ATTACH_ORIGINALS = {
    "pdf": (b"%PDF-",),
    "pptx": (b"PK\x03\x04",),
    "docx": (b"PK\x03\x04",),
    "xlsx": (b"PK\x03\x04",),
    "odt": (b"PK\x03\x04",),
    "ods": (b"PK\x03\x04",),
    "odp": (b"PK\x03\x04",),
    "rtf": (b"{\\rtf",),
}
# ORCH-3941: a file `orch ticket attach` keeps (`any_type=True`: a helper's own result, or the person's file
# from the dashboard, which attaches through that command) may be any other type too: a web page, code, a
# notebook, an SVG, a zip, a data export. It is kept byte for byte; orch never opens or runs it, and the
# dashboard shows it in its file viewer (a web page only in a sandboxed frame, every file under a sandbox
# CSP) or hands it out as a download. The Inbox does the same for what a person puts on a ticket and for the
# person's own drops (ORCH-4692, inbox_place.any_type). Files that run when a person opens them
# (double-click) stay out: programs, installers, scripts Windows runs by itself, shortcuts, Office files with
# macros. What is put on a ticket from outside with no person's click keeps the short lists above (a
# workspace's request may also bring a zip and text that is not UTF-8: relay._attach_request_file, ORCH-4967).
ATTACH_REFUSED = frozenset(
    {
        *("exe", "msi", "msix", "com", "scr", "bat", "cmd", "dll", "sys", "cpl", "pif", "vbs", "vbe", "wsf"),
        *("wsh", "hta", "lnk", "jar", "apk", "app", "dmg", "pkg", "reg", "url", "scf", "command", "jse"),
        *("wsc", "msp", "appx", "appxbundle", "msixbundle", "appref-ms", "chm", "msc", "jnlp", "gadget"),
        *("inf", "library-ms", "search-ms", "settingcontent-ms", "desktop", "diagcab", "iqy", "slk", "ws"),
        *("pyw", "terminal", "workflow", "scpt", "ade", "adp", "mde", "accde"),
        *("doc", "dot", "docm", "dotm", "xls", "xlt", "xlsm", "xltm", "xlsb", "xlam"),
        *("ppt", "pot", "pps", "pptm", "potm", "ppsm", "ppam", "xla", "xlm", "xlw", "xll", "wll", "ppa"),
        *("sldm",),
    }
)
ATTACH_MAX = 25 * 1024 * 1024  # one attached file: the one limit (dashboard and Focus use it too)
LONG_TEXT = 1500  # a text longer than this is kept as a file (note.md); the Note stays short
PASTED_NAME = "note.md"
LONG_TEXT_MAX = 500_000  # characters of a long text a new ticket keeps as note.md (ORCH-4312)
# its name in a refusal, as the page's chip says: "in its pasted text on line 34"
LONG_TEXT_FIELD = "pasted text"


def attach_name(hint, originals: bool = False, any_type: bool = False) -> str:
    """The file name the SERVER keeps: the base name of the hint only, safe characters, an allowed type.
    A name from a browser or a phone is a hint, never a path. `originals`: a file a helper made (a
    presentation, a document, a spreadsheet, a PDF) is allowed too. `any_type` (`orch ticket attach`,
    the Inbox): any type but one that runs when opened (ATTACH_REFUSED, ORCH-3941)."""
    base = re.split(r"[\\/]", clean_untrusted(str(hint), 1000))[-1].strip().strip(". ")
    base = _name_chars(base)
    base = re.sub(r"\.{2,}", ".", base)
    stem, dot, ext = base.rpartition(".")
    ext = ext.lower()
    stem = stem.strip()[:80].strip(". ")
    allowed = ext in ATTACH_TEXT or ext in ATTACH_IMAGES or ext in ATTACH_AUDIO
    if originals and ext in ATTACH_ORIGINALS:
        allowed = True
    if any_type:  # ORCH-3941: any type but one that runs when opened (ATTACH_REFUSED)
        allowed = bool(re.fullmatch(r"[a-z0-9_-]{1,16}", ext)) and ext not in ATTACH_REFUSED
    if not dot or not stem.strip("._ -") or not allowed:
        if any_type and dot and ext in ATTACH_REFUSED:
            raise Refused(
                "That kind of file cannot be attached: it runs when someone opens it (a program, an "
                "installer, a shortcut or an Office file with macros). Save a document as docx, xlsx or "
                "pptx, or zip the file."
            )
        if any_type:
            raise Refused("That file needs a name with a type at the end, like report.html or data.csv.")
        if originals:
            raise Refused(
                "That kind of file cannot be attached here. Text files, pictures, voice recordings, PDF "
                "and Office documents (Word, Excel, PowerPoint, OpenDocument, RTF) can."
            )
        raise Refused("That kind of file cannot be attached. Text files, pictures and voice recordings can.")
    if stem.split(".")[0].lower() in _WIN_RESERVED:
        stem = "_" + stem
    return stem + "." + ext


def check_attach(name: str, data) -> str:
    ext = name.rsplit(".", 1)[-1]
    if not isinstance(data, bytes) or not data:
        raise Refused("That file is empty. Pick a file with something in it.")
    if len(data) > ATTACH_MAX:
        raise Refused(
            f"That file is too big: a file is at most {ATTACH_MAX // (1024 * 1024)} MB. Pick a smaller one."
        )
    if ext in ATTACH_ORIGINALS:  # only reached when attach_name allowed it; kept byte for byte
        if not data.startswith(ATTACH_ORIGINALS[ext]):
            raise Refused("That file is not what its name says.")
    elif ext in ATTACH_IMAGES:
        if not data.startswith(ATTACH_IMAGES[ext]) or (ext == "webp" and data[8:12] != b"WEBP"):
            raise Refused("That picture is not what its name says.")
    elif ext in ATTACH_AUDIO:
        ok = (
            data[4:8] == b"ftyp"
            if ext == "m4a"
            else data.startswith(ATTACH_AUDIO[ext]) and (ext != "wav" or data[8:12] == b"WAVE")
        )
        if not ok:
            raise Refused("That recording is not what its name says.")
    elif ext in ATTACH_TEXT:
        if b"\x00" in data:
            raise Refused("That file is not plain text. Save it as plain text and add it again.")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise Refused(
                "That file is not plain text (UTF-8). Save it as plain text and add it again."
            ) from None
    return ext


def attach_check(hint, data, originals: bool = False, any_type: bool = False) -> str:
    """Would `attach` keep this file? The name it gets, or Refused with the reason. Nothing is written."""
    name = attach_name(hint, originals, any_type)
    check_attach(name, data)
    return name


def _open_artifacts_fd(root: Path, tid: str, sub: tuple = ()) -> int:
    """A handle on .orch/tickets/<id>/artifacts (created), every folder opened from the workspace root with
    O_NOFOLLOW|O_DIRECTORY: a folder swapped for a link meanwhile is refused, never followed."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in (".orch", "tickets", tid, "artifacts", *sub):
            try:
                nxt = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                os.mkdir(part, dir_fd=fd)
                nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except OSError:
        os.close(fd)
        raise Refused(
            "The artifacts folder of this ticket is a link or blocked by a file. orch will not use it."
        ) from None


# A person's feedback files (screenshots, files, voice notes sent with an answer on Review) go in this
# sub-folder of the artifacts: the Files tab lists them, but a Check card shows only the helper's own result
# files, so adding feedback never makes the card being answered look changed (ORCH-420 follow-up).
FEEDBACK_DIR = "feedback"


REQUEST_FILES_MAX = 100


def _add_request_file(ticket: dict, name: str) -> None:
    """#1812: the file came with the request (the files sent with a new ticket), kept by name."""
    req = ticket.get("request") if isinstance(ticket.get("request"), dict) else {}
    old = req.get("files") if isinstance(req.get("files"), list) else []
    files = [f for f in old if isinstance(f, str)]
    if name not in files and len(files) < REQUEST_FILES_MAX:
        files.append(name)
    ticket["request"] = {**req, "files": files}


def attach(
    root: Path,
    tid: str,
    hint,
    data: bytes,
    by: str,
    *,
    exact: str | None = None,
    folder: str | None = None,
    request: bool = False,
    originals: bool = False,
    any_type: bool = False,
    outside: bool = False,
    line_by: str | None = None,
) -> dict:
    """The file is written under gate -> ticket lock; the history line (its own lock) comes after.
    Keep `data` as a file in .orch/tickets/<id>/artifacts/ (name picked by attach_name; a clash gets
    ' (2)', ' (3)' ...; created with O_EXCL, no link followed on the file or any folder). Text must be UTF-8
    without NUL bytes, a picture must start with its type's signature. One history line says what was
    attached. `exact` (an allowed file name made by orch itself): that name or nothing, an existing file
    means it was done before (returned with existed=True, nothing written). `request`: the file came with the
    request (a new ticket's files): its name is kept in the ticket's `request.files`. `outside`: the file came
    from outside: it never gets the name of an agent's guide (adapters.outside_name). `line_by`: who the
    history line names when it is not who writes it (the workspace that sent the file)."""
    if folder not in (None, FEEDBACK_DIR):
        raise Refused("That folder is not allowed.")
    ticket_path(root, tid)
    with locked(root, tid):
        _refuse_closed_agent(root, tid, by)  # before the file is written
        sub = (folder,) if folder else ()
        res = _attach_write(root, tid, hint, data, exact, sub, originals, any_type, outside)
    text = f"Attached {res['name']}"
    # done before: only the history line may be missing (an earlier call was refused as busy after the file
    # was written); add it if it is not there
    there = lambda t: res.get("existed") and any(h.get("text") == text for h in t.get("history", []))  # noqa: E731

    def op(t):
        line = not there(t)
        kept = request and res["name"] in ((t.get("request") or {}).get("files") or [])
        if not line and (not request or kept):
            return NO_WRITE
        if line:
            add_history(t, line_by or by, text)
        if request:
            _add_request_file(t, res["name"])

    apply_op(root, tid, op, by=by)
    return res


def _result_by(by: str) -> str:
    """Who added a file nobody attached: the agent whose write found it, else orch itself (never a person)."""
    return by if str(by).startswith("agent:") else SYSTEM


RESULT_LINE = "Added file "
RESULT_LINES_MAX = 50  # one sweep writes at most this many lines; the rest come on the next one


def note_results(root: Path, ticket: dict, by: str) -> None:
    """#1812: one history line per file that landed in the ticket's results folder (artifacts/) by plain file
    I/O since the last look, with the file's time at that look: a later rewrite never moves it. Files a person
    attached (an "Attached <name>" line) and feedback files are theirs already. Called inside a write
    (status, check done, summary), so a helper's files are on the history when its work is shown."""
    d = tickets_dir(root) / ticket["id"] / "artifacts"
    try:
        if d.is_symlink() or not d.is_dir():
            return
        found = []
        for f in d.rglob("*"):
            rel = f.relative_to(d)
            if f.is_symlink() or not f.is_file() or any(p.startswith(".") for p in rel.parts):
                continue
            if rel.parts[0] == FEEDBACK_DIR and len(rel.parts) > 1:
                continue
            found.append((f.stat().st_mtime, rel.as_posix()))
    except OSError:
        return
    seen = set()
    for h in ticket.get("history", []):
        text = str(h.get("text", ""))
        for head in ("Attached ", RESULT_LINE):
            if text.startswith(head):
                seen.add(text[len(head) :])
    t_now = now()
    for mtime, name in sorted(x for x in found if x[1] not in seen)[:RESULT_LINES_MAX]:
        at = datetime.fromtimestamp(mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        at = max(min(at, t_now), str(ticket.get("created_at") or at))
        add_history(ticket, by, RESULT_LINE + name, at=at)


def _attach_write(
    root: Path,
    tid: str,
    hint,
    data: bytes,
    exact: str | None,
    sub: tuple = (),
    originals: bool = False,
    any_type: bool = False,
    outside: bool = False,
) -> dict:
    load(root, tid)  # the id has the shape of a ticket id and the ticket exists
    name = attach_name(exact or hint, originals, any_type)
    if outside:
        from orch import adapters

        name = adapters.outside_name(name)
    if exact and name != exact:
        raise Refused("That file name is not allowed.")
    ext = check_attach(name, data)
    stem = name[: -len(ext) - 1]
    wflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    if hasattr(os, "O_DIRECTORY") and os.open in os.supports_dir_fd:
        dfd = _open_artifacts_fd(root, tid, sub)
        opener = lambda n: os.open(n, wflags, 0o644, dir_fd=dfd)  # noqa: E731
        remove = lambda n: os.unlink(n, dir_fd=dfd)  # noqa: E731
        linker = lambda a, b: os.link(a, b, src_dir_fd=dfd, dst_dir_fd=dfd, **_nofollow_link())  # noqa: E731
        lstat = lambda n: os.stat(n, dir_fd=dfd, follow_symlinks=False)  # noqa: E731
        names = lambda: os.listdir(dfd)  # noqa: E731
        close = lambda: os.close(dfd)  # noqa: E731
    else:  # Windows: no handles on folders; the folders are checked one by one
        d0 = artifacts_dir_raw(root, tid, sub)
        opener = lambda n: os.open(d0 / n, wflags, 0o644)  # noqa: E731
        remove = lambda n: (d0 / n).unlink()  # noqa: E731
        linker = lambda a, b: os.link(d0 / a, d0 / b, **_nofollow_link())  # noqa: E731
        lstat = lambda n: os.lstat(d0 / n)  # noqa: E731
        names = lambda: os.listdir(d0)  # noqa: E731
        close = lambda: None  # noqa: E731
    tmp = f".{secrets.token_hex(6)}.part"  # written whole under a hidden name, then linked to its final name
    try:
        _sweep_parts(names, lstat, remove)
        fd = opener(tmp)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                written = os.fstat(f.fileno())
        except BaseException:
            with contextlib.suppress(OSError):
                remove(tmp)
            raise
        try:
            for n in range(1, 100):
                final = name if n == 1 else f"{stem} ({n}).{ext}"
                if exact and n > 1:
                    break
                try:
                    _publish(linker, opener, remove, lstat, tmp, final, data, written)
                except FileExistsError:
                    if exact:
                        return {
                            "name": "/".join((*sub, final)),
                            "size": len(data),
                            "path": _art_rel(tid, "/".join((*sub, final))),
                            "existed": True,
                        }
                    continue
                break
            else:
                raise Refused("Too many files with that name on this ticket.")
        finally:
            with contextlib.suppress(OSError):
                remove(tmp)
    finally:
        close()
    shown = "/".join((*sub, final))
    return {"name": shown, "size": len(data), "path": _art_rel(tid, shown)}


_WORK_FIELDS = ("checklist", "questions", "summary", "outcome", "plan", "found", "refs")


def names_file(ticket: dict, name: str) -> bool:
    """ORCH-5453: does the ticket's work name this file of its artifacts folder: a task or its evidence, a
    card (question), the summary, the outcome, the plan, what was found, a link? Anywhere else (its note, its
    description) only the path artifacts/<name> counts: a request that says "read a.txt" does not use the
    copy. History lines say what happened, not what is in use."""
    plain = lambda s: unicodedata.normalize("NFC", s).casefold()  # noqa: E731
    end = re.escape(plain(name)) + r"(?![\w-]|\.\w)"
    named, by_path = re.compile(r"(?<![\w-])" + end), re.compile(r"artifacts/" + end)

    def hit(value, rx) -> bool:
        if isinstance(value, dict):
            return any(hit(v, rx) for v in value.values())
        if isinstance(value, list):
            return any(hit(v, rx) for v in value)
        return isinstance(value, str) and any(
            rx.search(plain(s)) for s in (value, urllib.parse.unquote(value))
        )

    return any(hit(v, named if k in _WORK_FIELDS else by_path) for k, v in ticket.items() if k != "history")


def remove_attached(root: Path, ticket: dict, name: str, same: list[bytes]) -> bool:
    """ORCH-5453: take a file `attach` kept off the ticket again (Undo of a drop). Called inside a write
    (apply_op), so nothing can start to use it meanwhile. True when it is gone; False when it stays: the
    ticket's work names it, or it is no longer the file that was attached (`same`: its bytes)."""
    from orch import safefile

    tid = ticket["id"]
    if "/" in name or "\\" in name or names_file(ticket, name):
        return False
    folder = artifacts_path(root, tid)
    if not os.path.lexists(folder / name):
        return True
    try:
        if safefile.read_ticket_file(root, tid, "artifacts", name, ATTACH_MAX) not in same:
            return False
        if hasattr(os, "O_DIRECTORY") and os.unlink in os.supports_dir_fd:
            dfd = _open_artifacts_fd(root, tid)
            try:
                os.unlink(name, dir_fd=dfd)
            finally:
                os.close(dfd)
        else:  # Windows: no handles on folders; the folders are checked one by one
            (artifacts_dir_raw(root, tid) / name).unlink()
    except (OSError, Refused, safefile.TooLarge):
        return False
    return True


def _nofollow_link() -> dict:
    # Windows CPython has no linkat: follow_symlinks=False raises NotImplementedError there. The identity
    # check after linking (device + inode) covers a swapped file either way.
    return {"follow_symlinks": False} if os.link in os.supports_follow_symlinks else {}


def _publish(linker, opener, remove, lstat, tmp: str, final: str, data: bytes, written) -> None:
    """Give the finished temp file its final name without replacing anything: a hard link (then the file is
    checked to be the very one we wrote). A file system that cannot link (FAT, some network drives) gets an
    O_EXCL create of the final name and a copy instead. FileExistsError means the name is taken."""
    try:
        linker(tmp, final)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError):
        fd = opener(final)  # O_EXCL | O_NOFOLLOW; FileExistsError is the same "taken"
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
        except BaseException:
            with contextlib.suppress(OSError):
                remove(final)
            raise
        return
    st = lstat(final)
    if (st.st_dev, st.st_ino) != (written.st_dev, written.st_ino) or not stat.S_ISREG(st.st_mode):
        with contextlib.suppress(OSError):
            remove(final)
        raise Refused("The file was replaced while it was saved. Not kept; add it again.")


def _sweep_parts(names, lstat, remove) -> None:
    """Leftovers of a killed attach (hidden .part files older than an hour) are removed."""
    with contextlib.suppress(OSError):
        for n in names():
            if n.startswith(".") and n.endswith(".part") and time.time() - lstat(n).st_mtime > 3600:
                with contextlib.suppress(OSError):
                    remove(n)


def _art_rel(tid: str, name: str) -> str:
    return f".orch/tickets/{tid}/artifacts/{name}"


FOUND_FILE = "found.json"


def _is_found_copy(root: Path, tid: str, f: Path) -> bool:
    """The found.json Prepare wrote to pipe into `orch ticket found` (ORCH-3488): once the ticket has its
    What I found part, the ticket page shows it as a card, so the raw file is a hand-over copy, not a result.
    Only a file in the What I found shape counts (an object of sources and facts, nothing else)."""
    cap = 256 * 1024
    try:
        with f.open("rb") as fh:
            raw = fh.read(cap + 1)
        if len(raw) > cap:
            return False
        saved = load(root, tid).get("found")
        if not isinstance(saved, dict):
            return False
        # only the very copy that was saved: a file that says anything else is a file like any other
        mine = {k: v for k, v in saved.items() if k in ("sources", "facts")}
        return clean_found(json.loads(raw.decode("utf-8"))) == mine
    except (OSError, ValueError, Refused):
        return False


def already_in_results(root: Path, tid: str, hint, data: bytes) -> dict | None:
    """ORCH-3940: the file to attach is already in this ticket's artifacts folder (same name, same bytes),
    e.g. a helper attaching the page it wrote there. Every file there shows on the ticket by itself, whatever
    its type: nothing to attach. The entry of artifacts_list, else None."""
    base = re.split(r"[\\/]", str(hint))[-1].strip()
    if not base or not isinstance(data, bytes):
        return None
    for f in artifacts_list(root, tid):
        if f["name"] == base and f["size"] == len(data) and _same_bytes(root / f["path"], data):
            return f
    return None


def artifacts_list(root: Path, tid: str) -> list[dict]:
    """The files in the ticket's artifacts folder (sub-folders included): name, size, mtime, path. Prepare's
    hand-over found.json is left out once the What I found part is on the ticket (ORCH-3488)."""
    d = artifacts_path(root, tid)
    out = []
    if d.is_dir() and not d.is_symlink():
        for f in sorted(d.rglob("*")):
            if f.is_symlink() or not f.is_file() or any(p.startswith(".") for p in f.relative_to(d).parts):
                continue
            if f.parent == d and f.name == FOUND_FILE and _is_found_copy(root, tid, f):
                continue
            st = f.stat()
            out.append(
                {
                    "name": f.relative_to(d).as_posix(),
                    "size": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "path": f.relative_to(root).as_posix(),
                }
            )
    return out


def other_files(root: Path, tid: str) -> list[dict]:
    """The ticket's files outside its files folder: proof of its tasks (evidence/) and what a phone sent
    (files/). name, size, path, from ("proof" or "phone")."""
    out = []
    for folder, frm in (("evidence", "proof"), ("files", "phone")):
        d = tickets_dir(root) / tid / folder
        if d.is_symlink() or not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.name.startswith(".") or f.is_symlink() or not f.is_file():
                continue
            path = f.relative_to(root).as_posix()
            out.append({"name": f.name, "size": f.stat().st_size, "path": path, "from": frm})
    return out


# ---------------------------------------------------------------- sub-tickets


CLOSED = ("done", "dropped")


def children_of(all_: list[dict], tid: str) -> list[dict]:
    return [t for t in all_ if t.get("parent") == tid]


def children_counts(all_: list[dict], tid: str) -> dict:
    kids = children_of(all_, tid)
    closed = sum(1 for k in kids if k.get("status") in CLOSED)
    return {"total": len(kids), "closed": closed, "open": len(kids) - closed}


def open_children(root: Path, tid: str) -> list[dict]:
    """The open sub-tickets of one ticket, by creation time: their rows of the ticket index (id, key, title,
    status ...), as kids_count counts them. Never a read of every ticket file (ORCH-4889: each Review card
    over open sub-tickets read all 10,000 files: the Review cards took 37 s to build instead of under 1)."""
    from orch import ticketindex

    try:
        kids = ticketindex.children(root, tid)
    except (OSError, ValueError):
        kids = children_of(list_all(root), tid)
    return [k for k in kids if k.get("status") not in CLOSED]


KIDS_WAIT = (
    "it waits for its sub-tickets ({closed} of {total} done) and moves to Review by itself when the last one "
    "is finished"
)
KIDS_DONE = "All its sub-tickets are finished: moved to Review"
KIDS_MESSAGE = (
    "Waiting, not Review: its sub-tickets are still open. It moves to Review by itself when the last one is "
    "finished; your run can end now."
)


def kids_count(root: Path, tid: str) -> dict:
    from orch import ticketindex

    try:
        kids = ticketindex.children(root, tid)
        return ticketindex.children_counts(kids).get(tid) or ticketindex.no_children()
    except (OSError, ValueError):
        return ticketindex.no_children()


def kids_open_text(kids: dict) -> str:
    """ "5 of 6 sub-tickets still open" (the card, a refusal and the history say it in the same words)."""
    return f"{kids['open']} of {kids['total']} sub-ticket{'' if kids['total'] == 1 else 's'} still open"


def waits_for_kids(t: dict | None) -> bool:
    w = (t or {}).get("waiting_on")
    return (t or {}).get("status") == "waiting" and isinstance(w, dict) and w.get("kind") == "tickets"


def kids_finished(root: Path, parent: str) -> dict | None:
    """ORCH-4302: a sub-ticket was just finished. When its parent waits for its sub-tickets and none is open
    any more, the parent moves to Review (a person accepts it there). Never raises; the parent or None."""
    try:
        if not waits_for_kids(load(root, parent)) or kids_count(root, parent)["open"]:
            return None

        def op(ticket):
            if not waits_for_kids(ticket) or kids_count(root, parent)["open"]:
                return  # counted again under the lock: a sub-ticket made or reopened meanwhile
            ticket["status"], ticket["waiting_on"] = "review", None
            add_history(ticket, SYSTEM, KIDS_DONE)

        return apply_op(root, parent, op, by=SYSTEM)[0]
    except Exception:  # noqa: BLE001 - a sub-ticket's own change never fails on its parent
        return None


def children_wait(root: Path, t: dict) -> dict | None:
    """ORCH-4302: an open ticket whose own steps are finished and whose sub-tickets are still open (an epic
    whose work goes on in them) waits for them: {"kind": "tickets", "what": "its sub-tickets (3 of 12 done)"},
    else None. Its helper is then Waiting, never Blocked or reminded. Counted from the ticket index."""
    if t.get("status") in (*CLOSED, "review") or not t.get("id"):
        return None
    if any(not c.get("done") and not c.get("wont_do") for c in t.get("checklist") or []):
        return None
    c = kids_count(root, t["id"])
    if c["open"] <= 0:
        return None
    return {
        "kind": "tickets",
        "what": f"its sub-tickets ({c['closed']} of {c['total']} done)",
        "ref": t["id"],
    }
