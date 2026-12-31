"""An add-on's [page] is shown under /addon/<name>/ of the dashboard; both fences stay on."""

import gzip
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from orch_dashboard import framepass
from orch_dashboard import server as server_mod
from orch_dashboard.data import load_state
from orch_dashboard.server import make_server

SEEN = []


class Up(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, body=b"<html>hi __P__</html>"):
        SEEN.append((self.command, self.path, dict(self.headers)))
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header(
            "Content-Security-Policy",
            "script-src 'self'; sandbox allow-scripts"
            if "/page/" in self.path and "/sb/" in self.path
            else "frame-ancestors 'none'",
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply()

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self._reply(b"{}")


@pytest.fixture(autouse=True)
def _frame_tables(monkeypatch):
    """No shipped add-on page makes dashboard calls any more: the frame-pass tables are empty. These tests use an
    add-on named "focus" as a stand-in that does, to keep the pass machinery tested."""
    from orch_dashboard import framepass

    ops = frozenset(
        {"answer", "ticket.patch", "run.send", "check.wont_do", "check.reopen", "check.edit", "check.remove"}
    )
    roots = ("/api/act", "/api/events", "/api/term", "/api/term/keys")
    monkeypatch.setattr(framepass, "FRAME_ROOT", {"focus": roots})
    monkeypatch.setattr(framepass, "ALL_ROOT_PATHS", frozenset(roots))
    monkeypatch.setattr(framepass, "FRAME_OPS", {"focus": ops})


LAST = {}  # the stack fixture's dashboard server and workspace (a test may give it a page session)


@pytest.fixture
def stack(ws, tmp_path):
    SEEN.clear()
    up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    port = up.server_address[1]
    script = tmp_path / "orch"
    script.write_text(f"""#!{sys.executable}
import sys, json
a = sys.argv[1:]
if a[:2] == ["addon", "list"]:
    print(json.dumps([
      {{"name": "viewer", "source": "local", "active": True, "description": "d", "dashboard": {{"label": "Viewer", "icon": "bolt"}},
        "page": {{"path": "/", "label": "Open"}}, "ticket_view": []}},
      {{"name": "focus", "source": "built-in", "active": True, "description": "d", "dashboard": {{"label": "F", "icon": "bolt"}},
        "page": {{"path": "/", "label": "Open"}}, "ticket_view": []}},
      {{"name": "nopage", "active": True, "description": "d", "dashboard": {{"label": "N", "icon": "bolt"}}, "ticket_view": []}}]))
elif a[:2] == ["status", "--json"]:
    open({str(tmp_path / "status-calls")!r}, "a").write("x")
    print(json.dumps([{{"workspace": {str(ws.resolve())!r}, "addons": [
      {{"addon": "viewer", "running": True, "url": "http://127.0.0.1:{port}/"}},
      {{"addon": "focus", "running": True, "url": "http://127.0.0.1:{port}/"}},
      {{"addon": "nopage", "running": True, "url": "http://127.0.0.1:{port}/"}}]}}]))
else:
    sys.exit(2)
""")
    script.chmod(0o755)
    srv = make_server(ws, 0, orch_bin=str(script))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    LAST["srv"], LAST["ws"] = srv, ws
    yield f"http://127.0.0.1:{srv.server_address[1]}", port
    srv.shutdown()
    srv.server_close()
    up.shutdown()
    up.server_close()


def call(url, method="GET", headers=None, body=None):
    req = urllib.request.Request(url, method=method, data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def test_get_is_forwarded_with_the_addons_own_host_and_a_prefix(stack):
    base, port = stack
    code, body, h = call(base + "/addon/viewer/t/t_abcdef?x=1")
    assert code == 200 and b"hi" in body
    _m, path, hd = SEEN[-1]
    assert (
        path == "/t/t_abcdef?x=1"
        and hd["Host"] == f"127.0.0.1:{port}"
        and hd["X-Forwarded-Prefix"] == "/addon/viewer"
    )
    csp = h["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in csp and "frame-ancestors 'none'" not in csp
    assert csp.endswith("; sandbox allow-scripts")  # "viewer" is a local folder: opaque origin (H1)


def test_a_shipped_addon_page_keeps_its_origin_and_a_local_one_does_not(stack):
    base, _ = stack
    _c, _b, shipped = call(base + "/addon/focus/")
    _c, _b, local = call(base + "/addon/viewer/")
    # ORCH-186: a page orch ships is sandboxed too (an opaque origin, never allow-same-origin): it acts with a pass
    assert "sandbox allow-scripts allow-forms" in shipped["Content-Security-Policy"]
    assert "allow-same-origin" not in shipped["Content-Security-Policy"]
    assert "allow-top-navigation" not in shipped["Content-Security-Policy"]
    assert local["Content-Security-Policy"].endswith("; sandbox allow-scripts")


def test_an_addon_page_names_its_own_address_for_its_data(stack):
    """ORCH-6527: Safari does not match 'self' for a fetch from a sandboxed page (its origin is opaque), so Usage,
    Monitor and Skills showed "Can't show Usage right now" there. The policy names this address as well, only it."""
    base, _ = stack
    host = base.split("//")[1]
    for name in ("focus", "viewer"):
        csp = call(base + f"/addon/{name}/")[2]["Content-Security-Policy"]
        assert f"connect-src 'self' http://{host} https://{host};" in csp
    # a Host that is no plain name and port never gets into the policy
    assert server_mod.proxy_csp("studio.example:8443").count("studio.example:8443") == 2
    for bad in ("", "a.example; script-src *", "a.example *", "*", "*.example", "a.example\n"):
        assert server_mod.proxy_csp(bad) == server_mod.PROXY_CSP


def test_an_addon_not_listed_as_shipped_is_sandboxed_fail_closed(ws, tmp_path):
    import orch_dashboard.server as s

    h = s.Handler.__new__(s.Handler)
    h.root, h.orch_bin = ws, str(tmp_path / "missing")
    assert h._shipped("focus") is False  # no list, no proof it is shipped


def test_the_dashboard_marks_which_addons_are_shipped(stack):
    base, _ = stack
    _code, body, _h = call(base + "/api/state")
    by = {a["name"]: a["shipped"] for a in json.loads(body)["addons"]}
    assert by == {"viewer": False, "focus": True, "nopage": False}


def test_only_addons_with_a_page_that_run_are_shown(stack):
    base, _ = stack
    assert call(base + "/addon/nopage/")[0] == 404
    assert call(base + "/addon/ghost/")[0] == 404
    assert call(base + "/addon/viewer/../x")[0] in (404,)
    assert not SEEN


def test_get_from_another_site_or_host_is_refused(stack):
    base, _ = stack
    assert call(base + "/addon/viewer/", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert call(base + "/addon/viewer/", headers={"Host": "evil.example"})[0] == 401
    assert not SEEN


def test_post_passes_dashboard_fence_then_gets_the_addons_origin(stack, monkeypatch):
    base, port = stack
    host = base.split("//")[1]
    _with_person(monkeypatch)
    j = {"Content-Type": "application/json", "X-Orch-Page": "secret"}
    ok = call(base + "/addon/viewer/api/act", "POST", {**j, "Origin": base}, b'{"op":"x"}')
    assert ok[0] == 200
    _, _, hd = SEEN[-1]
    assert hd["Origin"] == f"http://127.0.0.1:{port}" and hd["Host"] == f"127.0.0.1:{port}"
    # the add-on's own same-origin rule holds: Insights refuses a POST without it (every action was refused)
    assert hd["Sec-Fetch-Site"] == "same-origin"
    n = len(SEEN)
    for headers in (
        {**j},
        {**j, "Origin": "http://evil.example"},
        {**j, "Origin": base, "Sec-Fetch-Site": "cross-site"},
        {**j, "Origin": "null"},
        {"Origin": base, "Content-Type": "text/plain"},
    ):
        assert call(base + "/addon/viewer/api/act", "POST", headers, b"{}")[0] in (403, 415), headers
    assert call(base + "/addon/viewer/other", "POST", {**j, "Origin": base}, b"{}")[0] == 405
    assert (
        call(base + "/addon/viewer/api/act", "POST", {**j, "Origin": base, "Host": "evil.example"}, b"{}")[0]
        == 403
    )
    assert len(SEEN) == n and host


def test_page_is_in_the_addon_data(stack, ws):
    base, _ = stack
    state = json.loads(call(base + "/api/state")[1])
    assert next(a for a in state["addons"] if a["name"] == "viewer")["page"] == {"path": "/", "label": "Open"}
    assert next(a for a in state["addons"] if a["name"] == "nopage")["page"] is None
    assert load_state(ws)["addons"] == []


def test_addon_connection_detail_has_no_token(ws, tmp_path):
    from orch_dashboard.data import _addon_detail

    assert _addon_detail(ws, "relay") is None  # the fixture link has no address
    (ws / ".orch" / "secrets" / "thing.json").write_text(
        '{"url": "https://u:p@x.example/a", "token": "SECRET"}'
    )
    assert _addon_detail(ws, "thing")["connected"] is False  # user info in the address is never shown
    (ws / ".orch" / "secrets" / "thing.json").write_text(
        '{"url": "https://x.example:8443/a", "token": "SECRET"}'
    )
    d = _addon_detail(ws, "thing")
    assert d == {"connected": True, "address": "https://x.example:8443", "workspaces": []}
    assert _addon_detail(ws, "none") is None


def test_ticket_edit_accepts_a_title_and_never_an_empty_one():
    from orch_dashboard import actions

    argv = actions.build_argv("ticket.edit", {"ticket": "t_abcdef", "title": "New name"})
    assert "--texts-stdin" in argv and not any("New name" in a for a in argv)  # ORCH-3417: on stdin
    assert actions.new_ticket_input("ticket.edit", {"ticket": "t_abcdef", "title": "New name"}) == (
        '{"title": "New name"}'
    )
    with pytest.raises(actions.BadRequest):
        actions.build_argv("ticket.edit", {"ticket": "t_abcdef", "title": "  "})


def test_agent_test_op_argv_and_reply(act_orch, ws):
    import json as _json
    import threading

    from orch_dashboard import actions

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:2] == ["agents", "test"]:\n    print(json.dumps({"name": a[2], "ok": False, "reason": "Codex is not installed."}))\n    sys.exit(1)\n'
        'if a[:1] == ["agents"]:\n    print(json.dumps([{"name": "codex"}]))\n    sys.exit(0)\nif a[:2] in (["addon", "list"]',
        1,
    )
    act_orch.write_text(src)
    assert actions.build_argv("config.agent.test", {"name": "codex"}) == ["agents", "test", "codex", "--json"]
    for bad in ({"name": "../x"}, {"name": "codex", "x": 1}, {}):
        with pytest.raises(actions.BadRequest):
            actions.build_argv("config.agent.test", bad)
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        h = {"Content-Type": "application/json", "Origin": base}
        code, body, _ = call(
            base + "/api/act",
            "POST",
            h,
            _json.dumps({"op": "config.agent.test", "args": {"name": "codex"}}).encode(),
        )
        assert code == 200 and _json.loads(body)["test"] == {
            "name": "codex",
            "ok": False,
            "reason": "Codex is not installed.",
        }
        code, _, _ = call(
            base + "/api/act",
            "POST",
            h,
            _json.dumps({"op": "config.agent.test", "args": {"name": "nobody"}}).encode(),
        )
        assert code == 400
    finally:
        srv.shutdown()
        srv.server_close()


def test_workspace_propose_op_is_read_only_and_answers_the_proposal(act_orch, ws):
    """Settings > Workspace profile > Suggest: no --by (nothing is saved), the answer comes back trimmed."""
    import json as _json
    import threading

    from orch_dashboard import actions

    src = act_orch.read_text().replace(
        'if a[:2] in (["addon", "list"]',
        'if a[:2] == ["config", "propose"]:\n    print(json.dumps({"name": "N" * 99, "description": "One line.", '
        '"tags": ["a", 7, "b", "c", "d", "e"], "icon": "code", "from": ["x"]}))\n    sys.exit(0)\n'
        'if a[:2] in (["addon", "list"]',
        1,
    )
    act_orch.write_text(src)
    assert actions.build_argv("workspace.propose", {}) == ["config", "propose", "--json"]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("workspace.propose", {"x": 1})
    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        h = {"Content-Type": "application/json", "Origin": base}
        code, body, _ = call(
            base + "/api/act", "POST", h, _json.dumps({"op": "workspace.propose", "args": {}}).encode()
        )
        assert code == 200
        assert _json.loads(body)["proposal"] == {
            "name": "N" * 60,
            "description": "One line.",
            "tags": ["a", "b", "c", "d"],
            "icon": "code",
        }
    finally:
        srv.shutdown()
        srv.server_close()


def test_focus_page_files_load_cross_site_with_their_own_sandbox_csp(stack):
    """A sandboxed frame (opaque origin) loads its css/js cross-site: only Focus's GET /page/<ticket>/<file>."""
    base, _ = stack
    cross = {"Sec-Fetch-Site": "cross-site"}
    code, _, h = call(base + "/addon/focus/page/t_abcdef/0123456789abcdef/sb/a%20b/style.css", headers=cross)
    assert code == 200
    assert h["Content-Security-Policy"] == "script-src 'self'; sandbox allow-scripts"
    assert h["Cross-Origin-Resource-Policy"] == "cross-origin"
    assert SEEN[-1][1] == "/page/t_abcdef/0123456789abcdef/sb/a%20b/style.css"
    # nothing else loosens: other add-ons, other Focus paths, other methods
    n = len(SEEN)
    post = {**cross, "Origin": base, "Content-Type": "application/json"}
    assert call(base + "/addon/focus/api/tickets", headers=cross)[0] == 403
    assert call(base + "/addon/focus/page/t_abcdef/0123456789abcdef/..%2fx.css", headers=cross)[0] == 404
    assert call(base + "/addon/focus/page/t_abcdef/0123456789abcdef/x.css", "POST", post, b"{}")[0] in (
        403,
        405,
    )
    assert len(SEEN) == n
    # an add-on that does not answer with a sandbox policy gets no cross-site read, whatever the path
    assert call(base + "/addon/viewer/page/t_abcdef/0123456789abcdef/x.css", headers=cross)[0] == 403
    assert call(base + "/addon/viewer/page/t_abcdef/0123456789abcdef/x.css")[0] == 200
    # a same-site request to a non-page path keeps the dashboard's own CSP
    _, _, h2 = call(base + "/addon/focus/t/t_abcdef")
    assert "script-src" not in h2["Content-Security-Policy"]
    assert (
        "allow-same-origin" not in h2["Content-Security-Policy"]
    )  # sandboxed, its own origin opaque (ORCH-186)


def test_cross_site_page_path_needs_the_key_segment(stack):
    """F1: without a 16-hex key between ticket and file the cross-site exception does not apply."""
    base, _ = stack
    cross = {"Sec-Fetch-Site": "cross-site"}
    n = len(SEEN)
    for p in (
        "/page/t_abcdef/sb/x.css",
        "/page/t_abcdef/short/sb/x.css",
        "/page/t_abcdef/0123456789ABCDEF/sb/x.css",
    ):
        assert call(base + "/addon/focus" + p, headers=cross)[0] == 403, p
    assert len(SEEN) == n


def test_weak_sandbox_csp_is_not_served_cross_site(stack, monkeypatch):
    """F2: a CSP that only contains the word, or keeps allow-same-origin/popups/forms/top-navigation, is refused."""
    base, _ = stack
    weak_list = (
        "default-src 'self'; report-uri /no-sandbox",
        "sandbox allow-scripts allow-same-origin",
        "sandbox allow-scripts allow-popups",
        "sandbox allow-scripts allow-forms",
        "sandbox allow-scripts allow-top-navigation",
        "script-src 'self'",
    )
    for weak in weak_list:

        def do_GET(self, weak=weak):
            body = b"<script src=/app.js></script>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Security-Policy", weak)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        monkeypatch.setattr(Up, "do_GET", do_GET)
        url = base + "/addon/viewer/page/t_abcdef/0123456789abcdef/x.html"
        assert call(url, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403, weak


def test_proxy_path_tricks(stack):
    base, _ = stack
    cross = {"Sec-Fetch-Site": "cross-site"}
    k = "0123456789abcdef"
    for p in (
        "/addon/focus/page/t_abcdef/../../api/tickets",
        f"/addon/focus/page/t_abcdef//{k}/x.css",
        f"/addon/focus/page/t_abcdef/{k}/%2e%2e/x.css",
        f"/addon/focus/page/t_ABCDEF/{k}/sb/x.css",
        f"/addon/focus/page/t_abcdef/{k}/sb/x.css%3f",
        "/addon/focus/page/t_abcdef",
    ):
        assert call(base + p, headers=cross)[0] in (403, 404), p


def _status_calls(tmp_path):
    f = tmp_path / "status-calls"
    return len(f.read_text()) if f.exists() else 0


def test_fb22_switching_back_to_an_addon_page_does_not_ask_orch_again_for_its_port(
    stack, tmp_path, monkeypatch
):
    """Owner feedback 14 Nov fb22: each switch ran `orch status` again (about 0.2 s) after only 3 s."""
    import orch_dashboard.server as srvmod

    base, _port = stack
    srvmod._PORTS.clear()
    assert call(base + "/addon/viewer/")[0] == 200
    first = _status_calls(tmp_path)
    assert first >= 1
    # the port was found 20 s ago: still known, no second look
    monkeypatch.setattr(srvmod, "_services_stamp", lambda: (1, 1))  # orch's record of what runs is unchanged
    srvmod._PORTS.clear()
    assert call(base + "/addon/viewer/")[0] == 200
    first = _status_calls(tmp_path)
    for key, (stamp, p, st) in list(srvmod._PORTS.items()):
        srvmod._PORTS[key] = (stamp - 20, p, st)
    assert call(base + "/addon/viewer/")[0] == 200
    assert _status_calls(tmp_path) == first


def test_one_look_finds_every_addon_pages_port(stack, tmp_path, monkeypatch):
    """ORCH-2288: each add-on page asked orch for its port on its first open (about a second at 10,000 tickets);
    one look now remembers every page's port, so the next add-on page opens without asking again."""
    import orch_dashboard.server as srvmod

    base, port = stack
    monkeypatch.setattr(srvmod, "_services_stamp", lambda: (1, 1))
    srvmod._PORTS.clear()
    assert call(base + "/addon/viewer/")[0] == 200
    first = _status_calls(tmp_path)
    here = str(next(k for k in srvmod._PORTS if k[1] == "viewer")[0])
    assert srvmod._PORTS[(here, "focus")][1] == port
    assert (here, "nopage") not in srvmod._PORTS  # no page: never shown in a frame
    assert call(base + "/addon/focus/")[0] == 200
    assert _status_calls(tmp_path) == first


def test_without_a_record_of_what_runs_only_the_asked_port_is_kept(stack, monkeypatch):
    import orch_dashboard.server as srvmod

    base, _port = stack
    monkeypatch.setattr(srvmod, "_services_stamp", lambda: None)
    srvmod._PORTS.clear()
    assert call(base + "/addon/viewer/")[0] == 200
    assert [k[1] for k in srvmod._PORTS] == ["viewer"]


def test_fb22_a_moved_addon_port_is_found_again_without_waiting(stack, tmp_path):
    import orch_dashboard.server as srvmod

    base, _port = stack
    srvmod._PORTS.clear()
    assert call(base + "/addon/viewer/")[0] == 200
    key = next(k for k in srvmod._PORTS if k[1] == "viewer")
    srvmod._PORTS[key] = (srvmod._PORTS[key][0], 1, srvmod._PORTS[key][2])  # a stale port nobody listens on
    assert call(base + "/addon/viewer/")[0] == 200


def test_fb22_static_files_of_an_addon_page_may_be_kept_by_the_browser_the_page_itself_may_not(stack):
    base, _port = stack
    code, _, h = call(base + "/addon/viewer/kit/tokens.css")
    assert code == 200 and h["Cache-Control"].startswith("private, max-age=")
    code, _, h = call(base + "/addon/viewer/web/app.js")
    assert h["Cache-Control"].startswith("private, max-age=")
    code, _, h = call(base + "/addon/viewer/")
    assert h["Cache-Control"] == "no-store"
    code, _, h = call(base + "/addon/viewer/api/state.json")
    assert h["Cache-Control"] == "no-store"


def test_fb22_a_changed_record_of_what_runs_drops_the_remembered_port(stack, tmp_path, monkeypatch):
    """The add-on restarted (running.json changed): the remembered port is not trusted, so a port another add-on
    has taken over can never be shown under this add-on's name and fence."""
    import orch_dashboard.server as srvmod

    base, port = stack
    stamp = {"v": (1, 1)}
    monkeypatch.setattr(srvmod, "_services_stamp", lambda: stamp["v"])
    srvmod._PORTS.clear()
    assert call(base + "/addon/viewer/")[0] == 200
    first = _status_calls(tmp_path)
    key = next(k for k in srvmod._PORTS if k[1] == "viewer")
    srvmod._PORTS[key] = (srvmod._PORTS[key][0] - 20, 1, stamp["v"])  # remembered, and wrong
    stamp["v"] = (2, 1)  # orch's record changed
    code, body, _h = call(base + "/addon/viewer/")
    assert code == 200 and b"hi" in body  # looked up live: the real port, not the remembered one
    assert _status_calls(tmp_path) == first + 1
    assert srvmod._PORTS[key][1] == port


def test_fb22_an_action_clears_every_remembered_port(stack):
    import orch_dashboard.server as srvmod

    base, _port = stack
    srvmod._PORTS[("x", "y")] = (0.0, 5, None)
    call(base + "/api/act", "POST", {"Content-Type": "application/json", "Origin": base}, b"{}")
    assert ("x", "y") not in srvmod._PORTS


def test_orch_3700_an_unsigned_or_view_only_post_never_reaches_the_addon(stack, monkeypatch):
    """ORCH-3700: the add-on acts on a proxied POST with only its own Origin fence, so the dashboard checks that the
    caller may act before it forwards: no cookie, or a cookie without the page key (view only), gets 403."""
    base, _ = stack
    j = {"Content-Type": "application/json", "Origin": base}
    body = b'{"op":"new","args":{}}'
    n = len(SEEN)
    assert call(base + "/addon/viewer/api/act", "POST", j, body)[0] == 403  # no page session at all
    _with_person(monkeypatch)
    assert call(base + "/addon/viewer/api/act", "POST", j, body)[0] == 403  # no cookie
    code, text, _ = call(base + "/addon/viewer/api/act", "POST", {**j, "Cookie": "orch_page_x=1"}, body)
    assert code == 403 and text.decode().startswith("Sign in")  # view only: reads, never acts
    assert len(SEEN) == n  # nothing reached the add-on
    assert call(base + "/addon/viewer/api/act", "POST", {**j, "X-Orch-Page": "secret"}, body)[0] == 200


class _Person:
    """A page session stand-in: the person when the page secret is sent (the real rule: PageSession.can_act)."""

    revoked = False

    def can_act(self, headers, port):
        return headers.get("X-Orch-Page") == "secret"

    def cookie_ok(self, headers, port):
        return "orch_page" in (headers.get("Cookie") or "")

    def record(self, headers, port, need_page=True):
        return None  # no session record of its own

    def cookie_name(self, port):
        return f"orch_page_dashboard_{port}"


def test_the_dashboard_vouches_for_a_signed_in_person_to_the_addon_page_from_any_computer(stack, monkeypatch):
    """Owner rule (16 Nov): an add-on page behind the dashboard (Focus, Insights) works for the signed-in person
    from any computer: the dashboard passes its word on (X-Orch-Person with the workspace's private key), never
    for a request without the person's session, and never a key a browser sent."""
    import functools

    from orch import pagesession

    base, _port = stack
    srv = LAST["srv"]
    srv.RequestHandlerClass = functools.partial(srv.RequestHandlerClass, session=_Person())
    key = (
        "workspace-vouch-key-" + "k" * 30
    )  # the real one lives in the private key folder (test_vouch in core)
    monkeypatch.setattr(pagesession, "vouch_key", lambda root, create=False: key)
    remote = {"Host": "orch.team.example:8791", "X-Forwarded-For": "203.0.113.7", "Cookie": "orch_page_x=1"}
    code, _, _ = call(base + "/addon/viewer/api/x", headers={**remote, "X-Orch-Page": "secret"})
    assert code == 200 and SEEN[-1][2].get(pagesession.VOUCH_HEADER) == key
    code, _, _ = call(base + "/addon/viewer/api/x", headers={**remote, pagesession.VOUCH_HEADER: key})
    assert (
        code == 200 and pagesession.VOUCH_HEADER not in SEEN[-1][2]
    )  # no session: no word, and none passed on
    j = {"Content-Type": "application/json", "Origin": "https://orch.team.example:8791"}
    code, _, _ = call(base + "/addon/viewer/api/act", "POST", {**remote, **j, "X-Orch-Page": "secret"}, b"{}")
    assert code == 200 and SEEN[-1][2].get(pagesession.VOUCH_HEADER) == key


# ORCH-186: the page orch ships runs in a sandboxed frame and acts with a frame pass for its add-on only.
REMOTE = {"Host": "orch.team.example:8791"}
FRAME = {
    "Origin": "null",
    "Sec-Fetch-Site": "cross-site",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
}


def _with_person(monkeypatch, secret="s1"):
    import functools

    from orch import pagesession

    person = _Person()
    person.secret = secret
    srv = LAST["srv"]
    srv.RequestHandlerClass = functools.partial(srv.RequestHandlerClass, session=person)
    monkeypatch.setattr(
        pagesession, "vouch_key", lambda root, create=False: "workspace-vouch-key-" + "k" * 30
    )
    return person


def _mint(base, addon="focus", headers=None):
    h = {
        "Content-Type": "application/json",
        "Origin": base,
        "Sec-Fetch-Site": "same-origin",
        **(headers or {}),
    }
    return call(base + "/api/frame-pass", "POST", h, json.dumps({"addon": addon}).encode())


def test_the_dashboard_page_gets_a_pass_for_a_shipped_page_only(stack, monkeypatch):
    base, _ = stack
    _with_person(monkeypatch)
    code, body, _ = _mint(base, headers={"X-Orch-Page": "secret"})
    got = json.loads(body)
    assert code == 200 and got["act"] is True and len(got["pass"]) >= 40 and len(got["file"]) >= 40
    assert got["life"] == framepass.LIFE  # the page asks again before the pass ends (ORCH-1004)
    assert _mint(base)[0] == 403  # no sign-in, also on this computer: no pass at all (ORCH-481)
    code, body, _ = _mint(base, headers={"Cookie": "orch_page_x=1"})  # signed in, no page secret: reads only
    assert code == 200 and json.loads(body)["act"] is False
    assert _mint(base, headers=REMOTE)[0] == 403  # another computer without sign-in: none
    assert _mint(base, "viewer", {"X-Orch-Page": "secret"})[0] == 404  # not shipped: never a pass
    assert _mint(base, "nopage", {"X-Orch-Page": "secret"})[0] == 404
    assert _mint(base, headers={"X-Orch-Page": "secret", "Sec-Fetch-Site": "cross-site"})[0] == 403
    assert _mint(base, headers={"X-Orch-Page": "secret", "Origin": "null"})[0] == 403
    # a frame can never mint a pass, not even with its own valid one
    p = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])["pass"]
    assert _mint(base, headers={"X-Orch-Page": "secret", "X-Orch-Frame": p})[0] == 403


