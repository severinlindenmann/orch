"""ORCH-3033 (Login 3): sign in to the dashboard through the relay (contracts/relay-signin.md). An in-process
fake relay (net.call_json replaced) runs the four /v1/signin endpoints and seals hand-overs with its own
Ed25519 key."""

import base64
import contextlib
import hashlib
import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from orch import dashlogin, net, signin, signin_relay
from orch import home as home_mod
from orch.errors import Refused

RELAY = "https://relay.example.org"
WS = "ws_pilatus"
ORIGIN = "https://dash.example.org"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class FakeRelay:
    """The relay side of the contract, in memory. `who` is the person the relay signs in next."""

    def __init__(self):
        self.sk = Ed25519PrivateKey.generate()
        self.flows, self.codes = {}, {}
        self.people = {"rp_anna1": {"name": "Anna", "right": "member", "gen": 0}}
        self.down = False
        self.ticket_edit = (
            None  # a function that changes the hand-over before it is sealed (tests of the checks)
        )
        self.calls = []
        self.handover = "sh_abc123"  # None: an older relay that sends none
        self.items = [
            {
                "id": "ws_pilatus",
                "name": "Pilatus",
                "icon": "code",
                "color": "indigo",
                "current": True,
                "dashboard_url": ORIGIN,
                "online": True,
                "last_seen": 1700000000,
                "web_app": False,
            },
            {
                "id": "ws_rigi",
                "name": "Rigi",
                "icon": None,
                "color": None,
                "current": False,
                "dashboard_url": None,
                "online": False,
                "last_seen": None,
                "web_app": True,
            },
        ]
        self.ended = False
        self.on_places, self.hide_fails = None, 0
        self.sent = []  # (path, headers, body) of the places calls

    def pub(self, sk=None) -> str:
        raw = (
            (sk or self.sk)
            .public_key()
            .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        )
        return b64u(raw)

    def call_json(self, method, url, headers=None, body=None, timeout=120, redirects=True, retry=True):
        assert url.startswith(RELAY + "/v1/signin/") and headers["X-Orch-Workspace"] == WS
        self.calls.append((method, url[len(RELAY) :], timeout))
        if self.down:
            err = Refused(f"Can't reach {RELAY} right now.")
            err.status = None
            raise err
        path = url[len(RELAY) :]
        if path == "/v1/signin/key":
            return 200, {"alg": "ed25519", "public_key": self.pub()}
        if path == "/v1/signin/flows":
            assert body["code_challenge_method"] == "S256" and body["return_to"].endswith(
                "/signin/relay/back"
            )
            fid = "sf_" + str(len(self.flows))
            self.flows[fid] = dict(body)
            return 201, {"flow": fid, "url": f"{RELAY}/signin/{fid}", "expires": int(time.time()) + 600}
        if path == "/v1/signin/exchange":
            got = self.codes.pop(body.get("code"), None)
            if got is None:
                return self._bad()
            flow, pid = got
            want = b64u(hashlib.sha256(body["code_verifier"].encode()).digest())
            if want != flow["code_challenge"]:
                return self._bad()
            p = self.people[pid]
            now = int(time.time())
            t = {"v": 1, "iss": RELAY, "aud": WS, "sub": pid, "name": p["name"], "right": p["right"]}
            t.update(nonce=flow["nonce"], iat=now, exp=now + 60, amr=["pwd", "otp"], gen=p.get("gen", 0))
            if self.ticket_edit:
                t = self.ticket_edit(t)
            text = json.dumps(t, separators=(",", ":"))
            got = {"ticket": text, "sig": b64u(self.sk.sign(text.encode())), "key": self.pub()}
            return 200, {**got, "handover": self.handover} if self.handover else got
        if path == "/v1/signin/places":
            self.sent.append((path, dict(headers), body))
            if self.ended:
                err = Refused("handover_ended")
                err.status = 403
                raise err
            if self.on_places:
                self.on_places()
            return 200, {"items": self.items}
        if path == "/v1/signin/places/hidden":
            self.sent.append((path, dict(headers), body))
            if self.hide_fails:
                err = Refused("x")
                err.status = self.hide_fails
                raise err
            return 200, {"id": body["workspace"], "hidden": body["hidden"]}
        if path == "/v1/signin/check":
            return 200, {"people": {pid: self.people.get(pid) for pid in body["people"]}}
        raise AssertionError(path)

    def _bad(self):
        err = Refused("invalid_grant")
        err.status = 400
        raise err

    def sign_in(self, url, pid="rp_anna1"):
        """The person signs in on the relay page of `url`: the code and state the browser brings back."""
        fid = url.rsplit("/", 1)[1]
        flow = self.flows[fid]
        code = "c" * 10 + fid.replace("_", "x") + "q" * 10
        self.codes[code] = (flow, pid)
        return code, flow["state"]


