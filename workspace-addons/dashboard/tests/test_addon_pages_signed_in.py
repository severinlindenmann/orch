"""The real page servers of Files, Factory, Usage and Monitor behind the real dashboard (ORCH-4975): their data is
closed on their own address and open through /addon/<name>/ for a signed-in person."""

import functools
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from orch_dashboard import server as server_mod
from orch_dashboard.server import make_server

ADDONS = Path(__file__).resolve().parents[2]
KEY = "workspace-vouch-key-" + "k" * 30


class _Session:
    """A page session stand-in: the cookie reads, the cookie plus the page secret acts (PageSession.can_act)."""

    revoked = False

    def can_act(self, headers, port):
        return self.cookie_ok(headers, port) and headers.get("X-Orch-Page") == "secret"

    def cookie_ok(self, headers, port):
        return "orch_page" in (headers.get("Cookie") or "")


READS = {"Cookie": "orch_page_x=1"}
ACTS = {**READS, "X-Orch-Page": "secret"}


def call(url, headers=None, body=None):
    req = urllib.request.Request(url, headers=headers or {}, data=body)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _serve(srv):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def behind(ws, monkeypatch):
    """behind(<name>, **make_server options) -> (the add-on's own address, its address in the dashboard)."""
    import importlib

    from orch import pagesession

    monkeypatch.setattr(pagesession, "vouch_key", lambda root, create=False: KEY)
    up = []

    def start(name, **options):
        monkeypatch.syspath_prepend(str(ADDONS / name / "src"))
        addon = importlib.import_module(f"orch_{name}.server").make_server(ws, 0, **options)
        up.append(_serve(addon))
        port = addon.server_address[1]
        monkeypatch.setattr(server_mod.Handler, "_upstream_port", lambda self, n: port if n == name else None)
        monkeypatch.setattr(server_mod.Handler, "_shipped", lambda self, n: n == name)
        dash = make_server(ws, 0, orch_bin=sys.executable)
        dash.RequestHandlerClass = functools.partial(dash.RequestHandlerClass, session=_Session())
        up.append(_serve(dash))
        return f"http://127.0.0.1:{port}", f"http://127.0.0.1:{dash.server_address[1]}/addon/{name}"

    yield start
    for s in up:
        if hasattr(s, "indexer"):
            s.indexer.stop.set()
        s.shutdown()
        s.server_close()


@pytest.mark.parametrize(
    ("name", "path", "options"),
    [
        ("files", "/api/status", {"background": False}),
        ("factory", "/api/autopilot", {}),
        ("usage", "/api/page", {"gather": lambda root: {"accounts": [], "switcher": False, "warnings": []}}),
        ("monitor", "/api/rules", {}),
    ],
)
def test_the_data_opens_through_the_dashboard_only(behind, name, path, options):
    own, dash = behind(name, **options)
    code, body = call(own + path)
    assert code == 403 and body.startswith(b"Sign in to ")
    assert call(own + "/")[0] == 200
    assert call(dash + path)[0] in (401, 403)
    for who in (READS, ACTS):
        code, body = call(dash + path, who)
        assert code == 200 and isinstance(json.loads(body), dict), body[:300]


def test_a_files_click_works_through_the_dashboard_for_someone_who_may_act(behind):
    own, dash = behind("files", background=False)
    base = dash.partition("/addon/")[0]
    body = json.dumps({"op": "show_ignored", "args": {"on": True}}).encode()
    direct = {"Origin": own, "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"}
    assert call(own + "/api/act", direct, body)[0] == 403
    j = {"Origin": base, "Content-Type": "application/json"}
    assert call(dash + "/api/act", {**j, **READS}, body)[0] == 403
    assert call(dash + "/api/act", {**j, **ACTS}, body) == (200, b'{"result": {"show_ignored": true}}')
