"""ORCH-3034 (Login 4): the login token (ORCH-1035), the profile picker and the /go/ bookmark are retired.

A token login and a profile pick answer 410 with how to sign in now. A browser that logged in with a token before
the update keeps acting as the profile it picked until its token ends (behind the internal gateway and on direct
addresses, on any dashboard server); one without a profile is signed out. Every /go/ address opens the sign-in page
with a note, and the dashboard removes the old bookmark secret and (once unused) the tokens file when it starts."""

import hashlib
import http.client
import json
import secrets
import threading
import time

import pytest

pytest.importorskip("orch")

from orch import addons, dashlogin, pagelaunch, pagesession, tickets
from orch import home as home_mod

from orch_dashboard import actions, data, people, tokenlogin
from orch_dashboard.server import make_server

GATEWAY = "ws-orch.internal.severin.io"
# an action every signed-in person may do; answering a card reads whose card it is (ORCH-5001)
ACT = {"op": "log", "args": {"ticket": "t_abc123", "text": "x"}}


@pytest.fixture
def live(tmp_path, monkeypatch):
    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    root = acct / ".orch-test" / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    import subprocess

    calls = []

    def no_child(argv, *a, **k):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    servers = []

    def start(agent_started=False):
        monkeypatch.setattr(tickets, "agent_tool", (lambda: "claude") if agent_started else (lambda: None))
        srv = make_server(root, 0, orch_bin=pagesession.SELF)
        monkeypatch.setattr(tickets, "agent_tool", lambda: None)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]

    yield root, start, calls
    for srv in servers:
        srv.shutdown()
        srv.server_close()


def req(port, method, path, body=None, host=None, https=True, cookie=None, page=None, origin=True):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    host = host or GATEWAY
    h = {"Host": host}
    if origin:
        h["Origin"] = f"{'https' if https else 'http'}://{host}"
    if body is not None:
        h["Content-Type"] = "application/json"
    if cookie:
        h["Cookie"] = cookie
    if page:
        h["X-Orch-Page"] = page
    c.request(method, path, json.dumps(body) if body is not None else None, h)
    r = c.getresponse()
    return r.status, r.getheader("Set-Cookie"), r.read()


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def legacy(root, person="Anna", days_left=10) -> dict:
    """What an install before Login 4 left in the key folder after a token login (and a picked profile, unless
    `person` is None). Returns {sid, cookie (the Cookie header value), page, tid}."""
    if person and person not in people.load(root)["people"]:
        people.add(root, person)  # a picked profile was on the people list
    d = home_mod.key_dir(root)
    now = int(time.time())
    tid = secrets.token_hex(4)
    tf, sf = d / "dashboard-tokens.json", d / "dashboard-sessions.json"
    tokens = json.loads(tf.read_text())["tokens"] if tf.exists() else []
    tokens.append({"id": tid, "label": "", "sha256": _sha("odt_" + tid), "created": now - 60,
                   "expires": now + days_left * 86400, "revoked": False})  # fmt: skip
    home_mod._write_private(tf, json.dumps({"tokens": tokens}))
    sid = secrets.token_hex(8)
    cookie, page = f"{sid}.{secrets.token_urlsafe(32)}", secrets.token_urlsafe(32)
    sessions = json.loads(sf.read_text())["sessions"] if sf.exists() else []
    sessions.append({"sid": sid, "door": "token", "cookie_sha256": _sha(cookie), "page_sha256": _sha(page),
                     "token": tid, "created": now - 60, "last_used": now - 60,
                     "expires": now + days_left * 86400, "device": "Edge on Windows", "person": person})  # fmt: skip
    home_mod._write_private(sf, json.dumps({"sessions": sessions}))
    return {"sid": sid, "cookie": f"{dashlogin.cookie_name(root)}={cookie}", "page": page, "tid": tid}


def test_a_token_login_is_refused_with_how_to_sign_in_now(live):
    root, start, _ = live
    port = start()
    for token in ("odt_00000000_" + "A" * 43, "nope", ""):
        st, ck, body = req(port, "POST", "/session", {"login": token})
        assert st == 410 and ck is None and body.decode() == tokenlogin.TOKEN_RETIRED
    assert "orch login --status" in tokenlogin.TOKEN_RETIRED
    assert not (home_mod.key_dir(root) / "dashboard-sessions.json").exists()  # nothing was made
    # the fence still runs first: no Origin, or another site's, is refused as before
    assert req(port, "POST", "/session", {"login": "x"}, origin=False)[0] == 403


