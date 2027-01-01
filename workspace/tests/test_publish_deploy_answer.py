"""ORCH-6137: a slow or busy app deploy must not say publish is unreachable."""

from __future__ import annotations

import http.server
import json
import os
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.request

import pytest
from test_net_tls import make_tls_files

from orch import locks, net, publish
from orch.errors import Refused

BUSY = "Another app deploy of this workspace is still running. Try again when it is done."
DENIED = "This token was taken back."


@pytest.fixture
def ws(proj, run, monkeypatch):
    assert run("init", "--yes")[0] == 0
    monkeypatch.setattr(locks, "POLL", 0.02)
    monkeypatch.setattr(locks, "session_pid", lambda: None)
    monkeypatch.setattr(locks, "is_helper", lambda: True)
    return proj


class _Server(http.server.BaseHTTPRequestHandler):
    mode = "busy"

    def _say(self, status, body):
        said = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(said)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(said)
        self.close_connection = True

    def do_GET(self):
        if self.mode == "denied":
            return self._say(401, {"error": "unauthorized", "message": DENIED})
        self._say(200, {})

    def do_PUT(self):
        if self.mode == "reset":  # the app is arriving, no answer: what Windows makes of a lost "busy"
            self.rfile.read(1)
            linger = struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0)  # close = reset
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            socket.socket(fileno=self.connection.detach()).close()
            return
        if self.mode == "gone":  # takes the whole app, then ends the connection without an answer
            self.rfile.read(int(self.headers["Content-Length"]))
            self.close_connection = True
            return
        if self.mode == "slow":  # reads the whole app, answers after the client has left
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(1.5)
            return
        # as publish/src/api.rs apps_put: the refusal comes before the body is read, then the connection ends
        if self.mode == "denied":
            return self._say(401, {"error": "unauthorized", "message": DENIED})
        self._say(429, {"error": "rate_limited", "message": BUSY})

    def log_message(self, *a):
        pass


@pytest.fixture
def server(monkeypatch):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    cfg = {"url": f"http://127.0.0.1:{s.server_port}", "workspace": "w", "token": "orp_testtoken1"}
    monkeypatch.setattr(publish, "_cfg", lambda root: cfg)
    yield _Server
    s.shutdown()
    s.server_close()


def _app(ws, size=0):
    d = ws / "shop"
    d.mkdir()
    (d / "app.toml").write_text('name = "shop"\nstack = "static"\nauth = false\n')
    (d / "data.bin").write_bytes(os.urandom(size))  # random: stays this big when packed
    return d


def _deploy(ws, d):
    return publish.deploy(ws, d, None, False, None, None, False)


@pytest.mark.parametrize("size", [0, 8 * 1024 * 1024])
def test_a_busy_server_is_heard_while_the_app_is_still_being_sent(ws, server, monkeypatch, size):
    monkeypatch.setattr(server, "mode", "busy")
    with pytest.raises(Refused) as e:
        _deploy(ws, _app(ws, size))
    if sys.platform == "win32" and str(e.value) != BUSY:
        # Windows throws an answer away that is still unread when the other side ends the connection
        assert "stopped taking the app before all of it was sent" in str(e.value) and e.value.status is None
        return
    assert str(e.value) == BUSY and e.value.status == 429


def test_a_reset_instead_of_an_answer_is_not_called_unreachable(ws, server, monkeypatch):
    """ORCH-6941: a small app is all sent before "busy" arrives, and Windows then throws that answer away."""
    monkeypatch.setattr(server, "mode", "reset")
    with pytest.raises(Refused) as e:
        _deploy(ws, _app(ws))
    assert "stopped taking the app before all of it was sent" in str(e.value) and e.value.status is None


def test_a_server_that_took_the_whole_app_is_not_said_to_have_stopped_taking_it(ws, server, monkeypatch):
    monkeypatch.setattr(server, "mode", "gone")
    with pytest.raises(Refused) as e:
        _deploy(ws, _app(ws))
    assert "Publish can't be reached" in str(e.value)


@pytest.fixture
def https_server(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Windows only trusts its own store (truststore)")
    crt, key = make_tls_files(tmp_path)
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    s.handle_error = lambda *a: None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    s.socket = ctx.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    cfg = {"url": f"https://127.0.0.1:{s.server_port}", "workspace": "w", "token": "orp_testtoken1"}
    monkeypatch.setattr(publish, "_cfg", lambda root: cfg)
    monkeypatch.setenv("SSL_CERT_FILE", str(crt))
    monkeypatch.setattr(urllib.request, "_opener", None)  # urlopen keeps the first one it made, and its CAs
    yield _Server
    s.shutdown()
    s.server_close()


def test_a_busy_https_server_is_not_called_unreachable(ws, https_server, monkeypatch):
    """Over TLS the server's words are lost when it hangs up mid-upload: orch still says what happened.
    Some systems do let them be read, so both sentences are right."""
    monkeypatch.setattr(https_server, "mode", "busy")
    with pytest.raises(Refused) as e:
        _deploy(ws, _app(ws, 8 * 1024 * 1024))
    said = str(e.value)
    assert said == BUSY or "busy with another app deploy" in said


def test_a_refused_token_is_not_taken_for_a_running_deploy(ws, https_server, monkeypatch):
    monkeypatch.setattr(https_server, "mode", "denied")
    with pytest.raises(Refused) as e:
        _deploy(ws, _app(ws, 8 * 1024 * 1024))
    assert str(e.value) == DENIED and e.value.status == 401


def test_a_slow_deploy_is_not_called_unreachable(ws, server, monkeypatch):
    monkeypatch.setattr(server, "mode", "slow")
    monkeypatch.setattr(publish, "APP_WAIT", 0.3)
    with pytest.raises(Refused) as e:
        _deploy(ws, _app(ws))
    assert "may still be setting it up" in str(e.value) and "can't be reached" not in str(e.value)


def test_an_app_deploy_waits_longer_than_the_server_may_take():
    # publish/src/config.rs defaults: build_secs 300 + test_secs 120 + health_secs 20
    assert publish.APP_WAIT > 300 + 120 + 20


def test_no_server_at_all_still_says_unreachable(ws, monkeypatch):
    cfg = {"url": "http://127.0.0.1:1", "workspace": "w", "token": "orp_testtoken1"}
    monkeypatch.setattr(publish, "_cfg", lambda root: cfg)
    monkeypatch.setattr(net, "RETRY_DELAYS", ())
    with pytest.raises(Refused, match="Publish can't be reached"):
        _deploy(ws, _app(ws))


def test_helpers_send_one_app_at_a_time(ws, monkeypatch):
    seen = []

    def api(root, method, path, body=None, **kw):
        seen.append(sorted(r["name"] for r in locks.rows(ws)))
        return {"name": "shop", "url": "https://h/a/shop", "status": "running", "expires_at": None}

    monkeypatch.setattr(publish, "_api", api)
    monkeypatch.setattr(locks, "WAIT", 0.1)
    d = _app(ws)
    _deploy(ws, d)
    assert seen == [["deploy:shop", publish.APPS_TURN]] and locks.rows(ws) == []
    locks.take(ws, publish.APPS_TURN, None, "agent:other")  # another helper is sending its app
    with pytest.raises(Refused, match="Another app deploy of this workspace is still running"):
        _deploy(ws, d)
    assert len(seen) == 1
