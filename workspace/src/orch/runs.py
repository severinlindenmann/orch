"""One agent run per ticket on this machine: the claim, pending input, argv, start and wrap.

Files (all under .orch/run/, gitignored, per machine; contracts/run.schema.json, run-pending.schema.json):
  tickets/<tid>.json    the claim of the one run working on the ticket (missing = nobody)
  tickets/<tid>.lock    O_EXCL lock; every claim, renew, release, takeover and pending write holds it
  pending/<tid>.jsonl   input for a busy ticket, one line each, delivered once (deduped by id)
  logs/<tid>-<run>.log  output of a oneshot run
Whether a helper runs on a ticket is asked in one place only: snapshot() (ORCH-4925).

Rules: a claim with a pid is stale only when the pid is gone or alive with another start time. A claim
without a pid is "maybe stale" after the lease (30 min) with no orch write and is taken over only on request
(`--take-over`). A lease running out never starts an agent. Sessions live in the ticket (ticket.sessions[]).
"""

from __future__ import annotations

import contextlib
import errno
import functools
import json
import os
import re
import secrets
import shutil  # noqa: F401  (runs.shutil stays, as before the move)
import socket
import subprocess
import sys
import threading
import time
import uuid  # noqa: F401
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from orch import (
    adapters,
    addons,
    brake,  # noqa: F401
    cardkinds,
    config,  # noqa: F401
    crashstop,  # noqa: F401
    diag,
    history,
    holders,
    launchenv,  # noqa: F401
    people,
    procs,
    runhooks,
    services,
    sessionmode,  # noqa: F401
    startrule,
    tickets,
    tickettext,  # noqa: F401
)
from orch.errors import LockBusy, Refused
from orch.lazy import lazy
from orch.procs import pid_started, same_start

startnote = lazy("orch.startnote")  # `orch check add` loads this module too

LEASE_SECONDS = 30 * 60
FINISHED = ("review", "done", "dropped")  # as runs_live.FINISHED
LOCK_STALE_SECONDS = 30
MAX_DRAIN_TURNS = 10
HANG_AGAIN = (
    "The helper hung before it could read the latest input; it is delivered again after a hang with the next "
    "start. Check if it already acted on it."
)
NOT_STARTED = "orch could not start the agent: "  # how a turn whose program never started begins (rc 127)
START_WATCHDOG_SECONDS = 90  # a streaming agent that prints nothing for this long after its start is hung
PENDING_KINDS = ("answer", "message", "event", "text")
_ALPHA = "abcdefghijklmnopqrstuvwxyz0123456789"


# ORCH-6133: the limit `orch ask` refuses on, said where a run is told to ask
ASK_LENGTH = (
    f"The question is one sentence of at most {cardkinds.QUESTION_WORDS_MAX} words; details go in --fact."
)


def start_watchdog_seconds() -> float:
    """START_WATCHDOG_SECONDS; ORCH_RUN_START_WATCHDOG_SECONDS changes it (tests)."""
    try:
        return float(os.environ.get("ORCH_RUN_START_WATCHDOG_SECONDS", START_WATCHDOG_SECONDS))
    except ValueError:
        return START_WATCHDOG_SECONDS


def lease_seconds() -> float:
    """The lease; ORCH_RUN_LEASE_SECONDS shortens it for tests."""
    try:
        return float(os.environ.get("ORCH_RUN_LEASE_SECONDS", LEASE_SECONDS))
    except ValueError:
        return LEASE_SECONDS


class Busy(Refused):
    """Somebody already works on the ticket. Exit 2, with pending: true when the event was queued."""

    def __init__(self, message: str, extra: dict):
        super().__init__(message)
        self.extra = extra


# ---------------------------------------------------------------- paths, time, processes


def run_dir(root: Path) -> Path:
    return root / ".orch" / "run"


def chat_poke_path(root: Path) -> Path:
    """Touched when a person's Chat text waits: the automation loop starts the helper at once, not at its next
    pass (ORCH-6110). Only a nudge: the pass still finds the text without it."""
    return run_dir(root) / "chat.poke"


def wake_path(root: Path) -> Path:
    """Touched when a person's answer to another workspace took effect (Do it, Go on: relayask.start_answered
    starts the helper itself, ORCH-6913; what it could not start is left for the loop) or a ticket another
    workspace asked for is finished (its result goes back, ORCH-6418): the loop makes that pass now, not a
    minute later.
    Only a nudge, as above: the pass decides everything as always, and finds the answer without it too."""
    return run_dir(root) / "wake"


def record_path(root: Path, tid: str) -> Path:
    tickets.ticket_path(root, tid)  # id shape check
    return run_dir(root) / "tickets" / f"{tid}.json"


def pending_path(root: Path, tid: str) -> Path:
    tickets.ticket_path(root, tid)
    return run_dir(root) / "pending" / f"{tid}.jsonl"


def host() -> str:
    h = re.sub(r"[^A-Za-z0-9.-]", "-", socket.gethostname() or "localhost").strip(".-")[:200]
    return h if h and h[0].isalnum() else "localhost"


def _parse(t: str) -> float:
    return datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- the lock and the record


def _lock_text(lock: Path) -> str | None:
    try:
        return lock.read_text(encoding="utf-8")
    except OSError:
        return None


def _break_dead(lock: Path) -> bool:
    """Take away the lock of a holder that is verifiably dead; True when this call removed it. The takeover is
    the ticket lock's (tickets.break_stale): one waiter at a time, under a marker next to the lock, judges
    the lock again and removes it only if its holder is still the dead one. The lock is never renamed away, so
    its name is never free for a third process while a waiter looks (ORCH-5660; a waiter that judged a moment
    too early used to rename away the fresh lock of the process that took over; the put-back could fail)."""
    seen = _lock_text(lock)
    try:
        age = time.time() - lock.stat().st_mtime
    except OSError:
        return False
    if not seen or not procs.owner_dead(seen, age):
        return False
    return tickets.break_stale(lock)


def _own(lock: Path) -> bool:
    """Is this lock still this process's own? A holder never removes another holder's lock. A lock that can't
    be read right now counts as its own (it made it, and nobody else removes a live holder's lock)."""
    try:
        return lock.read_text(encoding="utf-8", errors="replace") == procs.own_token()
    except FileNotFoundError:
        return False
    except OSError:
        return True


# link() errors that mean "this file system has no hard links" (vfat, exFAT, SMB, FUSE, Windows): plain create
_NO_LINK_ERRNOS = {errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV, errno.EINVAL, errno.ENOSYS}


def _create_lock(lock: Path) -> None:
    """Create the lock with our token already in it: written to a private temp file first, then linked into
    place (atomic, refuses an existing lock). A process stopped half-way never leaves an EMPTY lock behind,
    which nobody could tell apart from a live writer for LOCK_STALE_SECONDS. Without hard links: the plain
    O_EXCL create and write, as before."""
    tmp = lock.with_name(f".{lock.name}.{secrets.token_hex(4)}.new")
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(procs.own_token())
        try:
            os.link(tmp, lock)
            return
        except FileExistsError:
            # NFS may report EEXIST for a link that did succeed: then the lock is this very file. Its words do
            # not tell: another thread of this process writes the same ones (ORCH-5687)
            with contextlib.suppress(OSError):
                if os.path.samefile(tmp, lock):
                    return
            raise
        except OSError as e:
            no_links = e.errno in _NO_LINK_ERRNOS or getattr(e, "winerror", None) in (1, 50)
            if not no_links:
                raise  # e.g. Windows "delete pending" (EACCES): the lock is busy, the caller waits
            # no hard links on this file system: the plain create + write below
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(procs.own_token())


_held: set[Path] = set()  # run locks this process holds right now
_terminating = False  # the SIGTERM handler is running: it interrupted whatever else this process was doing


@contextlib.contextmanager
def locked(root: Path, tid: str, wait: float = 10.0):
    """The per-ticket run lock. Free when its holder is verifiably dead, or old with no holder named."""
    lock = run_dir(root) / "tickets" / f"{tid}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    if _terminating and (lock in _held or _lock_text(lock) == procs.own_token()):
        # The signal arrived while this very process was inside the lock (or had just taken it); the
        # interrupted code never continues (the handler ends the process), so waiting for it would only time
        # out and leave the claim behind.
        yield
        return
    end = time.monotonic() + wait
    while True:
        try:
            _create_lock(lock)
            break
        except (
            FileExistsError,
            PermissionError,
        ):  # Windows: a lock being deleted refuses with PermissionError
            if time.monotonic() > end:
                raise LockBusy(tickets.busy_text(root, tid, wait)) from None
            if _break_dead(lock):
                continue
            try:
                stale = time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS
            except OSError:
                time.sleep(0.01)
                continue
            if stale and not _lock_text(lock) and tickets.break_stale(lock):
                continue  # nobody is named in it (its writer died before writing): the age rule
            if time.monotonic() > end:
                raise LockBusy(tickets.busy_text(root, tid, wait)) from None
            time.sleep(0.01)
    _held.add(lock)
    try:
        yield
    finally:
        try:
            with contextlib.suppress(OSError):
                if _own(lock):
                    procs.unlink(lock)
        finally:
            _held.discard(lock)  # after the unlink: a SIGTERM in between still finds the lock held


def _check_private(path: Path) -> None:
    """A private file (agent environment, hooks, stdin) is stored only if git leaves this exact file alone."""
    from orch import harness

    for anc in path.parents:
        if anc.name.lower() == ".orch":
            harness.check_private_path(
                anc.parent, path
            )  # refuses, writes nothing, if git would show or track it
            return
    raise Refused(f"{path} is not inside .orch; orch will not store private files there.")