def test_no_profile_can_be_picked_any_more(live):
    root, start, calls = live
    port = start()
    people.add(root, "Severin")
    s = legacy(root, "Anna")
    for body in ({"name": "Severin"}, {"name": "Mallory", "add": True}):
        st, _, text = req(port, "POST", "/session/profile", body, cookie=s["cookie"], page=s["page"])
        assert st == 410 and text.decode() == tokenlogin.PROFILE_RETIRED
    assert "Mallory" not in people.load(root)["people"]
    # the computer's "You: ..." is never changed from such a browser either
    st, _, text = req(
        port, "POST", "/api/act", {"op": "person.set", "args": {"name": "Severin"}}, cookie=s["cookie"],
        page=s["page"],
    )  # fmt: skip
    assert st == 400 and text.decode() == tokenlogin.PROFILE_RETIRED and people.current(root) is None
    calls.clear()
    req(port, "POST", "/api/act", ACT, cookie=s["cookie"], page=s["page"])
    assert any("human:Anna" in argv for argv in calls)  # still Anna


def test_an_old_token_browser_keeps_its_profile_until_its_token_ends(live, monkeypatch):
    root, start, calls = live
    port = start()
    s = legacy(root, "Anna", days_left=2)
    st, _, body = req(port, "GET", "/session/me", cookie=s["cookie"], page=s["page"])
    me = json.loads(body)
    assert st == 200 and me["login"] == "token" and me["person"] == "Anna" and "needs_profile" not in me
    assert me["sign_in_page"] is True and "token_login" not in me
    assert req(port, "GET", "/api/state", cookie=s["cookie"])[0] == 200  # the cookie alone reads
    req(port, "POST", "/api/act", ACT, cookie=s["cookie"], page=s["page"])
    assert any("human:Anna" in argv for argv in calls)
    later = time.time() + 3 * 86400
    monkeypatch.setattr(dashlogin.time, "time", lambda: later)
    assert req(port, "GET", "/session/me", cookie=s["cookie"], page=s["page"])[0] == 401


def test_an_old_token_browser_without_a_profile_is_signed_out(live):
    root, start, calls = live
    port = start()
    s = legacy(root, None)
    assert req(port, "GET", "/session/me", cookie=s["cookie"], page=s["page"])[0] == 401
    st, _, _ = req(port, "POST", "/api/act", ACT, cookie=s["cookie"], page=s["page"])
    assert st in (401, 403) and not calls
    for path in ("/api/diag/report", "/api/term/keys"):
        assert req(port, "POST", path, {"x": 1}, cookie=s["cookie"], page=s["page"])[0] in (401, 403), path


def test_sign_out_ends_an_old_token_browser(live):
    root, start, _ = live
    port = start()
    s = legacy(root, "Anna")
    st, ck, _ = req(port, "POST", "/session/logout", {}, cookie=s["cookie"], page=s["page"])
    assert st == 200 and "Max-Age=0" in ck
    assert req(port, "GET", "/session/me", cookie=s["cookie"], page=s["page"])[0] == 401


def test_works_on_a_server_an_agent_started_and_after_a_restart_on_another_port(live):
    root, start, _ = live
    s = legacy(root, "Anna")
    port = start(agent_started=True)
    assert req(port, "GET", "/session/me", cookie=s["cookie"], page=s["page"])[0] == 200
    other = start()  # a new server on another port: the same browser is still signed in, with its profile
    st, _, body = req(other, "GET", "/session/me", cookie=s["cookie"], page=s["page"])
    assert st == 200 and json.loads(body)["person"] == "Anna"


def test_direct_address_over_http(live):
    root, start, _ = live
    port = start()
    s = legacy(root, "Anna")
    st, _, body = req(
        port, "GET", "/session/me", host="10.0.0.5:8791", https=False, cookie=s["cookie"], page=s["page"]
    )
    assert st == 200 and json.loads(body)["login"] == "token"


