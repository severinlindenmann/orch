"""The live view's pictures and input (ORCH-7003, control ORCH-7004, Linux too since ORCH-7005): the browser itself
sends pictures of one tab (Page.startScreencast).

The process that looks after the browser films a tab over the door's private connection and passes the pictures to the
viewer, each as four bytes length and a JPEG; length 0 says that there is no page to show. The same on a Mac, where the
window stays minimised, and on Linux, where it is on the browser's own screen. Nothing a watcher sends reaches the
browser, and a watcher that sends anything is ended. A watcher only ever sees a helper's tab, never one the person
opened in the window.

The one view in control (hold.py: helpers wait) shows the person's own pages instead, and also hears, with the top bit
of the length set, JSON: {"tabs": [{"id", "site", "title"}], "front": id}; {"shown": id} before the first picture of a
page (the view types into a page only once it has drawn it); {"pick": {"id", "options", "selected"}} (a drop-down list:
the browser draws it outside the picture, so the view draws it); {"closed": "dialog"} (a site's pop-up box, which the
picture does not show and which would freeze the page, was closed). It says lines of JSON:
{"at": tab, "w", "h", "events": [...]} (takeover.check_batch; w and h are the picture's size), or one event
{"t": "tab", "id"} or {"t": "pick", "id", "index"}. What is typed goes to the browser and nowhere else.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import struct
from collections.abc import Callable
from urllib.parse import urlsplit

from websockets.exceptions import ConnectionClosed

from . import takeover
from .door import Door, Refuse

PICTURE = {"format": "jpeg", "quality": 70, "maxWidth": 1280, "maxHeight": 800}
LOOK_SECONDS = 0.5  # is another tab in front now?
STALL_SECONDS = 20  # a viewer that does not read for this long is ended
GONE = (Refuse, TimeoutError, ConnectionClosed, KeyError)  # the tab or the browser closed meanwhile
TEXT = 0x80000000  # this part is JSON, not a picture
LINE_MAX = 64 * 1024
TABS_MAX = 20
OPTIONS_MAX = 500

# Runs on the node under the click: the drop-down list there, or nothing. A list box (several lines) is in the picture.
LIST_AT = """function () {
  const el = this.nodeType === 1 ? this : this.parentElement;
  const s = el && el.closest('select');
  if (!s || s.disabled || s.multiple || s.size > 1) return null;
  s.focus();
  const words = o => String(o.label || o.text || '').slice(0, 200);
  return {selected: s.selectedIndex, options: Array.from(s.options).slice(0, OPTIONS_MAX).map(o => ({
    label: words(o), off: o.disabled || o.parentElement.disabled === true,
    group: o.parentElement.tagName === 'OPTGROUP' ? String(o.parentElement.label).slice(0, 200) : ''}))};
}""".replace("OPTIONS_MAX", str(OPTIONS_MAX))
PICK = """function (i) {
  const s = this.nodeType === 1 ? this.closest('select') : this.parentElement.closest('select');
  const o = s && s.options[i];
  if (!o || o.disabled || s.disabled || s.selectedIndex === i) return;
  s.selectedIndex = i;
  s.dispatchEvent(new Event('input', {bubbles: true}));
  s.dispatchEvent(new Event('change', {bubbles: true}));
}"""


class Ended(Exception):
    """Somebody else controls now."""


class Moved(Exception):
    """Another page is filmed now: what was meant for the one before goes nowhere."""


class _Film:
    """One tab, filmed for one viewer. Only the newest picture is kept, and every one is answered: the browser sends
    the next only then."""

    def __init__(self, door: Door, new: asyncio.Event):
        self.door, self.new = door, new
        self.tab = self.sid = ""
        self.picture: bytes | None = None
        self.number = 0
        self.size = (0, 0)  # the page's size in its own pixels, as of the last picture
        self.dialog: Callable[[dict], None] | None = None  # in control: a site's pop-up box opened

    def _event(self, method: str, params: dict) -> None:
        if method == "Page.javascriptDialogOpening" and self.dialog:
            self.dialog(params)
        if method != "Page.screencastFrame":
            return
        with contextlib.suppress(KeyError, ValueError, TypeError):
            self.number, self.picture = params["sessionId"], base64.b64decode(params["data"])
            with contextlib.suppress(KeyError, TypeError):
                meta = params["metadata"]
                self.size = (int(meta["deviceWidth"]), int(meta["deviceHeight"]))
            self.new.set()

    async def start(self, tab: str) -> None:
        link = self.door.link
        to = {"targetId": tab, "flatten": True}
        sid = (await link.call("Target.attachToTarget", to))["sessionId"]
        self.tab, self.sid = tab, sid
        self.door.films[sid] = self._event
        await link.call("Page.enable", {}, sid)
        # a minimised window, or a tab behind another, draws nothing without these two (measured on a Mac)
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
        self.size = (0, 0)
        if not sid:
            return
        self.door.films.pop(sid, None)
        if self.door.link:  # the end of the session also ends the two settings above
            with contextlib.suppress(*GONE):
                await self.door.link.call("Target.detachFromTarget", {"sessionId": sid})


class _Hands:
    """The person's keys and mouse on the page that is filmed. may() is asked right before every call that acts."""

    def __init__(self, door: Door, film: _Film, may: Callable[[], bool], new: asyncio.Event):
        self.door, self.film, self.may, self.new = door, film, may, new
        self.pressed = takeover.Pressed()
        self.rate = takeover.Rate()
        self.swallow = False  # the release of a click that opened a list
        self.list: dict | None = None  # {"id", "node", "tab"}: the drop-down list that is open in the view
        self.say: list[dict] = []  # for the viewer
        self.number = 0
        self.closing: set[asyncio.Task] = set()
        film.dialog = self._dialog

    def _dialog(self, params: dict) -> None:
        # Cancel for a question; an alert only has OK, and "leave this page?" lets the person's own click through
        accept = params.get("type") in ("alert", "beforeunload")

        async def close(sid: str) -> None:
            with contextlib.suppress(*GONE):
                await self.door.link.call("Page.handleJavaScriptDialog", {"accept": accept}, sid)

        job = asyncio.ensure_future(close(self.film.sid))
        self.closing.add(job)
        job.add_done_callback(self.closing.discard)
        self.say.append({"closed": "dialog"})
        self.new.set()

    async def _call(self, method: str, params: dict, sid: str) -> dict:
        """On the page the input was meant for, and only while the person still controls."""
        if not self.may():
            raise Ended
        if sid != self.film.sid:
            raise Moved
        return await self.door.link.call(method, params, sid)

    async def release(self) -> None:
        """Let go of what is held, on the page it was pressed on. Also after control ended: nothing stays down."""
        calls = self.pressed.releases()
        if self.film.sid and self.door.link:
            for method, params in calls:
                with contextlib.suppress(*GONE):
                    await self.door.link.call(method, params, self.film.sid)

    def close_list(self) -> None:
        if self.list:
            self.list = None
            self.say.append({"pick": None})
            self.new.set()

    async def line(self, raw: bytes) -> None:
        try:
            doc = json.loads(raw)
            at, events = doc["at"], doc["events"]
        except (ValueError, KeyError, TypeError, RecursionError):
            return
        if not self.film.sid or at != self.film.tab or not isinstance(events, list):
            return  # meant for a page that is not shown any more: never typed into another one
        one = events[0] if len(events) == 1 and isinstance(events[0], dict) else {}
        with contextlib.suppress(*GONE, Moved):
            if one.get("t") == "tab":
                if isinstance(one.get("id"), str):
                    self.door.choose(one["id"])
                    self.new.set()
            elif one.get("t") == "pick":
                await self._pick(one)
            else:
                await self._input(events, doc.get("w"), doc.get("h"))

    async def _input(self, events: list, w, h) -> None:
        if not all(isinstance(n, int) and 0 < n <= 10_000 for n in (w, h)) or not all(self.film.size):
            return
        try:
            clean = takeover.check_batch(events, w, h)
        except takeover.Refused:
            return
        sid, (vw, vh) = self.film.sid, self.film.size
        for ev in clean:
            # a release always passes, so nothing stays held
            if not self.rate.take() and ev["t"] not in ("up", "down", "key"):
                continue
            if self.film.sid != sid:
                return
            buttons = self.pressed.mask()
            if ev["t"] == "down":
                self.close_list()
                buttons |= takeover.BUTTONS[ev["button"]]
                if ev["button"] == "left" and await self._open_list(ev["x"] * vw / w, ev["y"] * vh / h, sid):
                    self.swallow = True
                    continue
            elif ev["t"] == "up":
                if self.swallow:
                    self.swallow = False
                    continue
                buttons &= ~takeover.BUTTONS[ev["button"]]
            method, params = takeover.to_cdp(ev, w, h, vw, vh, buttons)
            self.pressed.note(ev, method, params)
            await self._call(method, params, sid)

    async def _open_list(self, x: float, y: float, sid: str) -> bool:
        """A drop-down list under the pointer: the view gets its lines, and the click never reaches it (the list the
        browser would open is not in the picture, and keys do not pick from it)."""
        try:
            at = {"x": int(x), "y": int(y), "includeUserAgentShadowDOM": False}
            node = (await self._call("DOM.getNodeForLocation", at, sid))["backendNodeId"]
            there = (await self._call("DOM.resolveNode", {"backendNodeId": node}, sid))["object"]["objectId"]
            ask = {"objectId": there, "functionDeclaration": LIST_AT, "returnByValue": True}
            got = (await self._call("Runtime.callFunctionOn", ask, sid))["result"].get("value")
        except (Refuse, KeyError):
            return False  # nothing there
        got = _list(got)
        if got is None:
            return False
        if sid != self.film.sid:
            raise Moved
        self.number += 1
        self.list = {"id": self.number, "node": there, "sid": sid}
        self.say.append({"pick": {"id": self.number, **got}})
        self.new.set()
        return True

    async def _pick(self, one: dict) -> None:
        lst, index = self.list, one.get("index")
        if not lst or lst["id"] != one.get("id") or lst["sid"] != self.film.sid:
            return
        self.close_list()
        if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < OPTIONS_MAX:
            await self._call(
                "Runtime.callFunctionOn",
                {"objectId": lst["node"], "functionDeclaration": PICK, "arguments": [{"value": index}]},
                lst["sid"],
            )


