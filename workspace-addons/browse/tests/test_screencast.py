"""A Mac's live view (ORCH-7003): what the browser's own process shows and takes on its socket, and pictures of a real
tab. The socket rules run with a stand-in film; the last tests film the downloaded browser (headless here, so that no
window opens on the machine that runs them)."""

import asyncio
import contextlib
import http.server
import json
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
    """Views as on a Mac; ask(views, filmed) talks to its socket."""

    async def go():
        filmed = []

        async def film(ticket, reader, writer):
            filmed.append(ticket)
            writer.write(struct.pack(">I", 0))
            await writer.drain()
            await reader.read(1)

        def where():
            if not watch:
                raise screen.NoView("No browser is open.")
            return "", tmp_path

        views = screen.Views(tmp_path, where, program=lambda: None, hold=Hold(), film=film)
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
def test_a_watcher_gets_pictures_and_needs_no_screen_program(tmp_path):
    async def ask(views, filmed):
        for asked in ({"mode": "watch", "ticket": "t_abc123"}, {"mode": "watch"}):
            reader, writer, said = await say(views, asked)
            assert said == {"ok": True} and await reader.readexactly(4) == bytes(4)
            writer.close()
        assert filmed == ["t_abc123", ""]

    with_views(tmp_path, ask)


@unix
@pytest.mark.parametrize(
    "asked",
    [
        {"mode": "control", "page": "p", "ticket": "t_abc123", "who": "me", "move": False},
        {"do": "give", "page": "p", "epoch": 0},
        {"do": "stop", "page": "p", "epoch": 0},
        {"mode": "watch", "ticket": 1},
        {"mode": "watch", "ticket": "t_abc123", "more": 1},
    ],
)
def test_nothing_but_watching_is_possible(tmp_path, asked):
    async def ask(views, filmed):
        _reader, writer, said = await say(views, asked)
        assert said["ok"] is False and filmed == [] and views.hold.asked == []
        writer.close()

    with_views(tmp_path, ask)


@unix
def test_without_a_browser_the_reason_comes_back_and_a_fifth_watcher_waits(tmp_path):
    async def none(views, filmed):
        _r, writer, said = await say(views, {"mode": "watch"})
        assert said == {"ok": False, "why": "No browser is open."} and filmed == []
        writer.close()

    async def full(views, _filmed):
        held = [await say(views, {"mode": "watch"}) for _ in range(screen.MAX_VIEWS)]
        _r, writer, said = await say(views, {"mode": "watch"})
        assert said["ok"] is False and "watching already" in said["why"]
        for _reader, w, _said in [*held, (None, writer, None)]:
            w.close()

    with_views(tmp_path, none, watch=False)
    with_views(tmp_path, full)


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
