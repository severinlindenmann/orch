"""Tickets: one JSON file per ticket in .orch/tickets/<id>.json.

Unknown fields are kept: a ticket is loaded as a plain dict, changed, saved whole.
"""

from __future__ import annotations

import contextlib
import getpass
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
from orch.tickets_prepare import (  # noqa: E402, F401
    _PREPARE_FIELDS,
    _SEEN_FILES_MAX,
    _START_NOISE,
    _TITLE_ABBR,
    _TITLE_TAIL,
    DRAFT_NO_CARD,
    EVIDENCE_SUMMARY_MAX,
    FOUND_FACT_MAX,
    FOUND_LINES_MAX,
    FOUND_LINK_MAX,
    FOUND_MAX_FACTS,
    FOUND_MAX_SOURCES,
    FOUND_NAME_MAX,
    FOUND_WHY_MAX,
    KINDS,
    LONG_NOTE,
    NOT_PREPARED,
    PICK_CARD_KINDS,
    PLACEHOLDER_TITLE,
    PREPARE_FIELDS,
    PREPARE_STATES,
    PREPARED_LINE,
    PREPARED_PREFIX,
    TIDY_KEPT,
    TIDY_LINE,
    _artifact_names,
    _asked_kind,
    _estimate,
    _field_words,
    _found_text,
    _kept_model,
    _kind_yes,
    _minutes_words,
    _ok_cost,
    _ok_minutes,
    _plain,
    _prepare_fields,
    _prepare_seen,
    _put_kind,
    _set_wrong_by_helper,
    _short,
    changed_since_prepare,
    clean_found,
    clean_kind,
    create_from_input,
    cut_title,
    draft_without_card,
    estimate_words,
    found_counts,
    is_prepared,
    kind_by_person,
    move_up,
    needs_agent_title,
    next_model,
    parse_range,
    pick_model,
    placeholder_title,
    prepare_lines,
    prepare_state,
    prepared,
    set_auto_title,
    set_found,
    set_kind,
    set_model,
    set_prepare,
    sources_words,
    start_model,
    tidied,
    tidy,
    worked_since_prepare,
)
from orch.tickets_prepare import kind as kind  # noqa: E402
from orch.tickets_questions import (  # noqa: E402, F401
    _DEVICE,
    _GAP,
    _HAND_OVER,
    _HOW_OFTEN,
    _INVISIBLE_RE,
    _MACHINE_KEYS,
    _MACHINE_VALUE_RE,
    _ONE_TIME,
    _PAT_ASK_RE,
    _REQUEST_RES,
    _SECRET_ASK_RE,
    _SECRET_FOLDER_RE,
    _SECRET_WORD,
    _YES_NO,
    ANSWER_STANDS,
    ANSWERED_LINE,
    ASKED_AGAIN,
    BECAUSE_MAX,
    DISCARDED,
    FACTS_MAX,
    GROUP_MAX,
    IDEAS_LEFT_COPY,
    IDEAS_MAX,
    IDEAS_MIN,
    IN_CONVERSATION,
    IN_CONVERSATION_VIA,
    ITSELF_LINE,
    ITSELF_VIA,
    MAX_TAKE_BACK_REASON,
    OPTION_MAX,
    PICKED_UP,
    QUESTION_CHANGED,
    QUESTION_UNENCODABLE,
    RELEASE_KEEPER,
    RELEASE_MERGED_LINE,
    RELEASE_VIA,
    STEP_FINISHED,
    TAKEN_BACK,
    _answer_names,
    _asks_to_add,
    _claims_ran,
    _device_of,
    _drop_step_questions,
    _ideas_left,
    _keep_waits_after_question,
    _new_to_question,
    _parse_utc,
    _permission_question,
    _plain_question,
    _refuse_owner_only,
    _release_wait,
    _reviewer_answer_stored,
    _same_words,
    _settle_taken_back,
    _stale_question_wait,
    _start_when_again,
    _step_names,
    answer,
    answer_for_owner,
    answered_device,
    answered_in_conversation,
    answered_on,
    ask,
    asks_for_secret,
    clean_ideas,
    did_itself,
    discard,
    end_manager_question,
    itself_open,
    itself_over,
    labels,
    mark_question_sent,
    merged_for_owner,
    needs_pick_up,
    new_answers,
    open_questions,
    pick_up_answers,
    question_digest,
    record_answered,
    refuse_if_taken_back,
    reopen_question,
    space_report,
    standing_answer,
    take_back,
    take_back_itself,
    taken_back_text,
    undo_reviewer_answer,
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
