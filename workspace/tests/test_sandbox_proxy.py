"""The network door of a sandboxed helper (ORCH-4381, ORCH-4382): only allowed addresses, by name and port."""

from __future__ import annotations

import contextlib
import os
import socket
import ssl
import threading

import pytest

from orch import sandbox_proxy as sp


class Server:
    """Answers every connection with what it got first, then closes."""

    def __init__(self, host="127.0.0.1"):
        self.s = socket.create_server((host, 0))
        self.port, self.got = self.s.getsockname()[1], []
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        with contextlib.suppress(OSError):
            while True:
                c, _ = self.s.accept()
                c.settimeout(5)
                data = c.recv(65536)
                self.got.append(data)
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi")
                c.close()


@pytest.fixture
def server():
    s = Server()
    yield s
    s.s.close()


@pytest.fixture
def door():
    opened = []

    def make(hosts=(), network="list", sock=None, agent="no-such-tool", env=None):
        r = sp.rules(agent, {"network": network, "hosts": list(hosts)}, env or {})
        opened.append(sp.start(r, sock))
        return opened[-1]

    yield make
    for d in opened:
        d.close()


def ask(d, data: bytes, then: bytes = b"") -> bytes:
    if d.sock is not None:
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.connect(str(d.sock))
    else:
        c = socket.create_connection(("127.0.0.1", d.port), timeout=5)
    out = b""
    with c:
        c.settimeout(5)
        c.sendall(data)
        if then:
            out = c.recv(65536)
            c.sendall(then)
        with contextlib.suppress(ConnectionError):
            while more := c.recv(65536):
                out += more
    return out


def hello(name: str | None) -> bytes:
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    out = ssl.MemoryBIO()
    with contextlib.suppress(ssl.SSLWantReadError):
        ctx.wrap_bio(ssl.MemoryBIO(), out, server_hostname=name).do_handshake()
    return out.read()


# ------------------------------------------------------------------ the rules


def test_off_allows_only_the_ai_service_and_list_adds_the_persons_addresses():
    hosts = ["a.example", "b.example:8443"]
    off = sp.rules("claude", {"network": "off", "hosts": hosts}, {})
    assert off.hosts == {("api.anthropic.com", 443)} and not off.any
    some = sp.rules("claude", {"network": "list", "hosts": hosts}, {})
    assert some.allows("A.Example.", 443) and some.allows("a.example", 80) and some.allows("b.example", 8443)
    assert not some.allows("b.example", 443) and not some.allows("x.a.example", 443)
    assert sp.rules("claude", {"network": "open", "hosts": []}, {}).allows("any.example", 22)
    assert not sp.rules("claude", {"network": "new-word", "hosts": hosts}, {}).allows("a.example", 443)
    assert sp.rules("no-such-tool", {"network": "off", "hosts": []}, {}).hosts == frozenset()


def test_a_port_of_this_computer_is_asked_for_by_the_name_the_person_listed():
    hosts = ("localhost:4000", "127.0.0.1:4000", "127.0.0.1:4001", "[::1]:4002", "a.example:4003")
    r = sp.rules("none", {"network": "list", "hosts": hosts}, {})
    assert r.local_names() == {4000: "localhost", 4001: "127.0.0.1", 4002: "[::1]"}
    assert r.local_ports() == (4000, 4001, 4002)
    assert all(r.allows(h, p) for p, h in r.local_names().items())


def test_a_model_gateway_takes_the_place_of_the_ai_service():
    env = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:4000/v1"}
    r = sp.rules("claude", {"network": "off", "hosts": []}, env)
    assert r.hosts == {("127.0.0.1", 4000)} and r.local_ports() == (4000,)


def test_the_mcp_door_of_this_run_only_is_reachable(monkeypatch):
    from types import SimpleNamespace as Door

    from orch import mcpdoor

    doors = [
        Door(run="r_a", address="http://127.0.0.1:4001"),
        Door(run="r_b", address="http://127.0.0.1:4002"),
    ]
    monkeypatch.setattr(mcpdoor, "_open", doors)
    off = {"network": "off", "hosts": []}
    assert sp.rules("no-such-tool", off, {}, run="r_a").local_ports() == (4001,)
    assert sp.rules("no-such-tool", off, {}).local_ports() == ()


