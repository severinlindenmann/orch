"""The workspace's one browser over the dashboard's sign-in (screenview.py, ORCH-4536 c4). A stand-in for the browser's
private socket; the real one is tested in the browse add-on (test_screen.py, test_hold.py)."""

import base64
import http.client
import json
import socket
import struct
import time
import types

import pytest

from orch_dashboard import browseview, screenview

from .test_browseview import Person, get, post, server, ws  # noqa: F401 - fixtures

COOKIE = {"Cookie": "orch_test=one"}
PASS, INPUT, ACT = (f"/api/browse/screen/{x}" for x in ("pass", "input", "act"))


class Refused(Exception):
    pass


@pytest.fixture(autouse=True)
def _as_on_linux(monkeypatch):
    """The VNC view; the Mac's rules have tests of their own below."""
    monkeypatch.setattr(screenview, "filmed", lambda: False)


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(screenview, "filmed", lambda: True)


@pytest.fixture
def screen(monkeypatch):
    """What the browse add-on's own modules answer; .far is the browser's end of the newest view."""
    fake = types.SimpleNamespace(
        far=None, asked=[], opened=[], tickets=[], why="", state={"state": "helper", "epoch": 3}
    )

    def connect(_root, control=None, gone=None, ticket=None):
        fake.tickets.append(ticket)
        if fake.why:
            raise Refused(fake.why)
        fake.opened.append(control)
        mine, fake.far = socket.socketpair()
        fake.far.settimeout(5)
        return mine

    def ask(_root, do, page="", epoch=0):
        fake.asked.append((do, page, epoch))
        return {**fake.state, "mine": False}

    parts = {
        "screen": types.SimpleNamespace(connect=connect, ask=ask),
        "shared": types.SimpleNamespace(Refused=Refused, home=lambda r: r, asks=lambda _f: {}),
    }
    monkeypatch.setattr(browseview, "_part", parts.get)
    monkeypatch.setattr(
        browseview, "_ticket_status", lambda _r, t: "active" if t == "t_abc123" else "missing"
    )
    monkeypatch.setattr(
        "orch_dashboard.server.Handler._browser_tag", lambda self: self.headers.get("Cookie") or ""
    )
    return fake


def new_pass(port, mode="watch", cookie=COOKIE, **more):
    code, text = post(port, PASS, {"mode": mode, "ticket": "t_abc123", "move": False, **more}, extra=cookie)
    assert code == 200, text
    return json.loads(text)["pass"]


class View:
    def __init__(self, port, given, headers=COOKIE, secret="secret"):
        self.c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": f"127.0.0.1:{port}", "X-Orch-Page": secret, "X-Orch-Pass": given, **headers}
        self.c.request("GET", "/api/browse/screen/stream", headers=h)
        self.r = self.c.getresponse()
        self.status = self.r.status

    def part(self):
        kind, n = struct.unpack(">BI", self.r.read(5))
        data = self.r.read(n)
        return json.loads(data) if kind == 1 else data

    def until(self, kind):
        while not (isinstance(p := self.part(), dict) and p["type"] == kind):
            pass
        return p


def say(port, view, n, data=b"", **kw):
    return post(
        port, INPUT, {"stream": view, "n": n, "data": base64.b64encode(data).decode()}, extra=COOKIE, **kw
    )[0]


def test_a_view_carries_pictures_down_and_the_viewers_bytes_up_in_order(server, screen):  # noqa: F811
    port = server()
    v = View(port, new_pass(port))
    hello = v.part()
    assert hello["mode"] == "watch" and screen.opened == [None]
    assert v.until("control")["state"] == "helper"
    screen.far.sendall(b"picture")
    assert v.part() == b"picture"
    assert say(port, hello["stream"], 0, b"one") == 204 and say(port, hello["stream"], 1, b"two") == 204
    assert screen.far.recv(6, socket.MSG_WAITALL) == b"onetwo"
    assert say(port, hello["stream"], 5, b"late") == 409  # a gap ends the view, nothing of it arrives
    assert v.until("end")
    assert screen.far.recv(100) == b""


def test_a_pass_works_once_for_its_own_sign_in_and_not_for_long(server, screen, monkeypatch):  # noqa: F811
    port = server()
    given = new_pass(port)
    assert View(port, given).status == 200
    assert View(port, given).status == 403
    given = new_pass(port)
    assert View(port, given, {"Cookie": "orch_test=another"}).status == 403
    assert View(port, given).status == 403  # another sign-in's try used it up
    given = new_pass(port)
    now = time.monotonic()
    monkeypatch.setattr(screenview.time, "monotonic", lambda: now + 31)
    assert View(port, given).status == 403
    assert View(port, "").status == 403