def test_a_pass_works_for_its_own_addon_from_any_computer_and_is_readable_by_the_frame(stack, monkeypatch):
    from orch import pagesession

    base, _ = stack
    _with_person(monkeypatch)
    remote_mint = {
        **REMOTE,
        "Origin": "http://orch.team.example:8791",
        "Cookie": "orch_page_x=1",
        "X-Orch-Page": "secret",
    }
    for extra, mint in (({}, {"X-Orch-Page": "secret"}), (REMOTE, remote_mint)):
        p = json.loads(_mint(base, headers=mint)[1])["pass"]
        code, _, h = call(base + "/addon/focus/api/x", headers={**FRAME, **extra, "X-Orch-Frame": p})
        assert code == 200 and h["Access-Control-Allow-Origin"] == "null"
        assert SEEN[-1][2].get(pagesession.VOUCH_HEADER)  # the dashboard vouches for the person
        assert "X-Orch-Frame" not in SEEN[-1][2]  # the add-on never sees the pass
    j = {**FRAME, **REMOTE, "Content-Type": "application/json", "X-Orch-Frame": p}  # p: minted under REMOTE
    code, _, _ = call(base + "/addon/focus/api/act", "POST", j, b"{}")
    assert code == 200 and SEEN[-1][2].get(pagesession.VOUCH_HEADER)
    # a picture or file address carries the read-only file pass as a query value; the add-on gets the address without it
    p = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])["file"]
    code, _, _ = call(
        base + f"/addon/focus/api/file?t=t_abcdef&orch-frame={p}&m=view",
        headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "image"},
    )
    assert code == 200 and SEEN[-1][1] == "/api/file?t=t_abcdef&m=view"


