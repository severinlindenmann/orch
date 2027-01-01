"""The dashboard's page session: launch token -> session cookie + page secret, loopback Host, no X-Forwarded-*,
the core run as `sys.executable -I -m orch` (never ORCH_BIN). Needs orch importable (runs from workspace/)."""

import http.client
import json
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("orch")
from orch import (
    addons,
    pagelaunch,
    pagesession,
)
from orch import home as orch_home

from orch_dashboard import actions, data
from orch_dashboard.server import make_server


@pytest.fixture
def live(tmp_path, monkeypatch):
    acct = tmp_path / "acct"
    (acct / ".orch-test").mkdir(
        parents=True
    )  # a test workspace pairs only with a test home (never the real one)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    import os

    for k in list(os.environ):
        if k.startswith("CODEX_") or k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ORCH_AGENT"):
            monkeypatch.delenv(k, raising=False)
    (acct / ".orch-test" / "home").mkdir()
    root = acct / ".orch-test" / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    monkeypatch.setenv("ORCH_BIN", "/tmp/planted-orch")  # must never be used

    # No child `orch` here: a child would see the REAL account home (pwd) and fall back to ~/.orch-tool.
    import subprocess

    def no_child(argv, *a, **k):
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    srv = make_server(root, 0, orch_bin=pagesession.SELF)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SERVERS[srv.server_address[1]] = srv
    yield root, srv.server_address[1]
    SERVERS.pop(srv.server_address[1], None)
    srv.shutdown()
    srv.server_close()


SERVERS = {}  # port -> the fixture's running server (a test may swap it for a restarted one)
SECRETS = {}  # cookie -> page secret of the sessions this module signed in


def post(port, path, body, headers=None, host=None, timeout=10):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    h = {
        "Host": host or f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
        **(headers or {}),
    }
    if "X-Orch-Page" not in h and h.get("Cookie") in SECRETS:  # a signed-in page sends its secret
        h["X-Orch-Page"] = SECRETS[h["Cookie"]]
    if h.get("X-Orch-Page") is None:
        h.pop("X-Orch-Page", None)  # {"X-Orch-Page": None} = a request with the cookie only
    c.request("POST", path, json.dumps(body), h)
    r = c.getresponse()
    return r.status, r.getheader("Set-Cookie"), r.read()


def session(root, port):
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = post(port, "/session", {"token": tok})
    assert st == 200
    cookie = ck.split(";")[0]
    SECRETS[cookie] = json.loads(body)["secret"]
    return cookie


def test_launch_token_bootstraps_the_cookie_once(live):
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, _ = post(port, "/session", {"token": tok})
    assert (
        st == 200
        and "HttpOnly" in ck
        and "SameSite=Strict" in ck
        and ck.startswith(f"orch_page_dashboard_{port}=")
    )
    assert post(port, "/session", {"token": tok})[0] == 403  # single use
    assert post(port, "/session", {"token": "x" * 30})[0] == 403


def test_session_cookie_is_secure_over_https_only(live):
    """Behind a TLS proxy the page-session cookie never travels over plain http; on http it has no Secure flag
    (the browser would drop it). The host name alone decides nothing (R4.1a)."""
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    _, plain, _ = post(port, "/session", {"token": tok})
    assert "Secure" not in plain
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, _ = post(
        port,
        "/session",
        {"token": tok},
        headers={"Origin": "https://dash.example.org:8791"},
        host="dash.example.org:8791",
    )
    assert st == 200 and ck.endswith("; Secure") and "HttpOnly" in ck and "SameSite=Strict" in ck


def test_answers_carry_the_default_headers(live):
    root, port = live
    cookie = session(root, port)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(
        "GET",
        "/api/state",
        headers={"Host": f"127.0.0.1:{port}", "Cookie": cookie, "Sec-Fetch-Site": "same-origin"},
    )
    r = c.getresponse()
    r.read()
    csp = r.getheader("Content-Security-Policy")
    for part in ("object-src 'self'", "base-uri 'none'", "form-action 'self'", "frame-ancestors 'self'"):
        assert part in csp, part
    assert (
        "unsafe-inline" not in csp and "script-src" not in csp
    )  # scripts only from this app (default-src 'self')
    assert r.getheader("Referrer-Policy") == "same-origin"
    assert r.getheader("X-Content-Type-Options") == "nosniff"
    assert len(r.headers.get_all("Referrer-Policy")) == 1


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},  # another website
        {"Origin": "null"},  # a sandboxed or file page
        {"Origin": None},  # no Origin: a script outside the browser
        {"Sec-Fetch-Site": "cross-site"},  # the browser says it came from elsewhere
        {"Sec-Fetch-Site": "same-site"},  # a sibling sub-domain
    ],
)
def test_a_planted_cross_site_post_is_refused_even_with_the_cookie(live, monkeypatch, headers):
    """CSRF: the session cookie and page secret alone never let another page act; the fence answers 403 first."""
    root, port = live
    ran = []

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **kw: ran.append(argv) or R())
    cookie = session(root, port)
    page_hdrs = {"Cookie": cookie, "X-Orch-Page": SECRETS[cookie], "Origin": f"http://127.0.0.1:{port}"}
    st, hdr, _ = _raw(port, "POST", "/api/act", ANSWER, {**page_hdrs, **headers})
    assert st == 403 and ran == [] and "set-cookie" not in hdr
    st, _, body = _raw(
        port, "POST", "/api/act", ANSWER, page_hdrs
    )  # the same click from the page itself runs
    assert st == 200 and ran, body


REMOTE = "dash.example.org:8791"  # a proxy in front, reached from another computer


def remote(cookie=None, **extra):
    """The headers a browser on another computer sends through a proxy that keeps the host name."""
    h = {
        "Host": REMOTE,
        "Origin": f"https://{REMOTE}",
        "X-Forwarded-For": "203.0.113.7",
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Host": REMOTE,
        "Forwarded": "for=203.0.113.7;proto=https",
        **extra,
    }
    if cookie:
        h["Cookie"] = cookie
    return h


def test_sign_in_and_every_click_work_through_a_proxy_from_another_computer(live, monkeypatch):
    """Owner rule (16 Nov): the sign-in is the ONLY check. Through a proxy, under a host name that is not this
    computer's, with proxy headers: the sign-in works, a person's click runs, reads work."""
    root, port = live
    ran = []

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **kw: ran.append(argv) or R())
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = post(port, "/session", {"token": tok}, remote())
    assert st == 200, body
    cookie = ck.split(";")[0]
    secret = json.loads(body)["secret"]
    st, _, body = post(
        port, "/api/act", {"op": "answer", "args": ANS}, remote(cookie, **{"X-Orch-Page": secret})
    )
    assert st == 200 and ran, body
    st, _, body = post(
        port, "/api/act", {"op": "answer", "args": ANS}, remote(cookie, **{"X-Orch-Page": None})
    )
    assert st == 403 and body.decode().startswith("Sign in to ")  # the cookie alone is still no session
    # reads under the proxy's host name: with the cookie yes, without it only the page shell (no data)
    get = lambda path, h: _raw(port, "GET", path, None, h)[0]
    assert get("/api/state", {"Host": REMOTE, "Cookie": cookie, "Sec-Fetch-Site": "same-origin"}) == 200
    assert get("/api/state", {"Host": REMOTE}) == 401  # well-formed name, no sign-in (ORCH-186)
    assert get("/", {"Host": REMOTE}) == 200
    assert get("/session.js", {"Host": REMOTE}) == 200
    assert get("/api/state", {"Host": "evil example"}) == 421


