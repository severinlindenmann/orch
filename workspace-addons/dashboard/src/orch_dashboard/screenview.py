"""The workspace's one browser, live in the dashboard: watch or control (ORCH-4536 c4; contracts/addons/browse).

The browser add-on shows the screen on a private socket (orch_browse.screen); this carries it over the dashboard's own
address and sign-in. POST pass gives a one-time pass for one mode; GET stream spends it and sends the picture down; POST
input sends the viewer's bytes up, in order; POST act gives back or stops. The server keeps the mode with the pass and the
stream, never the page. Every step is bound to the sign-in that asked for the pass. A view ends within seconds of that
sign-in's sign-out, also while control is still on its way (ORCH-6113), and every few seconds the whole right to it is
read afresh. Owner only: this browser shows the owner's signed-in sites.

On a Mac (ORCH-7003, control ORCH-7004) the pictures are whole JPEGs (orch_browse.screencast), one part each (kind 2;
an empty one: no page to show), and what the view in control needs beside them is JSON (kind 3: the person's pages, an
open drop-down list). A watcher there can say nothing at all.

The stream is a row of parts: one byte kind (0 picture bytes, 1 JSON, 2 one picture, 3 JSON about the pages), four bytes
length, the part. JSON: hello {stream, mode}, control {state, epoch, mine, since?, asking?}, beat, end {why}. What a
person types is never logged or kept.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import secrets
import select
import struct
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import browseview

PASS_SECONDS = 30
MAX_PASSES = 50
LOOK_SECONDS = 1.0  # signed out? who has the browser?
SIGNIN_SECONDS = 5.0  # still the owner, and still let in by the relay?
BEAT_SECONDS = 15.0
RENEW_SECONDS = 10.0
INPUT_MAX = 32 * 1024
NO_PASS = "That view is not open any more. Open it again."
ENDED = "The view ended. Open it again."
SIGNED_OUT = "You are signed out."
BAD = "That request could not be read."
WATCH_ONLY = "This view only watches. Take control first."
PICTURE_MAX = 8 * 1024 * 1024
TEXT = 0x80000000  # screencast.py: the top bit of a length says "JSON, not a picture"


def filmed() -> bool:
    """A Mac: the browser sends the pictures itself (no screen program, no VNC)."""
    return sys.platform == "darwin"


class Stream:
    def __init__(self, given: dict):
        self.id = secrets.token_urlsafe(24)
        self.tag, self.mode, self.ticket = given["tag"], given["mode"], given["ticket"]
        self.pictures = bytearray()  # a Mac: the part of a picture that has come so far
        self.sock = None
        self.n = 0
        self.busy = threading.Lock()
        self.ended = threading.Event()
        self.renewed = 0.0


_lock = threading.Lock()
_passes: dict[str, dict] = {}
_streams: dict[str, Stream] = {}


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _screen():
    return browseview._part("screen")


def state(root: Path) -> dict | None:
    """{"tickets", "control"} while the workspace's browser runs and can be shown, else None. Reads one file."""
    shared = browseview._part("shared") if sys.platform in ("linux", "darwin") else None
    if shared is None or not browseview._on(root):
        return None
    try:
        st = json.loads((shared.home(root) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, shared.Refused):
        return None
    if not isinstance(st, dict) or st.get("browser") != "open" or not st.get("view"):
        return None
    if not browseview._alive(st.get("pid")):
        return None
    tickets = [t for t in st.get("tickets") or [] if isinstance(t, str) and browseview._TID.match(t)]
    # the helpers that wait for a person here (orch browse ask-person)
    asking = {
        t: a["why"]
        for t, a in shared.asks(shared.home(root)).items()
        if browseview._TID.match(t) and a["why"]
    }
    signins, first = browseview._part("signins"), False
    if signins is not None:
        with contextlib.suppress(Exception):  # cannot tell: nothing is said
            first = not signins.from_file(shared.home(root))
    return {
        "tickets": tickets,
        "control": str(st.get("control") or "helper"),
        **({"pictures": True} if filmed() else {}),
        **({"first": True} if first else {}),  # nothing is signed in yet: the page says what to expect
        **({"asking": asking} if asking else {}),
    }


def new_pass(root: Path, body: dict, tag: str, who: str) -> tuple[int, str]:
    """POST /api/browse/screen/pass {mode, ticket, move}. The caller checked who asks."""
    mode, ticket, move = body.get("mode"), body.get("ticket"), body.get("move")
    if (
        mode not in ("watch", "control")
        or not isinstance(ticket, str)
        or not isinstance(move, bool)
        or not tag
    ):
        return 400, BAD
    if ticket and (not browseview._TID.match(ticket) or browseview._ticket_status(root, ticket) == "missing"):
        return 404, "That ticket is not in this workspace."
    value, now = secrets.token_urlsafe(32), time.monotonic()
    with _lock:
        for h in [h for h, p in _passes.items() if p["until"] < now]:
            del _passes[h]
        if len(_passes) >= MAX_PASSES:
            return 503, "Too many views are opening. Try again in a minute."
        _passes[_hash(value)] = {
            "tag": tag,
            "mode": mode,
            "ticket": ticket,
            "move": move,
            "who": who[:200],
            "until": now + PASS_SECONDS,
        }
    return 200, json.dumps({"pass": value})


def spend(value: str, tag: str) -> dict | None:
    """What the pass is for, once. Another sign-in's try spends it too."""
    with _lock:
        given = _passes.pop(_hash(value or ""), None)
    if not given or given["until"] < time.monotonic() or not tag or given["tag"] != tag:
        return None
    return given


def _part(kind: int, data: bytes) -> bytes:
    return struct.pack(">BI", kind, len(data)) + data


def _say(kind: str, **more) -> bytes:
    return _part(1, json.dumps({"type": kind, **more}).encode())


def stream(
    root: Path,
    given: dict,
    write: Callable[[bytes], None],
    gone: Callable[[], bool],
    signed_out: Callable[[], bool],
    may: Callable[[], bool],
) -> None:
    """One view until it ends. gone(): the page left. signed_out(): its sign-in ended (cheap). may(): this person may
    still see it, read afresh."""
    screen, shared = _screen(), browseview._part("shared")
    if screen is None or shared is None:
        write(_say("end", why=browseview.NOT_ON))
        return
    s = Stream(given)
    control = None
    if s.mode == "control":
        control = {"page": s.id, **{k: given[k] for k in ("ticket", "who", "move")}}
    try:
        only = {"ticket": s.ticket} if filmed() else {}
        s.sock = screen.connect(root, control, lambda: gone() or signed_out(), **only)
    except shared.Refused as e:
        write(_say("end", why=SIGNED_OUT if signed_out() else str(e)))
        return
    with _lock:
        _streams[s.id] = s
    try:
        write(_say("hello", stream=s.id, mode=s.mode))
        why = _carry(root, s, screen, shared, write, gone, signed_out, may)
        with contextlib.suppress(OSError):
            write(_say("end", why=why))
    finally:
        s.ended.set()
        with _lock:
            _streams.pop(s.id, None)
        s.sock.close()


def _carry(root, s: Stream, screen, shared, write, gone, signed_out, may) -> str:
    said, look, signin, beat = None, 0.0, time.monotonic(), time.monotonic()
    while not s.ended.is_set():
        now = time.monotonic()
        if now - signin >= SIGNIN_SECONDS:
            if not may():
                return SIGNED_OUT
            signin = now
        if now - look >= LOOK_SECONDS:
            look = now
            if gone():
                return ""
            if signed_out():
                return SIGNED_OUT
            try:
                st = screen.ask(root, "state", s.id)
            except shared.Refused as e:
                return str(e)
            why = _asks(root, s.ticket) if st.get("state") == "helper" else ""
            if why:
                st["asking"] = why
            if st != said:
                said = st
                write(_say("control", **st))
        if now - beat >= BEAT_SECONDS:
            beat = now
            write(_say("beat"))
        if select.select([s.sock], [], [], LOOK_SECONDS)[0]:
            data = s.sock.recv(65536)
            if not data:
                return ""
            if not filmed():
                write(_part(0, data))
                continue
            s.pictures += data
            while len(s.pictures) >= 4:
                n = struct.unpack_from(">I", s.pictures)[0]
                kind, n = (3, n - TEXT) if n & TEXT else (2, n)
                if n > PICTURE_MAX:
                    return ENDED
                if len(s.pictures) < 4 + n:
                    break
                write(_part(kind, bytes(s.pictures[4 : 4 + n])))
                del s.pictures[: 4 + n]
    return ENDED


def _asks(root: Path, ticket: str) -> str:
    """Why a helper waits for a person (orch browse ask-person): this ticket's, or on the Browser page any one's."""
    shared = browseview._part("shared")
    try:
        asks = shared.asks(shared.home(root))
    except (OSError, shared.Refused):
        return ""
    found = asks.get(ticket) if ticket else next(iter(asks.values()), None)
    return found["why"] if found else ""


def _mine(body: dict, tag: str) -> Stream | None:
    with _lock:
        s = _streams.get(body["stream"]) if isinstance(body.get("stream"), str) else None
    return s if s and tag and s.tag == tag and not s.ended.is_set() else None


def send(root: Path, body: dict, tag: str) -> tuple[int, str]:
    """POST /api/browse/screen/input {stream, n, data}: the viewer's next bytes (base64, may be empty: still here). A gap
    or two at the same time end the view, so nothing arrives in another order. What a watcher may say is decided by
    the browser's own process. On a Mac a watcher's view takes nothing at all."""
    s = _mine(body, tag)
    if s is None:
        return 409, ENDED
    if filmed() and s.mode != "control":
        return 403, WATCH_ONLY
    n, data = body.get("n"), body.get("data")
    if not isinstance(data, str) or not isinstance(n, int) or isinstance(n, bool):
        return 400, BAD
    if not s.busy.acquire(blocking=False):
        s.ended.set()
        return 409, ENDED
    try:
        if n != s.n:
            s.ended.set()
            return 409, ENDED
        s.n += 1
        try:
            s.sock.sendall(base64.b64decode(data, validate=True))
        except (OSError, ValueError, binascii.Error):
            s.ended.set()
            return 409, ENDED
        if s.mode == "control" and time.monotonic() - s.renewed >= RENEW_SECONDS:
            s.renewed = time.monotonic()
            _ask(root, "renew", s.id)
    finally:
        s.busy.release()
    return 204, ""


def _ask(root: Path, do: str, page: str, epoch: int | None = None) -> tuple[int, str]:
    screen, shared = _screen(), browseview._part("shared")
    if screen is None or shared is None:
        return 404, browseview.NOT_ON
    try:
        if epoch is None:
            epoch = screen.ask(root, "state", page)["epoch"]
        return 200, json.dumps(screen.ask(root, do, page, epoch))
    except shared.Refused as e:
        return 409, str(e)[:300]


def act(root: Path, body: dict, tag: str) -> tuple[int, str]:
    """POST /api/browse/screen/act {stream, action: give | stop, epoch}: the page that controls, or, while nobody
    does, any open view of the owner."""
    s = _mine(body, tag)
    if s is None:
        return 409, ENDED
    if body.get("action") not in ("give", "stop") or not browseview._int(body.get("epoch"), 0, 1 << 40):
        return 400, BAD
    return _ask(root, body["action"], s.id, body["epoch"])