def test_a_pass_is_refused_for_another_addon_another_call_or_another_sign_in(stack, monkeypatch):
    base, _ = stack
    person = _with_person(monkeypatch)
    p = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])["pass"]
    n = len(SEEN)
    code, _, h = call(base + "/addon/viewer/api/x", headers={**FRAME, "X-Orch-Frame": p})
    assert (
        code == 401 and h["Access-Control-Allow-Origin"] == "null"
    )  # readable: the frame asks for a new pass
    assert (
        call(base + "/api/state", headers={**FRAME, "X-Orch-Frame": p})[0] == 401
    )  # not a call a frame makes
    assert call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": "x" * 43})[0] == 401
    assert (
        call(
            base + "/addon/focus/api/x",
            headers={**FRAME, "Origin": "https://evil.example", "X-Orch-Frame": p},
        )[0]
        == 401
    )
    assert call(base + "/addon/focus/api/x", headers=FRAME)[0] in (401, 403)  # no pass: no sign-in, no read
    person.secret = "s2"  # a new sign-in ends every pass
    assert call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": p})[0] == 401
    person.secret, person.revoked = "s1", True  # so does a revoked session
    assert call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": p})[0] == 401
    assert len(SEEN) == n  # nothing reached an add-on


def test_a_read_only_pass_reads_but_never_acts_or_vouches(stack, monkeypatch):
    from orch import pagesession

    base, _ = stack
    _with_person(monkeypatch)
    p = json.loads(_mint(base, headers={"Cookie": "orch_page_x=1"})[1])["pass"]
    assert call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": p})[0] == 200
    assert pagesession.VOUCH_HEADER not in SEEN[-1][2]
    # the add-on page server needs the sign-in for reads too: the dashboard passes on the read-only word
    assert SEEN[-1][2].get(pagesession.READ_VOUCH_HEADER) == pagesession.read_vouch_key(None)
    j = {**FRAME, "Content-Type": "application/json", "X-Orch-Frame": p}
    n = len(SEEN)
    assert (
        call(base + "/addon/focus/api/act", "POST", j, b"{}")[0] == 403
    )  # ORCH-3700: a read pass never acts
    assert len(SEEN) == n
    code, body, _ = call(
        base + "/api/term/keys", "POST", j, json.dumps({"ticket": "t_abcdef", "items": []}).encode()
    )
    assert code == 403 and body.decode().startswith("Sign in to ")


