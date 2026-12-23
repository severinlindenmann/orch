"""Send to a stopped helper (ORCH-3272): `orch run continue <ticket> "<text>" --id <client id>`.

One step for the message box of a stopped helper's chat: the message is queued for the helper and the helper
starts on its saved conversation, in one go, so the page never has a message queued without a start or a start
without the message.
- Only a person; refused while a helper works on the ticket (then Send is a plain `orch run send`).
- The continuation is the ticket's newest saved conversation on this computer (tool, session id). If there
  is none, orch refuses with the reason (the page offers Start fresh as its own click). A conversation that
  is over (its ticket was finished, or it was idle for a day: runs._session_over) is not refused: the helper
  starts fresh from the ticket with the message.
- The client id makes a retry safe: the same id never queues twice; a second tab gets "Already continuing".
- A start that orch puts in line keeps the message queued (it goes in when the helper starts); any other
  refusal takes the message back, so its words stay in the box.
- `--background` (the dashboard, ORCH-3531): the answer comes once the message is queued, and the start runs
  on in a detached process, so Send never waits seconds for the helper to come up. A second Send while that
  start is under way only queues its message (the helper reads both). A start the detached process cannot
  make keeps the message queued and says why where a person looks (the ticket waits with the reason, history).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from orch import procs
from orch.errors import Refused

CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
TICKET = re.compile(r"t_[a-z0-9]{6,16}")
IDS_KEPT = 50
LOCK_WAIT = 10.0
# a start handed to the background counts as under way this long (then a Send starts again)
STARTING_FOR = 90.0
# ORCH-3992: a start whose process still runs is under way longer (a slow start under load), not for ever
STARTING_MAX = 600.0


def last_session(root: Path, tid: str, t: dict) -> dict | None:
    """The newest saved conversation of the ticket that can be continued on this computer, or None."""
    from orch import runs, tickets

    host = runs.host()
    rows = [s for s in t.get("sessions") or [] if isinstance(s, dict) and s.get("host") == host]
    for s in sorted(rows, key=lambda s: str(s.get("last_used") or ""), reverse=True):
        agent = s.get("agent")
        if isinstance(agent, str) and tickets.sessions_for(root, tid, t, agent, host) == s.get("id"):
            return {"agent": agent, "session": s["id"], "last_used": s.get("last_used")}
    return None


def _dir(root: Path) -> Path:
    """Runtime state of this computer: under .orch/run/, which init keeps out of git (R1.3, R1.4)."""
    return root / ".orch" / "run" / "continue"


def _old_ids_file(root: Path, tid: str) -> Path:
    """Where older releases kept the ids (.orch/runs/, which git saw): read once, then removed."""
    return root / ".orch" / "runs" / f"{tid}.continue.json"


def _ids_file(root: Path, tid: str) -> Path:
    return _dir(root) / f"{tid}.continue.json"


@contextlib.contextmanager
def _lock(root: Path, tid: str):
    """One Continue at a time per ticket. An OS file lock (procs.file_lock): it ends with its process, so a
    Continue that was cut off never refuses the next one for 5 minutes (ORCH-3725)."""
    with procs.file_lock(_dir(root) / f"{tid}.continue.lock", wait=LOCK_WAIT) as got:
        if not got:
            raise Refused("Already continuing this helper. Wait a moment.")
        yield


def _seen(root: Path, tid: str) -> dict:
    for p in (_ids_file(root, tid), _old_ids_file(root, tid)):
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
            return v if isinstance(v, dict) else {}
        except (OSError, ValueError):
            continue
    return {}


def _write(root: Path, tid: str, seen: dict) -> None:
    p = _ids_file(root, tid)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(seen), encoding="utf-8")
    os.replace(tmp, p)
    old = _old_ids_file(root, tid)
    with contextlib.suppress(OSError):
        old.unlink()
    with contextlib.suppress(OSError):
        old.parent.rmdir()  # only when empty: the old folder held nothing else of orch's


def _remember(root: Path, tid: str, cid: str, answer: dict) -> None:
    seen = _seen(root, tid)
    seen[cid] = answer
    _write(root, tid, dict(list(seen.items())[-IDS_KEPT:]))


def _forget(root: Path, tid: str, cid: str) -> None:
    seen = _seen(root, tid)
    if seen.pop(cid, None) is not None:
        _write(root, tid, seen)


def run(root: Path, tid: str, by: str, text: str, cid: str, background: bool = False) -> dict:
    from orch import runs, tickets

    if not by.startswith("human:") or tickets.agent_tool() or os.environ.get("ORCH_RUN"):
        raise Refused("Only a person can continue a stopped helper. A helper sends with orch run send.")
    if not CLIENT_ID.fullmatch(cid or ""):
        raise Refused("Give the message an id: --id with 8 to 64 letters, digits, _ or -.")
    text = (text or "").strip()
    if not text:
        raise Refused("Write what the helper should do next.")
    t = tickets.load(root, tid)
    with _lock(root, tid):
        was = _seen(root, tid).get(cid)
        if was:
            return {**was, "again": True}
        rec = runs.read(root, tid)
        if runs.snapshot(root, rec=rec).alive:
            raise Refused("The helper already works on this ticket. Your message goes to it with Send.")
        last = last_session(root, tid, t)
        if last is None:
            raise Refused(
                "The earlier conversation is not on this computer, so it cannot go on. "
                "Start fresh with this message instead."
            )
        item = runs.pending_add(root, tid, by, "message", text)
        # kept at once: a crash or a lost answer from here on never queues the message a second time
        early = {"ticket": tid, "id": item["id"], "state": "queued", "agent": last["agent"]}
        _remember(root, tid, cid, early)
        if background:
            return _hand_over(root, tid, by, cid, item, last["agent"])
        try:
            r = runs.start(root, tid, by, fresh=False, agent=last["agent"])
        except Refused as e:
            if isinstance(e, runs.Busy) and e.extra.get("pending"):
                answer = {"ticket": tid, "id": item["id"], "state": "queued", "agent": last["agent"],
                          "line": str(e)}  # fmt: skip
                _remember(root, tid, cid, answer)
                return answer
            with contextlib.suppress(Exception):
                runs.unsend_input(root, tid, item["id"])
            _forget(root, tid, cid)  # taken back: the same message may be sent again
            raise
        if r.get("pending"):
            answer = {"ticket": tid, "id": item["id"], "state": "queued", "agent": last["agent"],
                      "run": r.get("run")}  # fmt: skip
        else:
            agent = r.get("agent") or last["agent"]
            answer = {"ticket": tid, "id": item["id"], "state": "starting", "agent": agent,
                      "run": r.get("run"), "resumed": bool(r.get("resumed"))}  # fmt: skip
        _remember(root, tid, cid, answer)
        return answer


def _marker(root: Path, tid: str) -> Path:
    return _dir(root) / f"{tid}.starting"


def _mark(root: Path, tid: str, cid: str, pid: int | None = None) -> None:
    """The marker, made new (O_EXCL after removing what was there): a link planted in its place is never
    followed. Under .orch/run/, which _lock already created as a folder of this computer's state. It holds
    the client id of the start and, once spawned, the pid of its process (ORCH-3992)."""
    p = _marker(root, tid)
    with contextlib.suppress(FileNotFoundError):
        p.unlink()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.write(fd, (cid if pid is None else f"{cid} {pid}").encode())
    finally:
        os.close(fd)


def _read_mark(root: Path, tid: str) -> tuple[str, int | None] | None:
    """(client id, pid or None) of the marker, None when there is none."""
    try:
        words = _marker(root, tid).read_text(encoding="utf-8", errors="replace").split()
    except OSError:
        return None
    if not words:
        return ("", None)
    return (words[0], int(words[1]) if len(words) > 1 and words[1].isdigit() else None)


def _unmark(root: Path, tid: str, cid: str) -> None:
    """Remove the marker only when it is this start's own: a later Send's start keeps it (ORCH-3992)."""
    m = _read_mark(root, tid)
    if m is not None and m[0] == cid:
        with contextlib.suppress(OSError):
            _marker(root, tid).unlink()


def _under_way(root: Path, tid: str) -> bool:
    """A start handed to the background for this ticket: while its process lives (at most STARTING_MAX), or,
    before its pid is known, younger than STARTING_FOR. A killed start frees the next Send at once."""
    try:
        age = time.time() - _marker(root, tid).lstat().st_mtime
    except OSError:
        return False
    m = _read_mark(root, tid)
    pid = m[1] if m else None
    if pid is None:
        return age < STARTING_FOR
    from orch import services

    return age < STARTING_MAX and services.pid_alive(pid)


def _hand_over(root: Path, tid: str, by: str, cid: str, item: dict, agent: str) -> dict:
    """(with the lock held) The message is queued: the start goes to a detached process, unless one is under
    way already (then the helper it starts reads this message too)."""
    answer = {"ticket": tid, "id": item["id"], "state": "starting", "agent": agent, "background": True}
    if not _under_way(root, tid):
        try:
            _mark(root, tid, cid)  # before the start: it removes the marker at its end
            _mark(root, tid, cid, _spawn_start(root, tid, by, cid, agent))
        except OSError as e:  # nothing started: the words go back to the box
            from orch import runs

            with contextlib.suppress(OSError):
                _marker(root, tid).unlink()
            with contextlib.suppress(Exception):
                runs.unsend_input(root, tid, item["id"])
            _forget(root, tid, cid)
            raise Refused(
                f"The helper could not be started on this computer ({e.strerror or e}). Try again."
            ) from None
    _remember(root, tid, cid, answer)
    return answer


def _spawn_start(root: Path, tid: str, by: str, cid: str, agent: str) -> int:
    """`python -I -P -m orch.runcontinue` (no code from the workspace folder), its own session, no input or
    output of ours; the environment is the caller's, so the helper gets what a start here would give it."""
    extra = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    return subprocess.Popen(
        [sys.executable, "-I", "-P", "-m", "orch.runcontinue", str(root), tid, cid, agent, by],
        cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True, **extra,
    ).pid  # fmt: skip


