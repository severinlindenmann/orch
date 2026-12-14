"""ORCH-3033 (Login 3): sign in through the relay, over HTTP against the real dashboard server. A browser on the https
address of a proxy in front of the dashboard (no same-computer limit, R4.1a) starts the sign-in, goes to the relay
(an in-process fake: net.call_json replaced), comes back with code and state, and is signed in as the relay person."""

import base64
import hashlib
import http.client
import json
import threading
import time
from urllib.parse import urlencode

import pytest

pytest.importorskip("orch")

from orch import addons, dashlogin, net, signin, signin_relay, tickets
from orch.errors import Refused

from orch_dashboard import actions, data, pwlogin
from orch_dashboard.server import make_server

HOST = "ws-orch.office.example"
RELAY = "https://relay.example.org"
WS = "ws_pilatus"
SERVERS: dict = {}
pytestmark = pytest.mark.real_signin  # the real sign-in rule for reads (conftest)


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class FakeRelay:
    """The relay side of contracts/relay-signin.md. This add-on's test env has the core on its path but not the
    core's `cryptography`: the hand-over is sealed with a stand-in here (signin_relay._verify replaced); the real
    Ed25519 check is tested in workspace/tests/test_signin_relay.py."""

    KEY = b"k" * 32

    def __init__(self):
        self.flows, self.codes = {}, {}
        self.people = {"rp_anna1": {"name": "Anna", "right": "member", "gen": 0}}
        self.down = False

    def call_json(self, method, url, headers=None, body=None, timeout=120, redirects=True, retry=True):
        assert headers["X-Orch-Workspace"] == WS
        if self.down:
            err = Refused(f"Can't reach {RELAY} right now.")
            err.status = None
            raise err
        path = url[len(RELAY) :]
        if path == "/v1/signin/key":
            return 200, {"alg": "ed25519", "public_key": b64u(self.KEY)}
        if path == "/v1/signin/flows":
            fid = "sf_" + str(len(self.flows))
            self.flows[fid] = dict(body)
            return 201, {"flow": fid, "url": f"{RELAY}/signin/{fid}", "expires": int(time.time()) + 600}
        if path == "/v1/signin/exchange":
            flow, pid = self.codes.pop(body["code"])
            assert b64u(hashlib.sha256(body["code_verifier"].encode()).digest()) == flow["code_challenge"]
            now = int(time.time())
            p = self.people[pid]
            t = {"v": 1, "iss": RELAY, "aud": WS, "sub": pid, "name": p["name"], "right": p["right"]}
            t.update(nonce=flow["nonce"], iat=now, exp=now + 60, amr=["pwd", "otp"], gen=p.get("gen", 0))
            text = json.dumps(t, separators=(",", ":"))
            return 200, {"ticket": text, "sig": b64u(seal(self.KEY, text.encode())), "key": b64u(self.KEY)}
        if path == "/v1/signin/check":
            return 200, {"people": {pid: self.people.get(pid) for pid in body["people"]}}
        raise AssertionError(path)

    def sign_in(self, url, pid="rp_anna1"):
        fid = url.rsplit("/", 1)[1]
        code = "code" + fid.replace("_", "x") + "z" * 16
        self.codes[code] = (self.flows[fid], pid)
        return code, self.flows[fid]["state"]


def seal(key: bytes, data: bytes) -> bytes:
    return hashlib.sha512(key + data).digest()


@pytest.fixture
def live(tmp_path, monkeypatch):
    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.setattr(signin, "_owner_names", lambda root: {"severin"})
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})  # the relay add-on is on here
    root = acct / ".orch-test" / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (root / ".orch" / "secrets").mkdir(parents=True)
    (root / ".orch" / "secrets" / "relay.json").write_text(
        json.dumps({"url": RELAY, "workspace": WS, "token": "orn_x"})
    )
    relay = FakeRelay()
    monkeypatch.setattr(net, "call_json", relay.call_json)
    monkeypatch.setattr(signin_relay, "_verify", lambda key, text, got: got == seal(key, text))
    signin_relay.reset_memory()
    import subprocess

    def no_child(argv, *a, **k):
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    srv = make_server(root, 0, orch_bin=None)
    SERVERS[srv.server_address[1]] = srv
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield root, srv.server_address[1], relay
    srv.shutdown()
    srv.server_close()