def test_the_sign_in_link_still_works(live):
    root, start, _ = live
    port = start()
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = req(port, "POST", "/session", {"token": tok}, host=f"127.0.0.1:{port}", https=False)
    assert st == 200 and ck.startswith(f"orch_page_dashboard_{port}=")
    cookie, page = ck.split(";")[0], json.loads(body)["secret"]
    st, _, body = req(
        port, "GET", "/session/me", host=f"127.0.0.1:{port}", https=False, cookie=cookie, page=page
    )
    assert st == 200 and json.loads(body)["login"] == "link"


def test_an_old_token_browser_cannot_make_the_sign_in_link_for_another_device(live):
    """Security finding of #3543: the link opens the sign-in link's own session, which is not tied to a
    profile and outlives the token. An old token browser never gets one."""
    root, start, _ = live
    port = start()
    s = legacy(root, "Anna")
    st, _, body = req(port, "POST", "/session/device-link", {}, cookie=s["cookie"], page=s["page"])
    assert st == 403 and b"launch" not in body
    # ORCH-2571: it is signed in, so the refusal never says "Sign in"; it says what works instead
    assert body.decode() == tokenlogin.NO_DEVICE_LINK and "token" not in body.decode()
    # no login at all keeps the sign-in sentence
    st, _, body = req(port, "POST", "/session/device-link", {})
    assert st == 403 and body.decode() == "Sign in to the dashboard, then try again."
    # the sign-in link's session still makes one
    tok = pagelaunch.write_launch_token(root, "dashboard")
    host = f"127.0.0.1:{port}"
    st, ck, body = req(port, "POST", "/session", {"token": tok}, host=host, https=False)
    assert st == 200
    st, _, body = req(
        port,
        "POST",
        "/session/device-link",
        {},
        host=host,
        https=False,
        cookie=ck.split(";")[0],
        page=json.loads(body)["secret"],
    )
    assert st == 200 and json.loads(body)["fragment"].startswith("#launch=")


@pytest.mark.parametrize("door", ["password", "relay"])
def test_a_password_or_relay_sign_in_is_not_told_to_log_in_with_a_token(live, monkeypatch, door):
    """ORCH-5599: these people signed in without a token; the refusal says how they get in on the other
    device."""
    _, start, _ = live
    port = start()
    cookie, page = _relay_signin(monkeypatch, "member", door=door)
    st, _, body = req(port, "POST", "/session/device-link", {}, cookie=cookie, page=page)
    said = body.decode()
    assert st == 403 and "launch" not in said
    assert said == tokenlogin.NO_DEVICE_LINK and "sign in the way you signed in here" in said
    assert "token" not in said.lower() and not said.startswith("Sign in to")


def test_a_frame_pass_of_an_old_token_browser_ends_with_it(live):
    from orch_dashboard import framepass

    root, _, _ = live
    s = legacy(root, "Anna")
    passes = framepass.FramePasses()
    header, file = passes.issue("focus", True, "tag", s["sid"])
    assert passes.owner(header) == s["sid"] and passes.owner(file) == s["sid"]
    assert passes.owner(passes.issue("focus", True, "tag")[0]) is None  # a sign-in link's pass has no owner
    assert dashlogin.alive(root, s["sid"])["sid"] == s["sid"]
    dashlogin.logout(root, s["sid"])
    assert dashlogin.alive(root, s["sid"]) is None
    assert dashlogin.alive(root, "../etc") is None


def test_a_token_frame_without_its_profile_cannot_act(live):
    """A frame pass of an old token browser whose profile was removed from the list never acts as anyone else."""
    from orch_dashboard import server as srv_mod

    root, _, _ = live
    s = legacy(root, "Anna")
    h = srv_mod.Handler.__new__(srv_mod.Handler)
    h._frame, h._frame_owner = ("focus", True), s["sid"]
    h._frame_person = None
    assert h._can_act() is False
    h._frame_person = "Anna"
    actions.REQUEST_PERSON.set(None)
    assert h._can_act() is True and actions.REQUEST_PERSON.get() == "Anna"
    actions.REQUEST_PERSON.set(None)


