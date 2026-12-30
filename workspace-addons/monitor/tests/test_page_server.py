"""The page server's GET /api/page: the page model from the same documents as the CLI (ORCH-3562 M2)."""

import json
import threading
import urllib.error
import urllib.request

from orch_monitor import server


def test_api_page_is_the_page_model_of_this_computer(ws, monkeypatch):
    root, _ = ws
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    code, doc = server.answer(root, "/api/page", "")
    assert code == 200 and doc["schema"] == "orch.monitor.page/1"
    assert [c["id"] for c in doc["computers"]] == ["this"]
    view = doc["views"]["this"]
    assert view["sentence"]["say"]  # one plain line first, always
    assert [n["label"] for n in view["numbers"]][:2] == ["Processor", "Memory"]
    assert view["numbers"][-1]["label"] == "Helpers"
    assert doc["rules"]["rows"], "the built-in rules are listed"
    assert "<" not in json.dumps(doc)


def test_page_and_its_script_are_served(ws):
    root, _ = ws
    srv = server.make_server(root, 0, nonce="0" * 32)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    port = srv.server_address[1]
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/web/monitor.js", timeout=5) as r:
            assert b"api/page" in r.read()
    finally:
        srv.shutdown()
        srv.server_close()


def test_reads_need_the_dashboards_word_on_this_computer_too(ws, monkeypatch):
    """ORCH-4975: a program on this computer sets Host and Sec-Fetch-Site freely; only the vouch opens /api/."""
    from orch import pagesession

    root, _ = ws
    monkeypatch.setattr(pagesession, "vouch_key", lambda root, create=False: "workspace-vouch-key-" + "k" * 30)
    reader = {pagesession.READ_VOUCH_HEADER: pagesession.read_vouch_key(root)}
    srv = server.make_server(root, 0, nonce="0" * 32)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def get(path, headers):
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    try:
        for path in ("/api/page", "/api/status", "/api/rules", "/api/actions", "/api/history"):
            code, body = get(path, {})
            assert code == 403 and body.startswith(b"Sign in to "), path
            assert get(path, {"X-Orch-Reader": "guess", "X-Orch-Person": "guess"})[0] == 403, path
            assert get(path, reader)[0] == 200, path
        assert get("/ready?c=" + "0" * 32, {})[0] == 200  # how orch start knows it is Monitor's
    finally:
        srv.shutdown()
        srv.server_close()


def test_api_page_sends_hour_day_and_month_for_the_live_card(ws, monkeypatch):
    root, _ = ws
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    _, doc = server.answer(root, "/api/page", "")
    r = doc["views"]["this"]["ranges"]
    assert set(r) == {"hour", "day", "month"} and r["day"]["step"] == 3600 and r["month"]["step"] == 86400
    assert all(n.get("chart") for n in doc["views"]["this"]["numbers"])


def test_the_dashboard_shows_the_monitor_page():
    """The dashboard's Monitor entry opens page C (owner pick of 9 Dec), not only the plain view (ORCH-3681)."""
    import tomllib
    from importlib import resources

    m = tomllib.loads(resources.files("orch_monitor").joinpath("orch-addon.toml").read_text(encoding="utf-8"))
    assert m["page"]["path"] == "/" and m["background"] is True


def test_facts_show_plainly_without_a_details_toggle():
    # E2E r12 #23: owner rule, no "Details" toggles: the facts under the numbers are shown as they are
    from pathlib import Path

    js = (Path(server.__file__).parent / "web" / "monitor.js").read_text(encoding="utf-8")
    assert "h('details'" not in js and "'Details'" not in js
    assert "h('div', {className: 'mon-details'}," in js
