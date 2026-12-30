"""What a helper in the sandbox asks the orch outside to do for it (ORCH-4382, ORCH-4110): the ticket's own
copy of a project (`orch copy make`, `orch copy update`), whose list lies out of its reach; which answers orch
recorded (startnote); and on Linux the saving of its own ticket's file (ORCH-6769).

    inside    ask("copy-place", project="shop")   -> the answer, or Refused with orch's own sentence
              with held(root, tid, wait): save(tid, text)
    outside   answer(box, kind, asked)            called by the proxy (sandbox_proxy), a thread of the wrapper
              hold(box, connection, asked)        the same, for as long as the helper holds the ticket's lock

Linux mounts folders, and a ticket file is replaced at every write: the folder of the tickets is read only
there, and orch outside takes the ticket's lock and replaces the file for the helper. It does so for the run's
own ticket only and writes exactly what was sent, as the helper could itself: nothing is noted as orch's own.
The connection is the lock: it ends with the helper's command, however that ends.

Outside only looks and writes down: it never runs git's changing commands or a project's own command for the
helper, since the helper can change the folders those would work in. That part runs inside, with its limits.
The ticket is the box's own or the one a person bound its session to; a helper's word opens no other."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from orch.errors import Refused

ENV = "ORCH_SANDBOX_DOOR"  # "127.0.0.1:<port>" of the proxy, set by it for the programs inside
HOST = "orch.invalid"  # no real address ever has this ending
MAX = 16 * 1024
ANSWER_MAX = 16 * 1024 * 1024  # the recorded answers of a whole workspace
TICKET_MAX = 32 * 1024 * 1024
WAIT = 200  # seconds: the copies lock may be held by another start for LOCK_WAIT
HELD_MAX = 120  # seconds a helper's command may hold its ticket's lock, whatever it sends
NO_DOOR = "orch outside the sandbox did not answer. Try again in a moment."
_held: dict[str, object] = {}  # ticket -> the open connection that holds its lock
_answers: tuple[float, dict] = (0.0, {})  # when asked, the recorded answers
FRESH = 1.0  # seconds they are good for: a command that waits for an answer lives long


def inside() -> bool:
    """Is this a helper's command in the sandbox, for the workspace of its run? (Not orch's own tests, which
    it may run in a throw-away workspace.)"""
    from orch import runtoken

    return runtoken._NOW is not None and bool(os.environ.get(ENV))


def limited() -> bool:
    """Is this a helper's command in the sandbox, also one that lost ENV on the way (`env -i`)?"""
    from orch import runtoken

    return runtoken._NOW is not None


def _address() -> tuple[str, int]:
    """The proxy. A helper's command that passed on only the proxy settings (`env -i`) finds it there too."""
    said = os.environ.get(ENV) or urlsplit(os.environ.get("HTTP_PROXY", "")).netloc
    host, _, port = said.rpartition(":")
    return host, int(port)


def ask(kind: str, **asked) -> dict:
    got = None
    with contextlib.suppress(OSError, ValueError, http.client.HTTPException):
        c = http.client.HTTPConnection(*_address(), timeout=WAIT)
        try:
            c.request("POST", f"http://{HOST}/{kind}", body=json.dumps(asked).encode())
            got = json.loads(c.getresponse().read(ANSWER_MAX))
        finally:
            c.close()
    if not isinstance(got, dict):
        raise Refused(NO_DOOR)
    if "refused" in got:
        raise Refused(str(got["refused"]))
    return got


def recorded(tid: str) -> dict:
    """Inside: startnote.notes_of, as orch outside has it; {} when nobody can tell."""
    global _answers
    if not _answers[0] or time.monotonic() - _answers[0] > FRESH:
        got = {}
        with contextlib.suppress(Refused):
            got = ask("answers").get("sums")
        _answers = (time.monotonic(), got if isinstance(got, dict) else {})
    got = _answers[1].get(tid)
    return got if isinstance(got, dict) else {}


def inputs(tid: str, unread: bool = False) -> dict:
    """Inside: {input id: sum} of the messages orch took in for the run's own ticket; {}: nobody can tell."""
    try:
        got = ask("inputs", ticket=tid, unread=unread).get("sums")
    except Refused:
        return {}
    return got if isinstance(got, dict) else {}


def saves_outside(root: Path) -> bool:
    """Is this a command whose tickets folder is read only, with orch outside to save its ticket? Linux: the
    person's own commands write the folder, and so do orch's tests in a throw-away workspace."""
    if not sys.platform.startswith("linux") or not (os.environ.get(ENV) or limited()):
        return False
    folder = Path(root) / ".orch" / "tickets"
    return folder.is_dir() and not os.access(folder, os.W_OK)


