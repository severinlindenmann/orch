"""Every data read needs the sign-in, this computer's own address too (ORCH-481, owner 18 Nov).

Ticket files are private on disk; a dashboard that answered any local user or process on 127.0.0.1 would get
around that. Only the page shell and its program files open without the sign-in. Needs orch importable."""

import http.client
import inspect
import json
import re
import threading

import pytest

pytest.importorskip("orch")
from orch import addons, pagelaunch, pagesession

from orch_dashboard import actions, data, server
from orch_dashboard.server import make_server

pytestmark = pytest.mark.real_signin


@pytest.fixture
def live(tmp_path, monkeypatch):
    import os
    import subprocess

    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    for k in list(os.environ):
        if k.startswith("CODEX_") or k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ORCH_AGENT"):
            monkeypatch.delenv(k, raising=False)
    root = acct / ".orch-test" / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)

    def no_child(argv, *a, **k):  # no child `orch`: it would see the real account home
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    srv = make_server(root, 0, orch_bin=pagesession.SELF)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield root, srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def call(port, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, json.dumps(body) if body is not None else None, {**(headers or {})})
    r = c.getresponse()
    return r.status, r.getheader("Set-Cookie"), r.read()


def sign_in(root, port):
    tok = pagelaunch.write_launch_token(root, "dashboard")
    h = {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
    }
    st, ck, body = call(port, "POST", "/session", h, {"token": tok})
    assert st == 200, body
    return ck.split(";")[0]


def _api_reads():
    """Every /api/ address the dashboard reads, taken from its own GET code (a new one is covered by itself)."""
    src = inspect.getsource(server.Handler.do_GET)
    found = set(re.findall(r'"(/api/[a-z/-]+)"', src))
    found |= {
        "/api/sessions/t_abcdef",
        "/api/talk/t_abcdef",
        "/api/artifacts/t_abcdef",
        "/api/chat/day/2026-11-18",
    }
    found |= {"/api/chat/thread/ws_abcdefghij", "/api/addon/focus"}
    found |= {"/addon/focus/api/live", "/addon/focus/", "/view/t_abcdef/artifacts/page.html", "/styleguide/"}
    found.discard("/api/session-state")  # the sign-in chip's own state, no data: answered without it (below)
    return sorted(found)


READS = _api_reads()
# a local process sends no browser headers (curl); a page of this app sends same-origin ones: both are refused
WITHOUT = (
    {},
    {"Sec-Fetch-Site": "same-origin"},
    {"Sec-Fetch-Site": "none", "Accept": "application/json"},
)


@pytest.mark.parametrize("name", ["127.0.0.1", "localhost"])
def test_no_read_on_this_computer_without_the_sign_in(live, name):
    _root, port = live
    assert "/api/state" in READS and "/api/term" in READS and "/api/events" in READS
    for path in READS:
        for extra in WITHOUT:
            st, _, body = call(port, "GET", path + "?ticket=t_abcdef", {"Host": f"{name}:{port}", **extra})
            assert st == 401, (path, extra, st)
            assert body.decode().startswith("Sign in to ")  # the page shows the sign-in notice for it


def test_the_sign_in_chip_state_answers_without_the_sign_in_and_carries_no_data(live):
    _root, port = live
    st, _, body = call(port, "GET", "/api/session-state", {"Host": f"127.0.0.1:{port}"})
    assert st == 200 and set(json.loads(body)) == {"state"}


def test_reads_work_after_the_sign_in(live):
    root, port = live
    ck = sign_in(root, port)
    h = {"Host": f"127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin", "Cookie": ck}
    st, _, body = call(port, "GET", "/api/state", h)
    assert st == 200 and "tickets" in json.loads(body)
    for path in ("/api/links", "/api/update-info", "/api/sessions"):
        assert call(port, "GET", path, h)[0] == 200, path
    # a wrong or old cookie is no sign-in
    bad = {**h, "Cookie": ck.split("=", 1)[0] + "=" + "x" * 43}
    assert call(port, "GET", "/api/state", bad)[0] == 401