_FAKES: dict = {}


def fake(ws) -> FakeRelay:
    return _FAKES[str(ws)]


@pytest.fixture
def tws(tmp_path, monkeypatch):
    from orch import addons, tickets

    acct = tmp_path / "acct"
    ws = acct / ".orch-test" / "ws"
    (ws / ".orch" / "secrets").mkdir(parents=True)
    (acct / ".orch-test" / "home").mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    for k in ("ORCH_AGENT", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.setattr(tickets, "_helper_tool", lambda: None)
    monkeypatch.setattr(signin, "_owner_names", lambda root: {"severin"})
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})  # the relay add-on is on here
    (ws / ".orch" / "secrets" / "relay.json").write_text(
        json.dumps({"url": RELAY, "workspace": WS, "token": "orn_x"})
    )
    relay = FakeRelay()
    monkeypatch.setattr(net, "call_json", relay.call_json)
    signin_relay.turn_on(ws)
    signin_relay.reset_memory()
    _FAKES[str(ws)] = relay
    yield ws
    _FAKES.pop(str(ws), None)


def _begin(ws, origin=ORIGIN, pid="rp_anna1"):
    url, binding = signin_relay.start(ws, origin, "")
    code, state = fake(ws).sign_in(url, pid)
    return code, state, binding


def _sign_in(ws, **kw):
    code, state, binding = _begin(ws, **kw)
    return signin_relay.finish(ws, code, state, binding, host="dash.example.org")


def test_happy_path_signs_in_and_pins_the_key(tws):
    assert signin_relay.status(tws)["on"] and not signin_relay.status(tws)["key_pinned"]
    url, binding = signin_relay.start(tws, ORIGIN, "")
    assert url.startswith(RELAY + "/signin/sf_") and len(binding) >= 40
    flow = fake(tws).flows[url.rsplit("/", 1)[1]]
    assert flow["return_to"] == ORIGIN + "/signin/relay/back"
    code, state = fake(tws).sign_in(url)
    p = signin_relay.finish(tws, code, state, binding, host="dash.example.org")
    assert p == {
        "id": "rp_anna1",
        "name": "Anna",
        "right": "member",
        "iss": RELAY,
        "gen": 0,
        "origin": ORIGIN,
        "handover": "sh_abc123",
    }
    assert signin_relay.status(tws)["key_pinned"]
    # nothing secret of the flow is left on disk; the browser value only ever as its hash
    d = home_mod.key_dir(tws, create=False)
    flows = (d / signin_relay.FLOWS).read_text()
    assert binding not in flows and state not in flows and json.loads(flows)["flows"] == []
    s = dashlogin.open_relay_session(tws, p, "Safari on Mac")
    got = dashlogin.session(tws, s["cookie"], s["page"])
    assert got["door"] == "relay" and got["name"] == "Anna" and got["person"] == "rp_anna1"
    assert [r["door"] for r in dashlogin.list_sessions(tws)] == ["relay"]


def test_wrong_state_is_refused(tws):
    code, state, binding = _begin(tws)
    with pytest.raises(Refused, match="ended"):
        signin_relay.finish(tws, code, state[:-1] + ("A" if state[-1] != "A" else "B"), binding)
    with pytest.raises(Refused, match="ended"):
        signin_relay.finish(tws, code, "short", binding)


@pytest.mark.parametrize("binding", [None, "", "not-the-browser-value-at-all-xxxxxxxx"])
def test_missing_or_wrong_browser_value_is_refused_and_spends_the_flow(tws, binding):
    code, state, right = _begin(tws)
    with pytest.raises(Refused, match="another browser"):
        signin_relay.finish(tws, code, state, binding)
    with pytest.raises(Refused, match="ended"):  # the flow is gone: the right browser cannot use it either
        signin_relay.finish(tws, code, state, right)


def test_back_on_another_address_is_refused(tws):
    code, state, binding = _begin(tws)
    with pytest.raises(Refused, match="another browser"):
        signin_relay.finish(tws, code, state, binding, host="evil.example.org")


def test_a_flow_works_once(tws):
    code, state, binding = _begin(tws)
    signin_relay.finish(tws, code, state, binding)
    with pytest.raises(Refused, match="ended"):
        signin_relay.finish(tws, code, state, binding)


def test_an_old_flow_has_ended(tws, monkeypatch):
    code, state, binding = _begin(tws)
    later = int(time.time()) + signin_relay.FLOW_LIFE + 1
    monkeypatch.setattr(signin_relay, "_now", lambda: later)
    with pytest.raises(Refused, match="ended"):
        signin_relay.finish(tws, code, state, binding)