def _list(got) -> dict | None:
    """The list as the view gets it: the script ran in the page's own world, so nothing it says is taken as it is."""
    if not isinstance(got, dict) or not isinstance(got.get("options"), list):
        return None
    options = [
        {
            "label": str(o.get("label", ""))[:200],
            "group": str(o.get("group", ""))[:200],
            "off": bool(o.get("off")),
        }
        for o in got["options"][:OPTIONS_MAX]
        if isinstance(o, dict)
    ]
    selected = got.get("selected")
    return {"selected": selected if isinstance(selected, int) else -1, "options": options}


def _site(url: str) -> str:
    """What the view names a page by: the site's own name as the browser has it (never the title's word for it)."""
    try:
        u = urlsplit(url)
        host = u.hostname or ""
    except ValueError:
        return ""
    if u.scheme == "https":
        return host[:253]
    return f"{u.scheme}://{host}"[:260] if u.scheme == "http" else ""


def _tabs(door: Door) -> dict:
    tabs = []
    for t in door.persons_tabs()[-TABS_MAX:]:
        site, title = _site(str(t.get("url") or "")), str(t.get("title") or "")
        # no web address (about:, blob:, data:): no title either, or the page could name itself after any site.
        # And a title that only repeats the address says nothing
        if not site or title.startswith(site.partition("://")[2] or site):
            title = ""
        tabs.append({"id": t["targetId"], "site": site, "title": title[:80]})
    return {"tabs": tabs, "front": tabs[-1]["id"] if tabs else ""}


