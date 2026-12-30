"""The way out of one reach sandbox: plain connections to the addresses its request names, and to no other.

The sandbox has no network but its own. For each named address a socket stands open in it (box_inside `net`); this
passes what arrives there on to the real address, from outside the sandbox. Names were looked up once, before the
command started, so a lookup cannot carry data out. One more socket sees every other try, for the log."""

from __future__ import annotations

import contextlib
import ipaddress
import selectors
import socket
import struct
import threading
from dataclasses import dataclass, field

from . import wire

MOST_OPEN = 64  # connections at a time
MOST_SEEN = 50  # contracts/reach.md §6 `reached`
CONNECT_S = 15
LOOKUP_S = 10
_CHUNK = 64 * 1024


@dataclass
class Way:
    """One named address: where it stands inside, and where it really is."""

    address: str
    inside: tuple[str, int]
    name: str | None  # for the sandbox's own list of names
    real: list[tuple] = field(default_factory=list)


def _own(ip: str) -> bool:
    """Does this number lead to this computer itself, by any of its addresses, or to no single computer?"""
    a = ipaddress.ip_address(ip.partition("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    if a.is_loopback or a.is_unspecified or a.is_link_local or a.is_multicast:
        return True
    try:  # only an address of this computer can be taken here
        with socket.socket(socket.AF_INET6 if a.version == 6 else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((str(a), 0))
        return True
    except OSError:
        return False


def _look_up(host: str, port: int) -> list[tuple]:
    out: list = []

    def ask() -> None:
        with contextlib.suppress(OSError, UnicodeError):
            out.extend(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))

    t = threading.Thread(target=ask, daemon=True)
    t.start()
    t.join(LOOKUP_S)
    return list(out)


def ways(addresses: list[str]) -> list[Way]:
    """A name leads to where the computer's own lookup says now. One that leads back to this computer goes nowhere,
    unless the person listed this computer itself (localhost, or its number)."""
    out, names = [], {}
    for a in addresses:
        host, port = wire.split_address(a)
        plain = host.strip("[]")
        if wire.is_number(host):
            out.append(Way(a, (plain, port), None, _look_up(plain, port)))
            continue
        if host == "localhost":
            inside = "127.0.0.1"
        else:
            inside = names.setdefault(host, f"127.77.0.{len(names) + 1}")
        real = [r for r in _look_up(host, port) if host == "localhost" or not _own(r[4][0])]
        out.append(Way(a, (inside, port), host, real))
    return out


def hosts_file(ws: list[Way]) -> str:
    own = {w.name: w.inside[0] for w in ws if w.name and w.name != "localhost"}
    return "127.0.0.1 localhost\n::1 localhost\n" + "".join(f"{ip} {n}\n" for n, ip in own.items())


# ------------------------------------------------------------------ what the watching socket sees


def tried(packet: bytes) -> tuple[str, int, bytes] | None:
    """(address, port, the payload of a datagram) of a packet that starts a connection or is a datagram."""
    if len(packet) < 20:
        return None
    if packet[0] >> 4 == 4:
        at, kind, to = (packet[0] & 15) * 4, packet[9], packet[16:20]
    elif packet[0] >> 4 == 6 and len(packet) >= 40:
        at, kind, to = 40, packet[6], packet[24:40]
    else:
        return None
    ip = str(ipaddress.ip_address(to))
    if kind == 6 and len(packet) >= at + 14 and packet[at + 13] & 0x12 == 0x02:  # SYN, not its answer
        return ip, struct.unpack_from("!H", packet, at + 2)[0], b""
    if kind == 17 and len(packet) >= at + 8:
        return ip, struct.unpack_from("!H", packet, at + 2)[0], packet[at + 8 :]
    return None


def asked_name(query: bytes) -> str | None:
    """The name a lookup asks for."""
    at, labels = 12, []
    while at < len(query) and (n := query[at]):
        if n > 63 or at + 1 + n > len(query):
            return None
        labels.append(query[at + 1 : at + 1 + n].decode("ascii", "replace"))
        at += 1 + n
    return ".".join(labels).lower()[:253] or None


class Door:
    def __init__(self, ws: list[Way], socks: list[socket.socket]):
        """socks: one per way, in order, then the watching one."""
        *self._doors, self._watch = socks
        self._ways = ws
        self._by_inside = {w.inside: w.address for w in ws}
        self._names = {w.inside[0]: w.name for w in ws if w.name}
        self.seen: dict[str, bool] = {}  # address -> allowed
        self.names: list[str] = []  # names asked for that the sandbox does not know
        self._live: set[socket.socket] = set()
        self._lock, self._closed = threading.Lock(), False
        self._sel = selectors.DefaultSelector()
        for s, w in zip(self._doors, ws, strict=True):
            s.setblocking(False)
            self._sel.register(s, selectors.EVENT_READ, w)
        self._watch.setblocking(False)
        self._sel.register(self._watch, selectors.EVENT_READ, None)
        self._thread = threading.Thread(target=self._loop, name="orch-reach-door", daemon=True)
        self._thread.start()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            live, self._live = list(self._live), set()
        self._thread.join(5)
        self._look()  # tries that came last
        for s in (*self._doors, self._watch, *live):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
            s.close()
        self._sel.close()

    def reached(self) -> list[dict]:
        with self._lock:
            return [{"address": a, "allowed": ok} for a, ok in self.seen.items()]

    def _note(self, address: str, allowed: bool) -> None:
        with self._lock:
            # an address the request names always finds room, however many others were tried
            if allowed or len(self.seen) < MOST_SEEN - len(self._ways):
                self.seen[address] = allowed

    def _loop(self) -> None:
        while not self._closed:
            for key, _ in self._sel.select(0.2):
                if key.data is None:
                    self._look()
                    continue
                with contextlib.suppress(OSError):
                    c, _ = key.fileobj.accept()
                    self._begin(c, key.data)

    def _look(self) -> None:
        with contextlib.suppress(OSError):
            for _ in range(2000):
                hit = tried(self._watch.recv(2048))
                if hit is None:
                    continue
                ip, port, data = hit
                if port == 53 and data:
                    name = asked_name(data)
                    if name and name not in self.names and len(self.names) < MOST_SEEN:
                        self.names.append(name)
                if (ip, port) in self._by_inside:
                    continue
                host = self._names.get(ip)
                if host is None and ipaddress.ip_address(ip).is_loopback:
                    continue  # a server of the command's own
                a = f"{host or (f'[{ip}]' if ':' in ip else ip)}:{port}"
                if port and a not in self.seen:
                    self._note(a, False)

    def _begin(self, c: socket.socket, w: Way) -> None:
        self._note(w.address, True)
        with self._lock:
            full = self._closed or len(self._live) >= 2 * MOST_OPEN
            if not full:
                self._live.add(c)
        if full:
            c.close()
            return
        c.setblocking(True)
        threading.Thread(target=self._pass_on, args=(c, w), daemon=True).start()

    def _pass_on(self, c: socket.socket, w: Way) -> None:
        up = None
        try:
            for family, typ, proto, _, addr in w.real:
                up = socket.socket(family, typ, proto)
                with self._lock:
                    if self._closed:
                        return
                    self._live.add(up)
                try:
                    up.settimeout(CONNECT_S)
                    up.connect(addr)
                    up.settimeout(None)
                    break
                except OSError:
                    self._drop(up)
                    up = None
            if up is None:
                return
            back = threading.Thread(target=_pump, args=(up, c), daemon=True)
            back.start()
            _pump(c, up)
            back.join()
        finally:
            self._drop(c)
            if up is not None:
                self._drop(up)

    def _drop(self, s: socket.socket) -> None:
        with self._lock:
            self._live.discard(s)
        with contextlib.suppress(OSError):
            s.shutdown(socket.SHUT_RDWR)
        s.close()


def _pump(a: socket.socket, b: socket.socket) -> None:
    try:
        while data := a.recv(_CHUNK):
            b.sendall(data)
        b.shutdown(socket.SHUT_WR)
    except OSError:
        for s in (a, b):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