def _atomic(path: Path, text: str, mode: int = 0o666) -> None:
    if mode == 0o600:
        _check_private(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)  # private from the first byte
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        procs.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(root: Path, tid: str) -> dict | None:
    try:
        rec = json.loads(record_path(root, tid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and rec.get("run") else None


def _write(root: Path, rec: dict) -> None:
    _atomic(record_path(root, rec["ticket"]), json.dumps(rec, indent=2, ensure_ascii=False) + "\n")


def _delete(root: Path, tid: str) -> None:
    procs.unlink(record_path(root, tid))


def _running(pid, started) -> bool:
    if isinstance(pid, int) and procs.boxed():
        return True  # inside the sandbox no outside process can be asked after: never settle its run
    if not isinstance(pid, int) or not services.pid_alive(pid):
        return False
    now_started = pid_started(pid) if started else None
    return not (started and now_started and not same_start(now_started, started))  # else the pid was reused


def state(rec: dict, at: float | None = None) -> str:
    """alive | dead | maybe-stale for a claim record."""
    at = time.time() if at is None else at
    pid = rec.get("pid")
    if isinstance(pid, int):
        # alive while the wrapper OR its agent still runs (a killed wrapper must not free a working agent)
        if _running(pid, rec.get("pid_started")) or _running(
            rec.get("agent_pid"), rec.get("agent_pid_started")
        ):
            return "alive"
        return "dead"
    try:
        idle = at - _parse(rec["renewed_at"])
    except (KeyError, ValueError):
        idle = 0
    return "maybe-stale" if idle > lease_seconds() else "alive"


_FROM_DISK: dict = {}  # snapshot(): no record given, read it


class Snapshot:
    """What is true about the run on a ticket at one moment (snapshot() makes it).

    rec      the claim record, None when nobody holds the ticket
    state    alive | maybe-stale | dead, None without a record
    alive    a helper works on it for sure
    held     the record still counts: its helper is alive or may be. A record left by a helper that was
             killed (kill -9, power loss) never blocks the waiting line or the dispatcher (ORCH-3720)
    why      the reason for that answer in plain words
    pending  the input that waits for the helper
    session  its terminal session is there (asks the terminal program)

    The last two are read only when asked for: most callers want one word, and the lists ask for every run."""

    def __init__(self, root: Path | None, tid: str | None, rec: dict | None, at: float | None):
        self.root, self.tid, self.rec = root, tid, rec or None
        if not self.rec:
            self.state = None
        else:
            self.state = state(self.rec) if at is None else state(self.rec, at)
        self.alive = self.state == "alive"
        self.held = self.state in ("alive", "maybe-stale")

    @property
    def why(self) -> str:
        if self.state is None:
            return "no helper holds the ticket"
        if not isinstance(self.rec.get("pid"), int):
            seen = self.rec.get("renewed_at") or "an unknown time"
            return f"claimed without a process, last heard of at {seen}"
        return "its process runs" if self.alive else "its process is gone"

    @functools.cached_property
    def pending(self) -> list[dict]:
        return undelivered(self.root, self.tid)

    @functools.cached_property
    def session(self) -> bool:
        from orch import runs_live

        return runs_live.session_exists(self.root, self.tid)


def snapshot(
    root: Path | None, tid: str | None = None, *, rec: dict | None = _FROM_DISK, at: float | None = None
) -> Snapshot:
    """The one reader (ORCH-4925): does a helper run on this ticket, and how do we know? Every surface asks
    here, so they all say the same. rec: a record the caller has read already (None: there is none); it is
    judged as it is. root may be None only with a rec, when just state, alive, held and why are asked."""
    if rec is _FROM_DISK:
        rec = read(root, tid)
    elif tid is None and rec:
        tid = rec.get("ticket")
    return Snapshot(root, tid, rec, at)


_Popen = (
    subprocess.Popen
)  # this module's own: a test that replaces subprocess.Popen to count starts keeps its count


def _ps_table() -> list[tuple[int, int, int]] | None:
    """(pid, parent pid, process group) of every process, from one `ps` call; None when it cannot be read
    (then only the process group is ended, as before). Tests replace this."""
    exe = next((p for p in ("/bin/ps", "/usr/bin/ps") if os.path.exists(p)), None)  # never a bare name
    if exe is None:
        return None
    try:
        with _Popen(
            [exe, "-axo", "pid=,ppid=,pgid="],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as p:
            try:
                out, _ = p.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                return None
    except (OSError, subprocess.SubprocessError):
        return None
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and all(x.lstrip("-").isdigit() for x in parts):
            rows.append((int(parts[0]), int(parts[1]), int(parts[2])))
    return rows or None


def _below(pids, table: list[tuple[int, int, int]]) -> list[int]:
    """Every process started (directly or not) by one of `pids`, parents before children; never 0, 1 or us."""
    kids: dict[int, list[int]] = {}
    for p, pp, _ in table:
        kids.setdefault(pp, []).append(p)
    out: list[int] = []
    todo = list(pids)
    seen = set(todo) | {0, 1, os.getpid()}
    while todo:
        for k in kids.get(todo.pop(), []):
            if k not in seen:
                seen.add(k)
                out.append(k)
                todo.append(k)
    return out


def _end_pids(pids: list[int], grace: float) -> None:
    """SIGTERM each of these processes, wait up to `grace` for all to go, then SIGKILL what is left. A pid
    that is gone (or not ours) is skipped. A pid whose start time changed during the grace is another
    process that got the number again: it is never SIGKILLed (ORCH-3979). POSIX only."""
    import signal

    born = {p: pid_started(p) for p in pids}
    for sig in (signal.SIGTERM, signal.SIGKILL):
        left = []
        for p in pids:
            if sig == signal.SIGKILL and not _same_process(p, born.get(p)):
                continue
            try:
                os.kill(p, sig)
                left.append(p)
            except (ProcessLookupError, PermissionError):
                pass
        end = time.monotonic() + grace
        while left and time.monotonic() < end:
            left = [p for p in left if services.pid_alive(p)]
            if left:
                time.sleep(0.05)
        pids = left
        if not pids:
            return


def _same_process(pid: int, born: str | None) -> bool:
    """The pid is still the process whose start time was `born` (unknown either way counts as the same)."""
    now = pid_started(pid) if born else None
    return not (born and now and not same_start(now, born))


def end_leftovers(pgid: int, grace: float = 2.0) -> list[int]:
    """ORCH-2502: a helper's agent has ended; end what it left running in its process group, with
    everything those processes started. The tool starts each MCP server of the person's setup (a browser
    server through `npm exec`, ...) as a child; a tool that ends without closing them leaves them running
    for good, each with its own browser (about 60 such processes after ten helpers on 29 Nov). The
    processes this process started itself (and their children) are never touched, so the caller may share
    the group (a live run's pane). Returns the pids it ended. POSIX only; never raises."""
    if os.name == "nt":
        return []
    try:
        table = _ps_table()
        if not table:
            return []
        me = os.getpid()
        mine = {me, *_below([me], table)}
        left = [p for p, _, g in table if g == pgid and p not in mine and p > 1]
        if not left:
            return []
        pids = left + [p for p in _below(left, table) if p not in mine]
        _end_pids(pids, grace)
        return pids
    except Exception:  # noqa: BLE001  cleaning up never fails the run
        return []


def kill_tree(pid: int, grace: float = 2.0) -> bool:
    """SIGTERM, then SIGKILL, a process and (when it leads its own group) the group, and every process they
    started that left the group (ORCH-2502: an MCP server's browser leads its own; the list is read before
    anything is ended, while the parents still say whose they are). Windows: taskkill /T. False only when
    orch could not even try (Windows without taskkill.exe): the caller must not say it stopped."""
    if os.name == "nt":
        from orch import safegit  # late: safegit needs addons

        exe = safegit.taskkill_exe()  # full path in the system folder, never a bare name (project .venv, cwd)
        if exe is None:
            print(
                "orch: taskkill.exe was not found in the system folder; the process was not stopped.",
                file=sys.stderr,
            )
            return False
        subprocess.run([exe, "/PID", str(pid), "/T", "/F"], capture_output=True)
        return True
    import signal

    def send(sig):
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def gone() -> bool:
        # Our own child that has ended stays a zombie (and looks alive) until it is reaped. Look without
        # reaping (WNOWAIT): its owner still reads the real exit status (a reaped Popen reports 0), and we do
        # not wait out the grace and then SIGKILL a process that is still in its SIGTERM handler.
        with contextlib.suppress(ChildProcessError, OSError, AttributeError):
            if os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                return True
        return not services.pid_alive(pid)

    away: list[int] = []  # started by this tree, but in a process group of their own
    with contextlib.suppress(Exception):
        table = _ps_table() or []
        own = os.getpgid(pid) == pid
        tree = [pid] + ([p for p, _, g in table if g == pid and p != pid] if own else [])
        groups = {p: g for p, _, g in table}
        away = [p for p in _below(tree, table) if not (own and groups.get(p) == pid)]
    send(signal.SIGTERM)
    end = time.monotonic() + grace
    while time.monotonic() < end and not gone():
        time.sleep(0.05)
    if not gone() and services.pid_alive(pid):
        send(signal.SIGKILL)
    if away:
        _end_pids(away, max(0.5, end - time.monotonic()))
    return True


def new_run_id() -> str:
    return "r_" + "".join(secrets.choice(_ALPHA) for _ in range(8))


def _new_record(
    tid: str, by: str, agent: str, mode: str, ticket: dict, reason: str | None, root: Path | None = None
) -> dict:
    t = tickets.now()
    rec = {
        "schema": "orch.run/1",
        "ticket": tid,
        "run": new_run_id(),
        "by": by,
        "agent": agent,
        "mode": mode,
        "folder": str(Path(root).resolve()) if root else None,
        "tmux": None,
        "pid": None,
        "pid_started": None,
        "host": host(),
        "started_at": t,
        "renewed_at": t,
        "pending": False,
        "stop_requested": None,
        "seen_revision": tickets.revision(ticket),
        "seen_history": history.length(ticket),
    }
    if reason:
        rec["reason"] = reason[:200]
    return rec


# ---------------------------------------------------------------- pending input


def _pending_read(root: Path, tid: str, change: bool = False) -> list[dict]:
    """change: read to write it back. A file that is there but cannot be read right now (antivirus, OneDrive,
    a Windows sharing violation) is tried again and then raises, so what waits in it is never saved over."""
    out = []
    for n in range(5):
        try:
            lines = pending_path(root, tid).read_text(encoding="utf-8").splitlines()
            break
        except FileNotFoundError:
            return out
        except OSError:
            if not change:
                return out
            if n == 4:
                raise
            time.sleep(0.05)
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("id") and item.get("text"):
            out.append(item)
    return out


def _pending_write(root: Path, tid: str, items: list[dict]) -> None:
    delivered = [i for i in items if i.get("delivered_at")]
    keep = [i for i in items if not i.get("delivered_at")] + delivered[-200:]  # ids stay for dedupe
    keep.sort(key=lambda i: items.index(i))
    _atomic(pending_path(root, tid), "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in keep))
    startnote.kept(root, tid, keep)


def read_state(root: Path, tid: str, ids) -> dict[str, bool]:
    """ORCH-3060: of these input ids queued for the ticket, which its helper read (True) or not yet (False).
    Ids never queued there are left out."""
    want = set(ids)
    return {i["id"]: bool(i.get("delivered_at")) for i in _pending_read(root, tid) if i["id"] in want}


def undelivered(root: Path, tid: str) -> list[dict]:
    return [i for i in _pending_read(root, tid) if not i.get("delivered_at")]


def _human_author(by, via, kind, phone=None) -> bool:
    """An ALLOWLIST (also for older lines without the field): a person's answer or message, by human:<name>,
    or a phone text that carries the sender's phone id (only the relay's phone-text path stores it). A bare
    name, an empty by, orch, a host, an agent, an event or a start request is never a person's input."""
    if kind not in ("answer", "message", "text"):
        return False
    by = str(by or "")
    if by.startswith("human:") and len(by) > len("human:"):
        return True
    return via == "phone" and isinstance(phone, str) and PHONE_ID_RE.fullmatch(phone) is not None


def _writer_may(root: Path, i: dict) -> bool:
    if i.get("phone") and not people.phone_may_start(root, str(i["phone"]), i.get("at")):
        return False
    return people.person_may(root, str(i.get("by", "")), "start")


def person_wrote_since(root: Path, tid: str, at: str) -> bool:
    """A person who may start work wrote to the ticket after `at` (read or not). Not the copy of an answer a
    running helper gets: what an answer lets go is read on its question (relay_space._person_since)."""
    return any(
        i.get("human") in (True, None)
        and i.get("kind") != "answer"
        and i.get("via") not in ("start", "slots")
        and _human_author(i.get("by", ""), i.get("via"), i.get("kind"), i.get("phone"))
        and str(i.get("at") or "") >= at  # whole seconds: the same one counts
        and _writer_may(root, i)
        for i in startnote.messages(root, tid, _pending_read(root, tid), read=True)
    )


def human_waiting(root: Path, tid: str) -> list[dict]:
    """Undelivered input a person wrote (owner, phone, a page), never an agent's (agent:*, or written from
    inside an agent) and never a run's own start prompt or slot request. Only this may start a run. The
    stored flag is never trusted alone: the allowlist (by/via/phone) is checked again (older lines have no
    flag). With the sandbox on it must be one orch itself took in (startnote)."""
    out = []
    for i in startnote.messages(root, tid, undelivered(root, tid)):
        if i.get("via") in ("start", "slots"):
            continue
        rule = _human_author(i.get("by", ""), i.get("via"), i.get("kind"), i.get("phone"))
        # people list on: this phone's person, or the person who wrote it, may not start work (now): it stays
        # queued, no start
        if rule and not startrule.ask("waiting_text", None, sender=lambda i=i: _writer_may(root, i)):
            continue
        if rule and i.get("human") in (True, None):
            out.append(i)
    return out


def _ts(t) -> float | None:
    try:
        return _parse(str(t))
    except ValueError:
        return None


def unread_for_finish(root: Path, tid: str) -> list[dict]:
    """The undelivered input that keeps an agent from moving the ticket to Review or Done (ORCH-914): a
    person's input (the human_waiting allowlist), or other input (an orch or relay event) newer than the
    agent's last start (its last delivered input, or the live claim's start). A run's own start or slot
    request and an agent's line (a watcher's nudge) never hold a status move."""
    items = _pending_read(root, tid)
    starts = [_ts(i["delivered_at"]) for i in items if i.get("delivered_at")]
    rec = read(root, tid)
    if rec and state(rec) != "dead":
        starts.append(_ts(rec.get("started_at")))
    last = max((s for s in starts if s is not None), default=None)
    out = []
    for i in items:
        if i.get("delivered_at") or i.get("via") in ("start", "slots"):
            continue
        if _human_author(i.get("by", ""), i.get("via"), i.get("kind"), i.get("phone")) and i.get("human") in (
            True,
            None,
        ):
            out.append(i)
        elif not str(i.get("by") or "").startswith("agent:") and last is not None:
            at = _ts(i.get("at"))
            if at is None or at > last:
                out.append(i)
    return out


def human_sent(root: Path, tid: str) -> list[dict]:
    """The messages a person wrote to the ticket's helper, read or not, oldest first (the last 200 read ones
    are kept for dedupe): what the chat of a session shows as theirs after a reload. The same allowlist as
    human_waiting; a run's start prompt, a slot request, an answer or an agent's line
    is never in it, nor (sandbox on) one orch did not take in: a helper may have written it (ORCH-6769)."""
    out = []
    for i in startnote.as_noted(root, tid, _pending_read(root, tid)):
        if i.get("via") in ("start", "slots") or i.get("kind") != "message":
            continue
        if _human_author(i.get("by", ""), i.get("via"), i.get("kind"), i.get("phone")) and i.get("human") in (
            True,
            None,
        ):
            out.append(i)
    return out


def _drop_start_prompts_locked(root: Path, tid: str) -> None:
    """A live run's first prompt waits in the pending file until the tool is up. When that run ends before
    it went in, it is removed: the next start writes its own prompt from the ticket (no nested prompt).
    What it held was never read and waits again (ORCH-6641), in the same write: nobody who reads in
    between sees it as read."""
    items = _pending_read(root, tid)
    keep = [i for i in items if i.get("delivered_at") or i.get("via") != "start"]
    if len(keep) == len(items):
        startnote.kept(root, tid, items, whole=False)  # what the helper read in the sandbox
        return
    held = {x for i in items if i not in keep for x in i.get("carries") or []}
    for i in keep:
        if i["id"] in held:
            i.pop("delivered_at", None)
    _pending_write(root, tid, keep)
    startnote.back(root, tid, list(held), [i["id"] for i in items if i not in keep])


START_TEXT_MAX = 40000  # the start prompt orch builds itself (a person's own text stays at 8000)

PHONE_ID_RE = re.compile(r"ph_[A-Za-z0-9_-]{1,64}")


def _pending_add_locked(
    root: Path,
    tid: str,
    by: str,
    kind: str,
    text: str,
    via: str | None,
    pid: str | None,
    *,
    phone: str | None = None,
    starts: bool = True,
    wake: dict | None = None,
) -> dict:
    if kind not in PENDING_KINDS:
        raise Refused(f"Input kind must be one of: {', '.join(PENDING_KINDS)}.")
    text = (text or "").strip()
    # The start prompt is built by orch from the ticket (note, Done when, queued messages), each part already
    # clipped; their sum may pass what a person may send (ORCH-1122), so it gets its own, larger limit.
    limit = START_TEXT_MAX if via == "start" else 8000
    if not text or len(text) > limit:
        raise Refused(f"The text must be 1 to {limit} characters.")
    if pid is not None and not re.fullmatch(r"p_[a-z0-9]{6,32}", pid):
        raise Refused("An input id looks like p_ followed by 6 to 32 lowercase letters or digits.")
    items = _pending_read(root, tid, True)
    if pid and any(i["id"] == pid for i in items):
        return next(i for i in items if i["id"] == pid)  # same id twice = once
    tool = tickets.agent_tool()
    if tool:  # written from inside an agent: an agent's item whatever by says (never a person's input)
        by = f"agent:{tool}"
    item = {
        "id": pid or "p_" + "".join(secrets.choice(_ALPHA) for _ in range(10)),
        "at": tickets.now(),
        "by": by,
        "kind": kind,
        "text": text,
    }
    if phone is None:
        phone = people.acting_phone()  # queued while a phone's message is handled: checked when it starts
    if phone is not None and not tool and PHONE_ID_RE.fullmatch(str(phone)):
        item["phone"] = phone  # the relay's phone-text path: the sender's phone id
    item["human"] = starts and not tool and _human_author(by, via, kind, item.get("phone"))
    if via:
        item["via"] = via
    if wake:
        item["wake"] = wake
    if via == "slots":
        # ORCH-4023: "at" has whole seconds and a file's mtime can be equal too (coarse clock), so two starts
        # queued in the same moment stood in line by their random ticket ids; seq keeps the order they came in
        item["seq"] = _next_seq()
    startnote.came(root, tid, item, bool(tool))
    _pending_write(root, tid, items + [item])
    return item


_SEQ = [0]
_SEQ_LOCK = threading.Lock()


def _next_seq() -> int:
    """A wall-clock number in nanoseconds that only grows inside this process (a waiting line tie-breaker)."""
    with _SEQ_LOCK:
        _SEQ[0] = max(time.time_ns(), _SEQ[0] + 1)
        return _SEQ[0]


def pending_add(
    root: Path,
    tid: str,
    by: str,
    kind: str,
    text: str,
    via: str | None = None,
    pid: str | None = None,
    *,
    phone: str | None = None,
    starts: bool = True,
    wake: dict | None = None,
) -> dict:
    """Queue input for a ticket (under the ticket's run lock) and flag a running claim. phone: the sender's
    phone id, passed only by the relay's phone-text path. starts=False: a line for the helper's next run that
    never starts one itself, also when a person's click made it (a discarded question, ORCH-3443). wake: a
    helper must be started for it (ORCH-6255: orch.toread, which asks who may)."""
    with locked(root, tid):
        item = _pending_add_locked(root, tid, by, kind, text, via, pid, phone=phone, starts=starts, wake=wake)
        rec = read(root, tid)
        if rec and not rec.get("pending"):
            rec["pending"] = True
            _write(root, rec)
        return item


def pending_discard(root: Path, tid: str, item_id: str) -> None:
    """Take back an item queued a moment ago (the step that goes with it failed). Never a delivered one."""
    with locked(root, tid):
        items = _pending_read(root, tid)
        keep = [i for i in items if i["id"] != item_id or i.get("delivered_at")]
        if len(keep) != len(items):
            _pending_write(root, tid, keep)
        rec = read(root, tid)
        if rec is not None and rec.get("pending") and not any(not i.get("delivered_at") for i in keep):
            rec["pending"] = False
            _write(root, rec)


def unsend_input(root: Path, tid: str, item_id: str) -> dict:
    """A person takes back ONE message that the agent has not read yet. The item is looked up again inside the
    ticket's run lock: read meanwhile (or not there) means refuse, never a half-removed message. Returns the
    removed item (its text goes back into the person's message box)."""
    with locked(root, tid):
        items = _pending_read(root, tid, True)
        item = next((i for i in items if i["id"] == item_id), None)
        if item is None:
            raise Refused("There is no waiting message with that id. It may already be gone.")
        if item.get("delivered_at"):
            raise Refused("The helper already read this message; send a correction instead.")
        if item.get("via") in ("start", "slots"):
            raise Refused("That is not a message you wrote, so it can't be taken back.")
        keep = [i for i in items if i["id"] != item_id]
        _pending_write(root, tid, keep)
        rec = read(root, tid)
        if rec is not None and rec.get("pending") and not any(not i.get("delivered_at") for i in keep):
            rec["pending"] = False
            _write(root, rec)
        return item


def mark_delivered_locked(root: Path, tid: str, ids: list[str]) -> None:
    items = _pending_read(root, tid, True)
    for i in items:
        if i["id"] in ids and not i.get("delivered_at"):
            i["delivered_at"] = tickets.now()
    _pending_write(root, tid, items)
    rec = read(root, tid)
    if rec is not None:
        rec["pending"] = any(not i.get("delivered_at") for i in items)
        _write(root, rec)


def prompt_add_locked(root: Path, tid: str, by: str, prompt: str, item_ids: list[str]) -> None:
    """A live start's first input: queued like any other, pasted when the agent is ready. What it holds
    (item_ids) is marked read with it, and noted on it: a start that fails gives that back. The caller
    holds the run lock."""
    new = _pending_add_locked(root, tid, by, "text", prompt, "start", None)
    items = _pending_read(root, tid, True)
    unread = [i["id"] for i in items if i["id"] in item_ids and not i.get("delivered_at")]
    fresh = startnote.fresh(root, tid, [i for i in items if i["id"] in unread])
    for i in items:
        if i["id"] == new["id"]:
            i["carries"] = unread
    _pending_write(root, tid, items)
    mark_delivered_locked(root, tid, unread)
    startnote.holds(root, tid, new["id"], fresh)


def not_there_yet(rec: dict | None, items: list[dict]) -> bool:
    """ORCH-6641: a start that may still fail, so nobody is told "Working": a live start whose first prompt
    is unread (no window yet, or nobody in it), or a watched one-step start that has shown nothing yet
    (`unheard` on its record). items: the ticket's pending input, from the same one read as the question
    what was read."""
    if not rec:
        return False
    if rec.get("unheard"):
        return True
    return rec.get("mode") == "live" and any(
        i.get("via") == "start" and not i.get("delivered_at") for i in items
    )


def undeliver(root: Path, tid: str, ids: list[str], fresh: Sequence[str] = ()) -> bool:
    """The agent may never have read these (its start hung): they wait again for the next start, not lost.
    fresh: those of them that could start the ticket when this start took them in (startnote.fresh).
    Returns True when something was put back."""
    if not ids:
        return False
    with locked(root, tid):
        items = _pending_read(root, tid, True)
        for i in items:
            if i["id"] in ids:
                i.pop("delivered_at", None)
        _pending_write(root, tid, items)
        startnote.back(root, tid, [i for i in ids if i in fresh])
        rec = read(root, tid)
        if rec is not None:
            rec["pending"] = True
            _write(root, rec)
    return True


def mark_delivered(root: Path, tid: str, ids: list[str]) -> None:
    with locked(root, tid):
        mark_delivered_locked(root, tid, ids)
    notify_working(root)


def notify_working(root: Path) -> None:
    """A phone text just went into a run (or its run exists): tell the phone "Working" now, not on the next
    inbox pull. Best effort, never fails the run; the pull stays as the fallback."""
    try:
        from orch import relay

        if (relay._v3_path(root)).is_file():
            relay.send_working(root)
    except Exception:  # noqa: BLE001 - nothing here may break a run
        pass
    try:  # ORCH-6311: a workspace whose request a helper here just read hears Working
        from orch import relayask

        relayask.tell_working_soon(root)
    except Exception:  # noqa: BLE001 - as above
        return


# ---------------------------------------------------------------- claim, renew, release


def _busy(rec: dict, why: str, queued: bool) -> Busy:
    from orch import net

    when = net.when(rec.get("started_at"))  # local time, like orch run status
    return Busy(
        f"A helper is already working on this ticket (started by {rec.get('by', 'someone')} {when}). "
        f"{why}".strip(),
        {
            "holder": {"by": rec.get("by"), "run": rec.get("run")},
            "since": rec.get("started_at"),
            "pending": queued or bool(rec.get("pending")),  # work already waits for the agent
        },
    )


def _ref(ticket: dict, tid: str) -> str:
    return str(ticket.get("key") or tid)


def _same_event_waits(root: Path, tid: str, by: str, text: str) -> bool:
    """The same request (who, words) waits undelivered already: a refused start asked again is not queued
    twice. An item written from inside a helper is stored under its tool, so that is compared too."""
    tool = tickets.agent_tool()
    who = f"agent:{tool}" if tool else by
    words = (text or "").strip()
    return any(
        i.get("kind") == "event" and i.get("via") is None and i.get("by") == who and i.get("text") == words
        for i in undelivered(root, tid)
    )


def first_brief(root: Path, tid: str, by: str, text: str | None) -> None:
    """The words given with a start that begins right away (`orch run start --text`) wait as input just before
    the prompt is built, so they are in it (ORCH-6536: only a busy ticket and the waiting line kept them)."""
    if (text or "").strip() and not _same_event_waits(root, tid, by, text):
        pending_add(root, tid, by, "event", text)


def claim(
    root: Path,
    tid: str,
    by: str,
    agent: str,
    mode: str = "oneshot",
    *,
    pid: int | None = None,
    take_over: bool = False,
    reason: str | None = None,
    busy_text: str | None = None,
    folder: Path | None = None,
    prepare: bool = False,
    hand: bool = False,
    retry_of: str | None = None,
    start_opts: dict | None = None,
    claimant: tuple[int, str | None] | None = None,
    lead: str | None = None,
) -> dict:
    """Take the claim on a ticket, or raise Busy. A busy ticket queues `busy_text` as input (same lock).
    hand: `orch run claim` with no process of orch's (a session or a sprint job works on it): its start
    is never judged by the start timeout (ORCH-3658).
    folder: where the agent works when that is not the workspace root (a separate copy); it goes in the
    record. prepare: a prepare-only run (ORCH-738): the ticket stays in Backlog, marked Preparing.
    lead: the space whose lead helper holds the ticket (ORCH-4226, a hand claim): the same lock and the same
    one-run-per-ticket rule as every other claim; see lead_renew, lead_release and stale_hand_claim."""
    from orch import runs_live, service_guard

    service_guard.work(root)  # ORCH-5296: never for a helper run of another workspace
    ticket = tickets.load(root, tid)
    with locked(root, tid):
        if prepare:
            ticket = tickets.load(
                root, tid
            )  # read again under the lock: a person may have moved it meanwhile
        cur = read(root, tid)
        if cur:
            st = state(cur)
            if st == "alive" or (st == "maybe-stale" and not take_over):
                if not busy_text and cur.get("prepare"):  # a Start during Prepare goes on into the work
                    busy_text = f"{by} asked for more work on this ticket."
                if st == "maybe-stale":
                    cur.setdefault("maybe_stale_since", tickets.now())
                    why = "It has been quiet for a while. To take it over: orch run start --take-over"
                elif not busy_text:  # no words queue nothing: an empty item only blocks done (ORCH-1871)
                    why = f'To give it more work: orch run send {_ref(ticket, tid)} "<what to do>"'
                elif isinstance(cur.get("pid"), int):
                    why = (
                        "Your request is saved; it goes in when the helper is done. "
                        f'To give it new information now: orch run send {_ref(ticket, tid)} "<text>"'
                    )
                else:  # a claim made by hand (orch run claim): no process of orch's to look at (#2055)
                    why = (
                        "It was claimed by hand (orch run claim); your request is saved for that session. "
                        "If that session is finished, free the ticket with "
                        f"orch run release {_ref(ticket, tid)} and start it again."
                    )
                queued = False
                if busy_text:
                    # a repeated start queues its note once (#1293)
                    if not _same_event_waits(root, tid, by, busy_text):
                        _pending_add_locked(root, tid, by, "event", busy_text, None, None)
                    if history.is_person_line(by) and not tickets.agent_tool():
                        startnote.pressed(root, tid, cur["run"], by)
                    cur["pending"], queued = True, True
                if queued or st == "maybe-stale":
                    _write(root, cur)
                raise _busy(cur, why, queued)
        if prepare and (ticket.get("status") != "open" or ticket.get("started")):
            raise Refused("Only a ticket in Backlog that no helper started yet can be prepared.")
        _drop_start_prompts_locked(root, tid)
        rec = _new_record(tid, by, agent, mode, ticket, reason, Path(folder) if folder else root)
        if pid:
            rec["pid"], rec["pid_started"] = pid, pid_started(pid)
        if hand:
            rec["hand"] = True
            if claimant:  # the session or job that claimed it: run tend frees the claim once it is gone
                rec["claimant_pid"], rec["claimant_started"] = claimant
            if lead:
                rec["lead"] = lead
        elif tickets.hidden_kind(ticket) == tickets.SPACE_LEAD and isinstance(ticket.get("space"), str):
            rec["lead"] = ticket["space"]  # the lead's own session: it and its holds count once (ORCH-4337)
        if (
            retry_of
        ):  # the one retry of a start that ran out of time: in the record from the start (ORCH-3658)
            rec["retry_of"] = retry_of
        if start_opts:  # how this start was asked for, so its one retry starts the same way (ORCH-3992)
            rec["start_opts"] = start_opts
        if prepare:
            rec["prepare"] = True
        if any(not i.get("delivered_at") for i in _pending_read(root, tid)):
            rec["pending"] = True
        if cur:  # dead pid, or maybe-stale with --take-over: the old claim is replaced. It ended when it
            # was last seen; its files go with it (the env file may hold key values; ORCH-3725)
            _end_locked(root, tid, cur, _last_seen(cur), new=rec)
        else:
            _write(root, rec)
        startnote.ran(root, tid, rec["run"], rec)
        runs_live.note_ran(root, tid)
        from orch import restartcut

        restartcut.forget(root, tid)
    if cur:
        _say_ended(root, tid, cur)
    runhooks.fire("run_start", root=root, tid=tid, run=rec["run"], by=by)
    if ticket.get("status") in FINISHED:  # ORCH-4721: work on a finished ticket starts fresh
        with contextlib.suppress(Exception):
            tickets.end_sessions(root, tid, keep_picked=True)
    try:
        label = adapters.load(agent, root)["label"]
    except Refused:
        label = agent
    try:
        if prepare:  # not Working: Prepare only fills the ticket, it stays in Backlog
            # one write with its history line, keeping the revision: the person can edit the ticket meanwhile
            tickets.set_prepare(
                root, tid, "preparing", by, run=rec["run"], line=f"{label} is preparing the ticket"
            )
        else:
            tickets.mark_working(root, tid, by, label)
    except BaseException:
        # the ticket could not be marked: no claim stays behind it until its lease ends (ORCH-3725)
        with contextlib.suppress(Exception):
            release(root, tid, rec["run"])
        raise
    notify_working(root)
    return rec


def _relink_skills(root: Path) -> list[str]:
    """Every skill that is on reaches the helper about to start: a skill the person added to .agents/skills
    since the last `orch init` gets its link in the agent's own skills folder (ORCH-3309).
    Never stops a start."""
    from orch import skills

    try:
        skills.apply_agent_files(root)
    except (Refused, OSError) as e:
        return [f"Some skills could not be linked for the helper: {e}"]
    return []


def claim_routed(root: Path, tid: str, by: str, agent: str, mode: str, **kw) -> tuple[dict, list[str]]:
    """claim() after deciding where the agent works (worktrees.route): (record, notes for the person). The
    decision, the copy and the claim happen under ONE workspace lock (worktrees.start_lock), so two starts
    at the same moment cannot both find the folder free. A copy that cannot be made is never an error: the
    run works in the workspace folder."""
    from orch import worktrees

    with worktrees.start_lock(root):
        try:
            if tickets.is_manager(root, tid) or tickets.is_session(root, tid):
                folder, notes, after = (
                    root,
                    [],
                    [],
                )  # the Manager and a session without a ticket work in the workspace itself, never a copy
            else:
                folder, notes, after = worktrees.route(root, tid)
        except Exception:  # noqa: BLE001 - copies are an extra; a start never fails because of them
            folder, notes, after = root, [], []
        rec = claim(root, tid, by, agent, mode, folder=folder, **kw)
    if Path(folder) == Path(root):  # a copy gets its links in its own step; here the workspace's are renewed
        after = [*after, lambda: _relink_skills(root)]
    for step in after:  # the slow steps (harness files, setup command) run without the workspace lock
        try:
            notes = notes + step()
        except Exception:  # noqa: BLE001
            pass
    return rec, notes


def drop_refused_start(
    root: Path, tid: str, run: str, by: str, agent: str, before: dict, e: BaseException
) -> None:
    """A start that failed after its claim: no claim stays and the ticket is where it was (ORCH-6783)."""
    release(root, tid, run)
    with contextlib.suppress(Exception):  # the first error is the one the person reads
        try:
            label = adapters.load(agent, root)["label"]
        except Refused:
            label = agent
        why = str(e) if isinstance(e, Refused) else "the start failed"
        tickets.start_refused(root, tid, by, before, label, why, lambda: read(root, tid) is not None)


def set_process(root: Path, tid: str, run: str, pid: int, **fields) -> bool:
    with locked(root, tid):
        rec = read(root, tid)
        if not rec or rec["run"] != run:
            return False
        rec["pid"], rec["pid_started"] = pid, pid_started(pid)
        rec.update(fields)
        _write(root, rec)
        startnote.ran(root, tid, run, {**fields, "pid": rec["pid"], "pid_started": rec["pid_started"]})
        return True


def renew(root: Path, tid: str, run: str, ticket: dict | None = None, seen: bool = False) -> dict | None:
    """Mark an orch write by the run (lease). With seen: remember the ticket state the agent has now seen."""
    with locked(root, tid):
        rec = read(root, tid)
        if not rec or rec["run"] != run:
            return None
        rec["renewed_at"] = tickets.now()
        rec.pop("maybe_stale_since", None)
        if seen and ticket is not None:
            rec["seen_revision"] = tickets.revision(ticket)
            rec["seen_history"] = history.length(ticket)
        _write(root, rec)
        return rec


# A claim goes in one way only (ORCH-4932): _end_locked under the run lock, then _say_ended once the lock is
# free. Every caller (release, a claim that replaces a dead one, a start that ran out of time, a hand claim
# whose session is gone, the clean-up of killed helpers) decides under the same lock that this run is over.


def _end_locked(
    root: Path,
    tid: str,
    rec: dict,
    ended: float | None = None,
    new: dict | None = None,
    sessions: bool = False,
    failed: bool = False,
    cut: bool = False,
) -> None:
    """This run is over (the caller holds the run lock). ended: when it ended, when that is not now. new: the
    claim that takes its place, written over the old one: nobody ever sees the ticket free in between, and
    when it cannot be written the old claim still stands.
    The ticket's record of the run gets its end (history.md 'Runs') BEFORE the claim goes: whoever sees the
    claim gone reads a finished record (ORCH-2215). The ticket write waits 5 s at most for its own lock and
    nothing that holds that lock waits for this one.
    sessions: the helper itself ended the run (release); on a finished ticket its conversations are over too
    (ORCH-4721).
    cut: a signal nobody asked for ended it, maybe the computer shutting down (restartcut, ORCH-6868)."""
    if not cut:
        startnote.ended(root, tid, rec["run"])
    with contextlib.suppress(Exception):
        tickets.run_ended(root, tid, rec["run"], None if ended is None else _iso(ended), failed)
    if sessions:
        with contextlib.suppress(Exception):
            if tickets.load(root, tid).get("status") in FINISHED:
                tickets.end_sessions(root, tid)
    if new is None:
        _release_locked(root, tid, rec)
    else:
        _write(root, new)
        _drop_run_files(root, rec["run"])


def _say_ended(root: Path, tid: str, rec: dict, state: str = "stopped") -> None:
    """The second half of an end, after the run lock is released: the record gets its last line (`state`:
    done, failed or stopped), and whoever listens hears it once."""
    with contextlib.suppress(Exception):  # ORCH-6766: a Mac keeps what a stopped or crashed run left behind
        from orch import sandbox_procs

        sandbox_procs.sweep(rec["run"])
    from orch import record_hook

    record_hook.run_end(root, {**rec, "ticket": tid}, state)
    runhooks.fire("run_end", root=root, tid=tid, run=rec["run"], by=rec.get("by"))


def _release_locked(root: Path, tid: str, rec: dict) -> None:
    """Delete the claim and the files made for this run. Only _end_locked calls it."""
    _delete(root, tid)  # first: what the drop gives back is never seen beside a run that holds (ORCH-6641)
    _drop_start_prompts_locked(root, tid)
    _drop_run_files(root, rec["run"])


def _drop_run_files(root: Path, run: str) -> None:
    for leftover in (f"env-{run}.json", f"prompt-{run}.txt", f"hooks-{run}.json", f"mcp-{run}.json"):
        (run_dir(root) / leftover).unlink(missing_ok=True)  # files made for this run only


def one_ticket(root: Path, tid: str) -> None:
    """ORCH-4721: one session per ticket. Refused when a helper orch started for another ticket takes this
    one into its own session (`orch run claim`, `orch space hold`): it starts a helper for it instead. Never
    for a person's own session, nor for the hidden ones that look after many tickets (the Manager)."""
    run, own = os.environ.get("ORCH_RUN"), os.environ.get("ORCH_TICKET")
    if not run or not own or own == tid or not re.fullmatch(r"t_[a-z0-9]{6,16}", own):
        return
    rec = read(root, own)
    if not rec or rec.get("run") != run:
        return
    mine = tickets.load(root, own)
    kind = tickets.hidden_kind(mine)
    key = _ref(tickets.load(root, tid), tid)
    if kind == tickets.SPACE_LEAD:
        raise Refused(
            f"Each ticket has its own helper session. Send one off on {key}: "
            f"orch space send {mine.get('space')} {key}"
        )
    if kind is None:
        raise Refused(
            f"This session works on {_ref(mine, own)}, and each ticket has its own helper session. "
            f"Start one for {key}: orch run start {key}"
        )


def release(
    root: Path,
    tid: str,
    run: str | None = None,
    keep_if_pending: bool = False,
    failed: bool = False,
    stopped: bool = False,
    signalled: bool = False,
) -> dict:
    """End a claim. With keep_if_pending the claim stays while input waits (the wrapper runs once more).
    `failed`: the run ended with an error; its record on the ticket says so (tickets.run_ended). `stopped`:
    it was ended from outside, not by itself. `signalled`: a signal ended it, as when the computer shuts down:
    noted, so it goes on after a restart (restartcut, ORCH-6868)."""
    with locked(root, tid):
        rec = read(root, tid)
        if not rec or (run and rec["run"] != run):
            if run:
                startnote.ended(root, tid, run)  # its record is gone or another's: it ended all the same
            return {"released": False, "pending": bool(undelivered(root, tid))}
        waiting = bool(undelivered(root, tid))
        if keep_if_pending and waiting:
            return {"released": False, "pending": True}
        if signalled:
            from orch import restartcut

            restartcut.note(root, rec)
        cut = signalled and not (rec.get("stop_requested") or rec.get("closing"))
        _end_locked(root, tid, rec, sessions=True, failed=failed, cut=cut)
    _say_ended(root, tid, rec, "failed" if failed else "stopped" if stopped else "done")
    from orch import spacefolder, worktrees

    if spacefolder.of_ticket(root, tid):  # its helper may have changed the space's rules or skills
        t = tickets.load(root, tid)
        key = t.get("key") or tid
        spacefolder.note_change(root, t["space"], f"when the helper on {key} ended")

    worktrees.on_run_ended(root, tid)  # B12: a closed ticket's copy goes once its last run is over
    return {"released": True, "pending": waiting}


def is_hand(rec: dict | None) -> bool:
    """A claim made by hand (`orch run claim`, a space lead's hold): no process of orch's works under it."""
    return bool(rec and rec.get("hand")) and not isinstance(rec.get("pid"), int)


def own_hand_claim(rec: dict | None, run: str | None) -> bool:
    """ORCH-5103: this caller may act as the session that made this hand claim. That session has no ORCH_RUN
    (claim never sets one), so a caller with none counts; one that carries the run id of ANOTHER run (the
    Manager, a space's lead) counts only when it is the very process that made the claim."""
    if not is_hand(rec):
        return False
    if not run or run == rec["run"]:
        return True
    pid = rec.get("claimant_pid")
    return isinstance(pid, int) and claimant() == (pid, rec.get("claimant_started"))


def free_finished_hand(root: Path, tid: str) -> bool:
    """ORCH-5103: the ticket went to Review, closed or was reopened, so the piece of work a hand claim stood
    for is over. Its session often lives on, and nothing else would free the claim (a run of orch's ends by
    itself). Whoever goes on with the ticket claims or starts it again."""
    rec = read(root, tid)
    return is_hand(rec) and release(root, tid, rec["run"])["released"]


def lead_of(rec: dict | None) -> str | None:
    """The space whose lead holds this claim (ORCH-4226), else None. Only a hold (a hand claim): the lead's
    own session carries the mark too (lead_space) but holds no ticket of the space."""
    v = (rec or {}).get("lead")
    return v if isinstance(v, str) and v and (rec or {}).get("hand") else None


def lead_space(rec: dict | None) -> str | None:
    """The space whose lead this run belongs to: its own session or one of its holds (ORCH-4337)."""
    v = (rec or {}).get("lead")
    return v if isinstance(v, str) and v else None


def lead_renew(root: Path, tid: str, sid: str) -> bool:
    """The lead's heartbeat for one ticket: renewed only while the claim is still this space's lead's
    (compare and act under the run lock: a claim run tend just freed is never made again here)."""
    with locked(root, tid):
        rec = read(root, tid)
        if lead_of(rec) != sid or state(rec) == "dead":
            return False
        rec["renewed_at"] = tickets.now()
        rec.pop("maybe_stale_since", None)
        rec.pop("claimant_gone_at", None)
        _write(root, rec)
        return True


def lead_release(root: Path, tid: str, sid: str | None = None) -> dict | None:
    """End a lead's claim on a ticket (of space `sid`, or of any space's lead). A claim of anyone else (a
    helper sent off on it, a person's session) is never touched. Returns the freed record, else None."""
    rec = read(root, tid)
    if not lead_of(rec) or (sid and lead_of(rec) != sid):
        return None
    res = release(root, tid, rec["run"])  # the run id is unique: same run, same lead (checked under the lock)
    return rec if res["released"] else None


def _lead_stale(root: Path, rec: dict, at: float) -> str | None:
    """Why a lead's claim no longer holds its ticket (ORCH-4226), else None: its session ended, its
    heartbeat is older than the lease, the ticket left the space or went to Review or closed, or the space is
    finished or gone."""
    from orch import spaces

    sid = lead_of(rec)
    cp = rec.get("claimant_pid")
    if isinstance(cp, int) and not _running(cp, rec.get("claimant_started")):
        return "the lead helper of its space stopped"
    try:
        idle = at - _parse(rec.get("renewed_at") or rec["started_at"])
    except (KeyError, ValueError):
        idle = 0
    if idle > lease_seconds():
        return f"the lead helper of its space was silent for {int(lease_seconds() // 60)} minutes"
    try:
        t = tickets.load(root, rec["ticket"])
    except Exception:  # noqa: BLE001 - a ticket that cannot be read is held by nobody
        return "the ticket cannot be read"
    if t.get("status") in ("review", *tickets.CLOSED):
        return "the ticket is finished"
    if t.get("space") != sid:
        return "the ticket left the space"
    try:
        if spaces.load(root, sid).get("finished_at"):
            return "its space is finished"
    except Refused:
        return "its space is gone"
    return None


# A Working ticket with no run gets this long for its agent to start. A start writes
# its claim within seconds: Python start-up plus at most the 10 s run-lock wait, before tmux or the agent tool
# start at all (they run under the claim). 120 s is far above that worst case.
ORPHAN_GRACE_SECONDS = 120


# ORCH-4073: a claim made by hand (orch run claim: a session or a sprint job) has no process of orch's, so it
# never turned "dead" and held its ticket from the dispatcher for good (13 Dec: 21 Ready tickets held by jobs
# of 10 Dec that ended without releasing). run tend frees it once the process that claimed it is gone for
# STALE_CLAIM_SECONDS, or, for a claim that recorded no process (made before this), once nothing renewed it
# for UNKNOWN_CLAIM_SECONDS.
STALE_CLAIM_SECONDS = 2 * 3600
UNKNOWN_CLAIM_SECONDS = 24 * 3600
# ORCH-4860: a helper killed together with its wrapper leaves its record; it stays listed as ended this long
DEAD_RECORD_SECONDS = 24 * 3600
_LAUNCHERS = frozenset(
    ("sh", "bash", "zsh", "dash", "fish", "ksh", "tcsh", "csh")
    + ("env", "uv", "uvx", "timeout", "nohup", "orch", "xargs", "make", "sudo", "su", "script")
    # long-lived parents never end with the session: past them no claimant is found (the quiet-day rule)
    + ("tmux", "screen", "sshd", "login", "terminal", "iterm2")
    + ("wezterm-gui", "alacritty", "kitty", "ghostty")
)
_TOPS = frozenset(("launchd", "init", "systemd", "kernel_task"))


def _ps_names() -> dict[int, tuple[int, str]] | None:
    """{pid: (parent pid, program name)} of every process, from one `ps` call; None when it cannot be read.
    Tests replace this."""
    exe = next((p for p in ("/bin/ps", "/usr/bin/ps") if os.path.exists(p)), None)
    if exe is None:
        return None
    try:
        with _Popen(
            [exe, "-axo", "pid=,ppid=,comm="],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
        ) as p:
            try:
                out, _ = p.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                return None
    except (OSError, subprocess.SubprocessError):
        return None
    rows: dict[int, tuple[int, str]] = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            rows[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return rows or None


def claimant(start: int | None = None) -> tuple[int, str | None] | None:
    """The process a hand claim belongs to: the nearest parent of this command that is not a shell or a
    launcher (the agent tool's session, a sprint job), as (pid, its start time). None when none is found."""
    table = _ps_names()
    if not table:
        return None
    pid = os.getppid() if start is None else start
    for _ in range(12):
        if pid <= 1 or pid not in table:
            return None
        ppid, name = table[pid]
        name = os.path.basename(name).lstrip("-").lower()  # a login shell shows as -zsh
        if name in _TOPS:
            return None
        if name not in _LAUNCHERS:
            return pid, pid_started(pid)
        pid = ppid
    return None


def stale_hand_claim(root: Path, tid: str, at: float | None = None) -> str | None:
    """ORCH-4073, run tend: frees a hand claim of this computer whose claimant is gone for
    STALE_CLAIM_SECONDS (the first time it is seen gone is noted in the record), or that recorded no
    claimant and was not renewed for UNKNOWN_CLAIM_SECONDS. Returns why it was freed, else None."""
    at = time.time() if at is None else at
    with locked(root, tid):
        rec = read(root, tid)
        if not rec or not rec.get("hand") or isinstance(rec.get("pid"), int) or rec.get("host") != host():
            return None
        cp = rec.get("claimant_pid")
        if lead_of(rec):  # a space lead's hold: its own, shorter rules (ORCH-4226)
            why = _lead_stale(root, rec, at)
            if not why:
                return None
        elif isinstance(cp, int):
            if _running(cp, rec.get("claimant_started")):
                if rec.pop("claimant_gone_at", None):
                    _write(root, rec)
                return None
            if not rec.get("claimant_gone_at"):
                rec["claimant_gone_at"] = _iso(at)
                _write(root, rec)
                return None
            try:
                gone = at - _parse(rec["claimant_gone_at"])
            except (KeyError, ValueError):
                gone = 0
            try:  # and quiet as long: a helper still writing through orch keeps its ticket
                quiet = at - _parse(rec.get("renewed_at") or rec["started_at"])
            except (KeyError, ValueError):
                quiet = 0
            if min(gone, quiet) < STALE_CLAIM_SECONDS:
                return None
            why = f"the session that claimed it ended more than {STALE_CLAIM_SECONDS // 3600} hours ago"
        else:
            try:
                quiet = at - _parse(rec.get("renewed_at") or rec["started_at"])
            except (KeyError, ValueError):
                return None
            if quiet < UNKNOWN_CLAIM_SECONDS:
                return None
            why = f"nothing was done under its claim for {UNKNOWN_CLAIM_SECONDS // 3600} hours"
        _end_locked(root, tid, rec)
    _say_ended(root, tid, rec)
    by = str(rec.get("by") or "someone")
    return f"Freed the ticket from the claim of {by} (started {rec.get('started_at') or '?'}): {why}."


def stale_unbound_claim(root: Path, tid: str, at: float | None = None) -> str | None:
    """ORCH-7068: frees a claim of this computer that is not made by hand and never got a process id (a start
    that did not get that far), once nothing was done under it for UNKNOWN_CLAIM_SECONDS and neither its agent
    process, its terminal session nor a session of its own works on the ticket. Returns why, else None."""
    at = time.time() if at is None else at
    with locked(root, tid):
        rec = read(root, tid)
        if not rec or rec.get("hand") or isinstance(rec.get("pid"), int) or rec.get("host") != host():
            return None
        last = _last_seen(rec)
        if last is None or at - last <= UNKNOWN_CLAIM_SECONDS:
            return None
        if _running(rec.get("agent_pid"), rec.get("agent_pid_started")) or holders.working(root, tid, at):
            return None
        if rec.get("mode") == "live":
            from orch import runs_live

            if runs_live.session_exists(root, tid):
                return None
        _end_locked(root, tid, rec, last)
    _say_ended(root, tid, rec)
    return (
        f"Freed the ticket from the claim of {rec.get('by') or 'someone'} (started "
        f"{rec.get('started_at') or '?'}): no helper process was ever noted, and it was quiet for "
        f"{UNKNOWN_CLAIM_SECONDS // 3600} hours."
    )


def _last_seen(rec: dict) -> float | None:
    """The latest time the record of a run says anything happened in it, or None."""
    times = (rec.get("started_at"), rec.get("renewed_at"), (rec.get("live") or {}).get("since"))
    return max((ts for ts in map(_ts, times) if ts is not None), default=None)


def clear_dead(root: Path, tid: str, by: str, at: float | None = None) -> bool:
    """ORCH-4860, run tend: the record of a helper that was killed with its wrapper (a restart, kill -9) goes
    with its run files DEAD_RECORD_SECONDS after it was last seen. The ticket is settled first, so a pass cut
    off in between does the rest next time. Input that waits stays queued."""
    at = time.time() if at is None else at

    def old(rec: dict | None) -> bool:
        if not rec or rec.get("host") != host() or state(rec, at) != "dead":
            return False
        last = _last_seen(rec)
        return last is not None and at - last > DEAD_RECORD_SECONDS

    rec = read(root, tid)
    if not old(rec):
        return False
    if not holders.working(root, tid, at):  # a session of its own works on it right now: it stays Working
        settle(root, tid, by, ignore_input=True)
    with locked(root, tid):
        cur = read(root, tid)
        if not old(cur) or cur["run"] != rec["run"]:
            return False  # started again meanwhile
        _end_locked(root, tid, cur, _last_seen(cur))  # it ended when it was last seen, not now
    _say_ended(root, tid, cur)
    return True


def settle(
    root: Path, tid: str, by: str, say: bool = True, ignore_input: bool = False, text: str | None = None
) -> bool:
    """A run ended (or never came): a ticket still Working is Ready again, so every surface that shows the
    ticket status (dashboard, Focus, phone) says what is true. Never touches a ticket a run holds now."""
    if tickets.is_general(root, tid) or tickets.is_manager(root, tid) or tickets.is_session(root, tid):
        return False

    def busy() -> bool:
        # a run holds it, or a person's answer or message still waits to go in: that work is not over, the
        # ticket stays Working (the next start delivers it; a one-step run already ran once more for it)
        if snapshot(root, tid).held:
            return True
        return not ignore_input and any(i.get("via") != "start" for i in undelivered(root, tid))

    with contextlib.suppress(Exception):  # best effort: a run ending must never fail here
        return tickets.agent_stopped(root, tid, by, busy, say, text)
    return False


# QUEUED INPUT: only the automation host starts runs for queued input; the run wrapper never starts runs.
# A run that ends leaves what still waits in the pending file (never deleted) and the ticket Ready.


def settle_orphan(root: Path, tid: str, at: float | None = None) -> bool:
    """`orch run status` (the dashboard asks every few seconds): a ticket Working longer than the grace with
    no run on it (a phone text or a person moved it, a start that never came) is Ready again. Input that waits
    stays queued for the next start."""
    at = time.time() if at is None else at
    try:
        t = tickets.load(root, tid)
        if t.get("status") != "active" or snapshot(root, tid).held:
            return False
        if at - _parse(t["updated_at"]) < ORPHAN_GRACE_SECONDS:
            return False
        if holders.working(root, tid, at):
            return False  # ORCH-3558: a session of its own (no run, no claim) works on it right now
        from orch import diag_incident

        diag_incident.capture(
            root, "orphan_ticket", ticket=tid, fingerprint=tid, now=at
        )  # the evidence, BEFORE recovery
        # no run record at all: no helper ever started on it (a person or a phone text moved it, a start never
        # came), so the history must not say a helper stopped (ORCH-235). A dead record did run and stop.
        text = None if read(root, tid) else tickets.NOT_STARTED_TEXT
        return settle(root, tid, "orch", ignore_input=True, text=text)
    except Exception as e:  # noqa: BLE001 - never fails `orch run status`, but is never silent either
        why = f"{e.__class__.__name__}: {e}"
        print(f"orch: could not check whether {tid} is worked on: {why}", file=sys.stderr)
        return False


# ---------------------------------------------------------------- a start that never got an agent

START_TIMEOUT_SECONDS = 60  # a started run has this long to get its agent going, then it is said not to have


# Windows: a live tool takes minutes to come up (MCP servers, plugins, scanned process starts): its start is
# not judged failed before runs_live.STARTUP_SECONDS (same number), whatever the shorter limit says.
LIVE_START_FLOOR_SECONDS = 240 if os.name == "nt" else 0


def start_timeout_seconds() -> float:
    """START_TIMEOUT_SECONDS; ORCH_RUN_START_TIMEOUT_SECONDS changes it (tests)."""
    try:
        return float(os.environ.get("ORCH_RUN_START_TIMEOUT_SECONDS", START_TIMEOUT_SECONDS))
    except ValueError:
        return START_TIMEOUT_SECONDS


LOAD_FACTOR_MAX = 3.0  # a busy computer gives a start up to this many times the limit (ORCH-3658)


def load_now() -> tuple[float | None, int]:
    """(1-minute load average or None where there is none, processor count)."""
    cores = os.cpu_count() or 1
    try:
        return os.getloadavg()[0], cores
    except (AttributeError, OSError):  # Windows has no load average
        return None, cores


def load_factor() -> float:
    """How much longer a start may take on this computer now: 1 when the load is at most one per core, up to
    LOAD_FACTOR_MAX when it is higher (a host at load 10-30 with sprint jobs starts its tool in 80 s+)."""
    load, cores = load_now()
    if not load:
        return 1.0
    return max(1.0, min(LOAD_FACTOR_MAX, load / cores))


def start_state(rec: dict, at: float | None = None) -> dict:
    """What the start looked like when it was judged, for the debug log (no text of the agent's)."""
    at = time.time() if at is None else at
    pid = rec.get("pid")
    try:
        waited = round(at - _parse(rec["started_at"]), 1)
    except (KeyError, ValueError):
        waited = None
    load, cores = load_now()
    return {
        "mode": rec.get("mode"),
        "agent": rec.get("agent"),
        "waited_s": waited,
        "limit_s": round(_limit(rec), 1),
        "load1": round(load, 1) if load is not None else None,
        "cores": cores,
        "wrapper": "none"
        if not isinstance(pid, int)
        else ("alive" if _running(pid, rec.get("pid_started")) else "gone"),
        "agent_pid": bool(rec.get("agent_pid")),
        "live_state": (rec.get("live") or {}).get("state"),
        "retry": bool(rec.get("retry_of")),
    }


def agent_up(rec: dict) -> bool:
    """The agent of this claim is going: its process exists (one turn at a time) or the live tool is up."""
    if rec.get("agent_pid") or rec.get("up"):
        return True
    if rec.get("mode") == "live":
        return (rec.get("live") or {"state": "starting"}).get("state") != "starting"
    return False


_NO_LOGIN = re.compile(r"not logged in|log ?in|sign ?in|authenticat|api key|unauthori[sz]ed|credential", re.I)


def start_failure_reason(root: Path, rec: dict) -> str:
    """Why no agent appeared, as ONE OF A FIXED SET of plain messages. Never text copied from the agent's log
    (it can hold keys, tokens or credential URLs, and this goes to ticket history, Chat, the phone, hooks)."""
    if rec.get("died"):  # check_start_timeout read its screen (ORCH-5231)
        return rec["died"]
    name = str(rec.get("agent") or "")
    with contextlib.suppress(Exception):
        binary = (adapters.load(name, root).get("detect") or {}).get("binary")
        if binary and not adapters.find_binary(binary):
            return "helper command not found"
    tail = ""
    log = log_file(root, rec)
    if log:
        with contextlib.suppress(OSError):
            data = log_bytes(log, 2000).decode("utf-8", "replace")
            lines = [ln.strip() for ln in data.splitlines() if ln.strip()]
            tail = lines[-1] if lines else ""
    if tail and _NO_LOGIN.search(tail):
        from orch import health

        health.soon(root, force=True)  # ORCH-44: the dashboard and phone learn which login stopped
        return "no login"
    if rec.get("mode") == "live":
        from orch import runs_live

        if not runs_live.tmux_bin():
            return "tmux is not installed"
        with contextlib.suppress(Exception):
            if not runs_live.session_exists(root, rec["ticket"]):
                return "couldn't open the terminal session"
    with contextlib.suppress(Exception):
        from orch import syncgate

        if syncgate.live_holder(root) is not None:
            return "orch is syncing"
    return TIMED_OUT


TIMED_OUT = (
    "it did not start in time"  # nothing else was found: the agent only did not come up before the limit
)


_NO_FOLDER = re.compile(r"PermissionError|Operation not permitted|Permission denied|getcwd", re.I)
_NO_PROGRAM = re.compile(r"command not found|No such file or directory|No module named|ModuleNotFound", re.I)


_LOG_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,120}\.log\Z")


def log_file(root: Path, rec: dict | None) -> Path | None:
    """The output file a run record names; None when it names none, or anything but a log in .orch/run/logs.
    A helper can write its own record, and orch opens the file outside the helper's sandbox: so never another
    place, and never through a link (ORCH-4381)."""
    from orch import runfiles

    rel = (rec or {}).get("log")
    folder = run_dir(root) / "logs"
    if not isinstance(rel, str) or not rel.startswith(".orch/run/logs/"):
        return None
    name = rel.removeprefix(".orch/run/logs/")
    if not _LOG_NAME.match(name) or any(
        runfiles.is_link(p) for p in (root / ".orch", run_dir(root), folder, folder / name)
    ):
        return None
    return folder / name


def log_bytes(path: Path | None, last: int) -> bytes:
    """The last bytes of such a file, opened without following a link; OSError when it cannot be read."""
    from orch import runfiles

    if path is None:
        raise FileNotFoundError("no log")
    fd = os.open(path, os.O_RDONLY | runfiles.NOFOLLOW | runfiles.NONBLOCK | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - last))
        return f.read(last)


def _died_at_once(rec: dict) -> bool:
    """A live start whose terminal opened and whose wrapper is already gone, with no agent: it failed now,
    not when the time limit is over (ORCH-5231). A run that is being stopped or closed did not fail."""
    return (
        rec.get("mode") == "live"
        and bool(rec.get("tmux"))
        and isinstance(rec.get("pid"), int)
        and not (rec.get("hand") or rec.get("stop_requested") or rec.get("closing"))
        and not agent_up(rec)
        and state(rec) == "dead"
    )


def _keep_last_lines(root: Path, tid: str, rec: dict) -> None:
    """Read what a start that died at once left on its screen, before its session is removed: the lines go to
    a private log of the run (redacted), the reason (fixed words, as start_failure_reason) on `rec`."""
    from orch import runs_live
    from orch.phone_view import redact

    with contextlib.suppress(Exception):
        lines, code = runs_live.last_lines(root, tid)
        text = "\n".join(lines)
        if _NO_FOLDER.search(text):
            rec["died"] = "its terminal was not allowed to read a file or folder it needs (run orch doctor)"
        elif _NO_PROGRAM.search(text):
            rec["died"] = "a program or file it needs is missing (run orch doctor)"
        elif lines or code is not None:
            rec["died"] = "its terminal closed at once" + (f" (exit code {code})" if code is not None else "")
        if lines and not rec.get("log"):
            log = run_dir(root) / "logs" / f"{rec['run']}-start.log"
            with open_log(log) as f:
                f.write((redact(text) + "\n").encode("utf-8"))
            rec["log"] = log.relative_to(root).as_posix()


def _log_detail(log: Path) -> str:
    from orch.phone_view import redact

    with contextlib.suppress(OSError):
        data = log_bytes(log, 2000).decode("utf-8", "replace")
        lines = [ln.strip() for ln in data.splitlines() if ln.strip()]
        return _clip(redact(lines[-1]), 200) if lines else ""
    return ""


PANE_ALIVE_SECONDS = 60  # a live terminal counts as starting up while what it shows keeps changing


def _live_pane_has_output(root: Path, tid: str, rec: dict | None = None, at: float | None = None) -> bool:
    """A live session that shows output which CHANGED within PANE_ALIVE_SECONDS is starting up, not missing.
    The first sight of a screen counts as a change; a screen that then stays the same (an error with an open
    shell) stops counting after PANE_ALIVE_SECONDS, so it still times out. The hash and time of the last
    change are kept in the run record."""
    import hashlib

    from orch import runs_live

    at = time.time() if at is None else at
    with contextlib.suppress(Exception):
        if not runs_live.session_exists(root, tid):
            return False
        pane = runs_live.tmux(root, "capture-pane", "-p", "-t", runs_live.target(tid))
        text = pane.stdout.strip() if pane is not None and pane.returncode == 0 else ""
        if not text:
            return False
        digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]
        with locked(root, tid):
            cur = read(root, tid)
            if not cur or (rec and cur["run"] != rec["run"]):
                return False
            if cur.get("pane_hash") != digest:
                cur["pane_hash"], cur["pane_changed_at"] = digest, _iso(at)
                _write(root, cur)
                return True
            return at - _parse(cur["pane_changed_at"]) < PANE_ALIVE_SECONDS
    return False


def _limit(rec: dict) -> float:
    """The start limit for this run now: a live tool gets three times as long (a whole terminal start-up), and
    a busy computer up to LOAD_FACTOR_MAX times more (ORCH-3658)."""
    limit = start_timeout_seconds() * (3 if rec.get("mode") == "live" else 1) * load_factor()
    if rec.get("mode") == "live":
        limit = max(limit, LIVE_START_FLOOR_SECONDS)
    return limit


def _stuck(rec: dict, at: float) -> bool:
    """No agent after the limit. A claim made by hand (orch run claim with no process: a session or a sprint
    job works on it) has no start to judge: it is never stuck here (ORCH-3658)."""
    if rec.get("hand"):
        return False
    if _died_at_once(rec):
        return True
    try:
        return not agent_up(rec) and at - _parse(rec["started_at"]) >= _limit(rec)
    except (KeyError, ValueError):
        return False


def check_start_timeout(root: Path, tid: str, at: float | None = None) -> str | None:
    """`orch run status` and Chat (polled): a run that had START_TIMEOUT_SECONDS and still has no agent
    is ended, and a person is told why (the ticket waits with the reason; in Chat a message from the workspace
    replaces "is working"). Returns the text said, else None (also when the one retry of a start that ran
    out of time is going). Never raises."""
    at = time.time() if at is None else at
    try:
        rec = read(root, tid)
        # only this machine's own runs (a claim file that arrived by sync is not ours to judge)
        if not rec or rec.get("host") != host() or not _stuck(rec, at):
            return None
        if _died_at_once(rec):
            _keep_last_lines(root, tid, rec)
        elif rec.get("mode") == "live" and _live_pane_has_output(root, tid, rec, at):
            return None
        reason = start_failure_reason(root, rec)
        text = f"Couldn't start the helper: {reason}"
        with locked(root, tid):  # decide and release in one step: a run that got its agent meanwhile stays
            cur = read(root, tid)
            if not cur or cur["run"] != rec["run"] or not _stuck(cur, at):
                return None
            diag.log(  # what the start looked like, so the cause can be read later (ORCH-3658)
                "run.start_timeout",
                "warn",
                root=root,
                ticket=tid,
                run=rec["run"],
                reason=reason,
                **start_state(cur, at),
            )
            from orch import diag_incident

            diag_incident.capture(
                root, "start_failed", ticket=tid, run=rec["run"], fingerprint=text
            )  # before the claim goes
            _end_locked(root, tid, cur)
        _say_ended(root, tid, cur)
        _stop_leftovers(root, tid, rec)  # only after the claim is really gone
        if reason == TIMED_OUT and _retry_start(root, tid, rec, at):
            return None  # a new start is going: nothing failed for the person yet
        other = read(root, tid)
        if other and other["run"] != rec["run"]:  # someone took the ticket meanwhile: it is not waiting
            return None
        _say_start_failed(root, tid, rec, text)
        return text
    except Exception as e:  # noqa: BLE001 - never fails the status call that asks, but is never silent
        print(
            f"orch: could not check whether {tid} got its agent: {e.__class__.__name__}: {e}", file=sys.stderr
        )
        return None


def _retry_start(root: Path, tid: str, rec: dict, at: float) -> bool:
    """A start that only ran out of time is started again ONCE on its own (ORCH-3658): never a retry, a
    prepare run or Chat. True when the new start is going (the ticket stays Working) or waits in line for a
    free helper place (ORCH-5512), else False (it waits as before)."""

    st = start_state(rec, at)
    try:
        rec = startnote.trusted(root, tid, rec)
    except Refused:
        return False
    if rec.get("retry_of") or rec.get("prepare") or tickets.is_general(root, tid):
        return False
    # ORCH-3992: the first start's API credit, model, --allow, fresh and priority, not only its tool and mode
    opts = rec.get("start_opts") if isinstance(rec.get("start_opts"), dict) else {}
    credit = rec.get("credit") if isinstance(rec.get("credit"), dict) else opts.get("credit")
    try:
        start(
            root,
            tid,
            rec.get("by") or "orch",
            agent=rec.get("agent"),
            mode=rec.get("mode"),
            fresh=bool(opts.get("fresh")),
            allow=opts.get("allow") or None,
            credit=credit or None,
            model=opts.get("model"),
            priority=opts.get("priority") or "normal",
            take_over=opts.get("take_over") is True,  # ORCH-5661
            _retry_of=rec["run"],
        )
    except Exception as e:  # noqa: BLE001 - the retry may be refused (limit, busy): the ticket then waits
        if isinstance(e, Busy) and _retry_in_line(root, tid, rec["run"]):
            # ORCH-5512: every helper place is taken, so the retry waits in line and starts by itself:
            # nothing failed for the person. Like every start in line the ticket is not Working meanwhile.
            said = (
                f"The helper did not start within {int(st['waited_s'] or 0)} s; it waits in line and starts "
                "once more by itself"
            )
            diag.log("run.start_retry_in_line", "info", root=root, ticket=tid, run=rec["run"])
            if not settle(root, tid, "orch", ignore_input=True, text=said):
                with contextlib.suppress(Exception):
                    tickets.log(root, tid, said, "orch")
            return True
        diag.log(
            "run.start_retry_refused", "warn", root=root, ticket=tid, run=rec["run"], why=e.__class__.__name__
        )
        return False
    with contextlib.suppress(Exception):
        tickets.log(
            root,
            tid,
            f"The helper did not start within {int(st['waited_s'] or 0)} s; starting it once more",
            "orch",
        )
    return True


def _retry_in_line(root: Path, tid: str, run: str) -> bool:
    """The retry of `run` stands in line for a free helper place (its start is kept there with the mark)."""
    with contextlib.suppress(Exception):
        return any(
            i.get("via") == "slots" and isinstance(i.get("start"), dict) and i["start"].get("retry_of") == run
            for i in undelivered(root, tid)
        )
    return False


def _stop_leftovers(root: Path, tid: str, rec: dict) -> None:
    """What is left of the start: its wrapper (only when the pid is the one recorded with its start time: a
    reused pid is never killed) and a live run's terminal session (exact name)."""
    from orch import runtoken

    rec = runtoken.with_processes(root, tid, rec)
    pid = rec.get("pid")
    if isinstance(pid, int) and rec.get("pid_started") and _running(pid, rec["pid_started"]):
        with contextlib.suppress(Exception):
            kill_tree(pid)
    if rec.get("mode") == "live":
        from orch import runs_live

        with contextlib.suppress(Exception):
            runs_live.tmux(root, "kill-session", "-t", runs_live.target(tid))  # "=name:" matches exactly


def _say_start_failed(root: Path, tid: str, rec: dict, text: str) -> None:
    """Where a person looks: the run line (ticket waits with the reason), Chat, ticket history, the log."""
    by = f"agent:{rec.get('agent')}"
    if log := log_file(root, rec):
        detail = _log_detail(log)  # read BEFORE orch's own line goes in: it is the agent's last line
        with contextlib.suppress(OSError), open_log(log) as f:
            f.write((text + "\n").encode("utf-8"))
            if detail:  # the agent's own last line, for the person who opens this log: redacted
                f.write(("orch: the helper's last line was: " + detail + "\n").encode("utf-8"))
    with contextlib.suppress(Exception):
        kept = f". What its terminal showed last: {rec['log']}" if rec.get("died") and rec.get("log") else ""
        tickets.log(root, tid, text + kept, "orch")
    if rec.get("prepare"):  # Prepare fails quietly: the ticket stays in Backlog as saved (ORCH-738)
        with contextlib.suppress(Exception):
            tickets.set_prepare(
                root, tid, "not_prepared", "orch", why="the helper did not start", run=rec["run"]
            )
    if tickets.is_general(root, tid):  # Chat: an answer from the workspace instead of "is working" for ever
        from orch import chat, relay

        with contextlib.suppress(Exception):
            chat.record(root, relay.new_id(), addons.workspace_id(root) or "workspace", "orch", text)
    else:
        with contextlib.suppress(Exception):
            tickets.wait_for_start(root, tid, text, by)
    runhooks.fire("run_state", root=root, tid=tid, run=rec["run"], state="start_failed", reason=text)


def say_chat_start_died(root: Path, tid: str, rec: dict) -> None:
    """ORCH-7021: a Chat helper that ended with an error before it was ever up. It ended inside its own
    terminal, so the start limit (check_start_timeout) never judged it and Chat stayed silent. Said once, not
    again while it is still the newest line. Never raises."""
    if (rec.get("live") or {}).get("state", "starting") != "starting" or rec.get("up"):
        return
    with contextlib.suppress(Exception):
        if not tickets.is_general(root, tid):
            return
        from orch import chat, relay

        reason = start_failure_reason(root, rec)
        if reason == TIMED_OUT:  # nothing else was found: it did not run out of time, it ended
            reason = "it stopped with an error"
        text = f"Couldn't start the helper: {reason}"
        newest = [m.get("text") for m in chat.status(root)["messages"]][-1:]
        if newest != [text]:
            chat.record(root, relay.new_id(), addons.workspace_id(root) or "workspace", "orch", text)


# ---------------------------------------------------------------- the footer


SEEN_TEXT_MAX = 160  # the footer clips a line here; a longer text was not fully shown


def _words(text) -> str:
    return " ".join(str(text or "").split())


def _mark_seen_input(root: Path, tid: str, run: str, shown: list[dict]) -> None:
    """The footer just showed these history lines to the live run. Queued input whose words ARE a shown
    line (an answer or message a person wrote, short enough to be shown whole) is marked delivered:
    `orch run input` must not hand the same words over a second time after the run acted on them (ORCH-1775).
    Input that no shown line carries stays queued, also a short one whose words only occur inside a longer
    line ("no" in "Added the notes"): the helper never saw it as input. A note sent back from Review is shown
    with its lead ("Asked for changes: <note>", the Reviewer's or the Auto Reviewer's): that line is the
    note."""
    # exactly what the footer printed (clipped), and who wrote it
    lines = [(str(h.get("by", "")), _words(_clip(h.get("text", ""), SEEN_TEXT_MAX))) for h in shown]
    lines = [(by, line) for by, line in lines if line]
    if not lines:
        return
    sent_back = (tickets.CHANGES_LINE, tickets.SENT_BACK_LINE, tickets.AUTO_SENT_BACK_LINE)
    leads = ("", *(_words(x) + " " for x in sent_back))
    with locked(root, tid):
        rec = read(root, tid)
        if not rec or rec["run"] != run or rec.get("mode") != "live":
            return
        ids = []
        for i in undelivered(root, tid):
            text = _words(i.get("text"))
            if (
                i.get("via") not in ("start", "slots")
                and text
                and len(text) <= SEEN_TEXT_MAX
                and any(by == i.get("by") and line in {lead + text for lead in leads} for by, line in lines)
            ):
                ids.append(i["id"])
        if ids:
            mark_delivered_locked(root, tid, ids)


def footer(root: Path, argv_by: str | None, tid_hint: str | None = None) -> str | None:
    """'New on t_x since you looked: ...' for the run this process belongs to, once per new revision."""
    run, tid = os.environ.get("ORCH_RUN"), os.environ.get("ORCH_TICKET")
    if not run or not tid:
        # a hand-started agent has no ORCH_RUN: it is the pid-less claim whose `by` it passes as --by
        tid = tid_hint if isinstance(tid_hint, str) else None
        rec = read(root, tid) if tid and re.fullmatch(r"t_[a-z0-9]{6,16}", tid) else None
        if not rec or rec.get("pid") is not None or not argv_by or rec.get("by") != argv_by:
            return None
        run = rec["run"]
    if not tid or not re.fullmatch(r"t_[a-z0-9]{6,16}", tid):
        return None
    rec = read(root, tid)
    if not rec or rec["run"] != run:
        return None
    ticket = tickets.load(root, tid)
    said = (_news_line(root, tid, rec, ticket, argv_by), _input_waits_line(root, tid, rec, ticket))
    return "\n".join(line for line in said if line) or None


def _input_waits_line(root: Path, tid: str, rec: dict, ticket: dict) -> str | None:
    """ORCH-6369: said after every command while input waits that would refuse the finish, so the helper reads
    it before that. After the news line, which marks what it showed whole as read."""
    if rec.get("stop_requested") or not unread_for_finish(root, tid):
        return None
    return f"New input waits for you: orch run input {ticket.get('key') or tid}"


def _news_line(root: Path, tid: str, rec: dict, ticket: dict, argv_by: str | None) -> str | None:
    run = rec["run"]
    if tickets.revision(ticket) <= rec.get("seen_revision", 0):
        renew(root, tid, run)
        return None
    own = {f"agent:{rec.get('agent')}", argv_by} - {history.SYNC_BY}  # a demoted line is never "own"
    news = [h for h in history.lines(root, ticket)[rec.get("seen_history", 0) :] if h.get("by") not in own]
    renew(root, tid, run, ticket, seen=True)
    if not news:
        return None
    _mark_seen_input(root, tid, run, news[:3])
    shown = "; ".join(f"{_clip(h.get('text', ''), 160)} ({h.get('by', '?')})" for h in news[:3])
    more = f" (+{len(news) - 3} more)" if len(news) > 3 else ""
    return f"New on {tid} since you looked: {shown}{more}"


# ---------------------------------------------------------------- the start of a helper (ORCH-4934)

# at the end on purpose: both read this module's names, and these stay reachable as runs.<name>
from orch.runs_prompt import (  # noqa: E402, F401
    _FILES_SHOWN,
    _LAUNCHER,
    CHANGES_CUT,
    CHANGES_MAX,
    DRAFTS_MIN,
    PLAN_CHANGE,
    PLAN_READY,
    PLAN_START,
    PREPARE_MODEL,
    THEIRS,
    _add_space,
    _changes_text,
    _clip,
    _description_plan,
    _done_when_plan,
    _drafts_plan,
    _epic_plan,
    _history_text,
    _ios_builds_plan,
    _item_text,
    _items_text,
    _launcher_plan,
    _model_plan,
    _plan_first_plan,
    _plan_open,
    _prepare_plan,
    _prepared_fresh_plan,
    _prepared_start_plan,
    _sandbox_plan,
    _title_text,
    asked_by_line,
    copies_plan,
    drafts_text,
    files_line,
    found_text,
    fresh_prompt,
    pick_card_text,
    picked_text,
    prepare_prompt,
    prepare_text,
    resume_prompt,
)
from orch.runs_start import (  # noqa: E402, F401
    LONG_CONVERSATION_BYTES,
    NO_LIVE,
    REACH_ASK,
    SESSION_IDLE_MAX,
    STDIN_NOTICE,
    _add_dir,
    _addon_waits,
    _agent_environ,
    _ask_addons,
    _ask_left_in_reply,
    _boxed,
    _close_door,
    _count_live,
    _credit_allowed,
    _drop_prepare_slot,
    _end_boxes,
    _helper_at_work,
    _live_key,
    _live_sessions,
    _live_spend_end,
    _long_and_cold,
    _on_term,
    _open_door,
    _permission_env,
    _prepare_end,
    _prepare_spent,
    _prepared_by,
    _record_turn,
    _run_turn,
    _send_on,
    _session_over,
    _start_hint,
    _start_pressed,
    _stream_error,
    _switch_turn,
    _tool_line,
    _wait_for_tool,
    _wrap,
    failure_text,
    health_signed_out,
    keep_subscription,
    no_live_reason,
    open_log,
    plan,
    refuse_if_held,
    set_process_fields,
    space_access,
    start,
    start_prepare,
    store_access,
    switch_next_turn,
    term_release,
    workdir_for,
    wrap,
    wrap_live,
)