class Browser:
    """One browser on the https address of a proxy in front of the dashboard (another computer)."""

    def __init__(self, port, host=HOST, scheme="https", addr=None):
        self.port, self.host, self.scheme = port, host, scheme
        self.addr = addr  # the address the proxy in front saw (X-Forwarded-For), None: no proxy header
        self.jar: dict[str, str] = {}
        self.page = None
        self.verifier = "v" * 43  # what login.js keeps in this page's own storage (per origin)

    def req(self, method, path, body=None, origin=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": self.host, "User-Agent": "Mozilla/5.0 (iPhone) Version/17.0 Mobile Safari/604.1"}
        if origin:
            h["Origin"] = f"{self.scheme}://{self.host}"
        if body is not None:
            h["Content-Type"] = "application/json"
        if self.jar:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.jar.items())
        if self.page:
            h["X-Orch-Page"] = self.page
        if self.addr:
            h["X-Forwarded-For"] = self.addr
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        out = r.read()
        self.set_cookies = r.headers.get_all("Set-Cookie") or []
        for raw in self.set_cookies:
            name, value = raw.split(";")[0].split("=", 1)
            if "Max-Age=0" in raw:
                self.jar.pop(name, None)
            else:
                self.jar[name] = value
        return r, out


def _on(root):
    signin_relay.turn_on(root)