# ---- the /go/ bookmark is retired (ORCH-3034) ----


def _go(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    r.read()
    return r.status, {k.lower(): v for k, v in r.getheaders()}


def test_every_go_address_opens_the_sign_in_page_with_a_note(live):
    root, start, _ = live
    secret = secrets.token_urlsafe(32)
    key = home_mod.key_dir(root) / "go-dashboard.key"
    home_mod._write_private(key, secret + "\n")  # an old bookmark's secret
    port = start()
    assert not key.exists()  # removed when the dashboard starts (migration)
    answers = [_go(port, p) for p in (f"/go/{secret}", "/go/" + "x" * 43, "/go/", "/go/a/b")]
    for st, h in answers:
        assert st == 303 and h["location"] == "/#signin=bookmark", (st, h)
        assert h["referrer-policy"] == "no-referrer" and h["cache-control"] == "no-store"
        assert "set-cookie" not in h
    assert all(h["location"] == answers[0][1]["location"] for _, h in answers)  # the same for every address
    assert not (home_mod.key_dir(root) / "launch-dashboard.token").exists()  # no sign-in link was made
    assert not hasattr(pagelaunch, "standing_link_secret") and not hasattr(pagelaunch, "standing_link_ok")


def test_the_dashboard_start_removes_the_tokens_file_once_no_token_browser_is_left(live):
    root, start, _ = live
    tf = home_mod.key_dir(root) / "dashboard-tokens.json"
    s = legacy(root, "Anna")
    start()
    assert tf.exists()  # Anna is still signed in: kept
    dashlogin.logout(root, s["sid"])
    start()
    assert not tf.exists()


# ---- ORCH-1486: Settings, People is the owner's alone (review of #2269, Medium) ----

PEOPLE_ACTS = {
    "people.on": {},
    "people.add": {"name": "Max", "rights": ["write", "decide", "start"], "revision": 1},
    "people.rename": {"id": "pr_k3f9q2m1xa", "name": "Leana", "revision": 1},
    "people.rights": {"id": "pr_k3f9q2m1xa", "rights": ["write", "decide", "start"], "revision": 1},
    "people.remove": {"id": "pr_k3f9q2m1xa", "revision": 1},
    "people.tie": {"phone": "ph_lea00000001", "id": "pr_k3f9q2m1xa", "revision": 1},
    "people.cut": {"phone": "ph_lea00000001", "revision": 1},
}


def _ran_people(calls):
    return [argv for argv in calls if "people" in argv]


@pytest.mark.parametrize("op", sorted(PEOPLE_ACTS))
def test_an_old_token_browser_is_refused_on_every_people_action(live, op):
    root, start, calls = live
    port = start()
    people.add(root, "Lea")
    s = legacy(root, "Lea")
    st, _, body = req(
        port, "POST", "/api/act", {"op": op, "args": PEOPLE_ACTS[op]}, cookie=s["cookie"], page=s["page"]
    )
    assert st == 403 and b"Only the owner can change the people list" in body, (op, st, body)
    assert not _ran_people(calls)  # nothing ran


@pytest.mark.parametrize("op", sorted(PEOPLE_ACTS))
def test_without_a_sign_in_every_people_action_is_refused(live, op):
    """A helper (or anyone) calling the page's API without the person's session."""
    _root, start, calls = live
    port = start(agent_started=True)
    st, _, _ = req(port, "POST", "/api/act", {"op": op, "args": PEOPLE_ACTS[op]}, host=f"127.0.0.1:{port}")
    assert st in (401, 403), (op, st)
    assert not _ran_people(calls)


@pytest.mark.parametrize("op", sorted(PEOPLE_ACTS))
def test_the_sign_in_link_runs_every_people_action(live, op):
    from orch import pagelaunch

    root, start, calls = live
    port = start()
    tok = pagelaunch.write_launch_token(root, "dashboard")
    host = f"127.0.0.1:{port}"
    st, ck, body = req(port, "POST", "/session", {"token": tok}, host=host, https=False)
    assert st == 200
    cookie, page = ck.split(";")[0], json.loads(body)["secret"]
    req(
        port,
        "POST",
        "/api/act",
        {"op": op, "args": PEOPLE_ACTS[op]},
        host=host,
        https=False,
        cookie=cookie,
        page=page,
    )
    ran = _ran_people(calls)
    assert ran and ran[0][ran[0].index("people") + 1] == op.split(".")[1], (op, calls)


def test_no_add_on_frame_pass_may_change_the_people_list():
    """An add-on page's pass runs only its add-on's own list (framepass.FRAME_OPS); none lists a people action,
    and /api/act refuses people.* for any frame before that list is read."""
    from orch_dashboard import framepass

    for addon in framepass.FRAME_OPS:
        for op, args in PEOPLE_ACTS.items():
            assert framepass.op_refusal(addon, {"op": op, "args": args}), (addon, op)


def test_a_token_browser_child_carries_the_browser_marker_and_run_op_refuses(live):
    root, _, calls = live
    actions.REQUEST_PERSON.set("Lea")
    try:
        env = actions.human_env(root, pagesession.SELF)
        assert env[actions.BROWSER_ENV] == "Lea"
        for op, args in PEOPLE_ACTS.items():
            with pytest.raises(actions.NeedsPerson, match="Only the owner can change the people list"):
                actions.run_op(root, pagesession.SELF, op, args, session=True)
    finally:
        actions.REQUEST_PERSON.set(None)
    assert actions.BROWSER_ENV not in actions.human_env(root, pagesession.SELF)
    assert not _ran_people(calls)


# ---- ORCH-3279: a "!" line (run.local) is a shell with the owner's logins and keys: the sign-in link's only ----

LOCAL_ACTS = {
    "run.local": {"ticket": "t_abc123", "text": "id"},
    "run.local.stop": {"ticket": "t_abc123", "job": "j_abcdefghij"},
}


def _ran_local(calls):
    return [argv for argv in calls if "local" in argv or "local-stop" in argv]


@pytest.mark.parametrize("op", sorted(LOCAL_ACTS))
def test_a_token_login_with_a_profile_cannot_run_a_bang_command(live, op):
    root, start, calls = live
    port = start()
    s = legacy(root, "Lea")  # a token browser from before Login 4, its profile still picked
    cookie, page = s["cookie"], s["page"]
    st, _, body = req(port, "POST", "/api/act", {"op": op, "args": LOCAL_ACTS[op]}, cookie=cookie, page=page)
    assert st == 403 and b"Only the owner" in body, (op, st, body)
    assert not _ran_local(calls)  # nothing ran


@pytest.mark.parametrize("op", sorted(LOCAL_ACTS))
def test_a_token_login_from_another_address_cannot_run_a_bang_command(live, op):
    """The phone or another computer that signed in with a token before Login 4, on a direct address (no gateway)."""
    root, start, calls = live
    port = start()
    s = legacy(root, "Lea")
    kw = {"host": f"192.168.1.20:{port}", "https": False, "cookie": s["cookie"], "page": s["page"]}
    st, _, body = req(port, "POST", "/api/act", {"op": op, "args": LOCAL_ACTS[op]}, **kw)
    assert st == 403 and b"Only the owner" in body, (op, st, body)
    assert not _ran_local(calls)


@pytest.mark.parametrize("op", sorted(LOCAL_ACTS))
def test_without_a_sign_in_a_bang_command_is_refused(live, op):
    _root, start, calls = live
    port = start(agent_started=True)
    st, _, _ = req(port, "POST", "/api/act", {"op": op, "args": LOCAL_ACTS[op]}, host=f"127.0.0.1:{port}")
    assert st in (401, 403), (op, st)
    assert not _ran_local(calls)


def test_run_op_refuses_a_bang_command_for_a_token_browser_person(tmp_path):
    """The second wall: run_op itself, whoever calls it, refuses while the request carries a token profile."""
    tok = actions.REQUEST_PERSON.set("Lea")
    try:
        for op, args in LOCAL_ACTS.items():
            with pytest.raises(actions.NeedsPerson, match="Only the owner"):
                actions.run_op(tmp_path, pagesession.SELF, op, args, session=True)
    finally:
        actions.REQUEST_PERSON.reset(tok)


def test_the_sign_in_link_reaches_the_bang_command_and_its_list(live, monkeypatch):
    from orch import localrun, pagelaunch

    root, start, calls = live
    monkeypatch.setattr(localrun, "listing", lambda r, t: [{"id": "j_abcdefghij", "command": "id"}])
    port = start()
    tok = pagelaunch.write_launch_token(root, "dashboard")
    host = f"127.0.0.1:{port}"
    st, ck, body = req(port, "POST", "/session", {"token": tok}, host=host, https=False)
    assert st == 200
    kw = {"host": host, "https": False, "cookie": ck.split(";")[0], "page": json.loads(body)["secret"]}
    st, _, body = req(port, "POST", "/api/act", {"op": "run.local", "args": LOCAL_ACTS["run.local"]}, **kw)
    assert b"Only the owner" not in body and _ran_local(calls), (st, body, calls)
    st, _, body = req(port, "GET", "/api/jobs/t_abc123", **kw)
    assert st == 200 and json.loads(body)["jobs"][0]["id"] == "j_abcdefghij"


def test_a_token_login_sees_no_bang_commands(live, monkeypatch):
    """Low of ORCH-3279: the owner's command lines and their output stay with the sign-in link's session."""
    from orch import localrun

    root, start, _calls = live
    monkeypatch.setattr(localrun, "listing", lambda r, t: [{"id": "j_abcdefghij", "command": "id"}])
    port = start()
    s = legacy(root, "Lea")  # a token browser from before Login 4, its profile still picked
    cookie, page = s["cookie"], s["page"]
    st, _, body = req(port, "GET", "/api/jobs/t_abc123", cookie=cookie, page=page)
    assert st == 200 and json.loads(body) == {"jobs": []}


# ---- ORCH-4350: the owner's own relay or password sign-in runs "!" lines and command cards; others still not ----

OWNER_ACTS = {
    **LOCAL_ACTS,
    "terminal-typing.set": {"on": True},
}


def _relay_signin(monkeypatch, right, door="relay", person="rp_sev01"):
    """A relay sign-in record as orch.dashlogin keeps it (door relay, the right the relay gave); the record lookup
    is stood in for (the test home holds no sign-in keys). Returns (cookie, page key)."""
    from orch import personid

    rec = {
        "sid": "s_relay1",
        "door": door,
        "person": person,
        "name": "Sev",
        "right": right,
        "expires": int(time.time()) + 3600,
    }

    def from_headers(root, headers, need_page=True):
        if "orch_relay_test=c1" not in (headers.get("Cookie") or ""):
            return None
        return dict(rec) if not need_page or headers.get("X-Orch-Page") == "p1" else None

    monkeypatch.setattr(dashlogin, "from_headers", from_headers)
    monkeypatch.setattr(dashlogin, "alive", lambda root, sid: dict(rec) if sid == rec["sid"] else None)
    monkeypatch.setattr(personid, "remember", lambda *a, **k: None)
    return "orch_relay_test=c1", "p1"


def _envs(monkeypatch):
    """Record each orch call's argv and whether it carried a browser person (people.BROWSER_ENV)."""
    import subprocess

    seen = []

    def child(argv, *a, **k):
        seen.append((list(argv), actions.BROWSER_ENV in (k.get("env") or {})))
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", child)
    return seen


@pytest.mark.parametrize("op", sorted(OWNER_ACTS))
def test_the_owners_relay_sign_in_runs_a_bang_command_as_the_owner(live, monkeypatch, op):
    _root, start, _calls = live
    seen = _envs(monkeypatch)
    port = start()
    cookie, page = _relay_signin(monkeypatch, "owner")
    st, _, body = req(port, "POST", "/api/act", {"op": op, "args": OWNER_ACTS[op]}, cookie=cookie, page=page)
    assert b"Only the owner" not in body, (op, st, body)
    assert seen, (op, st, body)  # the orch command ran
    argv, browser = seen[-1]
    assert not browser  # the core's walls take it as the owner
    assert "human:relay.rp_sev01" in argv  # recorded under the owner's own sign-in


@pytest.mark.parametrize("op", sorted(OWNER_ACTS))
def test_another_persons_relay_sign_in_still_cannot_run_a_bang_command(live, monkeypatch, op):
    _root, start, _calls = live
    seen = _envs(monkeypatch)
    port = start()
    cookie, page = _relay_signin(monkeypatch, "member")
    st, _, body = req(port, "POST", "/api/act", {"op": op, "args": OWNER_ACTS[op]}, cookie=cookie, page=page)
    assert st == 403 and b"Only the owner" in body, (op, st, body)
    assert not seen


def test_the_owner_pass_opens_no_other_owner_only_op(live, monkeypatch):
    """The owner's relay sign-in is not the owner at this computer for the people list (ORCH-1486)."""
    _root, start, _calls = live
    seen = _envs(monkeypatch)
    port = start()
    cookie, page = _relay_signin(monkeypatch, "owner")
    st, _, body = req(
        port, "POST", "/api/act", {"op": "people.add", "args": {"name": "Eve"}}, cookie=cookie, page=page
    )
    assert st == 403 and not seen, (st, body)


def test_the_owners_relay_sign_in_sees_its_bang_commands(live, monkeypatch):
    from orch import localrun

    _root, start, _calls = live
    monkeypatch.setattr(localrun, "listing", lambda r, t: [{"id": "j_abcdefghij", "command": "id"}])
    port = start()
    for right, want in (("owner", 1), ("member", 0)):
        cookie, page = _relay_signin(monkeypatch, right)
        st, _, body = req(port, "GET", "/api/jobs/t_abc123", cookie=cookie, page=page)
        assert st == 200 and len(json.loads(body)["jobs"]) == want, (right, body)


def test_session_me_says_the_owner_for_the_owners_relay_sign_in(live, monkeypatch):
    _root, start, _calls = live
    port = start()
    for right, want in (("owner", True), ("member", False)):
        cookie, page = _relay_signin(monkeypatch, right)
        st, _, body = req(port, "GET", "/session/me", cookie=cookie, page=page)
        assert st == 200 and json.loads(body)["owner"] is want, (right, body)


def test_run_op_lets_the_owner_sign_in_through_only_with_the_owner_mark(tmp_path):
    """The second wall: a browser person without the server's owner mark is still refused."""
    tok = actions.REQUEST_PERSON.set("relay.rp_sev01")
    try:
        for op, args in OWNER_ACTS.items():
            with pytest.raises(actions.NeedsPerson, match="Only the owner"):
                actions.run_op(tmp_path, pagesession.SELF, op, args, session=True)
    finally:
        actions.REQUEST_PERSON.reset(tok)


def test_opening_a_file_is_noted_by_a_post_of_a_signed_in_browser_only(live):
    """ORCH-4981: a read request (a link preview, a prefetch) never counts as opened."""
    root, start, _ = live
    port = start()
    s = legacy(root, "Anna")
    art = root / ".orch" / "tickets" / "t_role01" / "artifacts"
    art.mkdir(parents=True)
    (art / "log.txt").write_text("x")
    noted = root / ".orch" / "addons" / "dashboard" / "file-opens.json"
    path = "/api/file-opened?t=t_role01&k=artifacts&n=log.txt"
    assert req(port, "GET", path, cookie=s["cookie"])[0] == 404 and not noted.exists()
    assert req(port, "POST", path)[0] == 403
    assert req(port, "POST", path, host=f"127.0.0.1:{port}", https=False)[0] == 403  # this computer too
    assert req(port, "POST", path, cookie=s["cookie"], origin=False)[0] == 403 and not noted.exists()
    assert req(port, "POST", path, cookie=s["cookie"])[0] == 204  # as the viewer sends it: the cookie alone
    assert "log.txt" in json.loads(noted.read_text())["files"]["t_role01"]
    assert req(port, "POST", path.replace("log.txt", "none.txt"), cookie=s["cookie"])[0] == 404


def test_two_people_are_two_callers_of_the_click_memory(live, monkeypatch):
    """ORCH-4981: a click id of one person tells another person nothing; the same person signed in again is one."""
    from orch_dashboard import server as server_mod

    root, start, _ = live
    port = start()
    anna, ben, again = legacy(root, "Anna"), legacy(root, "Ben"), legacy(root, "Anna")
    ran = []

    def run_op(*a, **k):
        ran.append(a)
        return 200, "ok", None

    monkeypatch.setattr(server_mod.actions, "run_op", run_op)
    act_id = "click-0123456789"

    def click(who):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": GATEWAY, "Origin": f"https://{GATEWAY}", "Content-Type": "application/json",
             "Cookie": who["cookie"], "X-Orch-Page": who["page"], "X-Orch-Act-Id": act_id}  # fmt: skip
        c.request("POST", "/api/act", json.dumps(ACT), h)
        r = c.getresponse()
        r.read()
        return r.status

    def state(who):
        path = f"/api/act/status?id={act_id}"
        return json.loads(req(port, "GET", path, cookie=who["cookie"], page=who["page"])[2])["state"]

    assert click(anna) == 200 and len(ran) == 1
    assert state(anna) == "done" and state(again) == "done" and state(ben) == "unknown"
    assert click(ben) == 400 and len(ran) == 1
    assert click(again) == 200 and len(ran) == 1  # the first result, nothing run twice