def test_the_page_shell_and_its_files_open_without_the_sign_in(live):
    """So the sign-in link can run and the page can say how to sign in: no workspace data in any of them."""
    _root, port = live
    h = {"Host": f"127.0.0.1:{port}"}
    for path in ("/", "/app.js", "/session.js", "/style.css", "/pages/home.js", "/kit/kit.css"):
        st, _, _ = call(port, "GET", path, h)
        assert st in (200, 404), path  # 404: a kit file this install lacks; never 401
        assert st != 401, path
    assert call(port, "GET", "/", h)[0] == 200


# what only the dashboard page has: its menu, its top bar, its page area, its New ticket button, its page scripts
DASHBOARD_MARKS = (
    'class="shell"',
    'id="side-nav"',
    'class="topbar"',
    'id="content"',
    "New ticket",
    "app.js",
    "pages/",
)


@pytest.mark.parametrize("path", ["/", "/index.html"])
@pytest.mark.parametrize("host", ["127.0.0.1", "ws-team.example.org"])
def test_a_browser_that_is_not_signed_in_gets_the_sign_in_page_alone(live, path, host):
    """ORCH-3438: no part of the dashboard before the sign-in, not even for a moment. The dashboard page used to
    come to anyone and the sign-in was laid over it a moment later, so its menu and buttons flashed first."""
    _root, port = live
    st, _, body = call(port, "GET", path, {"Host": f"{host}:{port}", "Accept": "text/html"})
    page = body.decode()
    assert st == 200 and "data-signin-only" in page and "<title>orch · Sign in</title>" in page
    for mark in DASHBOARD_MARKS:
        assert mark not in page, mark
    # it brings what every sign-in needs (a sign-in link, the relay, password and setup doors) and nothing more
    # ORCH-3569: each file is linked with its content version (`?v=`)
    # ORCH-3569 step 4: scripts in a row come as one bundle; opened up they are the same files
    from orch_dashboard import server as srv_mod

    scripts = []
    for s in (s.split("?v=")[0] for s in re.findall(r'<script src="([^"]+)"', page)):
        scripts.extend(srv_mod.bundle_parts(s) if srv_mod.BUNDLE_NAME.fullmatch(s) else [s])
    assert scripts[0] == "session.js" and "login.js" in scripts and "kit/widgets.js" in scripts
    assert not [s for s in scripts if not (s.startswith("kit/") or s in ("session.js", "login.js"))]


def test_the_dashboard_page_comes_only_with_the_sign_in(live):
    root, port = live
    ck = sign_in(root, port)
    for path in ("/", "/index.html"):
        st, _, body = call(port, "GET", path, {"Host": f"127.0.0.1:{port}", "Cookie": ck})
        page = body.decode()
        assert st == 200 and 'id="side-nav"' in page and "data-signin-only" not in page, path
    # a wrong or old cookie is no sign-in: the sign-in page again
    bad = {"Host": f"127.0.0.1:{port}", "Cookie": ck.split("=", 1)[0] + "=" + "x" * 43}
    page = call(port, "GET", "/", bad)[2].decode()
    assert "data-signin-only" in page and 'id="side-nav"' not in page


def test_the_sign_in_page_is_never_kept_by_the_browser(live):
    """Kept, a browser would show the sign-in page again after the sign-in instead of the dashboard."""
    _root, port = live
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
    r = c.getresponse()
    r.read()
    assert r.getheader("Cache-Control") == "no-store"


def test_no_frame_pass_without_the_sign_in(live):
    """The frame pass used to be handed out read-only to any page on this computer: no more."""
    _root, port = live
    h = {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
        "Sec-Fetch-Site": "same-origin",
    }
    st, _, body = call(port, "POST", "/api/frame-pass", h, {"addon": "focus"})
    assert st == 403 and body.decode().startswith("Sign in to ")


