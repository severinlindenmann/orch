"""The live view (ORCH-7003, Linux too since ORCH-7005): what the browser's own process shows and takes on its socket,
and pictures of a real tab. The socket rules run with a stand-in film; the last tests film the downloaded browser
(headless here, so that no window opens on the machine that runs them; test_screen.py and test_hold.py film the real
one on its own screen)."""

import asyncio
import contextlib
import http.server
import json
import os
import socket
import stat
import struct
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from conftest import browser_ready

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "e2e"))
import headless

from orch_browse import door as g
from orch_browse import realbrowser, screen, screencast

unix = pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets")


def a_door(**more) -> g.Door:
    async def no_browser():
        raise AssertionError("watching never starts the browser")

    return g.Door(lambda _k: None, no_browser, **more)


def tab(door: g.Door, tid: str, ticket: str = "") -> None:
    door.infos[tid] = {"targetId": tid, "type": "page", "url": "about:blank", "title": ""}
    if ticket:
        door.claim(tid, ticket)


def test_only_a_helpers_tab_is_shown_and_the_one_used_last():
    door = a_door(own_window=True)
    tab(door, "the-persons-own")
    assert door.front() == "" and door.front("t_one") == ""
    tab(door, "a", "t_one")
    tab(door, "b", "t_two")
    assert door.front() == "b" and door.front("t_one") == "a" and door.front("t_none") == ""
    door.touched("a")
    assert door.front() == "a"
    door.persons.add("a")
    assert door.front() == "b" and door.front("t_one") == ""


class Hold:
    def __init__(self):
        self.asked = []

    async def answer(self, asked, _stop):
        self.asked.append(asked)
        return {"ok": True, "state": "helper", "epoch": 0}

    async def take(self, *_a):
        raise AssertionError("nobody takes control here")


def with_views(tmp_path, ask, watch=True):
    """ask(views, filmed) talks to the views' socket."""

    async def go():
        filmed = []

        async def film(ticket, reader, writer, may=None):
            assert may is None  # a watcher
            filmed.append(ticket)
            writer.write(struct.pack(">I", 0))
            await writer.drain()
            await reader.read(1)

        def where():
            if not watch:
                raise screen.NoView("No browser is open.")

        views = screen.Views(tmp_path, where, film, hold=Hold())
        await views.listen()
        try:
            await ask(views, filmed)
        finally:
            await views.stop()

    asyncio.run(go())


async def say(views, asked):
    reader, writer = await asyncio.open_unix_connection(str(views.address))
    writer.write(json.dumps(asked).encode() + b"\n")
    async with asyncio.timeout(10):
        return reader, writer, json.loads(await reader.readline())


@unix
def test_a_watcher_gets_pictures(tmp_path):
    async def ask(views, filmed):
        for asked in ({"mode": "watch", "ticket": "t_abc123"}, {"mode": "watch", "ticket": ""}):
            reader, writer, said = await say(views, asked)
            assert said == {"ok": True} and await reader.readexactly(4) == bytes(4)
            writer.close()
        assert filmed == ["t_abc123", ""]

    with_views(tmp_path, ask)


@unix
@pytest.mark.parametrize(
    "asked",
    [
        {"mode": "watch"},
        {"mode": "watch", "ticket": 1},
        {"mode": "watch", "ticket": "t_abc123", "more": 1},
        {"mode": "control"},
        {"mode": "watch", "ticket": "x" * 5000},
        [],
    ],
)
def test_an_unknown_request_shows_nothing(tmp_path, asked):
    async def ask(views, filmed):
        _reader, writer, said = await say(views, asked)
        assert said["ok"] is False and filmed == [] and views.hold.asked == []
        writer.close()

    with_views(tmp_path, ask)


@unix
def test_without_a_browser_the_reason_comes_back_and_a_fifth_watcher_waits(tmp_path):
    async def none(views, filmed):
        _r, writer, said = await say(views, {"mode": "watch", "ticket": ""})
        assert said == {"ok": False, "why": "No browser is open."} and filmed == []
        writer.close()

    async def full(views, _filmed):
        held = [await say(views, {"mode": "watch", "ticket": ""}) for _ in range(screen.MAX_VIEWS)]
        _r, writer, said = await say(views, {"mode": "watch", "ticket": ""})
        assert said["ok"] is False and "watching already" in said["why"]
        for _reader, w, _said in [*held, (None, writer, None)]:
            w.close()

    with_views(tmp_path, none, watch=False)
    with_views(tmp_path, full)


