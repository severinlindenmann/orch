"""A page server takes a burst of connections while its loop is busy (orch.httpaccept.BurstAccept, ORCH-3616).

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

from orch.httpaccept import BurstAccept

# A separate process opens n connections one after another, says "connected <how many>", waits for a line on
# stdin, then sends every request (all first: an idle connection would hit the handler's read limit), reads
# every answer and prints "<answered> <failed> <first error>".
CLIENT = textwrap.dedent(
    """
    import socket, sys
    port, n = int(sys.argv[1]), int(sys.argv[2])
    socks, refused = [], 0
    for _ in range(n):
        s = socket.socket()
        s.settimeout(5)
        try:
            s.connect(("127.0.0.1", port))
            socks.append((s, None))
        except OSError as e:
            refused += 1
            socks.append((s, e))
    print("connected", n - refused, flush=True)
    sys.stdin.readline()
    sent = []
    for s, err in socks:
        if err is None:
            try:
                s.settimeout(30)
                s.sendall(b"GET / HTTP/1.0\\r\\nHost: x\\r\\n\\r\\n")
            except OSError as e:
                err = e
        sent.append((s, err))
    ok, bad, first = 0, 0, ""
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


class _Held(_Server):
    """Its serving loop starts no connection until `go` is set (a serving loop slowed down by a busy process,
    taken to the extreme)."""

    def __init__(self, *a, **kw):
        self.go = threading.Event()
        super().__init__(*a, **kw)

    def process_request(self, request, client_address):
        self.go.wait(60)
        super().process_request(request, client_address)


def burst(port: int, n: int, while_connected=None) -> tuple[int, int, str]:
    """Runs CLIENT; `while_connected` is called once every connection is open, before any request goes out."""
    p = subprocess.Popen(
        [sys.executable, "-I", "-c", CLIENT, str(port), str(n)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        line = p.stdout.readline()
        assert line.startswith("connected"), line + p.stderr.read()
        if while_connected is not None:
            while_connected()
        out, err = p.communicate("go\n", timeout=120)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    assert p.returncode == 0, err
    ok, bad, first = (out.strip().split(" ", 2) + [""])[:3]
    return int(ok), int(bad), first


def serve(srv):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


def test_150_connections_are_taken_while_the_serving_loop_is_held():
    """socketserver takes a connection only between two starts, so a held (busy) loop took none and macOS
    reset every one past 128. The accept thread takes them while the loop is held; all are answered after."""
    srv = _Held(("127.0.0.1", 0), _Ok)
    port = serve(srv)
    try:
        assert burst(port, 150, while_connected=srv.go.set) == (150, 0, "")
    finally:
        srv.go.set()
        srv.shutdown()
        srv.server_close()


def test_serving_shortens_the_switch_interval():
    """A busy thread hands the GIL to the accept thread within SWITCH_INTERVAL, not the default 5 ms."""
    from orch import httpaccept

    srv = _Server(("127.0.0.1", 0), _Ok)
    old = sys.getswitchinterval()
    try:
        sys.setswitchinterval(0.005)
        serve(srv)
        assert burst(srv.server_address[1], 1) == (1, 0, "")
        assert sys.getswitchinterval() <= httpaccept.SWITCH_INTERVAL
    finally:
        srv.shutdown()
        srv.server_close()
        sys.setswitchinterval(old)


def test_shutdown_of_a_server_that_never_served_returns_at_once():
    """As socketserver: shutdown() before serve_forever() must not wait for a loop that never ran."""
    srv = _Server(("127.0.0.1", 0), _Ok)
    try:
        t = threading.Thread(target=srv.shutdown, daemon=True)
        t.start()
        t.join(2)
        assert not t.is_alive()
    finally:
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
