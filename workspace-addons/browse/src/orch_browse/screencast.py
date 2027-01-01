"""The live view on a Mac (ORCH-7003): the browser itself sends pictures of one helper's tab (Page.startScreencast).

A Mac has no screen of the browser's own to show: its window stays minimised on the person's desktop. So the process
that looks after the browser films a tab over the door's private connection and passes the pictures to the viewer, each
as four bytes length and a JPEG; length 0 says that there is no page to show. Only a helper's tab is ever filmed, never
one the person opened in the window. There is no way in: nothing a viewer sends reaches the browser, and a viewer that
sends anything is ended.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import struct

from websockets.exceptions import ConnectionClosed

from .door import Door, Refuse

PICTURE = {"format": "jpeg", "quality": 70, "maxWidth": 1280, "maxHeight": 800}
LOOK_SECONDS = 0.5  # is another tab in front now?
STALL_SECONDS = 20  # a viewer that does not read for this long is ended
GONE = (Refuse, TimeoutError, ConnectionClosed, KeyError)  # the tab or the browser closed meanwhile


class _Film:
    """One tab, filmed for one viewer. Only the newest picture is kept, and every one is answered: the browser sends
    the next only then."""

    def __init__(self, door: Door, new: asyncio.Event):
        self.door, self.new = door, new
        self.tab = self.sid = ""
        self.picture: bytes | None = None
        self.number = 0

    def _event(self, method: str, params: dict) -> None:
        if method != "Page.screencastFrame":
            return
        with contextlib.suppress(KeyError, ValueError, TypeError):
            self.number, self.picture = params["sessionId"], base64.b64decode(params["data"])
            self.new.set()

    async def start(self, tab: str) -> None:
        link = self.door.link
        to = {"targetId": tab, "flatten": True}
        sid = (await link.call("Target.attachToTarget", to))["sessionId"]
        self.tab, self.sid = tab, sid
        self.door.films[sid] = self._event
        await link.call("Page.enable", {}, sid)
        # a minimised window draws nothing without these two (measured: no picture at all)
        await link.call("Emulation.setFocusEmulationEnabled", {"enabled": True}, sid)
        await link.call("Page.setWebLifecycleState", {"state": "active"}, sid)
        await link.call("Page.startScreencast", PICTURE, sid)

    async def seen(self) -> None:
        """The last picture reached the viewer: the browser may send the next."""
        if self.sid and self.door.link:
            with contextlib.suppress(ConnectionClosed):
                ack = {"sessionId": self.number}
                await self.door.link.send("Page.screencastFrameAck", ack, self.sid, lambda _m: None)

    async def stop(self) -> None:
        sid, self.tab, self.sid, self.picture = self.sid, "", "", None
        if not sid:
            return
        self.door.films.pop(sid, None)
        if self.door.link:  # the end of the session also ends the two settings above
            with contextlib.suppress(*GONE):
                await self.door.link.call("Target.detachFromTarget", {"sessionId": sid})


async def show(door: Door, ticket: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Until the viewer goes (or says anything). ticket "": the tab any helper used last."""
    new = asyncio.Event()
    film = _Film(door, new)
    # a watcher says nothing: a byte or the end, and the view is over
    said = asyncio.create_task(reader.read(1))
    said.add_done_callback(lambda _t: new.set())
    blank = False

    async def send(picture: bytes) -> None:
        writer.write(struct.pack(">I", len(picture)) + picture)
        async with asyncio.timeout(STALL_SECONDS):
            await writer.drain()

    try:
        while not said.done():
            want = door.front(ticket)
            if want != film.tab:
                await film.stop()
                if want:
                    try:
                        await film.start(want)
                        blank = False
                    except GONE:
                        await film.stop()
            if not film.tab and not blank:
                await send(b"")
                blank = True
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(LOOK_SECONDS):
                    await new.wait()
            new.clear()
            picture, film.picture = film.picture, None
            if picture and not said.done():
                await send(picture)
                await film.seen()
    finally:
        said.cancel()
        await asyncio.gather(said, return_exceptions=True)
        await film.stop()