@unix
def test_only_this_user_gets_to_the_view_and_it_ends_with_the_browser(tmp_path, monkeypatch):
    async def ask(views, _filmed):
        assert stat.S_IMODE(views.address.stat().st_mode) == 0o600
        reader, writer, said = await say(views, {"mode": "watch", "ticket": ""})
        assert said == {"ok": True} and await reader.readexactly(4) == bytes(4)
        await views.end_all()
        async with asyncio.timeout(10):
            assert await reader.read(1) == b""
        assert views.open == 0
        writer.close()
        uid = os.getuid()
        monkeypatch.setattr(screen, "_uid", lambda _s: uid + 1)
        _r, writer, said = await say(views, {"mode": "watch", "ticket": ""})
        assert said == {"ok": False, "why": "Not for this user."}
        writer.close()

    with_views(tmp_path, ask)


# ------------------------------------------------------------------ a real tab


real = pytest.mark.skipif(
    sys.platform == "win32" or not browser_ready(), reason="the pinned browser is not downloaded"
)


def _address(port: int) -> str:
    for _ in range(100):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
                return json.load(r)["webSocketDebuggerUrl"]
        except OSError:
            time.sleep(0.1)
    raise AssertionError("the browser did not open its port")


def filmed(then):
    """A headless Chromium with the door following it; then(door, picture) reads what show() sends."""
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as p:
            port = realbrowser.free_port()
            browser = await headless.launch(p.chromium, args=[f"--remote-debugging-port={port}"])
            try:
                address = await asyncio.to_thread(_address, port)
                door = a_door()
                reads = await door.follow(address)
                mine, far = await asyncio.open_unix_connection(sock=(pair := _pair())[0])
                their_reader, their_writer = await asyncio.open_unix_connection(sock=pair[1])

                async def picture():
                    async with asyncio.timeout(20):
                        n = struct.unpack(">I", await their_reader.readexactly(4))[0]
                        return await their_reader.readexactly(n)

                shows = asyncio.create_task(screencast.show(door, "", mine, far))
                try:
                    await then(door, picture, their_writer, shows)
                finally:
                    shows.cancel()
                    await asyncio.gather(shows, return_exceptions=True)
                    far.close()
                    their_writer.close()
                    reads.cancel()
                    await door.link.ws.close()
            finally:
                await browser.close()

    def _pair():
        import socket

        return socket.socketpair()

    asyncio.run(go())


@unix
@real
def test_the_tab_in_use_arrives_as_pictures_and_anything_said_ends_it():
    async def then(door, picture, their_writer, shows):
        assert await picture() == b""  # no helper's tab yet: the blank one is never shown
        page = "data:text/html,<body style='background:rgb(200,0,0)'><h1>hello</h1>"
        tid = await door.new_tab("t_abc123", {"url": page})
        while not (got := await picture()):
            pass
        assert got.startswith(b"\xff\xd8")  # a JPEG
        assert len(door.films) == 1
        await door.link.call("Target.closeTarget", {"targetId": tid})
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(10):
                while await picture():
                    pass
        assert door.films == {}
        their_writer.write(b"x")
        await their_writer.drain()
        async with asyncio.timeout(10):
            await shows

    filmed(then)


class _Red(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        colour = "red" if self.path == "/red" else "blue"
        self.wfile.write(f"<body style='background:{colour}'>".encode())

    def log_message(self, *_a):
        pass


@unix
@real
def test_the_pictures_go_on_when_the_tab_moves_to_another_site():
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Red)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    port = web.server_address[1]

    async def then(door, picture, _writer, _shows):
        assert await picture() == b""
        tid = await door.new_tab("t_abc123", {"url": f"http://127.0.0.1:{port}/red"})
        while not await picture():
            pass
        sid = (await door.link.call("Target.attachToTarget", {"targetId": tid, "flatten": True}))["sessionId"]
        for address in (f"http://localhost:{port}/blue", f"http://127.0.0.1:{port}/red"):
            await door.link.call("Page.navigate", {"url": address}, sid)
            await asyncio.sleep(1)
            while True:  # what came before the move
                try:
                    async with asyncio.timeout(1):
                        await picture()
                except TimeoutError:
                    break
            # a change on the new site still arrives
            await door.link.call(
                "Runtime.evaluate", {"expression": "document.body.style.background='lime'"}, sid
            )
            assert (await picture()).startswith(b"\xff\xd8")

    try:
        filmed(then)
    finally:
        web.shutdown()
        web.server_close()


