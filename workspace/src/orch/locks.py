"""Helpers take turns on a shared thing: a signed-in browser, a mailbox, an app deploy (ORCH-4723).

A lock has a free name (`browser:gmail`, `mailbox:info`, `deploy:shop`) and is held by one ticket over several
commands (`orch.hostslots` only lasts as long as one process). All locks of a workspace are in
`.orch/run/locks/locks.json` (runtime state, never in git), changed under one file lock. The folder holds
nothing else: a helper in the sandbox may write here, and nowhere else beside the files of other runs.

A lock never stays stuck. It ends at the first of these, seen by whoever looks next (no background job):
- the holder frees it;
- its time is up (15 minutes unless asked for longer, at most 2 hours; taking it again starts the time anew);
- the agent session (or the deploy) that took it has ended. A process that cannot be found: the time decides;
- its ticket went to Review, Done or Dropped, or is gone.

Locks are between helpers. A person is never held up: their deploy takes and waits for nothing, and they may
free any lock. A lock file that cannot be read or written never stops a deploy.
"""

from __future__ import annotations

import contextlib
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from orch import procs, statefile
from orch.errors import Refused, Taken

HOLD = 15 * 60  # how long a lock is held unless --for says otherwise
MAX_HOLD = 2 * 3600
WAIT = 90  # how long `take` waits: under the 2 minutes many agent tools give one command
MAX_WAIT = 3600
POLL = 1.0
NAME_MAX = 80
FINISHED = ("review", "done", "dropped")


FILE_BUSY = "The locks are being changed by another command. Run it again in a moment."


class _FileBusy(Refused):
    """Nobody is known to hold the lock; only the file could not be had."""


