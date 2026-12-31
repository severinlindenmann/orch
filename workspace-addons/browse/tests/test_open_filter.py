"""The real browser's network filter (ORCH-4534): everything opens except cloud metadata and orch's own ports."""

import http.server
import socket
import threading

import pytest

from orch_browse import netcheck
from orch_browse.proxy import OpenFilter


def _dns(*answers):
    return lambda host, port, **_k: [(0, 0, 0, "", (a, port)) for a in answers]


@pytest.mark.parametrize(
    "answers",
    [
        ("169.254.169.254",),
        ("8.8.8.8", "169.254.169.254"),  # one bad answer refuses the name
        ("::ffff:169.254.169.254",),
        ("64:ff9b::a9fe:a9fe",),
        ("fd00:ec2::254",),
        ("100.100.100.200",),
        ("169.254.170.2",),
    ],
)
def test_cloud_metadata_never_opens_whatever_name_leads_there(answers):
    got, why = netcheck.resolve_open("harmless.test", 80, False, getaddrinfo=_dns(*answers))
    assert got == [] and "metadata" in why


def test_metadata_inside_the_networks_own_nat64_prefix(monkeypatch):
    f = OpenFilter(set)
    monkeypatch.setattr(netcheck.resolve_open, "__defaults__", ((), _dns("2001:db8:64::a9fe:a9fe")))
    assert f.decide("x.test", 80)[0] is not None
    f.nat64 = [netcheck.ipaddress.ip_network("2001:db8:64::/96")]
    assert f.decide("x.test", 80)[0] is None


def _fails(errno):
    def look(*_a, **_k):
        raise socket.gaierror(errno, "x")

    return look


def test_a_failed_lookup_is_not_the_same_as_no_prefix():
    assert netcheck.read_nat64(_dns("2001:db8:64::c000:aa")) == [
        netcheck.ipaddress.ip_network("2001:db8:64::/96")
    ]
    assert netcheck.read_nat64(_fails(socket.EAI_NONAME)) == []
    assert netcheck.read_nat64(_fails(socket.EAI_AGAIN)) is None
    assert netcheck.nat64_prefixes(_fails(socket.EAI_AGAIN)) == []


@pytest.mark.parametrize("host", ["169.254.169.254", "2852039166", "0xa9fea9fe", "0251.0376.0251.0376"])
def test_metadata_by_address_in_any_spelling(host):
    assert netcheck.resolve_open(host, 80, False)[0] == []


@pytest.mark.parametrize("a", ["127.0.0.1", "::1", "192.168.1.1", "10.0.0.5", "169.254.10.10", "8.8.8.8"])
def test_this_computer_and_the_local_network_open(a):
    assert netcheck.resolve_open("x.test", 3000, False, getaddrinfo=_dns(a))[0] == [a]


@pytest.mark.parametrize("a", ["127.0.0.1", "127.9.9.9", "::1", "0.0.0.0", "::ffff:127.0.0.1"])
def test_orchs_own_ports_on_this_computer_stay_shut(a):
    assert netcheck.resolve_open("x.test", 9999, True, getaddrinfo=_dns(a))[0] == []
    assert netcheck.resolve_open("x.test", 9999, True, getaddrinfo=_dns("8.8.8.8"))[0] == ["8.8.8.8"]


class _Site(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    got: list = []  # noqa: RUF012

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.got.append((self.path, len(body)))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_a):
        pass


@pytest.fixture
def world(tmp_path):
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    _Site.got.clear()
    own: set[int] = set()
    f = OpenFilter(lambda: own, tmp_path / "log.jsonl")
    f.start()
    yield f, site.server_address[1], own, tmp_path / "log.jsonl"
    f.stop()
    site.shutdown()
    site.server_close()


def _ask(f, raw: bytes, *more: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", f.port), timeout=10) as s:
        s.sendall(raw)
        for m in more:
            s.sendall(m)
        out = b""
        while chunk := s.recv(65536):
            out += chunk
        return out


def test_a_form_goes_through_whole_and_a_second_request_does_not_ride_along(world):
    f, port, _, _ = world
    size = 300_000
    head = f"POST http://localhost:{port}/send HTTP/1.1\r\nHost: localhost\r\nContent-Length: {size}\r\n\r\n".encode()
    second = b"POST http://169.254.169.254/next HTTP/1.1\r\nContent-Length: 0\r\n\r\n"
    out = _ask(f, head + b"x" * 1000, b"x" * (size - 1000), second)
    assert out.endswith(b"ok") and _Site.got == [("/send", size)]


def test_a_tunnel_and_what_is_blocked_is_written_down(world):
    f, port, own, log = world
    body = b"POST /t HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: 1\r\n\r\nx"
    out = _ask(f, f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n\r\n".encode() + body)
    assert out.startswith(b"HTTP/1.1 200") and out.endswith(b"ok")
    own.add(port)
    assert b"403" in _ask(f, f"CONNECT localhost:{port} HTTP/1.1\r\n\r\n".encode()).split(b"\r\n")[0]
    assert b"403" in _ask(f, f"CONNECT 127.0.0.1:{f.port} HTTP/1.1\r\n\r\n".encode()).split(b"\r\n")[0]
    assert b"403" in _ask(f, b"GET http://169.254.169.254/latest HTTP/1.1\r\n\r\n").split(b"\r\n")[0]
    text = log.read_text()
    assert text.count("blocked") == 3 and "allowed" not in text and "/latest" not in text
