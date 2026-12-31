"""The network door of a sandboxed helper (ORCH-4381 macOS, ORCH-4382 Linux; plan ORCH-4110).

A limited helper has no network of its own. Its programs are told (HTTPS_PROXY and the like) to go through
this small proxy, which runs in the wrapper, outside the sandbox: it looks names up itself, so the helper
needs no name service, and it connects only where the run's limits allow. The limits are the ones the start
fixed (Box.limits); nothing a helper sends changes them, so there is nothing to sign in to.

    network off    the helper's AI service only
    network list   that and the person's addresses (sandbox.hosts)
    network open   any address, but not this computer's own (its local servers are not "the internet")

An address without a port means the web ports 80 and 443. The proxy never reads encrypted traffic, but with a
limited list the name the connection itself asks for (TLS, or the Host of plain HTTP) must be the allowed one,
and a public name that leads back to this computer is refused.
What it cannot do: stop data from leaving through an allowed address. The start line says so.

    rules = sandbox_proxy.rules(box.agent, box.limits, env, box.root, box.run)
    door = sandbox_proxy.start(rules)            # macOS: door.port on 127.0.0.1
    door = sandbox_proxy.start(rules, sock)      # Linux: a Unix socket at the path sock
    env = {**env, **sandbox_proxy.environ(door.port)}
    door.close()                                 # in the engine's end(box); twice is fine

It is made of threads of the wrapper, never a process of its own: it always ends with the wrapper."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from orch import sandbox_door
from orch.errors import Refused

# What each AI service needs while a helper works (not to sign in: a person does that outside).
SERVICES = {
    "anthropic": ("api.anthropic.com",),
    "openai": ("api.openai.com", "chatgpt.com"),
    "github": (
        "api.github.com",
        "api.githubcopilot.com",
        "api.individual.githubcopilot.com",
        "api.business.githubcopilot.com",
        "api.enterprise.githubcopilot.com",
    ),
}
WEB = (80, 443)
MAX_OPEN = 256  # connections at a time
MAX_HEAD = 64 * 1024
LOOK = 1.0  # seconds an answer about what a person allowed the ticket counts
WAIT = 30  # seconds for a request to arrive, and for an address to answer
_CHUNK = 64 * 1024
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_YES = b"HTTP/1.1 200 Connection established\r\n\r\n"
_BARE = re.compile(rb"\r(?!\n)|(?<!\r)\n|\0")


# ------------------------------------------------------------------ the rules


@dataclass(frozen=True)
class Rules:
    any: bool = False
    hosts: frozenset[tuple[str, int]] = frozenset()

    def allows(self, host: str, port: int) -> bool:
        return self.any or self.listed(host, port)

    def listed(self, host: str, port: int) -> bool:
        return (_name(host), port) in self.hosts

    def names_own(self, host: str, port: int) -> bool:
        """The list itself names this computer or a number: only then may it lead to this computer."""
        return self.listed(host, port) and (_own_name(_name(host)) or _is_ip(_name(host)))

    def local_ports(self) -> tuple[int, ...]:
        """Allowed ports of this computer itself (a model gateway or an address the person listed). A program
        goes there without the proxy, so the engine has to open them: see sandbox_linux."""
        return tuple(sorted(self.local_names()))

    def local_names(self) -> dict[int, str]:
        """Each of these ports with the name it is listed under, the only one the proxy lets through. The word
        localhost first: it leads to a server on 127.0.0.1 and to one on ::1."""
        own = sorted((h != "localhost", h, p) for h, p in self.hosts if _own_name(h))
        return {p: f"[{h}]" if ":" in h else h for _, h, p in reversed(own)}


def _name(host: str) -> str:
    return host.strip().strip("[]").rstrip(".").lower()


def _own_name(host: str) -> bool:
    if host == "localhost":
        return True
    with contextlib.suppress(ValueError):
        return ipaddress.ip_address(host).is_loopback
    return False


def _entry(entry: str) -> set[tuple[str, int]]:
    host, sep, port = entry.rpartition(":")
    if sep and port.isdigit():
        return {(_name(host), int(port))}
    return {(_name(entry), p) for p in WEB}


def _service(agent: str, env: Mapping[str, str], root: Path | None) -> set[tuple[str, int]]:
    """The AI service of this helper: a model gateway named in its environment, else its provider's own."""
    from orch import adapters

    try:
        a = adapters.load(agent, root)
    except (Refused, OSError, ValueError):  # a tool orch does not know: nothing is assumed for it
        return set()
    out = set()
    for g in (a.get("gateway") or {}).values():
        u = urlsplit(env.get(g.get("url_env") or "", ""))
        with contextlib.suppress(ValueError):
            if u.scheme in ("http", "https") and u.hostname:
                out.add((_name(u.hostname), u.port or (443 if u.scheme == "https" else 80)))
    return out or {(h, 443) for h in SERVICES.get(a.get("provider"), ())}


