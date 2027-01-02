"""The signed-in sites and Forget (signins.py, ORCH-4537): the rules without a browser first, then a person's list at
the real one (Linux, a full Chromium; skipped elsewhere)."""

import asyncio
import json
import sqlite3
import time

import pytest
from test_hold import until
from test_real_browser import A, _pw, _Site, folder, real, site, up  # noqa: F401 - fixtures

from orch_browse import cli, realbrowser, screen, shared, signins

# ------------------------------------------------------------------ which sites count


def test_a_site_is_the_whole_site():
    assert signins.site_of("login.Example.com") == signins.site_of(".example.com") == "example.com"
    assert signins.site_of("shop.bbc.co.uk") == "bbc.co.uk"
    assert signins.site_of("anna.github.io") == "anna.github.io"  # never everybody's pages together
    assert signins.site_of("127.0.0.1") == "127.0.0.1" and signins.site_of("localhost") == "localhost"


def test_a_site_counts_when_it_was_opened_and_keeps_a_cookie_pages_cannot_read():
    cookies = [
        (".example.com", True),
        ("tracker.net", True),  # never opened: it only sat inside another page
        ("news.ch", False),  # a cookie the page itself set, as for a cookie banner
    ]
    opened = ["https://www.example.com", "https://news.ch"]
    assert signins.sites(cookies, opened) == ["example.com"]


def test_the_closed_browsers_list_is_read_from_its_files(tmp_path):
    assert signins.from_file(tmp_path) == []  # no browser ran yet
    (tmp_path / "profile" / "Default").mkdir(parents=True)
    db = sqlite3.connect(tmp_path / "profile" / "Default" / "Cookies")
    db.execute("CREATE TABLE cookies (host_key TEXT, is_httponly INTEGER, value TEXT)")
    db.execute("INSERT INTO cookies VALUES ('.example.com', 1, 'secret')")
    db.commit()
    db.close()
    signins.write_visited(tmp_path, ["https://example.com"])
    assert signins.from_file(tmp_path) == ["example.com"]
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("tmp")] == []  # the copy is gone


def test_the_socket_takes_exactly_these_questions_about_signins():
    for ok in ({"do": "signins"}, {"do": "forget-all"}, {"do": "forget", "site": "example.com"}):
        assert screen._asked(json.dumps(ok).encode()) == ok
    for odd in (
        {"do": "forget"},
        {"do": "forget", "site": ""},
        {"do": "forget", "site": 1},
        {"do": "signins", "x": 1},
    ):
        assert screen._asked(json.dumps(odd).encode()) is None


