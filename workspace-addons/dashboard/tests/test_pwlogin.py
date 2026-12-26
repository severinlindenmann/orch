"""ORCH-3035 (Login 2): sign in on a network address with name, password and authenticator code. Checked from
browsers on another address behind an https proxy name (no same-computer limit, R4.1a): setup link, both steps,
a recovery code and a new authenticator, 30 days signed in, invite, reset, step-up, https only, limits."""

import base64
import http.client
import json
import threading
import time

import pytest

pytest.importorskip("orch")

from orch import addons, dashlogin, signin, tickets

from orch_dashboard import actions, data
from orch_dashboard.server import make_server

PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Version/17.0 Mobile/15E148 Safari/604.1"
HOST = "ws-orch.office.example"
pytestmark = pytest.mark.real_signin  # the real sign-in rule for reads (conftest)
PW = "blue kettle on a quiet hill"


@pytest.fixture
def live(tmp_path, monkeypatch):
    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.setattr(signin, "SCRYPT_N", 2**14)
    _no_cryptography_stand_in(monkeypatch)
    signin.reset_memory()
    root = acct / ".orch-test" / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    import subprocess

    def no_child(argv, *a, **k):
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    srv = make_server(root, 0, orch_bin=None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield root, srv.server_address[1]
    srv.shutdown()
    srv.server_close()
    signin.reset_memory()


def _no_cryptography_stand_in(monkeypatch):
    """This add-on's test env has the core on its path but not the core's `cryptography`. The routes are what is
    tested here; the real AES-GCM of the authenticator secret is tested in workspace/tests/test_signin_password.py.
    Without the package, a stand-in that keeps the same shape (never used outside these tests)."""
    try:
        import cryptography  # noqa: F401
    except ImportError:
        monkeypatch.setattr(
            signin, "_seal", lambda key, pid, secret: {"nonce": "", "ct": signin._b64(secret)}
        )
        monkeypatch.setattr(
            signin,
            "_open",
            lambda key, pid, box: signin._unb64(box.get("ct")) if isinstance(box, dict) else None,
        )


class Browser:
    """One browser on the https address of a proxy in front of the dashboard (another computer)."""

    def __init__(self, port, host=HOST, scheme="https"):
        self.port, self.host, self.scheme = port, host, scheme
        self.cookie = self.page = None

    def req(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": self.host, "User-Agent": PHONE, "Origin": f"{self.scheme}://{self.host}"}
        if getattr(self, "forwarded", None):  # the proxy in front says who it talks to
            h["X-Forwarded-For"] = self.forwarded
        if body is not None:
            h["Content-Type"] = "application/json"
        if self.cookie:
            h["Cookie"] = self.cookie
        if self.page:
            h["X-Orch-Page"] = self.page
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        out = r.read()
        if r.status == 200 and r.getheader("Set-Cookie"):
            raw = r.getheader("Set-Cookie")
            assert "HttpOnly" in raw and "SameSite=Strict" in raw
            if self.scheme == "https":
                assert "Secure" in raw
            self.cookie = raw.split(";")[0]
            self.page = json.loads(out).get("secret") or self.page
            self.max_age = int(raw.split("Max-Age=")[1].split(";")[0])
        return r.status, out

    def json(self, method, path, body=None):
        st, out = self.req(method, path, body)
        return st, (json.loads(out) if st == 200 else out.decode())


def code(key, offset=0):
    secret = base64.b32decode(key + "=" * (-len(key) % 8))
    return signin.code_at(secret, int(time.time() // signin.STEP) + offset)


def set_up(port, link, name="Anna", pw=PW):
    b = Browser(port)
    st, info = b.json("POST", "/signin/link", {"link": link})
    assert st == 200, info
    st, got = b.json("POST", "/signin/setup", {"link": link, "name": name, "password": pw})
    assert st == 200, got
    assert got["otpauth"].startswith("otpauth://totp/") and got["key"] in got["otpauth"]
    st, done = b.json("POST", "/signin/setup/finish", {"link": link, "code": code(got["key"])})
    assert st == 200, done
    assert len(done["recovery"]) == 10 and b.cookie and b.page
    return b, got["key"], done["recovery"]


def sign_in(port, name="Anna", pw=PW, key=None, recovery=None, offset=1):
    b = Browser(port)
    st, got = b.json("POST", "/signin/password", {"name": name, "password": pw})
    assert st == 200, got
    second = {"half": got["half"], **({"recovery": recovery} if recovery else {"code": code(key, offset)})}
    st, out = b.json("POST", "/signin/code", second)
    assert st == 200, out
    return b, out


def test_set_up_sign_in_and_stay_signed_in_from_another_device(live):
    root, port = live
    link = signin.setup_link(root)
    first, key, _ = set_up(port, link)
    st, me = first.json("GET", "/session/me")
    assert st == 200, me
    assert me["login"] == "password" and me["person"] == "Anna" and me["password_login"]
    # a second browser on the network address: both steps, then signed in as Anna for 30 days (renewed on use)
    b, out = sign_in(port, key=key)
    assert out["person"] == "Anna" and not out["recovered"]
    # the cookie lives to the hard cap; the server record ends it sooner without use (R4.1a, ORCH-3714):
    # a cookie of IDLE_DAYS from sign-in would be dropped on day 30 although every day's use renewed the record
    assert b.max_age == dashlogin.CAP_DAYS * 86400
    st, me = b.json("GET", "/session/me")
    assert me["login"] == "password" and me["person"] == "Anna" and me["sid"]
    rows = dashlogin.list_sessions(root)
    assert {r["door"] for r in rows} == {"password"} and len(rows) == 2
    assert all(r["expires"] - int(time.time()) >= dashlogin.IDLE_DAYS * 86400 - 5 for r in rows)
    st, lst = b.json("GET", "/session/list")
    assert st == 200 and {r["person"] for r in lst["sessions"]} == {"Anna"}
    # nothing secret goes back on a list or a me
    assert PW not in json.dumps(lst) + json.dumps(me) and key not in json.dumps(lst)


def test_a_signed_in_person_acts_as_themselves(live):
    root, port = live
    b, _, _ = set_up(port, signin.setup_link(root))
    from orch_dashboard import tokenlogin

    class H:  # the request object tokenlogin reads
        pass

    h = H()
    h.root = root
    h.headers = {"Cookie": b.cookie, "X-Orch-Page": b.page}
    assert tokenlogin.person_of(h, tokenlogin.current(h)) == "Anna"


def test_a_password_person_acts_under_their_stable_id_and_reads_as_their_name(live):
    """ORCH-3473: the files keep `human:pw.p_…` (from the session record, never the request); pages show the
    current name, so a rename shows on old lines too."""
    root, port = live
    b, _, _ = set_up(port, signin.setup_link(root))
    from orch import people as core_people
    from orch import personid

    from orch_dashboard import actions, tokenlogin

    class H:
        pass

    h = H()
    h.root = root
    h.headers = {"Cookie": b.cookie, "X-Orch-Page": b.page}
    pid = signin.people(root)[0]["id"]
    label = tokenlogin.label_of(h, tokenlogin.current(h))
    assert label == "pw." + pid
    token = actions.REQUEST_PERSON.set(label)
    try:
        assert actions.actor(root) == "human:pw." + pid
        assert actions.actor_name(root) == "Anna"
    finally:
        actions.REQUEST_PERSON.reset(token)
    assert core_people.show(root, "human:pw." + pid) == "Anna"
    assert core_people.names(root)["pw." + pid] == "Anna"
    assert personid.names(root)["pw." + pid] == "Anna"  # kept on use: still readable once the person is gone


def test_recovery_code_then_a_new_authenticator(live):
    root, port = live
    _, key, codes = set_up(port, signin.setup_link(root))
    other, _ = sign_in(port, key=key)
    b, out = sign_in(port, recovery=codes[0])
    assert out["recovered"] and out["recovery_left"] == 9
    # fresh sign-in: the new authenticator needs no other code
    st, got = b.json("POST", "/signin/authenticator", {})
    assert st == 200, got
    st, done = b.json("POST", "/signin/authenticator/finish", {"code": code(got["key"])})
    assert st == 200 and len(done["recovery"]) == 10
    # this browser stays signed in, every other one of Anna's ends
    assert b.json("GET", "/session/me")[1]["login"] == "password"
    assert other.req("GET", "/session/me")[0] == 401  # signed out: the address asks for the sign-in again
    # the old codes no longer work, the new authenticator does
    signin.reset_memory()
    bad = Browser(port)
    half = bad.json("POST", "/signin/password", {"name": "Anna", "password": PW})[1]["half"]
    assert bad.json("POST", "/signin/code", {"half": half, "recovery": codes[1]})[0] == 403
    sign_in(port, key=got["key"])


def test_password_door_is_https_only_off_this_computer(live):
    root, port = live
    set_up(port, signin.setup_link(root))
    plain = Browser(port, scheme="http")
    st, out = plain.json("POST", "/signin/password", {"name": "Anna", "password": PW})
    assert st == 403 and "https" in out
    # this computer's own address works without https
    local = Browser(port, host=f"127.0.0.1:{port}", scheme="http")
    assert local.json("POST", "/signin/password", {"name": "Anna", "password": PW})[0] == 200


def test_wrong_tries_are_limited(live):
    root, port = live
    set_up(port, signin.setup_link(root))
    b = Browser(port)
    for _ in range(signin.FAIL_MAX):
        assert b.json("POST", "/signin/password", {"name": "Anna", "password": "wrong password!"})[0] == 403
    st, out = b.json("POST", "/signin/password", {"name": "Anna", "password": PW})
    assert st == 429 and "Wait" in out


def test_changes_need_a_fresh_sign_in_or_a_code(live, monkeypatch):
    root, port = live
    b, key, _ = set_up(port, signin.setup_link(root))
    monkeypatch.setattr(signin, "FRESH", 0)
    st, out = b.json("POST", "/signin/invite", {"name": "Ben"})
    assert st == 401 and "code" in out
    st, out = b.json("POST", "/signin/invite", {"name": "Ben", "code": code(key, 1)})
    assert st == 200 and out["fragment"].startswith("#setup=")


def test_invite_and_reset_by_a_person_who_manages_people(live):
    root, port = live
    owner, _, _ = set_up(port, signin.setup_link(root))
    st, inv = owner.json("POST", "/signin/invite", {"name": "Ben", "admin": False})
    assert st == 200
    ben, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Ben", pw="green door by the old mill")
    assert ben.json("GET", "/session/me")[1]["person"] == "Ben"
    st, ppl = owner.json("GET", "/signin/people")
    assert [p["name"] for p in ppl["people"]] == ["Anna", "Ben"] and "log" in ppl
    st, ppl_ben = ben.json("GET", "/signin/people")
    assert "log" not in ppl_ben and not ppl_ben["me"]["admin"]
    assert ben.json("POST", "/signin/invite", {"name": "Cleo"})[0] == 403
    ben_id = next(p["id"] for p in ppl["people"] if p["name"] == "Ben")
    st, rs = owner.json("POST", "/signin/reset", {"id": ben_id})
    assert st == 200 and rs["fragment"].startswith("#setup=")
    assert ben.req("GET", "/session/me")[0] == 401  # signed out everywhere


def test_invited_person_acts_only_under_the_invited_name(live):
    """Security review of #4157, M1: a changed name in the setup form is ignored; the invite fixes it."""
    root, port = live
    owner, _, _ = set_up(port, signin.setup_link(root))
    inv = owner.json("POST", "/signin/invite", {"name": "Ben"})[1]
    ben, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Anna2", pw="green door by the old mill")
    assert ben.json("GET", "/session/me")[1]["person"] == "Ben"


@pytest.mark.parametrize("how", ["remove", "reset"])
def test_removing_or_resetting_a_person_ends_the_ticket_page_keys_they_were_given(live, how):
    """ORCH-4976: the address of a ticket page's own files stops with the person it was given to."""
    root, port = live
    d = root / ".orch" / "tickets" / "t_abcdef" / "artifacts"
    d.mkdir(parents=True)
    (d / "page.html").write_text('<link rel="stylesheet" href="style.css">')
    (d / "style.css").write_text("body{color:red}")
    owner, _, _ = set_up(port, signin.setup_link(root))
    inv = owner.json("POST", "/signin/invite", {"name": "Ben"})[1]
    ben, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Ben", pw="green door by the old mill")

    def style_address(b):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/view/t_abcdef/artifacts/page.html", headers={"Host": HOST, "Cookie": b.cookie})
        r = c.getresponse()
        r.read()
        assert r.status == 302
        return r.getheader("Location").rsplit("/", 1)[0] + "/style.css"

    bens, owners = style_address(ben), style_address(owner)
    nobody = Browser(port)  # a sandboxed page's own files come without a cookie
    assert nobody.req("GET", bens)[0] == nobody.req("GET", owners)[0] == 200
    ids = {p["name"]: p["id"] for p in signin.people(root)}
    getattr(signin, how)(root, ids["Anna"], ids["Ben"])
    assert nobody.req("GET", bens)[0] == 401
    assert nobody.req("GET", owners) == (200, b"body{color:red}")


def test_a_manager_cannot_reset_the_owner(live):
    """Security review of #4157, M2: no reset link for the owner (or another manager) to a manager."""
    root, port = live
    owner, _, _ = set_up(port, signin.setup_link(root))
    inv = owner.json("POST", "/signin/invite", {"name": "Mia", "admin": True})[1]
    mia, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Mia", pw="green door by the old mill")
    owner_id = next(p["id"] for p in signin.people(root) if p["owner"])
    st, out = mia.json("POST", "/signin/reset", {"id": owner_id})
    assert st == 403 and "Only the owner" in out and "#setup=" not in out
    assert owner.json("GET", "/session/me")[1]["person"] == "Anna"  # still signed in


def test_a_password_session_cannot_take_another_persons_id(live):
    """Security review ORCH-3246, H1: a person who signed in with a password posts the owner's id (read from
    /signin/people) to /session/profile. Refused (the route is retired, ORCH-3034: 410); the session stays theirs
    and gets no owner rights."""
    root, port = live
    owner, _, _ = set_up(port, signin.setup_link(root))
    inv = owner.json("POST", "/signin/invite", {"name": "Ben", "admin": False})[1]
    ben, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Ben", pw="green door by the old mill")
    st, ppl = ben.json("GET", "/signin/people")
    me_before = ppl["me"]
    owner_id = next(p["id"] for p in ppl["people"] if p["name"] == "Anna")
    for body in ({"name": owner_id, "add": True}, {"name": owner_id}, {"name": "Anna", "add": True}):
        st, out = ben.json("POST", "/session/profile", body)
        assert st in (403, 410), (body, out)
    st, ppl = ben.json("GET", "/signin/people")
    assert ppl["me"] == me_before and not ppl["me"]["admin"] and "log" not in ppl
    assert ben.json("GET", "/session/me")[1]["person"] == "Ben"
    assert ben.json("POST", "/signin/invite", {"name": "Cleo", "admin": True})[0] == 403
    assert ben.json("POST", "/signin/reset", {"id": owner_id})[0] == 403
    rows = [r for r in dashlogin.list_sessions(root) if r["door"] == "password"]
    assert sorted(r["person"] for r in rows) == sorted([owner_id, me_before["id"]])
    # the profile list was not touched either
    from orch_dashboard import people

    assert owner_id not in people.load(root)["people"]


def test_core_never_changes_who_a_password_session_is(live):
    """ORCH-3246, H1 (second layer): the core has no way left to change who a session is (ORCH-3034 removed
    dashlogin.set_person with the profile picker)."""
    root, port = live
    owner, _, _ = set_up(port, signin.setup_link(root))
    inv = owner.json("POST", "/signin/invite", {"name": "Ben"})[1]
    ben, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Ben", pw="green door by the old mill")
    owner_id = next(p["id"] for p in signin.people(root) if p["owner"])
    ben_sid = ben.json("GET", "/session/me")[1]["sid"]
    assert not hasattr(dashlogin, "set_person")
    assert dashlogin.alive(root, ben_sid)["person"] != owner_id
    assert ben.json("GET", "/session/me")[1]["person"] == "Ben"


def test_a_self_reset_link_works(live):
    """Security review ORCH-3246, L1: a person who manages people resets their own sign-in; the link it gives
    is not dead (it used to need the maker's authenticator, which the reset itself removed)."""
    root, port = live
    owner, _, _ = set_up(port, signin.setup_link(root))
    owner_id = next(p["id"] for p in signin.people(root) if p["owner"])
    st, rs = owner.json("POST", "/signin/reset", {"id": owner_id})
    assert st == 200, rs
    link = rs["fragment"][len("#setup=") :]
    again, _, _ = set_up(port, link, pw="a brand new password here")
    assert again.json("GET", "/session/me")[1]["person"] == "Anna"


def test_new_authenticator_from_an_older_session(live, monkeypatch):
    """Review L3: the step-up code (old authenticator) at the start, the new one's first code at the end."""
    root, port = live
    b, key, _ = set_up(port, signin.setup_link(root))
    monkeypatch.setattr(signin, "FRESH", 0)
    assert b.json("POST", "/signin/authenticator", {})[0] == 401
    st, got = b.json("POST", "/signin/authenticator", {"code": code(key, 1)})
    assert st == 200, got
    st, done = b.json("POST", "/signin/authenticator/finish", {"code": code(got["key"])})
    assert st == 200 and len(done["recovery"]) == 10


def test_signed_in_routes_need_a_password_session(live):
    root, port = live
    set_up(port, signin.setup_link(root))
    anon = Browser(port)
    for path in pwlogin_signed_in():
        st, _ = anon.json("POST", path, {})
        assert st == 403, path
    assert anon.json("GET", "/signin/people")[0] in (401, 403)


def pwlogin_signed_in():
    from orch_dashboard import pwlogin

    return pwlogin.SIGNED_IN


# ORCH-3716 (develop) dropped the per-address limit of wrong password tries, so its proxy test is gone; the
# forwarded address is still read only from a proxy on this machine:


def test_orch_3706_the_forwarded_address_counts_only_from_a_proxy_on_this_machine():
    from email.message import Message

    from orch_dashboard import pwlogin

    class H:
        def __init__(self, peer, xff=None):
            self.client_address = (peer, 1)
            self.headers = Message()
            for v in xff or []:
                self.headers["X-Forwarded-For"] = v

    assert pwlogin._addr(H("127.0.0.1", ["1.2.3.4, 5.6.7.8"])) == "5.6.7.8"
    assert pwlogin._addr(H("::1", ["1.2.3.4", "2001:db8::1"])) == "2001:db8::1"
    assert pwlogin._addr(H("127.0.0.1", ["not an address"])) == "127.0.0.1"
    assert pwlogin._addr(H("127.0.0.1")) == "127.0.0.1"
    assert (
        pwlogin._addr(H("192.0.2.7", ["5.6.7.8"])) == "192.0.2.7"
    )  # a peer on the network never picks its key


@pytest.mark.parametrize("path", ["/api/term/stream", "/api/browse/stream"])
def test_a_sign_out_ends_only_the_open_streams_of_that_sign_in(live, monkeypatch, path):
    """ORCH-6113: an open terminal or browser view kept the first answer about its sign-in and went on after it
    was signed out. Ended: the streams of the sign-in that ended; the person's other device and another person
    keep theirs."""
    from orch_dashboard import browseview, termbridge

    class Watch(termbridge.Watch):
        def screen(self):
            return {"cols": 80, "rows": 24}, self.seq

    class Channel:
        @staticmethod
        def watch(d, stop_after=None, person=False):
            while True:
                yield {"type": "beat"}
                time.sleep(0.05)

    monkeypatch.setattr(termbridge, "join", lambda *a: Watch("sock", "t_abcdef"))
    monkeypatch.setattr(browseview, "_channel", lambda: Channel)
    monkeypatch.setattr(browseview, "run_dir", lambda root, ref: root)

    root, port = live
    phone, key, _ = set_up(port, signin.setup_link(root))
    laptop, _ = sign_in(port, key=key)
    inv = phone.json("POST", "/signin/invite", {"name": "Ben"})[1]
    ben, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Ben", pw="green door by the old mill")

    open_now, conns = {}, []

    def watch(name, b):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conns.append(c)
        c.request("GET", f"{path}?ticket=t_abcdef", headers={"Host": HOST, "Cookie": b.cookie})
        r = c.getresponse()
        assert r.status == 200 and r.readline().startswith(b"event:")
        open_now[name] = True

        def read():
            try:
                while r.readline():
                    pass
            except (OSError, ValueError, AttributeError):
                pass  # this test closed it
            open_now[name] = False

        threading.Thread(target=read, daemon=True).start()

    try:
        for name, b in (("phone", phone), ("laptop", laptop), ("ben", ben)):
            watch(name, b)
        assert phone.req("POST", "/session/logout", {})[0] == 200
        end = time.monotonic() + 5
        while open_now["phone"] and time.monotonic() < end:
            time.sleep(0.05)
        assert open_now == {"phone": False, "laptop": True, "ben": True}
        time.sleep(1.5)  # they were asked again meanwhile
        assert open_now == {"phone": False, "laptop": True, "ben": True}
    finally:
        for c in conns:
            if c.sock is not None:
                c.sock.close()
            c.close()


@pytest.fixture
def shared_screen(monkeypatch):
    """The shared browser's private socket (ORCH-4536), a stand-in: .views = the browser's ends, .slow = control is
    still on its way, .left = a page that went away meanwhile."""
    import socket
    import types

    from orch_dashboard import browseview

    class Refused(Exception):
        pass

    fake = types.SimpleNamespace(views=[], asked=[], slow=False, waiting=threading.Event(), left=False)

    def connect(_root, control=None, gone=lambda: False):
        if fake.slow:
            fake.waiting.set()
            end = time.monotonic() + 10
            while time.monotonic() < end and not (left := gone()):
                time.sleep(0.05)
            fake.left = left
            raise Refused("No browser is open.")
        mine, far = socket.socketpair()
        fake.views.append(far)
        return mine

    def ask(_root, do, page="", epoch=0):
        fake.asked.append(do)
        return {"state": "helper", "epoch": 1, "mine": False}

    parts = {
        "screen": types.SimpleNamespace(connect=connect, ask=ask),
        "shared": types.SimpleNamespace(Refused=Refused),
    }
    monkeypatch.setattr(browseview, "_part", parts.get)
    yield fake
    for far in fake.views:
        far.close()


class ScreenView:
    """A signed-in browser's open view of the shared browser."""

    def __init__(self, port, b, mode="watch", given=None):
        if given is None:
            st, got = b.json("POST", "/api/browse/screen/pass", {"mode": mode, "ticket": "", "move": False})
            assert st == 200, got
            given = got["pass"]
        self.c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        h = {"Host": HOST, "Cookie": b.cookie or "", "X-Orch-Page": b.page or "", "X-Orch-Pass": given}
        self.c.request("GET", "/api/browse/screen/stream", headers=h)
        self.r = self.c.getresponse()
        self.status, self.said, self.over = self.r.status, [], threading.Event()
        if self.status == 200:
            threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        import struct

        try:
            while head := self.r.read(5):
                kind, n = struct.unpack(">BI", head)
                got = self.r.read(n)
                self.said.append(json.loads(got) if kind else got)
        except (OSError, ValueError, AttributeError, struct.error):
            pass  # this test closed it
        self.over.set()

    def until(self, kind):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            for d in list(self.said):
                if isinstance(d, dict) and d["type"] == kind:
                    return d
            time.sleep(0.02)
        raise AssertionError(f"no {kind}: {self.said}")

    def close(self):
        if self.c.sock is not None:
            self.c.sock.close()
        self.c.close()


def test_a_sign_out_ends_the_shared_browsers_view_of_that_sign_in_only(live, shared_screen):
    """ORCH-4536 with ORCH-6113: watching and controlling end within seconds of the sign-out, what the old sign-in
    still sends is refused, and the owner's other device goes on."""
    root, port = live
    phone, key, _ = set_up(port, signin.setup_link(root))
    laptop, _ = sign_in(port, key=key)
    st, left_over = phone.json(
        "POST", "/api/browse/screen/pass", {"mode": "control", "ticket": "", "move": True}
    )
    assert st == 200
    old = Browser(port)
    old.cookie, old.page = phone.cookie, phone.page
    views = [ScreenView(port, phone), ScreenView(port, phone, "control"), ScreenView(port, laptop)]
    try:
        streams = [v.until("hello")["stream"] for v in views]
        assert phone.req("POST", "/session/logout", {})[0] == 200
        for v in views[:2]:
            assert v.over.wait(4) and v.until("end")["why"] == "You are signed out."
        for far in shared_screen.views[:2]:
            far.settimeout(2)
            assert far.recv(1) == b""  # the browser's side is closed too
        for s in streams:  # its own views, and the other device's
            st, _ = old.req("POST", "/api/browse/screen/input", {"stream": s, "n": 0, "data": "AAAA"})
            assert st in (401, 403)
            st, _ = old.req("POST", "/api/browse/screen/act", {"stream": s, "action": "stop", "epoch": 1})
            assert st in (401, 403)
        assert "stop" not in shared_screen.asked
        late = ScreenView(port, old, given=left_over["pass"])  # a pass from before the sign-out
        views.append(late)
        assert late.status in (401, 403) and len(shared_screen.views) == 3
        time.sleep(1.5)  # it was asked again meanwhile
        assert not views[2].over.is_set()
        shared_screen.views[2].sendall(b"picture")
        end = time.monotonic() + 3
        while b"picture" not in views[2].said and time.monotonic() < end:
            time.sleep(0.02)
        assert b"picture" in views[2].said
    finally:
        for v in views:
            v.close()


def test_a_sign_out_while_control_is_on_its_way_never_gives_control(live, shared_screen):
    """Taking control waits up to 40 s for the helpers: the sign-out counts in that time too."""
    root, port = live
    shared_screen.slow = True
    phone, _, _ = set_up(port, signin.setup_link(root))
    v = ScreenView(port, phone, "control")
    try:
        assert shared_screen.waiting.wait(5)
        assert phone.req("POST", "/session/logout", {})[0] == 200
        assert v.over.wait(5) and shared_screen.left is True
        assert [d["type"] for d in v.said] == ["end"] and v.said[0]["why"] == "You are signed out."
    finally:
        v.close()


def test_another_person_neither_watches_nor_controls_the_shared_browser(live, shared_screen):
    """It shows the owner's signed-in sites: not for Ben, also with a pass or a view of the owner's."""
    root, port = live
    anna, _, _ = set_up(port, signin.setup_link(root))
    inv = anna.json("POST", "/signin/invite", {"name": "Ben"})[1]
    ben, _, _ = set_up(port, inv["fragment"][len("#setup=") :], name="Ben", pw="green door by the old mill")
    mine = ScreenView(port, anna)
    try:
        stream = mine.until("hello")["stream"]
        ask = {"mode": "watch", "ticket": "", "move": False}
        assert ben.req("POST", "/api/browse/screen/pass", ask)[0] == 403
        given = anna.json("POST", "/api/browse/screen/pass", ask)[1]["pass"]
        assert ScreenView(port, ben, given=given).status == 403
        assert ben.req("POST", "/api/browse/screen/input", {"stream": stream, "n": 0, "data": ""})[0] == 403
        act = {"stream": stream, "action": "stop", "epoch": 1}
        assert ben.req("POST", "/api/browse/screen/act", act)[0] == 403
        assert "screen" not in ben.json("GET", "/api/browse/list")[1]
        assert "stop" not in shared_screen.asked and len(shared_screen.views) == 1
    finally:
        mine.close()


def test_another_workspace_or_a_helper_without_a_sign_in_never_sees_the_shared_browser(live, shared_screen):
    """The owner's sign-in counts in its own workspace only, and a helper on this computer has none."""
    root, port = live
    other = root.parent / "other"
    (other / ".orch" / "tickets").mkdir(parents=True)
    srv = make_server(other, 0, orch_bin=None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ask = {"mode": "control", "ticket": "", "move": True}
    anna, _, _ = set_up(port, signin.setup_link(root))
    mine = ScreenView(port, anna)
    try:
        stream = mine.until("hello")["stream"]
        given = anna.json("POST", "/api/browse/screen/pass", ask)[1]["pass"]
        owner_there, _, _ = set_up(srv.server_address[1], signin.setup_link(other))
        for who in (owner_there, Browser(port), Browser(port, f"127.0.0.1:{port}", "http")):
            b = Browser(port, who.host, who.scheme)
            b.cookie, b.page = who.cookie, who.page
            assert b.req("GET", "/api/browse/list")[0] in (401, 403)
            assert b.req("POST", "/api/browse/screen/pass", ask)[0] in (401, 403)
            body = {"stream": stream, "n": 0, "data": "AAAA"}
            assert b.req("POST", "/api/browse/screen/input", body)[0] in (401, 403)
            act = {"stream": stream, "action": "stop", "epoch": 1}
            assert b.req("POST", "/api/browse/screen/act", act)[0] in (401, 403)
            assert ScreenView(port, b, given=given).status in (401, 403)
        # the pass names nothing there either: it was given for this workspace's sign-in
        assert ScreenView(srv.server_address[1], owner_there, given=given).status == 403
        assert "stop" not in shared_screen.asked and len(shared_screen.views) == 1
        assert not mine.over.is_set()
    finally:
        mine.close()
        srv.shutdown()
        srv.server_close()
