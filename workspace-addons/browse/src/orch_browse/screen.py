"""The live view of the real browser's screen, to watch or to control (ORCH-4536; design.md on the ticket).

x11vnc shows the screen. It never listens: one runs per viewer and speaks on its stdin and stdout, a socket pair this
process holds (with -unixsock and -rfbport 0 it still opened a port on every IPv6 address). The one way in is a socket
in the browser's private folder, for this user only: the caller says {"mode": "watch"} or {"mode": "control", "page",
"ticket", "who", "move"} on one line, hears {"ok": true} or {"ok": false, "why"}, and then speaks VNC (RFB 3.8). Or it
asks one question, {"do": "state"|"renew"|"give"|"stop", "page", "epoch"}, and hears one line. The dashboard is the
caller; it has the sign-in.

On a Mac there is no screen of the browser's own: the same socket and the same questions, but the pictures come from
the browser itself (screencast.py), a viewer only watches, and it says so with {"mode": "watch", "ticket"}.

A watcher sends no input, stopped twice: x11vnc runs with -viewonly, and WatchFilter reads what the viewer says and
passes on only whole messages that ask for pictures. The one view in control also passes keys and the mouse, each
only while its page holds the lock that makes helpers wait (hold.py); what it holds down is let go when it ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import socket
import struct
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from . import paths
from .realbrowser import child_env

MAX_VIEWS = 4
STALL_SECONDS = 20  # a viewer that does not read for this long is ended
ASK_SECONDS = 5
TAKE_SECONDS = 40  # the dashboard waits this long for control: helpers finish, a window opens
RELEASE_SECONDS = 0.3
LETTER_SECONDS = (
    0.15  # the browser learns a letter the keyboard does not have (an umlaut) before it is pressed
)
CHUNK = 65536
CLIP_MAX = 1 << 20
NO_BROWSER = "No browser is open."
NO_PROGRAM = "The live view needs the program x11vnc on this computer. A person installs it with the system's packages."

VERSION = b"RFB 003.008\n"
PICTURE_KINDS = frozenset(
    # raw, copy, RRE, hextile, zlib, tight, ZRLE; the mouse pointer's shape; the last-rectangle mark
    {
        0,
        1,
        2,
        5,
        6,
        7,
        16,
        -239,
        -240,
        -224,
        *range(-32, -22),
        *range(-256, -246),
    }  # tight's quality and compression
)
SIZES = {0: 20, 3: 10, 4: 8, 5: 6}  # picture format, "send me a picture", key, mouse


class NoView(Exception):
    """Why there is no view, in plain words."""


class Ended(Exception):
    """The viewer said something a viewer never says."""


class WatchFilter:
    """What a viewer sends, cut into whole messages; only the ones that ask for pictures come out. It holds a half
    message back, so however the bytes are cut, nothing can pass as the inside of another message."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.skip = 0  # bytes of a clipboard text still to come: dropped
        self.step = self._version

    def feed(self, data: bytes) -> bytes:
        self.buf += data
        out = bytearray()
        while (said := self.step()) is not None:
            out += said
        return bytes(out)

    def _take(self, n: int) -> bytes | None:
        if len(self.buf) < n:
            return None
        got = bytes(self.buf[:n])
        del self.buf[:n]
        return got

    def _version(self) -> bytes | None:
        if not VERSION.startswith(self.buf[: len(VERSION)]):
            raise Ended("another VNC version")
        got = self._take(len(VERSION))
        if got is not None:
            self.step = self._security
        return got

    def _security(self) -> bytes | None:
        got = self._take(1)
        if got not in (None, b"\x01"):
            raise Ended("another kind of sign-in")
        if got:
            self.step = self._init
        return got

    def _init(self) -> bytes | None:
        if self._take(1) is None:
            return None
        self.step = self._message
        return b"\x01"  # always shared: a new viewer never ends the others

    def _message(self) -> bytes | None:
        if self.skip:
            gone = min(self.skip, len(self.buf))
            del self.buf[:gone]
            self.skip -= gone
            if self.skip:
                return None
        if not self.buf:
            return None
        kind = self.buf[0]
        if kind in SIZES:
            got = self._take(SIZES[kind])
            return got if got is None or kind in (0, 3) else self._input(got)
        if kind == 2:
            if len(self.buf) < 4:
                return None
            n = struct.unpack(">H", self.buf[2:4])[0]
            if n > 200:
                raise Ended("too many picture kinds")
            got = self._take(4 + 4 * n)
            if got is None:
                return None
            want = [k for k in struct.unpack(f">{n}i", got[4:]) if k in PICTURE_KINDS]
            return struct.pack(f">BxH{len(want)}i", 2, len(want), *want)
        if kind == 6:
            got = self._take(8)
            if got is None:
                return None
            self.skip = struct.unpack(">I", got[4:])[0]
            if self.skip > CLIP_MAX:
                raise Ended("too much text")
            return b""
        raise Ended("an unknown message")

    def _input(self, said: bytes) -> bytes:
        return b""


