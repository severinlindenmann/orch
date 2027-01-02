"""The door in front of the workspace's real browser (ORCH-4534): helpers never get the raw debugging port.

It speaks Chromium's debugging protocol (CDP) on 127.0.0.1, so Playwright and the Playwright MCP server attach to it
as to any browser:  http://127.0.0.1:<port>/<key>  or  ws://127.0.0.1:<port>/devtools/browser/<key>.

- A key belongs to one ticket. Its holder sees and drives only that ticket's tabs: the ones it opened, and the ones a
  page of theirs opened (the browser names the opener, also for noopener links). A tab nobody owns (the person's, the
  one that keeps the browser open) is shown to no helper.
- One private connection follows every tab. Each client has a connection of its own to the browser: the browser
  accepts a session only on the connection that opened it, and the door checks it as well.
- Commands for the whole browser: a fixed list; many are answered here. Attaching to every new tab by itself is never
  passed on: it would reach, and pause, the tabs of every ticket. The door attaches a client to its own tabs instead.
- Commands on a page: a list of areas. The browser takes Target.* and Browser.* there too, so they meet the same rules.
- Logins are shared by every ticket (that is the point), so nothing that wipes cookies or site data goes through.
- A web page cannot use the door: a request with an Origin, or for another host name, is refused.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

from . import signins

MAX_TABS = 12
SCREEN = (1280, 800)
CALL_SECONDS = 30
CLOSE_SECONDS = 10
FINISH_SECONDS = 10  # a person takes control: a helper's command under way gets this long
OPENING_SECONDS = 3  # and a tab it was opening gets this to appear
# a helper that connects meanwhile waits this long, then hears why (Playwright gives up at 30)
WAIT_SECONDS = 25

# A Mac's window that never takes the front from the person (spike ORCH-4533)
BEHIND = {"newWindow": True, "background": True, "windowState": "minimized"}

# Page areas a client may use on its own tab. Target, Browser and Storage have rules of their own below.
PAGE_DOMAINS = frozenset(
    [
        "Accessibility",
        "Animation",
        "Audits",
        "CSS",
        "CacheStorage",
        "Console",
        "DOM",
        "DOMDebugger",
        "DOMSnapshot",
        "DOMStorage",
        "Debugger",
        "DeviceOrientation",
        "Emulation",
        "EventBreakpoints",
        "Fetch",
        "HeapProfiler",
        "IO",
        "IndexedDB",
        "Input",
        "Inspector",
        "LayerTree",
        "Log",
        "Media",
        "Network",
        "Overlay",
        "Page",
        "Performance",
        "PerformanceTimeline",
        "Profiler",
        "Runtime",
        "Schema",
        "Security",
        "ServiceWorker",
        "Storage",
        "WebAudio",
        "WebAuthn",
    ]
)
WIPES = frozenset(
    {
        "Network.clearBrowserCookies",
        "Network.clearBrowserCache",
        "Storage.clearCookies",
        "Storage.clearDataForOrigin",
        "Storage.clearDataForStorageKey",
        "Storage.deleteStorageBucket",
        "Network.deleteCookies",
        "IndexedDB.deleteDatabase",
        "IndexedDB.clearObjectStore",
        "IndexedDB.deleteObjectStoreEntries",
        "DOMStorage.clear",
        "DOMStorage.removeDOMStorageItem",
        "CacheStorage.deleteCache",
        "CacheStorage.deleteEntry",
    }
)
# Whole-browser settings Playwright sends by habit: answered, not done (they would change every ticket's tabs).
ANSWERED = frozenset(
    {
        "Browser.setDownloadBehavior",
        "Browser.cancelDownload",
        "Page.setDownloadBehavior",
        "Browser.setWindowBounds",
        "Browser.resetPermissions",
        "Browser.close",
    }
)
ROOT_PASSED = frozenset(
    {
        "Browser.getVersion",
        "Browser.grantPermissions",
        "Browser.setPermission",
        "Storage.getCookies",
        "Storage.setCookies",
    }
)
HERE = frozenset(  # Target.* the door answers itself
    {
        "Target.setAutoAttach",
        "Target.setDiscoverTargets",
        "Target.getTargets",
        "Target.getTargetInfo",
        "Target.createTarget",
        "Target.closeTarget",
        "Target.activateTarget",
        "Target.attachToTarget",
        "Target.attachToBrowserTarget",
        "Target.detachFromTarget",
        "Target.getBrowserContexts",
    }
)
WIPE_TEXT = "Refused: this would sign out every helper and the person. The browser's logins stay."
NOT_YOURS = "No such tab for this ticket. Use the tabs you opened."


HELD = "A person is using the browser. Your work waits: connect again in a minute."


class Refuse(Exception):
    """The command is not done; the client sees this text as the command's error."""


def url_ok(url: str) -> bool:
    """Web pages only: never the browser's own pages (they list every ticket's tabs) or this computer's files."""
    u = (url or "").strip().lower()
    return u in ("", "about:blank") or u.startswith(
        ("http://", "https://", "about:blank#", "data:", "blob:http")
    )