def test_the_server_keeps_the_mode_and_who_it_is(server, screen):  # noqa: F811
    port = server()
    v = View(port, new_pass(port, "control", move=True), {**COOKIE, "X-Mode": "watch"})
    hello = v.part()
    assert hello["mode"] == "control"
    (asked,) = screen.opened
    assert asked["page"] == hello["stream"] and asked["ticket"] == "t_abc123" and asked["move"] is True
    assert asked["who"] and not asked["who"].startswith("human:")
    assert say(port, hello["stream"], 0) == 204
    assert ("renew", hello["stream"], 3) in screen.asked  # still here: the lease goes on
    assert post(port, ACT, {"stream": hello["stream"], "action": "give", "epoch": 3}, extra=COOKIE)[0] == 200
    assert screen.asked[-1][:2] == ("give", hello["stream"]) or ("give", hello["stream"], 3) in screen.asked
    another = {"Cookie": "orch_test=another"}
    assert post(port, ACT, {"stream": hello["stream"], "action": "stop", "epoch": 3}, extra=another)[0] == 409
    assert post(port, INPUT, {"stream": hello["stream"], "n": 1, "data": ""}, extra=another)[0] == 409
    assert post(port, ACT, {"stream": hello["stream"], "action": "type", "epoch": 3}, extra=COOKIE)[0] == 400


def test_an_open_view_ends_with_the_sign_in(server, screen, monkeypatch):  # noqa: F811
    monkeypatch.setattr(screenview, "SIGNIN_SECONDS", 0.2)
    monkeypatch.setattr(screenview, "LOOK_SECONDS", 0.1)
    who = Person()
    port = server(who)
    v = View(port, new_pass(port))
    stream = v.part()["stream"]
    who.ok = False
    assert v.until("end")["why"] == "You are signed out."
    assert screen.far.recv(1) == b"" and say(port, stream, 0) in (401, 403)


@pytest.mark.parametrize("path", [PASS, INPUT, ACT])
def test_every_step_needs_the_fence_the_session_and_exact_fields(server, screen, path):  # noqa: F811
    port = server()
    body = {
        PASS: {"mode": "watch", "ticket": "", "move": False},
        INPUT: {"stream": "x", "n": 0, "data": ""},
        ACT: {"stream": "x", "action": "give", "epoch": 0},
    }[path]
    assert post(port, path, body, origin="http://evil.example", extra=COOKIE)[0] == 403
    assert post(port, path, body, secret="wrong", extra=COOKIE)[0] == 403
    assert post(port, path, {**body, "mode2": 1}, extra=COOKIE)[0] == 400
    assert post(port, path, body, extra={**COOKIE, "Content-Type": "text/plain"})[0] in (400, 415)
    assert post(port, path, None, raw=b"[" * 5000, extra=COOKIE)[0] == 400


def test_the_stream_needs_the_page_key_and_its_own_origin(server, screen):  # noqa: F811
    port = server()
    assert View(port, new_pass(port), secret="wrong").status == 403
    assert View(port, new_pass(port), {**COOKIE, "Origin": "http://evil.example"}).status == 403
    assert get(port, "/api/browse/screen/stream?pass=" + new_pass(port), COOKIE)[0] == 403
    assert screen.opened == []


@pytest.mark.parametrize("path", [PASS, INPUT, ACT, "stream"])
def test_only_the_owner_watches_or_controls(server, screen, monkeypatch, path):  # noqa: F811
    port = server()
    given = new_pass(port)
    monkeypatch.setattr("orch_dashboard.server.Handler._other_person", lambda _s: True)
    if path == "stream":
        assert View(port, given).status == 403
    else:
        assert post(port, path, {}, extra=COOKIE)[0] == 403


def test_no_add_on_page_reaches_it():
    from orch_dashboard import framepass

    assert not [p for p in framepass.ALL_ROOT_PATHS if "screen" in p]


def test_a_refusal_comes_back_in_plain_words(server, screen):  # noqa: F811
    port = server()
    screen.why = "You have control on another page."
    v = View(port, new_pass(port, "control"))
    assert v.part() == {"type": "end", "why": "You have control on another page."}
    code, _ = post(port, PASS, {"mode": "watch", "ticket": "t_zzz999", "move": False}, extra=COOKIE)
    assert code == 404


def test_two_inputs_at_the_same_time_end_the_view(server, screen):  # noqa: F811
    port = server()
    v = View(port, new_pass(port))
    s = screenview._streams[v.part()["stream"]]
    with s.busy:
        assert say(port, s.id, 0, b"x") == 409
    assert v.until("end")