def test_a_shipped_pages_own_code_loads_in_its_sandboxed_frame_and_nothing_else_does(stack):
    base, _ = stack

    def code_of(path, dest="script"):
        site = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": dest} if dest else {}
        return call(base + path, headers={**REMOTE, **site})[0]

    assert code_of("/addon/focus/kit/frame.js") == 200
    assert code_of("/addon/focus/web/focus.css", "style") == 200
    assert code_of("/addon/focus/web/logo.svg", "image") == 200
    assert (
        code_of("/addon/focus/kit/frame.js", None) == 200
    )  # plain http to another computer: no Sec-Fetch headers
    assert code_of("/addon/focus/logo.svg", "image") in (401, 403)  # only its /kit/ and /web/ program files
    assert code_of("/addon/viewer/web/x.js") in (401, 403)  # not shipped
    assert code_of("/addon/focus/api/x.js") in (401, 403)  # data, whatever its ending
    assert code_of("/addon/focus/web/x.js", "document") in (401, 403)  # not a page's own code
    assert code_of("/addon/focus/t/t_abcdef", "script") in (401, 403)  # not a code file


def test_the_preflight_of_a_frame_call_is_answered_only_for_frame_calls(stack):
    base, _ = stack
    ask = {
        "Origin": "null",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-orch-frame",
    }
    code, _, h = call(base + "/addon/focus/api/act", "OPTIONS", ask)
    assert code == 204 and h["Access-Control-Allow-Origin"] == "null"
    assert "X-Orch-Frame" in h["Access-Control-Allow-Headers"]
    assert call(base + "/api/act", "OPTIONS", ask)[0] == 204
    assert call(base + "/api/state", "OPTIONS", ask)[0] == 405
    assert call(base + "/addon/viewer/api/act", "OPTIONS", ask)[0] == 405
    assert call(base + "/addon/focus/api/act", "OPTIONS", {**ask, "Origin": "https://evil.example"})[0] == 405
    assert (
        call(
            base + "/addon/focus/api/act",
            "OPTIONS",
            {**ask, "Access-Control-Request-Headers": "x-orch-frame,x-orch-page"},
        )[0]
        == 405
    )
    assert (
        call(
            base + "/addon/focus/api/act",
            "OPTIONS",
            {**ask, "Access-Control-Request-Headers": "content-type"},
        )[0]
        == 405
    )