@contextlib.contextmanager
def held(tid: str, wait: float):
    """The ticket's lock, held by orch outside until the block ends."""
    from orch import tickets

    try:
        s = socket.create_connection(_address(), timeout=wait + 30)
    except (OSError, ValueError):
        raise Refused(NO_DOOR) from None
    with s, s.makefile("rwb") as f:
        body = json.dumps({"ticket": tid, "wait": wait}).encode()
        try:
            f.write(
                f"POST http://{HOST}/ticket HTTP/1.1\r\nHost: {HOST}\r\nContent-Length: {len(body)}\r\n"
                "\r\n".encode()
                + body
            )
            f.flush()
            while f.readline(MAX) not in (b"\r\n", b""):  # the status and headers
                pass
        except OSError:
            raise Refused(NO_DOOR) from None
        said = _line(f)
        if "refused" in said:
            raise (tickets.LockBusy if said.get("busy") else Refused)(str(said["refused"]))
        _held[tid] = f
        try:
            yield
        finally:
            _held.pop(tid, None)


def save(tid: str, text: str) -> None:
    """Inside `held(tid)`: orch outside replaces the ticket's file with this text."""
    f = _held.get(tid)
    if f is None:
        raise Refused(NO_DOOR)
    try:
        f.write(json.dumps({"text": text}).encode() + b"\n")
        f.flush()
    except OSError:
        raise Refused(NO_DOOR) from None
    said = _line(f)
    if "refused" in said:
        raise Refused(str(said["refused"]))


def _line(f) -> dict:
    try:
        got = json.loads(f.readline(ANSWER_MAX))
    except (OSError, ValueError):
        raise Refused(NO_DOOR) from None
    if not isinstance(got, dict):
        raise Refused(NO_DOOR)
    return got


def answer(box, kind: str, asked: object) -> dict:
    from orch import sandbox_copies

    root, tid = Path(box.root), box.tid
    project = asked.get("project") if isinstance(asked, dict) else None
    try:
        if kind == "answers":
            from orch import startnote

            return {"sums": startnote.recorded_sums(root)}
        if kind == "inputs":
            from orch import runtoken, startnote

            of = asked.get("ticket") if isinstance(asked, dict) else None
            if of not in runtoken.own_tickets(root, {**box.record, "ticket": tid}):
                return {"sums": {}}
            return {"sums": startnote.input_sums(root, of, asked.get("unread") is True)}
        if kind == "copy-place" and isinstance(project, str):
            return sandbox_copies.place_for_copy(root, tid, project)
        if kind == "copy-made" and isinstance(project, str):
            return {"notes": sandbox_copies.keep_copy(root, tid, project)}
        if kind == "copy-update":
            return sandbox_copies.update_from(root, tid)
    except Refused as e:
        return {"refused": str(e)}
    except Exception as e:  # noqa: BLE001  said inside, never a hanging helper
        return {"refused": f"orch could not do that ({type(e).__name__}). Try again in a moment."}
    return {"refused": "orch does not do that for a helper in the sandbox."}


def hold(box, c: socket.socket, asked: object) -> None:
    """Outside: hold the lock of the run's ticket while the connection `c` lives, and write what it sends."""
    from orch import runtoken, tickets

    def say(**what) -> None:
        c.sendall(json.dumps(what).encode() + b"\n")

    root = Path(box.root)
    tid = asked.get("ticket") if isinstance(asked, dict) else None
    wait = asked.get("wait") if isinstance(asked, dict) else None
    if tid not in runtoken.own_tickets(root, {**box.record, "ticket": box.tid}):
        return say(
            refused=f"{str(tid)[:40]} is not the ticket of this run: a helper in the sandbox changes only "
            f'its own. Write it there (orch log {box.tid} "<text>") or ask the person.'
        )
    # also refuses NaN, which would wait for ever
    wait = float(wait) if isinstance(wait, int | float) and 0 <= wait <= 30 else 5.0
    c.settimeout(HELD_MAX)

    def cut() -> None:  # a slow sender would never run into the timeout of one read
        with contextlib.suppress(OSError):
            c.shutdown(socket.SHUT_RDWR)

    try:
        with tickets.locked(root, tid, wait):
            late = threading.Timer(HELD_MAX, cut)
            late.daemon = True
            late.start()
            try:
                say(held=True)
                with c.makefile("rb") as f:
                    while line := f.readline(TICKET_MAX + 1):
                        say(**_replace(root, tid, line))
            finally:
                late.cancel()
    except tickets.LockBusy as e:
        say(refused=str(e), busy=True)
    except Refused as e:
        say(refused=str(e))


def _replace(root: Path, tid: str, line: bytes) -> dict:
    """The ticket's file, replaced with what the helper sent: its own ticket, as JSON, never a new one."""
    from orch import procs, tickets

    bad = {"refused": "That is no ticket file orch can save."}
    try:
        text = json.loads(line)["text"]
        if len(line) > TICKET_MAX or json.loads(text)["id"] != tid:
            return bad
        data = text.encode("utf-8")
    except (ValueError, TypeError, KeyError, AttributeError):
        return bad
    p = tickets.ticket_path(root, tid)
    if p.is_symlink() or not p.is_file():
        return {"refused": f"Ticket {tid} is gone, so it was not saved."}
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".tmp-{tid}-", suffix=".json")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        procs.replace(tmp, p)
    except OSError as e:
        return {"refused": f"Ticket {tid} can't be saved ({e.strerror})."}
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return {"ok": True}