def check_page_command(method: str, params: dict) -> str:
    """What to do with a command on a client's own page: "pass", "answer" (say yes, do nothing) or "here" (the
    whole-browser rules decide). Refuse when it is not allowed."""
    domain = method.partition(".")[0]
    if method in WIPES:
        raise Refuse(WIPE_TEXT)
    if method in ANSWERED:
        return "answer"
    if method == "Target.setAutoAttach":
        return "pass"  # reaches only this page's own frames and workers; Client._event filters the rest
    if method == "Target.getTargetInfo" and not params.get("targetId"):
        return "pass"
    if method == "Browser.getWindowForTarget" and not params.get("targetId"):
        return "pass"
    if domain in ("Target", "Browser"):
        return "here"
    if domain not in PAGE_DOMAINS:
        raise Refuse(f"{method} is not available in the workspace's browser.")
    if method in ("Page.navigate", "Fetch.continueRequest") and not url_ok(str(params.get("url") or "")):
        raise Refuse("Only web pages open here (http and https).")
    return "pass"


class Link:
    """One connection to the browser. Its commands get numbers of its own, so the door's and a client's never mix."""

    def __init__(self, ws, on_event: Callable[[dict], Awaitable[None]]):
        self.ws = ws
        self.on_event = on_event
        self.ids = itertools.count(1)
        self.waiting: dict[int, Callable[[dict], Awaitable[None] | None]] = {}

    async def send(self, method: str, params: dict, sid: str | None, then) -> None:
        n = next(self.ids)
        self.waiting[n] = then
        msg = {"id": n, "method": method, "params": params}
        if sid:
            msg["sessionId"] = sid
        await self.ws.send(json.dumps(msg))

    async def call(self, method: str, params: dict | None = None, sid: str | None = None) -> dict:
        got: asyncio.Future = asyncio.get_running_loop().create_future()
        await self.send(method, params or {}, sid, lambda m: None if got.done() else got.set_result(m))
        async with asyncio.timeout(CALL_SECONDS):
            m = await got
        if "error" in m:
            raise Refuse(str(m["error"].get("message") or "The browser refused."))
        return m.get("result") or {}

    async def read(self) -> None:
        """Until the connection ends. Must never wait for an answer itself: it is the one that reads them."""
        with contextlib.suppress(ConnectionClosed):
            async for raw in self.ws:
                m = json.loads(raw)
                if "id" in m:
                    then = self.waiting.pop(m["id"], None)
                    done = then(m) if then else None
                    if done is not None:
                        await done
                else:
                    await self.on_event(m)
        gone, self.waiting = list(self.waiting.values()), {}
        for then in gone:  # nobody waits for an answer that cannot come
            done = then({"error": {"code": -32000, "message": "The browser ended."}})
            if done is not None:
                await done