# ------------------------------------------------------------------ a person in control (ORCH-7004)

FORM = """<body style="margin:0"><input id=a style="position:absolute;left:10px;top:10px;width:200px;height:30px">
<select id=s style="position:absolute;left:10px;top:60px;width:200px;height:30px"><option>Switzerland
<optgroup label=Asia><option>Japan</optgroup></select>
<button id=q onclick="document.title = 'asked ' + confirm('sure?')" style="position:absolute;left:10px;top:160px;width:200px;height:30px">Ask</button>
<a href="{popup}" target=_blank style="position:absolute;left:10px;top:110px;width:200px;height:30px">Other way</a>
<script>s.onchange = () => document.title = 'picked ' + s.value</script>"""


class _Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        other = self.path == "/popup"
        body = "<title>Other</title>other" if other else "<title>Form</title>" + FORM.format(popup="/popup")
        self.wfile.write(body.encode())

    def log_message(self, *_a):
        pass


@unix
@real
def test_in_control_the_person_types_picks_from_a_list_and_is_followed_to_a_new_page():
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{web.server_address[1]}/"

    async def go():
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            port = realbrowser.free_port()
            browser = await headless.launch(p.chromium, args=[f"--remote-debugging-port={port}"])
            try:
                address = await asyncio.to_thread(_address, port)
                door = a_door(own_window=True)
                reads = await door.follow(address)
                helpers = await door.new_tab("t_abc123", {"url": site})
                await asyncio.sleep(2)  # the page loads
                await door.hold()
                await door.persons_window("", "t_abc123")
                (mine,) = door.persons_tabs()
                state = {"may": True}
                here, far = socket.socketpair()
                reader, writer = await asyncio.open_unix_connection(sock=here)
                got, out = await asyncio.open_unix_connection(sock=far)
                shows = asyncio.create_task(
                    screencast.show(door, "t_abc123", reader, writer, lambda: state["may"])
                )
                seen = {"tabs": None, "pick": None, "size": None, "closed": None, "shown": None}

                async def hear():
                    while True:
                        n = struct.unpack(">I", await got.readexactly(4))[0]
                        data = await got.readexactly(n & ~screencast.TEXT)
                        if n & screencast.TEXT:
                            seen.update(json.loads(data))
                        elif data:
                            seen["size"] = _jpeg_size(data)

                hearing = asyncio.create_task(hear())

                def put(at, *events):
                    w, h = seen["size"]
                    out.write(json.dumps({"at": at, "w": w, "h": h, "events": list(events)}).encode() + b"\n")

                async def value(tid, expression):
                    to = {"targetId": tid, "flatten": True}
                    sid = (await door.link.call("Target.attachToTarget", to))["sessionId"]
                    got_ = await door.link.call("Runtime.evaluate", {"expression": expression}, sid)
                    await door.link.call("Target.detachFromTarget", {"sessionId": sid})
                    return got_["result"].get("value")

                def click(x, y, scale):
                    at = {"x": x * scale[0], "y": y * scale[1], "button": "left"}
                    return [{"t": "down", "count": 1, **at}, {"t": "up", **at}]

                try:
                    front = mine["targetId"]
                    await _until(lambda: seen["size"] and seen.get("front") == front)
                    await _until_value(value, front, "document.title", "Form")
                    # only the person's page is named, by its site
                    assert [t["id"] for t in seen["tabs"]] == [front]
                    wide = await value(front, "innerWidth"), await value(front, "innerHeight")
                    scale = seen["size"][0] / wide[0], seen["size"][1] / wide[1]
                    put(front, *click(50, 25, scale))
                    put(front, {"t": "text", "text": "anna"})
                    put("a-tab-from-before", {"t": "text", "text": "NOT"})  # meant for another page: dropped
                    put(front, {"t": "paste", "text": "@example.com"})
                    await _until_value(value, front, "a.value", "anna@example.com")
                    assert await value(helpers, "a.value") == ""  # never the helper's page

                    put(front, *click(50, 75, scale))
                    await _until(lambda: seen["pick"])
                    pick = seen["pick"]
                    assert [(o["label"], o["group"]) for o in pick["options"]] == [
                        ("Switzerland", ""),
                        ("Japan", "Asia"),
                    ]
                    put(front, {"t": "pick", "id": pick["id"], "index": 1})
                    await _until_value(value, front, "document.title", "picked Japan")

                    put(
                        front, *click(50, 175, scale)
                    )  # a pop-up box would freeze the page: closed, with Cancel
                    await _until_value(value, front, "document.title", "asked false")
                    assert seen["closed"] == "dialog" and seen["shown"] == front

                    put(front, *click(50, 125, scale))
                    await _until(lambda: len(seen["tabs"]) == 2 and seen["front"] != front)
                    other = seen["front"]
                    put(other, {"t": "tab", "id": front})
                    await _until(lambda: seen["front"] == front)

                    state["may"] = False  # given back, or somebody else controls
                    put(front, {"t": "text", "text": "late"})
                    async with asyncio.timeout(10):
                        await shows
                    assert await value(front, "a.value") == "anna@example.com" and door.films == {}
                    await door.close_persons()
                    door.release()
                    await _until(lambda: front not in door.infos and other not in door.infos)
                    assert helpers in door.infos
                finally:
                    for t in (shows, hearing, reads):
                        t.cancel()
                    await asyncio.gather(shows, hearing, reads, return_exceptions=True)
                    writer.close()
                    out.close()
                    await door.link.ws.close()
            finally:
                await browser.close()

    asyncio.run(go())


