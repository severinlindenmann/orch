"""Send to a stopped helper (ORCH-3272): `orch run continue <ticket> "<text>" --id <client id>`.

One step for the message box of a stopped helper's chat: the message is queued for the helper and the helper
starts on its saved conversation, in one go, so the page never has a message queued without a start or a start
without the message.
- Only a person; refused while a helper works on the ticket (then Send is a plain `orch run send`).
- The continuation is the ticket's newest saved conversation on this computer (tool, session id). If there
  is none, orch refuses with the reason; it never starts fresh by itself (the page offers Start fresh as
  its own click).
- The client id makes a retry safe: the same id never queues twice; a second tab gets "Already continuing".
- A start that orch puts in line keeps the message queued (it goes in when the helper starts); any other
  refusal takes the message back, so its words stay in the box.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from pathlib import Path

from orch.errors import Refused

CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
IDS_KEPT = 50
LOCK_WAIT = 10.0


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
    p = _dir(root) / f"{tid}.continue.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + LOCK_WAIT
    while True:
        with contextlib.suppress(OSError):
            if time.time() - p.stat().st_mtime > 300:  # left by a crash
                p.unlink()
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            if time.monotonic() > end:
                raise Refused("Already continuing this helper. Wait a moment.") from None
            time.sleep(0.1)
    os.close(fd)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            p.unlink()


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


def run(root: Path, tid: str, by: str, text: str, cid: str) -> dict:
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
        if rec and runs.state(rec) == "alive":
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


def text_of(res: dict) -> str:
    if res.get("state") == "queued":
        return "Your message waits; the helper starts with it when a helper place is free."
    if res.get("again"):
        return "Already sent: the helper goes on with it."
    return "The helper goes on with the earlier conversation and your message."