def test_a_read_without_sign_in_answers_401_with_the_sign_in_words(live):
    """ORCH-186: a well-formed host name that only lacks the sign-in is told to sign in (401), not 421."""
    _root, port = live
    st, headers, body = _raw(port, "GET", "/api/state", None, {"Host": REMOTE})
    assert st == 401
    assert body.decode().startswith("Sign in to ")  # session.js shows its sign-in notice for these words
    assert headers.get("www-authenticate") and headers.get("cache-control") == "no-store"
    assert b'"tickets"' not in body  # no data
    assert _raw(port, "GET", "/api/state", None, {"Host": "evil example"})[0] == 421  # malformed: misdirected


def test_click_without_a_session_is_watch_only(live, monkeypatch):
    _root, port = live
    ran = []
    monkeypatch.setattr(actions, "_run", lambda *a, **k: ran.append(a))
    st, _, _body = post(
        port,
        "/api/act",
        {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}},
    )
    assert st == 403 and ran == []


def test_click_with_session_runs_core_as_the_person_with_no_proof(live, monkeypatch):
    root, port = live
    ck = session(root, port)
    seen = {}

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    def fake(argv, **kw):
        seen.update(argv=argv, kw=kw)
        return R()

    monkeypatch.setattr(actions, "_run", fake)
    st, _, _ = post(
        port,
        "/api/act",
        {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}},
        {"Cookie": ck},
    )
    assert st == 200, seen
    # a plain person action: no proof flag, nothing on stdin, the same isolated core command
    assert (
        "--proof-stdin" not in seen["argv"]
        and "x" in seen["argv"]
        and seen["argv"][:5] == [*pagesession.argv0(pagesession.SELF)][:5]
    )
    assert seen["kw"]["stdin"] is not None and "input" not in seen["kw"]
    assert "ORCH_BIN" not in seen["kw"]["env"]


def test_two_loopback_servers_keep_independent_sessions(live, monkeypatch):
    """Cookies on 127.0.0.1 reach every loopback port: each server has its own `orch_page_<server>_<port>`, so
    signing in to one does not log the other out, and a cookie of one is not accepted by the other."""
    root, port = live
    srv2 = make_server(root, 0, orch_bin=pagesession.SELF)
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    try:
        port2 = srv2.server_address[1]
        ran = []

        class R:
            returncode, stdout, stderr = 0, "{}", ""

        monkeypatch.setattr(actions, "_run", lambda argv, **kw: ran.append(argv) or R())
        act = {
            "op": "answer",
            "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"},
        }
        ck1 = session(root, port)
        ck2 = session(root, port2)  # signing in to the second server ...
        assert (
            ck1.split("=")[0] == f"orch_page_dashboard_{port}"
            and ck2.split("=")[0] == f"orch_page_dashboard_{port2}"
        )
        both = f"{ck1}; {ck2}"  # ... leaves the first cookie in the browser jar (different names)
        page1, page2 = {"X-Orch-Page": SECRETS[ck1]}, {"X-Orch-Page": SECRETS[ck2]}  # each page's own secret
        assert post(port, "/api/act", act, {"Cookie": both, **page1})[0] == 200  # first still signed in
        assert post(port2, "/api/act", act, {"Cookie": both, **page2})[0] == 200
        n = len(ran)
        assert (
            post(port2, "/api/act", act, {"Cookie": ck1, **page2})[0] == 403
        )  # one's cookie is no session on the other
        assert post(port, "/api/act", act, {"Cookie": ck2, **page1})[0] == 403
        assert (
            post(port2, "/api/act", act, {"Cookie": ck2, **page1})[0] == 403
        )  # nor is one's secret the other's
        value1 = ck1.split("=", 1)[1]  # nor is its value under the other's name
        assert (
            post(port2, "/api/act", act, {"Cookie": f"orch_page_dashboard_{port2}={value1}", **page2})[0]
            == 403
        )
        assert (
            post(port2, "/api/act", act, {"Cookie": f"orch_page={value1}", **page2})[0] == 403
        )  # the old shared name
        assert len(ran) == n
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_two_people_signed_in_through_the_proxy_both_keep_working_across_a_restart(live, monkeypatch):
    """The live case of 16 Nov (ORCH-59/ORCH-39): the owner's browser and a second browser (the manager's tool,
    another device) sign in through the same proxy, the second one many times. Every sign-in hands out the SAME
    session, so none ends the other; a restart of the server (an update) keeps it, so no tab is told "orch
    restarted" and nobody has to sign in again. Only a sign-in link used twice ends the session."""
    root, port = live
    ran = []

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **kw: ran.append(argv) or R())

    def sign_in():
        tok = pagelaunch.write_launch_token(root, "dashboard")
        st, ck, body = post(port, "/session", {"token": tok}, remote())
        assert st == 200, body
        return remote(ck.split(";")[0], **{"X-Orch-Page": json.loads(body)["secret"]})

    owner = sign_in()
    others = [sign_in() for _ in range(5)]  # the second browser signs in again and again
    for who in (owner, *others):
        st, _, body = post(port, "/api/act", {"op": "answer", "args": ANS}, who)
        assert st == 200, body
    old = SERVERS[port]
    old.shutdown()
    old.server_close()
    new = _restart(port, root)  # e.g. `orch update` from a terminal: nobody clicked, nothing was handed over
    try:
        for who in (owner, others[-1]):
            st, _, body = post(port, "/api/act", {"op": "answer", "args": ANS}, who)
            assert st == 200 and b"restarted" not in body, body
    finally:
        new.shutdown()
        new.server_close()


def test_click_with_session_and_proxy_headers_acts(live, monkeypatch):
    root, port = live
    ran = []

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **kw: ran.append(argv) or R())
    ck = session(root, port)
    st, _, _ = post(
        port, "/api/act", {"op": "answer", "args": ANS}, {"Cookie": ck, "X-Forwarded-Host": "proxy"}
    )
    assert st == 200 and ran


def test_orch_bin_from_the_environment_is_ignored():
    argv = pagesession.argv0(pagesession.SELF)
    assert argv[1:5] == ["-I", "-P", "-m", "orch"] and argv[0] == pagesession.sys.executable


def test_second_use_of_a_link_ends_the_session_and_says_so(live):
    """Another browser (no session) opens a used link: the session it made ends. The browser that opened it
    again hears only that the link was used (it is not "someone else" to itself); the browser that was signed out
    by it hears that someone else tried (ORCH-3773)."""
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, _ = post(port, "/session", {"token": tok})
    assert st == 200
    st, _, body = post(port, "/session", {"token": tok})
    assert st == 403 and b"already used" in body and b"Someone else" not in body
    st, _, body = post(
        port,
        "/api/act",
        {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}},
        {"Cookie": ck.split(";")[0]},
    )
    assert st == 403 and b"Someone else tried" in body  # the first page's cookie no longer works


ACT = {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}}


def test_the_same_browser_opening_its_own_link_again_stays_signed_in(live, monkeypatch):
    """ORCH-3773: sign in with a link, then open the SAME link again in that browser (mail, bookmark, history).
    The browser holds the session the link made (cookie and page secret): nothing is revoked or set, no words."""
    root, port = live
    monkeypatch.setattr(
        actions, "_run", lambda argv, **kw: SimpleNamespace(returncode=0, stdout="{}", stderr="")
    )
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = post(port, "/session", {"token": tok})
    cookie = ck.split(";")[0]
    SECRETS[cookie] = json.loads(body)["secret"]
    st, ck2, body = post(port, "/session", {"token": tok}, {"Cookie": cookie})
    assert st == 200 and ck2 is None and json.loads(body) == {"kept": True}
    assert b"Someone else" not in body
    assert SERVERS[port].RequestHandlerClass.keywords["session"].revoked is False
    assert post(port, "/api/act", ACT, {"Cookie": cookie})[0] == 200  # still signed in
    # and again, any number of times
    assert post(port, "/session", {"token": tok}, {"Cookie": cookie})[0] == 200
    assert post(port, "/api/act", ACT, {"Cookie": cookie})[0] == 200