def _path(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "locks" / "locks.json"


def clean_name(name: str) -> str:
    """One spelling per thing: `Browser: Gmail ` and `browser:gmail` are the same lock."""
    n = "-".join(str(name).lower().split()).replace(":-", ":").replace("-:", ":")
    if not n or len(n) > NAME_MAX or not n.isprintable():
        raise Refused(
            f"A lock needs a name of 1 to {NAME_MAX} characters, e.g. browser:gmail or deploy:shop."
        )
    return n


def is_helper() -> bool:
    """An agent runs this command (in an orch run or its own session); everyone else is a person."""
    from orch import tickets

    return bool(tickets.agent_tool() or os.environ.get("ORCH_RUN"))


def session_pid() -> int | None:
    """The agent tool's own process above this command (it lives on between commands), else None."""
    from orch import holders, tickets

    tool = tickets.agent_tool()
    return holders.agent_process(tool) if tool else None


# ---------------------------------------------------------------- the file


@contextlib.contextmanager
def _open(root: Path):
    """The locks as a dict to change, saved on leaving when they changed; None when another command has the
    file right now. Locks that ended are gone from it."""
    with procs.file_lock(_path(root).with_suffix(".lock"), 2.0) as got:
        if not got:
            yield None
            return
        notes: list[str] = []
        saved = statefile.read_json(_path(root), notes=notes)
        for line in notes:
            print(f"orch: {line}", file=sys.stderr)
        now = time.time()
        data = {k: v for k, v in saved.items() if _holds(root, v, now)}
        yield data
        if data != saved or notes:
            statefile.write_json(_path(root), data)


def _holds(root: Path, lock, now: float) -> bool:
    if not isinstance(lock, dict):
        return False
    until = lock.get("until")
    if (
        isinstance(until, bool)
        or not isinstance(until, (int, float))
        or not now < until <= now + MAX_HOLD + 60
    ):
        return False
    return not _process_ended(lock) and not _ticket_finished(root, lock)


def _process_ended(lock: dict) -> bool:
    from orch import services

    pid, started = lock.get("pid"), lock.get("pid_started")
    if not isinstance(pid, int) or not started:
        return False
    if lock.get("space") != procs.own_space():  # a helper in the sandbox: its processes are not ours to find
        return False
    if not services.pid_alive(pid):
        return True
    seen = procs.pid_started(pid)
    return bool(seen) and not procs.same_start(seen, started)


def _ticket_finished(root: Path, lock: dict) -> bool:
    from orch import tickets

    if not lock.get("ticket") or lock.get("was_finished"):  # taken for a ticket that was finished already
        return False
    try:
        if not tickets.ticket_path(root, lock["ticket"]).exists():
            return True
        return tickets.load(root, lock["ticket"]).get("status") in FINISHED
    except Exception:  # noqa: BLE001 - a ticket that cannot be read right now: the time decides
        return False


# ---------------------------------------------------------------- take, free, list


def _mine(lock: dict, ticket: str | None, pid: int | None, by: str | None = None) -> bool:
    if lock.get("one_command"):  # a deploy that runs now: a second one waits, also of the same ticket
        return lock.get("pid") == os.getpid()
    if ticket and lock.get("ticket"):
        return lock["ticket"] == ticket
    if pid:
        return lock.get("pid") == pid
    # ORCH-5152: a person who took it with no ticket takes it again (the time starts anew), never held up
    # by their own lock
    return (
        not ticket
        and bool(by)
        and str(by).startswith("human:")
        and not lock.get("ticket")
        and not lock.get("pid")
        and lock.get("by") == by
    )


def _try(root: Path, name: str, ticket: str | None, by: str, hold: float, me: int | None, command=False):
    """(lock, already mine) when this caller holds `name` now; (the other's lock, None) when not; (None, None)
    when the file is busy. `command`: hold it for this one command only, and leave a lock that is already
    this helper's as it is."""
    with _open(root) as data:
        if data is None:
            return None, None
        old = data.get(name)
        if old and not _mine(old, ticket, me, by):
            return old, None
        if old and command:
            return old, True
        now = time.time()
        lock = {"ticket": ticket, "by": by, "since": old["since"] if old else now, "until": now + hold}
        pid = os.getpid() if command else me
        if pid:
            lock |= {"pid": pid, "pid_started": procs.pid_started(pid)}
            if space := procs.own_space():
                lock["space"] = space
        if command:
            lock["one_command"] = True
        if _ticket_finished(root, lock):
            lock["was_finished"] = True
        data[name] = lock
    return lock, bool(old)


def take(
    root: Path, name: str, ticket: str | None, by: str, hold: float = HOLD, wait: float = WAIT, say=None
) -> dict:
    """Hold `name` for `ticket`, waiting up to `wait` seconds for its turn. Refused when it stays taken."""
    name = clean_name(name)
    if not 0 < hold <= MAX_HOLD:
        raise Refused("--for is at most 2h. Take the lock again to keep it longer.")
    if not 0 <= wait <= MAX_WAIT:
        raise Refused("--wait is at most 1h.")
    pid = session_pid()
    lock = _wait_turn(root, name, ticket, wait, say, lambda: _try(root, name, ticket, by, hold, pid))[0]
    return {"name": name, **lock}


def _wait_turn(root: Path, name: str, ticket: str | None, wait: float, say, attempt) -> tuple[dict, bool]:
    end, said = time.monotonic() + wait, False
    while True:
        lock, mine = attempt()
        if mine is not None:
            return lock, mine
        if time.monotonic() >= end:
            raise Taken(busy_words(root, name, lock, ticket)) if lock else _FileBusy(FILE_BUSY)
        if say and lock and not said:
            say(f"orch: {held_words(root, name, lock)} Waiting for it.")
            said = True
        time.sleep(min(POLL, max(0.01, end - time.monotonic())))


def free(root: Path, name: str, ticket: str | None, anyone: bool = False) -> bool:
    """Give `name` back. False when nobody held it. Another ticket's lock: only a person (`anyone`)."""
    name = clean_name(name)
    with _open(root) as data:
        if data is None:
            raise _FileBusy(FILE_BUSY)
        old = data.get(name)
        if not old:
            return False
        if not anyone and not _mine(old, ticket, session_pid()):
            # ORCH-6247: mostly a `free` after a `take` that did not get it. The lock stays; no fault
            raise Taken(
                f"{held_words(root, name, old)} You do not hold it, so there is nothing to free. "
                "Go on with your ticket."
            )
        del data[name]
    return True


def rows(root: Path) -> list[dict]:
    """The locks held now, by name."""
    with _open(root) as data:
        if data is None:
            raise _FileBusy(FILE_BUSY)
        return [{"name": k, "key": _key(root, v), **v} for k, v in sorted(data.items())]


@contextlib.contextmanager
def during(root: Path, name: str, say=None, busy: str | None = None):
    """Hold `name` while the block runs (a deploy). Only between helpers: a person goes straight on. A ticket
    that held it before keeps it after. `busy`: said instead of who holds it (a lock no one takes by hand).
    Trouble with the lock file never stops the work."""
    if not is_helper():
        yield
        return
    from orch import tickets

    name = clean_name(name)
    taken = False
    try:
        ticket = (
            tickets.resolve(root, os.environ.get("ORCH_TICKET")) if os.environ.get("ORCH_TICKET") else None
        )
    except Exception:  # noqa: BLE001 - a run whose ticket is gone still deploys, as its session
        ticket = None
    by, me = tickets.current_actor(None), session_pid()
    try:
        _, mine = _wait_turn(
            root, name, ticket, WAIT, say, lambda: _try(root, name, ticket, by, MAX_HOLD, me, True)
        )
        taken = not mine
    except (OSError, _FileBusy) as e:
        if say:
            say(f"orch: going on without the lock {name} ({getattr(e, 'strerror', None) or e})")
    except Refused:
        if busy:
            raise Refused(busy) from None
        raise
    try:
        yield
    finally:
        if taken:
            with contextlib.suppress(OSError), _open(root) as data:
                if data and data.get(name, {}).get("pid") == os.getpid():
                    del data[name]


# ---------------------------------------------------------------- words


def _key(root: Path, lock: dict) -> str | None:
    from orch import tickets

    if not lock.get("ticket"):
        return None
    try:
        return tickets.load(root, lock["ticket"]).get("key") or lock["ticket"]
    except Exception:  # noqa: BLE001 - only a label
        return lock["ticket"]


def held_words(root: Path, name: str, lock: dict) -> str:
    who = _key(root, lock) or lock.get("by") or "Another helper"
    return f"{who} has {name} until {clock(lock['until'])} at the latest."


def clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def busy_words(root: Path, name: str, lock: dict, ticket: str | None) -> str:
    words = (
        f"{held_words(root, name, lock)} Do steps that do not need it, then try again: orch lock take {name}"
    )
    if not ticket:
        return words
    # ORCH-6152: a time `orch wait` takes, rounded up to the minute so the ticket wakes after the lock ended
    end = datetime.fromtimestamp(lock["until"] + 59).astimezone().isoformat(timespec="minutes")
    return f"{words}. Nothing else to do: orch wait {_key(root, {'ticket': ticket})} --until {end}"