def _jpeg_size(data: bytes) -> tuple[int, int]:
    at = 2
    while at < len(data):
        marker, length = data[at + 1], struct.unpack(">H", data[at + 2 : at + 4])[0]
        if marker in (0xC0, 0xC2):
            h, w = struct.unpack(">HH", data[at + 5 : at + 9])
            return w, h
        at += 2 + length
    raise AssertionError("no size in the picture")


async def _until(what):
    async with asyncio.timeout(15):
        while not what():
            await asyncio.sleep(0.05)


async def _until_value(value, tid, expression, want):
    async with asyncio.timeout(15):
        while await value(tid, expression) != want:
            await asyncio.sleep(0.1)


def test_a_page_cannot_name_itself_or_shape_the_list():
    door = a_door(own_window=True)
    for tid, url, title in (
        ("web", "https://example.com/a", "Sign in"),
        ("blank", "about:blank", "accounts.google.com"),
        ("blob", "blob:https://evil.example/1", "accounts.google.com"),
        ("plain", "http://example.org/", "x"),
    ):
        door.infos[tid] = {"targetId": tid, "url": url, "title": title}
        door.persons.add(tid)
        door.followed.append(tid)
    assert [(t["site"], t["title"]) for t in screencast._tabs(door)["tabs"]] == [
        ("example.com", "Sign in"),
        ("", ""),
        ("", ""),
        ("http://example.org", "x"),
    ]
    assert screencast._list({"options": "x"}) is None and screencast._list(None) is None
    got = screencast._list({"id": 99, "selected": "0", "options": [None, {"label": "a" * 999, "more": 1}]})
    assert got == {"selected": -1, "options": [{"label": "a" * 200, "group": "", "off": False}]}


def test_input_for_a_page_that_was_left_goes_nowhere():
    calls = []

    class Link:
        async def call(self, method, params, sid):
            calls.append((method, sid))
            if method == "DOM.getNodeForLocation":
                film.sid = "the-popup"  # another page comes to the front while the click is looked at
            return {"backendNodeId": 1, "object": {"objectId": "n"}, "result": {"value": None}}

    async def go():
        door = a_door()
        door.link = Link()
        film = screencast._Film(door, asyncio.Event())
        film.tab, film.sid, film.size = "A", "first", (100, 100)
        return door, film

    async def run():
        nonlocal film
        _door, film = await go()
        hands = screencast._Hands(_door, film, lambda: True, asyncio.Event())
        down = {"t": "down", "x": 1, "y": 1, "button": "left", "count": 1}
        await hands.line(json.dumps({"at": "A", "w": 100, "h": 100, "events": [down]}).encode())

    film = None
    asyncio.run(run())
    assert calls == [("DOM.getNodeForLocation", "first")]
