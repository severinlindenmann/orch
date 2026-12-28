"""Monitor's JSON API (and, once it ships, its page): a loopback HTTP server inside the background process
(`orch monitor run`), fenced by the shared UI origin checks. It only reads. Every change is a click the dashboard
runs as the person (`orch monitor act <verb> --by <person> -- <target>`), so this server holds no session and no
secret besides the start nonce it proves itself with (GET /ready). /api/ answers only when the dashboard vouches for
a signed-in person (ORCH-4975); the page shell and its program files open without it.

    GET /api/page              orch.monitor.page/1 (what web/monitor.js draws, docs/monitor-page.md)
    GET /api/status            orch.monitor.status/1
    GET /api/rules             orch.monitor.rules/1
    GET /api/actions?limit=N&rule=<id>&ticket=<t_id>   orch.monitor.actions/1
    GET /api/history?span=1h|1d|30d                    orch.monitor.history/1
    GET /                      the Monitor page (web/index.html, when installed)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import sys
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs

from orch.httpaccept import PageServer

DEFAULT_PORT = 8441
NONCE_ENV = "ORCH_MONITOR_NONCE"
KIT_FILES = (
    "frame.js",
    "tokens.css",
    "components.css",
    "motion.css",
    "interaction.css",
    "widgets.css",
    "overlay.js",
    "components.js",
    "date.js",
    "widgets.js",
    "icons.js",
)
WEB_FILES = ("index.html", "monitor.js")
TYPES = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8", "js": "text/javascript"}
PLAIN = "text/plain; charset=utf-8"
JSON = "application/json"
NOT_READ = "Monitor could not read its data. Try again in a moment."  # the cause goes to the log (ORCH-4856)
PREFIX = re.compile(r"/addon/[a-z][a-z0-9-]{1,31}")
CSP = "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'"
FROM_DASHBOARD = "Sign in to see the Monitor page: open it from the orch dashboard."
TID = re.compile(r"^t_[a-z0-9]{6,16}$")
RID = re.compile(r"^(?:r_[a-z0-9]{6,16}|b-[a-z0-9-]{2,40})$")


def _web(name: str) -> bytes | None:
    try:
        return resources.files("orch_monitor").joinpath("web", name).read_bytes()
    except (FileNotFoundError, OSError):
        return None


def _kit(name: str) -> bytes | None:
    try:
        import orch_ui

        return (Path(orch_ui.__file__).parent / "static" / name).read_bytes()
    except (ImportError, OSError, TypeError):
        return None


def answer(root: Path, path: str, query: str) -> tuple[int, dict]:
    """(HTTP code, JSON body) of one API path. The same functions as the CLI's --json (R4.3)."""
    from . import api

    try:
        q = parse_qs(query, max_num_fields=6)
    except ValueError:  # ORCH-3995: too many fields is a bad question, never a dropped answer
        return 400, {"error": "Ask with at most 6 fields."}

    def one(k: str) -> str:
        return (q.get(k) or [""])[0]

    if path == "/api/page":  # the Monitor page's model: words ready, from the same documents (page.py, M2)
        import time

        from . import charts, page, store

        now = time.time()
        ranges = charts.ranges(store.series(root, 86400), store.series(root, charts.DAYS * 86400), now)
        return 200, page.build(
            page.from_api(
                api.status(root), api.rules_doc(root), api.actions_doc(root, 50), api.history_doc(root, "1h"), ranges
            )
        )
    if path == "/api/status":
        return 200, api.status(root)
    if path == "/api/rules":
        return 200, api.rules_doc(root)
    if path == "/api/actions":
        lim = one("limit")
        rule, ticket = one("rule") or None, one("ticket") or None
        ok_lim = not lim or (lim.isascii() and lim.isdigit() and len(lim) <= 6)  # "²" is a digit, not a number
        if (rule and not RID.match(rule)) or (ticket and not TID.match(ticket)) or not ok_lim:
            return 400, {"error": "Ask with limit=<number>, rule=<rule id> or ticket=<ticket id>."}
        return 200, api.actions_doc(root, int(lim or 100), rule, ticket)
    if path == "/api/history":
        span = one("span") or "1h"
        if span not in api.SPANS:
            return 400, {"error": "span is 1h, 1d or 30d."}
        return 200, api.history_doc(root, span)
    return 404, {"error": "not found"}