class ControlFilter(WatchFilter):
    """Also keys and the mouse, never the clipboard. It knows what is held down, and which letters are new."""

    def __init__(self) -> None:
        super().__init__()
        self.keys: set[int] = set()
        self.known: set[int] = set()
        self.new: list[int] = []
        self.mouse = (0, 0, 0)  # buttons, x, y

    def _input(self, said: bytes) -> bytes:
        if said[0] == 4:
            down, key = struct.unpack(">xBxxI", said)
            (self.keys.add if down else self.keys.discard)(key)
            # beyond the plain letters; 0xFF00 to 0xFFFF are Enter, Shift and the like, which every keyboard has
            if down and key > 0x7E and not 0xFF00 <= key <= 0xFFFF and key not in self.known:
                self.known.add(key)
                self.new.append(key)
        else:
            self.mouse = struct.unpack(">xBHH", said)
        return said

    def ahead(self) -> bytes:
        """The new letters of the last feed, let go before they are pressed: x11vnc then puts them on the keyboard.
        It did so only as each was pressed, and the browser, still with the old keyboard, lost it in 8 of 14 tries."""
        new, self.new = self.new, []
        return b"".join(struct.pack(">BBxxI", 4, 0, k) for k in new)

    def releases(self) -> bytes:
        """The messages that let go of everything."""
        out = b"".join(struct.pack(">BBxxI", 4, 0, k) for k in sorted(self.keys))
        buttons, x, y = self.mouse
        self.keys, self.mouse = set(), (0, x, y)
        return out + (struct.pack(">BBHH", 5, 0, x, y) if buttons else b"")


def find_program() -> str | None:
    return shutil.which("x11vnc")


def command(program: str, display: str, xauth: Path, control: bool = False) -> list[str]:
    return [
        program,
        "-norc",  # never the person's own settings file
        "-inetd",  # stdin and stdout, no port and no socket of its own
        *(() if control else ("-viewonly",)),
        "-display",
        display,
        "-auth",
        str(xauth),
        "-nopw",  # nobody but this process reaches it
        "-safer",
        "-nocmds",
        "-noremote",
        "-nosel",  # the clipboard never crosses
        "-noclipboard",
        "-noprimary",
        "-noxdamage",
        # it is ended by a kill and would leave its shared memory behind: 42 pieces a view, and after some 100 views
        # (4096 pieces) no view opened until the computer started again (measured, x11vnc 0.9.17)
        "-noshm",
        "-quiet",
    ]


def _uid(sock) -> int:
    """The user at the other end, as the system says it."""
    if sys.platform == "darwin":  # LOCAL_PEERCRED at SOL_LOCAL gives a struct xucred: version, user, groups
        return struct.unpack_from("=II", sock.getsockopt(0, 1, 76))[1]
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", raw)[1]


def _asked(line: bytes) -> dict | None:
    """What the caller wants, or None: exactly these fields, short words."""
    try:
        doc = json.loads(line)
    except ValueError:
        return None
    if doc == {"mode": "watch"}:
        return doc
    if not isinstance(doc, dict):
        return None
    if doc.get("mode") == "watch" and set(doc) == {"mode", "ticket"}:
        return doc if isinstance(doc["ticket"], str) and len(doc["ticket"]) <= 200 else None
    if doc in ({"do": "signins"}, {"do": "forget-all"}):
        return doc
    if set(doc) == {"do", "site"} and doc["do"] == "forget":
        return doc if isinstance(doc["site"], str) and 0 < len(doc["site"]) <= 253 else None
    fields = (
        {"mode", "page", "ticket", "who", "move"} if doc.get("mode") == "control" else {"do", "page", "epoch"}
    )
    words = [doc.get(k) for k in fields - {"move", "epoch"}]
    if set(doc) != fields or not all(isinstance(w, str) and len(w) <= 200 for w in words):
        return None
    if doc.get("mode") == "control" and not (doc["page"] and isinstance(doc["move"], bool)):
        return None
    return doc


