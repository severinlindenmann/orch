"""The live view of the real browser's screen, watch only for now (ORCH-4536 c3; design.md on the ticket).

x11vnc shows the screen. It never listens: one runs per viewer and speaks on its stdin and stdout, a socket pair this
process holds (with -unixsock and -rfbport 0 it still opened a port on every IPv6 address). The one way in is a socket
in the browser's private folder, for this user only: the caller says {"mode": "watch"} on one line, hears {"ok": true}
or {"ok": false, "why"}, and then speaks VNC (RFB 3.8). The dashboard is the caller; it has the sign-in.

A watcher sends no input, stopped twice: x11vnc runs with -viewonly, and WatchFilter reads what the viewer says and
passes on only whole messages that ask for pictures. Control comes with the lock that makes helpers wait (c5).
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
from collections.abc import Callable
from pathlib import Path

from . import paths
from .realbrowser import child_env

MAX_VIEWS = 4
STALL_SECONDS = 20  # a viewer that does not read for this long is ended
ASK_SECONDS = 5
CHUNK = 65536
CLIP_MAX = 1 << 20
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
    """The viewer said something a watcher never says."""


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
            return got if got is None or kind in (0, 3) else b""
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


def find_program() -> str | None:
    return shutil.which("x11vnc")


def command(program: str, display: str, xauth: Path) -> list[str]:
    return [
        program,
        "-norc",  # never the person's own settings file
        "-inetd",  # stdin and stdout, no port and no socket of its own
        "-viewonly",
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
        "-quiet",
    ]


def _uid(sock) -> int:
    """The user at the other end, as the system says it (Linux)."""
    raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", raw)[1]


class Views:
    """The socket and the views that are open. where() gives (display, access file) or raises NoView."""

    def __init__(
        self,
        folder: Path,
        where: Callable[[], tuple[str, Path]],
        program: Callable[[], str | None] = find_program,
    ):
        self.where, self.program = where, program
        self.address = paths.socket_path(folder)
        self.server: asyncio.Server | None = None
        self.tasks: set[asyncio.Task] = set()

    @property
    def open(self) -> int:
        return len(self.tasks)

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

    async def _asked(self, reader, writer) -> tuple[str, str, Path]:
        """(program, display, access file) for a caller that may watch, else NoView."""
        if _uid(writer.get_extra_info("socket")) != os.getuid():
            raise NoView("Not for this user.")
        try:
            async with asyncio.timeout(ASK_SECONDS):
                asked = json.loads(await reader.readuntil(b"\n"))
        except (TimeoutError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            asked = None
        if asked == {"mode": "control"}:
            raise NoView("The live view only shows the browser for now.")
        if asked != {"mode": "watch"}:
            raise NoView("That request could not be read.")
        display, xauth = self.where()
        program = self.program()
        if not program:
            raise NoView(NO_PROGRAM)
        if self.open >= MAX_VIEWS:
            raise NoView(f"{MAX_VIEWS} people are watching already. Close another view first.")
        return program, display, xauth

    async def _viewer(self, reader, writer) -> None:
        def say(doc: dict) -> None:
            writer.write(json.dumps(doc).encode() + b"\n")

        me = asyncio.current_task()
        try:
            program, display, xauth = await self._asked(reader, writer)
            self.tasks.add(me)  # nothing waits between the count above and here
            say({"ok": True})
            await self._show(command(program, display, xauth), reader, writer)
        except NoView as e:
            say({"ok": False, "why": str(e)})
        except asyncio.CancelledError:
            pass  # the browser closed; the task ends here
        except (OSError, Ended):
            pass
        finally:
            self.tasks.discard(me)
            with contextlib.suppress(OSError):
                writer.close()

    async def _show(self, argv: list[str], reader, writer) -> None:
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
        try:
            pictures, wishes = await asyncio.open_connection(sock=mine)
            only = WatchFilter()

            async def pass_on(source, to, change=lambda b: b) -> None:
                while data := await source.read(CHUNK):
                    to.write(change(data))
                    async with asyncio.timeout(STALL_SECONDS):
                        await to.drain()

            ways = {
                asyncio.create_task(pass_on(pictures, writer)),
                asyncio.create_task(pass_on(reader, wishes, only.feed)),
            }
            try:
                await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for w in ways:
                    w.cancel()
                await asyncio.gather(*ways, return_exceptions=True)
        finally:
            mine.close()
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()  # it only shows pictures: nothing to save
            await proc.wait()


def connect(root: Path) -> socket.socket:
    """For the dashboard: a connection that shows the workspace's browser. VNC (RFB) starts with its first byte. It
    never starts the browser. shared.Refused says why there is no view."""
    from . import shared

    if not sys.platform.startswith("linux"):
        raise shared.Refused("The live view of the whole browser works on Linux.")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(ASK_SECONDS * 2)
    try:
        s.connect(str(paths.socket_path(shared.home(root))))
        s.sendall(b'{"mode": "watch"}\n')
        line = b""
        while not line.endswith(b"\n") and len(line) < 1024:
            b = s.recv(1)  # one at a time: the bytes after this line are the picture's
            if not b:
                break
            line += b
        said = json.loads(line)
        if said.get("ok") is not True:
            raise shared.Refused(str(said.get("why") or "There is no view now. Try again."))
    except (OSError, ValueError, AttributeError):
        s.close()
        raise shared.Refused("No browser is open.") from None
    except shared.Refused:
        s.close()
        raise
    return s
