"""The door in front of the workspace's real browser (ORCH-4534), against a stand-in browser: who sees which tab, and
which commands never reach the browser. The same with a real browser: test_real_browser.py."""

import asyncio
import contextlib
import itertools
import json

import pytest
import websockets
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from orch_browse import door as g


class FakeBrowser:
    """Enough of Chromium's debugging protocol: tabs, sessions per connection, events to those who follow."""

    def __init__(self):
        self.tabs = {"old": {"targetId": "old", "type": "page", "url": "https://left.test/", "title": ""}}
        self.n = itertools.count(1)
        self.heard = []  # (session or None, method)
        self.made = []  # the params of every new tab
        self.follow = set()

    async def __aenter__(self):
        self.server = await serve(self.one, "127.0.0.1", 0)
        self.url = f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/raw"
        return self

    async def __aexit__(self, *_):
        self.server.close()

    async def tell(self, method, info):
        for ws in list(self.follow):
            await ws.send(json.dumps({"method": method, "params": info}))

    async def open(self, url, opener=None):
        tid = f"T{next(self.n)}"
        info = {"targetId": tid, "type": "page", "url": url, "title": "", "browserContextId": "CTX"}
        self.tabs[tid] = {**info, **({"openerId": opener} if opener else {})}
        await self.tell("Target.targetCreated", {"targetInfo": self.tabs[tid]})
        return tid

    async def one(self, ws):
        mine = {}
        with contextlib.suppress(websockets.ConnectionClosed):
            async for raw in ws:
                m = json.loads(raw)
                sid, method, p = m.get("sessionId"), m["method"], m["params"]
                self.heard.append((sid, method))
                back = {"id": m["id"], **({"sessionId": sid} if sid else {})}
                res = {}
                if sid and sid not in mine:
                    await ws.send(
                        json.dumps({**back, "error": {"message": "Session with given id not found."}})
                    )
                    continue
                if method == "Target.setDiscoverTargets":
                    self.follow.add(ws)
                elif method == "Target.getTargets":
                    res = {"targetInfos": list(self.tabs.values())}
                elif method == "Target.getTargetInfo":
                    res = {"targetInfo": self.tabs[p.get("targetId") or mine[sid]]}
                elif method == "Target.createTarget":
                    self.made.append(p)
                    res = {"targetId": await self.open(p["url"])}
                elif method == "Target.closeTarget":
                    self.tabs.pop(p["targetId"])
                    await self.tell("Target.targetDestroyed", {"targetId": p["targetId"]})
                    res = {"success": True}
                elif method == "Target.attachToTarget":
                    new = f"S{next(self.n)}"
                    mine[new] = p["targetId"]
                    ev = {
                        "sessionId": new,
                        "targetInfo": self.tabs[p["targetId"]],
                        "waitingForDebugger": False,
                    }
                    await ws.send(json.dumps({"method": "Target.attachedToTarget", "params": ev}))
                    res = {"sessionId": new}
                elif method == "Runtime.evaluate":
                    res = {"result": {"value": mine[sid]}}
                await ws.send(json.dumps({**back, "result": res}))


class Helper:
    def __init__(self, ws):
        self.ws, self.n, self.events = ws, itertools.count(1), []

    async def __call__(self, method, params=None, sid=None):
        n = next(self.n)
        await self.ws.send(
            json.dumps(
                {"id": n, "method": method, "params": params or {}, **({"sessionId": sid} if sid else {})}
            )
        )
        while True:
            m = json.loads(await asyncio.wait_for(self.ws.recv(), 5))
            if m.get("id") == n:
                return m.get("result", m.get("error"))
            self.events.append(m)

    async def hear(self, method):
        while True:
            for i, e in enumerate(self.events):
                if e["method"] == method:
                    return self.events.pop(i)
            self.events.append(json.loads(await asyncio.wait_for(self.ws.recv(), 5)))


@contextlib.asynccontextmanager
async def world(**keys):
    keys = keys or {"ka": "t_aaaaaa", "ka2": "t_aaaaaa", "kb": "t_bbbbbb"}
    async with FakeBrowser() as fake:
        seen = []

        async def browser():
            return fake.url

        door = g.Door(keys.get, browser, opened=lambda t, h: seen.append((t, h)))
        await door.listen(0)
        door.fake, door.seen, door.gone = fake, seen, await door.follow(fake.url)
        async with contextlib.AsyncExitStack() as stack:

            async def helper(key):
                url = f"ws://127.0.0.1:{door.port}/devtools/browser/{key}"
                return Helper(await stack.enter_async_context(connect(url)))

            try:
                yield door, helper
            finally:
                await door.stop()


