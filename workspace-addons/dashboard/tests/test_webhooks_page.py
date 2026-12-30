"""ORCH-4577: the Webhooks page: GET /api/webhooks (the core's `orch relay webhook view --json`, kept for a minute),
the page module it is served with, and the one write that is new: Turn off (op webhook.off)."""

import json
import sys
import threading
import urllib.error
import urllib.request

import pytest

from orch_dashboard import actions, mobile
from orch_dashboard.server import make_server

VIEW = {
    "relay": "ok",
    "outgoing_shown": True,
    "at": "2026-12-20T09:00:00Z",
    "incoming": [{"id": "wh_abcdefghij", "kind": "every", "state": "active"}],
    "outgoing": [],
    "calls": [],
    "held": [],
}


@pytest.fixture
def orch(tmp_path):
    f = tmp_path / "orch"
    log = tmp_path / "calls.jsonl"
    f.write_text(f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
open({str(log)!r}, "a").write(json.dumps(a) + "\\n")
if a[:3] == ["relay", "webhook", "view"]: print(json.dumps({VIEW!r}))
else: sys.exit(2)
""")
    f.chmod(0o755)
    return str(f)


def reads(tmp_path):
    f = tmp_path / "calls.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


@pytest.fixture(autouse=True)
def clean_cache():
    mobile._WEBHOOKS.clear()
    yield
    mobile._WEBHOOKS.clear()


def serve(ws, orch_bin):
    srv = make_server(ws, 0, orch_bin=orch_bin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_api_webhooks_answers_the_core_json_and_404_without_it(ws, orch, tmp_path):
    srv, base = serve(ws, orch)
    try:
        assert json.loads(urllib.request.urlopen(base + "/api/webhooks").read()) == VIEW
        js = urllib.request.urlopen(base + "/pages/webhooks.js")
        assert (
            js.headers["Content-Type"].startswith("text/javascript")
            or "javascript" in js.headers["Content-Type"]
        )
        assert b"webhooksPage" in js.read()
    finally:
        srv.shutdown()
    srv, base = serve(ws, None)
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/webhooks")
        assert e.value.code == 404
    finally:
        srv.shutdown()


def test_the_relay_answer_is_kept_for_a_minute_and_a_write_skips_it(ws, orch, tmp_path, monkeypatch):
    assert mobile.load_webhooks(ws, orch) == VIEW
    assert mobile.load_webhooks(ws, orch) == VIEW
    assert len([c for c in reads(tmp_path) if c[:3] == ["relay", "webhook", "view"]]) == 1
    assert mobile.load_webhooks(ws, orch, fresh=True) == VIEW
    assert len(reads(tmp_path)) == 2
    now = mobile.time.monotonic()
    monkeypatch.setattr(mobile.time, "monotonic", lambda: now + mobile.WEBHOOKS_TTL + 1)
    assert mobile.load_webhooks(ws, orch) == VIEW
    assert len(reads(tmp_path)) == 3


def test_a_read_that_fails_keeps_the_last_answer(ws, orch, monkeypatch):
    assert mobile.load_webhooks(ws, orch) == VIEW
    from orch_dashboard import data

    monkeypatch.setattr(data, "run_orch", lambda *a, **k: None)
    assert mobile.load_webhooks(ws, orch, fresh=True) == VIEW
    mobile._WEBHOOKS.clear()
    assert mobile.load_webhooks(ws, orch, fresh=True) is None


def test_turn_off_takes_a_webhook_id_and_nothing_else():
    assert actions.OPS["webhook.off"]({"id": "wh_abcdefghij"}) == (
        ["relay", "webhook", "delete"],
        [],
        ["wh_abcdefghij"],
    )
    argv = actions.build_argv("webhook.off", {"id": "wh_a1b2c3d4e5"})
    assert argv[-3:] == ["delete", "--", "wh_a1b2c3d4e5"] or argv[-2:] == ["--", "wh_a1b2c3d4e5"]
    for args in [
        {"id": "--all"},
        {"id": "wh_short"},
        {"id": "wh_abcdefghijk"},
        {"id": "WH_ABCDEFGHIJ"},
        {"id": "wh_abcdefghij\n--force"},
        {"id": ["wh_abcdefghij"]},
        {"id": None},
        {},
        {"id": "wh_abcdefghij", "by": "agent:x"},
    ]:
        with pytest.raises(actions.BadRequest):
            actions.OPS["webhook.off"](args)


def test_a_webhook_made_here_is_read_at_once(ws, orch, tmp_path):
    from orch import webhooklog

    assert mobile.load_webhooks(ws, orch) == VIEW
    webhooklog.made(ws)  # orch relay webhook new, in a terminal
    assert mobile.load_webhooks(ws, orch) == VIEW
    assert len(reads(tmp_path)) == 2
    assert mobile.load_webhooks(ws, orch) == VIEW  # and kept again
    assert len(reads(tmp_path)) == 2