def _finite_only(v):
    """NaN and Infinity have no JSON form (the page's JSON.parse refuses them): they become null, "unknown"."""
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, dict):
        return {k: _finite_only(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_finite_only(x) for x in v]
    return v


def _json(body) -> bytes:
    return json.dumps(_finite_only(body), ensure_ascii=False, allow_nan=False).encode()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def __init__(self, *args, root: Path, nonce: str, **kwargs):
        self.root, self.nonce = root, nonce
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str = PLAIN) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _signed_in(self) -> bool:
        """The dashboard vouched for a signed-in person (orch.pagesession); without the core nobody is."""
        try:
            from orch.pagesession import vouched_for
        except ImportError:
            return False
        return vouched_for(self.root, self.headers)

    def _fence(self, api: bool) -> str | None:
        try:
            from orch_ui.origin import check_request
        except ImportError:
            return "The Monitor page is not available in this install."
        return check_request("GET", self.headers, self.server.server_address[1], api=api)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        why = self._fence(path.startswith("/api/") or path == "/ready")
        if why:
            return self._send(403, why.encode())
        if path.startswith("/api/") and not self._signed_in():
            return self._send(403, FROM_DASHBOARD.encode())
        if path == "/ready" and self.nonce:
            challenge = query.partition("c=")[2]
            if not re.fullmatch(r"[0-9a-f]{32,64}", challenge):
                return self._send(404, b"not found")
            mac = hmac.new(self.nonce.encode(), challenge.encode(), hashlib.sha256).hexdigest()
            return self._send(200, json.dumps({"pid": os.getpid(), "mac": mac}).encode(), JSON)
        if path.startswith("/api/"):
            try:
                code, body = answer(self.root, path, query)
            except (RuntimeError, OSError) as e:
                print(f"monitor page: {path} could not be read ({type(e).__name__}: {e})", file=sys.stderr)
                code, body = 503, {"error": NOT_READ}
            return self._send(code, _json(body), JSON)
        if path == "/":
            page = _web("index.html")
            if page is None:
                return self._send(404, b"not found")
            prefix = self.headers.get("X-Forwarded-Prefix") or ""
            prefix = prefix if PREFIX.fullmatch(prefix) else ""
            return self._send(200, page.replace(b"__P__", prefix.encode()), TYPES["html"])
        if path.startswith("/kit/") and path[5:] in KIT_FILES:
            body = _kit(path[5:])
            return self._send(200, body, TYPES[path.rsplit(".", 1)[1]]) if body else self._send(404, b"not found")
        if path.startswith("/web/") and path[5:] in WEB_FILES:
            body = _web(path[5:])
            return self._send(200, body, TYPES[path.rsplit(".", 1)[1]]) if body else self._send(404, b"not found")
        return self._send(404, b"not found")

    def _refuse(self):
        return self._send(405, b"not allowed")

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _refuse


def make_server(root: Path, port: int = DEFAULT_PORT, nonce: str | None = None):
    """Bind 127.0.0.1:<port>; with port 0 any free port. Callers own its lifetime."""
    nonce = os.environ.get(NONCE_ENV, "") if nonce is None else nonce
    return PageServer(("127.0.0.1", port), partial(Handler, root=root.resolve(), nonce=nonce))


def serve_in_background(root: Path, port: int | None = None) -> PageServer | None:
    """The API next to the check loop: the preferred port, else any free one. None when nothing binds (the loop
    still runs; `orch monitor now` still answers)."""
    for p in (port or DEFAULT_PORT, 0):
        try:
            srv = make_server(root, p)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, name="monitor-api", daemon=True).start()
        return srv
    return None