def test_pending_flows_are_capped(tws):
    for i in range(signin_relay.MAX_FLOWS + 5):
        signin_relay.start(tws, ORIGIN, f"203.0.113.{i}")  # many browsers (one address has a small budget)
    d = home_mod.key_dir(tws, create=False)
    assert len(json.loads((d / signin_relay.FLOWS).read_text())["flows"]) == signin_relay.MAX_FLOWS


@pytest.mark.parametrize(
    "edit",
    [
        lambda t: {**t, "nonce": "x" * 43},
        lambda t: {**t, "aud": "ws_other"},
        lambda t: {**t, "iss": "https://other-relay.example.org"},
        lambda t: {**t, "exp": int(time.time()) - 120, "iat": int(time.time()) - 180},
        lambda t: {**t, "iat": int(time.time()) + 300, "exp": int(time.time()) + 360},
        lambda t: {**t, "v": 2},
        lambda t: {**t, "sub": "p_123"},
        lambda t: {k: v for k, v in t.items() if k != "gen"},
        lambda t: {**t, "gen": -1},
        lambda t: {**t, "gen": True},
        lambda t: {**t, "gen": "3"},
    ],
    ids=[
        "nonce",
        "aud",
        "iss",
        "exp",
        "iat-future",
        "version",
        "sub",
        "no-gen",
        "gen-neg",
        "gen-bool",
        "gen-str",
    ],
)
def test_a_wrong_handover_field_is_refused(tws, edit):
    fake(tws).ticket_edit = edit
    with pytest.raises(Refused, match="could not be checked"):
        _sign_in(tws)
    assert dashlogin.list_sessions(tws) == []


def test_clock_skew_of_30_seconds_is_allowed(tws):
    fake(tws).ticket_edit = lambda t: {**t, "iat": t["iat"] + 20, "exp": t["iat"] - 20 + 60}
    assert _sign_in(tws)["id"] == "rp_anna1"


def test_no_right_is_refused(tws):
    fake(tws).people["rp_anna1"]["right"] = "read"
    with pytest.raises(Refused, match="did not give you a right"):
        _sign_in(tws)


def test_a_bad_seal_is_refused(tws, monkeypatch):
    real = fake(tws).call_json

    def broken(method, url, *a, **k):
        st, got = real(method, url, *a, **k)
        if url.endswith("/exchange"):
            raw = bytearray(base64.urlsafe_b64decode(got["sig"] + "=="))
            raw[0] ^= 1
            got["sig"] = b64u(bytes(raw))
        return st, got

    monkeypatch.setattr(net, "call_json", broken)
    with pytest.raises(Refused, match="could not be checked"):
        _sign_in(tws)
    assert not signin_relay.status(tws)["key_pinned"]  # nothing pinned from a failed check


def test_another_key_after_the_pin_is_refused_and_connect_clears_the_pin(tws, monkeypatch):
    _sign_in(tws)
    fake(tws).sk = Ed25519PrivateKey.generate()  # the relay (or someone in its place) has another key now
    with pytest.raises(Refused, match="connects the relay again"):
        _sign_in(tws)
    # `orch relay connect` again: the pin goes, the next sign-in pins the new key
    from orch import relay

    monkeypatch.setattr(net, "connect_service", lambda *a, **k: {"name": "Pilatus"})
    monkeypatch.setattr(relay, "refresh", lambda root: "")
    with contextlib.suppress(Exception):  # the rest of connect (keys, refresh) is not what is tested here
        relay.connect(tws, RELAY, WS, "orn_x")
    assert not signin_relay.status(tws)["key_pinned"]
    signin_relay.turn_on(tws)  # connect turned the door off: a person turns it on again
    assert _sign_in(tws)["id"] == "rp_anna1"


def test_connect_turns_the_door_off_ends_relay_sessions_and_says_the_next_step(tws, monkeypatch):
    """An agent may run `orch relay connect`: a new relay never inherits the owner's "on" (review finding)."""
    from orch import relay, signkey

    s = _session(tws)
    monkeypatch.setattr(net, "connect_service", lambda *a, **k: {"name": "Pilatus"})
    monkeypatch.setattr(relay, "refresh", lambda root: "")
    monkeypatch.setattr(signkey, "register", lambda root: (_ for _ in ()).throw(Refused("offline")))
    _, line = relay.connect(tws, RELAY, WS, "orn_x")
    assert "Sign in with the relay is now off" in line and "orch relay signin on" in line
    assert not signin_relay.door_on(tws) and not signin_relay.status(tws)["key_pinned"]
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
    with pytest.raises(Refused, match="does not sign in through the relay"):
        signin_relay.start(tws, ORIGIN, "")
    # connecting again while the door is off says nothing about sign-in
    _, line = relay.connect(tws, RELAY, WS, "orn_x")
    assert "Sign in with the relay" not in line