class Views:
    """The socket and the views that are open. where() gives (display, access file) or raises NoView; hold decides who
    controls (hold.Hold; without one there is only watching); stop() ends the browser for a person."""

    def __init__(
        self,
        folder: Path,
        where: Callable[[], tuple[str, Path]],
        program: Callable[[], str | None] = find_program,
        hold=None,
        stop: Callable[[], Awaitable[None]] | None = None,
        signins: Callable[[dict], Awaitable[dict]] | None = None,
        film: Callable[[str, asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]] | None = None,
    ):
        self.where, self.program, self.hold, self.stop_browser = where, program, hold, stop
        self.signins = signins
        self.film = film  # a Mac: watch only, no screen program
        self.address = paths.socket_path(folder)
        self.server: asyncio.Server | None = None
        self.tasks: set[asyncio.Task] = set()
        # the ones that count; the view in control always has a place
        self.watchers: set[asyncio.Task] = set()

    @property
    def open(self) -> int:
        return len(self.watchers)

    async def listen(self) -> None:
        self.address.unlink(
            missing_ok=True
        )  # an earlier run that was killed; this one holds the folder's lock
        old = os.umask(0o177)
        try:
            self.server = await asyncio.start_unix_server(self._viewer, str(self.address), limit=1024)
        finally:
            os.umask(old)

    async def end_all(self) -> None:
        for t in (gone := list(self.tasks)):
            t.cancel()
        await asyncio.gather(*gone, return_exceptions=True)

    async def stop(self) -> None:
        if self.server:
            self.server.close()
        await self.end_all()
        self.address.unlink(missing_ok=True)

    def _ready(self) -> tuple[str, str, Path]:
        """(program, display, access file), else NoView."""
        display, xauth = self.where()
        program = self.program()
        if not program:
            raise NoView(NO_PROGRAM)
        return program, display, xauth

    def _count(self, me: asyncio.Task) -> None:
        """One more watcher, else NoView. Nothing waits between the count and here."""
        if self.open >= MAX_VIEWS:
            raise NoView(f"{MAX_VIEWS} people are watching already. Close another view first.")
        self.tasks.add(me)
        self.watchers.add(me)

    async def _viewer(self, reader, writer) -> None:
        def say(doc: dict) -> None:
            writer.write(json.dumps(doc).encode() + b"\n")

        me = asyncio.current_task()
        page = None
        try:
            if _uid(writer.get_extra_info("socket")) != os.getuid():
                raise NoView("Not for this user.")
            try:
                async with asyncio.timeout(ASK_SECONDS):
                    asked = _asked(await reader.readuntil(b"\n"))
            except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                asked = None
            if asked is None:
                raise NoView("That request could not be read.")
            if self.hold is None and asked.get("mode") != "watch":
                raise NoView("The live view only shows the browser here.")
            if asked.get("do") in ("signins", "forget", "forget-all"):
                if self.signins is None:
                    raise NoView("That request could not be read.")
                return say(await self.signins(asked))
            if self.film and (asked.get("mode") == "control" or asked.get("do") in ("give", "stop")):
                raise NoView("On a Mac the live view only watches. Use the browser window on that computer.")
            if "do" in asked:
                return say(await self.hold.answer(asked, self.stop_browser))
            if self.film:
                self.where()  # why there is no picture, else go on
                self._count(me)
                say({"ok": True})
                return await self.film(asked.get("ticket", ""), reader, writer)
            self._ready()
            if asked["mode"] == "control":
                self.tasks.add(me)
                page = asked["page"]
                await self.hold.take(page, asked["ticket"], asked["who"], asked["move"], reader.at_eof)
                self.hold.view = me
            else:
                self._count(me)
            program, display, xauth = self._ready()  # again: taking control takes a moment
            say({"ok": True})
            await self._show(command(program, display, xauth, bool(page)), reader, writer, page)
        except NoView as e:
            say({"ok": False, "why": str(e)})
        except asyncio.CancelledError:
            pass  # the browser closed, or somebody else controls; the task ends here
        except (OSError, Ended):
            pass
        finally:
            self.tasks.discard(me)
            self.watchers.discard(me)
            if page:
                self.hold.lost(page)
            with contextlib.suppress(OSError):
                writer.close()

    async def _show(self, argv: list[str], reader, writer, page: str | None = None) -> None:
        mine, its = socket.socketpair()
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdin=its, stdout=its, stderr=asyncio.subprocess.DEVNULL, env=child_env()
            )
        except BaseException:
            mine.close()
            raise
        finally:
            its.close()
        wishes = None
        try:
            pictures, wishes = await asyncio.open_connection(sock=mine)
            only = ControlFilter() if page else WatchFilter()

            def said(data: bytes) -> bytes:
                if page and not self.hold.may(page):  # right before it goes to the screen
                    raise Ended("somebody else controls")
                return only.feed(data)

            async def pass_on(source, to) -> None:
                while data := await source.read(CHUNK):
                    to.write(data)
                    async with asyncio.timeout(STALL_SECONDS):
                        await to.drain()

            async def listen() -> None:
                while data := await reader.read(CHUNK):
                    out = said(data)
                    if page and (ahead := only.ahead()):
                        wishes.write(ahead)
                        await asyncio.sleep(LETTER_SECONDS)
                        said(b"")  # still in control?
                    wishes.write(out)
                    async with asyncio.timeout(STALL_SECONDS):
                        await wishes.drain()

            ways = {
                asyncio.create_task(pass_on(pictures, writer)),
                asyncio.create_task(listen()),
            }
            try:
                await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for w in ways:
                    w.cancel()
                await asyncio.gather(*ways, return_exceptions=True)
                if page and (last := only.releases()):
                    wishes.write(last)
                    await asyncio.sleep(RELEASE_SECONDS)  # x11vnc reads and passes them on before it ends
        finally:
            # through its transport: closing the socket under it later took away the next caller's (same file number)
            wishes.transport.abort() if wishes else mine.close()
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()  # it only shows pictures: nothing to save
            ended = asyncio.ensure_future(proc.wait())
            while (
                not ended.done()
            ):  # a cancel that comes now (the browser stops too) must not leave it uncollected
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait({ended})