def test_another_browser_opening_a_used_link_ends_the_first_and_only_the_first_hears_someone_else(
    live, monkeypatch
):
    """ORCH-3773: a second browser opens the used link. It is told plainly that the link was used; the first
    browser's session ends and only it is told that someone else tried. A cookie without its page secret, or the
    session of ANOTHER link, is not the holder of this link's session."""
    root, port = live
    monkeypatch.setattr(
        actions, "_run", lambda argv, **kw: SimpleNamespace(returncode=0, stdout="{}", stderr="")
    )
    other = session(root, port)  # this browser signed in with a different link
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = post(port, "/session", {"token": tok})
    first = ck.split(";")[0]
    SECRETS[first] = json.loads(body)["secret"]
    st, _, body = post(
        port, "/session", {"token": tok}, {"Cookie": other}
    )  # holds a session, not this link's
    assert st == 403 and b"already used" in body and b"Someone else" not in body
    st, _, body = post(port, "/api/act", ACT, {"Cookie": first})
    assert (
        st == 403 and b"Someone else tried to use this sign-in link" in body
    )  # the first browser was signed out


def test_a_cookie_without_its_page_secret_does_not_keep_a_used_link(live):
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, _ = post(port, "/session", {"token": tok})
    cookie = ck.split(";")[0]
    st, _, body = post(port, "/session", {"token": tok}, {"Cookie": cookie, "X-Orch-Page": None})
    assert st == 403 and b"already used" in body
    assert SERVERS[port].RequestHandlerClass.keywords["session"].revoked is True


def test_a_link_that_no_longer_works_in_a_signed_in_browser_keeps_it_signed_in(live):
    """After a restart the server forgot which links were spent: the old link is refused by its token file, but a
    browser that holds a live session just goes on."""
    root, port = live
    cookie = session(root, port)
    st, _, body = post(port, "/session", {"token": "y" * 30}, {"Cookie": cookie})
    assert st == 200 and json.loads(body) == {"kept": True}
    st, _, body = post(port, "/session", {"token": "y" * 30})  # a browser with no session
    assert st == 403 and b"already used" in body


def test_a_watch_only_server_says_a_helper_started_it_not_that_the_link_was_used(live):
    """A server started from a helper session is watch-only; the words name that cause and the way out."""
    root, port = live
    SERVERS[port].RequestHandlerClass.keywords["session"].active = False
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = post(port, "/session", {"token": tok})
    assert st == 403 and ck is None
    assert body.decode() == pagesession.WATCH_ONLY_MSG and b"already used" not in body
    st, _, body = post(
        port,
        "/api/act",
        {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}},
    )
    assert st == 403 and b"watch-only" in body


def test_a_sandboxed_addon_page_cannot_use_the_session(live):
    """A page of a local add-on runs in an opaque origin: its requests carry Origin "null" and the fence refuses
    them, even with the person's cookie in the jar."""
    root, port = live
    ck = session(root, port)
    for op in ("update.start", "dashboard.restart", "link.stop"):
        st, _, _ = post(
            port,
            "/api/act",
            {"op": op, "args": {"id": "x"}},
            {"Cookie": ck, "Origin": "null", "Sec-Fetch-Site": "cross-site"},
        )
        assert st == 403


def test_resume_cookie_is_one_use_expires_and_only_after_a_click(live, monkeypatch):
    import time

    root, _ = live
    assert pagelaunch.write_resume_cookie(root, "dashboard", "c" * 40, "s" * 40)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + pagelaunch.RESUME_LIFE + 5)
    assert pagelaunch.take_resume_session(root, "dashboard") is None  # expired
    monkeypatch.setattr(time, "time", real)
    assert pagelaunch.take_resume_session(root, "dashboard") is None  # and the file is gone
    assert not pagelaunch.write_resume_cookie(root, "mine", "c" * 40, "s" * 40)  # a local add-on gets nothing
    assert not pagelaunch.write_resume_cookie(root, "dashboard", "c" * 40, "short")  # no secret, no resume
    assert pagelaunch.write_resume_cookie(root, "dashboard", "c" * 40, "s" * 40)
    assert pagelaunch.take_resume_session(root, "dashboard") == ("c" * 40, "s" * 40)
    assert pagelaunch.take_resume_session(root, "dashboard") is None  # one use


def test_print_launch_url_gives_the_page_a_session_once_and_reuse_revokes(live):
    """`orch start --print-launch-url` (test install, test folder) uses the ONE launch-token writer: the link it
    prints opens the page once; a second use of it revokes the session it made."""
    root, port = live
    url = pagelaunch.printable_launch_url(root, "dashboard", f"http://127.0.0.1:{port}")
    token = url.split("#launch=")[1]
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})  # the page loads (read-only, no cookie)
    assert c.getresponse().status == 200
    st, ck, _ = post(port, "/session", {"token": token})
    assert st == 200 and ck.startswith(f"orch_page_dashboard_{port}=")
    assert pagelaunch.LAUNCH_LIFE == 30 and not list(
        orch_home.key_dir(root).glob("launch-dashboard.token")
    )  # spent
    st, _, body = post(port, "/session", {"token": token})
    assert st == 403 and b"already used" in body and b"Someone else" not in body
    st, _, _ = post(
        port,
        "/api/act",
        {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}},
        {"Cookie": ck.split(";")[0]},
    )
    assert st == 403  # the first session is revoked


def test_the_printable_link_is_refused_outside_a_test_folder(live, monkeypatch):
    root, port = live
    monkeypatch.setattr(orch_home, "install_kind", lambda: "normal")
    with pytest.raises(orch_home.Refused):
        pagelaunch.printable_launch_url(root, "dashboard", f"http://127.0.0.1:{port}")


