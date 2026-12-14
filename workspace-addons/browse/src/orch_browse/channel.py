"""The helper's only way to the broker (wall note section 3).

A Unix socket in the ticket's 0700 run folder (Windows: a named pipe), plus a random key per run that both
sides prove with an HMAC challenge (multiprocessing.connection authkey). Messages are JSON bytes, never
pickle. The command set is fixed by the broker; there is no eval and no pass-through to the browser.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Connection, Listener
from pathlib import Path

MSG_MAX = 1 << 20
# One command's words: far above what a helper types (a sentence for `type` or `ask-person`), and refused in plain
# words above that, never cut (ORCH-3854: a cap of 20 cut the 21st word on and still said "Typed into").
MAX_ARGS = 200
MAX_ARGS_CHARS = 20_000
TOO_LONG = (
    f"That is too long for one browser command (at most {MAX_ARGS} words and {MAX_ARGS_CHARS:,} characters). "
    "Nothing was done. Send a shorter text."
)


def too_long(args: list) -> bool:
    return len(args) > MAX_ARGS or sum(len(str(a)) for a in args) > MAX_ARGS_CHARS


class Refusal(Exception):
    """A plain-words refusal the helper sees (exit 2)."""


def _addr_file(run: Path) -> Path:
    return run / "channel.json"


def _address(run: Path) -> tuple[str, str]:
    if sys.platform == "win32":
        return r"\\.\pipe\orch-browse-" + secrets.token_hex(12), "AF_PIPE"
    from . import paths

    return str(paths.socket_path(run)), "AF_UNIX"


def listen(run: Path):
    """Open the channel; returns (listener, wake) where wake() unblocks a waiting accept."""
    address, family = _address(run)
    if family == "AF_UNIX":
        try:
            os.unlink(address)
        except FileNotFoundError:
            pass
    key = secrets.token_bytes(32)
    old = os.umask(0o077)
    try:
        listener = Listener(address, family=family, authkey=key, backlog=8)
    finally:
        os.umask(old)
    if family == "AF_UNIX":
        os.chmod(address, 0o600)
    f = _addr_file(run)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"address": address, "family": family, "key": key.hex()}, fh)

    def wake() -> None:
        try:
            with Client(address, family=family, authkey=key) as c:
                c.send_bytes(b'{"cmd": "wake"}')
        except (OSError, EOFError, AuthenticationError):
            pass

    return listener, wake


def accept(listener: Listener):
    """(conn, cmd, args), or None for a refused or odd caller."""
    try:
        conn = listener.accept()
    except (OSError, EOFError, AuthenticationError):
        return None
    try:
        if not conn.poll(30):
            conn.close()
            return None
        req = json.loads(conn.recv_bytes(MSG_MAX))
        cmd, args = str(req.get("cmd", "")), [str(a) for a in req.get("args", [])]
    except (OSError, EOFError, ValueError, AttributeError, TypeError):
        conn.close()
        return None
    if too_long(args):
        answer(conn, False, TOO_LONG)
        return None
    if cmd == "wake":
        conn.close()
        return None
    return conn, cmd, args


def answer(conn: Connection, ok: bool, out: str) -> None:
    try:
        conn.send_bytes(json.dumps({"ok": ok, "out": out}).encode())
    except OSError:
        pass
    finally:
        conn.close()


def close(listener: Listener, run: Path) -> None:
    try:
        listener.close()
    except OSError:
        pass
    for p in (_addr_file(run),):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def call(run: Path, cmd: str, args: list[str], timeout: float = 120, slow=None) -> dict | None:
    """Send one command; None when no broker answers. slow: (seconds, fn): fn() runs once when no answer came
    after that many seconds (the wait goes on)."""
    if too_long(args):
        return {"ok": False, "out": TOO_LONG}
    try:
        info = json.loads(_addr_file(run).read_text(encoding="utf-8"))
        with Client(info["address"], family=info["family"], authkey=bytes.fromhex(info["key"])) as c:
            c.send_bytes(json.dumps({"cmd": cmd, "args": args}).encode())
            if slow and timeout > slow[0] and not c.poll(slow[0]):
                slow[1]()
                timeout -= slow[0]
            if not c.poll(timeout):
                return {"ok": False, "out": "The browser did not answer in time."}
            return json.loads(c.recv_bytes(MSG_MAX))
    except (OSError, EOFError, ValueError, KeyError, AuthenticationError):
        return None


def watch(run: Path, stop_after: float | None = None, person: bool = False):
    """Watch the ticket's browser: yields the broker's messages (dicts: hello, control, tabs, frame, clear, event,
    beat, end) until it ends or the caller stops iterating. Yields nothing when no broker answers. person: the
    dashboard's stream of a person's page: the broker mints a page id for it (in its hello, for this watch only); a
    take over names it, and the broker pauses a take-over when this watch ends."""
    try:
        info = json.loads(_addr_file(run).read_text(encoding="utf-8"))
        c = Client(info["address"], family=info["family"], authkey=bytes.fromhex(info["key"]))
    except (OSError, EOFError, ValueError, KeyError, AuthenticationError):
        return
    try:
        c.send_bytes(json.dumps({"cmd": "watch", "args": ["person"] if person else []}).encode())
        while True:
            if not c.poll(stop_after if stop_after is not None else 60):
                return
            try:
                msg = json.loads(c.recv_bytes(MSG_MAX * 4))
            except (OSError, EOFError, ValueError):
                return
            yield msg
            if msg.get("type") == "end":
                return
    finally:
        with contextlib.suppress(OSError):
            c.close()


def stop(run: Path, generation: str) -> dict | None:
    """The person's Stop: ends this browser generation only (a newer browser of the ticket stays)."""
    return call(run, "stop", [generation], timeout=30)


def person(run: Path, cmd: str, args: list[str]) -> dict | None:
    """The dashboard's take-over commands (take, give, input, who; ORCH-1495): {"ok", "out"} where out is the
    broker's JSON answer, or a plain-words refusal. None when no broker answers."""
    return call(run, cmd, args, timeout=125 if cmd == "give" else 35)