def test_frame_passes_end_expire_and_stay_few():
    from orch_dashboard.framepass import FramePasses, pass_tag

    passes = FramePasses(life=60, limit=4)
    a, fa = passes.issue("focus", True, "tag")
    assert passes.check(a, "tag", "header") == ("focus", True)
    assert passes.check(fa, "tag", "file") == ("focus", False)  # the file pass never acts
    assert passes.check(a, "tag", "file") is None and passes.check(fa, "tag", "header") is None
    assert passes.check(a, "other", "header") is None and passes.check(None, "tag", "header") is None
    assert passes.check("short", "tag", "header") is None
    for _ in range(2):
        passes.issue("focus", False, "tag")
    assert passes.check(a, "tag", "header") is None  # the oldest went first
    short = FramePasses(life=-1)
    assert short.check(short.issue("focus", True, "tag")[0], "tag", "header") is None  # expired

    class S:
        secret, revoked = "s", False

    assert pass_tag(S, "h:1", False) != pass_tag(S, "h:1", True) != pass_tag(S, "other:1", True)
    S.revoked = True
    assert pass_tag(S, "h:1", False) != pass_tag(S, "h:1", False)  # a revoked session never matches


def test_the_file_pass_only_reads_its_own_addon_and_the_pass_never_rides_in_an_address(stack, monkeypatch):
    """ORCH-186 review H2: the value that may appear in an address (logs, history) can never act."""
    from orch import pagesession

    base, _ = stack
    _with_person(monkeypatch)
    got = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])
    img = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "image"}
    assert call(base + f"/addon/focus/api/file?t=t_abcdef&orch-frame={got['file']}", headers=img)[0] == 200
    assert pagesession.VOUCH_HEADER not in SEEN[-1][2]  # read-only: no word for the person
    assert (
        call(base + f"/addon/focus/api/order/o1/file/a.png?orch-frame={got['file']}", headers=img)[0] == 200
    )
    # a built task's picture on a Factory stage review (ORCH-419), only with plain ticket ids and a plain name
    result = f"/addon/focus/api/order/t_abcdef/result/t_bcdefg/home-1280.png?orch-frame={got['file']}"
    assert call(base + result, headers=img)[0] == 200
    bad = f"/addon/focus/api/order/t_abcdef/result/t_bcdefg/sub/a.png?orch-frame={got['file']}"
    assert call(base + bad, headers=img)[0] == 401
    assert (
        SEEN[-1][1] == "/api/order/t_abcdef/result/t_bcdefg/home-1280.png"
    )  # the add-on never sees the pass
    n = len(SEEN)
    assert (
        call(base + f"/addon/focus/api/tickets?orch-frame={got['file']}", headers=img)[0] == 401
    )  # files only
    for other in (
        "/api/chart?s=kampagnen&c=c1",  # the Sheets add-on's chart pictures, gone with it (ORCH-4130)
        "/api/sheet?s=kampagnen",
        "/api/download?s=kampagnen",
        "/api/charts",
        "/api/chart/x",
        "/api/chartx",
    ):
        sep = "&" if "?" in other else "?"
        assert call(base + f"/addon/focus{other}{sep}orch-frame={got['file']}", headers=img)[0] == 401, other
    assert (
        call(base + f"/addon/focus/api/file?orch-frame={got['pass']}", headers=img)[0] == 401
    )  # header only
    assert (
        call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": got["file"]})[0] == 401
    )  # file: query only
    assert (
        call(base + f"/api/events?orch-frame={got['file']}", headers=img)[0] == 401
    )  # never a dashboard call
    j = {**FRAME, "Content-Type": "application/json"}
    assert call(base + f"/addon/focus/api/act?orch-frame={got['file']}", "POST", j, b"{}")[0] in (
        401,
        403,
    )  # never a POST
    assert len(SEEN) == n