def test_update_result_is_shown_to_a_session_once(live):
    root, port = live
    pagelaunch.write_update_status(root, "failed", "The server said no.")

    def get(cookie=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request(
            "GET",
            "/api/update-status",
            headers={
                "Host": f"127.0.0.1:{port}",
                **({"Cookie": cookie, "X-Orch-Page": SECRETS[cookie]} if cookie else {}),
            },
        )
        r = c.getresponse()
        return r.status if r.status == 401 else json.loads(r.read())

    assert get() == 401  # no session: no read at all (ORCH-481), and nothing consumed
    ck = session(root, port)
    assert get(ck) == {"state": "failed", "reason": "The server said no."}
    assert get(ck) == {}  # once


# ---- 1.0a-3: every op that acts as the person needs the page session (watch-only without one) ---------------

TID = "t_abcdef"
ACT_ARGS = {
    "addon.dismiss": {"name": "insights"},
    "record.delete": {"ticket": "t_abcdef"},
    "copies.ask-update": {"ticket": "t_abcdef"},
    "link.extend": {"id": "f_abc", "days": 3},
    "link.stop": {"id": "f_abc"},
    "link.unpreview": {"id": "f_abc"},
    "link.pin": {"id": "f_abc"},
    "link.unpin": {"id": "f_abc"},
    "app.pin": {"name": "rust-test"},
    "app.unpin": {"name": "rust-test"},
    "app.restart": {"name": "rust-test"},
    "app.stop": {"name": "rust-test"},
    "app.delete": {"name": "rust-test"},
    "app.set": {"name": "rust-test", "auth": True},
    "app.env.unset": {"name": "rust-test", "var": "TOKEN"},
    "app.env.set": {"name": "rust-test", "var": "TOKEN", "value": "x"},
    "app.domain.set": {"name": "rust-test", "domain": "trip.example.com"},
    "app.domain.check": {"name": "rust-test"},
    "app.domain.remove": {"name": "rust-test"},
    "answer": {"ticket": TID, "question": "q1", "digest": "a" * 64, "answer": "x"},
    "question.discard": {"ticket": TID, "question": "q1", "digest": "a" * 64},
    "answer.take_back": {"ticket": TID, "question": "q1"},
    "request.reason": {"ticket": TID, "text": "Not this month"},
    "review.answer": {"ticket": TID, "key": "q1", "verdict": "ok", "digest": "a" * 64},
    "ticket.changes": {"ticket": TID, "text": "more"},
    "chat.say": {"text": "hi"},
    "chat.read": {"ticket": TID},
    "chat.make_ticket": {"id": "m_abcdefghijkl"},
    "chat.name": {"chat": "m_abcdefghijkl", "title": "Price list"},  # ORCH-4585: the list of chats
    "chat.pin": {"chat": "m_abcdefghijkl"},
    "chat.on": {"chat": "m_abcdefghijkl", "kind": "ticket", "id": TID},  # ORCH-4588: work on a ticket
    "chat.model": {"chat": "m_abcdefghijkl", "model": "fast"},
    "chat.delete": {"chat": "m_abcdefghijkl"},
    "chat.key.delete": {"id": "ck_0123456789abcdef"},  # ORCH-4590: Delete from the key store
    "chat.seen": {"chat": "m_abcdefghijkl"},
    "chat.rate": {"id": "m_abcdefghijkl", "value": "good"},
    "chat.again": {"id": "m_abcdefghijkl"},
    "chat.card": {"chat": "m_abcdefghijkl"},
    "chat.make": {"chat": "m_abcdefghijkl", "kind": "epic", "steps": ["Pick a host"]},
    "chat.unmake": {"chat": "m_abcdefghijkl"},
    "chat.move": {"id": "m_abcdefghijkl", "to": "chat"},  # ORCH-3060: Move / Undo in Chat
    "inbox.put": {"items": ["m_0123456789abcdef"], "ticket": TID},  # ORCH-4001: the Inbox
    # ORCH-4224: the Spaces list and a Space page
    "space.new": {"name": "Summer camp 2027"},
    "space.edit": {"space": "s_abc123", "goal": "Forty children"},
    "space.todo": {"space": "s_abc123", "text": "Book the bus"},
    "space.done": {"space": "s_abc123", "item": "d1"},
    "space.move": {"space": "s_abc123", "item": "d1", "stage": "later"},
    "space.remove": {"space": "s_abc123", "item": "d1"},
    "space.run": {"space": "s_abc123", "items": [{"item": "d1"}, {"item": "d2", "after": "d1"}]},
    "space.unrun": {"space": "s_abc123", "item": TID},
    "space.notes": {"space": "s_abc123", "text": "Two need gluten-free food."},
    "space.finish": {"space": "s_abc123"},
    "space.reopen": {"space": "s_abc123"},
    "space.lead": {"space": "s_abc123", "cmd": "start"},
    "inbox.new": {"items": ["b_0123456789abcdef"]},
    "inbox.forward": {"items": ["m_0123456789abcdef"], "to": ["ws_0123456789"]},  # ORCH-6211
    "inbox.delete": {"items": ["m_0123456789abcdef"]},
    "inbox.restore": {"items": ["m_0123456789abcdef"]},
    "inbox.back": {"items": ["m_0123456789abcdef"]},  # ORCH-4002: the Inbox page and Settings > Inbox
    "inbox.sort": {"sources": ["phone"], "on": True, "sure": 80},
    "inbox.space": {"items": ["m_0123456789abcdef"], "space": "s_abc123"},  # ORCH-6223
    "inbox.through": {"items": ["m_0123456789abcdef"]},
    "inbox.gatekeeper": {"on": True},
    "inbox.level": {"space": "s_abc123", "level": "suggest"},
    "inbox.rule": {"item": "m_0123456789abcdef", "space": "s_abc123"},
    "check.set": {"ticket": TID, "check": "c1", "done": True},
    "check.wont_do": {"ticket": TID, "check": "c1"},
    "ticket.model": {"ticket": TID, "model": "opus"},
    "ticket.kind": {"ticket": TID, "kind": "bug"},
    "ticket.choices": {"ticket": TID, "id": "way.table", "out": True},
    "ticket.order": {"lane": "ready", "tickets": [TID]},
    "check.reopen": {"ticket": TID, "check": "c1"},
    "check.edit": {"ticket": TID, "check": "c1", "text": "x"},
    "check.remove": {"ticket": TID, "check": "c1"},
    "check.move": {"ticket": TID, "check": "c1", "after": "c2"},
    "run.start": {"ticket": TID},
    "session.reopen": {"ticket": TID, "session": "s-1"},
    "session.pin": {"session": TID, "pinned": True},
    "session.name": {"session": TID, "name": "Lunch money"},
    "session.new": {"kind": "empty"},
    "mcp-app.choose": {"ticket": TID, "id": "0" * 20 + "-" + "a" * 8, "choice": "always"},
    "mcp-app.call": {"app": "a" * 64, "method": "tools/call", "name": "x", "arguments": {}},
    "run.stop": {"ticket": TID},
    "ticket.wait": {"ticket": TID, "clear": True},
    "run.interrupt": {"ticket": TID},
    "session.end": {"kind": "empty"},
    "session.bind": {"session": TID, "ticket": "t_bcdefg"},  # ORCH-3976
    "session.unbind": {"session": TID},
    "run.send": {"ticket": TID, "text": "x"},
    "pull.merge": {"ticket": TID, "url": "https://github.com/acme/app/pull/12", "head": "a" * 40},
    "run.take_back": {"ticket": TID, "id": "p_abcdef12"},
    "run.continue": {"ticket": TID, "text": "x", "id": "c-12345678"},
    "run.local": {"ticket": TID, "text": "echo hi"},
    "run.local.stop": {"ticket": TID, "job": "j_abcdefghij"},
    "card.once": {"ticket": TID, "key": "q1", "digest": "a" * 64, "confirmed": True},
    "card.term": {"ticket": TID, "key": "q1", "digest": "a" * 64},
    "card.said": {"ticket": TID, "key": "q1", "digest": "a" * 64, "worked": True},
    "card.stop": {"ticket": TID, "key": "q1"},
    "chat.term": {"ticket": TID, "text": "brew upgrade --cask codex"},
    "chat.term.stop": {"ticket": TID, "job": "j_abcdefghij"},
    "run.allow": {"ticket": TID, "job": "j_abcdefghij", "shown": "sh tools/hello.sh"},
    "run.allow.remove": {"entry": "a_0123456789"},
    "addon.start": {},
    "addon.act": {"addon": "scheduler", "verb": "pause", "target": TID},
    "config.agent": {"name": "claude"},
    "config.agent.add": {"name": "mine", "command": "mine {prompt}"},
    "config.permissions": {"mode": "auto"},
    "private.move": {},
    "private.allow": {"name": "mine", "key": "a" * 64},
    "addon.set": {"name": "scheduler", "on": True},
    "addon.uninstall": {"name": "scheduler"},
    "addon.link": {"do": "read", "link": "https://example.invalid/a.git"},
    "share.set": {"on": True},
    "workflow.set": {"on": True},
    "reviewer.set": {"on": True},
    "reviewer_mode.set": {"on": False},
    "reviewer.kinds": {"kinds": ["bug"]},
    "release_merge.set": {"on": False},
    "prepare.set": {"on": False},
    "people.on": {},
    "people.add": {"name": "Lea", "rights": ["write"], "revision": 1},
    "people.rename": {"id": "pr_k3f9q2m1xa", "name": "Leana", "revision": 1},
    "people.rights": {"id": "pr_k3f9q2m1xa", "rights": ["write", "decide"], "revision": 1},
    "people.remove": {"id": "pr_k3f9q2m1xa", "revision": 1},
    "people.tie": {"phone": "ph_lea00000001", "id": "pr_k3f9q2m1xa", "revision": 1},
    "people.cut": {"phone": "ph_lea00000001", "revision": 1},
    "auto_reviewer.set": {"on": False},
    "away.set": {"on": False},
    "manager.on": {"on": False},  # ORCH-4697
    "manager.may": {"task": "low", "level": "ask"},
    "manager.always": {"line": "del", "on": True},
    "manager.limit": {"dollars": 5},
    "manager.add": {
        "what": "Tell me what is due",
        "when": "day:08:00",
        "may": "tell",
        "model": "auto",
    },  # ORCH-4700
    "manager.remove": {"task": "own-1a2b3c"},
    "manager.setup": {"kind": "quiet", "picks": [{"n": 1, "may": "tell"}]},
    "manager.alone": {"task": "low", "action": "ready", "on": True},
    "manager.undo": {"id": "m_1a2b3c4d"},
    "manager.check": {"task": "low"},
    "review.undo": {"ticket": TID},
    "pause.resume": {},
    "live.set": {"max": 3},
    "setting.set": {"key": "workflow.decision_first", "value": "on"},
    "askwhen.set": {"lines": ["Money"]},
    "askwhen.reset": {},
    "prooflist.set": {"lines": ["code: tests"]},
    "prooflist.reset": {},
    "copies.set": {"mode": "off"},
    "workspace.set": {"field": "name", "text": "Demo"},
    "workspace.propose": {},
    "look.profile": {"service": "relay", "description": "Demo", "tags": ["a"]},
    "copies.clean": {},
    "triage.start": {"lanes": ["backlog"]},
    "triage.run": {},
    "triage.undo": {},
    "diag.set": {"on": False},
    "typing.set": {"on": True},
    "terminal-typing.set": {"on": True},
    "update.auto": {"on": True},
    "diag.delete_reports": {},
    "copies.remove_orphaned": {"ws8": "abcd1234"},
    "copies.retry": {"ticket": TID},
    "logins.check": {},
    "relay.connect": {
        "line": "orch relay connect https://relay.example --workspace ws_abcdefghij --token orn_" + "x" * 20
    },
    "relay.web_app": {"off": True},
    "copies.approve": {"ticket": TID, "tip": "a" * 40, "control_paths": 0, "paths_hash": "12345678"},
    "look.set": {"icon": "bolt", "color": "auto"},
    "look.shared": {"on": False},
    "look.previews": {"on": False},
    "chat.send_ws": {"workspace": "ws_abcdefghij", "text": "hi"},
    "chat.sync_ws": {},
    "group.say": {"ticket": TID, "text": "hi"},
    "group.share": {"ticket": TID, "file": "report.txt"},
    "group.add": {"ticket": TID, "workspace": "peer"},
    "group.remove": {"ticket": TID, "workspace": "peer"},
    "relay.reply": {"to": "peer", "message": "m_abcdefghijklmnop", "text": "ok"},
    "relay.topic": {"message": "m_abcdefghijklmnop", "title": "A topic"},
    "message.send": {"workspace": "peer", "text": "hi"},
    "checks.approve": {"name": "db-dev", "hash": "a" * 32},
    "logins.renew": {"name": "claude"},
    "logins.status": {"name": "claude"},
    "logins.cancel": {"name": "claude"},
    "logins.code": {"name": "claude", "value": "abc#def"},
    "logins.replace": {"name": "payments", "value": "new-key-value"},
    "mcp.ok": {"name": "docs", "seen": "0" * 16},
    "mcp.signin.start": {"name": "docs"},
    "mcp.signin.status": {"name": "docs"},
    "mcp.signin.paste": {
        "name": "docs",
        "id": "0" * 16,
        "value": "http://127.0.0.1:1/callback?code=c&state=s",
    },
    "mcp.signin.keep": {"name": "docs", "id": "0" * 16},
    "mcp.signin.cancel": {"name": "docs", "id": "0" * 16},
    "card.run": {"ticket": TID, "key": "q1", "digest": "a" * 64},
    "contact.accept": {"peer": "ws_abcdefghij", "fingerprint": " ".join(["ABCD"] * 8), "name": "Home"},
    "contact.withdraw": {"peer": "ws_abcdefghij"},
    "contact.take_back": {"grant": "g_0123456789abcdef"},
    "contact.give_always": {"peer": "ws_abcdefghij", "action": "make_ticket"},
    "webhook.off": {"id": "wh_abcdefghij"},  # ORCH-4577: Turn off on the Webhooks page
    "ticket.key": {"ticket": TID, "name": "shop-hook"},  # ORCH-3022: the Keys row's Remove
    # ORCH-4978: these ran with the cookie alone, as the computer's own person
    "ticket.new": {"title": "Spring campaign"},
    "ticket.paste": {"text": "Spring campaign"},
    "ticket.attach": {"ticket": TID, "files": [{"name": "a.md", "text": "x"}]},
    "ticket.edit": {"ticket": TID, "title": "Spring campaign"},
    "ticket.field": {"ticket": TID, "addon": "factory", "field": "size", "value": "S"},
    "ticket.patch": {"ticket": TID, "data": {"status": "done"}, "if_revision": 1},
    "log": {"ticket": TID, "text": "hi"},
    "check.add": {"ticket": TID, "text": "One more step"},
    "ref.add": {"ticket": TID, "target": "https://example.org/1"},
    "ref.rm": {"ticket": TID, "n": 1},
    "config.agent.test": {"name": "claude"},
}


def test_every_person_op_is_refused_without_a_session_and_starts_no_child(live, monkeypatch):
    import subprocess

    from orch_dashboard import actions as acts

    _root, port = live
    calls = []
    from orch_dashboard import data as dash_data

    monkeypatch.setattr(acts, "_run", lambda *a, **k: calls.append(a))  # module-local, never subprocess.run
    monkeypatch.setattr(dash_data, "_run", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append(a))
    missing = [op for op in acts.OPS if op not in ACT_ARGS]
    assert not missing, f"add valid args for: {missing}"
    for op, args in ACT_ARGS.items():
        st, _, body = post(port, "/api/act", {"op": op, "args": args})
        assert st == 403, (op, st, body)
    assert calls == []  # nothing was run for any of them


def test_every_person_op_runs_after_sign_in_through_a_proxy_from_another_computer(live, monkeypatch):
    """Owner rule (16 Nov): after the sign-in, NO action is limited to the computer orch runs on. Every person
    op of the table, sent through a proxy (a host name that is not this computer's, proxy headers), passes the
    check: none is refused for the session or for where the browser is."""
    import subprocess

    from orch_dashboard import actions as acts
    from orch_dashboard import data as dash_data

    root, port = live

    class R:
        returncode, stdout, stderr, pid = 0, "{}", "", 4242

        def wait(self, *a, **k):
            return 0

    class RawR(R):  # a call that asked for bytes (keeping a file on the ticket)
        stdout, stderr = b"{}", b""

    def run(*a, **k):
        return R() if k.get("text") or k.get("encoding") else RawR()

    monkeypatch.setattr(acts, "_run", run)
    monkeypatch.setattr(dash_data, "_run", run)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: R())
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = post(port, "/session", {"token": tok}, remote())
    assert st == 200, body
    person = remote(ck.split(";")[0], **{"X-Orch-Page": json.loads(body)["secret"]})
    for op, args in ACT_ARGS.items():
        st, _, body = post(port, "/api/act", {"op": op, "args": args}, person)
        assert st != 403 and not body.decode(errors="replace").startswith("Sign in to "), (op, st, body)