def _mcp_doors(run: str | None) -> set[tuple[str, int]]:
    """orch's own MCP door of this run (mcpdoor): it stands in this very process, on 127.0.0.1."""
    m = sys.modules.get("orch.mcpdoor")  # never opened: nothing to load
    doors = [d for d in getattr(m, "_open", ()) if run and d.run == run]
    return {("127.0.0.1", p) for d in doors if (p := urlsplit(d.address).port)}


def rules(
    agent: str,
    limits: Mapping,
    env: Mapping[str, str],
    root: Path | None = None,
    run: str | None = None,
) -> Rules:
    """What a helper with these limits may reach, orch's own MCP door of its run included. A network choice
    nobody knows counts as off."""
    hosts = _service(agent, env, root) | _mcp_doors(run)
    if limits.get("network") in ("list", "open"):
        for h in limits.get("hosts") or ():
            hosts |= _entry(h)
    return Rules(any=limits.get("network") == "open", hosts=frozenset(hosts))


def environ(port: int) -> dict[str, str]:
    """What tells a program to use the proxy, in the spellings programs look for."""
    url, own = f"http://127.0.0.1:{port}", "localhost,127.0.0.1,::1"
    out = {"NODE_USE_ENV_PROXY": "1", sandbox_door.ENV: f"127.0.0.1:{port}"}
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        out[k] = out[k.lower()] = url
    out["NO_PROXY"] = out["no_proxy"] = own  # a server the helper starts for itself
    return out


# ------------------------------------------------------------------ the name a TLS connection asks for


class _Short(Exception):
    """The first message is not complete yet."""


def _take(b: bytes, at: int, n: int) -> tuple[bytes, int]:
    if at + n > len(b):
        raise _Short
    return b[at : at + n], at + n


def _vec(b: bytes, at: int, size: int) -> tuple[bytes, int]:
    n, at = _take(b, at, size)
    return _take(b, at, int.from_bytes(n, "big"))


def _hello(data: bytes) -> bytes:
    """The ClientHello out of the TLS records it came in. ValueError: this is not one."""
    msg, at = b"", 0
    while len(msg) < 4 or len(msg) < 4 + int.from_bytes(msg[1:4], "big"):
        kind, at = _take(data, at, 1)
        if kind != b"\x16":
            raise ValueError
        _, at = _take(data, at, 2)
        part, at = _vec(data, at, 2)
        if not part:
            raise ValueError
        msg += part
        if msg[0] != 1:
            raise ValueError
    return msg[4 : 4 + int.from_bytes(msg[1:4], "big")]


def asked_name(data: bytes) -> str | None:
    """The one name a ClientHello asks for; None when it names none, hides it or is no ClientHello.
    Raises _Short while more bytes are needed."""
    try:
        body = _hello(data)
    except ValueError:
        return None
    try:
        _, at = _take(body, 0, 34)
        for size in (1, 2, 1):  # session, ciphers, compressions
            _, at = _vec(body, at, size)
        exts, _ = _vec(body, at, 2)
        name, at, seen = None, 0, set()
        while at < len(exts):
            kind, at = _take(exts, at, 2)
            val, at = _vec(exts, at, 2)
            if kind in seen or kind == b"\xfe\x0d":  # twice, or an encrypted name
                return None
            seen.add(kind)
            if kind == b"\x00\x00":
                names, end = _vec(val, 0, 2)
                typ, i = _take(names, 0, 1)
                raw, i = _vec(names, i, 2)
                if typ != b"\x00" or i != len(names) or end != len(val):
                    return None
                name = _name(raw.decode("ascii"))
        return name
    except (_Short, UnicodeDecodeError):  # complete, but broken inside
        return None


