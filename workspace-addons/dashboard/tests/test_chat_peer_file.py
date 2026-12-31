"""ORCH-5126: the file another workspace sent in a conversation is saved with one click on its chip in Chat.
The route asks core's one fetch (relay.received_file, the one behind `orch relay download`, through mobile.py) and always answers
with a download: the file is data from outside and is never shown or run on the page."""

from __future__ import annotations

import threading
import urllib.error
import urllib.request

import pytest
from orch import relay
from orch.errors import Refused

MID = "m_zrs13i91ge7jenen"


def _get(base, path):
    try:
        with urllib.request.urlopen(base + path) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


@pytest.fixture
def server(tmp_path, act_orch):
    from orch_dashboard.server import make_server

    root = tmp_path / "Pilatus"
    (root / ".orch" / "tickets").mkdir(parents=True)
    srv = make_server(root, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", root
    srv.shutdown()
    srv.server_close()


def test_the_file_of_a_message_is_a_download_under_its_name(server, monkeypatch):
    base, root = server
    asked = []

    def fetch(r, mid):
        asked.append((r, mid))
        return "Plän für März.html", b"<script>alert(1)</script>"

    monkeypatch.setattr(relay, "received_file", fetch)
    status, hdr, body = _get(base, f"/api/chat/file/{MID}")
    assert status == 200 and body == b"<script>alert(1)</script>" and asked == [(root, MID)]
    assert hdr["Content-Type"] == "application/octet-stream" and hdr["X-Content-Type-Options"] == "nosniff"
    assert hdr["Content-Disposition"].startswith("attachment; ") and "Pl%C3%A4n" in hdr["Content-Disposition"]
    assert "sandbox" in hdr["Content-Security-Policy"] and "no-store" in hdr["Cache-Control"]
    assert not (root / "received").exists(), "nothing is written into the workspace for a click"


def test_a_file_that_is_gone_says_what_to_do(server, monkeypatch):
    base, _ = server

    def gone(r, mid):
        raise Refused(f"Message {mid} is not in .orch/inbox/. Run: orch relay inbox")

    monkeypatch.setattr(relay, "received_file", gone)
    status, _, body = _get(base, f"/api/chat/file/{MID}")
    assert status == 404 and b"Ask the workspace to send it again." in body and b".orch" not in body


def test_only_a_message_id_is_taken(server, monkeypatch):
    base, _ = server
    monkeypatch.setattr(relay, "received_file", lambda r, mid: pytest.fail("asked core for a bad id"))
    for bad in ("..%2F..%2Fconfig.toml", "t_3467lt", "m_UPPER00000000000"):
        assert _get(base, f"/api/chat/file/{bad}")[0] != 200