# ---- #539: the cookie alone is never a session (browsers send it to every loopback port) -------------------------

ANSWER = {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}}


def test_session_answer_hands_over_the_secret_in_the_body_not_in_a_cookie(live):
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, ck, body = post(port, "/session", {"token": tok})
    secret = json.loads(body)["secret"]
    assert st == 200 and len(secret) >= 40 and secret not in ck


@pytest.mark.parametrize(
    "body",
    [
        ANSWER,
        {"op": "update.start", "args": {}},
        *(
            {"op": op, "args": ACT_ARGS[op]}
            for op in ("ticket.patch", "log", "ticket.edit", "config.agent.test")
        ),
    ],
    ids=lambda b: b["op"],
)
def test_every_action_refuses_the_cookie_alone(live, monkeypatch, body):
    root, port = live
    ck = session(root, port)
    ran = []
    monkeypatch.setattr(actions, "_run", lambda *a, **k: ran.append(a))
    only_cookie = {
        "Cookie": ck,
        "X-Orch-Page": None,
    }  # what a foreign local page that got the cookie can send
    wrong = {"Cookie": ck, "X-Orch-Page": "x" * 43}
    for h in (only_cookie, wrong, {"Cookie": ck, "X-Orch-Page": ck.split("=", 1)[1]}):
        st, _, _ = post(port, "/api/act", body, h)
        assert st == 403, (body["op"], h)
    assert ran == []


