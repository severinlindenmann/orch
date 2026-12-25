"""ORCH-3032: Settings > Sign-in lists every signed-in browser (a sign-in link's and a token login's) and signs out
one device or every device. Checked from a second browser on another address: no same-computer limit (R4.1a)."""

import http.client
import json
import threading

import pytest

pytest.importorskip("orch")

from orch import addons, dashlogin, pagelaunch, pagesession, tickets

from orch_dashboard import actions, data
from orch_dashboard.server import make_server

MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Version/17.0 Mobile/15E148 Safari/604.1"
SRV: dict = {}  # the running server of the `live` fixture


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

    def no_child(argv, *a, **k):
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    srv = make_server(root, 0, orch_bin=pagesession.SELF)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SRV["srv"] = srv
    yield root, srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def req(port, method, path, body=None, host="127.0.0.1", ua=MAC, cookie=None, page=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"{host}:{port}" if host == "127.0.0.1" else host, "User-Agent": ua}
    h["Origin"] = f"http://{h['Host']}"
    if body is not None:
        h["Content-Type"] = "application/json"
    if cookie:
        h["Cookie"] = cookie
    if page:
        h["X-Orch-Page"] = page
    c.request(method, path, json.dumps(body) if body is not None else None, h)
    r = c.getresponse()
    return r.status, r.getheaders(), r.read()


def sign_in(root, port, **kw):
    token = pagelaunch.write_launch_token(root, "dashboard", life=pagelaunch.PRINTED_LIFE)
    st, headers, body = req(port, "POST", "/session", {"token": token}, **kw)
    assert st == 200, body
    raw = next(v for k, v in headers if k.lower() == "set-cookie")
    assert f"Max-Age={dashlogin.CAP_DAYS * 86400}" in raw
    return {"cookie": raw.split(";")[0], "page": json.loads(body)["secret"]}


def test_two_browsers_each_get_a_session_listed_and_signed_out(live):
    root, port = live
    mac = sign_in(root, port)
    # the second browser: another device on another address (a proxy name), no same-computer limit
    phone = sign_in(root, port, host="ws-orch.office.example", ua=PHONE)
    assert mac["cookie"] != phone["cookie"]
    st, _, body = req(port, "GET", "/session/list", host="ws-orch.office.example", ua=PHONE, **phone)
    assert st == 200, body
    rows = json.loads(body)["sessions"]
    assert {r["device"] for r in rows} == {"Safari on Mac", "Safari on iPhone"}
    assert [r["this"] for r in rows if r["device"] == "Safari on iPhone"] == [True]
    assert all(r["door"] == "link" and r["until"] > r["last_used"] for r in rows)
    assert "cookie" not in body.decode() and mac["page"] not in body.decode()
    # the phone signs out the Mac; the Mac is refused from then on, the phone still works
    mac_sid = next(r["sid"] for r in rows if r["device"] == "Safari on Mac")
    st, _, body = req(
        port, "POST", "/session/end", {"sid": mac_sid}, host="ws-orch.office.example", ua=PHONE, **phone
    )
    assert st == 200 and json.loads(body) == {"ended": 1, "self": False}
    assert req(port, "GET", "/session/list", **mac)[0] in (401, 403)
    assert req(port, "GET", "/session/list", host="ws-orch.office.example", ua=PHONE, **phone)[0] == 200
    # sign out everywhere: this browser too, and its cookie is dropped
    st, headers, body = req(
        port, "POST", "/session/end", {"all": True}, host="ws-orch.office.example", ua=PHONE, **phone
    )
    assert st == 200 and json.loads(body)["self"] is True
    assert any(k.lower() == "set-cookie" and "Max-Age=0" in v for k, v in headers)
    assert req(port, "GET", "/session/list", host="ws-orch.office.example", ua=PHONE, **phone)[0] in (
        401,
        403,
    )
    assert dashlogin.list_sessions(root) == []


def test_the_list_needs_a_session_that_may_act(live):
    root, port = live
    assert req(port, "GET", "/session/list")[0] in (401, 403)
    mac = sign_in(root, port)
    assert req(port, "GET", "/session/list", cookie=mac["cookie"])[0] in (
        401,
        403,
    )  # the cookie alone only reads
    assert req(port, "POST", "/session/end", {"all": True}, cookie=mac["cookie"])[0] in (401, 403)
    assert dashlogin.list_sessions(root)


def test_sign_out_on_this_device_ends_its_record(live):
    root, port = live
    mac = sign_in(root, port)
    st, headers, _ = req(port, "POST", "/session/logout", {}, **mac)
    assert st == 200 and any(k.lower() == "set-cookie" and "Max-Age=0" in v for k, v in headers)
    assert dashlogin.list_sessions(root) == []


def test_sign_out_everywhere_ends_the_old_shared_session(live):
    """ORCH-3220: a browser signed in before session records holds the server's shared cookie and page secret (kept
    on disk). Sign out everywhere ends it too, also after a restart, and drops every frame pass."""
    root, port = live
    kept = pagesession.load_kept_session(root, "dashboard", port)
    assert kept
    old = {"cookie": f"{pagesession.cookie_name('dashboard', port)}={kept[0]}", "page": kept[1]}
    assert req(port, "GET", "/session/list", **old)[0] == 200  # the old browser can act
    SRV["srv"].frame_passes.issue("demo", True, "tag")
    mac = sign_in(root, port)
    st, _, body = req(port, "POST", "/session/end", {"all": True}, **mac)
    assert st == 200 and json.loads(body)["self"] is True
    assert req(port, "GET", "/session/list", **old)[0] in (401, 403)
    assert req(port, "GET", "/session/list", cookie=old["cookie"])[0] in (401, 403)
    now = pagesession.load_kept_session(root, "dashboard", port)
    assert now and now[0] != kept[0] and now[1] != kept[1]  # a restart does not bring the old pair back
    assert not SRV["srv"].frame_passes._passes


