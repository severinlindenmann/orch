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
        self.handover = "sh_test123"  # None: an older relay
        self.places_asked = []
        self.hides = []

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
            got = {"ticket": text, "sig": b64u(seal(self.KEY, text.encode())), "key": b64u(self.KEY)}
            return 200, {**got, "handover": self.handover} if self.handover else got
        if path == "/v1/signin/places":
            self.places_asked.append(body)
            row = {"id": "ws_a", "name": "Alpha", "icon": None, "color": "teal", "current": True}
            row.update(dashboard_url="https://alpha.example.org", online=True, last_seen=None, web_app=False)
            return 200, {"items": [row]}
        if path == "/v1/signin/places/hidden":
            self.hides.append(body)
            return 200, {"id": body["workspace"], "hidden": body["hidden"]}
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
    signin_relay.forget_places()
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


def _finish(b, code, state, verifier=None, **extra):
    """What the way back's page (relay-back.js) POSTs: the address it came back to and this tab's verifier."""
    q = "?" + urlencode({"code": code, "state": state, **extra})
    body = {"query": q, "verifier": b.verifier if verifier is None else verifier}
    return b.req("POST", "/signin/relay/finish", body)


def _flow(b) -> str:
    return next(k for k in b.jar if k.startswith("orch_relay_flow_"))


def _sessions(root) -> list:
    d = dashlogin._dir(root, create=True)
    return dashlogin._load(d, dashlogin._SESSIONS, "sessions")


def _back(b, relay):
    """The browser comes back from the relay: the page (no cookie, nothing asked), then its same-origin POST."""
    code, state = relay.sign_in(_start(b))
    r, out = b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 200 and b.set_cookies == [] and b"Opening your workspace" in out
    r, out = _finish(b, code, state)
    assert r.status == 200 and r.getheader("Cache-Control") == "no-store", out
    b.page = json.loads(out)["secret"]
    return code, state


def test_the_way_back_page_sets_no_cookie_makes_no_session_and_pins_its_script(live):
    """ORCH-3867 (F1, R1): coming back does nothing on the server; only the page's script, by its sha256, runs."""
    from orch_dashboard import relaylogin
    from orch_dashboard.server import web_file

    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    r, out = b.req("GET", "/signin/relay/back?" + urlencode({"code": code, "state": state}), origin=False)
    assert r.status == 200 and b.set_cookies == [] and _sessions(root) == []
    assert code in relay.codes  # the relay was not asked
    js = web_file("relay-back.js")
    pin = base64.b64encode(hashlib.sha256(js).digest()).decode()
    csp = r.getheader("Content-Security-Policy")
    assert f"script-src 'sha256-{pin}'" in csp and "default-src 'none'" in csp and "connect-src 'self'" in csp
    assert r.getheader("Referrer-Policy") == "no-referrer" and r.getheader("Cache-Control") == "no-store"
    assert out.count(b"<script>") == 1 and b"<script>" + js + b"</script>" in out
    assert relaylogin._back_script()[1] == csp


