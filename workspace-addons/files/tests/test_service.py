"""The background Files page: how it is found again (service.py)."""

from orch_files import service


def test_ident_never_goes_through_an_http_proxy(monkeypatch):
    """A company proxy in HTTP_PROXY (no NO_PROXY for 127.0.0.1) never sees the page's own check."""
    import threading
    import urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"pid": 4242, "mac": "m"}')

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(urllib.request, "_opener", None)  # urlopen keeps the proxy of its first call
        for k in ("HTTP_PROXY", "http_proxy"):
            monkeypatch.setenv(k, "http://127.0.0.1:9")  # nothing answers there
        for k in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(k, raising=False)
        assert service.ident(srv.server_address[1], "ab" * 16) == {"pid": 4242, "mac": "m"}
    finally:
        srv.shutdown()
        srv.server_close()