def test_the_start_check_still_answers_on_this_computer(live, monkeypatch):
    """orch start/stop asks /ready with a challenge; the answer proves the start secret and carries no data."""
    import hashlib
    import hmac

    _root, port = live
    monkeypatch.setenv("ORCH_DASHBOARD_NONCE", "n" * 32)
    c = "ab" * 16
    st, _, body = call(port, "GET", f"/ready?c={c}", {"Host": f"127.0.0.1:{port}"})
    assert st == 200
    assert json.loads(body)["mac"] == hmac.new(b"n" * 32, c.encode(), hashlib.sha256).hexdigest()
    monkeypatch.delenv("ORCH_DASHBOARD_NONCE")
    assert (
        call(port, "GET", f"/ready?c={c}", {"Host": f"127.0.0.1:{port}"})[0] == 401
    )  # no start secret: closed


def test_the_start_check_never_looks_at_the_sign_in(live, monkeypatch):
    """ORCH-6518: that look reads the key folder and imports more of orch. On a fresh Windows PC, beside the first
    build, a /ready answer was caught waiting in it; it needs no sign-in, so it must not wait for one."""
    _root, port = live
    monkeypatch.setenv("ORCH_DASHBOARD_NONCE", "n" * 32)
    looked = []
    monkeypatch.setattr(server.Handler, "_signed_in", lambda self: looked.append(1) or False)
    host = {"Host": f"127.0.0.1:{port}"}
    assert call(port, "GET", f"/ready?c={'ab' * 16}", host)[0] == 200
    assert not looked
    assert call(port, "GET", "/api/state", host)[0] == 401 and looked  # every data read still looks


def test_a_ticket_page_needs_the_sign_in_or_its_key_never_forged_headers(live):
    """A sandboxed ticket page loads its own files without a cookie (opaque origin): by the unguessable key in the
    address a signed-in request was sent on to. Browser headers a local script can forge are no proof."""
    root, port = live
    d = root / ".orch" / "tickets" / "t_abcdef" / "artifacts" / "site"
    d.mkdir(parents=True)
    (d / "index.html").write_text('<link rel="stylesheet" href="style.css">')
    (d / "style.css").write_text("body{color:red}")
    h = {"Host": f"127.0.0.1:{port}"}
    forged = {**h, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "style"}
    assert call(port, "GET", "/view/t_abcdef/artifacts/site/style.css", forged)[0] == 401
    assert call(port, "GET", "/view/t_abcdef/artifacts/site/index.html", h)[0] == 401
    ck = sign_in(root, port)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", "/view/t_abcdef/artifacts/site/index.html", headers={**h, "Cookie": ck})
    r = c.getresponse()
    r.read()
    where = r.getheader("Location")
    assert r.status == 302 and re.fullmatch(
        r"/view/t_abcdef/k/[0-9a-f]{16}/artifacts/site/index\.html", where
    )
    keyed = where.rsplit("/", 1)[0]
    st, _, body = call(port, "GET", keyed + "/style.css", forged)  # the page's own stylesheet, no cookie
    assert st == 200 and body == b"body{color:red}"
    assert call(port, "GET", keyed.replace(keyed.split("/")[4], "0" * 16) + "/style.css", forged)[0] == 401
    assert call(port, "GET", keyed.replace("t_abcdef", "t_abcdeg") + "/style.css", forged)[0] == 401
    assert call(port, "GET", where, h)[0] == 401  # the key opens the page's own files, never the page itself
    assert call(port, "GET", where, {**h, "Cookie": ck})[0] == 200


def _browser(root, port):
    """One more signed-in browser: the headers it acts with (its cookie and its page key)."""
    host = f"127.0.0.1:{port}"
    h = {"Host": host, "Origin": f"http://{host}", "Content-Type": "application/json"}
    st, ck, body = call(
        port, "POST", "/session", h, {"token": pagelaunch.write_launch_token(root, "dashboard")}
    )
    assert st == 200, body
    return {**h, "Cookie": ck.split(";")[0], "X-Orch-Page": json.loads(body)["secret"]}


