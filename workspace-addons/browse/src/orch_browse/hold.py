"""A person controls the workspace's whole browser while its helpers wait (ORCH-4536 c5; design.md on the ticket).

One lock for the browser, takeover.Control, in the browser's own process. `page` is the dashboard's view (its server
makes the id). Taking control, in this order: the door shuts, commands under way get up to 10 s, the helpers'
connections close, the address in front opens afresh in a window of the person's own on top (nothing a helper put into
its page is in it), and only then a viewer that may type starts. Everything that opens meanwhile is the person's. Give back
closes the person's pages and opens the door again; every sign-in stays. A page that goes away only pauses: the helpers wait
until Give back or Stop. Who controlled from when to when goes on the ticket, never what was typed.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from websockets.exceptions import ConnectionClosed

from . import screen, takeover
from .door import Door, Refuse
from .takeover import CLOSED_PAGE, ELSEWHERE, NOT_NOW


def times(start: float, end: float) -> str:
    a, b = (time.strftime("%H:%M", time.localtime(t)) for t in (start, end))
    return f"from {a} to {b}" if a != b else f"at {a}"


def ticket_line(root: Path, ticket: str, text: str) -> None:
    """One history line through the public command (orch log)."""
    from .broker import _orch_cmd

    try:
        subprocess.run(
            [*_orch_cmd(), "log", ticket, text, "--by", "agent:browse", "--json"],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:  # the browser goes on without the note
        print(f"{time.strftime('%FT%T')} no line on the ticket: {type(e).__name__}", flush=True)


class Hold:
    def __init__(
        self, door: Door, line: Callable[[str, str], None], changed: Callable[[], None] = lambda: None
    ):
        self.door, self.line, self.changed = door, line, changed
        self.asked: Callable[[str], str] = lambda _ticket: ""  # the tab a helper asked a person to see
        self.control = takeover.Control()
        self.busy = asyncio.Lock()  # one change of hands at a time
        self.view: asyncio.Task | None = None  # the viewer that may type
        self.who = self.ticket = ""
        self.since = 0.0  # this person's time so far; 0 while nobody controls
        self.lines: set[asyncio.Task] = set()

    @property
    def state(self) -> str:
        return self.control.state

    def may(self, page: str) -> bool:
        """Asked right before each write to the screen."""
        return self.control.state == "person" and self.control.holder == page

    # -- changes

    async def take(self, page: str, ticket: str, who: str, move: bool, gone: Callable[[], bool]) -> None:
        """The page controls when this returns, else NoView says why not. gone(): the page has left meanwhile."""
        c = self.control
        async with self.busy:
            if c.state == "person" and c.holder != page:
                if not move:
                    raise screen.NoView(ELSEWHERE)
                await self._end_view()
                self.lost(c.holder)  # then it is a take like any other
            if c.state == "helper":
                c.take(page, c.epoch)
                self.changed()
                try:
                    await self.door.hold()
                    await self.door.persons_window(self.asked(ticket), ticket)
                    if gone():
                        raise screen.NoView(CLOSED_PAGE)
                except (Refuse, TimeoutError, ConnectionClosed, OSError, screen.NoView) as e:
                    c.lost()
                    await self._free()
                    raise e if isinstance(e, screen.NoView) else screen.NoView(NOT_NOW) from None
                except BaseException:  # the browser is closing
                    c.lost()
                    self.door.release()
                    raise
                c.settled(c.epoch)
            else:
                if gone():
                    raise screen.NoView(CLOSED_PAGE)
                c.take(page, c.epoch)
            self.who, self.ticket, self.since = who, ticket, time.time()
            self.changed()

    async def give(self, page: str, epoch) -> None:
        async with self.busy:
            if self.control.give(page, epoch):  # from here on nothing more is typed
                self._write_down()
                await self._end_view()
                await self._free()

    def lost(self, page: str) -> None:
        """The page's view ended. The helpers go on waiting."""
        if self.control.lost(page):
            self._write_down()
            self.changed()

    async def tick(self) -> None:
        if self.control.expired():
            self._write_down()
            await self._end_view()
            self.changed()

    def browser_ended(self) -> None:
        """No browser, nothing to hold: the next one starts for the helpers."""
        c = self.control
        if c.state != "helper":
            c.give(c.holder or "-", c.epoch)
            self._write_down()
        self.door.release()

    async def _free(self) -> None:
        try:
            await self.door.close_persons()
        except (Refuse, TimeoutError, ConnectionClosed, OSError):
            pass  # the browser went away, and its pages with it
        finally:
            self.door.release()
            self.changed()

    async def _end_view(self) -> None:
        view, self.view = self.view, None
        if view and view is not asyncio.current_task():
            view.cancel()
            await asyncio.gather(view, return_exceptions=True)

    # -- the ticket's line

    def _write_down(self) -> None:
        since, self.since = self.since, 0.0
        if not since:
            return
        text = f"{self.who} controlled the browser {times(since, time.time())}."
        for t in sorted({self.ticket, *self.door.waited} - {""}):
            job = asyncio.ensure_future(asyncio.to_thread(self.line, t, text))
            self.lines.add(job)
            job.add_done_callback(self.lines.discard)

    async def written(self) -> None:
        await asyncio.gather(*self.lines, return_exceptions=True)

    # -- one question on the socket

    async def answer(self, asked: dict, stop: Callable[[], Awaitable[None]]) -> dict:
        page, epoch, do = asked.get("page"), asked.get("epoch"), asked.get("do")
        try:
            if do == "renew":
                self.control.renew(page, epoch)
            elif do == "give":
                await self.give(page, epoch)
            elif do == "stop":
                self.control._check(page, epoch)
                if self.control.state != "paused" and not self.may(page):
                    raise takeover.Refused(takeover.NOT_YOURS)
                await stop()
            elif do != "state":
                raise takeover.Refused("That request could not be read.")
        except takeover.Refused as e:
            return {"ok": False, "why": str(e)}
        return {"ok": True, **self.control.snapshot(page if isinstance(page, str) else None)}