# ------------------------------------------------------------------ the door


def test_an_address_on_the_list_is_reached_and_another_is_refused_and_noted(door, server):
    d = door([f"127.0.0.1:{server.port}"])
    req = b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n"
    said = ask(d, req % server.port, b"hello")
    assert said.startswith(b"HTTP/1.1 200") and said.endswith(b"hi") and server.got == [b"hello"]
    other = Server()
    said = ask(d, req % other.port)
    assert b" 403 " in said and b"orch ask" in said
    assert other.got == [] and d.refused == {f"127.0.0.1:{other.port}": 1}
    other.s.close()


def test_plain_http_goes_to_the_named_host_whatever_the_header_says(door, server):
    d = door([f"localhost:{server.port}"])
    said = ask(
        d,
        b"GET http://localhost:%d/x?y=1 HTTP/1.1\r\nHost: other.example\r\nProxy-Authorization: x\r\n"
        b"Accept: */*\r\n\r\n" % server.port,
    )
    assert said.endswith(b"hi")
    lines = server.got[0].decode().split("\r\n")
    assert lines[0] == "GET /x?y=1 HTTP/1.1" and lines[1] == f"Host: localhost:{server.port}"
    assert "other.example" not in server.got[0].decode() and "Proxy" not in server.got[0].decode()


def test_open_does_not_reach_this_computers_own_servers(door, server):
    d = door(network="open")
    for host in ("127.0.0.1", "localhost", "0.0.0.0", "[::ffff:127.0.0.1]"):
        assert b" 403 " in ask(d, f"CONNECT {host}:{server.port} HTTP/1.1\r\n\r\n".encode()), host
    assert server.got == []


def test_open_does_not_reach_a_local_server_by_the_network_address_either(door):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # sends nothing; it only picks this computer's address
        except OSError:
            pytest.skip("no network here")
        ip = s.getsockname()[0]
    if ip.startswith("127."):
        pytest.skip("no network address here")
    srv = Server(ip)
    try:
        assert b" 403 " in ask(door(network="open"), f"CONNECT {ip}:{srv.port} HTTP/1.1\r\n\r\n".encode())
        assert not any(srv.got)
    finally:
        srv.s.close()


@pytest.mark.parametrize(
    "line",
    [
        "GET / HTTP/1.1",
        "CONNECT nohost HTTP/1.1",
        "CONNECT a@b:443 HTTP/1.1",
        "junk",
        "GET ftp://a/ HTTP/1.1",
    ],
)
def test_what_is_no_proxy_request_is_refused(door, line):
    assert ask(door(network="open"), line.encode() + b"\r\n\r\n").startswith(b"HTTP/1.1 400")


def test_an_encrypted_connection_must_ask_for_the_allowed_name(door, monkeypatch):
    d = door(["a.example"])
    reached = []

    def connect(host, port):
        reached.append((host, port))
        raise sp._No(502, "x")

    monkeypatch.setattr(d, "_connect", connect)
    req = b"CONNECT a.example:443 HTTP/1.1\r\n\r\n"
    for inside in (hello("b.example"), hello(None), b"GET / HTTP/1.1\r\n\r\n"):
        assert ask(d, req, inside).startswith(b"HTTP/1.1 200")
        assert reached == []
    assert "b.example:443" in d.refused
    ask(d, req, hello("a.example"))
    assert reached == [("a.example", 443)]


def test_a_public_name_that_leads_back_to_this_computer_is_refused(door, server, monkeypatch):
    d = door([f"a.example:{server.port}"])
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: real("127.0.0.1", *a, **k))
    assert b" 403 " in ask(d, f"CONNECT a.example:{server.port} HTTP/1.1\r\n\r\n".encode())
    assert server.got == []


