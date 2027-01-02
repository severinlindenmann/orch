"""The live view of the real browser, to watch or to control (ORCH-4536, one way on every system since ORCH-7005).

The one way in is a socket in the browser's private folder, for this user only (Windows: a named pipe whose key is in
that folder, winpipe.py): the caller says {"mode": "watch",
"ticket"} or {"mode": "control", "page", "ticket", "who", "move"} on one line, hears {"ok": true} or {"ok": false,
"why"}, and then gets the pictures, which the browser itself sends (screencast.py, which also says what a viewer in
control sends). Or it asks one question, {"do": "state"|"renew"|"give"|"stop", "page", "epoch"}, and hears one line.
The dashboard is the caller; it has the sign-in.

A watcher sends no input: saying anything ends its view. The one view in control passes keys and the mouse, each only
while its page holds the lock that makes helpers wait (hold.py); what it holds down is let go when it ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import os
import socket
import struct
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from . import paths

MAX_VIEWS = 4
ASK_SECONDS = 5
TAKE_SECONDS = 40  # the dashboard waits this long for control: helpers finish, a window opens
NO_BROWSER = "No browser is open."


class NoView(Exception):
    """Why there is no view, in plain words."""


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
    if not isinstance(doc, dict):
        return None
    if doc.get("mode") == "watch" and set(doc) == {"mode", "ticket"}:
        return doc if isinstance(doc["ticket"], str) and len(doc["ticket"]) <= 200 else None
    if doc in ({"do": "signins"}, {"do": "forget-all"}, {"do": "quit"}):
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
    """The socket and the views that are open. where() raises NoView when there is nothing to show; film() sends the
    pictures of one view until it ends (screencast.show); hold decides who controls (hold.Hold; without one there is
    only watching); stop() ends the browser for a person."""

    def __init__(
        self,
        folder: Path,
        where: Callable[[], None],
        film: Callable[..., Awaitable[None]],
        hold=None,
        stop: Callable[[], Awaitable[None]] | None = None,
        signins: Callable[[dict], Awaitable[dict]] | None = None,
        quit: Callable[[], None] | None = None,
    ):
        self.where, self.film, self.hold, self.stop_browser = where, film, hold, stop
        self.signins, self.quit = signins, quit
        self.folder = folder
        self.address = paths.socket_path(folder)
        self.server = None  # asyncio.Server, or winpipe.Listening
        self.piped: set[asyncio.Task] = set()
        self.tasks: set[asyncio.Task] = set()
        # the ones that count; the view in control always has a place
        self.watchers: set[asyncio.Task] = set()

    @property
    def open(self) -> int:
        return len(self.watchers)

    async def listen(self) -> None:
        if sys.platform == "win32":
            from . import winpipe

            loop = asyncio.get_running_loop()
            self.server = winpipe.Listening(
                self.folder, lambda s: loop.call_soon_threadsafe(self._take_piped, s)
            )
            return
        self.address.unlink(
            missing_ok=True
        )  # an earlier run that was killed; this one holds the folder's lock
        old = os.umask(0o177)
        try:
            self.server = await asyncio.start_unix_server(self._viewer, str(self.address), limit=1024)
        finally:
            os.umask(old)

    def _take_piped(self, sock: socket.socket) -> None:
        async def serve() -> None:
            reader, writer = await asyncio.open_connection(sock=sock, limit=1024)
            await self._viewer(reader, writer)

        task = asyncio.ensure_future(serve())
        self.piped.add(task)
        task.add_done_callback(self.piped.discard)

    async def end_all(self) -> None:
        for t in (gone := list(self.tasks)):
            t.cancel()
        await asyncio.gather(*gone, return_exceptions=True)

    async def stop(self) -> None:
        if self.server:
            self.server.close()
        await self.end_all()
        self.address.unlink(missing_ok=True)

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
            # Windows: only who holds the key of the pipe gets here (winpipe.py)
            if sys.platform != "win32" and _uid(writer.get_extra_info("socket")) != os.getuid():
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
            if asked.get("do") == "quit":
                if self.quit is None:
                    raise NoView("That request could not be read.")
                say({"ok": True})
                return self.quit()
            if asked.get("do") in ("signins", "forget", "forget-all"):
                if self.signins is None:
                    raise NoView("That request could not be read.")
                return say(await self.signins(asked))
            if "do" in asked:
                return say(await self.hold.answer(asked, self.stop_browser))
            self.where()  # why there is no picture, else go on
            if asked["mode"] == "control":
                self.tasks.add(me)
                page = asked["page"]
                await self.hold.take(page, asked["ticket"], asked["who"], asked["move"], reader.at_eof)
                self.hold.view = me
            else:
                self._count(me)
            self.where()  # again: taking control takes a moment
            say({"ok": True})
            may = functools.partial(self.hold.may, page) if page else None
            await self.film(asked["ticket"], reader, writer, may)
        except NoView as e:
            say({"ok": False, "why": str(e)})
        except asyncio.CancelledError:
            pass  # the browser closed, or somebody else controls; the task ends here
        except OSError:
            pass
        finally:
            self.tasks.discard(me)
            self.watchers.discard(me)
            if page:
                self.hold.lost(page)
            with contextlib.suppress(OSError):
                writer.close()


def _open(folder: Path) -> socket.socket:
    """A connection to the running process. OSError: there is none."""
    if sys.platform == "win32":
        from . import winpipe

        return winpipe.connect(folder)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(str(paths.socket_path(folder)))
    except OSError:
        s.close()
        raise
    return s


def _call(
    root: Path, asked: dict, seconds: float, gone: Callable[[], bool], most: int = 4096
) -> tuple[dict, socket.socket]:
    """Say one line, hear one line. shared.Refused says why not."""
    from . import realbrowser, shared

    if not realbrowser.supported():
        raise shared.Refused("The shared browser works on Linux, macOS and Windows.")
    try:
        s = _open(shared.home(root))
    except OSError:
        raise shared.Refused(NO_BROWSER) from None
    s.settimeout(0.5)
    try:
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
    ticket: str = "",
) -> socket.socket:
    """For the dashboard: a connection that shows the workspace's browser; screencast.py's pictures start with its
    first byte. It never starts the browser. control {"page", "ticket", "who", "move"}: the view types too, and helpers
    wait. ticket: watching only, that ticket's tab or ("") the one used last."""
    asked = {"mode": "control", **control} if control else {"mode": "watch", "ticket": ticket}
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