def run(test):
    """A coroutine test as a plain one (no extra pytest plugin)."""

    def plain(tmp_path):
        args = (tmp_path,) if "tmp_path" in test.__code__.co_varnames[: test.__code__.co_argcount] else ()
        asyncio.run(asyncio.wait_for(test(*args), 40))

    plain.__name__, plain.__doc__ = test.__name__, test.__doc__
    return plain


async def http(port, path, *heads):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    lines = [f"GET {path} HTTP/1.1", *(heads or (f"Host: 127.0.0.1:{port}",)), "", ""]
    w.write("\r\n".join(lines).encode())
    raw = (await asyncio.wait_for(r.read(), 5)).decode()
    w.close()
    return int(raw.split()[1]), raw.partition("\r\n\r\n")[2]


@run
async def test_each_ticket_sees_only_its_own_tabs():
    async with world() as (door, helper):
        a, b = await helper("ka"), await helper("kb")
        await a("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True})
        ta = (await a("Target.createTarget", {"url": "https://a.test/x"}))["targetId"]
        ev = await a.hear("Target.attachedToTarget")
        assert ev["params"]["targetInfo"]["targetId"] == ta and "sessionId" not in ev
        assert (await a("Runtime.evaluate", {}, ev["params"]["sessionId"]))["result"]["value"] == ta

        tb = (await b("Target.createTarget", {"url": "https://b.test/"}))["targetId"]
        assert [t["targetId"] for t in (await a("Target.getTargets"))["targetInfos"]] == [ta]
        assert [t["targetId"] for t in (await b("Target.getTargets"))["targetInfos"]] == [tb]
        for method in ("attachToTarget", "closeTarget", "activateTarget", "getTargetInfo"):
            no = await b(f"Target.{method}", {"targetId": ta, "flatten": True})
            assert no["message"] == g.NOT_YOURS, method
        assert ta in door.fake.tabs
        # another connection's session is no way in either
        assert "not found" in (await b("Runtime.evaluate", {}, ev["params"]["sessionId"]))["message"]
        assert door.seen == [("t_aaaaaa", "a.test"), ("t_bbbbbb", "b.test")]


@run
async def test_the_same_rules_hold_on_a_page_session():
    """The browser itself answers Target.* and Browser.* there with every ticket's tabs."""
    async with world() as (door, helper):
        a, b = await helper("ka"), await helper("kb")
        ta = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        tb = (await b("Target.createTarget", {"url": "about:blank"}))["targetId"]
        sid = (await a("Target.attachToTarget", {"targetId": ta, "flatten": True}))["sessionId"]
        assert [t["targetId"] for t in (await a("Target.getTargets", {}, sid))["targetInfos"]] == [ta]
        assert (await a("Target.closeTarget", {"targetId": tb}, sid))["message"] == g.NOT_YOURS
        for bad in (
            "Target.exposeDevToolsProtocol",
            "SystemInfo.getProcessInfo",
            "Tethering.bind",
            "Browser.crash",
        ):
            assert "not available" in (await a(bad, {}, sid))["message"], bad
            assert "not available" in (await a(bad))["message"], bad
            assert bad not in [m for _, m in door.fake.heard]


@run
async def test_what_a_page_opens_belongs_to_its_ticket():
    async with world() as (door, helper):
        a, a2, b = await helper("ka"), await helper("ka2"), await helper("kb")
        for h in (a, a2, b):
            await h("Target.setAutoAttach", {"autoAttach": True, "flatten": True})
        ta = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        assert (await a2.hear("Target.attachedToTarget"))["params"]["targetInfo"]["targetId"] == ta
        await a.hear("Target.attachedToTarget")
        pop = await door.fake.open("https://pop.test/", opener=ta)
        deep = await door.fake.open("https://deep.test/", opener=pop)
        got = {
            (await a.hear("Target.attachedToTarget"))["params"]["targetInfo"]["targetId"] for _ in range(2)
        }
        assert got == {pop, deep}
        assert (await b("Target.getTargets"))["targetInfos"] == []
        assert not [e for e in b.events if e["method"] == "Target.attachedToTarget"]
        # the person's own tab is nobody's
        mine = await door.fake.open("https://person.test/")
        assert mine not in [t["targetId"] for t in (await a("Target.getTargets"))["targetInfos"]]


@run
async def test_a_popup_from_a_tab_that_is_not_claimed_yet_is_claimed_with_it():
    async with world() as (door, _):
        first = await door.fake.open("https://a.test/")
        pop = await door.fake.open("https://pop.test/", opener=first)
        while pop not in door.infos:
            await asyncio.sleep(0.01)
        door.claim(first, "t_aaaaaa")
        assert door.owner[pop] == "t_aaaaaa"


@run
async def test_nothing_logs_everyone_out_or_changes_the_whole_browser():
    async with world() as (door, helper):
        a = await helper("ka")
        t = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        sid = (await a("Target.attachToTarget", {"targetId": t, "flatten": True}))["sessionId"]
        for bad in g.WIPES:
            assert (await a(bad, {}, sid))["message"] == g.WIPE_TEXT
            assert (await a(bad))["message"] == g.WIPE_TEXT
        for quiet in g.ANSWERED:
            assert await a(quiet) == {} and await a(quiet, {}, sid) == {}
        for grant in ("Browser.grantPermissions", "Browser.setPermission"):
            assert "Name the site" in (await a(grant))["message"]
            assert await a(grant, {"origin": "https://a.test"}) == {}
        assert "one shared set" in (await a("Target.createBrowserContext"))["message"]
        heard = {m for _, m in door.fake.heard}
        assert not heard & (g.WIPES | g.ANSWERED | {"Target.createBrowserContext", "Target.setAutoAttach"})


@run
async def test_only_web_pages_open():
    async with world() as (_, helper):
        a = await helper("ka")
        t = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        sid = (await a("Target.attachToTarget", {"targetId": t, "flatten": True}))["sessionId"]
        for url in (
            "chrome://inspect",
            " CHROME://settings",
            "devtools://x",
            "file:///etc/passwd",
            "view-source:http://a",
        ):
            assert "Only web pages" in (await a("Target.createTarget", {"url": url}))["message"], url
            assert "Only web pages" in (await a("Page.navigate", {"url": url}, sid))["message"], url
        for url in ("http://localhost:3000/", "https://a.test", "about:blank", "data:text/html,hi"):
            assert await a("Page.navigate", {"url": url}, sid) == {}


@run
async def test_a_browser_session_of_playwright_is_answered_here():
    """Playwright's new_cdp_session: a session on the browser, then the page attached from it."""
    async with world() as (door, helper):
        a = await helper("ka")
        await a("Target.setAutoAttach", {"autoAttach": True, "flatten": True})
        t = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        await a.hear("Target.attachedToTarget")
        top = (await a("Target.attachToBrowserTarget"))["sessionId"]
        sid = (await a("Target.attachToTarget", {"targetId": t, "flatten": True}, top))["sessionId"]
        ev = await a.hear("Target.attachedToTarget")
        assert ev["sessionId"] == top and ev["params"]["sessionId"] == sid  # else it looks like a second page
        assert (await a("Runtime.evaluate", {}, sid))["result"]["value"] == t
        assert (await a("Target.detachFromTarget", {"sessionId": sid}, top)) == {}
        assert (await a("Target.detachFromTarget", {"sessionId": top})) == {}
        assert "Target.attachToBrowserTarget" not in [m for _, m in door.fake.heard]


@run
async def test_the_most_tabs_and_the_tabs_of_a_ticket_without_a_key():
    async with world() as (door, helper):
        a, b = await helper("ka"), await helper("kb")
        made = await asyncio.gather(
            *(door.new_tab("t_aaaaaa", {"url": "about:blank"}) for _ in range(g.MAX_TABS - 1))
        )
        await b("Target.createTarget", {"url": "about:blank"})
        assert "tabs open" in (await b("Target.createTarget", {"url": "about:blank"}))["message"]
        await door.drop({"t_bbbbbb"})
        with pytest.raises(websockets.ConnectionClosed):
            await a("Target.getTargets")
        assert not set(made) & set(door.fake.tabs)
        while door.tabs_of("t_aaaaaa"):
            await asyncio.sleep(0.01)
        assert "targetId" in await b("Target.createTarget", {"url": "about:blank"})


@run
async def test_keys_and_web_pages_at_the_door():
    async with world() as (door, _):
        p = door.port
        code, body = await http(p, "/ka/json/version/")
        doc = json.loads(body)
        assert code == 200 and doc["webSocketDebuggerUrl"] == f"ws://127.0.0.1:{p}/devtools/browser/ka"
        assert "/raw" not in body  # never the private address
        for path in (
            "/",
            "/json/version",
            "/json/list",
            "/ka/json/list",
            "/nope/json/version",
            "/devtools/browser/x",
        ):
            assert (await http(p, path))[0] == 404, path
        for heads in (
            (f"Host: 127.0.0.1:{p}", "Origin: https://evil.test"),
            (f"Host: evil.test:{p}",),  # a name that was pointed at this computer
        ):
            assert (await http(p, "/ka/json/version", *heads))[0] == 403


@run
async def test_a_browser_that_ends_lets_its_helpers_go():
    async with world() as (door, helper):
        a = await helper("ka")
        await a("Target.createTarget", {"url": "about:blank"})
        for ws in list(door.fake.follow):
            await ws.close()
        await asyncio.wait_for(door.gone, 5)
        with pytest.raises(websockets.ConnectionClosed):
            while True:
                await asyncio.wait_for(a.ws.recv(), 5)
        assert not door.owner and not door.infos


@run
async def test_what_an_earlier_run_left_open_is_closed_at_the_start():
    async with world() as (door, _):
        assert (
            "old" not in door.fake.tabs and len(door.fake.tabs) == 1
        )  # one empty tab keeps the browser open
        assert not door.owner


@run
async def test_a_helpers_new_tab_is_always_a_background_tab():
    async with world() as (door, helper):
        a = await helper("ka")
        await a("Target.createTarget", {"url": "about:blank", "newWindow": True, "background": False})
        assert door.fake.made[-1] == {"url": "about:blank", "background": True}


@run
async def test_ended_runs_tabs_make_room_before_a_new_tab_is_refused():
    async with world() as (door, helper):
        a, b = await helper("ka"), await helper("kb")
        first = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        for _ in range(g.MAX_TABS - 1):
            await door.new_tab("t_aaaaaa", {"url": "about:blank"})

        async def room():
            await door.fake.tell("Target.targetDestroyed", {"targetId": first})
            while first in door.infos:
                await asyncio.sleep(0.01)

        door.room = room
        assert "targetId" in await b("Target.createTarget", {"url": "about:blank"})
        assert "tabs open" in (await b("Target.createTarget", {"url": "about:blank"}))["message"]


@run
async def test_a_download_is_filed_for_the_ticket_whose_tab_started_it(tmp_path):
    async with world() as (door, helper):
        got = []
        door.downloads, door.downloaded = tmp_path, lambda t, f, n, u: got.append((t, f.name, n, u))
        a = await helper("ka")
        tab = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        for guid, frame in (("g1", tab), ("g2", "someone")):
            began = {"frameId": frame, "guid": guid, "url": "https://a.test/f", "suggestedFilename": "f.txt"}
            await door.fake.tell("Browser.downloadWillBegin", began)
            await door.fake.tell("Browser.downloadProgress", {"guid": guid, "state": "completed"})
        while len(got) < 2:
            await asyncio.sleep(0.01)
        assert sorted(got) == [
            ("", "g2", "f.txt", "https://a.test/f"),
            ("t_aaaaaa", "g1", "f.txt", "https://a.test/f"),
        ]


@run
async def test_a_file_that_never_goes_to_a_site_is_refused_at_the_door():
    async with world() as (door, helper):

        def uploadable(name):
            if "secrets" in name:
                raise ValueError("never uploaded")
            return name

        door.uploadable = uploadable
        a = await helper("ka")
        tab = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        sid = (await a("Target.attachToTarget", {"targetId": tab, "flatten": True}))["sessionId"]
        no = await a("DOM.setFileInputFiles", {"files": ["/x/ok", "/x/.orch/secrets/k"]}, sid)
        assert no["message"] == "never uploaded"
        drag = {"type": "drop", "x": 1, "y": 1, "data": {"files": ["/x/.orch/secrets/k"], "items": []}}
        assert (await a("Input.dispatchDragEvent", drag, sid))["message"] == "never uploaded"
        assert not {(sid, "DOM.setFileInputFiles"), (sid, "Input.dispatchDragEvent")} & set(door.fake.heard)


@run
async def test_a_tab_is_filmed_while_its_picture_is_taken_and_the_helper_never_hears_of_it():
    async with world() as (door, helper):
        a = await helper("ka")
        tab = (await a("Target.createTarget", {"url": "about:blank"}))["targetId"]
        sid = (await a("Target.attachToTarget", {"targetId": tab, "flatten": True}))["sessionId"]
        door.fake.heard.clear()
        a.events.clear()
        await a("Page.captureScreenshot", {}, sid)
        await a("Runtime.evaluate", {"expression": "1"}, sid)  # by now the film is over
        heard = [h for h in door.fake.heard if h[1] != "Runtime.evaluate"]
        film = heard[1][0]
        assert film not in (None, sid)
        assert heard == [
            (None, "Target.attachToTarget"),
            (film, "Page.startScreencast"),
            (sid, "Page.captureScreenshot"),
            (None, "Target.detachFromTarget"),
        ]
        assert a.events == []


def test_the_browser_tools_hear_why_the_browser_cannot_start():
    """Playwright drops the body of the first request's 503 and shows only the number (ORCH-6820): the reason
    goes with the connection itself, whose refusal it prints. A real Playwright, no browser."""
    from playwright.async_api import Error, async_playwright

    why = "This Linux does not let the browser protect itself. Run: sudo apparmor_parser -r x"

    async def browser():
        raise RuntimeError(why)

    async def main():
        door = g.Door({"k1": "t_one"}.get, browser)
        await door.listen(0)
        try:
            async with async_playwright() as p:
                with pytest.raises(Error) as e:
                    await p.chromium.connect_over_cdp(f"http://127.0.0.1:{door.port}/k1", timeout=20_000)
            assert why in str(e.value)
        finally:
            await door.stop()

    asyncio.run(main())