def test_a_pass_belongs_to_the_address_it_was_minted_on(stack, monkeypatch):
    base, _ = stack
    _with_person(monkeypatch)
    p = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])["pass"]
    assert call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": p})[0] == 200
    assert call(base + "/addon/focus/api/x", headers={**FRAME, **REMOTE, "X-Orch-Frame": p})[0] == 401


def test_a_shipped_addons_files_and_answers_never_run_script(stack):
    """ORCH-186 review H1: an agent's SVG or HTML under a shipped add-on's /api/ runs no script, so it can never
    use a pass; the add-on's own page keeps its scripts (sandboxed)."""
    base, _ = stack
    _c, _b, h = call(base + "/addon/focus/api/order/x/file/evil.svg")
    csp = h["Content-Security-Policy"]
    assert csp.startswith("sandbox;") and "allow-scripts" not in csp and "default-src 'none'" in csp
    _c, _b, h = call(base + "/addon/focus/t/t_abcdef")
    assert "allow-scripts" in h["Content-Security-Policy"]


def test_the_file_pass_is_taken_off_however_its_name_is_written(stack, monkeypatch):
    base, _ = stack
    _with_person(monkeypatch)
    f = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])["file"]
    img = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "image"}
    assert call(base + f"/addon/focus/api/file?a=1&orch%2Dframe={f}&b=2", headers=img)[0] == 200
    assert SEEN[-1][1] == "/api/file?a=1&b=2"
    # a value that only mentions the name is no pass (review I3)
    signed_in = {"Sec-Fetch-Site": "same-origin", "Cookie": "orch_page_x=1"}
    assert call(base + "/addon/focus/api/x?q=orch-frame", headers=signed_in)[0] == 200


def test_the_shipped_tables_give_no_add_on_page_a_dashboard_call(monkeypatch):
    import importlib

    monkeypatch.undo()  # the autouse stand-in tables
    fresh = importlib.reload(framepass)
    assert fresh.FRAME_ROOT == {} and fresh.FRAME_OPS == {} and not fresh.ALL_ROOT_PATHS


# ORCH-186 review M1: a page's pass runs only its own list of the person's actions.
def _act_with_pass(base, p, op, args, origin="null"):
    h = {**FRAME, "Content-Type": "application/json", "X-Orch-Frame": p, "X-Orch-Op": op}
    if origin is None:
        h.pop("Origin")
    return call(base + "/api/act", "POST", h, json.dumps({"op": op, "args": args}).encode())


@pytest.mark.parametrize(
    "op,args",
    [
        ("logins.renew", {}),
        ("settings.set", {"key": "x", "value": "y"}),
        ("update.start", {}),
        ("run.start", {"ticket": "t_abcdef"}),
        ("addon.set", {"name": "relay", "on": True}),
        ("check.add", {"ticket": "t_abcdef", "text": "x"}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"title": "changed"}}),
        ("ticket.patch", {"ticket": "t_abcdef", "data": {"status": "done"}, "extra": 1}),
    ],
)
def test_a_focus_pass_trying_a_core_action_is_refused(stack, monkeypatch, op, args):
    import orch_dashboard.server as srvmod

    base, _ = stack
    _with_person(monkeypatch)
    ran = []
    monkeypatch.setattr(
        srvmod.Handler,
        "_act_run",
        lambda self, *a: ran.append(a) or self._send(200, b"{}", "application/json"),
    )
    p = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])["pass"]
    code, body, _ = _act_with_pass(base, p, op, args)
    assert code == 403 and b"may not do that" in body and not ran


def test_a_focus_pass_runs_focus_own_actions_and_needs_the_frame_origin(stack, monkeypatch):
    import orch_dashboard.server as srvmod

    base, _ = stack
    _with_person(monkeypatch)
    ran = []
    monkeypatch.setattr(
        srvmod.Handler,
        "_act_run",
        lambda self, *a: ran.append(a) or self._send(200, b"{}", "application/json"),
    )
    p = json.loads(_mint(base, headers={"X-Orch-Page": "secret"})[1])["pass"]
    done = {"ticket": "t_abcdef", "data": {"status": "done"}, "if_revision": 3}
    assert _act_with_pass(base, p, "ticket.patch", done)[0] == 200 and ran[-1][2] is True  # as the person
    assert (
        _act_with_pass(base, p, "answer", {"ticket": "t_abcdef", "question": "q1", "answer": "Yes"})[0] == 200
    )
    n = len(ran)
    assert (
        _act_with_pass(base, p, "answer", {"ticket": "t_abcdef"}, origin=None)[0] == 401
    )  # no Origin: refused
    assert len(ran) == n


def test_frames_never_get_allow_same_origin():
    """The fence itself: neither the frame attribute nor the page's own header may ever allow same-origin."""
    from pathlib import Path

    import orch_dashboard.server as srvmod

    js = (Path(srvmod.__file__).parent / "web/pages/settings.js").read_text()
    flags = re.search(r"const SHIPPED_SANDBOX = '([^']*)'", js).group(1)
    for policy in (flags, srvmod.SHIPPED_SANDBOX, srvmod.FILE_CSP):
        assert "allow-same-origin" not in policy and "allow-top-navigation" not in policy
    assert srvmod.SHIPPED_SANDBOX == "sandbox " + flags  # frame and header say the same
    assert "sandbox:shipped ? SHIPPED_SANDBOX : 'allow-scripts'" in js  # every add-on frame is sandboxed


def test_a_revoked_sign_in_drops_every_pass(stack, monkeypatch):
    base, _ = stack
    person = _with_person(monkeypatch)
    _mint(base, headers={"X-Orch-Page": "secret"})
    assert LAST["srv"].frame_passes._passes
    person.revoked = True
    call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": "x" * 43})
    assert not LAST["srv"].frame_passes._passes


IN_FRAME = {"Sec-Fetch-Dest": "iframe"}


def _not_running(ws, name):
    """The dashboard has just looked: this add-on's service is not running (restarting)."""
    import time

    import orch_dashboard.server as srvmod

    srvmod._PORTS[(str(ws), name)] = (time.monotonic(), None, srvmod._services_stamp())


def test_orch1055_a_restarting_addon_page_loads_itself_again_in_its_frame(stack):
    base, _port = stack
    _not_running(LAST["ws"], "viewer")
    code, body, headers = call(base + "/addon/viewer/", headers=IN_FRAME)
    assert code == 503 and headers["Retry-After"] == "2"
    assert headers["Content-Type"].startswith("text/html") and headers["Cache-Control"] == "no-store"
    # its one script tells the dashboard page to open the frame again (a reload from inside would be cross-site)
    import base64
    import hashlib

    script = re.search(rb"<script>(.*?)</script>", body).group(1)
    assert script == b"parent.postMessage({orch:'frame-starting'},'*')"
    digest = base64.b64encode(hashlib.sha256(script).digest()).decode()
    csp = headers["Content-Security-Policy"]
    assert csp == f"default-src 'none'; script-src 'sha256-{digest}'; frame-ancestors 'self'"
    assert body.count(b"<script") == 1 and b"<p>" not in body  # no words: the dashboard shows its skeleton