def _page_address(port, browser, name="index.html"):
    """Where a signed-in browser is sent on to when it opens the ticket's page: the address with the key."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", f"/view/t_abcdef/artifacts/{name}", headers=browser)
    r = c.getresponse()
    r.read()
    assert r.status == 302
    return r.getheader("Location")


def _ticket_page(root):
    d = root / ".orch" / "tickets" / "t_abcdef" / "artifacts"
    d.mkdir(parents=True)
    (d / "index.html").write_text('<link rel="stylesheet" href="style.css">')
    (d / "p.html").write_text("<p>private</p>")
    (d / "p.htm").write_text("<p>private</p>")
    (d / "style.css").write_text("body{color:red}")
    (d / "a b.css").write_text("i{color:red}")
    (d / "app.js").write_text("1")
    (d / "pic.png").write_bytes(b"\x89PNG")


def test_a_sign_out_of_one_browser_ends_the_ticket_page_keys_it_was_given(live):
    """ORCH-4976: the key belongs to the browser it was given to, not to the server's one shared session."""
    root, port = live
    _ticket_page(root)
    first, second = _browser(root, port), _browser(root, port)
    gone, stays = (_page_address(port, b).rsplit("/", 1)[0] + "/style.css" for b in (first, second))
    assert gone != stays
    bare = {"Host": f"127.0.0.1:{port}"}
    assert call(port, "GET", gone, bare)[0] == call(port, "GET", stays, bare)[0] == 200
    sid = json.loads(call(port, "GET", "/session/me", first)[2])["sid"]
    st, _, body = call(port, "POST", "/session/end", second, {"sid": sid})
    assert st == 200, body
    assert call(port, "GET", gone, bare)[0] == 401
    assert call(port, "GET", gone, second)[0] == 404  # nor with another browser's sign-in
    st, _, body = call(port, "GET", stays, bare)
    assert st == 200 and body == b"body{color:red}"
    assert call(port, "GET", _page_address(port, second), second)[0] == 200
    # Sign out everywhere ends the rest
    assert call(port, "POST", "/session/end", second, {"all": True})[0] == 200
    assert call(port, "GET", stays, bare)[0] == 401


def test_a_ticket_page_still_loads_its_stylesheet_script_and_picture_by_the_key(live):
    """The page opens for the signed-in browser; its own files come from the sandboxed frame without a cookie."""
    root, port = live
    _ticket_page(root)
    me = _browser(root, port)
    page = _page_address(port, me)
    assert call(port, "GET", page, me)[0] == 200
    frame = {"Host": f"127.0.0.1:{port}", "Sec-Fetch-Site": "cross-site"}
    for dest, name, want in (
        ("style", "style.css", b"body{color:red}"),
        ("script", "app.js", b"1"),
        ("image", "pic.png", b"\x89PNG"),
    ):
        st, _, body = call(
            port, "GET", page.rsplit("/", 1)[0] + "/" + name, {**frame, "Sec-Fetch-Dest": dest}
        )
        assert (st, body) == (200, want), name


@pytest.mark.parametrize("name", ["p%2Ehtml", "p.%68tml", "P%2EHTM", "p%2ehtm", "p.htm%6C"])
def test_an_encoded_page_name_needs_the_sign_in_like_the_plain_one(live, name):
    """ORCH-4976: the name is decoded once, before the checks, so no spelling of .html gets past the sign-in."""
    root, port = live
    _ticket_page(root)
    me = _browser(root, port)
    base = _page_address(port, me).rsplit("/", 1)[0] + "/"
    bare = {"Host": f"127.0.0.1:{port}"}
    plain = call(port, "GET", base + "p.html", bare)
    assert plain[0] == 401
    assert call(port, "GET", base + name, bare) == plain
    # nor as something a sandboxed page loads next to itself, also for a signed-in browser
    asset = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "style"}
    assert call(port, "GET", base + name, {**me, **asset})[0] == 403
    if not name.startswith("P"):  # signed in it opens as before
        assert call(port, "GET", base + name, me)[0] == 200
    # an encoded name of a plain file still loads
    assert call(port, "GET", base + "a%20b.css", bare)[0] == 200