def _check(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _start(b):
    r, out = b.req("POST", "/signin/relay/start", {"check": _check(b.verifier)})
    assert r.status == 200, out
    return json.loads(out)["url"]


def _key(b):
    """What session.js does on the way back: drop the code cookie, trade the code for the page key."""
    code = b.jar.pop("orch_relay_code")
    r, out = b.req("POST", "/signin/relay/key", {"code": code, "verifier": b.verifier})
    assert r.status == 200 and r.getheader("Cache-Control") == "no-store", out
    b.page = json.loads(out)["secret"]
    return code


def _back(b, relay):
    code, state = relay.sign_in(_start(b))
    r, _ = b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 303
    return b.jar["orch_relay_code"]


def test_the_way_back_code_trades_for_the_page_key_once(live):
    """ORCH-3724: the cookie holds a one-time code, never the page key; the code works once."""
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code = _back(b, relay)
    _key(b)
    r, out = b.req("GET", "/api/session-state")
    assert json.loads(out)["state"] == "signed-in"
    page = b.page
    b.page = None
    r, out = b.req(
        "POST", "/signin/relay/key", {"code": code, "verifier": b.verifier}
    )  # the same code again: spent
    assert r.status == 403 and out == b"This sign-in did not finish. Sign in again."
    assert page not in out.decode()


def test_the_code_needs_the_session_cookie_it_was_made_for(live):
    """Another local page that got the code cookie (cookies go to every port) but holds another session, or none,
    gets no key; its try spends the code, so the real page signs in again instead of sharing a key."""
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code = _back(b, relay)
    other = Browser(port)
    r, _ = other.req("POST", "/signin/relay/key", {"code": code, "verifier": b.verifier})  # no session cookie
    assert r.status == 403
    b2 = Browser(port)
    code2 = _back(b2, relay)
    name = dashlogin.cookie_name(root)
    other.jar[name] = b.jar[name]  # b's session cookie with b2's code
    r, _ = other.req("POST", "/signin/relay/key", {"code": code2, "verifier": b2.verifier})
    assert r.status == 403
    r, _ = b2.req("POST", "/signin/relay/key", {"code": code2, "verifier": b2.verifier})  # spent
    assert r.status == 403


def test_both_cookies_without_the_page_verifier_give_no_key(live):
    """Another server on this host gets every cookie of it (the session cookie and the code) and can send any
    Origin from outside a browser; without the verifier from the page's own storage it gets no key."""
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code = _back(b, relay)
    thief = Browser(port)
    thief.jar = dict(b.jar)
    for verifier in ("", "w" * 43):
        r, out = thief.req("POST", "/signin/relay/key", {"code": code, "verifier": verifier})
        assert r.status == 403 and out == b"This sign-in did not finish. Sign in again."
    r, _ = b.req(
        "POST", "/signin/relay/key", {"code": code, "verifier": b.verifier}
    )  # spent by the wrong try
    assert r.status == 403


@pytest.mark.parametrize("body", [{}, {"check": "x" * 64}, {"check": "A" * 64}, {"check": 5}])
def test_start_needs_the_page_check(live, body):
    root, port, _ = live
    _on(root)
    b = Browser(port)
    r, out = b.req("POST", "/signin/relay/start", body)
    assert r.status == 400 and out == b"This page is out of date. Reload it and try again."
    assert "orch_relay_flow" not in b.jar


def test_an_ended_or_unknown_code_gives_no_key(live, monkeypatch):
    from orch_dashboard import relaylogin

    root, port, relay = live
    _on(root)
    b = Browser(port)
    code = _back(b, relay)
    for bad in ({"code": "x" * 43, "verifier": b.verifier}, {"code": 5}, {"verifier": b.verifier}, {}):
        r, _ = b.req("POST", "/signin/relay/key", bad)
        assert r.status == 403
    real = time.time
    monkeypatch.setattr(relaylogin.time, "time", lambda: real() + relaylogin.CODE_LIFE + 1)
    r, _ = b.req("POST", "/signin/relay/key", {"code": code, "verifier": b.verifier})
    assert r.status == 403


def test_the_code_route_is_fenced(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code = _back(b, relay)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": HOST, "Origin": "https://evil.example", "Content-Type": "application/json"}
    h["Cookie"] = "; ".join(f"{k}={v}" for k, v in b.jar.items())
    c.request("POST", "/signin/relay/key", json.dumps({"code": code}), h)
    r = c.getresponse()
    assert r.status == 403 and b"secret" not in r.read()
    r, _ = b.req(
        "POST", "/signin/relay/key", {"code": code, "verifier": b.verifier}
    )  # the refused try did not reach the code
    assert r.status == 200


def test_door_endpoint_reports_the_relay_only_when_on(live):
    root, port, _ = live
    b = Browser(port)
    r, out = b.req("GET", "/signin/door", origin=False)
    assert r.status == 200 and json.loads(out)["relay"] is None
    _on(root)
    r, out = b.req("GET", "/signin/door", origin=False)
    got = json.loads(out)
    assert got["relay"] == {"name": "relay.example.org"} and got["password"] is False


def test_start_is_refused_while_the_door_is_off(live):
    _, port, _ = live
    r, out = Browser(port).req("POST", "/signin/relay/start", {"check": _check("v" * 43)})
    assert r.status == 403 and b"does not sign in through the relay" in out


def test_start_sets_the_flow_cookie_and_answers_the_relay_page(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    url = _start(b)
    assert url.startswith(RELAY + "/signin/sf_")
    raw = next(c for c in b.set_cookies if c.startswith("orch_relay_flow="))
    assert "HttpOnly" in raw and "SameSite=Lax" in raw and "Path=/signin/relay" in raw and "Secure" in raw
    assert "Max-Age=600" in raw
    flow = relay.flows[url.rsplit("/", 1)[1]]
    assert flow["return_to"] == f"https://{HOST}/signin/relay/back"
    assert _check(b.verifier) not in raw  # the page's check stays on the server, never in a cookie


def test_start_needs_https_off_this_computer(live):
    root, port, _ = live
    _on(root)
    r, out = Browser(port, scheme="http").req("POST", "/signin/relay/start", {"check": _check("v" * 43)})
    assert r.status == 403 and b"https" in out


def test_start_from_another_site_is_refused(live):
    root, port, _ = live
    _on(root)
    b = Browser(port)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(
        "POST",
        "/signin/relay/start",
        "{}",
        {"Host": HOST, "Origin": "https://evil.example", "Content-Type": "application/json"},
    )
    assert c.getresponse().status == 403
    assert b.jar == {}


def test_one_address_cannot_use_up_the_workspace_sign_in_budget(live):
    """ORCH-3684: a script starts sign-in 25 times from one address (it can set Origin). It gets its small budget,
    then 429 without the relay being asked; a person on another address still signs in."""
    root, port, relay = live
    _on(root)
    caller = Browser(port, addr="203.0.113.9")
    got = [caller.req("POST", "/signin/relay/start", {"check": _check("v" * 43)})[0] for _ in range(25)]
    ok = [r for r in got if r.status == 200]
    assert len(ok) == signin_relay.ADDR_STARTS[0][1]
    over = [r for r in got if r.status != 200]
    assert all(r.status == 429 and int(r.getheader("Retry-After")) > 0 for r in over)
    assert len(relay.flows) == len(ok)  # the relay was asked only within the budget (it allows 20 open)
    r, out = Browser(port, addr="203.0.113.9").req("POST", "/signin/relay/start", {"check": _check("v" * 43)})
    assert r.status == 429 and b"Too many sign-in attempts came from here" in out
    # a left-most X-Forwarded-For entry is the caller's own words: only the proxy's (right-most) one counts
    r, _ = Browser(port, addr="198.51.100.1, 203.0.113.9").req(
        "POST", "/signin/relay/start", {"check": _check("v" * 43)}
    )
    assert r.status == 429
    person = Browser(port, addr="198.51.100.7")
    code, state = relay.sign_in(_start(person))
    r, _ = person.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 303 and dashlogin.cookie_name(root) in person.jar


class _H:
    def __init__(self, peer, xff=None, host=HOST):
        from email.message import Message

        self.client_address = (peer, 1)
        self.headers = Message()
        self.headers["Host"] = host
        if xff is not None:
            self.headers["X-Forwarded-For"] = xff

    def _remote(self):
        return False


@pytest.mark.parametrize(
    "peer, xff, host, want",
    [
        ("198.51.100.4", "203.0.113.9", HOST, "198.51.100.4"),  # another computer: its own address
        ("127.0.0.1", "10.0.0.1, 203.0.113.9", HOST, "203.0.113.9"),  # the proxy here: its right-most entry
        ("::ffff:127.0.0.1", "203.0.113.9", HOST, "203.0.113.9"),  # the same on a dual-stack server
        ("127.0.0.1", None, HOST, "?"),  # a proxy that does not say who called: the shared budget
        ("127.0.0.1", "not-an-address", HOST, "?"),
        ("127.0.0.1", None, "localhost:8780", "?"),  # Host is the caller's own words: no exemption
    ],
)
def test_the_client_address(peer, xff, host, want):
    from orch_dashboard import relaylogin

    assert relaylogin.client_addr(_H(peer, xff, host)) == want
    assert relaylogin.UNKNOWN == signin_relay.UNKNOWN


def test_callers_with_no_known_address_share_one_budget_under_the_relays(live):
    root, port, relay = live
    _on(root)
    hidden = [
        Browser(port).req("POST", "/signin/relay/start", {"check": _check("v" * 43)})[0].status
        for _ in range(25)
    ]
    assert hidden.count(200) == signin_relay.UNKNOWN_STARTS[0][1] and set(hidden) == {200, 429}
    assert len(relay.flows) < 20  # the relay still has room
    person = Browser(port, addr="198.51.100.7")
    code, state = relay.sign_in(_start(person))
    r, _ = person.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 303


def test_back_without_the_flow_cookie_is_refused(live):
    root, port, relay = live
    _on(root)
    starter = Browser(port)
    code, state = relay.sign_in(_start(starter))
    other = Browser(port)  # the code and state reach another browser (login CSRF, a stolen link)
    r, out = other.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 403 and b"another browser" in out and b'href="/"' in out
    assert not any(k.startswith("orch_dash") for k in other.jar)


def test_back_with_the_cookie_signs_in_and_always_goes_to_the_start_page(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    query = urlencode({"code": code, "state": state, "next": "https://evil.example/"})
    r, _ = b.req("GET", "/signin/relay/back?" + query, origin=False)
    assert r.status == 303 and r.getheader("Location") == "/"
    session = next(c for c in b.set_cookies if c.startswith(dashlogin.cookie_name(root) + "="))
    assert (
        "HttpOnly" in session and "SameSite=Strict" in session and "Secure" in session and "Path=/" in session
    )
    # to the hard cap, not IDLE_DAYS from sign-in: the record ends it sooner without use (ORCH-3714)
    assert int(session.split("Max-Age=")[1].split(";")[0]) == dashlogin.CAP_DAYS * 86400
    assert "orch_relay_flow" not in b.jar  # the flow cookie is gone
    page = next(c for c in b.set_cookies if c.startswith("orch_relay_code="))
    assert "HttpOnly" not in page and "SameSite=Strict" in page and "Max-Age=120" in page
    # the key itself is never a cookie
    assert not any(c.startswith("orch_relay_page=") for c in b.set_cookies)
    # the page trades the code for its key (session.js); then the browser acts as the relay person
    _key(b)
    r, out = b.req("GET", "/session/me", origin=False)
    me = json.loads(out)
    assert me["login"] == "relay" and me["person"] == "Anna" and me["own_name"] is True
    r, out = b.req("GET", "/session/list", origin=False)
    rows = json.loads(out)
    got = [(s["door"], s["person"], s["via"], s["this"]) for s in rows["sessions"]]
    assert got == [
        ("relay", "Anna", "relay.example.org", True)
    ]  # Settings: "Signed in with relay.example.org"
    # the same code and state again: spent
    b2 = Browser(port)
    b2.jar["orch_relay_flow"] = "x" * 43
    r, out = b2.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 403


def test_relay_person_acts_as_themselves(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    _key(b)
    from types import SimpleNamespace

    from orch_dashboard import tokenlogin

    # the request's acting person: the same path as a password person's (`--by human:<name>`)
    h = SimpleNamespace(
        root=root, headers={"Cookie": "; ".join(f"{k}={v}" for k, v in b.jar.items()), "X-Orch-Page": b.page}
    )
    assert tokenlogin.person_of(h, tokenlogin.current(h, need_page=True)) == "Anna"
    # ORCH-3473: it acts under the relay's fixed id (from the session record), and reads as its current name
    from orch import people as core_people

    tok = tokenlogin.current(h, need_page=True)
    label = tokenlogin.label_of(h, tok)
    assert label == "relay." + tok["person"] and tok["person"].startswith("rp_")
    assert core_people.show(root, "human:" + label) == "Anna"
    dashlogin.relay_checked(root, tok["sid"], "Anna Berger", tok["right"], int(time.time()))
    h.__dict__.pop("_tok_cache", None)
    assert tokenlogin.label_of(h, tokenlogin.current(h, need_page=True)) == label  # a rename keeps the id
    assert core_people.show(root, "human:" + label) == "Anna Berger"  # and old lines read as the new name
    h.headers = {**h.headers, "X-Orch-Page": "wrong"}
    h.__dict__.pop("_tok_cache", None)
    assert tokenlogin.current(h, need_page=True) is None  # the cookie alone does not act


def test_password_sign_in_is_closed_while_the_relay_door_is_on(live):
    root, port, _ = live
    _on(root)
    r, out = Browser(port).req("POST", "/signin/password", {"name": "Anna", "password": "x" * 12})
    assert r.status == 403 and b"Sign in with relay.example.org" in out


@pytest.mark.parametrize("path", pwlogin.ROUTES)
def test_every_password_route_is_closed_while_the_relay_door_is_on(live, path):
    """Also for a browser that passes the fence (here a relay person): no password route stays open."""
    root, port, relay = live
    _on(root)
    b = Browser(port)
    if path in pwlogin.SIGNED_IN:
        code, state = relay.sign_in(_start(b))
        b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
        _key(b)
    r, out = b.req("POST", path, {"link": "x" * 43, "name": "Anna", "password": "x" * 12})
    assert r.status == 403
    assert out == b"This workspace signs in with relay.example.org. Use Sign in with relay.example.org."


def test_a_setup_link_made_before_the_relay_door_no_longer_works(live):
    root, port, _ = live
    link = signin.setup_link(root)
    b = Browser(port)
    r, out = b.req("POST", "/signin/link", {"link": link})
    assert r.status == 200 and json.loads(out)["kind"] == "setup"
    _on(root)
    for path, body in (
        ("/signin/link", {"link": link}),
        ("/signin/setup", {"link": link, "name": "Mallory", "password": "a long pass phrase 42"}),
        ("/signin/setup/finish", {"link": link, "code": "123456"}),
    ):
        r, out = b.req("POST", path, body)
        assert r.status == 403 and b"Use Sign in with relay.example.org" in out, path
    r, out = b.req("GET", "/signin/door", origin=False)
    assert json.loads(out) == {"password": False, "relay": {"name": "relay.example.org"}}


@pytest.mark.parametrize("right", ["owner", "member"])
def test_a_relay_person_is_signed_in_on_the_sign_in_chip(live, right):
    """The person block says "Signed in" for a relay person, like a password person (same path: _can_act), also on
    a dashboard whose start has no page session (this server, like one a helper started: it said "View only")."""
    assert SERVERS[live[1]].RequestHandlerClass.keywords["session"] is None
    root, port, relay = live
    relay.people["rp_anna1"]["right"] = right
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    _key(b)
    r, out = b.req("GET", "/api/session-state")
    assert r.status == 200 and json.loads(out) == {"state": "signed-in"}
    b.page = None  # the cookie alone (no page key): view only
    r, out = b.req("GET", "/api/session-state")
    assert json.loads(out)["state"] in ("view-only", "helper")


def test_unreachable_relay_is_said_in_one_line(live):
    root, port, relay = live
    _on(root)
    relay.down = True
    r, out = Browser(port).req("POST", "/signin/relay/start", {"check": _check("v" * 43)})
    assert r.status == 503 and b"cannot be reached" in out and b"\n" not in out.strip()


def test_removed_on_the_relay_signs_out_on_next_check(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    _key(b)
    d = dashlogin._dir(root, create=False)
    rows = dashlogin._load(d, dashlogin._SESSIONS, "sessions")
    rows[0]["relay_checked"] -= signin_relay.CHECK_EVERY + 1
    dashlogin._save(d, dashlogin._SESSIONS, "sessions", rows)
    relay.people["rp_anna1"] = None
    r, out = b.req("GET", "/session/me", origin=False)
    assert r.status == 401 or json.loads(out)["login"] is None


def test_a_flow_without_its_kept_check_does_not_sign_in(live):
    """The page's check stays on the server with the flow (a cookie another port could set is never trusted for
    it); a dashboard that restarted during the sign-in lost it, and the person starts again."""
    from orch_dashboard import relaylogin

    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    relaylogin._checks.clear()
    r, out = b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 403 and b"has ended" in out
    assert "orch_relay_code" not in b.jar and not any(k.startswith("orch_dash") for k in b.jar)