def test_orch1055_only_the_frame_itself_gets_the_page_that_loads_again(stack):
    base, _port = stack
    _not_running(LAST["ws"], "viewer")
    assert call(base + "/addon/viewer/")[0] == 404  # no Sec-Fetch-Dest: a script, a call, another program
    assert call(base + "/addon/viewer/api/x", headers={"Sec-Fetch-Dest": "empty"})[0] == 404
    assert call(base + "/addon/nopage/", headers=IN_FRAME)[0] == 404  # no page: nothing to wait for
    assert call(base + "/addon/ghost/", headers=IN_FRAME)[0] == 404  # not an add-on here
    assert call(base + "/addon/viewer/../x", headers=IN_FRAME)[0] == 404


def test_orch1055_an_addon_not_answering_yet_gets_the_page_that_loads_again(stack, monkeypatch):
    import socket

    import orch_dashboard.server as srvmod

    base, _port = stack
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    dead = s.getsockname()[1]
    s.close()  # nobody listens there: the service is between its stop and its start
    monkeypatch.setattr(srvmod.Handler, "_upstream_port", lambda self, name: dead)
    assert call(base + "/addon/viewer/", headers=IN_FRAME)[0] == 503
    assert call(base + "/addon/viewer/")[0] == 502


def test_orch_3709_an_addon_redirect_keeps_its_place_under_the_dashboard():
    from orch_dashboard.server import _proxy_location as loc

    assert loc("/files/x", "files", 9000) == "/addon/files/files/x"
    assert loc("/addon/files/files/x", "files", 9000) == "/addon/files/files/x"  # it knew its prefix
    assert loc("http://127.0.0.1:9000/s?a=1", "files", 9000) == "/addon/files/s?a=1"
    for bad in (
        None,
        "",
        "//evil.example/x",
        "https://evil.example/",
        "http://127.0.0.1:9001/x",
        "/a\r\nX: y",
        "/\\evil",
    ):
        assert loc(bad, "files", 9000) is None, bad


def _relay_session(monkeypatch, right):
    """A relay sign-in record as orch.dashlogin keeps it (door relay, the right the relay gave), for the cookie and
    page key below. The stack's test folder holds no sign-in keys, so the record lookup is stood in for."""
    from orch import dashlogin, personid

    rec = {"sid": "s_relay1", "door": "relay", "person": "rp_sev01", "name": "Sev", "right": right}

    def from_headers(root, headers, need_page=True):
        if "orch_relay_test=c1" not in (headers.get("Cookie") or ""):
            return None
        return dict(rec) if not need_page or headers.get("X-Orch-Page") == "p1" else None

    monkeypatch.setattr(dashlogin, "from_headers", from_headers)
    monkeypatch.setattr(dashlogin, "alive", lambda root, sid: dict(rec) if sid == rec["sid"] else None)
    monkeypatch.setattr(personid, "remember", lambda *a, **k: None)
    return {"Cookie": "orch_relay_test=c1", "X-Orch-Page": "p1"}


@pytest.mark.parametrize("right", ["owner", "member"])
def test_a_relay_sign_in_vouches_to_an_addon_page_only_for_the_owner(stack, monkeypatch, right):
    """ORCH-3948: the owner signed in through the relay opens Personal (it needs the act vouch, X-Orch-Person);
    another person signed in through the relay gets the read vouch only, directly and through a frame pass."""
    from orch import pagesession

    base, _ = stack
    monkeypatch.setattr(
        pagesession, "vouch_key", lambda root, create=False: "workspace-vouch-key-" + "k" * 30
    )
    who = _relay_session(monkeypatch, right)
    # only the add-ons on the owner list (Personal) get it: any other add-on page (Insights) still only reads
    assert call(base + "/addon/focus/api/x", headers=who)[0] == 200
    assert not SEEN[-1][2].get(pagesession.VOUCH_HEADER) and SEEN[-1][2].get(pagesession.READ_VOUCH_HEADER)
    monkeypatch.setattr(
        server_mod, "OWNER_VOUCH", ("focus",)
    )  # the stack's shipped add-on stands in for Personal
    owner = right == "owner"
    assert call(base + "/addon/focus/api/x", headers=who)[0] == 200
    assert bool(SEEN[-1][2].get(pagesession.VOUCH_HEADER)) is owner
    assert bool(SEEN[-1][2].get(pagesession.READ_VOUCH_HEADER)) is not owner
    code, body, _ = _mint(base, headers=who)
    assert code == 200, body
    p = json.loads(body)["pass"]
    assert call(base + "/addon/focus/api/x", headers={**FRAME, "X-Orch-Frame": p})[0] == 200
    assert bool(SEEN[-1][2].get(pagesession.VOUCH_HEADER)) is owner
    # the cookie alone (no page key) never acts, so it never vouches as the person, owner or not
    assert call(base + "/addon/focus/api/x", headers={"Cookie": who["Cookie"]})[0] == 200
    assert not SEEN[-1][2].get(pagesession.VOUCH_HEADER)


def test_a_click_of_anyone_who_may_act_is_vouched_for_to_files_only(stack, monkeypatch):
    """ORCH-4975: Files takes a star or its switch only with the act vouch. Someone signed in with a password or
    through the relay who may act here (do_POST checked it) keeps those clicks; their reads stay read vouches."""
    from orch import pagesession

    base, _ = stack
    key = "workspace-vouch-key-" + "k" * 30
    monkeypatch.setattr(pagesession, "vouch_key", lambda root, create=False: key)
    who = _relay_session(monkeypatch, "member")
    j = {**who, "Content-Type": "application/json", "Origin": base}
    act = (base + "/addon/focus/api/act", "POST", j, b"{}")
    assert call(*act)[0] == 200 and not SEEN[-1][2].get(pagesession.VOUCH_HEADER)
    # the stack's shipped add-on stands in for Files; "viewer" is not shipped with orch and never gets the word
    monkeypatch.setattr(server_mod, "ACT_VOUCH", ("focus", "viewer"))
    assert call(*act)[0] == 200 and SEEN[-1][2].get(pagesession.VOUCH_HEADER) == key
    assert call(base + "/addon/focus/api/x", headers=who)[0] == 200
    assert not SEEN[-1][2].get(pagesession.VOUCH_HEADER) and SEEN[-1][2].get(pagesession.READ_VOUCH_HEADER)
    assert call(base + "/addon/viewer/api/act", "POST", j, b"{}")[0] == 200
    assert not SEEN[-1][2].get(pagesession.VOUCH_HEADER)
    n = len(SEEN)
    assert call(act[0], "POST", {**j, "X-Orch-Page": ""}, b"{}")[0] == 403 and len(SEEN) == n


@pytest.mark.parametrize(
    ("tok", "owner_flag", "label", "want"),
    [
        ({"door": "password", "person": "p_sev01"}, True, "pw.p_sev01", True),
        ({"door": "password", "person": "p_lea01"}, False, "pw.p_lea01", False),
        ({"door": "relay", "person": "rp_sev01", "right": "owner"}, None, "relay.rp_sev01", True),
        ({"door": "relay", "person": "rp_lea01", "right": "member"}, None, "relay.rp_lea01", False),
        ({"door": "relay", "person": "rp_sev01", "right": "owner"}, None, None, False),  # may not act
        ({"door": "token", "person": "Sev"}, True, "Sev", False),  # a retired token login never is
        (None, True, "x", False),
    ],
)
def test_is_owner_reads_the_session_record_only(monkeypatch, tok, owner_flag, label, want):
    """ORCH-3948: which password or relay sign-in is the owner's (and so may be vouched for to an add-on page)."""
    from orch import signin

    from orch_dashboard import tokenlogin

    monkeypatch.setattr(tokenlogin, "label_of", lambda h, t: label)
    monkeypatch.setattr(
        signin,
        "person",
        lambda root, pid: {"id": pid, "owner": owner_flag} if owner_flag is not None else None,
    )
    h = type("H", (), {"root": None})()
    assert tokenlogin.is_owner(h, tok) is want


