"""Loopback HTTP server of the Sheets page, fenced by the shared UI origin checks (orch_ui.origin).

Pages: `/` (the Sheets tab) and `/sheet/<id>` (one sheet), both the same page script. Reads: the overview, one
sheet's cells, its changes, the .xlsx itself (download). The only write is typing into one cell
(POST /api/act {"op": "set"}, same origin only), saved through store.set_cell with the revision the page saw."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, quote

from . import chart, chart_cmd, store

DEFAULT_PORT = 8438
MAX_BODY = 8192
MAX_TEXT = 4000  # characters typed into one cell
KIT_FILES = (
    "frame.js",
    "tokens.css",
    "components.css",
    "motion.css",
    "interaction.css",
    "widgets.css",
    "icons.js",
    "overlay.js",
    "date.js",
    "components.js",
    "widgets.js",
)
WEB_FILES = ("index.html", "sheets.js")
PLAIN = "text/plain; charset=utf-8"
TYPES = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8", "js": "text/javascript"}
PREFIX = re.compile(r"/addon/[a-z][a-z0-9-]{1,31}")
SHEET_PAGE = re.compile(r"/sheet/([a-z0-9][a-z0-9-]{0,63})")
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; "
    "frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _web(name: str) -> bytes:
    return resources.files("orch_sheets").joinpath("web", name).read_bytes()


def _kit(name: str) -> bytes | None:
    try:
        import orch_ui

        return (Path(orch_ui.__file__).parent / "static" / name).read_bytes()
    except (ImportError, OSError, TypeError):
        return None


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def __init__(self, *args, root: Path, **kwargs):
        self.root = root
        self.nonce = os.environ.get("ORCH_SHEETS_NONCE", "")
        super().__init__(*args, **kwargs)

    def log_message(self, *args):
        pass

    def _send(self, code, body: bytes, ctype=PLAIN, extra=None):
        self.send_response(code)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code=200):
        self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def _fence(self, method: str, api: bool) -> str | None:
        """The dashboard's own rule: this computer's address only, same site for API calls and every POST."""
        try:
            from orch_ui.origin import check_request
        except ImportError:
            return "Sheets is not available in this install."
        why = check_request(method, self.headers, self.server.server_address[1], api=api)
        if method == "POST" and self.headers.get("Origin") is None:
            return why or "This request was refused (no origin)."
        return why

    def _q(self) -> dict[str, str]:
        qs = parse_qs(self.path.partition("?")[2], keep_blank_values=True)
        return {k: v[0] for k, v in qs.items() if v}

    def _page(self):
        prefix = self.headers.get("X-Forwarded-Prefix") or ""
        prefix = prefix if PREFIX.fullmatch(prefix) else ""
        return self._send(200, _web("index.html").replace(b"__P__", prefix.encode()), TYPES["html"])

    def do_GET(self):
        path = self.path.partition("?")[0]
        why = self._fence("GET", path.startswith("/api/") or path == "/ready")
        if why:
            return self._send(403, why.encode())
        if path == "/ready" and self.nonce:
            challenge = self.path.partition("?c=")[2]
            if not re.fullmatch(r"[0-9a-f]{32,64}", challenge):
                return self._send(404, b"not found")
            mac = hmac.new(self.nonce.encode(), challenge.encode(), hashlib.sha256).hexdigest()
            return self._json({"pid": os.getpid(), "mac": mac})
        if path == "/" or SHEET_PAGE.fullmatch(path):
            return self._page()
        if path.startswith("/kit/") and path[5:] in KIT_FILES:
            body = _kit(path[5:])
            if body is None:
                return self._send(404, b"not found")
            return self._send(200, body, TYPES[path.rsplit(".", 1)[1]])
        if path.startswith("/web/") and path[5:] in WEB_FILES:
            return self._send(200, _web(path[5:]), TYPES[path.rsplit(".", 1)[1]])
        if not path.startswith("/api/"):
            return self._send(404, b"not found")
        try:
            return self._api(path, self._q())
        except FileNotFoundError:
            return self._send(404, b"This sheet is not here any more.")
        except ValueError as e:
            return self._send(400, str(e).encode())
        except (OSError, RuntimeError):
            return self._send(500, b"That could not be read. Try again in a moment.")

    def _charts(self, sid: str) -> list[dict]:
        """The sheet's charts for the page: title, picture address and a plain-words alt text (ORCH-3171)."""
        try:
            found = chart_cmd.charts_of(self.root, sid)
        except (ValueError, OSError):  # no chart file or an unreadable one: the sheet still shows
            return []
        return [
            {
                "title": c.get("title") or c["id"],
                "src": "/api/chart?s=" + quote(sid, safe="") + "&c=" + quote(c["id"], safe=""),
                "alt": f"{c.get('kind', 'chart').capitalize()} chart: {c.get('title') or c['id']}",
            }
            for c in found
        ]

    def _api(self, path: str, q: dict):
        root = self.root
        if path == "/api/overview":
            return self._json({**store.overview(root), "workspace": root.name})
        if path == "/api/sheet":
            tab = int(q["tab"]) if (q.get("tab") or "").isdigit() else 0
            data = store.read_sheet(root, q.get("s", ""), tab)
            data["changes"] = store.changes(root, data["id"], 20)
            data["charts"] = self._charts(data["id"])
            return self._json(data)
        if path == "/api/chart":
            cid = q.get("c", "")
            if not chart.ID_RE.match(cid):
                return self._send(404, b"not found")
            svg = chart_cmd.svg_of(root, q.get("s", ""), cid)
            return self._send(200, svg.encode("utf-8"), "image/svg+xml; charset=utf-8")
        if path == "/api/changes":
            return self._json({"items": store.changes(root, q.get("s") or None, 20)})
        if path == "/api/download":
            meta = store.get(root, q.get("s", ""))
            if meta is None:
                return self._send(404, b"This sheet is not here any more.")
            f = store._inside(root, meta["path"])
            if f is None:
                return self._send(404, b"This sheet is not here any more.")
            try:
                fd = os.open(f, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as fh:
                    data = fh.read()
            except OSError:
                return self._send(404, b"This sheet is not here any more.")
            name = Path(meta["path"]).name
            disp = {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")}
            return self._send(200, data, XLSX, disp)
        return self._send(404, b"not found")

    def do_POST(self):
        path = self.path.partition("?")[0]
        if path != "/api/act":
            return self._refuse()
        why = self._fence("POST", True)
        if why:
            return self._send(403, why.encode())
        if self.headers.get("Sec-Fetch-Site") not in ("same-origin", "none"):
            return self._send(403, b"This request came from another website and was refused.")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._send(415, b"send JSON")
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= MAX_BODY:
                raise ValueError
            body = json.loads(self.rfile.read(n))
        except (ValueError, OSError, RecursionError):
            return self._send(400, b"That request could not be read.")
        if not isinstance(body, dict) or set(body) - {"op", "args"} or not isinstance(body.get("args"), dict):
            return self._send(400, b"That request could not be read.")
        if body.get("op") == "new":
            try:
                return self._json({"result": store.new_sheet(self.root)})
            except ValueError as e:
                return self._send(400, str(e).encode())
            except (OSError, RuntimeError):
                return self._send(500, b"That could not be saved. Try again in a moment.")
        if body.get("op") != "set":
            return self._send(400, b"That action is not known here.")
        a = body["args"]
        sid, tab, ref, text, rev = a.get("sheet"), a.get("tab", 0), a.get("ref"), a.get("text"), a.get("rev")
        if not (
            isinstance(sid, str)
            and isinstance(ref, str)
            and isinstance(text, str)
            and isinstance(tab, int)
            and not isinstance(tab, bool)
            and (rev is None or (isinstance(rev, int) and not isinstance(rev, bool)))
        ):
            return self._send(400, b"That request could not be read.")
        if len(text) > MAX_TEXT:
            return self._send(400, b"That is too long for one cell.")
        try:
            result = store.set_cell(self.root, sid, tab, ref, text, by="human:dashboard", rev=rev)
        except store.Conflict as e:
            return self._json({"error": str(e), "conflict": True}, 409)
        except FileNotFoundError:
            return self._send(404, b"This sheet is not here any more.")
        except ValueError as e:
            return self._send(400, str(e).encode())
        except (OSError, RuntimeError):
            return self._send(500, b"That could not be saved. Try again in a moment.")
        return self._json({"result": result})

    def _refuse(self):
        why = self._fence(self.command, True)
        return self._send(403, why.encode()) if why else self._send(405, b"not allowed")

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _refuse

    def do_HEAD(self):
        return self._refuse()


class SheetsServer(ThreadingHTTPServer):
    daemon_threads = True


def make_server(root: Path, port: int = DEFAULT_PORT) -> SheetsServer:
    root = Path(root).resolve()
    return SheetsServer(("127.0.0.1", port), partial(Handler, root=root))