def test_turning_on_ends_every_password_session(tws):
    d = home_mod.key_dir(tws, create=False)
    signin_relay.turn_off(tws)
    dashlogin.open_password_session(tws, "p_anna", "Safari on Mac", gen=0)
    rel = dashlogin.open_relay_session(tws, {"id": "rp_x1234", "name": "X", "right": "member", "gen": 0})
    assert rel is not None
    doors = lambda: [r["door"] for r in dashlogin._load(d, dashlogin._SESSIONS, "sessions")]  # noqa: E731
    assert "password" in doors()
    signin_relay.turn_on(tws)
    assert "password" not in doors()


@pytest.mark.parametrize("name", [" Anna", "Anna ", "Anna  B", "Anna<b>", "A" * 41, ""])
def test_a_name_this_workspace_would_change_is_refused(tws, name):
    fake(tws).people["rp_anna1"]["name"] = name
    with pytest.raises(Refused, match="cannot show. Ask your relay admin to rename you"):
        _sign_in(tws)
    assert dashlogin.list_sessions(tws) == []


def test_a_reset_at_the_relay_ends_the_session(tws):
    s = _session(tws)
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    assert dashlogin.session(tws, s["cookie"], s["page"])  # the same gen: kept
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    fake(tws).people["rp_anna1"]["gen"] = 1  # the admin pressed Reset
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
    assert dashlogin.list_sessions(tws) == []
    assert _sign_in(tws)["gen"] == 1  # a new sign-in takes the new gen


def test_a_check_answer_without_gen_counts_as_no_answer(tws):
    s = _session(tws)
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    del fake(tws).people["rp_anna1"]["gen"]
    d = home_mod.key_dir(tws, create=False)
    row = next(r for r in dashlogin._load(d, dashlogin._SESSIONS, "sessions") if r["sid"] == s["sid"])
    assert row["gen"] == 0
    assert signin_relay.recheck(tws, row) == "offline"  # kept on its last good check, never let longer


def test_name_of_a_password_person_is_refused_unless_owner(tws, monkeypatch):
    monkeypatch.setattr(signin, "people", lambda root: [{"name": "Anna", "ready": True}])
    with pytest.raises(Refused, match="already has someone called Anna"):
        _sign_in(tws)
    fake(tws).people["rp_anna1"]["right"] = "owner"
    assert _sign_in(tws)["right"] == "owner"


def test_owner_name_at_this_computer_is_refused_unless_owner(tws):
    fake(tws).people["rp_sev01"] = {"name": "SEVERIN", "right": "member", "gen": 0}
    with pytest.raises(Refused, match="already has someone called SEVERIN"):
        _sign_in(tws, pid="rp_sev01")
    fake(tws).people["rp_sev01"]["right"] = "owner"
    assert _sign_in(tws, pid="rp_sev01")["name"] == "SEVERIN"


def _session(tws):
    p = _sign_in(tws)
    s = dashlogin.open_relay_session(tws, p, "Firefox on Linux")
    return s


def _age(tws, sid, seconds):
    d = home_mod.key_dir(tws, create=False)
    rows = dashlogin._load(d, dashlogin._SESSIONS, "sessions")
    for r in rows:
        if r["sid"] == sid:
            r["relay_checked"] -= seconds
    dashlogin._save(d, dashlogin._SESSIONS, "sessions", rows)


def test_check_on_use_ends_a_removed_person(tws):
    s = _session(tws)
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    fake(tws).people["rp_anna1"] = None
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
    assert dashlogin.list_sessions(tws) == []


def test_check_is_at_most_every_ten_minutes_and_takes_the_new_name(tws):
    s = _session(tws)
    fake(tws).calls.clear()
    assert dashlogin.session(tws, s["cookie"], s["page"])  # fresh: no question to the relay
    assert not any(c[1].endswith("/check") for c in fake(tws).calls)
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    fake(tws).people["rp_anna1"]["name"] = "Anna B"
    got = dashlogin.session(tws, s["cookie"], s["page"])
    assert got["name"] == "Anna B"
    assert [c for c in fake(tws).calls if c[1].endswith("/check")][0][2] <= 3  # a short wait
    # a wrong cookie with the right session id asks the relay nothing
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    fake(tws).calls.clear()
    assert dashlogin.session(tws, s["sid"] + ".wrong", s["page"]) is None
    assert fake(tws).calls == []


def test_unreachable_relay_keeps_the_session_at_most_24_hours(tws):
    s = _session(tws)
    fake(tws).down = True
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    assert dashlogin.session(tws, s["cookie"], s["page"])  # kept: last good check 10 minutes ago
    _age(tws, s["sid"], signin_relay.OFFLINE_MAX)
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None
    fake(tws).down = False  # back after more than 24 h: one more good check brings it back to life
    assert dashlogin.session(tws, s["cookie"], s["page"])