def test_the_secret_with_the_cookie_still_acts(live, monkeypatch):
    root, port = live
    ck = session(root, port)

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    ran = []
    monkeypatch.setattr(actions, "_run", lambda argv, **k: ran.append(argv) or R())
    assert post(port, "/api/act", ANSWER, {"Cookie": ck})[0] == 200  # post() adds this session's secret
    assert len(ran) == 1


def test_a_secret_without_the_cookie_does_not_act(live, monkeypatch):
    root, port = live
    ck = session(root, port)
    ran = []
    monkeypatch.setattr(actions, "_run", lambda *a, **k: ran.append(a))
    assert post(port, "/api/act", ANSWER, {"X-Orch-Page": SECRETS[ck]})[0] == 403 and ran == []


def test_a_page_on_another_port_cannot_act_even_with_cookie_and_secret(live, monkeypatch):
    root, port = live
    ck = session(root, port)
    ran = []
    monkeypatch.setattr(actions, "_run", lambda *a, **k: ran.append(a))
    foreign = {"Cookie": ck, "Origin": f"http://127.0.0.1:{port + 1}", "Sec-Fetch-Site": "cross-site"}
    assert post(port, "/api/act", ANSWER, foreign)[0] == 403
    assert post(port, "/api/act", ANSWER, {"Cookie": ck, "Origin": f"http://localhost:{port + 1}"})[0] == 403
    assert ran == []


def test_update_status_needs_the_secret_too(live):
    root, port = live
    pagelaunch.write_update_status(root, "failed", "The server said no.")
    ck = session(root, port)

    def get(path, headers):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **headers})
        return json.loads(c.getresponse().read())

    assert get("/api/update-status", {"Cookie": ck}) == {}  # cookie only: nothing, and nothing consumed
    assert get("/api/update-status", {"Cookie": ck, "X-Orch-Page": SECRETS[ck]}) == {
        "state": "failed",
        "reason": "The server said no.",
    }


# ---- #539 (supervisor review): /session cannot be used by another local page; no secret leaks -----------------------


