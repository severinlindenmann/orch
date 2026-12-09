"""A page server takes a burst of connections while busy (orch.httpaccept.BurstAccept, ORCH-3616).

Behind a proxy that speaks HTTP/2 to the browser (Caddy on ws-orch.internal), one page load opens ~100
connections to the dashboard at the same moment. The kernel keeps at most 128 waiting (macOS caps every listen
queue at kern.ipc.somaxconn = 128) and resets the rest. socketserver's own loop takes one connection per turn
and then waits for the GIL to start its thread, so with any busy thread in the process the queue overflowed
and the proxy answered 502 for whole groups of script files (55 of ~10,000 in the r7 validation).
"""

import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from orch.httpaccept import BurstAccept

# One process opens every connection at once (non-blocking connects, then the requests) and prints
# "<answered> <failed> <first error>". A separate process: the busy thread below cannot slow the burst down.
BURST = textwrap.dedent(
    """
    import socket, sys, time
    port, n = int(sys.argv[1]), int(sys.argv[2])
    socks = []
    for _ in range(n):
        s = socket.socket()
        s.setblocking(False)
        s.connect_ex(("127.0.0.1", port))
        socks.append(s)
    ok, bad, first = 0, 0, ""
    sent = []
    for s in socks:  # every request goes out first: a connection left idle would hit the handler's read limit
        try:
            s.settimeout(30)
            s.sendall(b"GET / HTTP/1.0\\r\\nHost: x\\r\\n\\r\\n")
            sent.append((s, None))
        except OSError as e:
            sent.append((s, e))
    for s, err in sent:
        try:
            if err is not None:
                raise err
            got = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                got += chunk
            if got.startswith(b"HTTP/1.0 200") and got.endswith(b"ok"):
                ok += 1
            else:
                bad += 1
                first = first or repr(got[:40])
        except OSError as e:
            bad += 1
            first = first or repr(e)
        finally:
            s.close()
    print(ok, bad, first)
    """
)


class _Ok(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class _Server(BurstAccept, ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128


@pytest.fixture
def busy():
    """A thread that keeps the GIL busy, like the dashboard building a state or the Tickets pages."""
    stop = threading.Event()

    def spin():
        while not stop.is_set():
            sum(range(20000))

    t = threading.Thread(target=spin, daemon=True)
    t.start()
    yield
    stop.set()
    t.join(5)


def burst(port: int, n: int) -> tuple[int, int, str]:
    out = subprocess.run(
        [sys.executable, "-I", "-c", BURST, str(port), str(n)],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    ok, bad, first = (out.stdout.strip().split(" ", 2) + [""])[:3]
    return int(ok), int(bad), first


def serve(srv):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


@pytest.mark.slow
def test_150_connections_at_once_while_busy_are_all_answered(busy):
    srv = _Server(("127.0.0.1", 0), _Ok)
    port = serve(srv)
    try:
        for _ in range(3):
            assert burst(port, 150) == (150, 0, "")
    finally:
        srv.shutdown()
        srv.server_close()


def test_shutdown_stops_the_loop_and_a_new_loop_serves_again():
    srv = _Server(("127.0.0.1", 0), _Ok)
    try:
        port = serve(srv)
        assert burst(port, 5) == (5, 0, "")
        srv.shutdown()  # returns only once the loop has ended
        serve(srv)  # like socketserver: the same server can serve again
        assert burst(port, 5) == (5, 0, "")
        srv.shutdown()
    finally:
        srv.server_close()


def test_a_refused_connection_is_closed_and_the_next_is_answered():
    seen = []

    class Picky(_Server):
        def verify_request(self, request, client_address):
            seen.append(client_address)
            return len(seen) > 1  # the first is refused

    srv = Picky(("127.0.0.1", 0), _Ok)
    port = serve(srv)
    try:
        ok, bad, _ = burst(port, 1)
        assert (ok, bad) == (0, 1)
        assert burst(port, 1) == (1, 0, "")
        assert seen[0][0] == "127.0.0.1"  # the real peer address reaches the handler
    finally:
        srv.shutdown()
        srv.server_close()