def test_door_off_refuses_start_and_ends_relay_sessions(tws):
    s = _session(tws)
    signin_relay.turn_off(tws)
    assert not signin_relay.door_on(tws)
    with pytest.raises(Refused, match="does not sign in through the relay"):
        signin_relay.start(tws, ORIGIN, "")
    assert dashlogin.session(tws, s["cookie"], s["page"]) is None


def test_unreachable_relay_at_start_says_so(tws):
    fake(tws).down = True
    with pytest.raises(signin_relay.Unreachable, match="cannot be reached"):
        signin_relay.start(tws, ORIGIN, "")


def test_an_address_the_relay_refuses_points_to_the_workspaces_tab(tws, monkeypatch):
    # ORCH-3439: the person learns where the admin sets it (Workspaces tab) and which address to set.
    f = fake(tws)
    real = f.call_json

    def refuse(method, url, *a, **k):
        if url.endswith("/v1/signin/flows"):
            err = Refused("no_address")
            err.status = 409
            raise err
        return real(method, url, *a, **k)

    monkeypatch.setattr(net, "call_json", refuse)
    with pytest.raises(Refused) as got:
        signin_relay.start(tws, ORIGIN, "")
    msg = str(got.value)
    assert (
        "open Workspaces on the relay admin page" in msg and f"add {ORIGIN} to its Dashboard addresses" in msg
    )


def test_turning_on_is_refused_under_an_agent_tool(tws, monkeypatch):
    from orch import pagelaunch, tickets

    signin_relay.turn_off(tws)
    monkeypatch.setattr(tickets, "_helper_tool", lambda: "claude-code")
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: False)
    with pytest.raises(Refused, match="Only a person"):
        signin_relay.turn_on(tws)
    assert not signin_relay.door_on(tws)


def test_turning_on_needs_a_connected_relay(tws):
    signin_relay.turn_off(tws)
    (tws / ".orch" / "secrets" / "relay.json").unlink()
    with pytest.raises(Refused, match="not connected"):
        signin_relay.turn_on(tws)


def test_the_door_is_closed_while_the_relay_add_on_is_off(tws, monkeypatch):
    from orch import addons

    monkeypatch.setattr(addons, "active", lambda root: {})
    assert not signin_relay.door_on(tws)
    with pytest.raises(Refused, match="does not sign in through the relay"):
        signin_relay.start(tws, ORIGIN, "")


def test_the_door_is_off_by_default(tws):
    d = home_mod.key_dir(tws, create=False)
    (d / signin_relay.SETTINGS).unlink()
    assert not signin_relay.door_on(tws) and not signin_relay.status(tws)["on"]


def test_login_status_names_the_relay_door_only_while_the_relay_is_on(tws, monkeypatch):
    from orch import addons, cli_status

    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    lines = cli_status.login_lines(tws)
    assert any("Sign in with relay.example.org" in x and "orch relay signin off" in x for x in lines)
    monkeypatch.setattr(addons, "active", lambda root: {})
    assert not any("relay" in x.lower() for x in cli_status.login_lines(tws))


def test_start_refuses_an_address_with_a_path(tws):
    with pytest.raises(Refused, match="cannot be used"):
        signin_relay.start(tws, ORIGIN + "/x", "")


# ---- ORCH-3980: the end branches of the relay session re-check ----------------------------------------


def _row(tws, sid):
    d = home_mod.key_dir(tws, create=False)
    return next((r for r in dashlogin._load(d, dashlogin._SESSIONS, "sessions") if r["sid"] == sid), None)


def test_recheck_ends_the_session_when_the_door_was_closed(tws, monkeypatch):
    s = _session(tws)
    monkeypatch.setattr(signin_relay, "door_on", lambda root: False)  # closed without turn_off's sweep
    assert signin_relay.recheck(tws, _row(tws, s["sid"])) == "end"
    assert _row(tws, s["sid"]) is None


def test_recheck_ends_a_session_made_with_another_relay(tws):
    s = _session(tws)
    row = _row(tws, s["sid"])
    assert row["iss"] == RELAY
    fake(tws).calls.clear()
    assert signin_relay.recheck(tws, {**row, "iss": "https://other-relay.example.org"}) == "end"
    assert _row(tws, s["sid"]) is None
    assert fake(tws).calls == []  # ended before asking any relay


@pytest.mark.parametrize("status", [401, 403])
def test_recheck_ends_the_session_when_the_relay_refuses_this_workspace(tws, monkeypatch, status):
    s = _session(tws)
    relay = fake(tws)

    def refused(method, url, *a, **k):
        if url.endswith("/v1/signin/check"):
            err = Refused("The relay refused this workspace's token.")
            err.status = status
            raise err
        return relay.call_json(method, url, *a, **k)

    monkeypatch.setattr(net, "call_json", refused)
    assert signin_relay.recheck(tws, _row(tws, s["sid"])) == "end"
    assert _row(tws, s["sid"]) is None


