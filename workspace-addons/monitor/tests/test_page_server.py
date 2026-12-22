"""The page server's GET /api/page: the page model from the same documents as the CLI (ORCH-3562 M2)."""

import json
import threading
import urllib.error
import urllib.request

import pytest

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


def test_a_page_that_cannot_load_answers_one_fixed_sentence_and_logs_why_without_the_key(ws, monkeypatch):
    """ORCH-4802: the server's own words go only to the problem log, and a key in them goes nowhere."""
    from orch import diag, hider

    root, _ = ws
    key = "sk-test-planted-4802-abcdef0123456789"

    def broken(*a):
        raise OSError("x" * 285 + " " + key + " is refused")  # a cut before hiding would leave half a key

    monkeypatch.setattr(server, "answer", broken)
    monkeypatch.setattr(server.Handler, "_fence", lambda self, api: None)  # the sign-in is tested elsewhere
    srv = server.make_server(root, 0, nonce="0" * 32)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with hider.use_hider(hider.Hider({"api": key})):
            # in this thread, with the hider: what the handler calls
            server._page_failed(root, OSError("x" * 285 + " " + key + " is refused"))
            with pytest.raises(urllib.error.HTTPError) as got:
                urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/page", timeout=5)
            diag.flush()
        body = got.value.read().decode()
    finally:
        srv.shutdown()
        srv.server_close()
    assert got.value.code == 503 and json.loads(body) == {"error": server.NO_ANSWER}
    log = "".join(f.read_text(encoding="utf-8") for f in (root / ".orch").rglob("*.jsonl"))
    assert "addon.page_failed" in log and "xxxx" in log
    assert key[:10] not in log and key[:10] not in body

    def no_log(*a, **kv):
        raise RuntimeError("disk full")

    monkeypatch.setattr(diag, "error", no_log)
    server._page_failed(root, OSError("x"))  # never raises: the 503 stays a 503