def _raw(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", **(headers or {})}
    h = {k: v for k, v in h.items() if v is not None}
    c.request(method, path, json.dumps(body) if body is not None else None, h)
    r = c.getresponse()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()


@pytest.mark.parametrize(
    "extra",
    [
        {"Origin": "http://127.0.0.1:1"},  # another loopback port
        {"Origin": "http://localhost:1"},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": None, "Sec-Fetch-Site": "cross-site"},
        {"Origin": None},  # a non-GET without Origin
        {"Sec-Fetch-Site": "cross-site"},
    ],
    ids=lambda e: ",".join(f"{k}={v}" for k, v in e.items()),
)
def test_session_refused_for_foreign_origin_missing_origin_or_wrong_host(live, extra):
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    base = {"Origin": f"http://127.0.0.1:{port}"}
    extra = {k: (v.replace("{PORT}", str(port)) if isinstance(v, str) else v) for k, v in extra.items()}
    st, hdr, body = _raw(port, "POST", "/session", {"token": tok}, {**base, **extra})
    assert st == 403 and b"secret" not in body and "set-cookie" not in hdr
    assert not any(k.startswith("access-control-") for k in hdr)
    st, _, body = _raw(
        port, "POST", "/session", {"token": tok}, base
    )  # the token was not spent by the refusals
    assert st == 200 and json.loads(body)["secret"]


def test_no_response_carries_cors_headers_and_preflight_is_refused(live):
    root, port = live
    ck = session(root, port)
    origin = {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    for method, path, body in (
        ("OPTIONS", "/session", None),
        ("OPTIONS", "/api/act", None),
        ("GET", "/api/state", None),
        ("GET", "/", None),
        ("POST", "/api/act", ANSWER),
        ("POST", "/session", {"token": "x" * 30}),
    ):
        st, hdr, _ = _raw(port, method, path, body, {**origin, "Cookie": ck})
        assert not any(k.startswith("access-control-") for k in hdr), (method, path)
        if method == "OPTIONS":
            assert st >= 400


def test_the_secret_never_appears_in_logs_urls_redirects_or_gets(live, capfd):
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, hdr, body = _raw(port, "POST", "/session", {"token": tok}, {"Origin": f"http://127.0.0.1:{port}"})
    secret = json.loads(body)["secret"]
    assert st == 200 and secret not in json.dumps(hdr)  # not in a header (Set-Cookie, Location, ...)
    assert "location" not in hdr
    ck = hdr["set-cookie"].split(";")[0]
    for path in ("/", "/api/state", "/api/notices", "/api/update-status", "/api/live", "/api/tickets"):
        st, hdr2, body2 = _raw(port, "GET", path, None, {"Cookie": ck, "X-Orch-Page": secret})
        assert secret.encode() not in body2 and secret not in json.dumps(hdr2), path
        assert "location" not in hdr2 and "access-control-allow-origin" not in hdr2
    post(port, "/api/act", ANSWER, {"Cookie": ck, "X-Orch-Page": secret})
    post(port, "/api/act", ANSWER, {"Cookie": ck, "X-Orch-Page": "x" * 43})
    out = capfd.readouterr()
    assert secret not in out.out and secret not in out.err and ck.split("=", 1)[1] not in out.err


def test_secret_compare_is_constant_time_and_rotates_with_the_session(live):
    import inspect

    src = inspect.getsource(pagesession.PageSession.authed)
    assert "compare_digest" in src and "self.secret" in src and "== self.secret" not in src
    root, port = live
    tok = pagelaunch.write_launch_token(root, "dashboard")
    st, hdr, body = _raw(port, "POST", "/session", {"token": tok}, {"Origin": f"http://127.0.0.1:{port}"})
    old_ck, old_secret = hdr["set-cookie"].split(";")[0], json.loads(body)["secret"]
    SECRETS[old_ck] = old_secret
    # a reused link revokes the session: the old cookie AND the old secret are dead, a new link gets a new secret
    st, hdr, _ = _raw(port, "POST", "/session", {"token": tok}, {"Origin": f"http://127.0.0.1:{port}"})
    assert st == 403 and "set-cookie" not in hdr
    tok2 = pagelaunch.write_launch_token(root, "dashboard")
    st, hdr, body = _raw(port, "POST", "/session", {"token": tok2}, {"Origin": f"http://127.0.0.1:{port}"})
    new_secret = json.loads(body)["secret"]
    assert st == 200 and new_secret and new_secret != old_secret
    new_ck = hdr["set-cookie"].split(";")[0]
    assert new_ck != old_ck
    assert (
        post(port, "/api/act", ANSWER, {"Cookie": old_ck, "X-Orch-Page": old_secret})[0] == 403
    )  # old pair dead
    assert (
        post(port, "/api/act", ANSWER, {"Cookie": new_ck, "X-Orch-Page": old_secret})[0] == 403
    )  # old secret dead


def test_every_dashboard_answer_forbids_framing_by_other_sites(live):
    """A foreign local page must not frame a signed-in dashboard tab (clickjacking with the page secret)."""
    _root, port = live
    for path in ("/", "/api/notices", "/nope"):
        _st, hdr, _ = _raw(port, "GET", path)
        assert "frame-ancestors 'self'" in hdr.get("content-security-policy", ""), path


ANS = {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}


def _answer(port, ck):
    return post(
        port,
        "/api/act",
        {"op": "answer", "args": {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}},
        {"Cookie": ck},
    )


def _restart(live_port, root):
    """What an update does to the server: the old one goes away, a new one binds the same port."""
    srv = make_server(root, live_port, orch_bin=pagesession.SELF)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_open_tab_keeps_its_session_after_an_addon_change_restart(live, monkeypatch):
    """An add-on add/remove (addon.set) restarts the services like an update: the click arms the same one-use
    resume, so the same tab's next action works on the restarted server without a reload."""
    from orch_dashboard import actions

    root, port = live
    ck = session(root, port)
    monkeypatch.setattr(actions, "run_op", lambda *a, **k: (200, "", None))
    st, _, _ = post(
        port, "/api/act", {"op": "addon.set", "args": {"name": "factory", "on": True}}, {"Cookie": ck}
    )
    assert st == 200
    assert list(orch_home.key_dir(root).glob("resume-dashboard.cookie"))  # armed before the op ran
    old = SERVERS[port]
    old.shutdown()
    old.server_close()
    new = _restart(port, root)
    try:
        st, _, body = _answer(port, ck)
        assert st != 403 and b"Reload" not in body
    finally:
        new.shutdown()
        new.server_close()


def test_an_addon_change_without_a_session_arms_nothing(live, monkeypatch):
    from orch_dashboard import actions

    root, port = live
    monkeypatch.setattr(actions, "run_op", lambda *a, **k: (200, "", None))
    post(
        port, "/api/act", {"op": "addon.set", "args": {"name": "factory", "on": True}}, {"X-Orch-Page": None}
    )
    assert not list(orch_home.key_dir(root).glob("resume-dashboard.cookie"))


def test_a_busy_port_does_not_spend_the_resume_file(live):
    root, port = live
    assert pagelaunch.write_resume_cookie(root, "dashboard", "c" * 40, "s" * 40)
    with pytest.raises(OSError):
        make_server(root, port, orch_bin=pagesession.SELF)  # the fixture's server still holds the port
    srv = make_server(root, 0, orch_bin=pagesession.SELF)  # the retry (auto-port) still adopts the session
    try:
        assert srv.RequestHandlerClass is not None
        assert (
            list(orch_home.key_dir(root).glob("resume-dashboard.cookie")) == []
        )  # spent by the server that bound
    finally:
        srv.server_close()


def test_an_unknown_session_is_asked_to_sign_in_never_told_orch_restarted(live):
    """ORCH-59/ORCH-39: nothing restarted, so no restart notice: a session this server does not know (another
    browser, an ended sign-in) is asked to sign in, in the same words as a page that never signed in."""
    root, port = live
    ck = session(root, port)
    stale = {"Cookie": ck, "X-Orch-Page": "z" * 43}  # a session this server never issued
    st, _, body = post(port, "/api/act", {"op": "answer", "args": ANS}, stale)
    assert st == 403 and body.decode() == pagesession.SIGNIN_MSG
    st, _, body = post(port, "/api/act", {"op": "update.start", "args": {}}, stale)
    assert st == 403 and body.decode() == pagesession.SIGNIN_MSG
    st, _, body = post(port, "/api/act", {"op": "answer", "args": ANS}, {"X-Orch-Page": None})
    assert st == 403 and body.decode() == pagesession.SIGNIN_MSG


def test_the_session_survives_a_restart_without_a_click(live):
    """A restart that nobody clicked (orch stop/start, a crash, an automatic update) keeps the sign-in: the
    restarted server on the same port knows the open tabs' session."""
    root, port = live
    ck = session(root, port)
    old = SERVERS[port]
    old.shutdown()
    old.server_close()
    new = _restart(port, root)
    try:
        st, _, body = post(port, "/api/act", {"op": "update.note.dismiss", "args": {}}, {"Cookie": ck})
        assert st == 200, body
    finally:
        new.shutdown()
        new.server_close()


def test_a_transient_read_failure_keeps_the_resume_file(live, monkeypatch):
    from orch import winacl

    root, _ = live
    assert pagelaunch.write_resume_cookie(root, "dashboard", "c" * 40, "s" * 40)
    real = orch_home._read_guarded

    def flaky(path):
        raise winacl.Unknown("try again")

    monkeypatch.setattr(orch_home, "_read_guarded", flaky)
    assert pagelaunch.take_resume_session(root, "dashboard") is None
    monkeypatch.setattr(orch_home, "_read_guarded", real)
    assert pagelaunch.take_resume_session(root, "dashboard") == ("c" * 40, "s" * 40)


def test_a_resume_file_that_cannot_be_removed_is_not_adopted(live, monkeypatch):
    """No replay: when the one use cannot be proven (the unlink fails), nothing is adopted."""
    root, _ = live
    assert pagelaunch.write_resume_cookie(root, "dashboard", "c" * 40, "s" * 40)
    f = orch_home.key_dir(root) / "resume-dashboard.cookie"
    real = type(f).unlink

    def deny(self, *a, **k):
        if self.name == f.name:
            raise PermissionError("in use")
        return real(self, *a, **k)

    monkeypatch.setattr(type(f), "unlink", deny)
    why = []
    assert pagelaunch.take_resume_session(root, "dashboard", why) is None and why
    monkeypatch.setattr(type(f), "unlink", real)


def test_settings_update_button_needs_a_session_and_starts_the_detached_update(live, monkeypatch):
    root, port = live
    from orch_dashboard import update

    started = {}

    def fake_start(argv, **kw):
        started.update(argv=argv)
        return 4343

    monkeypatch.setattr(update, "start_detached", fake_start)
    st, _, _ = post(port, "/api/act", {"op": "update.start", "args": {}})
    assert st == 403 and not started  # no session: a curl or an agent cannot update
    ck = session(root, port)
    st, _, body = post(port, "/api/act", {"op": "update.start", "args": {}}, {"Cookie": ck})
    assert st == 202 and b"Update started" in body
    assert started["argv"] == ["update"]


def test_switch_build_is_one_click_through_the_same_update(live, monkeypatch):
    # issue 957: Switch to release / development build runs the same detached `orch update`, with --to
    root, port = live
    from orch_dashboard import update

    started = {}
    monkeypatch.setattr(update, "start_detached", lambda argv, **kw: started.update(argv=argv) or 4344)
    st, _, _ = post(port, "/api/act", {"op": "update.start", "args": {"to": "development"}})
    assert st == 403 and not started  # a person's click only
    ck = session(root, port)
    st, _, _ = post(port, "/api/act", {"op": "update.start", "args": {"to": "feat/evil"}}, {"Cookie": ck})
    assert st == 400 and not started
    st, _, _ = post(port, "/api/act", {"op": "update.start", "args": {"to": "development"}}, {"Cookie": ck})
    assert st == 202 and started["argv"] == ["update", "--to", "development"]


def test_release_endpoint_gives_the_line_of_a_finished_ticket(live, monkeypatch):
    root, port = live
    from orch import released, tickets

    t = tickets.create(root, "Suggest button", "human:t")
    seen = []

    def line(ticket):
        seen.append(ticket.get("id"))
        return {"state": "installed", "release": 30, "text": "In release 30 (installed here)"}

    monkeypatch.setattr(released, "ticket_release", line)

    ck = session(root, port)

    def get(q):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/api/release" + q, headers={"Host": f"127.0.0.1:{port}", "Cookie": ck})
        r = c.getresponse()
        return r.status, json.loads(r.read())

    assert get("?ticket=" + t["id"]) == (200, line({"id": t["id"]}))
    assert get("?ticket=../../etc") == (200, None)  # only a ticket id is looked up
    assert get("?ticket=t_missing00") == (200, None)  # no such ticket: no line, no error
    assert get("") == (200, None)
    assert seen == [t["id"], t["id"]]


def test_update_info_endpoint_gives_versions_and_changes(live, monkeypatch):
    root, port = live
    from orch import updateinfo

    monkeypatch.setattr(
        updateinfo,
        "info",
        lambda use_cache=True: {
            "installed": {"label": "orch 15", "release": 15, "sha": None},
            "newest": {"label": "orch 16", "release": 16, "sha": "b" * 40},
            "update_available": True,
            "changes": ["Helpers tidy up new tickets"],
        },
    )
    ck = session(root, port)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", "/api/update-info", headers={"Host": f"127.0.0.1:{port}", "Cookie": ck})
    r = c.getresponse()
    data = json.loads(r.read())
    assert (
        r.status == 200
        and data["newest"]["label"] == "orch 16"
        and data["changes"] == ["Helpers tidy up new tickets"]
    )
    assert "source" in data


def get_state(port, cookie=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}"}
    if cookie:
        h["Cookie"] = cookie
        h["X-Orch-Page"] = SECRETS[cookie]
    c.request("GET", "/api/session-state", headers=h)
    r = c.getresponse()
    return r.status, json.loads(r.read())


def test_session_state_says_signed_in_view_only_or_helper(live, monkeypatch):
    root, port = live
    assert get_state(port) == (200, {"state": "view-only"})
    assert get_state(port, session(root, port)) == (200, {"state": "signed-in"})
    monkeypatch.setattr(SERVERS[port].RequestHandlerClass.keywords["session"], "active", False)
    assert get_state(port) == (200, {"state": "helper"})


def test_device_link_requires_session_and_is_single_use(live):
    root, port = live
    assert post(port, "/session/device-link", {})[0] == 403
    cookie = session(root, port)
    status, _, body = post(port, "/session/device-link", {}, {"Cookie": cookie, "X-Orch-Page": None})
    assert status == 403 and body.decode() == "Sign in to the dashboard, then try again."  # the cookie alone
    status, _, body = post(port, "/session/device-link", {}, {"Cookie": cookie})
    assert status == 200
    link = json.loads(body)
    assert link["valid_seconds"] == pagelaunch.PRINTED_LIFE
    token = link["fragment"].removeprefix("#launch=")
    assert post(port, "/session", {"token": token})[0] == 200
    assert post(port, "/session", {"token": token})[0] == 403


def test_no_device_link_to_an_address_that_did_not_open(live, monkeypatch):
    """ORCH-5419: the button says why instead of handing out a dead link."""
    from orch import services

    root, port = live
    cookie = session(root, port)
    said = "Could not listen on 100.64.0.7:8791. Stop that program, then restart the dashboard."
    monkeypatch.setattr(services, "network_problems", lambda r, name, pid: [said])
    status, _, body = post(port, "/session/device-link", {}, {"Cookie": cookie})
    assert status == 403 and body.decode() == said


def test_device_link_works_from_proxy_and_replaces_previous(live):
    root, port = live
    cookie = session(root, port)
    headers = {"Cookie": cookie, "Origin": "https://workspace.example"}
    first = post(port, "/session/device-link", {}, headers, host="workspace.example")
    second = post(port, "/session/device-link", {}, headers, host="workspace.example")
    assert first[0] == second[0] == 200
    old = json.loads(first[2])["fragment"].removeprefix("#launch=")
    new = json.loads(second[2])["fragment"].removeprefix("#launch=")
    assert old != new
    assert pagelaunch.consume_launch_token(root, "dashboard", new)
    assert not pagelaunch.consume_launch_token(root, "dashboard", old)


def test_the_device_link_card_shows_the_refusal_and_hides_for_a_reading_browser():
    """ORCH-2571: the Settings card is not drawn for a token login or a browser that may only read, and a
    refusal shows the server's own sentence instead of a fixed one."""
    from importlib import resources

    web = resources.files("orch_dashboard") / "web"
    page = (web / "pages" / "settings.js").read_text(encoding="utf-8")
    card = page[page.index("function deviceLinkCard()") :][:900]
    assert (
        "window.orchLogin?.token() || window.orchLogin?.ownName?.() || window.orchLogin?.viewOnly?.()) return null;"
        in card
    )  # a token or password login (ORCH-3035) has its own way onto another device
    assert "res.status === 403 ? (await res.text()" in card
    assert "viewOnly: () => !!me && !me.login," in (web / "login.js").read_text(encoding="utf-8")


def test_the_real_server_writes_its_request_log_in_one_writer_thread(live, monkeypatch):
    """ORCH-3569: a request never waits on a log file. The real server starts diag's writer thread; the
    request line reaches the log from that thread, and closing the server writes what is queued."""
    from orch import diag

    root, port = live
    srv = SERVERS[port]
    assert getattr(srv, "diag_writer", None) and diag._writer["queue"] is not None
    monkeypatch.setattr(diag, "_hider", lambda root: str)  # the test home has no keys to hide
    monkeypatch.setattr(diag, "_rate", {})  # earlier tests may have used up the minute (#6630)
    seen = []
    real = diag._append
    monkeypatch.setattr(
        diag, "_append", lambda *a: (seen.append(threading.current_thread().name), real(*a))[1]
    )
    for _ in range(20):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/api/session-state", headers={"Host": f"127.0.0.1:{port}"})
        c.getresponse().read()
        c.close()
    diag.flush()
    assert seen and set(seen) == {"diag-writer"}
    paths = [e["kv"].get("path") for e in diag.read_events(root) if e["ev"] == "dashboard.request"]
    assert paths.count("/api/session-state") == 20