def start_later(root: Path, tid: str, cid: str, agent: str, by: str) -> dict:
    """The detached start of a `--background` continue. Its outcome replaces the answer kept for the client id
    (a retry with that id reads it). The message stays queued whatever happens: a helper that runs takes
    it."""
    from orch import runs, tickets

    answer = dict(_seen(root, tid).get(cid) or {"ticket": tid, "agent": agent})
    try:
        r = runs.start(root, tid, by, fresh=False, agent=agent)
        answer.update(state="queued" if r.get("pending") else "starting", run=r.get("run"))
        answer["resumed"] = bool(r.get("resumed"))
    except Exception as e:  # noqa: BLE001 - nobody waits for this process: a person must read what went wrong
        rec = runs.read(root, tid)
        if isinstance(e, runs.Busy) and e.extra.get("pending"):
            answer.update(state="queued", line=str(e))
        elif runs.snapshot(root, rec=rec).alive:  # another start won meanwhile: that helper reads the message
            answer.update(state="starting")
        else:
            line = str(e) if isinstance(e, Refused) else "orch could not start it here."
            why = f"The helper did not start: {line} Your message waits on the ticket."
            answer.update(state="failed", line=line)
            with contextlib.suppress(Exception):
                tickets.log(root, tid, why, "orch")
            with contextlib.suppress(Exception):
                tickets.wait_for_start(root, tid, why, "orch")
    finally:
        _unmark(root, tid, cid)  # only its own (ORCH-3992)
    with contextlib.suppress(Refused), _lock(root, tid):
        _remember(root, tid, cid, answer)
    return answer


def text_of(res: dict) -> str:
    if res.get("state") == "failed":
        why = res.get("line") or "unknown reason"
        return f"The helper did not start: {why} Your message waits on the ticket."
    if res.get("state") == "queued":
        return "Your message waits; the helper starts with it when a helper place is free."
    if res.get("again"):
        return "Already sent: the helper goes on with it."
    if res.get("resumed") is False:  # ORCH-4721: it was finished or idle for a day
        return "The helper starts fresh from the ticket with your message."
    return "The helper goes on with the earlier conversation and your message."


if __name__ == "__main__":  # the detached start of `orch run continue --background` (_spawn_start)
    _root, _tid, _cid, _agent, _by = Path(sys.argv[1]), *sys.argv[2:6]
    if CLIENT_ID.fullmatch(_cid) and TICKET.fullmatch(_tid) and _by.startswith("human:"):
        start_later(_root, _tid, _cid, _agent, _by)
