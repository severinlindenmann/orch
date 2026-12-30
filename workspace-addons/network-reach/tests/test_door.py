"""What the watching socket reads out of a packet, and the room kept for allowed addresses."""

import ipaddress
import socket
import struct

import pytest

from orch_reach import door


def packet(to: str, port: int, kind: int, rest: bytes) -> bytes:
    ip = ipaddress.ip_address(to)
    body = struct.pack("!HH", 40000, port) + rest
    if ip.version == 4:
        return bytes([0x45]) + bytes(8) + bytes([kind]) + bytes(6) + ip.packed + body
    return bytes([0x60]) + bytes(5) + bytes([kind, 64]) + bytes(16) + ip.packed + body


SYN, ANSWER = bytes(9) + b"\x02" + bytes(6), bytes(9) + b"\x12" + bytes(6)


def test_the_start_of_a_connection_is_seen_and_its_answer_is_not():
    assert door.tried(packet("10.1.2.3", 25, 6, SYN)) == ("10.1.2.3", 25, b"")
    assert door.tried(packet("fd00::1", 25, 6, SYN)) == ("fd00::1", 25, b"")
    assert door.tried(packet("10.1.2.3", 25, 6, ANSWER)) is None
    assert door.tried(packet("10.1.2.3", 53, 17, b"\0\0\0\0data")) == ("10.1.2.3", 53, b"data")
    for junk in (b"", b"\x45" * 21, b"\x60" * 10, bytes(60)):
        assert door.tried(junk) is None


def test_the_name_of_a_lookup():
    q = bytes(12) + b"\x04mail\x06INTERN\0\0\1\0\1"
    assert door.asked_name(q) == "mail.intern"
    assert door.asked_name(bytes(12)) is None and door.asked_name(bytes(12) + b"\x3fab") is None


def test_a_name_that_leads_back_to_this_computer_goes_nowhere(monkeypatch):
    lan = _own_lan_address()
    found = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80))
        for ip in ("127.0.0.1", "169.254.1.1", lan)
        if ip
    ]
    monkeypatch.setattr(door.socket, "getaddrinfo", lambda *a, **k: found)
    (w,) = door.ways(["db.intern:80"])
    assert w.real == [] and w.inside == ("127.77.0.1", 80)
    (w,) = door.ways(["localhost:80"])  # the person listed this computer itself
    assert len(w.real) == len(found) and w.inside == ("127.0.0.1", 80)


def _own_lan_address() -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
        except OSError:
            return None
        return s.getsockname()[0]


def test_many_blocked_tries_never_push_an_allowed_one_out():
    d = door.Door.__new__(door.Door)
    d._lock, d.seen, d._ways = door.threading.Lock(), {}, [None] * 20
    for i in range(500):
        d._note(f"10.0.{i // 250}.{i % 250}:1", False)
    for i in range(20):
        d._note(f"db{i}.intern:1", True)
    got = d.reached()
    assert len(got) == door.MOST_SEEN and sum(r["allowed"] for r in got) == 20


@pytest.mark.parametrize("a, inside", [("10.1.2.3:80", ("10.1.2.3", 80)), ("[fd00::1]:80", ("fd00::1", 80))])
def test_a_number_stands_inside_as_itself(a, inside):
    assert door.ways([a])[0].inside == inside