def test_is_owner_fails_closed_when_the_sign_in_file_cannot_be_read(monkeypatch):
    from orch import signin

    from orch_dashboard import tokenlogin

    def broken(root, pid):
        raise OSError("unreadable")

    monkeypatch.setattr(tokenlogin, "label_of", lambda h, t: "pw.p_sev01")
    monkeypatch.setattr(signin, "person", broken)
    h = type("H", (), {"root": None})()
    assert tokenlogin.is_owner(h, {"door": "password", "person": "p_sev01"}) is False


def test_one_browser_pushes_out_only_its_own_frame_passes():
    """ORCH-4981: a sign-in that asks again and again does not end the passes of the others."""
    from orch_dashboard.framepass import FramePasses

    passes = FramePasses(life=60, limit=8)
    a, fa = passes.issue("focus", True, "tag", who="anna")
    first, _ = passes.issue("focus", False, "tag", who="loop")
    for _ in range(20):
        last, _ = passes.issue("focus", False, "tag", who="loop")
    assert passes.check(a, "tag", "header") and passes.check(fa, "tag", "file")
    assert passes.check(first, "tag", "header") is None and passes.check(last, "tag", "header")
    assert len(passes._passes) <= 8


BIG = b"/* a shared stylesheet */\n" + b".card { display: block; }\n" * 400


def _upstream(monkeypatch, ctype, body=BIG, extra=()):
    def do_GET(self):
        self.send_response(200)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    monkeypatch.setattr(Up, "do_GET", do_GET)


@pytest.mark.parametrize(
    "path,ctype",
    [
        ("kit/widgets.css", "text/css; charset=utf-8"),
        ("web/app.js", "application/javascript"),
        ("web/app.js", "text/javascript"),
        ("api/state.json", "application/json"),
        ("kit/icon.svg", "image/svg+xml"),
    ],
)
def test_orch_4802_an_addon_pages_text_is_sent_compressed(stack, monkeypatch, path, ctype):
    base, _ = stack
    _upstream(monkeypatch, ctype)
    plain_code, plain, plain_h = call(base + "/addon/focus/" + path)
    code, body, h = call(base + "/addon/focus/" + path, headers={"Accept-Encoding": "gzip"})
    assert plain_code == code == 200 and plain == BIG and plain_h["Content-Encoding"] is None
    assert h["Content-Encoding"] == "gzip" and gzip.decompress(body) == BIG and len(body) < len(BIG) / 4
    assert h["Content-Type"] == ctype and h["Vary"] == "Accept-Encoding"
    assert int(h["Content-Length"]) == len(body)
    # the frame's security headers are the same, packed or not
    for k in ("Content-Security-Policy", "Referrer-Policy", "X-Content-Type-Options", "Cache-Control"):
        assert h[k] == plain_h[k], k


def test_orch_4802_an_unchanged_addon_file_is_not_sent_again(stack, monkeypatch):
    base, _ = stack
    url, gz = base + "/addon/focus/kit/widgets.css", {"Accept-Encoding": "gzip"}
    _upstream(monkeypatch, "text/css")
    _c, _b, first = call(url, headers=gz)
    code, body, h = call(url, headers={**gz, "If-None-Match": first["ETag"]})
    assert code == 304 and body == b""
    assert (
        h["Content-Security-Policy"] == first["Content-Security-Policy"]
        and h["Cache-Control"] == first["Cache-Control"]
    )
    # a plain ask never gets "unchanged" for the compressed copy
    assert call(url, headers={"If-None-Match": first["ETag"]})[0] == 200
    _upstream(monkeypatch, "text/css", BIG + b".new {}")
    code, body, h = call(url, headers={**gz, "If-None-Match": first["ETag"]})
    assert code == 200 and gzip.decompress(body).endswith(b".new {}") and h["ETag"] != first["ETag"]
    # an answer that is no file has no tag
    _c, _b, h = call(base + "/addon/focus/api/state.json", headers=gz)
    assert h["ETag"] is None


@pytest.mark.parametrize(
    "ctype,extra,ask",
    [
        ("image/png", (), {}),
        ("font/woff2", (), {}),
        ("application/zip", (), {}),
        ("text/event-stream", (), {}),
        ("text/plain", (), {"Range": "bytes=0-99"}),
    ],
)
def test_orch_4802_packed_files_streams_and_parts_are_left_as_they_are(stack, monkeypatch, ctype, extra, ask):
    base, _ = stack
    _upstream(monkeypatch, ctype, extra=extra)
    code, body, h = call(base + "/addon/focus/api/file", headers={"Accept-Encoding": "gzip", **ask})
    assert code == 200 and body == BIG and h["Content-Encoding"] is None and h["Content-Type"] == ctype


@pytest.mark.parametrize("path", ["api/file/shot.png", "api/x.js", "page/t_abcdef/x.css"])
def test_orch_4802_an_answer_that_depends_on_the_person_is_never_tagged_or_unchanged(
    stack, monkeypatch, path
):
    base, _ = stack
    _upstream(monkeypatch, "text/css")
    for ask in ({}, {"If-None-Match": "*"}):
        code, body, h = call(base + "/addon/focus/" + path, headers=ask)
        assert code == 200 and body == BIG and h["ETag"] is None, ask


def test_orch_4802_tags_are_compared_exactly(stack, monkeypatch):
    base, _ = stack
    url = base + "/addon/focus/kit/widgets.css"
    _upstream(monkeypatch, "text/css")
    tag = call(url)[2]["ETag"]
    assert call(url, headers={"If-None-Match": tag})[0] == 304
    assert call(url, headers={"If-None-Match": f'"other", {tag}'})[0] == 304
    assert call(url, headers={"If-None-Match": "*"})[0] == 304
    for wrong in ("W/" + tag, tag[:-2] + '"', tag.strip('"')):
        assert call(url, headers={"If-None-Match": wrong})[0] == 200, wrong


def test_orch_4802_text_names_the_encoding_choice_also_when_sent_plain(stack, monkeypatch):
    base, _ = stack
    _upstream(monkeypatch, "text/css", b"a{}")
    assert (
        call(base + "/addon/focus/kit/small.css", headers={"Accept-Encoding": "gzip"})[2]["Vary"]
        == "Accept-Encoding"
    )
    _upstream(monkeypatch, "text/css")
    for ask in ({}, {"Accept-Encoding": "gzip", "Range": "bytes=0-9"}):
        h = call(base + "/addon/focus/kit/widgets.css", headers=ask)[2]
        assert h["Vary"] == "Accept-Encoding" and h["Content-Encoding"] is None, ask


@pytest.mark.parametrize("path", ["kit/widgets.css", "api/state.json"])
def test_orch_4802_an_answer_the_addon_packed_keeps_its_name(stack, monkeypatch, path):
    base, _ = stack
    packed = gzip.compress(BIG)
    _upstream(monkeypatch, "text/css", packed, extra=(("Content-Encoding", "gzip"),))
    code, body, h = call(base + "/addon/focus/" + path, headers={"Accept-Encoding": "gzip"})
    assert code == 200 and body == packed and h["Content-Encoding"] == "gzip"