def test_recheck_keeps_the_session_on_a_server_error(tws, monkeypatch):
    s = _session(tws)

    def broken(*a, **k):
        err = Refused("The relay had a problem.")
        err.status = 502
        raise err

    monkeypatch.setattr(net, "call_json", broken)
    assert signin_relay.recheck(tws, _row(tws, s["sid"])) == "offline"
    assert _row(tws, s["sid"]) is not None


def test_recheck_drops_the_right_of_an_owner_made_member(tws):
    fake(tws).people["rp_anna1"]["right"] = "owner"
    s = _session(tws)
    assert _row(tws, s["sid"])["right"] == "owner"
    fake(tws).people["rp_anna1"]["right"] = "member"  # the relay admin lowered the right
    assert signin_relay.recheck(tws, _row(tws, s["sid"])) == "ok"
    assert _row(tws, s["sid"])["right"] == "member"
    _age(tws, s["sid"], signin_relay.CHECK_EVERY + 1)
    assert dashlogin.session(tws, s["cookie"], s["page"])["right"] == "member"


def test_recheck_ends_a_session_whose_right_is_gone(tws):
    s = _session(tws)
    fake(tws).people["rp_anna1"]["right"] = "none"  # no right the workspace knows
    assert signin_relay.recheck(tws, _row(tws, s["sid"])) == "end"
    assert _row(tws, s["sid"]) is None


# ---- a budget of starts per client address (ORCH-3684) ------------------------------------------------


def test_one_address_gets_its_budget_and_another_still_starts(tws):
    most = signin_relay.ADDR_STARTS[0][1]
    for _ in range(most):
        signin_relay.start(tws, ORIGIN, "203.0.113.9")
    with pytest.raises(signin_relay.TooMany) as e:
        signin_relay.start(tws, ORIGIN, "203.0.113.9")
    assert 0 < e.value.wait <= signin_relay.ADDR_STARTS[0][0] + 1
    url, _ = signin_relay.start(tws, ORIGIN, "198.51.100.7")
    assert url.startswith(RELAY + "/signin/")