def test_a_helper_lists_signins_but_never_forgets_one(ws, capsys, monkeypatch):
    monkeypatch.setattr(realbrowser, "supported", lambda: True)
    monkeypatch.setattr(shared, "forget", lambda *_a: pytest.fail("never reached"))
    monkeypatch.setattr(shared, "forget_all", lambda *_a: pytest.fail("never reached"))
    monkeypatch.setattr(shared, "signed_in", lambda _r: ["example.com"])
    monkeypatch.setenv("ORCH_RUN", "r1")
    for name in ("example.com", "--all"):
        assert cli.main(["signins", "forget", name]) == 2
        assert "Only a person" in capsys.readouterr().out
    assert cli.main(["signins", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"sites": ["example.com"]}


# ------------------------------------------------------------------ the idle close


def test_the_browser_stays_open_while_a_person_controls_also_with_their_page_away(ws, folder, monkeypatch):  # noqa: F811
    monkeypatch.setattr(shared.realbrowser, "own_window", lambda: False)  # only there it closes by itself
    monkeypatch.setattr(realbrowser, "mac", lambda: False)  # a Mac's window never closes for being idle

    async def go():
        server = shared.Server(ws, folder, service=True)
        closed = []

        async def close(why):
            closed.append(why)

        class Running:
            proc = object()
            display, xauth, headless = "", folder / "x", False

            def running(self):
                return True

        server.browser, server.close_browser, server.idle = Running(), close, 60
        for state in ("person", "paused"):
            server.hold.control.state = state
            server.used_at = time.monotonic() - 100
            await server.tick(1)
            assert closed == [], state
        server.hold.control.state = "helper"
        server.used_at = time.monotonic() - 100
        await server.tick(1)
        assert closed == ["nobody used it for a while"]

    asyncio.run(go())


# ------------------------------------------------------------------ the network's own IPv6 prefix (#6116)


def test_the_networks_prefix_is_read_again_for_a_start_and_while_it_runs(ws, folder, monkeypatch):  # noqa: F811
    first, second = (shared.netcheck.ipaddress.ip_network(f"2001:db8:{n}::/96") for n in (1, 2))
    answers = [[first], None, [second], []]
    monkeypatch.setattr(shared.netcheck, "read_nat64", lambda: answers.pop(0))

    async def go():
        server = shared.Server(ws, folder, service=True)
        seen = []

        class Browser:
            proc, ws_url = None, "ws://x"

            def running(self):
                return self.proc is not None

            def start(self, *_a):
                seen.append(list(server.filter.nat64))
                raise realbrowser.NoBrowser("none here")

            def stop(self):
                pass

        async def nothing(*_a):
            pass

        server.browser, server._after_end, server.state = Browser(), nothing, lambda **_k: None
        try:
            for _ in range(3):  # the first network, a failed lookup, another network
                with pytest.raises(realbrowser.NoBrowser):
                    await server.ensure_browser()
            assert seen == [[first], [first], [second]]
            server.browser.proc, server.close_browser = object(), nothing
            await server.tick(1)
            assert len(answers) == 1, "read a moment ago"
            server.nat64_at -= shared.NAT64_SECONDS + 1
            await server.tick(1)
            await server.nat64_read
            assert server.filter.nat64 == [], "this network has none"
        finally:
            server.filter.stop()

    asyncio.run(go())


# ------------------------------------------------------------------ Forget and the helpers


@pytest.mark.parametrize("control", ["helper", "person"])
def test_no_helper_reaches_the_browser_while_a_site_is_forgotten(ws, folder, control):  # noqa: F811
    async def go():
        server = shared.Server(ws, folder, service=True)
        seen = []

        async def started():
            return ""

        async def forget(site, _origins):  # noqa: F811
            seen.append((site, server.door.free.is_set()))

        class Running:
            def running(self):
                return True

        server.browser, server.ensure_browser, server.door.forget = Running(), started, forget
        server.hold.control.state = control
        if control == "person":
            server.door.free.clear()
        await server.forget("www.example.com")
        assert seen == [("example.com", False)]
        assert server.door.free.is_set() == (control == "helper")  # a person in control keeps them out

    asyncio.run(go())


# ------------------------------------------------------------------ the real browser


@real
def test_forget_takes_one_sites_sign_in_then_all(ws, up, site, monkeypatch):  # noqa: F811
    handler = _Site.do_GET

    def signs_in(self):
        if self.path != "/login":
            return handler(self)
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Set-Cookie", "sid=1; Path=/; Max-Age=86400; HttpOnly")
        self.end_headers()
        self.wfile.write(b"<title>in</title><script>localStorage.setItem('me','1')</script>")

    monkeypatch.setattr(_Site, "do_GET", signs_in)
    other = f"http://127.0.0.1:{site.rsplit(':', 1)[1]}"  # the same server under a second site name

    def look(endpoint, path):
        with _pw() as p:
            page = p.chromium.connect_over_cdp(endpoint).contexts[0].new_page()
            out = []
            for address in (site, other):
                page.goto(address + path)
                out.append(
                    (
                        page.evaluate("localStorage.getItem('me')"),
                        [c["name"] for c in page.context.cookies(address)],
                    )
                )
            return out

    look(up.attach(A), "/login")
    until(lambda: shared.signed_in(up.ws) == ["127.0.0.1", "localhost"], 20)

    assert shared.forget(up.ws, "localhost") == ["127.0.0.1"]
    gone, kept = look(up.attach(A), "/other")
    assert gone == (None, []) and kept == ("1", ["sid"])

    shared.stop(up.ws)  # closed: the list is read from the browser's files
    assert shared.signed_in(up.ws) == ["127.0.0.1"]

    up.attach(A)
    shared.forget_all(up.ws)
    assert not (up.folder / "profile").exists() and shared.signed_in(up.ws) == []
    assert shared.status(up.ws)["browser"] == "closed"