# ------------------------------------------------------------------ the proxy


class _No(Exception):
    def __init__(self, code: int, said: str):
        super().__init__(said)
        self.code = code


def _own_address(ip: str) -> bool:
    a = ipaddress.ip_address(ip.partition("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    return a.is_loopback or a.is_unspecified or a.is_link_local or a.is_multicast


def _split(target: str, port: int | None) -> tuple[str, int]:
    try:
        u = urlsplit("//" + target)
        host, port = u.hostname, u.port or port
    except ValueError:
        host = None
    if not host or not port or u.username is not None or u.path or u.query or u.fragment:
        raise _No(400, "That is not an address.")
    return _name(host), port


class Proxy:
    def __init__(self, r: Rules, sock: Path | None = None, box=None):
        self.rules, self.sock, self.port, self.box = r, sock, 0, box
        self._lent: tuple[float, frozenset] = (0.0, frozenset())  # when looked up, what a person allowed
        self._mine = threading.local()  # .lent: this connection's address, open only while it is allowed
        self.refused: dict[str, int] = {}  # "host:port" -> how often, for whoever wants to say it
        self._live: set[socket.socket] = set()
        self._lock, self._closed = threading.Lock(), False
        if sock is None:
            self._srv = socket.create_server(("127.0.0.1", 0), backlog=64)
            self.port = self._srv.getsockname()[1]
        else:
            self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                self._srv.bind(str(sock))
                os.chmod(sock, 0o600)
                self._srv.listen(64)
            except OSError:
                self._srv.close()
                raise
        threading.Thread(target=self._accept, name="orch-sandbox-proxy", daemon=True).start()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            live, self._live = list(self._live), set()
        for s in (self._srv, *live):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                s.close()
        if self.sock is not None:
            with contextlib.suppress(OSError):
                self.sock.unlink(missing_ok=True)

    def _keep(self, s: socket.socket) -> bool:
        with self._lock:
            if self._closed or len(self._live) >= 2 * MAX_OPEN:
                return False
            self._live.add(s)
            return True

    def _drop(self, s: socket.socket) -> None:
        with self._lock:
            self._live.discard(s)
        for end in (lambda: s.shutdown(socket.SHUT_RDWR), s.close):  # shut down first: its reader wakes up
            with contextlib.suppress(OSError):
                end()

    def _accept(self) -> None:
        while not self._closed:
            try:
                c, _ = self._srv.accept()
            except OSError:
                if self._closed:
                    return
                time.sleep(0.2)  # out of file handles for a moment: the door stays
                continue
            if not self._keep(c):
                c.close()
                continue
            try:
                threading.Thread(target=self._serve, args=(c,), daemon=True).start()
            except RuntimeError:  # no more threads
                self._drop(c)

    # -------------------------------------------------------------- one connection

    def _serve(self, c: socket.socket) -> None:
        up = None
        try:
            c.settimeout(WAIT)
            try:
                head, rest = self._head(c)
                way = self._open(c, head, rest)
            except _No as e:
                said = f"{e}\n".encode()
                c.sendall(
                    f"HTTP/1.1 {e.code} Refused\r\nContent-Type: text/plain; charset=utf-8\r\n"
                    f"Content-Length: {len(said)}\r\nConnection: close\r\n\r\n".encode()
                    + said
                )
                return
            if way is None:
                return
            up, first, name = way
            for s in (c, up):
                s.settimeout(None)
            lent = getattr(self._mine, "lent", None)
            still = (lambda: self._allowed(*lent)) if lent else None
            back = threading.Thread(target=self._pump, args=(up, c, still), daemon=True)
            back.start()
            if name:
                first = first or c.recv(_CHUNK)
                if first[:1] == b"\x16":  # TLS on another port: the same check of the name
                    c.settimeout(WAIT)
                    first = self._named(c, first, *name)
                    c.settimeout(None)
            if first is None:
                return
            if first:
                up.sendall(first)
            self._pump(c, up, still)
            back.join()
        except (OSError, RuntimeError):
            pass
        finally:
            for s in (c, up):
                if s is not None:
                    self._drop(s)

    @staticmethod
    def _pump(a: socket.socket, b: socket.socket, still=None) -> None:
        try:
            while data := a.recv(_CHUNK):
                if still is not None and not still():
                    raise OSError("taken back")
                b.sendall(data)
        except OSError:
            for s in (a, b):  # broken: both ways end
                with contextlib.suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)
        else:
            with contextlib.suppress(OSError):
                b.shutdown(socket.SHUT_WR)

    @staticmethod
    def _head(c: socket.socket, data: bytes = b"") -> tuple[bytes, bytes]:
        until = time.monotonic() + WAIT
        while b"\r\n\r\n" not in data:
            if len(data) > MAX_HEAD or time.monotonic() > until:
                raise _No(431, "The request is too long.")
            more = c.recv(_CHUNK)
            if not more:
                raise OSError("gone")
            data += more
        head, _, rest = data.partition(b"\r\n\r\n")
        return head, rest

    def _open(
        self, c: socket.socket, head: bytes, rest: bytes
    ) -> tuple[socket.socket, bytes, tuple[str, int] | None] | None:
        """The far end, what to send there first, and the name to look for when that end may speak first."""
        lines = head.decode("latin-1").split("\r\n")
        words = lines[0].split(" ")
        if len(words) != 3 or not words[2].startswith("HTTP/1."):
            raise _No(400, "That is not a request for a proxy.")
        method, target, _ = words
        if method == "CONNECT":
            host, port = _split(target, None)
            self._check(host, port)
            if self.rules.any or _is_ip(host) or port not in WEB:
                up = self._connect(host, port)
                c.sendall(_YES)
                return up, rest, None if self.rules.any or _is_ip(host) else (host, port)
            c.sendall(_YES)  # the answer first: the name comes in the connection's own first message
            if port == 443:
                first = self._named(c, rest, host, port)
                if first is None:
                    return None
            else:
                first = self._plain(*self._head(c, rest), host, port)
            return self._connect(host, port), first, None
        scheme, sep, tail = target.partition("://")
        if not sep or scheme.lower() != "http":
            raise _No(400, "That is not a request for a proxy.")
        cut = min((i for i in (tail.find(x) for x in "/?#") if i >= 0), default=len(tail))
        host, port = _split(tail[:cut], 80)
        if host == sandbox_door.HOST and self.box is not None:
            self._door(c, method, tail[cut:], head, rest)
            return None
        self._check(host, port)
        first = self._plain(head, rest, host, port, tail[cut:].partition("#")[0])
        return self._connect(host, port), first, None

    def _door(self, c: socket.socket, method: str, path: str, head: bytes, rest: bytes) -> None:
        """A question to orch itself, not to the network (sandbox_door)."""
        found = re.search(rb"(?im)^content-length:[ ]*([0-9]{1,6})\r?$", head)
        size = int(found[1]) if found else 0
        if method != "POST" or size > sandbox_door.MAX:
            raise _No(400, "That is not a question orch answers.")
        while len(rest) < size:
            if not (more := c.recv(_CHUNK)):
                return
            rest += more
        try:
            asked = json.loads(rest[:size])
        except ValueError:
            raise _No(400, "That is not a question orch answers.") from None
        if path.strip("/") == "ticket":  # the connection stays: it holds the ticket's lock
            c.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n")
            sandbox_door.hold(self.box, c, asked)
            return
        said = json.dumps(sandbox_door.answer(self.box, path.strip("/"), asked)).encode()
        c.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
            + f"Content-Length: {len(said)}\r\n\r\n".encode()
            + said
        )

    @staticmethod
    def _plain(head: bytes, rest: bytes, host: str, port: int, path: str | None = None) -> bytes:
        """One plain HTTP request, for exactly this host. path: the one of a request made to the proxy."""
        lines = head.decode("latin-1").split("\r\n")
        words = lines[0].split(" ")
        names = [h.partition(":")[0].lower() for h in lines[1:]]
        bad = _BARE.search(head) or len(words) != 3 or not words[2].startswith("HTTP/1.")
        if bad or not all(_TOKEN.match(n) for n in (words[0], *names)):
            raise _No(400, "That is not a plain web request.")
        if "transfer-encoding" in names and "content-length" in names:
            raise _No(400, "That request gives its length twice.")
        path = words[1] if path is None else path
        if not path.startswith("/"):
            path = "*" if path == "*" else "/" + path
        drop = ("host", "connection", "keep-alive", "proxy-connection", "proxy-authorization")
        keep = [h for h, n in zip(lines[1:], names, strict=True) if n not in drop]
        named = f"[{host}]" if ":" in host else host
        if port != 80:
            named += f":{port}"
        out = [f"{words[0]} {path} HTTP/1.1", f"Host: {named}", "Connection: close", *keep]
        return "\r\n".join(out).encode("latin-1") + b"\r\n\r\n" + rest

    def _check(self, host: str, port: int) -> None:
        if self.rules.allows(host, port):
            return
        if not self._allowed(host, port):
            self._refuse(host, port)
        self._mine.lent = (host, port)

    def _allowed(self, host: str, port: int) -> bool:
        """Did a person allow this ticket the address (ORCH-4383)? Asked again every LOOK seconds: a yes
        opens and Take back closes while the helper works. Never this computer itself (names_own)."""
        if self.box is None:
            return False
        at, got = self._lent
        if time.monotonic() - at > LOOK or not at:
            from orch import sandbox_allow

            try:
                got = sandbox_allow.addresses(self.box.root, self.box.tid)
            except Exception:  # noqa: BLE001  cannot tell: nothing more than the rules
                got = frozenset()
            self._lent = (time.monotonic(), got)
        return (_name(host), port) in got

    def _refuse(self, host: str, port: int) -> None:
        with self._lock:
            k = f"{host}:{port}"
            if k in self.refused or len(self.refused) < 100:
                self.refused[k] = self.refused.get(k, 0) + 1
        raise _No(
            403,
            f"orch's sandbox does not let this helper reach {host}:{port}. Do not try another way: ask the "
            f'person on your ticket to allow this address: orch ask <ticket> "<why>" --address {host}'
            + ("" if port in WEB else f":{port}"),
        )

    def _named(self, c: socket.socket, data: bytes, host: str, port: int) -> bytes | None:
        """The first message of a connection that asks for exactly this name; None: it does not, and ends."""
        until = time.monotonic() + WAIT
        while True:
            try:
                name = asked_name(data)
                break
            except _Short:
                if len(data) > MAX_HEAD or time.monotonic() > until:
                    return None
                more = c.recv(_CHUNK)
                if not more:
                    return None
                data += more
        if name == host:
            return data
        with contextlib.suppress(_No):
            self._refuse(name or f"{host} (another name inside)", port)
        with contextlib.suppress(OSError):
            c.sendall(b"\x15\x03\x01\x00\x02\x02\x70")  # TLS alert: unrecognized name
        return None

    def _connect(self, host: str, port: int) -> socket.socket:
        try:
            found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise _No(502, f"{host} was not found.") from None
        meant = self.rules.names_own(host, port)
        own = False
        for family, typ, proto, _, addr in found:
            if not meant and _own_address(addr[0]):
                own = True
                continue
            s = socket.socket(family, typ, proto)
            s.settimeout(WAIT)
            try:
                s.connect(addr)
                if not meant and s.getsockname()[0] == s.getpeername()[0]:  # by its network address
                    own = True
                    s.close()
                    continue
            except OSError:
                s.close()
                continue
            if not self._keep(s):
                s.close()
                break
            with contextlib.suppress(OSError):
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return s
        if own:
            self._refuse(host, port)
        raise _No(502, f"{host}:{port} does not answer.")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def start(r: Rules, sock: Path | None = None, box=None) -> Proxy:
    """The proxy, ready to be used: on 127.0.0.1 (`.port`), or on a new Unix socket at `sock`. `box`: whose
    questions to orch it takes (sandbox_door)."""
    try:
        return Proxy(r, sock, box)
    except OSError as e:
        raise OSError(
            f"orch could not open the sandbox's network door ({e.strerror or e}). Start the ticket again."
        ) from None
