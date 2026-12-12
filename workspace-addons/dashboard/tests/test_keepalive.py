"""ORCH-3907: a connection carries more than one request. Over the private network a proxy (Caddy) dialled a new
connection for each of the ~100 requests of a page, one more round trip each (160-180 ms per request over the
proxy, 1-2 ms local). Only an answer that says its length keeps the connection; an event stream, an HTTP/1.0
request, a body sent in chunks and a body that was not read close it, as before."""

import http.client
import socket

import pytest

from orch_dashboard import server as srv_mod


def _conn(base):
    return http.client.HTTPConnection("127.0.0.1", int(base.rsplit(":", 1)[1]), timeout=15)


def _one(c, method, path, body=None, headers=None):
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    data = r.read()
    return r.status, data, r


def test_several_requests_share_one_connection(server):
    if srv_mod.Handler.protocol_version != "HTTP/1.1":
        pytest.skip("a core without ReadsWholeBody draining keeps HTTP/1.0")
    c = _conn(server)
    try:
        code, body, r = _one(c, "GET", "/app.js")
        assert code == 200 and body and r.version == 11 and not r.will_close
        sock = c.sock
        assert _one(c, "GET", "/style.css", headers={"Accept-Encoding": "gzip"})[0] == 200
        tag = _one(c, "GET", "/app.js")[2].getheader("ETag")
        code, body, _ = _one(c, "GET", "/app.js", headers={"If-None-Match": tag})
        assert code == 304 and body == b""
        assert _one(c, "GET", "/api/state")[0] == 200
        assert c.sock is sock  # no new connection for any of them
        # a refused action whose body was never read: the answer says the connection ends (the body is read away
        # after it and the connection closed), so a proxy never sends a next request on it
        code, _, r = _one(c, "POST", "/api/act", b'{"op": "nope"}', {"Content-Type": "application/json"})
        assert code >= 400 and r.getheader("Connection") == "close" and r.will_close
        code, body, _ = _one(c, "GET", "/style.css")  # on a new connection
        assert code == 200 and body
    finally:
        c.close()


def test_an_answer_without_a_length_closes_the_connection(server):
    c = _conn(server)
    c.request("GET", "/api/events")
    r = c.getresponse()
    try:
        assert r.status == 200 and r.getheader("Content-Length") is None
        assert r.getheader("Connection") == "close" and r.will_close
        assert r.readline() == b"event: rev\n"
    finally:
        r.close()
        c.close()


def _raw(base, data: bytes) -> bytes:
    """Send raw bytes, read until the server closes (a kept connection would time out instead)."""
    s = socket.create_connection(("127.0.0.1", int(base.rsplit(":", 1)[1])), timeout=5)
    try:
        s.sendall(data)
        out = b""
        while True:
            got = s.recv(65536)
            if not got:
                return out
            out += got
    finally:
        s.close()


def test_an_http_1_0_request_is_answered_and_closed(server):
    out = _raw(server, b"GET /style.css HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
    assert out.split(b"\r\n", 1)[0].endswith(b"200 OK")


def test_a_body_in_chunks_closes_the_connection(server):
    out = _raw(
        server,
        b"POST /api/act HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n"
        b"Content-Type: application/json\r\n\r\n5\r\nGET /\r\n0\r\n\r\n",
    )
    assert out.count(b"HTTP/1.") == 1  # the chunk was never taken as a second request
    head = out.split(b"\r\n\r\n", 1)[0].lower()
    if srv_mod.Handler.protocol_version == "HTTP/1.1":
        assert b"connection: close" in head


def test_a_kept_connection_waits_longer_than_one_request_may_take(server, monkeypatch):
    """The idle wait for the next request outlives a proxy's own idle time (keep_idle), while reading a request
    keeps the short timeout: here 0.3 s per request, and the next one comes after 1 s on the same connection."""
    if srv_mod.Handler.protocol_version != "HTTP/1.1":
        pytest.skip("a core without ReadsWholeBody draining keeps HTTP/1.0")
    monkeypatch.setattr(srv_mod.Handler, "timeout", 0.3)
    monkeypatch.setattr(srv_mod.Handler, "keep_idle", 5)
    c = _conn(server)
    try:
        assert _one(c, "GET", "/style.css")[0] == 200
        sock = c.sock
        import time

        time.sleep(1.0)
        assert _one(c, "GET", "/app.js")[0] == 200 and c.sock is sock
    finally:
        c.close()


def test_100_continue_does_not_end_the_connection(server):
    if srv_mod.Handler.protocol_version != "HTTP/1.1":
        pytest.skip("a core without ReadsWholeBody draining keeps HTTP/1.0")
    s = socket.create_connection(("127.0.0.1", int(server.rsplit(":", 1)[1])), timeout=5)
    try:
        s.sendall(b"GET /style.css HTTP/1.1\r\nHost: 127.0.0.1\r\nExpect: 100-continue\r\n\r\n")
        out = b""
        while out.count(b"\r\n\r\n") < 2:  # the interim answer's head and the real answer's head
            got = s.recv(65536)
            assert got, "the connection closed"
            out += got
        interim, head = out.split(b"\r\n\r\n")[:2]
        assert b" 100 " in interim.split(b"\r\n", 1)[0] and b"connection: close" not in interim.lower()
        assert b" 200 " in head.split(b"\r\n", 1)[0] and b"connection: close" not in head.lower()
    finally:
        s.close()


def test_a_request_that_gets_no_answer_ends_the_connection(server, monkeypatch):
    """A path that returns without an answer: the connection ends at once (as with HTTP/1.0); on a kept connection
    the page would otherwise wait for an answer that never comes."""
    monkeypatch.setattr(srv_mod.Handler, "do_GET", lambda self: None)
    s = socket.create_connection(("127.0.0.1", int(server.rsplit(":", 1)[1])), timeout=5)
    try:
        s.sendall(b"GET /app.js HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert s.recv(100) == b""  # closed, not held open (a timeout here fails the test)
    finally:
        s.close()