def test_the_key_of_a_ticket_page_follows_the_sign_in_and_stays_out_of_the_log():
    from orch_dashboard import ticketfiles
    from orch_dashboard.server import _hide_keys

    k = ticketfiles.view_key("t_abcdef", "cookie-one")
    assert ticketfiles.view_key_ok("t_abcdef", k, "cookie-one")
    assert not ticketfiles.view_key_ok(
        "t_abcdef", k, "cookie-two"
    )  # a new or ended sign-in: old keys are dead
    assert not ticketfiles.view_key_ok("t_abcdeg", k, "cookie-one")
    logged = _hide_keys(f"/view/t_abcdef/k/{k}/artifacts/x.css")
    assert k not in logged and logged == "/view/t_abcdef/k/<hidden>/artifacts/x.css"
    assert (
        _hide_keys("/addon/focus/page/t_abcdef/" + "a" * 16 + "/i.html")
        == "/addon/focus/page/t_abcdef/<hidden>/i.html"
    )


def _act(port, op, args, cookie=None):
    h = {
        "Host": f"127.0.0.1:{port}",
        "Origin": f"http://127.0.0.1:{port}",
        "Content-Type": "application/json",
        "Sec-Fetch-Site": "same-origin",
    }
    if cookie:
        h["Cookie"] = cookie
    return call(port, "POST", "/api/act", h, {"op": op, "args": args})


TICKET_OPS = ("ticket.new", "ticket.edit", "ticket.patch", "log", "check.add", "ref.add", "config.agent.test")


@pytest.mark.parametrize("op", TICKET_OPS)
def test_no_ticket_action_on_this_computer_without_the_sign_in(live, op):
    """ORCH-1518: a script that sets a browser's headers is no more a person than a plain request."""
    root, port = live
    st, _, body = _act(port, op, {"ticket": "t_abcdef", "title": "x", "text": "x"})
    assert st == 403 and body.decode().startswith("Sign in to ")
    assert not any((root / ".orch" / "tickets").iterdir())
    ck = sign_in(root, port)  # ORCH-4978: nor is the cookie alone, which every local server receives
    st, _, body = _act(port, op, {"ticket": "t_abcdef", "title": "x", "text": "x"}, ck)
    assert st == 403 and body.decode().startswith("Sign in to ")
    assert not any((root / ".orch" / "tickets").iterdir())


def test_the_helper_screen_needs_the_sign_in(live):
    """ORCH-745: GET /api/term shows a helper's screen: refused without the sign-in, answered with it."""
    root, port = live
    h = {"Host": f"127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"}
    st, _, body = call(port, "GET", "/api/term?ticket=t_abcdef", h)
    assert st == 401 and body.decode().startswith("Sign in to ")
    ck = sign_in(root, port)
    assert call(port, "GET", "/api/term?ticket=t_abcdef", {**h, "Cookie": ck})[0] == 200


@pytest.mark.parametrize("host", ["127.0.0.1", "ws-team.example.org"])
def test_the_app_description_comes_without_the_sign_in(live, host):
    """ORCH-4388: a browser fetches the web app description and its icons without the sign-in cookie; the sign-in
    page links it too, so the dashboard can be installed as an app before the first sign-in."""
    _root, port = live
    h = {"Host": f"{host}:{port}"}
    page = call(port, "GET", "/", {**h, "Accept": "text/html"})[2].decode()
    assert "data-signin-only" in page
    assert '<link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials">' in page
    for path in ("/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/icon-maskable-512.png"):
        assert call(port, "GET", path, h)[0] == 200, path
    # The sign-in page names no workspace: neither does the app description before the sign-in (owner q1)
    assert json.loads(call(port, "GET", "/manifest.webmanifest", h)[2])["name"] == "orch"
    if (
        host == "127.0.0.1"
    ):  # signed in, the browser sends the cookie with it: the app is named after the workspace
        ck = sign_in(_root, port)
        m = json.loads(call(port, "GET", "/manifest.webmanifest", {**h, "Cookie": ck})[2])
        assert m["name"] == f"orch · {_root.name}"