# ---- ORCH-4978: a click without the page key never runs as the computer's own person ----

KEYLESS_ACTS = {
    "ticket.new": {"title": "Spring campaign"},
    "ticket.paste": {"text": "Spring campaign"},
    "ticket.attach": {"ticket": "t_abc123", "files": [{"name": "a.md", "text": "x"}]},
    "ticket.edit": {"ticket": "t_abc123", "title": "Spring campaign"},
    "ticket.field": {"ticket": "t_abc123", "addon": "factory", "field": "size", "value": "S"},
    "ticket.patch": {"ticket": "t_abc123", "data": {"status": "done"}, "if_revision": 1},
    "log": {"ticket": "t_abc123", "text": "I accept this"},
    "check.add": {"ticket": "t_abc123", "text": "One more step"},
    "ref.add": {"ticket": "t_abc123", "target": "https://example.org/1"},
    "ref.rm": {"ticket": "t_abc123", "n": 1},
    "config.agent.test": {"name": "claude"},
}


def _other_signin(door, root, monkeypatch):
    """(cookie, page key, the name orch records) of a browser signed in as somebody who is not the owner."""
    if door == "token":
        s = legacy(root, "Anna")
        return s["cookie"], s["page"], "human:Anna"
    if door == "relay":
        return *_relay_signin(monkeypatch, "member"), "human:relay.rp_sev01"
    cookie, page = _relay_signin(monkeypatch, "member", door="password", person="p_0a1b2c3d4e5f")
    from orch import signin

    monkeypatch.setattr(signin, "person", lambda root, pid: {"name": "Anna", "owner": False})
    return cookie, page, "human:pw.p_0a1b2c3d4e5f"