def test_sign_out_of_one_device_keeps_the_shared_session(live):
    root, port = live
    kept = pagesession.load_kept_session(root, "dashboard", port)
    mac, phone = sign_in(root, port), sign_in(root, port, ua=PHONE)
    sid = next(r["sid"] for r in dashlogin.list_sessions(root) if r["device"] == "Safari on Mac")
    assert req(port, "POST", "/session/end", {"sid": sid}, **phone)[0] == 200
    assert pagesession.load_kept_session(root, "dashboard", port) == kept
    assert req(port, "GET", "/session/list", **mac)[0] in (401, 403)


def test_sign_out_everywhere_also_ends_insights(live):
    root, port = live
    insights = pagesession.PageSession(root, "insights")
    cookie = insights.cookie  # the shared pair held by an already signed-in Insights page
    headers = {
        "Cookie": f"{insights.cookie_name(8430)}={cookie}",
        pagesession.PAGE_HEADER: insights.secret,
    }
    assert insights.can_act(headers, 8430) and insights.may_read(headers, 8430)
    mac = sign_in(root, port)
    assert req(port, "POST", "/session/end", {"all": True}, **mac)[0] == 200
    assert not insights.can_act(headers, 8430)
    assert not insights.may_read(headers, 8430)


def test_opening_the_dashboard_again_keeps_one_row_for_the_browser(live):
    """ORCH-3715: a signed-in browser that opens the dashboard again (a new sign-in link) keeps its session:
    one row in Settings > Sign-in, a new cookie secret and page key, the old ones refused."""
    root, port = live
    first = sign_in(root, port)
    again = sign_in(root, port, cookie=first["cookie"], page=first["page"])
    assert again["cookie"] != first["cookie"] and again["page"] != first["page"]
    assert again["cookie"].split(".")[0] == first["cookie"].split(".")[0]  # same record, new secrets
    st, _, body = req(port, "GET", "/session/list", **again)
    assert st == 200, body
    assert len(json.loads(body)["sessions"]) == 1
    assert req(port, "GET", "/session/list", **first)[0] in (401, 403)
    # a cookie without its page secret is not enough to keep a row: a new one
    third = sign_in(root, port, cookie=again["cookie"])
    assert third["cookie"].split(".")[0] != again["cookie"].split(".")[0]
    # a browser with no cookie still gets its own row
    other = sign_in(root, port, ua=PHONE)
    assert other["cookie"] != first["cookie"]


def test_another_browser_reusing_an_older_link_of_a_kept_session_still_ends_it(live):
    """ORCH-3715 + ORCH-3773: a session kept across two links still ends when another browser opens the first."""
    root, port = live
    tok1 = pagelaunch.write_launch_token(root, "dashboard", life=pagelaunch.PRINTED_LIFE)
    st, headers, body = req(port, "POST", "/session", {"token": tok1})
    assert st == 200, body
    first = {"cookie": next(v for k, v in headers if k.lower() == "set-cookie").split(";")[0]}
    first["page"] = json.loads(body)["secret"]
    kept = sign_in(root, port, **first)
    assert kept["cookie"].split(".")[0] == first["cookie"].split(".")[0]
    assert req(port, "POST", "/session", {"token": tok1}, ua=PHONE)[0] == 403  # another browser, old link
    assert req(port, "GET", "/session/list", **kept)[0] in (401, 403)


def test_an_allowed_list_that_cannot_be_read_is_a_failure_not_an_empty_list(live, monkeypatch):
    """ORCH-4856: /api/allowed answered an empty list then, so Settings said "None yet" about commands it never saw."""
    from orch import runonce

    root, port = live
    me = sign_in(root, port)
    monkeypatch.setattr(runonce, "listing", lambda root: [])
    status, _, body = req(port, "GET", "/api/allowed", cookie=me["cookie"], page=me["page"])
    assert (status, json.loads(body)) == (200, {"allowed": []})

    def broken(root):
        raise PermissionError(13, "Permission denied", "/Users/lea/allowed.json")

    monkeypatch.setattr(runonce, "listing", broken)
    status, _, body = req(port, "GET", "/api/allowed", cookie=me["cookie"], page=me["page"])
    assert status == 503 and body == b"The list could not be read."


def test_someone_who_is_not_the_owner_is_told_so_not_that_the_list_is_empty(live, monkeypatch):
    """ORCH-4924: the answer was an empty list, so Settings said "None yet" about commands it did not show."""
    from orch import runonce

    from orch_dashboard import server

    root, port = live
    me = sign_in(root, port)
    monkeypatch.setattr(runonce, "listing", lambda root: [{"id": "a_1", "command": "sh secret.sh"}])
    monkeypatch.setattr(server.Handler, "_owner_session", lambda self: False)
    status, _, body = req(port, "GET", "/api/allowed", cookie=me["cookie"], page=me["page"])
    assert (status, json.loads(body)) == (200, {"allowed": [], "owner_only": True})