def test_the_list_names_it_only_while_it_can_be_shown(tmp_path, monkeypatch):
    st = {"browser": "open", "view": True, "pid": None, "tickets": ["t_abc123", "../x"], "control": "person"}
    waiting = {}
    shared = types.SimpleNamespace(home=lambda _r: tmp_path, Refused=Refused, asks=lambda _f: waiting)
    monkeypatch.setattr(browseview, "_part", {"shared": shared}.get)
    monkeypatch.setattr(browseview, "_on", lambda _r: True)
    monkeypatch.setattr(screenview.sys, "platform", "linux")
    assert screenview.state(tmp_path) is None
    (tmp_path / "state.json").write_text(json.dumps(st))
    assert screenview.state(tmp_path) == {"tickets": ["t_abc123"], "control": "person"}
    waiting.update({"t_abc123": {"why": "Please sign in", "tab": "T1"}, "../x": {"why": "no", "tab": ""}})
    assert screenview.state(tmp_path)["asking"] == {"t_abc123": "Please sign in"}
    waiting.clear()
    for gone in ({"browser": "closed"}, {"view": False}):
        (tmp_path / "state.json").write_text(json.dumps({**st, **gone}))
        assert screenview.state(tmp_path) is None
    (tmp_path / "state.json").write_text(json.dumps(st))
    monkeypatch.setattr(screenview.sys, "platform", "darwin")
    # a Mac: shown, and the page offers no Control
    monkeypatch.setattr(screenview, "filmed", lambda: True)
    assert screenview.state(tmp_path) == {"tickets": ["t_abc123"], "control": "person", "pictures": True}
    monkeypatch.setattr(screenview.sys, "platform", "win32")
    assert screenview.state(tmp_path) is None


# ------------------------------------------------------------------ a Mac (ORCH-7003, control ORCH-7004)


def test_a_mac_watcher_says_nothing_to_the_browser(server, screen, mac):  # noqa: F811
    port = server()
    v = View(port, new_pass(port))
    stream = v.part()["stream"]
    assert screen.opened == [None] and screen.tickets == ["t_abc123"]
    assert say(port, stream, 0, b"keys") == 403 and say(port, stream, 0) == 403
    screen.far.setblocking(False)
    with pytest.raises(BlockingIOError):
        screen.far.recv(1)  # not one byte went to the browser, and the view is still open


def test_a_mac_view_in_control_passes_input_and_gives_back(server, screen, mac):  # noqa: F811
    port = server()
    v = View(port, new_pass(port, "control"))
    stream = v.part()["stream"]
    assert screen.opened[0]["ticket"] == "t_abc123" and screen.opened[0]["page"] == stream
    assert say(port, stream, 0, b'{"at":"A"}\n') == 204
    assert screen.far.recv(100) == b'{"at":"A"}\n'
    code, _ = post(port, ACT, {"stream": stream, "action": "give", "epoch": 3}, extra=COOKIE)
    assert code == 200 and ("give", stream, 3) in screen.asked
    about = b'{"tabs":[],"front":""}'
    screen.far.sendall(struct.pack(">I", len(about) | screenview.TEXT) + about)
    v.until("control")
    assert v.part() == about  # kind 3: the bytes as the browser said them


def test_a_helper_that_waits_is_named_in_its_tickets_view(server, screen, mac, monkeypatch):  # noqa: F811
    monkeypatch.setattr(screenview, "_asks", lambda _r, t: "Please sign in" if t == "t_abc123" else "")
    port = server()
    v = View(port, new_pass(port))
    assert v.until("control")["asking"] == "Please sign in"


def test_a_mac_view_sends_whole_pictures_however_they_arrive(server, screen, mac):  # noqa: F811
    port = server()
    v = View(port, new_pass(port))
    v.until("control")
    one, two = b"\xff\xd8" + bytes(200_000), b"\xff\xd8two"
    said = struct.pack(">I", len(one)) + one + struct.pack(">I", 0) + struct.pack(">I", len(two)) + two
    screen.far.sendall(said[:3])
    screen.far.sendall(said[3:])
    assert [v.part(), v.part(), v.part()] == [one, b"", two]


def test_a_mac_view_ends_on_a_picture_that_is_too_large(server, screen, mac):  # noqa: F811
    port = server()
    v = View(port, new_pass(port))
    v.until("control")
    screen.far.sendall(struct.pack(">I", screenview.PICTURE_MAX + 1))
    assert v.until("end")


def test_only_the_owner_watches_a_mac(server, screen, mac, monkeypatch):  # noqa: F811
    port = server()
    given = new_pass(port)
    monkeypatch.setattr("orch_dashboard.server.Handler._other_person", lambda _s: True)
    assert View(port, given).status == 403
    assert post(port, PASS, {"mode": "watch", "ticket": "", "move": False}, extra=COOKIE)[0] == 403
    assert screen.opened == []