def test_the_budget_frees_up_after_its_window(tws, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(signin_relay.time, "monotonic", lambda: clock[0])
    (short, few), (long, most) = signin_relay.ADDR_STARTS
    for i in range(most):
        if i and i % few == 0:
            clock[0] += short  # the short window is over: the next few may start
        signin_relay.start(tws, ORIGIN, "203.0.113.9")
    clock[0] += short
    with pytest.raises(signin_relay.TooMany):  # the hour's budget is used up
        signin_relay.start(tws, ORIGIN, "203.0.113.9")
    clock[0] = 1000.0 + long + 1
    signin_relay.start(tws, ORIGIN, "203.0.113.9")


def test_an_ipv6_network_shares_one_budget():
    k = signin_relay.addr_key
    assert k("2001:db8:1:2::1") == k("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert k("2001:db8:1:3::1") != k("2001:db8:1:2::1")
    assert k("::ffff:203.0.113.9") == k("203.0.113.9") == "203.0.113.9"
    assert k("fe80::1%en0") == "fe80::/64"


def test_a_refused_origin_does_not_spend_the_budget(tws):
    for _ in range(10):
        with pytest.raises(Refused, match="cannot be used"):
            signin_relay.start(tws, ORIGIN + "/x", "203.0.113.9")
    signin_relay.start(tws, ORIGIN, "203.0.113.9")


def test_a_start_the_relay_did_not_take_does_not_count(tws):
    fake(tws).down = True
    for _ in range(10):
        with pytest.raises(signin_relay.Unreachable):
            signin_relay.start(tws, ORIGIN, "203.0.113.9")
    fake(tws).down = False
    signin_relay.start(tws, ORIGIN, "203.0.113.9")


def test_an_unknown_address_is_not_counted(tws):
    for _ in range(signin_relay.ADDR_STARTS[1][1] + 2):
        signin_relay.start(tws, ORIGIN, "")


def test_callers_with_no_known_address_share_one_budget(tws):
    for _ in range(signin_relay.UNKNOWN_STARTS[0][1]):
        signin_relay.start(tws, ORIGIN, signin_relay.UNKNOWN)
    with pytest.raises(signin_relay.TooMany):
        signin_relay.start(tws, ORIGIN, signin_relay.UNKNOWN)
    signin_relay.start(tws, ORIGIN, "198.51.100.7")


# ---- the person's other workspaces (ORCH-4249) ----


def _places_session(tws):
    signin_relay.forget_places()
    return dashlogin.open_relay_session(tws, _sign_in(tws), "Firefox on Linux")


def test_the_handover_is_kept_in_the_session_only_and_never_shown(tws):
    s = _places_session(tws)
    assert dashlogin.relay_handover(tws, s["sid"]) == "sh_abc123"
    got = dashlogin.session(tws, s["cookie"], s["page"])
    assert "handover" not in got and "sh_abc123" not in json.dumps(dashlogin.list_sessions(tws))


@pytest.mark.parametrize("bad", ["x_abc123", "sh_", "sh_ab", "sh_" + "a" * 101, "sh_a b c", 5, ["sh_abc"]])
def test_a_badly_formed_handover_is_dropped(tws, bad):
    fake(tws).handover = bad
    p = _sign_in(tws)
    assert "handover" not in p
    s = dashlogin.open_relay_session(tws, p, "")
    assert dashlogin.relay_handover(tws, s["sid"]) is None
    assert signin_relay.places(tws, {"sid": s["sid"]}) is None


def test_an_older_relay_without_a_handover_gives_no_places(tws):
    fake(tws).handover = None
    s = dashlogin.open_relay_session(tws, _sign_in(tws), "")
    assert signin_relay.places(tws, {"sid": s["sid"]}) is None
    assert not fake(tws).sent


def test_places_asks_with_the_handover_and_checks_every_field(tws):
    s = _places_session(tws)
    rows = signin_relay.places(tws, {"sid": s["sid"]})
    assert [r["name"] for r in rows] == ["Pilatus", "Rigi"]
    assert rows[0] == {
        "id": "ws_pilatus",
        "name": "Pilatus",
        "icon": "code",
        "color": "indigo",
        "current": True,
        "dashboard_url": ORIGIN,
        "online": True,
        "last_seen": 1700000000,
        "web_app": False,
        "hidden": None,  # an older relay says nothing: the switcher offers no Hide
    }
    assert rows[1]["dashboard_url"] is None and rows[1]["web_app"] is True
    assert fake(tws).sent[0][2] == {"handover": "sh_abc123"}


def test_places_drops_what_does_not_fit(tws):
    base = dict(fake(tws).items[0])
    fake(tws).items = [
        {**base, "id": "a", "dashboard_url": "http://evil.example.org"},  # not https: the address goes
        {**base, "id": "b", "dashboard_url": "https://user:pw@x.example.org"},
        {**base, "id": "c", "dashboard_url": "https://X.Example.org:443/path?q=1"},
        {**base, "id": "d", "icon": "Not An Icon", "color": "x" * 40},
        {**base, "id": "bad id"},
        {**base, "id": "e", "name": "\u202eevil\n" + "n" * 100},
        {**base, "id": "f", "name": 5},
        "nope",
    ]
    s = _places_session(tws)
    rows = {r["id"]: r for r in signin_relay.places(tws, {"sid": s["sid"]})}
    assert sorted(rows) == ["a", "b", "c", "d", "e"]
    assert rows["a"]["dashboard_url"] is None and rows["b"]["dashboard_url"] is None
    assert rows["c"]["dashboard_url"] == "https://x.example.org"
    assert rows["d"]["icon"] is None and rows["d"]["color"] is None
    assert rows["e"]["name"].startswith("evil") and len(rows["e"]["name"]) == 60


def test_places_has_at_most_200_rows(tws):
    base = fake(tws).items[0]
    fake(tws).items = [{**base, "id": f"w{i}", "name": f"W{i}"} for i in range(260)]
    s = _places_session(tws)
    assert len(signin_relay.places(tws, {"sid": s["sid"]})) == 200


def test_places_are_kept_for_a_minute_per_session(tws, monkeypatch):
    s = _places_session(tws)
    signin_relay.places(tws, {"sid": s["sid"]})
    signin_relay.places(tws, {"sid": s["sid"]})
    assert len(fake(tws).sent) == 1
    clock = [time.monotonic() + signin_relay.PLACES_FRESH + 1]
    monkeypatch.setattr(signin_relay.time, "monotonic", lambda: clock[0])
    signin_relay.places(tws, {"sid": s["sid"]})
    assert len(fake(tws).sent) == 2


def test_places_keep_the_last_good_list_while_offline_for_at_most_24_hours(tws, monkeypatch):
    s = _places_session(tws)
    first = signin_relay.places(tws, {"sid": s["sid"]})
    fake(tws).down = True
    start = time.monotonic()
    clock = [start + signin_relay.PLACES_FRESH + 1]
    monkeypatch.setattr(signin_relay.time, "monotonic", lambda: clock[0])
    assert signin_relay.places(tws, {"sid": s["sid"]}) == first
    clock[0] = start + signin_relay.OFFLINE_MAX + 5
    assert signin_relay.places(tws, {"sid": s["sid"]}) is None


def test_places_after_a_failure_wait_a_minute_before_asking_again(tws, monkeypatch):
    s = _places_session(tws)
    fake(tws).down = True
    clock = [time.monotonic()]
    monkeypatch.setattr(signin_relay.time, "monotonic", lambda: clock[0])
    signin_relay.places(tws, {"sid": s["sid"]})
    tries = len(fake(tws).calls)
    signin_relay.places(tws, {"sid": s["sid"]})
    assert len(fake(tws).calls) == tries  # no new request within PLACES_RETRY
    fake(tws).down = False
    clock[0] += signin_relay.PLACES_RETRY + 1
    assert signin_relay.places(tws, {"sid": s["sid"]})


def test_places_without_any_list_and_no_answer_is_none(tws):
    s = _places_session(tws)
    fake(tws).down = True
    assert signin_relay.places(tws, {"sid": s["sid"]}) is None


def test_an_ended_handover_drops_the_list_and_keeps_the_session(tws, monkeypatch):
    s = _places_session(tws)
    assert signin_relay.places(tws, {"sid": s["sid"]})
    fake(tws).ended = True
    later = time.monotonic() + 700
    monkeypatch.setattr(signin_relay.time, "monotonic", lambda: later)
    assert signin_relay.places(tws, {"sid": s["sid"]}) == []
    assert dashlogin.session(tws, s["cookie"], s["page"]) is not None  # /v1/signin/check decides that


def test_places_is_none_while_the_door_is_off(tws):
    s = _places_session(tws)
    signin_relay.turn_off(tws)
    assert signin_relay.places(tws, {"sid": s["sid"]}) is None


def test_places_for_a_session_that_is_not_a_relay_session_is_none(tws):
    assert signin_relay.places(tws, {"sid": "nope"}) is None
    assert signin_relay.places(tws, {}) is None


def _hidden(rows):
    return {r["id"]: r["hidden"] for r in rows}


def test_hide_goes_to_the_relay_and_the_kept_list_follows_at_once(tws):
    fake(tws).items = [{**i, "hidden": False} for i in fake(tws).items]
    s = _places_session(tws)
    me = {"sid": s["sid"]}
    assert _hidden(signin_relay.places(tws, me)) == {"ws_pilatus": False, "ws_rigi": False}
    assert signin_relay.hide_place(tws, me, "ws_rigi", True) == {"id": "ws_rigi", "hidden": True}
    assert fake(tws).sent[-1][2] == {"handover": "sh_abc123", "workspace": "ws_rigi", "hidden": True}
    assert _hidden(signin_relay.places(tws, me)) == {"ws_pilatus": False, "ws_rigi": True}
    assert len(fake(tws).sent) == 2  # the list was not asked again


def test_a_list_asked_before_a_hide_never_overwrites_it(tws, monkeypatch):
    fake(tws).items = [{**i, "hidden": False} for i in fake(tws).items]
    s = _places_session(tws)
    me = {"sid": s["sid"]}
    signin_relay.places(tws, me)
    clock = [time.monotonic() + signin_relay.PLACES_FRESH + 1]
    monkeypatch.setattr(signin_relay.time, "monotonic", lambda: clock[0])
    # the Hide comes while the list is on its way
    fake(tws).on_places = lambda: signin_relay.hide_place(tws, me, "ws_rigi", True)
    assert _hidden(signin_relay.places(tws, me))["ws_rigi"] is True


@pytest.mark.parametrize("status,words", [(403, "Sign in again"), (404, "Try again"), (500, "Try again")])
def test_a_refused_hide_says_why_and_changes_nothing(tws, status, words):
    fake(tws).items = [{**i, "hidden": False} for i in fake(tws).items]
    s = _places_session(tws)
    me = {"sid": s["sid"]}
    signin_relay.places(tws, me)
    fake(tws).hide_fails = status
    with pytest.raises(Refused, match=words):
        signin_relay.hide_place(tws, me, "ws_rigi", True)
    assert _hidden(signin_relay.places(tws, me))["ws_rigi"] is False


def test_hide_without_a_handover_is_refused(tws):
    fake(tws).handover = None
    s = dashlogin.open_relay_session(tws, _sign_in(tws), "")
    with pytest.raises(Refused, match="Sign in again"):
        signin_relay.hide_place(tws, {"sid": s["sid"]}, "ws_rigi", True)
    assert not fake(tws).sent


def test_a_first_list_that_crosses_a_hide_is_not_kept(tws):
    fake(tws).items = [{**i, "hidden": False} for i in fake(tws).items]
    s = _places_session(tws)
    me = {"sid": s["sid"]}
    fake(tws).on_places = lambda: signin_relay.hide_place(tws, me, "ws_rigi", True)
    signin_relay.places(tws, me)
    fake(tws).on_places = None
    fake(tws).items = [{**i, "hidden": i["id"] == "ws_rigi"} for i in fake(tws).items]
    assert _hidden(signin_relay.places(tws, me))["ws_rigi"] is True  # asked again at once