def test_finish_signs_in_once(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = _back(b, relay)
    r, out = b.req("GET", "/api/session-state")
    assert json.loads(out)["state"] == "signed-in"
    page, b.page = b.page, None
    b.jar.update({"orch_relay_flow_x": "x" * 43})
    r, out = _finish(b, code, state)  # the same code and state again: spent
    assert r.status == 403 and page not in out.decode()
    assert len(_sessions(root)) == 1


def test_another_port_with_every_cookie_but_not_the_verifier_gets_nothing(live):
    """ORCH-3867 F1: another server on this host gets every cookie of it (the flow cookie too) and can send any
    Origin from outside a browser. Without the verifier from this tab's own storage: no session, the relay is not
    asked, and the real page still finishes."""
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    thief = Browser(port)
    thief.jar = dict(b.jar)
    for verifier in ("", "w" * 43, 5):
        r, out = _finish(thief, code, state, verifier=verifier)
        assert r.status == 403 and b"secret" not in out, out
        assert not any(k.startswith("orch_dash") for k in thief.jar)
    assert code in relay.codes and _sessions(root) == []
    r, _ = _finish(b, code, state)
    assert r.status == 200 and dashlogin.cookie_name(root) in b.jar


def test_a_planted_flow_never_lets_the_person_in_as_someone_else(live):
    """F1 the other way round: a server on another port starts its own flow (its own verifier) and plants its flow
    cookie; the person's page has another verifier, so the planted flow never finishes in their browser."""
    root, port, relay = live
    _on(root)
    evil = Browser(port)
    evil.verifier = "e" * 43
    code, state = relay.sign_in(_start(evil))
    person = Browser(port)
    person.jar = dict(evil.jar)
    r, _ = _finish(person, code, state)
    assert r.status == 403 and _sessions(root) == []


def test_a_planted_cookie_of_the_same_name_does_not_block_the_sign_in(live):
    """Review of ORCH-3867: another port sets a cookie with this flow's name and a longer path (the browser sends
    it first) or a broken one; the finish tries every value of exactly this name."""
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    name = _flow(b)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": HOST, "Origin": f"https://{HOST}", "Content-Type": "application/json"}
    h["Cookie"] = f'{name}=junk; bad="x; {name}={b.jar[name]}; orch_relay_flow_0000000000000000=y'
    body = {"query": "?" + urlencode({"code": code, "state": state}), "verifier": b.verifier}
    c.request("POST", "/signin/relay/finish", json.dumps(body), h)
    r = c.getresponse()
    assert r.status == 200 and json.loads(r.read())["secret"]


def test_two_tabs_starting_a_sign_in_at_once_both_finish(live):
    """ORCH-3867 R2: each tab keeps its own verifier (sessionStorage) and each flow its own cookie."""
    root, port, relay = live
    _on(root)
    one, two = Browser(port), Browser(port)
    two.verifier = "t" * 43
    c1, s1 = relay.sign_in(_start(one))
    two.jar = one.jar  # the same browser: one cookie jar
    c2, s2 = relay.sign_in(_start(two))
    assert len([k for k in one.jar if k.startswith("orch_relay_flow_")]) == 2
    r, out = _finish(one, c1, s1)
    assert r.status == 200, out
    r, out = _finish(two, c2, s2)
    assert r.status == 200, out
    assert len(_sessions(root)) == 2 and not any(k.startswith("orch_relay_flow_") for k in one.jar)


def test_the_state_of_another_flow_is_refused(live):
    root, port, relay = live
    _on(root)
    b, other = Browser(port), Browser(port)
    code, _ = relay.sign_in(_start(b))
    _, state = relay.sign_in(_start(other))
    r, _ = _finish(b, code, state)
    assert r.status == 403 and _sessions(root) == []


@pytest.mark.parametrize("body", [{}, {"check": "x" * 64}, {"check": "A" * 64}, {"check": 5}])
def test_start_needs_the_page_check(live, body):
    root, port, _ = live
    _on(root)
    b = Browser(port)
    r, out = b.req("POST", "/signin/relay/start", body)
    assert r.status == 400 and out == b"This page is out of date. Reload it and try again."
    assert not any(k.startswith("orch_relay_flow") for k in b.jar)


@pytest.mark.parametrize("body", [{}, {"query": 5}, {"query": "x" * 3001}])
def test_finish_needs_the_way_backs_address(live, body):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    relay.sign_in(_start(b))
    r, out = b.req("POST", "/signin/relay/finish", body)
    assert r.status == 400 and out == b"This page is out of date. Reload it and try again."


def test_finish_is_fenced(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": HOST, "Origin": "https://evil.example", "Content-Type": "application/json"}
    h["Cookie"] = "; ".join(f"{k}={v}" for k, v in b.jar.items())
    body = {"query": "?" + urlencode({"code": code, "state": state}), "verifier": b.verifier}
    c.request("POST", "/signin/relay/finish", json.dumps(body), h)
    r = c.getresponse()
    assert r.status == 403 and b"secret" not in r.read() and not r.headers.get_all("Set-Cookie")
    r, _ = _finish(b, code, state)  # the refused try did not reach the flow
    assert r.status == 200


def test_stopped_at_the_relay_says_so_and_ends_the_flow(live):
    """J1: a refusal is one line the page shows."""
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    r, out = _finish(b, code, state, error="access_denied")
    assert r.status == 403 and out == signin_relay.ENDED.encode()
    assert not any(k.startswith("orch_relay_flow_") for k in b.jar) and _sessions(root) == []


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
    raw = next(c for c in b.set_cookies if c.startswith("orch_relay_flow_"))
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
    _back(person, relay)
    assert dashlogin.cookie_name(root) in person.jar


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
    _back(person, relay)


def test_back_without_the_flow_cookie_is_refused(live):
    root, port, relay = live
    _on(root)
    starter = Browser(port)
    code, state = relay.sign_in(_start(starter))
    other = Browser(port)  # the code and state reach another browser (login CSRF, a stolen link)
    r, out = _finish(other, code, state, verifier=starter.verifier)
    assert r.status == 403 and b"another browser" in out
    assert not any(k.startswith("orch_dash") for k in other.jar)


def test_finish_sets_the_session_and_answers_the_key(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    code, state = relay.sign_in(_start(b))
    flow = _flow(b)
    r, out = _finish(
        b, code, state, next="https://evil.example/"
    )  # nothing from the request says where to go
    assert (
        r.status == 200
        and r.getheader("Location") is None
        and r.getheader("Referrer-Policy") == "no-referrer"
    )
    session = next(c for c in b.set_cookies if c.startswith(dashlogin.cookie_name(root) + "="))
    assert (
        "HttpOnly" in session and "SameSite=Strict" in session and "Secure" in session and "Path=/" in session
    )
    # to the hard cap, not IDLE_DAYS from sign-in: the record ends it sooner without use (ORCH-3714)
    assert int(session.split("Max-Age=")[1].split(";")[0]) == dashlogin.CAP_DAYS * 86400
    assert flow not in b.jar  # this flow's cookie is gone
    assert len(b.set_cookies) == 2  # the key itself is never a cookie
    b.page = json.loads(out)["secret"]
    r, out = b.req("GET", "/session/me", origin=False)
    me = json.loads(out)
    assert me["login"] == "relay" and me["person"] == "Anna" and me["own_name"] is True
    r, out = b.req("GET", "/session/list", origin=False)
    rows = json.loads(out)
    got = [(s["door"], s["person"], s["via"], s["this"]) for s in rows["sessions"]]
    assert got == [
        ("relay", "Anna", "relay.example.org", True)
    ]  # Settings: "Signed in with relay.example.org"


def test_relay_person_acts_as_themselves(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    _back(b, relay)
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
        _back(b, relay)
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
    _back(b, relay)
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
    _back(b, relay)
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
    r, out = _finish(b, code, state)
    assert r.status == 403 and b"has ended" in out
    assert not any(k.startswith(("orch_dash", "orch_relay_flow")) for k in b.jar)
    assert code in relay.codes  # the relay was not asked


def test_places_lists_the_relay_workspaces_for_a_relay_session(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    _back(b, relay)
    r, out = b.req("GET", "/api/places")
    got = json.loads(out)
    assert r.status == 200 and r.getheader("Cache-Control") == "no-store"
    assert [w["name"] for w in got["relay"]] == ["Alpha"] and got["relay"][0]["current"] is True
    assert got["relay_name"] == "relay.example.org" and got["computer"]
    assert got["relay_url"] == RELAY
    assert relay.places_asked == [{"handover": "sh_test123"}]
    assert "sh_test123" not in out.decode()  # the hand-over never reaches the page
    b.req("GET", "/api/places")
    assert len(relay.places_asked) == 1  # kept for a minute


def test_places_reads_with_the_session_cookie_alone(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    _back(b, relay)
    b.page = None  # a plain fetch of the page sends no page key
    _r, out = b.req("GET", "/api/places")
    assert [w["name"] for w in json.loads(out)["relay"]] == ["Alpha"]


def test_places_is_null_for_an_older_relay_without_a_handover(live):
    root, port, relay = live
    _on(root)
    relay.handover = None
    b = Browser(port)
    _back(b, relay)
    r, out = b.req("GET", "/api/places")
    got = json.loads(out)
    assert r.status == 200 and got["relay"] is None and got["relay_name"] is None
    assert relay.places_asked == []


def test_places_needs_a_sign_in_from_another_computer(live):
    _root, port, _relay = live
    r, out = Browser(port).req("GET", "/api/places")
    assert r.status == 401 and b"alpha" not in out.lower()


def test_places_is_refused_from_another_site(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    _back(b, relay)
    r, _ = b.req("GET", "/api/places", origin=False)
    assert r.status in (200, 403)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {
        "Host": HOST,
        "Origin": "https://evil.example",
        "Cookie": "; ".join(f"{k}={v}" for k, v in b.jar.items()),
    }
    c.request("GET", "/api/places", None, h)
    assert c.getresponse().status == 403


def test_hide_is_sent_for_the_signed_in_person_only_with_the_page_key(live):
    root, port, relay = live
    _on(root)
    b = Browser(port)
    _back(b, relay)
    r, out = b.req("POST", "/api/places/hidden", {"id": "ws_a", "hidden": True})
    assert (r.status, json.loads(out)) == (200, {"id": "ws_a", "hidden": True})
    sent = [{"handover": "sh_test123", "workspace": "ws_a", "hidden": True}]
    assert relay.hides == sent
    for bad in ({}, {"id": "ws_a"}, {"id": "ws_a", "hidden": 1}, {"id": "../x", "hidden": True}):
        r, _ = b.req("POST", "/api/places/hidden", bad)
        assert r.status == 400, bad
    r, _ = b.req("POST", "/api/places/hidden", {"id": "ws_a", "hidden": False}, origin=False)
    assert r.status == 403
    b.page = None  # the cookie alone is not enough to change something
    r, _ = b.req("POST", "/api/places/hidden", {"id": "ws_a", "hidden": False})
    assert r.status == 403
    r, _ = Browser(port).req("POST", "/api/places/hidden", {"id": "ws_a", "hidden": False})
    assert r.status in (401, 403)
    assert relay.hides == sent
