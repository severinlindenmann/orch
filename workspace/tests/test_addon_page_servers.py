"""Every page server of an add-on lets a whole page of requests wait (ORCH-6541).

A page asks for about a dozen files at once. Before Python 3.15 http.server lets only 5 connections wait; on a
busy computer the system reset the rest and the page opened without its script or styles. The repair is one
class, orch.httpaccept.PageServer. This check keeps an add-on from starting Python's bare server again."""

import ast
import socket
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from orch.httpaccept import PageServer

REPO = Path(__file__).resolve().parents[2]
BARE = {"HTTPServer", "ThreadingHTTPServer", "TCPServer", "ThreadingTCPServer"}
ENOUGH = 64  # Files, the smallest of them
# class -> why it may keep Python's short line; a new entry needs a reason too
ALLOW = {
    "workspace-addons/browse/src/orch_browse/proxy.py:_Server": "no page server: the network filter",
}


def _name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _waiting(cls: ast.ClassDef) -> int:
    for line in cls.body:
        if isinstance(line, ast.Assign) and any(_name(t) == "request_queue_size" for t in line.targets):
            return line.value.value if isinstance(line.value, ast.Constant) else 0
    return 0


def _findings(rel: str, tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) in BARE:
            yield f"{rel}:{node.lineno}: {_name(node.func)} lets 5 connections wait; use PageServer"
        elif isinstance(node, ast.ClassDef) and BARE & {_name(b) for b in node.bases}:
            if _waiting(node) < ENOUGH and f"{rel}:{node.name}" not in ALLOW:
                yield f"{rel}:{node.lineno}: {node.name} lets too few connections wait; base it on PageServer"


def test_no_addon_serves_a_page_with_a_short_waiting_line():
    found = []
    for p in sorted((REPO / "workspace-addons").glob("*/src/**/*.py")):
        rel = p.relative_to(REPO).as_posix()
        found += _findings(rel, ast.parse(p.read_text(encoding="utf-8"), filename=rel))
    assert found == []


def test_the_check_finds_a_bare_server_and_a_class_without_its_own_line():
    src = (
        "srv = ThreadingHTTPServer(a, H)\n"
        "class A(http.server.ThreadingHTTPServer):\n    daemon_threads = True\n"
        "class B(HTTPServer):\n    request_queue_size = 5\n"
        "class C(ThreadingHTTPServer):\n    request_queue_size = 128\n"
        "class D(PageServer):\n    pass\n"
    )
    assert sorted(f.split(": ")[0] for f in _findings("x.py", ast.parse(src))) == [
        "x.py:1",
        "x.py:2",
        "x.py:4",
    ]


def test_a_whole_page_of_requests_may_wait_for_a_busy_server():
    class Hello(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = PageServer(("127.0.0.1", 0), Hello)
    waiting = []  # the server listens and takes nothing yet
    try:
        for _ in range(40):
            waiting.append(socket.create_connection(("127.0.0.1", srv.server_port), timeout=5))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for s in waiting:
            s.sendall(b"GET / HTTP/1.0\r\n\r\n")
        assert [s.recv(12) for s in waiting] == [b"HTTP/1.0 200"] * 40
        srv.shutdown()
    finally:
        for s in waiting:
            s.close()
        srv.server_close()