@pytest.fixture
def far(server, monkeypatch):
    """a.example and its likes are the test's server, whatever port is asked for."""
    monkeypatch.setattr(sp, "_own_address", lambda ip: False)
    seen = []

    def connect(self, host, port):
        seen.append((host, port))
        s = socket.create_connection(("127.0.0.1", server.port), timeout=5)
        self._keep(s)
        return s

    monkeypatch.setattr(sp.Proxy, "_connect", connect)
    return seen


def test_a_tunnel_to_the_plain_web_port_carries_only_requests_for_that_host(door, server, far):
    d = door(["a.example"])
    ask(d, b"CONNECT a.example:80 HTTP/1.1\r\n\r\n", b"GET /x HTTP/1.1\r\nHost: b.example\r\n\r\n")
    assert far == [("a.example", 80)]
    assert server.got == [b"GET /x HTTP/1.1\r\nHost: a.example\r\nConnection: close\r\n\r\n"]


def test_another_port_may_speak_first_but_its_encrypted_name_is_checked_too(door, server, far):
    d = door(["a.example:8443"])
    req = b"CONNECT a.example:8443 HTTP/1.1\r\n\r\n"
    ask(d, req, hello("b.example"))
    assert not any(server.got) and "b.example:8443" in d.refused
    good = hello("a.example")
    ask(d, req, good)
    ask(d, req, b"plain")
    assert [g for g in server.got if g] == [good, b"plain"]


@pytest.mark.parametrize(
    "head",
    [
        "Accept: x\nHost: b.example",
        "Accept: x\rHost: b.example",
        "Host : b.example",
        " folded: x",
        "Content-Length: 3\r\nTransfer-Encoding: chunked",
    ],
)
def test_a_request_that_could_hide_another_is_refused(door, server, head):
    d = door([f"localhost:{server.port}"])
    said = ask(d, f"GET http://localhost:{server.port}/ HTTP/1.1\r\n{head}\r\n\r\n".encode())
    assert said.startswith(b"HTTP/1.1 400") and not any(server.got)


def test_the_name_is_read_from_a_message_in_pieces_and_never_from_a_broken_one():
    h = hello("a.example")
    assert sp.asked_name(h) == "a.example"
    for n in (0, 1, 5, 40, len(h) - 1):
        with pytest.raises(sp._Short):
            sp.asked_name(h[:n])
    body = h[5:]  # the same message in two records
    two = b"".join(h[:3] + len(p).to_bytes(2, "big") + p for p in (body[:50], body[50:]))
    assert sp.asked_name(two) == "a.example"
    assert sp.asked_name(h.replace(b"a.example", b"a.exam\xffle")) is None


def test_close_ends_what_is_open_and_can_be_called_twice(door, server):
    d = door([f"127.0.0.1:{server.port}"])
    c = socket.create_connection(("127.0.0.1", d.port), timeout=5)
    c.sendall(b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % server.port)
    assert c.recv(100).startswith(b"HTTP/1.1 200")
    d.close()
    d.close()
    with contextlib.suppress(ConnectionError):
        assert c.recv(100) in (b"",)
    c.close()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", d.port), timeout=2)


@pytest.mark.skipif(os.name == "nt", reason="no Unix sockets for this on Windows")
def test_a_unix_socket_door_is_private_and_goes_away(door, server, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # a short path: a socket path has a small length limit
    from pathlib import Path

    d = door([f"127.0.0.1:{server.port}"], sock=Path("p.sock"))
    assert (d.sock.stat().st_mode & 0o777) == 0o600
    assert ask(d, b"CONNECT 127.0.0.1:%d HTTP/1.1\r\n\r\n" % server.port, b"x").endswith(b"hi")
    d.close()
    assert not d.sock.exists()


def test_programs_are_told_in_both_spellings():
    e = sp.environ(4711)
    assert e["HTTPS_PROXY"] == e["https_proxy"] == e["http_proxy"] == "http://127.0.0.1:4711"
    assert "127.0.0.1" in e["NO_PROXY"] and e["NO_PROXY"] == e["no_proxy"]