class Client:
    """One attached program (a run's Playwright MCP server, a script)."""

    def __init__(self, door: Door, ws, ticket: str):
        self.door, self.ws, self.ticket = door, ws, ticket
        self.link: Link | None = None
        self.auto = False
        self.discover = False
        self.sessions: dict[
            str, str | None
        ] = {}  # open session -> the session it was opened from (None: the top)
        self.tab_of: dict[str, str] = {}  # session of a whole tab -> the tab
        self.nested: set[str] = set()  # sessions a page opened by itself: its frames and workers
        self.pages: dict[str, asyncio.Future] = {}  # tab the client is attached to by itself -> its session
        self.browser_sessions: set[str] = set()  # answered here; the browser never hears of them
        self.infos: dict[str, dict] = {}  # new session -> its tab, between the browser's event and its answer
        self.task = asyncio.current_task()

    async def tell(self, msg: dict) -> None:
        with contextlib.suppress(ConnectionClosed):
            await self.ws.send(json.dumps(msg))

    async def event(self, method: str, params: dict, parent: str | None = None) -> None:
        await self.tell({"method": method, "params": params, **({"sessionId": parent} if parent else {})})

    async def run(self, browser_ws: str) -> None:
        async with connect(browser_ws, max_size=None, compression=None, ping_interval=None, proxy=None) as up:
            self.link = Link(up, self._event)
            reads = asyncio.create_task(self.link.read())
            takes = asyncio.create_task(self._take())
            try:
                await asyncio.wait({reads, takes}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in (reads, takes):
                    t.cancel()
                await asyncio.gather(reads, takes, return_exceptions=True)

    # ------------------------------------------------------------------ from the browser

    async def _event(self, m: dict) -> None:
        method, params, parent = m.get("method", ""), m.get("params") or {}, m.get("sessionId")
        if method == "Target.attachedToTarget":
            sid, info = params["sessionId"], params["targetInfo"]
            if parent is None:
                self.infos[sid] = (
                    info  # the client hears of it from _attach, once it is known what asked for it
                )
                return
            if info.get("type") not in ("iframe", "worker"):
                # shared by every ticket (a site's service worker), or a page that is not decided yet: let it run on
                if params.get("waitingForDebugger"):
                    await self.link.send("Runtime.runIfWaitingForDebugger", {}, sid, lambda _m: None)
                await self.link.send("Target.detachFromTarget", {"sessionId": sid}, parent, lambda _m: None)
                return
            self.sessions[sid] = parent
            self.nested.add(sid)
        elif method == "Target.detachedFromTarget":
            sid = params.get("sessionId", "")
            if sid not in self.sessions:
                return
            parent = self.sessions.pop(sid)
            self.nested.discard(sid)
            self.tab_of.pop(sid, None)
            for tid, s in list(self.pages.items()):
                if s.done() and not s.cancelled() and s.exception() is None and s.result() == sid:
                    del self.pages[tid]
            await self.event(method, params, parent)
            return
        elif parent is None or parent not in self.sessions:
            return  # nothing about the whole browser, and nothing of a session the client does not know
        await self.tell(m)

    # ------------------------------------------------------------------ from the client

    async def _take(self) -> None:
        with contextlib.suppress(ConnectionClosed):
            async for raw in self.ws:
                self.door.used()
                try:
                    m = json.loads(raw)
                    n, method, params = m["id"], str(m["method"]), m.get("params") or {}
                    sid = m.get("sessionId") or None
                    if not isinstance(params, dict):
                        raise TypeError
                except (ValueError, KeyError, TypeError, AttributeError):
                    await self.ws.close(1007, "not a debugging command")
                    return
                back = {"id": n, **({"sessionId": sid} if sid else {})}
                if self.door.held:
                    await self.tell({**back, "error": {"code": -32000, "message": HELD}})
                    continue
                try:
                    done = await self._command(back, method, params, sid)
                except Refuse as e:
                    await self.tell({**back, "error": {"code": -32000, "message": str(e)}})
                except TimeoutError:
                    await self.tell(
                        {**back, "error": {"code": -32000, "message": "The browser did not answer."}}
                    )
                else:
                    if done is not None:
                        await self.tell({**back, "result": done})

    async def _pass(self, back: dict, method: str, params: dict, sid: str | None) -> None:
        async def answer(m: dict) -> None:
            await self.tell({**back, **{k: m[k] for k in ("result", "error") if k in m}})

        await self.link.send(method, params, sid, answer)

    async def _picture(self, back: dict, params: dict, sid: str) -> None:
        """A tab in the background stops drawing after a few pictures, and the next one hangs. It keeps drawing while
        it is filmed: so film it, tiny, for as long as the picture takes, in a session the client never hears of."""
        film = ""

        async def answer(m: dict) -> None:
            await self.tell({**back, **{k: m[k] for k in ("result", "error") if k in m}})
            if film:
                await self.link.send("Target.detachFromTarget", {"sessionId": film}, None, lambda _m: None)

        with contextlib.suppress(Refuse, TimeoutError):  # without it the picture is asked for all the same
            to = {"targetId": self.tab_of[sid], "flatten": True}
            film = (await self.link.call("Target.attachToTarget", to))["sessionId"]
            self.infos.pop(film, None)
            tiny = {"format": "jpeg", "quality": 1, "maxWidth": 16, "maxHeight": 16}
            await self.link.call("Page.startScreencast", tiny, film)
        await self.link.send("Page.captureScreenshot", params, sid, answer)

    async def _command(self, back: dict, method: str, params: dict, sid: str | None) -> dict | None:
        """The answer, or None when the browser's own answer goes back."""
        if sid and sid not in self.browser_sessions:
            if sid not in self.sessions:
                raise Refuse("Session with given id not found.")
            what = check_page_command(method, params)
            if method == "DOM.setFileInputFiles":  # the two commands that give a page a file by its path
                params = {**params, "files": self._files(params.get("files"))}
            elif method == "Input.dispatchDragEvent" and isinstance(params.get("data"), dict):
                data = params["data"]
                if data.get("files"):
                    params = {**params, "data": {**data, "files": self._files(data["files"])}}
            if what == "answer":
                return {}
            if what == "pass":
                if sid in self.tab_of and (method == "Page.navigate" or method.startswith("Input.")):
                    self.door.touched(self.tab_of[sid])
                if method == "Page.bringToFront" and self.door.own_window:
                    return {}  # it would raise the window over what the person is doing
                if method == "Target.setAutoAttach":
                    params = {**params, "flatten": True}  # the old way wraps messages the door could not read
                if method == "Page.captureScreenshot" and sid in self.tab_of:
                    await self._picture(back, params, sid)
                    return None
                await self._pass(back, method, params, sid)
                return None
        if method in WIPES:
            raise Refuse(WIPE_TEXT)
        if method in ANSWERED:
            return {}
        if method in HERE:
            return await self._target(method.partition(".")[2], params, sid)
        if method in ("Browser.getWindowForTarget", "Browser.getWindowBounds"):
            if method.endswith("ForTarget"):
                self._own(params)
            await self._pass(back, method, params, None)
            return None
        if method in ("Browser.grantPermissions", "Browser.setPermission") and not params.get("origin"):
            raise Refuse(
                "Name the site this is for: without one it would hold for every site and every ticket."
            )
        if method in ROOT_PASSED:
            await self._pass(back, method, params, None)
            return None
        if method == "Target.createBrowserContext":
            raise Refuse("The workspace's browser has one shared set of logins. Use its first context.")
        raise Refuse(f"{method} is not available in the workspace's browser.")

    def _files(self, names) -> list[str]:
        """The checked paths: the browser gets exactly what was looked at."""
        if not isinstance(names, list):
            return []
        try:
            return [str(self.door.uploadable(str(n))) for n in names]
        except Exception as e:  # noqa: BLE001 - the reason goes to the client
            raise Refuse(str(e)) from None

    def _own(self, params: dict) -> str:
        tid = str(params.get("targetId") or "")
        if self.door.owner.get(tid) != self.ticket:
            raise Refuse(NOT_YOURS)
        return tid

    async def _target(self, name: str, params: dict, sid: str | None) -> dict:
        door = self.door
        if name == "setAutoAttach":
            self.auto = bool(params.get("autoAttach"))
            if self.auto:
                await asyncio.gather(*(self.auto_attach(t) for t in door.tabs_of(self.ticket)))
            return {}
        if name == "setDiscoverTargets":
            was, self.discover = self.discover, bool(params.get("discover"))
            if self.discover and not was:
                for t in door.tabs_of(self.ticket):
                    await self.event("Target.targetCreated", {"targetInfo": door.infos[t]})
            return {}
        if name == "getTargets":
            return {"targetInfos": [door.infos[t] for t in door.tabs_of(self.ticket)]}
        if name == "getBrowserContexts":
            return {"browserContextIds": []}
        if name == "attachToBrowserTarget":
            new = f"orch-browser-{next(door.numbers)}"
            self.browser_sessions.add(new)
            return {"sessionId": new}
        if name == "detachFromTarget":
            gone = str(params.get("sessionId") or "")
            if gone in self.browser_sessions:
                self.browser_sessions.discard(gone)
                return {}
            if gone not in self.sessions:
                raise Refuse("No session with given id")
            # the browser takes this only on the session that opened it: the page for its frames, else the top
            on = self.sessions[gone] if gone in self.nested else None
            return await self.link.call("Target.detachFromTarget", {"sessionId": gone}, on)
        if name == "createTarget":
            url = str(params.get("url") or "about:blank")
            if not url_ok(url):
                raise Refuse("Only web pages open here (http and https).")
            if params.get("browserContextId") not in (None, "", door.context):
                raise Refuse("The workspace's browser has one shared set of logins. Use its first context.")
            tid = await door.new_tab(self.ticket, {**params, "url": url})
            if self.auto:
                await self.auto_attach(tid)  # Playwright looks for the page as soon as this is answered
            return {"targetId": tid}
        if name == "getTargetInfo" and not params.get("targetId"):
            return {
                "targetInfo": {
                    "targetId": "orch",
                    "type": "browser",
                    "title": "",
                    "url": "",
                    "attached": True,
                }
            }
        tid = self._own(params)
        if name == "getTargetInfo":
            return {"targetInfo": door.infos.get(tid) or {}}
        if name == "attachToTarget":
            if params.get("flatten") is not True:
                raise Refuse("Attach with flatten: true.")
            return {"sessionId": await self._attach(tid, sid)}
        if name == "activateTarget" and door.own_window:
            return {}  # as Page.bringToFront
        return await self.link.call(f"Target.{name}", {"targetId": tid})  # closeTarget, activateTarget

    async def _attach(self, tid: str, parent: str | None) -> str:
        """Open a session on an own tab. The client hears of it on the session that asked."""
        sid = (await self.link.call("Target.attachToTarget", {"targetId": tid, "flatten": True}))["sessionId"]
        info = self.infos.pop(sid, None) or self.door.infos.get(tid) or {"targetId": tid, "type": "page"}
        self.sessions[sid] = parent
        self.tab_of[sid] = tid
        await self.event(
            "Target.attachedToTarget",
            {"sessionId": sid, "targetInfo": info, "waitingForDebugger": False},
            parent,
        )
        return sid

    async def auto_attach(self, tid: str) -> None:
        """Once per tab, however many ask for it at the same time."""
        if tid in self.pages:
            with contextlib.suppress(Refuse, TimeoutError):
                await asyncio.shield(self.pages[tid])
            return
        self.pages[tid] = made = asyncio.ensure_future(self._attach(tid, None))
        try:
            await made
        except (Refuse, TimeoutError, ConnectionClosed):  # the tab closed meanwhile
            self.pages.pop(tid, None)


class Door:
    """key_ticket(key) says which ticket a key belongs to (None: no such key). browser() makes sure the browser runs
    and gives its private address, or raises with the reason in plain words. opened(ticket, host) is the log."""

    def __init__(
        self,
        key_ticket: Callable[[str], str | None],
        browser: Callable[[], Awaitable[str]],
        opened: Callable[[str, str], None] = lambda _t, _h: None,
        used: Callable[[], None] = lambda: None,
        health: dict | None = None,
        room: Callable[[], Awaitable[None]] | None = None,
        uploadable: Callable[[str], object] = lambda name: name,
        downloads: Path | None = None,
        downloaded: Callable[[str, Path, str, str], None] = lambda _t, _f, _n, _u: None,
        own_window: bool = False,
        visited: Callable[[str], None] = lambda _url: None,
    ):
        self.key_ticket, self.browser, self.opened, self.used = key_ticket, browser, opened, used
        self.health = health or {}
        # room(): tabs of runs that have ended close before a new one is refused. downloads: where the browser
        # puts a download; downloaded(ticket or "", file, suggested name, address) files it (ORCH-4535).
        self.room, self.downloads, self.downloaded = room, downloads, downloaded
        self.uploadable = uploadable  # raises for a file that never goes to a site
        # the browser is a window on the person's screen (a Mac): it stays minimised, and no helper raises it
        self.own_window = own_window
        self.visited = visited  # every address a page of anyone's shows: what was signed in to (signins.py)
        self.port = 0
        self.server = None
        self.numbers = itertools.count(1)
        self.clients: set[Client] = set()
        self.tasks: set[asyncio.Task] = set()
        self.version: dict = {}
        self.free = asyncio.Event()  # not set: a person has the browser, no helper gets in
        self.free.set()
        self.waited: set[str] = set()  # tickets whose helper waits for that person
        self._clear()

    def _clear(self) -> None:
        self.link: Link | None = None  # the private connection
        self.reader: asyncio.Task | None = None
        self.infos: dict[str, dict] = {}  # every page the browser has
        self.owner: dict[str, str] = {}  # tab -> ticket
        self.was: dict[str, str] = {}  # also of closed tabs: a download can outlive the tab that started it
        self.coming: dict[str, tuple[str, str, str]] = {}  # download -> ticket, name, address
        self.hosts: dict[str, str] = {}
        self.context = ""
        self.opening = 0
        self.persons: set[str] = set()  # pages of the person's time in control, also closed ones
        self.theirs = False  # what opens now is the person's: every helper's command is over
        # a Mac's view shows only these: the page orch opened for the person, and what their pages opened
        self.followed: list[str] = []
        self.used_tabs: dict[str, int] = {}  # tab -> when something happened there last (a count)
        self.films: dict[str, Callable[[str, dict], None]] = {}  # the live view's sessions (screencast.py)

    # ------------------------------------------------------------------ the browser's side

    async def follow(self, browser_ws: str) -> asyncio.Task:
        """Follow a browser that just started. The returned task ends when the browser is gone."""
        self._clear()
        ws = await connect(browser_ws, max_size=None, compression=None, ping_interval=None, proxy=None)
        self.link = Link(ws, self._event)
        self.reader = asyncio.create_task(self._follow_until_gone(ws))
        v = await self.link.call("Browser.getVersion")
        self.version = {
            "Browser": v.get("product", ""),
            "Protocol-Version": v.get("protocolVersion", "1.3"),
            "V8-Version": v.get("jsVersion", ""),
        }
        await self.link.call("Target.setDiscoverTargets", {"discover": True})
        if self.downloads:
            self.downloads.mkdir(mode=0o700, parents=True, exist_ok=True)
            await self.link.call(
                "Browser.setDownloadBehavior",
                {"behavior": "allowAndName", "downloadPath": str(self.downloads), "eventsEnabled": True},
            )
        # Tabs an earlier run left (the browser opens them again): one empty tab stays, it keeps the browser open.
        old = [
            t["targetId"]
            for t in (await self.link.call("Target.getTargets"))["targetInfos"]
            if t["type"] == "page"
        ]
        first = {"url": "about:blank"}
        if self.own_window:  # started with no window: this one opens minimised, behind the person's programs
            first |= BEHIND
        keep = (await self.link.call("Target.createTarget", first))["targetId"]
        self.context = (await self.link.call("Target.getTargetInfo", {"targetId": keep}))["targetInfo"].get(
            "browserContextId", ""
        )
        for t in old:
            with contextlib.suppress(Refuse):
                await self.link.call("Target.closeTarget", {"targetId": t})
        return self.reader

    async def _follow_until_gone(self, ws) -> None:
        try:
            await self.link.read()
        finally:
            await ws.close()
            for c in list(
                self.clients
            ):  # a client must not wait on a browser that is gone: it connects again
                self._spawn(c.ws.close(1001, "The browser ended. Connect again."))
            self.infos, self.owner = {}, {}

    async def _event(self, m: dict) -> None:
        method, params = m.get("method", ""), m.get("params") or {}
        if film := self.films.get(m.get("sessionId") or ""):
            film(method, params)
            return
        if method == "Browser.downloadWillBegin":
            frame = str(params.get("frameId") or "")
            self.coming[str(params.get("guid") or "")] = (
                "" if frame in self.persons else self.was.get(frame, ""),
                str(params.get("suggestedFilename") or ""),
                str(params.get("url") or ""),
            )
        elif method == "Browser.downloadProgress":
            guid, state = str(params.get("guid") or ""), params.get("state")
            if state in ("completed", "canceled") and guid in self.coming:
                ticket, name, url = self.coming.pop(guid)
                if state == "completed" and self.downloads and guid and Path(guid).name == guid:
                    self._spawn(asyncio.to_thread(self.downloaded, ticket, self.downloads / guid, name, url))
        elif method == "Target.targetDestroyed":
            tid = params.get("targetId", "")
            self.infos.pop(tid, None)
            self.hosts.pop(tid, None)
            self.used_tabs.pop(tid, None)
            ticket = self.owner.pop(tid, None)
            if ticket:
                for c in self._discovering(ticket):
                    self._spawn(c.event(method, params))
            if self.theirs and tid in self.persons and not self.persons & self.infos.keys():
                self._spawn(self._open_window("about:blank"))  # never leave the person on a helper's page
        elif method in ("Target.targetCreated", "Target.targetInfoChanged"):
            info = params["targetInfo"]
            if info.get("type") != "page":
                return
            tid = info["targetId"]
            before = self.infos.get(tid, {})
            self.infos[tid] = info
            if (before.get("url"), before.get("title")) != (info.get("url"), info.get("title")):
                self.touched(tid)  # not when somebody only attached to it
            self.visited(str(info.get("url") or ""))
            ticket = self.owner.get(tid)
            if not ticket:
                opener = info.get("openerId") or ""
                new = method == "Target.targetCreated"
                if new and self.theirs and opener and opener not in self.persons:
                    # a helper's page opened it over the person's: never where they type a password. What it opens
                    # itself has an opener that is not the person's either, so it closes too.
                    self._spawn(self._reject(tid))
                elif new and (self.theirs or opener in self.persons):
                    if self.theirs and opener in self.persons:
                        self.followed.append(tid)
                    self.persons.add(tid)
                    if not self.theirs:  # opened by a page that was just closed
                        self._spawn(self._close(tid))
                elif tid not in self.persons and self.owner.get(opener):
                    self.claim(tid, self.owner[opener])
                return
            self._log_host(tid, ticket)
            for c in self._discovering(ticket):
                self._spawn(c.event(method, params))

    async def pages_blocked(self) -> bool:
        """Files and settings pages really do not open in this browser (realbrowser.BLOCKED; another Chromium may read
        its settings differently). False also when it cannot tell."""
        try:
            return await self._blocks("file:///") and await self._blocks("chrome://version/")
        except (Refuse, TimeoutError, ConnectionClosed, KeyError):
            return False

    async def _blocks(self, url: str) -> bool:
        """In a tab of its own each: Chromium 156 crashes when a tab that was just refused one page is sent on to a
        chrome:// page in the same moment (measured)."""
        tid = (await self.link.call("Target.createTarget", {"url": "about:blank", "background": True}))[
            "targetId"
        ]
        try:
            sid = (await self.link.call("Target.attachToTarget", {"targetId": tid, "flatten": True}))[
                "sessionId"
            ]
            went = await self.link.call("Page.navigate", {"url": url}, sid)
            return went.get("errorText") == "net::ERR_BLOCKED_BY_ADMINISTRATOR"
        finally:
            with contextlib.suppress(Refuse, TimeoutError, ConnectionClosed):
                await self.link.call("Target.closeTarget", {"targetId": tid})

    def _discovering(self, ticket: str) -> list[Client]:
        return [c for c in self.clients if c.ticket == ticket and c.discover]

    def _log_host(self, tid: str, ticket: str) -> None:
        with contextlib.suppress(ValueError):
            u = urlsplit(self.infos[tid].get("url") or "")
            if u.scheme in ("http", "https") and u.hostname and self.hosts.get(tid) != u.hostname:
                self.hosts[tid] = u.hostname
                self.opened(ticket, u.hostname)

    def _spawn(self, work) -> None:
        t = asyncio.ensure_future(work)
        self.tasks.add(t)
        t.add_done_callback(self._done)

    def _done(self, t: asyncio.Task) -> None:
        self.tasks.discard(t)
        if not t.cancelled():
            t.exception()  # a client that left meanwhile is no fault

    def claim(self, tid: str, ticket: str) -> None:
        """The tab is this ticket's from now on, and so is every tab it opened before anyone knew that."""
        self.owner[tid] = self.was[tid] = ticket
        self.touched(tid)
        if self.theirs:  # a helper's tab that came late: never the person's, never left over their page
            self.persons.discard(tid)
            self._spawn(self._reject(tid))
        if tid in self.infos:
            self._log_host(tid, ticket)
        for c in list(self.clients):
            if c.ticket == ticket:
                if c.discover and tid in self.infos:
                    self._spawn(c.event("Target.targetCreated", {"targetInfo": self.infos[tid]}))
                if c.auto:
                    self._spawn(c.auto_attach(tid))
        for other, info in list(self.infos.items()):
            if info.get("openerId") == tid and other not in self.owner and other not in self.persons:
                self.claim(other, ticket)

    def touched(self, tid: str) -> None:
        self.used_tabs[tid] = next(self.numbers)

    def front(self, ticket: str = "") -> str:
        """The tab the live view shows: the one of this ticket's (or, without one, of any ticket's) where something
        happened last. Never a tab no ticket owns: those are the person's and the blank one."""
        tabs = [
            t
            for t, k in self.owner.items()
            if t in self.infos and t not in self.persons and (not ticket or k == ticket)
        ]
        return max(tabs, key=lambda t: self.used_tabs.get(t, 0), default="")

    def tabs_of(self, ticket: str) -> list[str]:
        return [t for t, k in self.owner.items() if k == ticket and t in self.infos]

    def _full(self) -> bool:
        return sum(1 for t in self.owner if t in self.infos) + self.opening >= MAX_TABS

    async def new_tab(self, ticket: str, params: dict) -> str:
        if self._full() and self.room:
            await self.room()  # tabs of runs that have ended go first; a live run's tab never
        if self._full():
            raise Refuse(
                f"The browser has {MAX_TABS} tabs open, the most it may have. Close one you no longer need."
            )
        # to its end also when the helper goes meanwhile: a tab nobody claimed would look like the person's own
        made = asyncio.ensure_future(self._make_tab(ticket, params))
        self.tasks.add(made)
        made.add_done_callback(self._done)
        return await asyncio.shield(made)

    def _behind(self) -> dict:
        """A tab behind the others. On a Mac whose window the person closed, the next window is minimised too."""
        return BEHIND if self.own_window and not self.infos else {"background": True}

    async def _make_tab(self, ticket: str, params: dict) -> str:
        # Always a tab behind the others, never a window: a normal new tab brings a Mac's browser to the front
        # (spike ORCH-4533).
        asked = {k: v for k, v in params.items() if k in ("url", "width", "height")}
        asked |= self._behind()
        self.opening += 1
        try:
            made = await self.link.call("Target.createTarget", asked)
            tid = made["targetId"]
            if tid not in self.infos:
                info = (await self.link.call("Target.getTargetInfo", {"targetId": tid}))["targetInfo"]
                self.infos.setdefault(tid, info)
            self.claim(tid, ticket)
        finally:
            self.opening -= 1
        return tid

    # ------------------------------------------------------------------ a person has the browser (hold.py)

    @property
    def held(self) -> bool:
        return not self.free.is_set()

    async def hold(self) -> None:
        """No helper reaches the browser when this returns. What a helper has under way gets a moment to finish.
        What opens from now on is the person's."""
        self.waited = set()
        self.persons, self.theirs, self.followed = set(), False, []
        await self.shut()
        self.theirs = True

    async def shut(self) -> None:
        """The helpers' connections end and no new one gets in until release()."""
        self.free.clear()
        self.waited |= {c.ticket for c in self.clients}
        deadline = asyncio.get_running_loop().time() + FINISH_SECONDS
        while any(c.link and c.link.waiting for c in self.clients) and (
            asyncio.get_running_loop().time() < deadline
        ):
            await asyncio.sleep(0.05)
        gone = list(self.clients)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(3):
                await asyncio.gather(*(c.ws.close(1013, HELD) for c in gone), return_exceptions=True)
        # its own connection to the browser ends with it, also when the program does not answer
        for c in gone:
            c.task.cancel()
        await asyncio.gather(*(c.task for c in gone), return_exceptions=True)
        deadline = asyncio.get_running_loop().time() + OPENING_SECONDS
        while self.opening and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)
        if self.opening:  # a helper's tab is still on its way: it could open over the person's page
            raise TimeoutError

    def release(self) -> None:
        self.theirs = False
        self.free.set()

    async def persons_window(self, prefer: str = "", ticket: str = "") -> None:
        """The address in front, opened afresh in a window of the person's own, on top of the helpers'. Their
        pages stay as they are underneath, without a way in. On a Mac the window stays minimised (the person uses it in
        the dashboard), and "in front" is what their view showed: the asking ticket's tab used last."""
        url = ""
        # only a tab of the asking ticket: the tab's id comes from a file a helper writes
        asked = str(self.infos.get(prefer, {}).get("url") or "") if self.owner.get(prefer) == ticket else ""
        if self.own_window:  # minimised windows: none "shows"
            url = str(self.infos.get(self.front(ticket) or self.front(), {}).get("url") or "")
            url = url if url.startswith(("http://", "https://")) else ""
        else:
            for tid, info in list(self.infos.items()):
                if str(info.get("url") or "").startswith(("http://", "https://")) and await self._shows(tid):
                    url = info["url"]
        if asked.startswith(("http://", "https://")):
            url = asked
        await self._open_window(url or "about:blank")

    async def _shows(self, tid: str) -> bool:
        try:
            sid = (await self.link.call("Target.attachToTarget", {"targetId": tid, "flatten": True}))[
                "sessionId"
            ]
            try:
                async with asyncio.timeout(2):  # a busy page does not hold the person up
                    got = await self.link.call(
                        "Runtime.evaluate", {"expression": "document.visibilityState"}, sid
                    )
            finally:
                await self.link.call("Target.detachFromTarget", {"sessionId": sid})
            return got["result"].get("value") == "visible"
        except (Refuse, TimeoutError, KeyError):
            return False

    async def _open_window(self, url: str) -> None:
        # a Mac: never over what the person is doing on that computer
        how = {**BEHIND, "width": SCREEN[0], "height": SCREEN[1]} if self.own_window else {"newWindow": True}
        tid = (await self.link.call("Target.createTarget", {"url": url, **how}))["targetId"]
        self.persons.add(tid)
        self.followed.append(tid)
        if self.own_window:
            return
        window = (await self.link.call("Browser.getWindowForTarget", {"targetId": tid}))["windowId"]
        bounds = dict(zip(("left", "top", "width", "height"), (0, 0, *SCREEN), strict=True))
        await self.link.call("Browser.setWindowBounds", {"windowId": window, "bounds": bounds})
        await self.link.call("Target.activateTarget", {"targetId": tid})

    async def _reject(self, tid: str) -> None:
        await self._close(tid)
        await self._person_in_front()

    def persons_tabs(self) -> list[dict]:
        """The person's pages that a Mac's view may show, oldest first."""
        return [self.infos[t] for t in self.followed if t in self.infos and t in self.persons]

    def choose(self, tid: str) -> None:
        """The person picked one of their own pages: it is the one shown."""
        if tid in self.followed and tid in self.persons:
            self.followed.remove(tid)
            self.followed.append(tid)

    async def _person_in_front(self) -> None:
        if self.own_window:  # raising it would take over the Mac's screen; the view follows by itself
            return
        mine = [t for t in self.infos if t in self.persons]
        front = [t for t in mine if await self._shows(t)] or mine[-1:]  # none shows: the newest
        for t in front:
            with contextlib.suppress(Refuse):  # closed by itself meanwhile
                await self.link.call("Target.activateTarget", {"targetId": t})

    async def close_persons(self) -> None:
        self.theirs = (
            False  # what they still open closes too, and no new page takes the place of the last one
        )
        for _ in range(3):  # a closing page may open another
            left = self.persons & self.infos.keys()
            if not left:
                return
            await asyncio.gather(*(self._close(t) for t in left))
            await asyncio.sleep(0.1)

    async def _close(self, tid: str) -> None:
        with contextlib.suppress(Refuse):  # closed by itself meanwhile
            await self.link.call("Target.closeTarget", {"targetId": tid})

    async def drop(self, live: set[str]) -> None:
        """Keys went: a ticket with none left loses its connections and its tabs."""
        if self.held:  # nothing moves under the person's hands; after Give back
            return
        for c in list(self.clients):
            if c.ticket not in live:
                await c.ws.close(1008, "This key has ended.")
        for tid, ticket in list(self.owner.items()):
            if ticket not in live and self.link:
                with contextlib.suppress(Refuse, TimeoutError, ConnectionClosed):
                    await self.link.call("Target.closeTarget", {"targetId": tid})

    # ------------------------------------------------------------------ signed-in sites (ORCH-4537)

    async def cookies(self) -> list[dict]:
        return (await self.link.call("Storage.getCookies"))["cookies"]

    async def forget(self, site: str, origins: list[str]) -> None:
        """Sign out of one site in the running browser: its pages close first (a page could write its sign-in
        back), then its cookies go, also the ones it has inside other sites, and everything it stored.
        origins: the pages of it that were opened here."""
        for tid, info in list(self.infos.items()):
            if signins.site_of(urlsplit(str(info.get("url") or "")).hostname or "") == site:
                await self._close(tid)
        mine = await self._cookies_of(site)
        hosts = {c["domain"].lstrip(".") for c in mine if signins.site_of(c["domain"]) == site}
        every = {*origins, *(f"{s}://{h}" for h in (*hosts, site) for s in ("https", "http"))}
        blank = {"url": "about:blank", **self._behind()}
        tid = (await self.link.call("Target.createTarget", blank))["targetId"]
        try:
            sid = (await self.link.call("Target.attachToTarget", {"targetId": tid, "flatten": True}))[
                "sessionId"
            ]
            for c in mine:
                which = {k: c[k] for k in ("name", "domain", "path", "partitionKey") if k in c}
                await self.link.call("Network.deleteCookies", which, sid)
            for o in sorted(every):
                await self.link.call("Storage.clearDataForOrigin", {"origin": o, "storageTypes": "all"}, sid)
            # a helper's page may have opened the site again meanwhile: what it wrote back goes too
            for c in await self._cookies_of(site):
                which = {k: c[k] for k in ("name", "domain", "path", "partitionKey") if k in c}
                await self.link.call("Network.deleteCookies", which, sid)
            if await self._cookies_of(site):
                raise Refuse(f"{site} is still signed in: a page of it wrote its sign-in back. Try again.")
        finally:
            await self._close(tid)

    async def _cookies_of(self, site: str) -> list[dict]:
        """The site's cookies, also the ones it has inside other sites (and theirs inside it)."""
        out = []
        for c in await self.cookies():
            key = c.get("partitionKey")
            top = key.get("topLevelSite", "") if isinstance(key, dict) else ""
            if site in (signins.site_of(c["domain"]), signins.site_of(urlsplit(top).hostname or "")):
                out.append(c)
        return out

    async def close_browser(self) -> None:
        """The polite end: cookies are written. Its pages go first, so the next start does not open them again."""
        if not self.link:
            return
        # one limit for all of it: a service has 45 s to stop, and a browser that hangs still needs its SIGTERM
        with contextlib.suppress(Refuse, TimeoutError, ConnectionClosed):
            async with asyncio.timeout(CLOSE_SECONDS):
                closes = (self.link.call("Target.closeTarget", {"targetId": t}) for t in list(self.owner))
                await asyncio.gather(*closes, return_exceptions=True)
                await self.link.call("Browser.close")

    # ------------------------------------------------------------------ the helpers' side

    async def listen(self, port: int) -> int:
        """On 127.0.0.1 at this port, or at a free one when it is taken (0: any)."""

        async def at(p: int):
            return await serve(
                self._client,
                "127.0.0.1",
                p,
                process_request=self._request,
                max_size=None,
                compression=None,
                ping_interval=None,
                open_timeout=120,  # a first connection may start the browser
                server_header=None,
            )

        try:
            self.server = await at(port)
        except OSError:
            self.server = await at(0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    def _path(self, path: str) -> tuple[str, str]:
        """(what, key) of a request path; what is "ws", "version", "health" or ""."""
        parts = path.split("?", 1)[0].strip("/").split("/")
        if parts == ["health"]:
            return "health", ""
        if len(parts) == 3 and parts[:2] == ["devtools", "browser"]:
            return "ws", parts[2]
        if len(parts) == 3 and parts[1:] == ["json", "version"]:
            return "version", parts[0]
        return "", ""

    async def _request(self, connection, request) -> Response | None:
        def say(status: HTTPStatus, body, kind: str = "text/plain; charset=utf-8") -> Response:
            raw = body.encode()
            head = Headers({"Content-Type": kind, "Content-Length": str(len(raw)), "Connection": "close"})
            return Response(status.value, status.phrase, head, raw)

        hosts = request.headers.get_all("Host")
        name = hosts[0].rpartition(":")[0] if len(hosts) == 1 else ""
        if request.headers.get_all("Origin") or name not in ("127.0.0.1", "localhost"):
            return say(HTTPStatus.FORBIDDEN, "Not for web pages.\n")
        what, key = self._path(request.path)
        if what == "health":
            return say(HTTPStatus.OK, json.dumps(self.health), "application/json")
        ticket = self.key_ticket(key) if key else None
        if not ticket:
            return say(HTTPStatus.NOT_FOUND, "No such key.\n")
        if self.held:
            self.waited.add(ticket)
            try:
                await asyncio.wait_for(self.free.wait(), WAIT_SECONDS)
            except TimeoutError:
                return say(HTTPStatus.SERVICE_UNAVAILABLE, HELD + "\n")
        self.used()
        try:
            connection.orch = (ticket, await self.browser())
        except Exception as e:  # noqa: BLE001 - the reason goes to the client, the door stays up
            if what != "version":
                return say(HTTPStatus.SERVICE_UNAVAILABLE, f"{e}\n")
            # Playwright drops the body of this request's refusal and shows only "503" (ORCH-6820). It prints
            # the one of the connection itself: send it there, where the browser is tried again.
        if what == "version":
            url = f"ws://127.0.0.1:{self.port}/devtools/browser/{key}"
            return say(
                HTTPStatus.OK, json.dumps({**self.version, "webSocketDebuggerUrl": url}), "application/json"
            )
        return None

    async def _client(self, ws) -> None:
        ticket, browser_ws = ws.orch
        if self.held:  # a person took it while this one was connecting
            self.waited.add(ticket)
            await ws.close(1013, HELD)
            return
        c = Client(self, ws, ticket)
        self.clients.add(c)
        try:
            await c.run(browser_ws)
        except OSError:
            pass  # the browser went away while the client connected: closed below, it connects again
        finally:
            self.clients.discard(c)
            await ws.close(1001, "The browser ended. Connect again.")
