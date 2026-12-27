"""The Skills page: a loopback HTTP server inside the background process (`orch skills run`), fenced by the shared
UI origin checks. It only reads. Every change on the page is a click the dashboard runs as the person
(`orch skills act <verb> --by <person> -- <target>`, see acts.py), so this server keeps no session. Besides the
start nonce it proves itself with (GET /ready) it reads the workspace's vouch words from the private key folder.

The sign-in is the only check for its data (R4.1a, ORCH-3874): /api/ answers only when the dashboard vouches for
a signed-in person (X-Orch-Person, or X-Orch-Reader for one who only reads), never on the Host. The dashboard
rewrites the Host to 127.0.0.1 for every request it forwards, so a Host check said nothing about who asked; with
the vouch any host name passes the browser fence, so the page works behind a proxy or from another computer.
The page shell and its program files open without it."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path

from . import checkup

DEFAULT_PORT = 8436
NONCE_ENV = "ORCH_SKILLS_NONCE"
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
)
WEB_FILES = ("index.html", "skills.js", "health.js")
TYPES = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8", "js": "text/javascript"}
PLAIN = "text/plain; charset=utf-8"
NOT_READ = "Skills could not read its data. Try again in a moment."
PREFIX = re.compile(r"/addon/[a-z][a-z0-9-]{1,31}")
CSP = "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'"
FRESH_SECONDS = 20  # the readers are asked at most this often; a click asks again at once (?fresh=1)
FRESH_MIN_SECONDS = 1.0  # ...but the readers never run more often than this; a fresh ask in the gap waits it out
FROM_DASHBOARD = "Sign in to see the Skills page: open it from the orch dashboard."


def _web(name: str) -> bytes:
    return resources.files("orch_skills").joinpath("web", name).read_bytes()


def _kit(name: str) -> bytes | None:
    """A file of the one master kit (orch_ui's static folder); None when it is not installed."""
    try:
        import orch_ui

        return (Path(orch_ui.__file__).parent / "static" / name).read_bytes()
    except (ImportError, OSError, TypeError):
        return None


class PageData:
    """The page model, asked of the readers at most every FRESH_SECONDS (one at a time). A fresh ask (a click,
    ?fresh=1) always gets an answer built after it arrived, but the readers run at most every FRESH_MIN_SECONDS
    (ORCH-3871): an ask inside that gap waits for its end, and asks that waited together share one build, so a page
    or script that keeps asking cannot keep the readers busy."""

    def __init__(self, root: Path, gather=None, sleep=time.sleep):
        self.root = root
        self._gather = gather
        self._sleep = sleep
        self._lock = threading.Lock()
        self._at = float("-inf")
        self._data: dict | None = None

    def get(self, fresh: bool = False) -> dict:
        from . import model

        asked = time.monotonic()
        while True:
            with self._lock:
                now = time.monotonic()
                age = now - self._at
                if self._data is not None and (self._at >= asked or (not fresh and age <= FRESH_SECONDS)):
                    return self._data
                wait = FRESH_MIN_SECONDS - age
                if wait <= 0 or self._data is None:
                    self._data = (self._gather or model.build)(self.root)
                    self._at = time.monotonic()
                    return self._data
            self._sleep(wait)

    def orch_names(self) -> set[str]:
        from . import model

        return model.orch_names(self.get(fresh=True))


VOUCH_HEADERS = ("X-Orch-Person", "X-Orch-Reader")  # orch.pagesession VOUCH_HEADER, READ_VOUCH_HEADER


def _vouch_keys(root: Path) -> tuple[str | None, str | None]:
    """The words the dashboard vouches with, in VOUCH_HEADERS order: the person's and a signed-in reader's. Never
    made here (create=False): before the dashboard made them nobody is vouched for. None when the core or its
    private key folder is not here."""
    try:
        from orch.pagesession import read_vouch_key, vouch_key

        return vouch_key(root), read_vouch_key(root)
    except Exception as e:  # noqa: BLE001 - no core or key folder: nobody is vouched for
        print(f"skills page: the sign-in words could not be read ({type(e).__name__})", file=sys.stderr)
        return None, None


def _usage_on(root: Path) -> bool:
    """The page that shows how often each skill is used is on here (the list links to it)."""
    try:
        from orch import addons

        return "usage" in addons.active(root)
    except Exception:  # noqa: BLE001 - a link is never worth a failure
        return False


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def __init__(self, *args, data: PageData, health: PageData, nonce: str, vouch=None, **kwargs):
        self.data, self.health, self.nonce = data, health, nonce
        self.vouch = vouch if vouch is not None else (lambda: _vouch_keys(data.root))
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
        """The dashboard vouched for a signed-in person (VOUCH_HEADER or READ_VOUCH_HEADER of orch.pagesession)."""
        sent = [self.headers.get(h) or "" for h in VOUCH_HEADERS]
        if not any(sent):
            return False
        return any(s and k and hmac.compare_digest(s.encode(), k.encode()) for s, k in zip(sent, self.vouch()))

    def _fence(self, api: bool, signed_in: bool) -> str | None:
        try:
            from orch_ui.origin import check_request
        except ImportError:
            return "The Skills page is not available in this install."
        return check_request("GET", self.headers, self.server.server_address[1], api=api, signed_in=signed_in)

    def _not_read(self, code: int, path: str, e: Exception) -> None:
        """One plain sentence for the page; the cause (it may name a file) goes to the log only (ORCH-4856)."""
        print(f"skills page: {path} could not be read ({type(e).__name__}: {e})", file=sys.stderr)
        return self._send(code, NOT_READ.encode())

    def do_GET(self):
        path, _, query = self.path.partition("?")
        signed_in = self._signed_in()
        why = self._fence(path.startswith("/api/") or path == "/ready", signed_in)
        if why:
            return self._send(403, why.encode())
        if path.startswith("/api/") and not signed_in:
            return self._send(403, FROM_DASHBOARD.encode())
        if path == "/ready" and self.nonce:
            challenge = query.partition("c=")[2]
            if not re.fullmatch(r"[0-9a-f]{32,64}", challenge):
                return self._send(404, b"not found")
            mac = hmac.new(self.nonce.encode(), challenge.encode(), hashlib.sha256).hexdigest()
            return self._send(200, json.dumps({"pid": os.getpid(), "mac": mac}).encode(), "application/json")
        if path == "/api/page":
            from .model import Refused

            try:
                body = self.data.get(fresh=query == "fresh=1")
            except Refused as e:
                return self._send(503, str(e).encode())
            except (RuntimeError, OSError) as e:
                return self._not_read(503, path, e)
            return self._send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        if path == "/api/health":  # the Health check card: read on its own, so the list never waits for it
            body = {**self.health.get(fresh=query == "fresh=1"), "usage": _usage_on(self.data.root)}
            return self._send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        if path.startswith("/api/health/") and checkup.PROPOSAL.fullmatch(path[12:]):
            shown = checkup.shown(self.data.root, path[12:])
            if shown is None:
                return self._send(404, b"not found")
            return self._send(200, json.dumps(shown, ensure_ascii=False).encode(), "application/json")
        if path.startswith(
            "/api/item/"
        ):  # one editable item's text for the editor (read only; Save is a dashboard click)
            from . import edit
            from .model import Refused

            target = path[len("/api/item/") :]
            if not edit.EDIT_ID.fullmatch(target):
                return self._send(404, b"not found")
            try:
                body = edit.load(self.data.root, target, self.data.orch_names())
            except Refused as e:
                return self._send(409, str(e).encode())
            except (RuntimeError, OSError) as e:
                return self._not_read(409, path, e)
            return self._send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        if path == "/":
            prefix = self.headers.get("X-Forwarded-Prefix") or ""
            prefix = prefix if PREFIX.fullmatch(prefix) else ""
            return self._send(200, _web("index.html").replace(b"__P__", prefix.encode()), TYPES["html"])
        if path.startswith("/kit/") and path[5:] in KIT_FILES:
            body = _kit(path[5:])
            if body is None:
                return self._send(404, b"not found")
            return self._send(200, body, TYPES[path.rsplit(".", 1)[1]])
        if path.startswith("/web/") and path[5:] in WEB_FILES:
            return self._send(200, _web(path[5:]), TYPES[path.rsplit(".", 1)[1]])
        return self._send(404, b"not found")

    def _refuse(self):
        return self._send(405, b"not allowed")

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _refuse


def make_server(root: Path, port: int = DEFAULT_PORT, gather=None, nonce: str | None = None, vouch=None):
    """Bind 127.0.0.1:<port>; with port 0 any free port. Callers own its lifetime; tests pass a fake gather and
    `vouch` (a callable giving the vouch words)."""
    data = PageData(root.resolve(), gather)
    health = PageData(root.resolve(), checkup.page)
    nonce = os.environ.get(NONCE_ENV, "") if nonce is None else nonce
    return ThreadingHTTPServer(
        ("127.0.0.1", port), partial(Handler, data=data, health=health, nonce=nonce, vouch=vouch)
    )


def serve_in_background(root: Path, port: int | None = None) -> ThreadingHTTPServer | None:
    """The page next to the switching loop: the preferred port, else any free one. None when nothing binds
    (the loop still runs; the page then shows the dashboard's 'not running')."""
    for p in (port or DEFAULT_PORT, 0):
        try:
            srv = make_server(root, p)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, name="skills-page", daemon=True).start()
        return srv
    return None