def _call(
    root: Path, asked: dict, seconds: float, gone: Callable[[], bool], most: int = 4096
) -> tuple[dict, socket.socket]:
    """Say one line, hear one line. shared.Refused says why not."""
    from . import realbrowser, shared

    if not realbrowser.supported():
        raise shared.Refused("The shared browser works on Linux and macOS.")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(str(paths.socket_path(shared.home(root))))
        s.sendall(json.dumps(asked).encode() + b"\n")
        line, deadline = b"", time.monotonic() + seconds
        while not line.endswith(b"\n") and len(line) < most:
            try:
                b = s.recv(1)  # one at a time: the bytes after this line are the picture's
            except TimeoutError:
                if gone() or time.monotonic() > deadline:
                    raise
                continue
            if not b:
                break
            line += b
        said = json.loads(line)
        if said.get("ok") is not True:
            raise shared.Refused(str(said.get("why") or "There is no view now. Try again."))
    except (OSError, ValueError, AttributeError):
        s.close()
        raise shared.Refused(NO_BROWSER) from None
    except shared.Refused:
        s.close()
        raise
    s.settimeout(ASK_SECONDS * 2)
    return said, s


def connect(
    root: Path,
    control: dict | None = None,
    gone: Callable[[], bool] = lambda: False,
    ticket: str | None = None,
) -> socket.socket:
    """For the dashboard: a connection that shows the workspace's browser. VNC (RFB) starts with its first byte. It
    never starts the browser. control {"page", "ticket", "who", "move"}: the view types too, and helpers wait.
    ticket: a Mac's view (watch only), of that ticket's tab or ("") of the one used last; screencast.py's pictures."""
    asked = {"mode": "control", **control} if control else {"mode": "watch"}
    if ticket is not None and not control:
        asked["ticket"] = ticket
    return _call(root, asked, TAKE_SECONDS if control else ASK_SECONDS * 2, gone)[1]


def ask(root: Path, do: str, page: str = "", epoch: int = 0) -> dict:
    """For the dashboard: {"state", "epoch", "mine", "since"?} after state, renew, give or stop."""
    said, s = _call(root, {"do": do, "page": page, "epoch": epoch}, TAKE_SECONDS, lambda: False)
    s.close()
    return {k: v for k, v in said.items() if k != "ok"}


def ask_signins(root: Path, do: str, site: str = "") -> dict:
    """{"sites": [...]} of the running process after signins, forget (one site) or forget-all."""
    asked = {"do": do, **({"site": site} if do == "forget" else {})}
    said, s = _call(root, asked, TAKE_SECONDS, lambda: False, most=256 * 1024)
    s.close()
    return {k: v for k, v in said.items() if k != "ok"}