async def show(
    door: Door,
    ticket: str,
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    may: Callable[[], bool] | None = None,
) -> None:
    """Until the viewer goes. ticket "": the tab any helper used last. may: the view in control (it shows the person's
    pages and passes keys and the mouse while may() says so); without it a watcher, who is ended by saying anything."""
    new = asyncio.Event()
    film = _Film(door, new)
    hands = _Hands(door, film, may, new) if may else None

    async def listen() -> None:
        if not hands:
            await reader.read(1)  # a watcher says nothing: a byte or the end, and the view is over
            return
        buf = bytearray()
        with contextlib.suppress(Ended):
            while data := await reader.read(LINE_MAX):
                buf += data
                while (end := buf.find(b"\n")) >= 0:
                    line, buf = bytes(buf[:end]), buf[end + 1 :]
                    if not may():
                        return
                    await hands.line(line)
                if len(buf) > LINE_MAX:
                    return

    said = asyncio.create_task(listen())
    said.add_done_callback(lambda _t: new.set())
    blank = False
    told: dict = {}
    shown = ""  # the page the viewer was last told its pictures are of

    async def send(part: bytes, kind: int = 0) -> None:
        writer.write(struct.pack(">I", len(part) | kind) + part)
        async with asyncio.timeout(STALL_SECONDS):
            await writer.drain()

    try:
        while not said.done() and (not may or may()):
            if hands:
                tabs = _tabs(door)
                want = tabs["front"]
            else:
                want = door.front(ticket)
            if want != film.tab:
                if hands:
                    await hands.release()
                    hands.close_list()
                await film.stop()
                shown = ""
                if want:
                    try:
                        await film.start(want)
                        blank = False
                    except GONE:
                        await film.stop()
            if hands and tabs != told:
                told = tabs
                await send(json.dumps(tabs).encode(), TEXT)
            while hands and hands.say:
                await send(json.dumps(hands.say.pop(0)).encode(), TEXT)
            if not film.tab and not blank:
                await send(b"")
                blank = True
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(LOOK_SECONDS):
                    await new.wait()
            new.clear()
            picture, film.picture = film.picture, None
            if picture and not said.done():
                if hands and shown != film.tab:
                    shown = film.tab
                    await send(json.dumps({"shown": shown}).encode(), TEXT)
                await send(picture)
                await film.seen()
    finally:
        said.cancel()
        await asyncio.gather(said, return_exceptions=True)
        if hands:
            await hands.release()
        await film.stop()