@pytest.mark.parametrize("door", ["password", "relay", "token"])
@pytest.mark.parametrize("op", sorted(KEYLESS_ACTS))
def test_another_persons_click_without_the_page_key_is_refused(live, monkeypatch, op, door):
    root, start, calls = live
    people.add(root, "Severin")
    people.choose(root, "Severin")  # the computer's own person: who a click without a person would run as
    port = start()
    cookie, page, who = _other_signin(door, root, monkeypatch)
    calls.clear()
    body = {"op": op, "args": KEYLESS_ACTS[op]}
    # testing a helper tool is the owner's alone since ORCH-4980: anybody else is told so, with the key or without
    owner_only = op == "config.agent.test"
    said = "Only the owner " if owner_only else "Sign in to "
    for key in (None, "x" * 43):
        st, _, text = req(port, "POST", "/api/act", body, cookie=cookie, page=key)
        assert st == 403 and text.decode().startswith(said), (op, key, st, text)
    assert not calls
    st, _, text = req(port, "POST", "/api/act", body, cookie=cookie, page=page)
    if owner_only:
        assert st == 403 and text.decode().startswith(said) and not calls, (op, st, text)
        return
    assert st != 403, (op, st, text)
    ran = [argv for argv in calls if any(str(a).startswith("human:") for a in argv)]
    assert not any("human:Severin" in argv for argv in calls)
    # ticket.field stops earlier here (its add-on is not on in this workspace)
    assert op == "ticket.field" or (ran and all(who in argv for argv in ran)), (op, calls)
