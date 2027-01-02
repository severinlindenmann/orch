"""Stdlib HTTP server on 127.0.0.1. GET reads; the only POST is /api/act (the fixed op table in actions.py)."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable
from functools import partial, wraps
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, unquote, unquote_plus

from . import (
    actids,
    actions,
    chatfiles,
    copychanges,
    diagapi,
    framepass,
    mcpapps,
    pwlogin,
    reachops,
    reffiles,
    relaylogin,
    rolefiles,
    selfupdate,
    sessionlist,
    sessiontalk,
    ticketfiles,
    tokenlogin,
)
from .data import (
    forget_static,
    load_addons,
    load_chat_day,
    load_chat_days,
    load_chat_one,
    load_links,
    load_services,
    load_state,
    patch_settings,
    whole_answer,
    whole_links,
)
from .events import Revisions
from .parts import Waiting
from .state_cache import StateCache
from .views import ViewPuller

try:  # the core's debug log; a dashboard that cannot import it simply writes none
    from orch import diag
except ImportError:  # pragma: no cover
    diag = None

try:  # reads a refused request's unread body before the close (Windows resets the connection otherwise)
    from orch.httpbody import ReadsWholeBody
except ImportError:  # pragma: no cover

    class ReadsWholeBody:  # an older core: no draining
        pass


try:  # takes a burst of connections at once (a proxy opens ~100 per page load; ORCH-3616)
    from orch.httpaccept import BurstAccept
except ImportError:  # pragma: no cover

    class BurstAccept:  # an older core: socketserver's own loop
        pass


DEFAULT_PORT = 8420
MAX_BODY = 16384  # every action but the ones below
MAX_BIG_BODY = (
    140 * 1024 * 1024
)  # a new ticket with files: at most 100 MB of files (newticket.js) as base64, plus the text
LEAN_OPS = (
    "chat.send_ws",
    "chat.sync_ws",
    "workspace.propose",
    "session.pin",
    "session.name",
    "mcp-app.call",
    "link.upload",  # a piece of a file changes nothing on the page
)
# A message to a ticket's helper (ORCH-3531): the answer is the op's own result (saved, delivered, starting) on the
# cached state at once; the ticket and its run follow in an urgent background build (these pages echo the words
# themselves). Re-reading the ticket, its review cards and its runs first kept "Sending…" on screen for seconds.
# Not chat.say: the Chats page shows the sent line from the ticket itself, so it keeps the quick re-read.
MESSAGE_OPS = ("run.send", "run.continue")
# ops that name a ticket but change more than it (settings, add-ons, the workspace): answered with a full build
WIDE_OPS = (
    "addon.act",
    "addon.set",
    "addon.uninstall",
    "addon.start",
    "addon.link",
    "update.start",
    "dashboard.restart",
)
# Settings choices that change only what Settings (or the phone switch) shows: answered at once with the Settings
# values read again, the full build follows in the background (ORCH-227: a choice took 4 to 12 s to show)
SETTINGS_OPS = (
    "config.permissions",
    "config.agent",
    "live.set",
    "setting.set",  # ORCH-4150
    "record.delete",  # ORCH-4795
    "askwhen.set",
    "askwhen.reset",
    "prooflist.set",  # ORCH-4329
    "prooflist.reset",
    "workflow.set",
    "reviewer.set",
    "reviewer.kinds",
    "release_merge.set",
    "prepare.set",
    "auto_reviewer.set",
    "away.set",
    "manager.on",  # ORCH-4697
    "reviewer_mode.set",
    "diag.set",
    "typing.set",
    "terminal-typing.set",  # ORCH-1656: the plain terminal's switch showed its old state until the full build
    "update.auto",
    "copies.set",
)
WRITE_SLICE = 64 * 1024  # bytes per send of an answer (see _send)
MID_BODY = (
    400 * 1024
)  # an add-on click: a Save carries its text (at most 160 KB as UTF-8, escaped twice as JSON)
# app.env.set: an 8 KB value may double when escaped as JSON; mcp-app.call: an app's arguments, 64 KB
MID_OPS = ("addon.act", "app.env.set", "mcp-app.call")
BIG_OPS = (
    "ticket.new",
    "ticket.paste",
    "ticket.attach",
    "space.todo",
    "link.upload",
    "inbox.drop",
    *reachops.FILE_OPS,
)
_BIG_READS = threading.BoundedSemaphore(1)
# ORCH-3705: a big body waits at most BIG_WAIT s for the slot and must arrive within BIG_GRACE s plus 16 KB/s
BIG_WAIT, BIG_GRACE, BIG_MIN_RATE = 30.0, 30.0, 16 * 1024
BIG_BUSY = "Another upload is still being received. Try again in a moment."


def state_timing(t0: float, wait: float, diff: float, enc: float, end: float, raw: int, gzipped: bool) -> str:
    """Server-Timing for /api/state (ORCH-3569): where an answer's time went, seen in the browser's waterfall.
    wait = for a state build, diff = only what changed, json = encode, gzip = compress (only when it ran);
    raw = bytes before gzip. For a whole copy `json` is all of it: the kept bytes plus this page's own keys."""
    ms = lambda a, b: f"{max(0.0, (b - a) * 1000):.1f}"
    parts = [f"wait;dur={ms(t0, wait)}", f"diff;dur={ms(wait, diff)}", f"json;dur={ms(diff, enc)}"]
    if gzipped:
        parts.append(f"gzip;dur={ms(enc, end)}")
    parts.append(f'raw;desc="{raw} bytes"')
    return ", ".join(parts)


MCP_CLIENT = re.compile(r"/mcp/client/[0-9a-f]{32}")
MCP_RETURN = re.compile(r"/mcp/return/([0-9a-f]{32})")
MCP_RETURN_CSP = "default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


def _mcp_page(title: str, *lines: str) -> bytes:
    """The small door card with one of the two answers of the way back; the other way back says the
    same (contracts/mcp-return.md)."""
    body = "".join(f'<p class="door-text">{line}</p>' for line in lines)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · orch</title>'
        '<link rel="stylesheet" href="/kit/tokens.css"><link rel="stylesheet" href="/kit/components.css">'
        '<link rel="stylesheet" href="/kit/widgets.css"></head><body>'
        '<div class="door" role="main"><div class="door-inner"><img class="door-mark" src="/logo.svg" alt="">'
        f'<h1 class="door-title">{title}</h1><div class="door-card">{body}</div></div></div></body></html>'
    ).encode()


MCP_TAKEN = _mcp_page(
    "Go back to orch",
    "orch goes on with the sign-in. You can close this page.",
    "You did not start this sign-in in orch yourself? Then take away orch’s access in the settings of that service.",
)
MCP_GONE = _mcp_page(
    "This sign-in is not waiting any more",
    "It was used already or took longer than 10 minutes.",
    "Go back to orch and press Sign in again.",
)
PING_PATH = "/api/ping"
TERM_OPEN_SLOW_MS = 2000  # a terminal's first screen later than this is `info` in the debug log (ORCH-5299)


def ping_timing(t_in: float, t_out: float) -> str:
    """Server-Timing for the speed chip's ping (ORCH-3592): how long the request was in the dashboard, from its first
    line read to the answer. The page takes it off the whole delay to tell "on the way" from "workspace"."""
    return f"app;dur={max(0.0, (t_out - t_in) * 1000):.1f}"


KIT_NAME = re.compile(r"(?:samples/)?[A-Za-z0-9][A-Za-z0-9._-]*")  # one file name, or one under samples/
KIT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".json": "application/json",
    ".csv": "text/csv; charset=utf-8",
    ".ipynb": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".webm": "video/webm",
    ".wav": "audio/wav",
    ".pdf": "application/pdf",
    ".zip": "application/zip",
}
# The gallery is a fixed static page of the master kit (no data from the workspace): inline styles are allowed there.
GALLERY_CSP = (
    "default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self' 'unsafe-inline'; "
    "object-src 'self'; frame-src 'self'; frame-ancestors 'self'"
)


def _page_file(path: str) -> bool:
    """A file of the page itself (script, style, picture under / or /kit/), not data."""
    return not path.startswith(("/api/", "/view/", "/addon/", "/go/")) and path.lower().endswith(
        (".css", ".js", ".svg", ".png", ".ico", ".woff", ".woff2")
    )


def _traceparent() -> str | None:
    try:
        return diag.traceparent() if diag else None
    except Exception:  # noqa: BLE001 - never stops an answer
        return None


def kit_dir() -> Path | None:
    """The master kit: orch_ui's static folder (the dashboard keeps no copy of it)."""
    try:
        import orch_ui

        return Path(orch_ui.__file__).resolve().parent / "static"
    except (ImportError, OSError, TypeError):
        return None


def kit_file(name: str) -> tuple[bytes, str] | None:
    """(bytes, content type) of a kit file by its name under kit/, or None. Only plain names (and samples/<name>)."""
    root = kit_dir()
    if root is None or not KIT_NAME.fullmatch(name) or name.startswith("demo"):
        return None
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    ctype = TYPES.get(ext) or KIT_TYPES.get(ext)
    top = not name.startswith("samples/")
    if ctype is None or (top and ext not in (".css", ".js", ".html", ".md")):
        return None
    path = (root / name).resolve()
    try:
        path.relative_to(root)
        return path.read_bytes(), ctype
    except (ValueError, OSError):
        return None


TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


PROXY = re.compile(r"/addon/([a-z][a-z0-9-]{1,31})(/(?:[A-Za-z0-9_./-]|%20)*)?")
# An add-on may show an agent's page in a sandboxed frame (no same-origin): the frame and the files it loads come
# with an opaque origin, so their requests are cross-site. Only GET of /page/<ticket>/<key>/<file> is let through for
# that, and only when the add-on answers with its own sandbox Content-Security-Policy, which is then kept, not
# replaced; any other answer to such a request is a 403.
PAGE_PATH = re.compile(r"/page/t_[a-z0-9]{6,16}/[0-9a-f]{16}/.+")  # ticket, key (unguessable), file
VIEW_KEYED = re.compile(r"/view/(t_[a-z0-9]{6,16})/k/([0-9a-f]{16})/(artifacts|evidence|files)/(.+)")
LOCAL = re.compile(r"http://(?:127\.0\.0\.1|localhost):(\d{1,5})/?")
# Every answer without its own policy: no plug-in content, no <base> that moves the page's scripts, forms post here only.
DEFAULT_CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; frame-ancestors 'self'; "
    "object-src 'self'; base-uri 'none'; form-action 'self'"
)
PROXY_CSP = "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; frame-ancestors 'self'; base-uri 'none'"
PLAIN_HOST = re.compile(r"(?:[a-z0-9][a-z0-9.-]*|\[[0-9a-f:]+\])(?::\d{1,5})?")


def proxy_csp(host: str) -> str:
    """PROXY_CSP with the address the browser asked for named as the one place to fetch from. Safari does not match
    'self' for a fetch from a sandboxed page (ORCH-6527); the others do, so this opens nothing new there."""
    host = host.lower()
    if not PLAIN_HOST.fullmatch(host):
        return PROXY_CSP
    return f"{PROXY_CSP}; connect-src 'self' http://{host} https://{host}"


# The page of an add-on orch ships runs sandboxed too (ORCH-186): its own origin is opaque, so it can never read the
# dashboard's page secret or reach into the dashboard page; it acts with a frame pass (framepass.py). The same flags
# are on the dashboard's iframe (settings.js SHIPPED_SANDBOX); the header keeps the page sandboxed when opened alone.
SHIPPED_SANDBOX = (
    "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads"
)
FRAME_DEST = ("script", "style", "font", "image")  # what a sandboxed add-on page loads of its own code
FRAME_CODE_DIRS = ("/kit/", "/web/")  # where a page orch ships keeps its program files
FILE_CSP = "sandbox; default-src 'none'; img-src 'self' data: blob:; style-src 'self'; media-src 'self'; frame-ancestors 'self'"
PROXY_BODY = 16384
# Shipped add-ons whose own page the owner opens with any of their ways in (password, remote), not only the sign-in
# link (ORCH-3948): Personal holds the owner's own notes, mail and calendar.
OWNER_VOUCH = ("personal",)
# Shipped add-ons whose own POST anyone who may act here can do, however they signed in (ORCH-4975): Files keeps a
# star and the "show ignored files" switch, nothing of one person's own. do_POST has checked _can_act before.
ACT_VOUCH = ("files",)


def _proxy_location(where: str | None, name: str, port: int) -> str | None:
    """An add-on's redirect target as the browser must follow it: a place of the add-on's own server, under
    /addon/<name>/; anything else (another site, another port) is not passed on."""
    if not where or any(c in where for c in "\r\n\x00"):
        return None
    own = f"http://127.0.0.1:{port}"
    if where.lower().startswith((own + "/", "http://localhost:" + str(port) + "/")):
        where = "/" + where.split("/", 3)[3]
    if not where.startswith("/") or where.startswith("//") or "\\" in where:
        return None
    prefix = f"/addon/{name}"
    return where if where == prefix or where.startswith(prefix + "/") else prefix + where


def _sandboxed(csp: str | None) -> bool:
    """A real `sandbox` directive without allow-same-origin/top-navigation/popups/forms (not just the word)."""
    for d in (csp or "").split(";"):
        tok = d.split()
        if tok and tok[0].lower() == "sandbox":
            bad = {
                "allow-same-origin",
                "allow-top-navigation",
                "allow-popups",
                "allow-forms",
                "allow-top-navigation-by-user-activation",
                "allow-popups-to-escape-sandbox",
            }
            return not bad & {t.lower() for t in tok[1:]}
    return False


PROXY_MAX_REPLY = 4 * 1024 * 1024


def web_file(name: str) -> bytes:
    return resources.files("orch_dashboard").joinpath("web", name).read_bytes()


# ORCH-1664: the page's own files (kit, scripts, styles, icons) were sent whole on every page load (no-store, not
# compressed: about 2.6 MB, 15 s on a slow link). Now the browser keeps them and asks "still this?" by content hash
# on every load (no-cache: a new version is picked up at once, and modules that import each other never mix an old
# and a new one, which a long max-age without a version in every import could); text goes gzip-compressed.
STATIC_CACHE = "private, no-cache"
GZIP_TYPES = ("text/", "application/json", "image/svg+xml")
GZIP_MIN = 1024  # bytes: below this the gzip header costs about what it saves
_GZIPPED: dict[str, bytes] = {}  # content hash -> its gzip bytes (a changed file has a new hash)
_GZIPPED_LOCK = threading.Lock()
_GZIPPED_MAX = 256  # files; the page has about 100, so this is only a bound


def _accepts_gzip(header: str | None) -> bool:
    """Accept-Encoding names gzip (or *) without q=0; an explicit gzip entry wins over * wherever it stands."""
    seen: dict[str, bool] = {}
    for part in (header or "").lower().split(","):
        token, _, params = part.strip().partition(";")
        token, q = token.strip(), params.strip()
        if token in ("gzip", "*") and token not in seen:
            seen[token] = not (q.startswith("q=") and q[2:].strip().rstrip("0").rstrip(".") in ("", "0"))
    return seen.get("gzip", seen.get("*", False))


def _gzipped(tag: str, body: bytes) -> bytes:
    """The gzip bytes of a static file, compressed once per content hash."""
    with _GZIPPED_LOCK:
        got = _GZIPPED.get(tag)
    if got is None:
        import gzip

        got = gzip.compress(body, 6, mtime=0)
        with _GZIPPED_LOCK:
            if len(_GZIPPED) >= _GZIPPED_MAX:
                _GZIPPED.clear()
            _GZIPPED[tag] = got
    return got


# ORCH-3569: the page links its ~100 files with their content version (`app.js?v=<hash>`), and a file asked for with
# its current version is kept for good (immutable): a reload asks for none of them again. Over a proxy every "still
# this?" (304) cost 0.5-1 s, six at a time: 15 s before any data. A new version has a new address, and the page
# itself is never kept, so a reload always gets the matching set (modules never mix an old and a new one). A file
# asked for without a version or with an old one is still checked by content hash (STATIC_CACHE).
IMMUTABLE = "private, max-age=31536000, immutable"
VERSION_LEN = 16  # hex characters of the content hash in `?v=`
ASSET_REF = re.compile(
    rb'(<(?:script|link|img)\b[^>]*?\b(?:src|href)=")([A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:js|css|svg|png))(")'
)


def content_tag(body: bytes) -> str:
    """The content hash a static file is known by (its ETag; its version is the first VERSION_LEN characters)."""
    return hashlib.blake2b(body, digest_size=12).hexdigest()


def versioned_page(html: bytes) -> bytes:
    """The page with every file it links (script, style, icon of this app) carrying its content version."""

    def one(m):
        try:
            body = page_asset(m.group(2).decode())
        except Exception:  # noqa: BLE001 - a file that is not there (or a kit being reinstalled): the plain
            return m.group(0)  # address, checked as before; the page itself never fails for one file
        return m.group(1) + m.group(2) + b"?v=" + content_tag(body)[:VERSION_LEN].encode() + m.group(3)

    return ASSET_REF.sub(one, bundled_page(html))


# ORCH-3569 step 4: the page loaded 68 script files one by one (over the private address 0.3-1.5 s each, cold). A run
# of plain `<script src>` tags in a row is sent as one file `bundle-<hash>.js` (the same files joined in their order),
# kept for good like a versioned file. Joined, files share one script: only files of one mode go together (strict
# ones with strict ones), and a file starts a new bundle when it declares a top-level function, const, let or class
# whose name a file before it in the bundle declares too or tests with `typeof` (one script hoists functions and
# holds a later `const` in its dead zone; apart, each file ran before the next one existed). A file with attributes
# (defer) or that looks at document.currentScript keeps its own tag. 68 tags -> 14 requests. One difference stays:
# an uncaught error at the top level of a file now stops the rest of its bundle (the page is broken either way).
BUNDLE_NAME = re.compile(rf"bundle-[0-9a-f]{{{VERSION_LEN}}}\.js")
SCRIPT_TAG = re.compile(rb'<script src="([A-Za-z0-9_][A-Za-z0-9_./-]*\.js)"></script>')
_LEAD = re.compile(rb"(?:\s+|//[^\n]*\n|/\*.*?\*/)*", re.DOTALL)
_TOP_FUNC = re.compile(rb"^(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)", re.MULTILINE)
_TOP_LEX = re.compile(rb"^(?:const|let|class)\s+([A-Za-z_$][\w$]*)", re.MULTILINE)
_TOP_LEX_PATTERN = re.compile(rb"^(?:const|let)\s*[{\[]([^}\]=]*)[}\]]", re.MULTILINE)
_TYPEOF = re.compile(rb"typeof\s*\(?\s*([A-Za-z_$][\w$]*)")
_IDENT = re.compile(rb"[A-Za-z_$][\w$]*")
_BUNDLES: dict[str, tuple[bytes, tuple[str, ...]]] = {}  # bundle name -> (its body, its files in order)
_BUNDLES_LOCK = threading.Lock()
_BUNDLES_MAX = 64  # the newest used; a page has about a dozen, an update in between adds new ones
_REMADE = {"at": 0.0}  # when an unknown bundle name last made the bundles again (at most every REMAKE_GAP)
REMAKE_GAP = 10.0


def _strict(body: bytes) -> bool:
    """The file starts (after a byte order mark and comments) with the 'use strict' directive: it runs in strict
    mode on its own."""
    body = body.removeprefix(b"\xef\xbb\xbf")
    rest = body[_LEAD.match(body).end() :]
    return rest.startswith((b"'use strict'", b'"use strict"')) and rest[12:].lstrip(b" \t")[:1] in (
        b";",
        b"\n",
        b"\r",
        b"",
    )


def _names(body: bytes) -> tuple[set, set, set]:
    """(top-level functions, top-level const/let/class, names tested with typeof) of a file. Top level = written at
    the start of a line, the style of every page file."""
    lex = set(_TOP_LEX.findall(body))
    for group in _TOP_LEX_PATTERN.findall(
        body
    ):  # const {a, b: c} = ...: a and c (b is a key, also harmless here)
        lex.update(_IDENT.findall(group))
    return set(_TOP_FUNC.findall(body)), lex, set(_TYPEOF.findall(body))


def _bundle(names: tuple, bodies: tuple, *_rest) -> bytes:
    """One script tag for files that run one after the other: their bodies joined (`;` between, so a file that ends
    without one cannot run into the next), kept under the name of its content hash."""
    body = b"\n;\n".join(bodies) + b"\n"
    name = f"bundle-{content_tag(body)[:VERSION_LEN]}.js"
    with _BUNDLES_LOCK:
        _BUNDLES.pop(name, None)  # the newest at the end: the oldest unused go first
        _BUNDLES[name] = (body, tuple(names))
        while len(_BUNDLES) > _BUNDLES_MAX:
            _BUNDLES.pop(next(iter(_BUNDLES)))
    return f'<script src="{name}"></script>'.encode()


def _close(pieces: list, group: list) -> None:
    """The group so far as one tag: a bundle of two or more files, or the one file's own tag."""
    if group:
        pieces.append(_bundle(*zip(*group)) if len(group) > 1 else group[0][2])
        group.clear()


def bundled_page(html: bytes) -> bytes:
    """The page with each run of plain script tags (only white space between them) sent as few bundles."""
    out, at = [], 0
    tags = list(SCRIPT_TAG.finditer(html))
    i = 0
    while i < len(tags):
        j = i + 1
        while j < len(tags) and not html[tags[j - 1].end() : tags[j].start()].strip():
            j += 1
        run = tags[i:j]
        out.append(html[at : run[0].start()])
        pieces: list[bytes] = []
        group: list[tuple] = []
        kind, funcs, lexes, tested = None, set(), set(), set()

        for m in run:
            name = m.group(1).decode()
            try:
                body = page_asset(name)
            except Exception:  # noqa: BLE001 - a missing file keeps its own tag (and its 404), as before
                body = None
            if body is None or b"currentScript" in body:
                _close(pieces, group)
                pieces.append(m.group(0))
                kind = None
                continue
            mode = _strict(body)
            f, lx, ty = _names(body)
            if group and (mode != kind or (f | lx) & (funcs | lexes) or lx & tested):
                _close(pieces, group)
            if not group:
                kind, funcs, lexes, tested = mode, set(), set(), set()
            funcs |= f
            lexes |= lx
            tested |= ty
            group.append((name, body, m.group(0)))
        _close(pieces, group)
        out.append(b"\n".join(pieces))
        at = run[-1].end()
        i = j
    out.append(html[at:])
    return b"".join(out)


def _bundle_entry(name: str) -> tuple[bytes, tuple[str, ...]] | None:
    """A bundle this process made; after a restart the page's bundles are made again from the current files, at most
    every REMAKE_GAP seconds (a made-up name costs a lookup, not a read of every page file)."""
    with _BUNDLES_LOCK:
        got = _BUNDLES.get(name)
        if got is not None:
            return got
        now = time.monotonic()
        if now - _REMADE["at"] < REMAKE_GAP:
            return None
        _REMADE["at"] = now
    for page in ("index.html", "signin.html"):
        with contextlib.suppress(Exception):
            bundled_page(web_file(page))
    with _BUNDLES_LOCK:
        return _BUNDLES.get(name)


def bundle_body(name: str) -> bytes | None:
    got = _bundle_entry(name)
    return got[0] if got else None


def bundle_parts(name: str) -> tuple[str, ...]:
    """The files a bundle joins, in order (empty for a name that is no bundle of this process)."""
    got = _bundle_entry(name)
    return got[1] if got else ()


def page_asset(name: str) -> bytes:
    """A file the page links: kit/<file> comes from the master kit (orch_ui), anything else from web/."""
    if name.startswith("kit/"):
        got = kit_file(name[4:])
        if got is None:
            raise FileNotFoundError(name)
        return got[0]
    return web_file(name)


_PORTS: dict[tuple[str, str], tuple[float, int | None, object]] = {}
STARTING_RETRY = (
    2  # seconds: the dashboard page opens a (re)starting add-on page again after this (pages/settings.js)
)
# The page a frame gets while its add-on's service is (re)starting (ORCH-1055). Its one script tells the dashboard
# page, which opens the frame again: a reload from inside the sandboxed frame would be cross-site and refused.
DEVICE_LINK_SIGN_IN = "Sign in to the dashboard, then try again."
STARTING_SCRIPT = b"parent.postMessage({orch:'frame-starting'},'*')"
STARTING_PAGE = (
    b'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Starting</title></head>'
    b"<body><script>"
    + STARTING_SCRIPT
    + b"</script></body></html>"  # no words: the dashboard shows its skeleton
)
STARTING_CSP = (
    "default-src 'none'; script-src 'sha256-"
    + base64.b64encode(hashlib.sha256(STARTING_SCRIPT).digest()).decode()
    + "'; frame-ancestors 'self'"
)
PORT_KEEP = 60.0  # seconds a running add-on's port is remembered: `orch status` costs about 0.2 s
# Files a browser may keep for a minute: an add-on page's own styles, scripts and pictures (never its pages or data)


def _services_stamp():
    """A fingerprint of orch's own record of what runs (running.json: size and time). It changes whenever an add-on
    starts, stops or restarts, so a remembered port is trusted only while it is the same. None = cannot tell."""
    try:
        from orch import addons

        st = (addons.home() / "running.json").stat()
        return (st.st_mtime_ns, st.st_size)
    except Exception:  # noqa: BLE001 - no orch here, no file, an untrusted home: then nothing is remembered
        return None


# ORCH-4388: the web app description that lets a browser install the dashboard as its own app window
APP_MANIFEST = "manifest.webmanifest"
APP_TITLE_META = b'<meta name="apple-mobile-web-app-title" content="orch">'


def app_name(root) -> str:
    """The installed app's name (ORCH-4388, owner q1): this workspace's own name, or its folder's, so each
    workspace's app in the Dock or on the home screen can be told apart. Empty when there is no name."""
    folder = root.name if root is not None else ""
    try:
        from orch import config  # a stand-alone dashboard has no orch to ask: then the folder's name

        name = config.workspace_name(root) or folder
    except Exception:  # noqa: BLE001 - no orch or an unreadable config: the folder's name
        name = folder
    return "".join(c for c in str(name) if c.isprintable()).strip()[:40]


def app_manifest(name: str) -> bytes:
    """manifest.webmanifest with the workspace's name in it (served fresh: no ?v=, never kept)."""
    m = json.loads(web_file(APP_MANIFEST))
    if name:
        m["name"], m["short_name"] = f"orch · {name}", name
    return json.dumps(m, ensure_ascii=False).encode()


def named_page(page: bytes, name: str) -> bytes:
    """The dashboard page with the home-screen title set to the workspace's name."""
    if not name:
        return page
    from html import escape

    return page.replace(
        APP_TITLE_META, b'<meta name="apple-mobile-web-app-title" content="%s">' % escape(name).encode()
    )


STATIC_EXT = (".css", ".js", ".svg", ".png", ".ico", ".woff", ".woff2")
# /api/file with its version in the link (ORCH-524): fetched once, then served from the browser's cache
FILE_KEPT = "private, max-age=31536000, immutable"
FILE_STAMP_MAX = 64


TERMINAL_OFF = (
    "Typing into the plain terminal is off. "
    "The owner turns on 'Let me type into the plain terminal' in Settings \u2192 People."
)
TYPING_OFF = (
    "Typing into the helper's screen is off. "
    "Turn on 'Let me type into the helper's screen' in Settings \u2192 Add-ons, on the page of the add-on that shows this screen."
)


def _typing_allowed(root, plain: bool = False) -> bool:
    """The session_typing setting, a plain one (on unless the workspace turned it off: owner pick B a of ORCH-2188,
    watch only is a setting). plain: the plain terminal, a
    shell on this computer, has its own switch, terminal_typing (off by default; owner, ORCH-261)."""
    from orch import config

    if plain:
        return bool(config.focus_terminal_typing(root))
    return bool(config.focus_session_typing(root))  # an unreadable config file counts as off


def _link_msg(session, name: str) -> bytes:
    """The words for the browser whose sign-in link was refused. Never that someone else used it: this browser
    is the one that opened it again (ORCH-3773); only a browser whose session that ended hears so (_refused_text)."""
    from orch.pagesession import WATCH_ONLY_MSG

    if getattr(session, "active", True) is False:  # a helper started this server: watch-only
        return WATCH_ONLY_MSG.encode()
    from orch.pagesession import LOGIN_LINE

    return f"This sign-in link was already used or has ended. Sign in again: {LOGIN_LINE}.".encode()


# Ops that reinstall orch's tool env and so restart the running services, this server too (an add-on add/remove).
RESTARTING_OPS = ("addon.set", "addon.uninstall")
# What a browser that has not signed in may load under any host name, this computer's own too (ORCH-481): the page
# shell only, no data. Everything else needs the session cookie of that host name.
_PRIVATE_PREFIXES = ("/api/", "/view/", "/addon/", "/page/", "/ready", "/styleguide")


def _hide_keys(path: str) -> str:
    """A path for the debug log without the unguessable key of a ticket page (/view/.../k/<key>/, /page/<t>/<key>/)."""
    path = re.sub(r"(/view/t_[a-z0-9]{6,16}/k/)[0-9a-f]{16}", r"\1<hidden>", path)
    return re.sub(r"(/page/t_[a-z0-9]{6,16}/)[0-9a-f]{16}", r"\1<hidden>", path)


def _arm_resume(root: Path, session) -> None:
    """Like the Update button: the restarted server adopts this tab's session once (15 min, one use), so the
    open tabs keep working after the add-on change restarts it. Written only for a click with a page session."""
    import contextlib

    with contextlib.suppress(Exception):  # without it the restarted server falls back to the kept session
        from orch import pagelaunch

        pagelaunch.write_resume_cookie(root, session.server, session.cookie, session.secret)
        pagelaunch.arm_restart(root)  # the other page server hands its tabs over too (#705)


def _client_gone(sock) -> bool:
    """True when the page of an event stream has closed. The page sends nothing after its request, so a socket that
    can be read now holds only the end of the connection."""
    if sock is None:
        return False
    try:
        import select
        import socket

        ready, _, _ = select.select([sock], [], [], 0)
        return bool(ready) and sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


# take over and give back (ORCH-1495): path -> (broker command, the body's exact fields, the most bytes)
BROWSE_PERSON = {
    "/api/browse/take": ("take", {"ticket", "generation", "page", "epoch", "action"}, 1024),
    "/api/browse/give": ("give", {"ticket", "generation", "page", "epoch"}, 1024),
    # owner pick A (q1): the one site of the ticket's list forms may go to while the person drives ("" = none)
    "/api/browse/send": ("send", {"ticket", "generation", "page", "epoch", "site"}, 1024),
    "/api/browse/input": (
        "input",
        {"ticket", "generation", "page", "epoch", "w", "h", "events"},
        32 * 1024,
    ),
}


# O-20, O-21 (owner, 28 Nov): path -> (the body's exact fields, the most bytes). A person's session only.
BROWSE_OWN = {
    "/api/browse/sites": ({"scope", "ticket", "add", "remove", "check"}, 400 * 1024),
    "/api/browse/open": ({"address"}, 4096),
    "/api/browse/locked": ({"on"}, 256),  # ORCH-4538
    "/api/browse/signins": ({"site", "all"}, 1024),  # forget a sign-in (ORCH-4537)
}


# The workspace's one browser, watch or control (ORCH-4536): path -> (the body's exact fields, the most bytes)
BROWSE_SCREEN = {
    "/api/browse/screen/pass": ({"mode", "ticket", "move"}, 1024),
    "/api/browse/screen/input": ({"stream", "n", "data"}, 48 * 1024),
    "/api/browse/screen/act": ({"stream", "action", "epoch"}, 1024),
}


def _timed(answer):
    """Health names a page answer that takes too long, or never comes (parts.Waiting, ORCH-6428)."""

    @wraps(answer)
    def timed(self):
        waiting = getattr(getattr(self, "server", None), "waiting", None)
        if waiting is None:
            return answer(self)
        with waiting.on(self.path.partition("?")[0]):
            return answer(self)

    return timed


class Handler(ReadsWholeBody, BaseHTTPRequestHandler):
    timeout = 10  # a short body must not hold a thread (and a connection idle this long is closed)
    # ORCH-3907: a connection carries more than one request. Over the private network every new connection to
    # this server cost one more round trip (about 40 ms) and a proxy (Caddy) dialled one for each of the ~100
    # requests of a page: 160-180 ms per request over the proxy, 1-2 ms here. Only an answer that says its length
    # keeps the connection open (an event stream or any other answer without one closes it, as before), and only
    # with a core that reads a request's unread body away (ReadsWholeBody): otherwise its rest would be read as
    # the next request.
    protocol_version = "HTTP/1.1" if hasattr(ReadsWholeBody, "_drain") else "HTTP/1.0"
    # How long a kept connection waits for its next request: longer than a proxy keeps an idle one (Caddy: 2
    # min), so the proxy always gives it up first and never sends a request (a POST it cannot repeat) into
    # the moment this side closes it. Reading a request itself keeps the short `timeout`.
    keep_idle = 130

    def handle(self):
        self.close_connection = True
        self._one_request()
        while not self.close_connection:
            with contextlib.suppress(OSError):
                self.connection.settimeout(self.keep_idle)
            self._one_request()

    def _one_request(self):
        self._answered = None  # None: no request came; False (parse_request): one came, not answered yet
        self.handle_one_request()
        if self._answered is False:
            # a request that got no answer (a path that returned without one): the page must see the connection
            # end, as with HTTP/1.0, instead of waiting for an answer on a kept connection
            self.close_connection = True

    def parse_request(self):
        self._sized = self._answered = False
        with contextlib.suppress(OSError):  # the request line came: the rest of it gets the short wait
            self.connection.settimeout(self.timeout)
        ok = super().parse_request()
        if ok and self.headers.get("Transfer-Encoding"):
            self.close_connection = (
                True  # a body in chunks is never read here: its rest must not be a request
            )
        return ok

    def send_response(self, code, message=None):
        if getattr(self, "_answered", False):
            self.close_connection = True  # a second answer to one request: the connection carries no more
        self._sized, self._answered = False, True
        super().send_response(code, message)

    def send_header(self, keyword, value):
        if keyword.lower() == "content-length":
            self._sized = True
        elif keyword.lower() == "connection" and value.lower() == "close":
            self._said_close = True
        super().send_header(keyword, value)

    def end_headers(self):
        if not getattr(
            self, "_answered", False
        ):  # an interim answer (100 Continue): not the request's answer
            return super().end_headers()
        if not getattr(self, "_sized", False):
            self.close_connection = True  # no length (an event stream): its end is the close
        if getattr(self.rfile, "left", 0) > 0:
            self.close_connection = (
                True  # a body not read (a refusal): ReadsWholeBody closes after it, say so now
            )
        if (
            self.close_connection
            and self.request_version == "HTTP/1.1"
            and not getattr(self, "_said_close", False)
        ):
            super().send_header("Connection", "close")  # the other side must not send a next request on it
        self._said_close = False
        super().end_headers()

    def __init__(self, *a, root: Path, orch_bin: str | None, puller: ViewPuller, session=None, **kw):
        self.root, self.orch_bin, self.puller, self.session = root, orch_bin, puller, session
        self.nonce = os.environ.get("ORCH_DASHBOARD_NONCE", "")
        if diag:
            diag.bind(root, "dashboard")
        super().__init__(*a, **kw)

    def _trace(self) -> None:
        """One trace per request (an incoming valid traceparent is joined) and one debug-log event (no query string)."""
        if not diag:
            return
        diag.new_trace(self.headers.get("traceparent"))
        if self.path.startswith("/api/diag"):  # the page's own trail is not logged again as a request
            return
        # a person's mouse and keys (ORCH-1495, ORCH-4536): many a second
        if self.path.startswith(("/api/browse/input", "/api/browse/screen/input")):
            return
        if self.path.split("?", 1)[0] == PING_PATH:  # the speed chip (ORCH-3592): every 5 s while on
            return
        path = (
            "/go/<hidden>" if self.path.startswith("/go/") else _hide_keys(self.path.split("?", 1)[0][:200])
        )
        method = getattr(self, "command", "")
        self._req = (method, path, time.monotonic())
        if method == "GET" and _page_file(path):
            return  # ORCH-3569: the page's own files (~100 per load) are no news; a failed one still logs its answer
        diag.log("dashboard.request", "debug", method=method, path=path)

    def _answer_log(self, code: int) -> None:
        """The answer's status in the debug log (ORCH-386): every /api/act answer (an early refusal such as a
        used sign-in link too, before any op runs) and every other refused or failed answer."""
        req = getattr(self, "_req", None)
        if not diag or req is None:
            return
        self._req = None
        method, path, t0 = req
        if code < 400 and not path.endswith("/api/act"):
            return
        diag.log(
            "dashboard.answer",
            "info" if code >= 400 else "debug",
            root=self.root,
            method=method,
            path=path,
            status=int(code),
            ms=int((time.monotonic() - t0) * 1000),
        )

    def log_message(self, *a):  # quiet
        pass

    def _refused_text(self, text: str) -> str:
        """The words of a 403 for a missing page session: a sign-in link that was used twice, else sign in."""
        from orch.pagesession import REVOKED_MSG, WATCH_ONLY_MSG

        session = getattr(self, "session", None)
        if session is not None and session.revoked:
            return REVOKED_MSG
        if session is not None and getattr(session, "active", True) is False:
            return WATCH_ONLY_MSG
        return text

    def _act_log(self, text: str) -> None:
        """One line per /api/act on stderr (op name, status, ms): never the arguments."""
        try:
            print("act " + text, file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass

    def _refuse_type(self):
        """415 for a body that is not JSON (its unread body is read after the answer: ReadsWholeBody)."""
        return self._send(415, b"send JSON", "text/plain")

    def _send_static(self, body: bytes, ctype: str, csp: str | None = None, query: str = ""):
        """One of the page's own files (ORCH-1664): kept by the browser and checked by content hash on every load;
        an unchanged file answers 304 with no body (same security policy). Text is gzip-compressed when accepted;
        the compressed copy has its own tag; only the tag of the copy this request gets counts as unchanged.
        Asked for with its current version (`?v=`, versioned_page) it is kept for good (ORCH-3569)."""
        tag = content_tag(body)
        packable = ctype.startswith(GZIP_TYPES) and len(body) > GZIP_MIN
        packed = (
            _gzipped(tag, body) if packable and _accepts_gzip(self.headers.get("Accept-Encoding")) else None
        )
        asked_v = (parse_qs(query).get("v") or [""])[0] if query else ""
        keep = IMMUTABLE if asked_v and asked_v == tag[:VERSION_LEN] else STATIC_CACHE
        hdr = {"ETag": f'"{tag}-gz"' if packed is not None else f'"{tag}"', "Cache-Control": keep}
        if packable:
            hdr["Vary"] = "Accept-Encoding"
        asked = {t.strip().removeprefix("W/") for t in (self.headers.get("If-None-Match") or "").split(",")}
        if (
            hdr["ETag"] in asked
        ):  # the copy this request gets (outside review: a gzip tag never answers a plain ask)
            return self._send(304, b"", ctype, hdr, csp=csp)
        if packed is not None:
            hdr["Content-Encoding"] = "gzip"
            body = packed
        return self._send(200, body, ctype, hdr, csp=csp)

    def _send_json_tagged(self, body: bytes, seen: bytes | None = None):
        """JSON the page reads again and again (ORCH-3977): tagged by its content hash, so an unchanged answer is a 304
        with no body; gzip-compressed when accepted (its own tag, as _send_static). Never kept without asking.
        seen: what the tag is taken over instead, when the answer also holds values that move by themselves."""
        import gzip

        body = self._whole(body)
        tag = content_tag(body if seen is None else seen)
        packed = (
            gzip.compress(body, compresslevel=5)
            if len(body) > GZIP_MIN and _accepts_gzip(self.headers.get("Accept-Encoding"))
            else None
        )
        hdr = {
            "ETag": f'"{tag}-gz"' if packed is not None else f'"{tag}"',
            "Cache-Control": "private, no-cache",
            "Vary": "Accept-Encoding",
        }
        asked = {t.strip().removeprefix("W/") for t in (self.headers.get("If-None-Match") or "").split(",")}
        if hdr["ETag"] in asked:
            return self._send(304, b"", "application/json", hdr)
        if packed is not None:
            hdr["Content-Encoding"] = "gzip"
            body = packed
        return self._send(200, body, "application/json", hdr)

    def _whole(self, body: bytes) -> bytes:
        """An answer of the dashboard's own with whole publish links (ORCH-6867), so no page can forget it. Not for
        an add-on's page, and a problem report shows what would be shared: both keep links cut."""
        if getattr(self, "_frame", None) or self.path.startswith("/api/diag"):
            return body
        return whole_answer(self.root, body)

    def _send(self, code, body: bytes, ctype: str, extra: dict | None = None, csp: str | None = None):
        # with its own csp it is a file or an add-on's answer: sent as it is
        if ctype == "application/json" and csp is None and "Content-Encoding" not in (extra or {}):
            body = self._whole(body)
        self._answer_log(code)
        act = getattr(self, "_act", None)
        if act is not None:
            self._act = None
            ms = int((time.monotonic() - act[1]) * 1000)
            self._act_log(f"{act[0]} end status={code} ms={ms}")
            if diag:  # a click that did nothing shows in a problem report (ORCH-341): op, ticket, status, never the arguments
                diag.log(
                    "dashboard.act", "info", root=self.root, op=act[0], ticket=act[2], status=code, ms=ms
                )
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", (extra or {}).get("Cache-Control", "no-store"))
        self.send_header("X-Content-Type-Options", "nosniff")
        tp = _traceparent()  # the request's trace id, so the page can tie a click to its request in the log
        if tp:
            self.send_header("traceparent", tp)
        for k, v in (extra or {}).items():
            if k != "Cache-Control":
                for one in (
                    v if isinstance(v, list) else [v]
                ):  # a list: the header once per value (Set-Cookie)
                    self.send_header(k, one)
        if getattr(
            self, "_frame_cors", False
        ):  # a sandboxed add-on page (origin "null") may read this answer
            self.send_header("Access-Control-Allow-Origin", "null")
            self.send_header("Vary", "Origin")
        if "Referrer-Policy" not in (extra or {}):
            self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", csp or DEFAULT_CSP)
        self.end_headers()
        # In slices: the socket timeout (10 s) bounds each send, not the whole body. One write of a big answer had
        # to finish within 10 s and was cut on a slow link while the header kept the full length (ORCH-580:
        # ERR_CONTENT_LENGTH_MISMATCH after the ticket was made).
        view = memoryview(body)
        for at in range(0, len(view), WRITE_SLICE):
            self.wfile.write(view[at : at + WRITE_SLICE])

    def _host_ok(self, path: str = "/") -> bool:
        """DNS-rebinding guard and the sign-in for reads. Any well-formed host name passes with this server's
        session cookie, or for the page shell alone (no data): after the sign-in it does not matter where the
        browser is. This computer's own name is no sign-in either (ORCH-481, owner 18 Nov): ticket files are
        private on disk, and any local user or process can reach 127.0.0.1, so every data read needs the cookie."""
        raw = (self.headers.get("Host") or "").strip().lower()
        host = raw.rsplit("]", 1)[0] + "]" if raw.startswith("[") else raw.split(":", 1)[0]
        local = host in ("127.0.0.1", "localhost", "[::1]") and not self._remote()
        if not local:
            try:
                from orch_ui.origin import any_host_ok
            except ImportError:
                return False
            if not any_host_ok(raw):
                return False
        # ORCH-3631: the page's own files (~90 per load) pass without a look at the sign-in store. That look (key
        # folder, its Windows rights, the session file read twice) cost 0.3-0.5 s per file on Windows: 5 s before
        # any content. They pass below anyway; the sign-in still guards the page itself and every data read.
        if not path.startswith(_PRIVATE_PREFIXES) and path.lower().endswith(STATIC_EXT):
            return True
        if (
            path == "/" + APP_MANIFEST
        ):  # ORCH-4388: a browser fetches it without the sign-in cookie; no data in it
            return True
        if local and path == "/ready" and self.nonce:
            # orch's start/stop check: answered only with a proof of the start secret, no data. Before the
            # sign-in: that look reads the key folders and imports more of orch, and a starting server is asked
            # again and again (ORCH-6518: beside the first build on a fresh Windows PC an answer waited in it)
            return True
        if self._signed_in() or getattr(self, "_frame", None) or self._frame_static(path):
            return True
        if (
            path == "/signin/door"
        ):  # ORCH-3035: only whether the password door is on (no data), for the login screen
            return True
        if path == relaylogin.BACK:  # ORCH-3033: the way back from the outside sign-in page (its own checks)
            return True
        if MCP_CLIENT.fullmatch(path):  # ORCH-4620: a sign-in server reads it; no data in it
            return True
        if MCP_RETURN.fullmatch(path):  # ORCH-4621: the browser comes from the provider, without our cookie
            return getattr(self, "command", "") == "GET"
        if local and path == "/api/session-state":
            return (
                True  # the sign-in chip's own state (signed in, view only, helper): no data, so it can say so
            )
        # a sandboxed ticket page's own files: its origin is opaque, so the browser sends no cookie with them
        # (a cross-site load an attacker's page can show but never read); the page document itself needs one
        px = PROXY.fullmatch(path)
        if px and PAGE_PATH.fullmatch(px.group(2) or ""):  # an unguessable key in the address
            return True
        kv = VIEW_KEYED.fullmatch(path)
        if kv and not ticketfiles.is_page(unquote(kv.group(4))) and self._view_key_ok(kv):
            # a ticket page's own files (never a page) by the unguessable key only a signed-in page was given
            # (browser headers anyone can forge prove nothing, also on this computer: ORCH-481)
            return True
        return path == "/" or (
            not path.startswith(_PRIVATE_PREFIXES) and path.lower().endswith((*STATIC_EXT, ".html"))
        )

    def _mcp_client(self, path: str) -> None:
        """This workspace's client description, only while it has an https name of its own."""
        try:
            from orch import mcpreturn
        except ImportError:  # an older orch
            doc = None
        else:
            doc = mcpreturn.document(self.root, path)
        if doc is None:
            return self._send(404, b"not found", "text/plain")
        extra = {"Cache-Control": "public, max-age=300"}
        return self._send(200, json.dumps(doc).encode(), "application/json", extra)

    def _mcp_return(self, path: str, query: str) -> None:
        """The browser comes back from an MCP server's sign-in to this workspace's https name (contracts/mcp-return.md):
        its answer goes to the sign-in that waits for it. Two fixed pages, nothing of the address in them."""
        try:
            from orch import mcpback

            took = mcpback.arrive(self.root, MCP_RETURN.fullmatch(path).group(1), query)
        except Exception:  # noqa: BLE001 - an older orch, no key folder: nothing waits here; never a trace with the query
            took = False
        code, page = (200, MCP_TAKEN) if took else (410, MCP_GONE)
        self._send(
            code, page, "text/html; charset=utf-8", {"Referrer-Policy": "no-referrer"}, csp=MCP_RETURN_CSP
        )

    def _signin_only(self) -> bool:
        """ORCH-3438: a browser that is not signed in gets the sign-in page alone (signin.html), never the dashboard's
        markup, menu or buttons with the sign-in laid over them a moment later. A server where nobody signs in (a
        stand-alone dashboard that reads files only) keeps the one page."""
        return getattr(self, "session", None) is not None and not self._signed_in()

    def _signin_tag(self) -> str:
        """What ties a ticket page's key to the shared page session, for a browser without a session record of its
        own (signed in before session records): Sign out everywhere changes it."""
        session = getattr(self, "session", None)
        return str(getattr(session, "cookie", "") or "") if session is not None else ""

    def _view_key(self, tid: str) -> str:
        """The key of a ticket's pages for this signed-in browser: tied to its own session record (ORCH-4976)."""
        sid = tokenlogin.own_sid(self)
        return ticketfiles.view_key_for(tid, sid) if sid else ticketfiles.view_key(tid, self._signin_tag())

    def _browser_tag(self) -> str:
        """A hash of the sign-in cookies this browser sent (ORCH-4621): an MCP sign-in is confirmed in the browser that
        started it. Empty without one."""
        names = []
        if getattr(self, "session", None) is not None:
            names.append(self.session.cookie_name(self._page_port()))
        with contextlib.suppress(Exception):  # a stand-alone dashboard without orch next to it
            from orch import dashlogin

            names.append(dashlogin.cookie_name(self.root))
        with contextlib.suppress(ImportError):  # only the core reads the cookie
            from orch.pagesession import browser_tag

            return browser_tag(self.headers, names)
        return ""

    def _view_key_ok(self, kv) -> bool:
        """The key fits this ticket and the browser it was given to is still signed in. Kept for this request only
        (it is asked twice; the look at the sign-in store is slow on Windows, ORCH-3631)."""
        tid, key = kv.group(1), kv.group(2)
        cache = self.__dict__.setdefault("_tok_cache", {})
        if ("view", tid, key) not in cache:
            sid = ticketfiles.view_key_sid(tid, key)
            cache["view", tid, key] = (
                tokenlogin.alive(self, sid) is not None
                if sid
                else ticketfiles.view_key_ok(tid, key, self._signin_tag())
            )
        return cache["view", tid, key]

    def _view_signin_redirect(self, path: str) -> str | None:
        """A person who opens a ticket page's link as a tab (not a frame) without a sign-in on this address (a link
        from another device, ORCH-3164) gets the dashboard's own sign-in, which comes back to that ticket."""
        m = re.match(r"/view/(t_[a-z0-9]{6,16})/", path)
        if not m:
            return None
        dest = self.headers.get("Sec-Fetch-Dest")
        if dest is not None:
            tab = dest == "document"
        else:
            tab = "text/html" in (self.headers.get("Accept") or "")
        return f"/#ticket/{m.group(1)}" if tab else None

    def _refuse_host(self, path: str = ""):
        """The answer when _host_ok says no. A well-formed host name (a proxy, another computer) only lacks the
        sign-in: 401 with the sign-in words, so the page can say so. A malformed Host is 421 (misdirected)."""
        try:
            from orch.pagesession import SIGNIN_MSG
            from orch_ui.origin import any_host_ok
        except ImportError:
            return self._send(421, b"misdirected request", "text/plain")
        if not any_host_ok((self.headers.get("Host") or "").strip()):
            return self._send(421, b"misdirected request", "text/plain")
        back = self._view_signin_redirect(path)
        if back:  # the sign-in screen of this dashboard, then the ticket: works on any device
            return self._send(302, b"", "text/plain", {"Location": back, "Cache-Control": "no-store"})
        return self._send(
            401,
            SIGNIN_MSG.encode(),  # always the plain words: no sign-in, no hint about the session (review L5)
            "text/plain; charset=utf-8",
            {"WWW-Authenticate": 'OrchPage realm="orch"', "Cache-Control": "no-store"},
        )

    def _remote(self) -> bool:
        """This request came in on the port for other computers (remote listening, opt-in). There a name of
        this computer in Host proves nothing (any computer can send it), so nothing is trusted for it."""
        return bool(getattr(getattr(self, "server", None), "remote", False))

    def _page_port(self) -> int:
        """The port the session belongs to (cookie name, kept session): the loopback port, also for a request
        on the port for other computers, so one sign-in counts on both."""
        return getattr(self.server, "page_port", None) or self.server.server_address[1]

    def _signed_in(self) -> bool:
        """This server's session cookie (no page secret needed): enough to READ under any host name, this
        computer's own name too; without it no data is read (ORCH-481). Or the
        cookie of a token login (ORCH-1035), on any server, whoever started it."""
        if tokenlogin.current(self, need_page=False):
            return True
        if getattr(self, "session", None) is None:  # a server without a page session: nobody signs in
            return False
        return self.session.cookie_ok(self.headers, self._page_port())

    def _sign_in_watch(self) -> Callable[[], bool]:
        """For a stream that stays open: a question "has the sign-in it was opened with ended?" it asks again and
        again. The answer of _signed_in() is kept for the whole request, which here goes on for hours (ORCH-6113), so
        a session record is looked up anew: this one only (another device or person keeps theirs), at most once a
        second, and without counting as a use of the sign-in."""
        tok = None if self._frame else tokenlogin.current(self, need_page=False)
        asked, over = 0.0, False

        def signed_out() -> bool:
            nonlocal asked, over
            if tok is None:
                return not (self._frame or self._signed_in())
            if not over and time.monotonic() - asked >= 1:
                asked, over = time.monotonic(), tokenlogin.alive(self, tok["sid"]) is None
            return over

        return signed_out

    def _can_act(self) -> bool:
        """The person's session (cookie + page secret), wherever the browser is; or a frame pass that may act,
        already checked for this request's add-on (_frame_begin)."""
        frame = getattr(self, "_frame", None)
        if frame is not None:
            # a token login's add-on frame: only as its picked profile
            if getattr(self, "_frame_owner", None):
                person = getattr(self, "_frame_person", None)
                if not person:
                    return False
                actions.REQUEST_PERSON.set(person)
            return frame[1]
        if self._launch_session():
            return True
        # a token login (ORCH-1035) acts only with a picked profile, and then as that profile (this request's thread)
        person = tokenlogin.label_of(self, tokenlogin.current(self, need_page=True))
        if person is None:
            return False
        actions.REQUEST_PERSON.set(person)
        return True

    def _owner_session(self) -> bool:
        """The sign-in link's session, or the workspace owner's own password or remote sign-in (ORCH-4350,
        tokenlogin.is_owner: from the session record, never the request). Never an add-on page's pass."""
        if getattr(self, "_frame", None) is not None:
            return False
        if self._launch_session():
            return True
        return tokenlogin.is_owner(self, tokenlogin.current(self, need_page=True))

    def _other_person(self) -> bool:
        """This request comes from a person signed in under their own name who is not the owner (ORCH-4980): the
        cookie alone says so, with or without the page key. An add-on page's pass speaks for who asked for it."""
        if getattr(self, "_frame", None) is not None:
            return bool(getattr(self, "_frame_owner", None)) and not tokenlogin.is_owner(
                self, getattr(self, "_frame_tok", None)
            )
        if self._launch_session():
            return False
        tok = tokenlogin.current(self, need_page=False)
        return tok is not None and not tokenlogin.is_owner(self, tok)

    def _type_refused(self) -> bool:
        """Typing into a helper's screen or answering its prompt is the owner's (ORCH-4980). True: refused, sent."""
        if not self._other_person():
            return False
        self._send(403, actions.TYPE_OWNER_ONLY.encode(), "text/plain; charset=utf-8")
        return True

    def _launch_session(self) -> bool:
        """The sign-in link's session (not a password or remote sign-in)."""
        if getattr(self, "session", None) is None:
            return False
        return self.session.can_act(self.headers, self._page_port())

    def _vouch_person(self, addon: str) -> bool:
        """May the dashboard vouch to an add-on's own page server that the person sent this (VOUCH_HEADER)? The
        sign-in link's session or its frame pass; and for the add-ons in OWNER_VOUCH only (Personal, the owner's
        own notes and mail), the owner's own password or remote sign-in or its frame pass (ORCH-3948). The vouch
        carries no name, so it speaks only for the owner: another person's sign-in gets the read vouch."""
        frame = getattr(self, "_frame", None)
        if frame is not None:
            if not frame[1]:
                return False
            if not getattr(self, "_frame_owner", None):
                return True
            return self._owner_page(addon) and tokenlogin.is_owner(self, getattr(self, "_frame_tok", None))
        if self._launch_session():
            return True
        return self._owner_page(addon) and tokenlogin.is_owner(self, tokenlogin.current(self, need_page=True))

    def _owner_page(self, addon: str) -> bool:
        return addon in OWNER_VOUCH and self._shipped(addon)

    def _pass_tag(self) -> str:
        return framepass.pass_tag(
            getattr(self, "session", None), self.headers.get("Host") or "", self._remote()
        )

    def _frame_begin(self, path: str, query: str = "") -> None:
        """Per request (a connection can carry several): the frame pass this request carries, checked for its
        path. `_frame` = (add-on, may act) or None. The pass comes only as X-Orch-Frame; the read-only file pass
        only as the `orch-frame` query value of a GET under its add-on. One that is sent but not valid (expired,
        another add-on or call, another sign-in or address) answers 401 readable by the frame, so the page asks
        the dashboard for new ones."""
        self._frame, self._frame_cors, self._frame_bad = None, False, False
        # per request, as the frame pass above (ORCH-1035): the token login and the profile of THIS request only
        self._frame_owner = self._frame_person = self._frame_tok = None
        self.__dict__.pop("_tok_cache", None)
        actions.REQUEST_PERSON.set(None)
        actions.REQUEST_OWNER.set(False)
        actions.REQUEST_SESSION.set("")
        header = self.headers.get(framepass.FRAME_HEADER)
        file = None
        if header is None and query and framepass.FRAME_PARAM in parse_qs(query, keep_blank_values=True):
            file = (parse_qs(query, keep_blank_values=True).get(framepass.FRAME_PARAM) or [None])[0]
            if getattr(self, "command", "") != "GET" or file is None:
                self._frame_bad = True
                return
        if header is None and file is None:
            return
        passes = getattr(getattr(self, "server", None), "frame_passes", None)
        hit = None
        session = getattr(self, "session", None)
        if passes is not None and session is not None and getattr(session, "revoked", False):
            passes.clear()  # a revoked sign-in drops every pass (review L2)
        # the pass comes from a sandboxed page's fetch, which always says Origin "null" (a script outside a browser
        # that has a pass still needs it); a picture or file address with the file pass sends no Origin (review M1)
        origin_ok = (
            self.headers.get("Origin") == "null"
            if header is not None
            else self.headers.get("Origin") in (None, "null")
        )
        if passes is not None and origin_ok:
            hit = passes.check(
                header if header is not None else file,
                self._pass_tag(),
                "header" if header is not None else "file",
            )
        px = PROXY.fullmatch(path)
        if hit and px and px.group(1) == hit[0]:
            # the file pass reads only file and picture addresses (review L9), the pass all of its add-on
            ok = header is not None or bool(framepass.FILE_PATH.fullmatch(px.group(2) or ""))
        elif hit and not px and header is not None:
            ok = path in framepass.FRAME_ROOT.get(hit[0], ())
        else:
            ok = False
        if ok and passes is not None:  # a pass minted for a token login lives only as long as that login
            owner = passes.owner(header if header is not None else file)
            self._frame_owner = owner
            if owner:
                alive = tokenlogin.alive(self, owner)
                ok = alive is not None
                self._frame_tok = alive
                self._frame_person = tokenlogin.label_of(self, alive) if alive else None
        if ok:
            self._frame, self._frame_cors = hit, True
        else:
            self._frame_bad = True
            self._frame_cors = self.headers.get("Origin") == "null"

    def _frame_refused(self):
        from orch.pagesession import SIGNIN_MSG

        return self._send(401, SIGNIN_MSG.encode(), "text/plain; charset=utf-8")

    def _frame_static(self, path: str) -> bool:
        """The code of a page orch ships (script, style, font, picture under its /kit/ and /web/), loaded by that
        page in its sandboxed frame: an opaque origin sends no cookie. Program files only, no data. A browser
        sends no Sec-Fetch headers to a plain-http address of another computer: then the path alone decides."""
        px = PROXY.fullmatch(path)
        rest = (px.group(2) or "") if px else ""
        dest = self.headers.get("Sec-Fetch-Dest")
        return bool(
            px
            and getattr(self, "command", "") == "GET"
            and (dest is None or dest in FRAME_DEST)
            and rest.startswith(FRAME_CODE_DIRS)
            and rest.lower().endswith(STATIC_EXT)
            and ".." not in rest
            and "//" not in rest
            and self._shipped(px.group(1))
        )

    def _frame_pass_post(self):
        """POST /api/frame-pass {"addon": name}: the dashboard page asks for a pass for the shipped add-on page
        it is about to show. Only the dashboard page itself (same origin, never a frame) and only after the sign-in:
        with the page secret a pass that acts, with the session cookie alone a read-only one."""
        if getattr(self, "_frame", None) or self._frame_bad or self.headers.get(framepass.FRAME_HEADER):
            return self._send(403, b"forbidden", "text/plain")
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        try:
            n = int(self.headers.get("Content-Length") or "")
            body = json.loads(self.rfile.read(n)) if 0 < n <= 200 else None
            name = body.get("addon") if isinstance(body, dict) else None
            if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{1,31}", name):
                raise ValueError
        except (ValueError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        session = getattr(self, "session", None)
        act = session is not None and session.can_act(self.headers, self._page_port())
        owner = None
        if (
            not act
        ):  # a token login (ORCH-1035): the pass acts once a profile is picked, and ends with the session
            tok = tokenlogin.current(self, need_page=True)
            if tok:
                owner = tok["sid"]
                act = tokenlogin.label_of(self, tok) is not None
        if not (act or self._signed_in()):  # this computer's own address is no sign-in (ORCH-481)
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if not any(
            a["name"] == name and a.get("shipped") is True and a.get("page")
            for a in load_addons(self.root, self.orch_bin)
        ):
            return self._send(404, b"not found", "text/plain")
        passes = getattr(self.server, "frame_passes", None)
        if passes is None:
            return self._send(503, b"Try again in a moment.", "text/plain")
        header, file = passes.issue(name, act, self._pass_tag(), owner, who=tokenlogin.own_sid(self) or "")
        self._send(
            200,
            json.dumps({"pass": header, "file": file, "act": act, "life": framepass.LIFE}).encode(),
            "application/json",
        )

    def do_OPTIONS(self):
        """The preflight of a sandboxed add-on page's call (origin "null", the X-Orch-Frame header). It carries
        no pass; the call itself is checked. Anything else: not allowed."""
        self._trace()
        self._frame, self._frame_cors, self._frame_bad = None, False, False
        path = self.path.split("?", 1)[0]
        px = PROXY.fullmatch(path)
        asked = {
            h.strip().lower()
            for h in (self.headers.get("access-control-request-headers") or "").split(",")
            if h.strip()
        }
        try:
            from orch_ui.origin import any_host_ok
        except ImportError:
            return self._refuse()
        if (
            self.headers.get("Origin") != "null"
            or self.headers.get("access-control-request-method") not in ("GET", "POST")
            or "x-orch-frame" not in asked
            or not asked <= {"x-orch-frame", "content-type", "x-orch-op"}
            or not any_host_ok((self.headers.get("Host") or "").strip())
            or not ((px and self._shipped(px.group(1))) or (not px and path in framepass.ALL_ROOT_PATHS))
        ):
            return self._refuse()
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "null")
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", "X-Orch-Frame, Content-Type, X-Orch-Op")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _shipped(self, name: str) -> bool:
        """True only for an add-on `orch addon list` says is shipped with orch; anything else, or unknown, is not."""
        return any(
            a["name"] == name and a.get("shipped") is True for a in load_addons(self.root, self.orch_bin)
        )

    def _upstream_port(self, name: str) -> int | None:
        """The local port of a running add-on that declares a [page]: both facts come from orch's own add-on data."""
        hit = _PORTS.get((str(self.root), name))
        # a found port is kept (a move is noticed by the failed connection in _proxy); "not running" is looked at again soon
        stamp = _services_stamp()
        if hit and time.monotonic() - hit[0] < (
            PORT_KEEP if hit[1] and stamp is not None and hit[2] == stamp else 3
        ):
            return hit[1]
        port = None
        pages = {a["name"] for a in load_addons(self.root, self.orch_bin) if a.get("page")}
        if name in pages:
            now = time.monotonic()
            for svc in load_services(self.root, self.orch_bin):
                m = LOCAL.fullmatch(str(svc.get("url") or ""))
                if (
                    svc.get("running") is True
                    and m
                    and 0 < int(m.group(1)) < 65536
                    and svc.get("addon") in pages
                ):
                    if svc["addon"] == name:
                        port = int(m.group(1))
                    elif stamp is not None:
                        # the same look found the other pages' ports: the next page opened does not ask orch
                        # again (ORCH-2288: about a second per add-on on a first open)
                        _PORTS[(str(self.root), svc["addon"])] = (now, int(m.group(1)), stamp)
        _PORTS[(str(self.root), name)] = (time.monotonic(), port, stamp)
        return port

    def _opening_page(self, method: str) -> bool:
        """The browser opens an add-on page in its frame (not a script, picture or data call of that page)."""
        return method == "GET" and self.headers.get("Sec-Fetch-Dest") in ("iframe", "document")

    def _not_up(self, method: str, name: str):
        """No running service for this add-on page. While the add-on is on here and has a page (its service is
        restarting after an add-on was added or removed in Settings, ORCH-1055) the frame gets a page that loads
        itself again in a moment instead of a lasting "not found"; anything else stays 404."""
        if self._opening_page(method) and any(
            a["name"] == name and a.get("page") for a in load_addons(self.root, self.orch_bin)
        ):
            return self._send_starting()
        return self._send(404, b"not found", "text/plain")

    def _send_starting(self):
        """503 with the starting page (STARTING_PAGE): the dashboard page opens the frame again in a moment."""
        return self._send(
            503,
            STARTING_PAGE,
            "text/html; charset=utf-8",
            {"Retry-After": str(STARTING_RETRY)},
            csp=STARTING_CSP,
        )

    def _proxy(self, method: str, name: str, rest: str, query: str, cross: bool = False):
        """Show an add-on's page under this server's address. The dashboard's own fence has already passed; the
        add-on's server runs its own fence on the request we forward (its Host, and for a POST its own Origin)."""
        port = self._upstream_port(name)
        if ".." in rest or "//" in rest:
            return self._send(404, b"not found", "text/plain")
        if port is None:
            return self._not_up(method, name)
        if query:  # the file pass is the dashboard's: the add-on never sees it, however its name is written
            query = "&".join(
                q for q in query.split("&") if unquote_plus(q.split("=", 1)[0]) != framepass.FRAME_PARAM
            )
        up = {"Host": f"127.0.0.1:{port}", "X-Forwarded-Prefix": f"/addon/{name}"}
        # the person signed in here: vouch for them to the add-on's own page server (_vouch_person: the sign-in
        # link, or for Personal the owner's own password or remote sign-in, ORCH-3948)
        if self._vouch_person(name) or (method == "POST" and name in ACT_VOUCH and self._shipped(name)):
            from orch.pagesession import VOUCH_HEADER, vouch_key

            key = vouch_key(self.root, create=True)
            if key:
                up[VOUCH_HEADER] = key
        elif self._signed_in() or getattr(self, "_frame", None):  # signed in to read only: vouch for the read
            from orch.pagesession import READ_VOUCH_HEADER, read_vouch_key

            key = read_vouch_key(self.root, create=True)
            if key:
                up[READ_VOUCH_HEADER] = key
        body = None
        if method == "POST":
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self._refuse_type()
            try:
                n = int(self.headers.get("Content-Length") or "")
                if not 0 < n <= PROXY_BODY:
                    raise ValueError
                body = self.rfile.read(n)
            except (ValueError, OSError):
                return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
            # The dashboard's own fence (or the add-on page's frame pass) already passed: it speaks for the request
            # to the add-on as its own page would, with the add-on's origin and a same-origin fetch. An add-on that
            # refuses a POST without Sec-Fetch-Site (Insights) would otherwise refuse every action from the dashboard.
            up.update(
                {
                    "Origin": f"http://127.0.0.1:{port}",
                    "Content-Type": "application/json",
                    "Sec-Fetch-Site": "same-origin",
                }
            )
        for attempt in (0, 1):
            try:
                conn = HTTPConnection("127.0.0.1", port, timeout=20)
                try:  # closed on every path, a failed read too (ORCH-3709)
                    conn.request(
                        method, (rest or "/") + (("?" + query) if query else ""), body=body, headers=up
                    )
                    r = conn.getresponse()
                    data = r.read(PROXY_MAX_REPLY + 1)
                    ctype, rev = (
                        r.getheader("Content-Type") or "application/octet-stream",
                        r.getheader("X-Revision"),
                    )
                    page_csp = r.getheader("Content-Security-Policy")
                    where = r.getheader("Location")
                    encoded = r.getheader("Content-Encoding")
                finally:
                    conn.close()
                break
            except (OSError, ValueError):
                moved = _PORTS.pop((str(self.root), name), None)
                if attempt or method != "GET" or moved is None:
                    if self._opening_page(
                        method
                    ):  # restarting right now (an add-on add/remove): try again soon
                        return self._send_starting()
                    return self._send(502, b"That page is not answering.", "text/plain; charset=utf-8")
                port = self._upstream_port(name)  # the add-on may have restarted on another port: look once
                if port is None:
                    return self._not_up(method, name)
                up["Host"] = f"127.0.0.1:{port}"
        if len(data) > PROXY_MAX_REPLY:
            return self._send(502, b"That page is too large.", "text/plain; charset=utf-8")
        extra = {"X-Revision": rev} if rev else {}
        if encoded and encoded.lower() != "identity":  # packed by the add-on: the browser must be told
            extra.update({"Content-Encoding": encoded, "Vary": "Accept-Encoding"})
        moved_to = _proxy_location(where, name, port) if 300 <= r.status < 400 else None
        if moved_to:  # an add-on's redirect keeps its place, under this server's address (ORCH-3709)
            extra["Location"] = moved_to
        if method == "GET" and PAGE_PATH.fullmatch(rest) and _sandboxed(page_csp):
            extra["Cross-Origin-Resource-Policy"] = "cross-origin"
            return self._send(r.status, data, ctype, extra, csp=page_csp)
        if cross:
            return self._send(403, b"forbidden", "text/plain")
        # Every add-on page gets an opaque origin. One orch did not ship: no pass, so it cannot call this server's
        # /api/act or hand-off confirm (the fence refuses an origin of "null"; SameSite withholds the cookie). One
        # orch ships: sandboxed as well, it acts only with the frame pass for that add-on (ORCH-186).
        csp = proxy_csp((self.headers.get("Host") or "").strip())
        csp += "; " + SHIPPED_SANDBOX if self._shipped(name) else "; sandbox allow-scripts"
        if self._shipped(name) and rest.lower().startswith(("/api/", "/page/")):
            # a file, picture or answer of a shipped add-on is never a page that runs: whatever its content (an
            # agent's SVG or HTML), no script runs in it, so nothing in it can use a pass (ORCH-186 review H1)
            csp = FILE_CSP
        extra["Referrer-Policy"] = "no-referrer"  # a picture or file address may carry the frame pass
        static = method == "GET" and r.status == 200 and rest.lower().endswith(STATIC_EXT)
        if static:
            extra = {**extra, "Cache-Control": "private, max-age=60"}
        if method == "GET" and r.status == 200:
            # only a fixed file is tagged: an answer under /api/ or /page/ depends on who asks and when
            fixed = static and not rest.lower().startswith(("/api/", "/page/"))
            data, extra, unchanged = self._packed(data, ctype, extra, fixed)
            if unchanged:
                return self._send(304, b"", ctype, extra, csp=csp)
        self._send(r.status, data, ctype, extra or None, csp=csp)

    def _packed(self, data: bytes, ctype: str, extra: dict, fixed: bool):
        """(body, headers, unchanged) of an add-on's answer, sent on as the dashboard sends its own (ORCH-4802:
        the add-ons' files went raw, 1.8 MB for the Files page): text compressed when the browser takes it, and a
        fixed file tagged by its content, so asking again after its minute gets "unchanged" instead of the file.
        Left as it is: pictures, fonts and other packed files, an event stream, an answer the add-on packed
        itself, and a request for a part."""
        kind = ctype.split(";")[0].strip().lower()
        text = kind.startswith(GZIP_TYPES + ("application/javascript",)) and kind != "text/event-stream"
        if (
            text
        ):  # also when this answer goes plain: a cache must not hand it to the next asker as the only one
            extra = {**extra, "Vary": "Accept-Encoding"}
        pack = (
            text
            and len(data) > GZIP_MIN
            and "Content-Encoding" not in extra
            and not self.headers.get("Range")
            and _accepts_gzip(self.headers.get("Accept-Encoding"))
        )
        tag = content_tag(data) if fixed else ""
        if fixed:
            extra = {**extra, "ETag": f'"{tag}-gz"' if pack else f'"{tag}"'}
            asked = {t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")}
            if "*" in asked or extra["ETag"] in asked:
                return b"", extra, True
        if pack:
            import gzip

            # a file once per content, an answer (it changes) each time, quickly and without filling that store
            data = _gzipped(tag, data) if fixed else gzip.compress(data, 3)
            extra = {**extra, "Content-Encoding": "gzip"}
        return data, extra, False

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return False
        if origin is None:
            return True
        host = (self.headers.get("Host") or "").strip().lower()
        return origin.lower() in (f"http://{host}", f"https://{host}")

    @_timed
    def do_GET(self):
        self._t_in = time.perf_counter()  # the speed chip's ping says how long this request was in here
        self._trace()
        path, _, query = self.path.partition("?")
        self._frame_begin(path, query)
        if path.startswith("/go/"):  # the retired bookmark (ORCH-3034): the sign-in page, with a note
            return self._retired_bookmark()
        if self._frame_bad:
            return self._frame_refused()
        if not self._host_ok(path):  # DNS rebinding guard
            return self._refuse_host(path)
        if path == "/" and selfupdate.answer(self):
            return
        if path == "/session/me":
            return tokenlogin.me_get(self)
        if path == "/session/list":  # Settings > Sign-in: the signed-in devices (ORCH-3032)
            return tokenlogin.list_get(self)
        if path == "/signin/people":  # Settings > Sign-in: who signs in with a password (ORCH-3035)
            return pwlogin.people_get(self)
        if path == "/signin/door":  # the login screen: is the password door on (ORCH-3035)
            return pwlogin.door_get(self)
        if path == relaylogin.BACK:  # back from the outside sign-in page (ORCH-3033)
            return relaylogin.back_get(self, query)
        if MCP_CLIENT.fullmatch(path):  # how an MCP sign-in server knows orch (contracts/mcp-return.md)
            return self._mcp_client(path)
        if MCP_RETURN.fullmatch(path):  # the way back of an MCP sign-in
            return self._mcp_return(path, query)
        px = PROXY.fullmatch(path)
        if (
            px
        ):  # an add-on's page inside this app: same-site requests only (a frame of ours sends same-origin)
            cross = self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none")
            if cross and (
                self._frame or self._frame_static(path)
            ):  # a sandboxed page of ours: its pass or code
                cross = False
            if cross and not PAGE_PATH.fullmatch(px.group(2) or ""):
                return self._send(403, b"forbidden", "text/plain")
            return self._proxy("GET", px.group(1), px.group(2) or "/", query, cross)
        kv = VIEW_KEYED.fullmatch(path)
        pv = re.fullmatch(r"/view/(t_[a-z0-9]{6,16})/(artifacts|evidence|files)/(.+)", path)
        if (
            kv or pv
        ):  # a ticket's web page and its own assets, only ever inside a sandboxed frame (no cookie, no /api)
            tid, kind, rest = (kv.group(1), kv.group(3), kv.group(4)) if kv else pv.groups()
            name = unquote(rest)  # decoded once: every check sees the name that is read (ORCH-4976)
            if kv and not self._view_key_ok(kv):
                return self._send(404, b"not found", "text/plain")
            site = self.headers.get("Sec-Fetch-Site")
            if site not in (None, "same-origin", "none"):
                # The page itself and anything a script fetches must come from this app. Only a sandboxed page's own
                # stylesheet, script, picture, font or media arrives as cross-site (its origin is opaque).
                dest = self.headers.get("Sec-Fetch-Dest")
                if dest not in ticketfiles.PAGE_SUBRESOURCE_DEST or ticketfiles.is_page(name):
                    return self._send(403, b"forbidden", "text/plain")
            if (
                not kv
            ):  # signed in (checked above): on to the address with the key, so the page's own files load
                where = f"/view/{tid}/k/{self._view_key(tid)}/{kind}/{rest}" + (f"?{query}" if query else "")
                return self._send(
                    302, b"", "text/plain", {"Location": where, "Referrer-Policy": "no-referrer"}
                )
            code, body, ctype, extra = ticketfiles.read_page(self.root, tid, kind, name)
            return self._send(code, body, ctype, extra, csp=ticketfiles.PAGE_CSP)
        if path.startswith("/api/") and not (
            self._frame or self._same_origin()
        ):  # no foreign page triggers pulls
            return self._send(403, b"forbidden", "text/plain")
        if path.startswith("/api/") and selfupdate.answer_data(self):  # new page, old server (ORCH-3967)
            return
        if (
            path == "/ready" and self.nonce
        ):  # challenge-response for start/stop; the nonce itself is never sent
            c = self.path.partition("?c=")[2]
            if not re.fullmatch(r"[0-9a-f]{32,64}", c):
                return self._send(404, b"not found", "text/plain")
            m = hmac.new(self.nonce.encode(), c.encode(), hashlib.sha256).hexdigest()
            return self._send(200, json.dumps({"pid": os.getpid(), "mac": m}).encode(), "application/json")
        if path == PING_PATH:  # the speed chip (ORCH-3592): a tiny answer, its time in here as Server-Timing
            return self._send(
                200,
                b'{"ok":true}',
                "application/json",
                {"Server-Timing": ping_timing(self._t_in, time.perf_counter())},
            )
        if (
            path == "/api/update-info"
        ):  # versions + what changed: same-origin only (checked above), no secrets
            from . import update

            again = (parse_qs(query).get("again") or [""])[0] == "1"  # Check again: ask the source now
            return self._send(200, json.dumps(update.update_info(again)).encode(), "application/json")
        if (
            path == "/api/session-state"
        ):  # this browser: signed in, view only, or started by a helper (no secrets)
            # a browser that may act is signed in, however the dashboard was started (a token, password or outside
            # sign-in acts without the start's page session, ORCH-3033); the rest is view only, or a helper's page
            session = getattr(self, "session", None)
            if self._can_act():
                st = "signed-in"
            elif session is None or not session.active:
                st = "helper"
            else:
                st = "view-only"
            return self._send(
                200, json.dumps({"state": st}).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        if path == "/api/companion":  # orch Companion's newest release (version and download): no secrets
            from . import update

            return self._send(200, json.dumps(update.companion_download()).encode(), "application/json")
        if path == "/api/tool-updates":  # the tools' versions and notes: same-origin only, no secrets
            from . import update

            fresh = (parse_qs(query).get("refresh") or [""])[0] == "1"
            return self._send(
                200, json.dumps(update.tool_updates(self.root, refresh=fresh)).encode(), "application/json"
            )
        if path == "/api/release":  # a finished ticket: is its merged change in the installed release?
            from . import update

            tid = (parse_qs(query).get("ticket") or [""])[0]
            return self._send(
                200, json.dumps(update.ticket_release(self.root, tid)).encode(), "application/json"
            )
        if (
            path == "/api/addon-job"
        ):  # the add-on job of this machine (ORCH-1739), before and after the restart
            job = actions.addon_job(self.root)
            hdr = {"X-Orch-Boot": self.server.act_ids.boot, "Cache-Control": "no-store"}
            return self._send(200, json.dumps({"job": job}).encode(), "application/json", hdr)
        if path == "/api/update-status":  # only a page with a session (a finished result is read once)
            from . import update

            st = update.update_status(self.root) if self._can_act() else None
            return self._send(200, json.dumps(st or {}).encode(), "application/json")
        if path == "/api/term":  # the live helper session's screen (read only; typing is POST /api/term/keys)
            if not (self._frame or self._same_origin()):
                return self._send(403, b"forbidden", "text/plain")
            from . import termsession

            tid = parse_qs(self.path.partition("?")[2]).get("ticket", [""])[0]
            snap = termsession.snapshot(self.root, self.orch_bin, tid)
            snap["typing_allowed"] = _typing_allowed(self.root) and not self._other_person()
            return self._send(
                200, json.dumps(snap).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        if path == "/api/term/confirm":  # the helper's confirm prompt for the OK card (ORCH-2197)
            if not (self._frame or self._same_origin()):
                return self._send(403, b"forbidden", "text/plain")
            if not (self._frame or self._signed_in()):  # what the helper's screen shows: the sign-in, always
                from orch.pagesession import SIGNIN_MSG

                return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
            from . import termsession

            tid = parse_qs(self.path.partition("?")[2]).get("ticket", [""])[0]
            prompt = termsession.confirm(self.root, self.orch_bin, tid)
            return self._send(
                200,
                json.dumps({"prompt": prompt}).encode(),
                "application/json",
                {"Cache-Control": "no-store"},
            )
        if (
            path == "/api/term/stream"
        ):  # the terminal bridge (ORCH-743): the real screen, live, wherever the person is signed in
            if not (self._frame or self._same_origin()):
                return self._send(403, b"forbidden", "text/plain")
            if not (self._frame or self._signed_in()):  # a helper's screen or a shell: the sign-in, always
                from orch.pagesession import SIGNIN_MSG

                return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
            return self._term_stream(query)
        if path in (
            "/api/browse/stream",
            "/api/browse/state",
            "/api/browse/list",
            "/api/browse/sites",
            "/api/browse/signins",
        ):  # the browser's live view (ORCH-1493); the allowed sites (O-21); the signed-in sites (ORCH-4537)
            if not (self._frame or self._same_origin()):
                return self._send(403, b"forbidden", "text/plain")
            if not (self._frame or self._signed_in()):  # someone's browser: the sign-in, always
                from orch.pagesession import SIGNIN_MSG

                return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
            if path == "/api/browse/state":
                from . import browseview

                tid = (parse_qs(query).get("ticket") or [""])[0]
                body = json.dumps(browseview.state(self.root, tid)).encode()
                return self._send(200, body, "application/json", {"Cache-Control": "no-store"})
            if (
                path == "/api/browse/list"
            ):  # every ticket's browser: the Browser page and the previews (ORCH-1494)
                from . import browseview

                doc = browseview.listing(self.root)
                if not self._frame and not self._other_person():  # the owner's own sites (ORCH-4536)
                    from . import screenview

                    if screen := screenview.state(self.root):
                        doc["screen"] = screen
                body = json.dumps(doc).encode()
                return self._send(200, body, "application/json", {"Cache-Control": "no-store"})
            if path == "/api/browse/signins":  # where the person is signed in: the owner's alone
                if self._frame or self._other_person():
                    return self._send(403, b"forbidden", "text/plain")
                from . import browseview

                body = json.dumps(browseview.signins(self.root)).encode()
                return self._send(200, body, "application/json", {"Cache-Control": "no-store"})
            if (
                path == "/api/browse/sites"
            ):  # which sites may open: the workspace's list and each ticket's own
                if self._frame:  # an add-on page never reads the person's lists
                    return self._send(403, b"forbidden", "text/plain")
                from . import browseview

                body = json.dumps(browseview.sites(self.root)).encode()
                return self._send(200, body, "application/json", {"Cache-Control": "no-store"})
            return self._browse_stream(query)
        if path == "/api/browse/screen/stream":
            return self._browse_screen_stream()
        if path == "/api/sessions":  # every session for the live page (ORCH-359): built from the cached state
            if not (self._frame or self._same_origin()):
                return self._send(403, b"forbidden", "text/plain")
            from . import sessions

            try:
                n = int((parse_qs(query).get("lines") or [sessions.LINES])[0])
            except ValueError:
                n = sessions.LINES
            state, age = self.server.state_cache.get()
            body = sessions.answer(self.root, self.orch_bin, state, age, n)
            # An idle page asked for the same ~22 KB list every 3 s. The tag is taken over the list as a person
            # sees it (clock, state age and second counters left out; counters in whole minutes), so an
            # unchanged list answers 304 with no body.
            stable = {k: v for k, v in body.items() if k not in ("now", "age_ms")}
            stable["sessions"] = [
                {k: (v // 60 if k.endswith("_seconds") and isinstance(v, int) else v) for k, v in x.items()}
                for x in body["sessions"]
            ]
            return self._send_json_tagged(
                json.dumps(body).encode(), json.dumps(stable, sort_keys=True).encode()
            )
        if path == "/api/events":
            return self._events()
        if path == "/api/chat/words":  # the Chat helper's words while it writes them (ORCH-7021)
            return self._chat_words()
        if path == "/api/activity":  # the workspace's activity since a time, and live (ORCH-4231)
            return self._activity(query)
        if path == "/api/ref-file":
            q = parse_qs(query)
            if "evidence" in q:  # the current file behind a task's evidence copy (ORCH-1874)
                code, body, ctype = reffiles.read_source(
                    self.root, (q.get("ticket") or [""])[0], (q.get("evidence") or [""])[0]
                )
            else:
                code, body, ctype = reffiles.read(
                    self.root, (q.get("ticket") or [""])[0], (q.get("n") or [""])[0]
                )
            return self._send(
                code, body, ctype, {"Content-Disposition": "inline"}, csp="default-src 'none'; sandbox"
            )
        # the Documentation page: every page and this workspace's live facts (no secrets)
        if path == "/api/docs":
            from . import docspage

            # two settings and a count: the copy the dashboard holds is enough, never a wait for a new build of
            # every ticket (ORCH-3584: the page took 14.6 s after a quiet spell); the first build is waited for
            cache = self.server.state_cache
            state = getattr(cache, "state", None)
            if not isinstance(state, dict):
                state, _age = cache.get()
            return self._send(200, json.dumps(docspage.build(self.root, state)).encode(), "application/json")
        if path == "/api/links":
            return self._send(
                200, json.dumps(load_links(self.root, self.orch_bin)).encode(), "application/json"
            )
        if path == "/api/app-env":  # a published app's own variables (ORCH-2590): names only, never a value
            from .data import load_app_env

            name = (parse_qs(query).get("name") or [""])[0]
            return self._send(
                200, json.dumps(load_app_env(self.root, self.orch_bin, name)).encode(), "application/json"
            )
        m_ticket = re.fullmatch(r"/api/ticket/([A-Za-z0-9_-]{1,40})", path)
        if (
            m_ticket
        ):  # one whole ticket (ORCH-522): a cut-short live row or a finished ticket not in the live state
            from .data import broken_ticket, read_ticket, ticket_id

            ref = m_ticket.group(1)
            held = getattr(self.server, "state_cache", None)
            held = held.state if held is not None else None  # the stored copy as it is; never starts a build
            rows = (held or {}).get("tickets") or []
            live = next(
                (
                    x
                    for x in rows
                    if isinstance(x, dict)
                    and (x.get("id") == ref or str(x.get("key") or "").upper() == ref.upper())
                ),
                None,
            )
            tid = live["id"] if live else ticket_id(self.root, self.orch_bin, ref)
            t = read_ticket(self.root, self.orch_bin, tid, live) if tid else None
            if t is None:
                # 200 with no ticket, not 404: a 404 is a console error in the page, and a bad address on the
                # ticket page is an ordinary "not found" there, not a failure
                # (ORCH-5108: with the reason when its file is broken)
                why = broken_ticket(self.root, ref)
                gone = json.dumps({"ticket": None, **({"broken": why} if why else {})}, separators=(",", ":"))
                return self._send(200, gone.encode(), "application/json", {"Cache-Control": "no-store"})
            body = json.dumps({"ticket": t}).encode()
            hdr = {"Cache-Control": "no-store"}
            if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                import gzip

                body = gzip.compress(body, 3)
                hdr["Content-Encoding"] = "gzip"
                hdr["Vary"] = "Accept-Encoding"
            return self._send(200, body, "application/json", hdr)
        if path == "/api/act/status":
            # did a click whose answer was lost go through? (ORCH-580) done / running / unknown, a few bytes
            act_id = parse_qs(query).get("id", [""])[0]
            if not actids.ID.fullmatch(act_id):
                return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
            st = self.server.act_ids.status(act_id, self._act_caller(self._can_act()))
            return self._send(200, json.dumps(st).encode(), "application/json")
        if path == "/api/state":
            self.puller.page_seen = time.monotonic()  # a page is open (relaypull.py)
            fresh = "fresh=1" in query.split(
                "&"
            )  # the question card: the ticket as it is now, not a cached copy
            if fresh:
                forget_static()  # the add-on list too: a catalogue opened after a change made in the terminal
            if "have" not in parse_qs(query) or self.headers.get("X-Orch-Back") == "1":
                # ORCH-3671: a page that opens (or reloads) asks without a revision; an open tab's poll sends the
                # one it holds. An open counts as a person on the page like a click, so the idle budget (5% of the
                # time for builds) is only for tabs nobody looks at: opens counted as idle waited for the slow
                # builds and made every warm page two to three times slower in the perf check.
                # ORCH-5935: so does coming back to an open tab (X-Orch-Back), which needs no reload then.
                self.server.state_cache.active()
            t0 = time.perf_counter()
            state, age = self.server.state_cache.fresh() if fresh else self.server.state_cache.get()
            t_wait = time.perf_counter()
            rev = str(state.get("rev") or "")
            # X-Orch-Boot: which run of the dashboard this is (a lost click's "unknown" from another run = forgotten)
            hdr = {
                "X-State-Age-Ms": str(int(age * 1000)),
                # ORCH-6431: how long this copy misses a change already (0: it holds everything); Review says it
                "X-State-Behind-Ms": str(int(self.server.state_cache.behind() * 1000)),
                "X-Orch-Boot": self.server.act_ids.boot,
            }
            have = parse_qs(query).get("have", [""])[0]
            if (
                rev and not fresh and have == rev
            ):  # the page holds this revision: a few bytes, not the whole state
                return self._send(
                    200, json.dumps({"unchanged": True, "rev": rev}).encode(), "application/json", hdr
                )
            # a revision the page held a moment ago: only what changed since then (ORCH-517)
            out = self.server.state_cache.answer(state, "" if fresh else have)
            t_diff = time.perf_counter()
            zip_ok = "gzip" in (self.headers.get("Accept-Encoding") or "")
            if out is state:  # the whole copy: its bytes are made once per copy, not per page load
                body, raw = self.server.state_cache.body(state, zip_ok)
                t_json = time.perf_counter()
                if zip_ok:
                    hdr["Content-Encoding"] = "gzip"
                    hdr["Vary"] = "Accept-Encoding"
            else:
                body = json.dumps(out).encode()
                t_json = time.perf_counter()
                raw = len(body)
                if raw > 1024 and zip_ok:
                    import gzip

                    body = gzip.compress(body, 3)
                    hdr["Content-Encoding"] = "gzip"
                    hdr["Vary"] = "Accept-Encoding"
            hdr["Server-Timing"] = state_timing(
                t0, t_wait, t_diff, t_json, time.perf_counter(), raw, "Content-Encoding" in hdr
            )
            return self._send(200, body, "application/json", hdr)
        if path == "/api/tickets":  # one page of tickets, searched and filtered here (ORCH-523)
            from . import ticketpages
            from .actions import actor_name, computer_user

            body = ticketpages.answer(self.root, parse_qs(query), actor_name(self.root), computer_user())
            body = self._whole(body)
            hdr = {}
            if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                import gzip

                body = gzip.compress(body, 3)
                hdr = {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
            return self._send(200, body, "application/json", hdr)
        if path == "/api/chat/contacts" or re.fullmatch(r"/api/chat/thread/ws_[a-z0-9]{10}", path):
            from .data import load_chat_contacts, load_chat_thread

            d = (
                load_chat_contacts(self.root, self.orch_bin)
                if path.endswith("/contacts")
                else load_chat_thread(self.root, self.orch_bin, path.rsplit("/", 1)[1])
            )
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        if (
            path == "/api/rules"
        ):  # ORCH-4334: the Rules page (every recorded rule change, the areas and their "now" line)
            from .data import load_rule_changes

            asked = parse_qs(query)
            d = load_rule_changes(
                self.root, self.orch_bin, (asked.get("before") or [""])[0] or None, kept="kept" in asked
            )
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        if path == "/api/inbox":  # ORCH-4001: the Inbox grouped by drop (view waiting, put, bin or all)
            from .data import load_inbox

            view = (parse_qs(query).get("view") or ["waiting"])[0]
            d = load_inbox(self.root, self.orch_bin, view)
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        if path == "/api/manager/form":  # ORCH-4700: one sentence as the filled form (read only, no AI)
            from orch import managertasks
            from orch.errors import Refused

            try:
                form = managertasks.read((parse_qs(query).get("say") or [""])[0][:400])
            except Refused as error:
                return self._send(400, str(error).encode(), "text/plain")
            return self._send(200, json.dumps(form).encode(), "application/json")
        if path == "/api/manager":  # ORCH-4697: the Manager page and its report on Home (read only)
            from orch import managerview

            try:
                d = managerview.view(self.root)
            except Exception as error:  # noqa: BLE001 - the page says it could not be read, with Try again
                self._act_log(f"manager page: {type(error).__name__}")
                return self._send(503, b"The Manager could not be read.", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        if path == "/api/webhooks":  # ORCH-4577: the Webhooks page (coming in, going out, calls, held calls)
            from .mobile import load_webhooks

            d = load_webhooks(self.root, self.orch_bin, (parse_qs(query).get("fresh") or [""])[0] == "1")
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        m = re.fullmatch(r"/api/chat/file/(m_[a-z0-9]{10,64})", path)
        if m:  # ORCH-5126: the file another workspace sent in a conversation, saved with one click
            return self._chat_peer_file(m.group(1))
        m = re.fullmatch(r"/api/inbox/file/(m_[a-z0-9]{16})/([^/]{1,200})", path)
        if m:  # one item's file: pictures inline, everything else only as a download (safe previews)
            return self._inbox_file(m.group(1), unquote(m.group(2)))
        # ORCH-4520: the Tickets page's Queue tab (what runs, what starts next, chains)
        if path == "/api/queue":
            from .queueview import load_queue

            d = load_queue(self.root)
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        if (
            path == "/api/choices"
        ):  # ORCH-6421: what this workspace can offer a ticket (More options, read only)
            from orch import offers

            try:
                rows = offers.available(self.root)
            except Exception as error:  # noqa: BLE001 - the page says it could not be read, with Try again
                self._act_log(f"choices: {type(error).__name__}")
                return self._send(503, b"The list could not be read.", "text/plain")
            d = [{k: o[k] for k in ("id", "name", "say", "yes") if o.get(k)} for o in rows]
            return self._send(200, json.dumps(d).encode(), "application/json", {"Cache-Control": "no-store"})
        if path == "/api/triage":  # ORCH-4983: the Triage menu's numbers before the click (read only)
            from orch import triagerules

            try:
                d = triagerules.look(self.root)
            except Exception:  # noqa: BLE001 - the menu says it could not look and offers Try again
                return self._send(503, b"triage could not be read", "text/plain")
            d = {k: d[k] for k in ("counts", "tickets", "open", "card", "on_card", "last")}
            return self._send(200, json.dumps(d).encode(), "application/json", {"Cache-Control": "no-store"})
        if path == "/api/spaces":  # ORCH-4224: the Spaces page (every space, its counts and ticket ids)
            from .data import load_spaces_page

            d = load_spaces_page(self.root)
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        m = re.fullmatch(r"/api/space/(s_[a-z0-9]{6,16})", path)
        if m:  # ORCH-4224: one Space page (rows by stage, its tickets, every file)
            from .data import load_space

            d = load_space(self.root, m.group(1))
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        m = re.fullmatch(r"/api/space/(s_[a-z0-9]{6,16})/file/([^/]{1,200})", path)
        if m:  # a to-do's file: pictures inline, everything else only as a download (like the Inbox)
            return self._space_file(m.group(1), unquote(m.group(2)), "dl=1" in query.split("&"))
        if path == "/api/chat/days":  # History: the days that have texts, newest first
            d = load_chat_days(self.root, self.orch_bin)
            return self._send(200, json.dumps(d if d is not None else []).encode(), "application/json")
        if (
            path == "/api/chat/pick"
        ):  # ORCH-4588: the @ list (and Work on a ticket), searched as the person types
            from .data import load_chat_pick

            qs = parse_qs(query or "")
            d = load_chat_pick(
                self.root, self.orch_bin, (qs.get("q") or [""])[0], (qs.get("for") or ["at"])[0]
            )
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        m = re.fullmatch(r"/api/chat/one/(m_[a-z0-9]{10,64})", path)
        if m:  # ORCH-4585: one chat of the list, read only
            d = load_chat_one(self.root, self.orch_bin, m.group(1))
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        m = re.fullmatch(r"/api/chat/day/(\d{4}-\d{2}-\d{2})", path)
        if m:  # one day, read only
            d = load_chat_day(self.root, self.orch_bin, m.group(1))
            if d is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, json.dumps(d).encode(), "application/json")
        if path == "/api/sessions/many":
            # ORCH-4273: the Tickets list's Start buttons ask for their tickets' earlier sessions in one read: one
            # read per row (about 26 on an open) queued behind the browser's six connections, and the list's reopen
            # waited 0.4-1.5 s for them on GitHub's runners
            ids = (parse_qs(query).get("ids") or [""])[0].split(",")
            untouched = self.server.state_cache.idle()
            got = sessionlist.listings(self.root, self.orch_bin, ids, untouched)
            return self._send_json_tagged(json.dumps({"lists": got}).encode())
        m = re.fullmatch(r"/api/sessions/(t_[a-z0-9]{6,16})", path)
        if m:  # the ticket's earlier sessions for a History tab (orch lists them); no conversation text here
            return self._send(
                200,
                json.dumps(sessionlist.listing(self.root, self.orch_bin, m.group(1))).encode(),
                "application/json",
            )
        m = re.fullmatch(r"/api/mcp-app/([0-9a-f]{64})", path)
        if m:  # ORCH-4671: an MCP server's app page, only inside the Chat page's sandboxed frame (mcpapps.py)
            if not mcpapps.frame_request_ok(self.headers) or not mcpapps.browser_ok(self.headers):
                return self._send(403, b"forbidden", "text/plain")
            code, body, ctype, extra, csp = mcpapps.page(self.root, m.group(1))
            return self._send(code, body, ctype, extra, csp=csp or "default-src 'none'; sandbox")
        m = re.fullmatch(r"/api/chat/app/(t_[a-z0-9]{6,16})/([0-9]{20}-[0-9a-f]{8})", path)
        if m:  # ORCH-4673: what one app in Chat starts with, only after the person's yes
            code, doc = mcpapps.answer(self.root, m.group(1), m.group(2), self.headers)
            body = json.dumps(doc, ensure_ascii=False).encode()
            return self._send(code, body, "application/json", {"Cache-Control": "no-store"})
        m = re.fullmatch(r"/api/own-page/([a-z][a-z0-9-]{1,31})/([a-z0-9][a-z0-9_-]{0,40}\.html)", path)
        if m:  # ORCH-4744: an own page or piece of an add-on made in this workspace, in the same locked frame
            if not mcpapps.frame_request_ok(self.headers):
                return self._send(403, b"forbidden", "text/plain")
            code, body, ctype, extra, csp = mcpapps.own_page(self.root, m.group(1), m.group(2))
            return self._send(code, body, ctype, extra, csp=csp or "default-src 'none'; sandbox")
        m = re.fullmatch(r"/api/chat-file/(t_[a-z0-9]{6,16})", path)
        if m:  # ORCH-4589: a workspace file the ticket's session touched, or the change of one of its steps
            q = parse_qs(query, keep_blank_values=True)
            one = lambda k: (q.get(k) or [""])[0]
            if one("s"):
                code, body, ctype, extra = chatfiles.change(self.root, m.group(1), one("s"))
            else:
                code, body, ctype, extra = chatfiles.file(self.root, m.group(1), one("p"), one("raw") == "1")
            extra = {**extra, "Cache-Control": "no-store"}
            if ctype.startswith("text/html"):
                csp = chatfiles.PAGE_CSP
            elif ctype == "application/pdf":
                csp = chatfiles.PDF_CSP
            elif ctype.startswith(("image/", "audio/", "video/")):
                csp = chatfiles.MEDIA_CSP
            else:
                csp = "default-src 'none'; sandbox"
            rng = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", self.headers.get("Range") or "")
            if (
                code == 200
                and rng
                and ctype.startswith(("audio/", "video/"))
                and body
                and (rng.group(1) or rng.group(2))
            ):
                size = len(body)  # Safari plays sound and video only with byte ranges (as /api/file)
                if rng.group(1):
                    a = int(rng.group(1))
                    b = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
                else:
                    a, b = max(0, size - int(rng.group(2))), size - 1
                if a >= size or a > b:
                    return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
                return self._send(
                    206,
                    body[a : b + 1],
                    ctype,
                    {**extra, "Content-Range": f"bytes {a}-{b}/{size}", "Accept-Ranges": "bytes"},
                    csp=csp,
                )
            return self._send(code, body, ctype, extra, csp=csp)
        m = re.fullmatch(r"/api/talk/(t_[a-z0-9]{6,16})", path)
        if m:  # the newest turns of the helper's real conversation for the pane's Chat (ORCH-2204), read only
            turn = (parse_qs(query).get("turn") or [""])[0]
            if turn:  # Show all: the whole text of one long answer
                return self._send(
                    200,
                    json.dumps(sessiontalk.turn_text(self.root, m.group(1), turn)).encode(),
                    "application/json",
                )
            # ORCH-3977: read every few seconds, also while the pane shows the terminal, so an unchanged conversation
            # answers 304 with no body and a changed one comes gzip-compressed (a slow connection stays usable)
            return self._send_json_tagged(json.dumps(sessiontalk.talk(self.root, m.group(1))).encode())
        m = re.fullmatch(r"/api/jobs/(t_[a-z0-9]{6,16})", path)
        if m:  # the "!" commands of a stopped helper's chat with their last lines (ORCH-3272), read only
            from orch import localrun

            rows = []
            # the owner's command lines and output: the owner's own sign-in only, as running them (ORCH-3279, 4350)
            if self._owner_session():
                try:
                    rows = localrun.listing(self.root, m.group(1))
                except Exception:  # noqa: BLE001  an unreadable folder shows no commands
                    rows = []
            return self._send(
                200, json.dumps({"jobs": rows}).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        if path == "/api/places":  # ORCH-4249: the person's other workspaces, for the switcher
            return relaylogin.places_get(self)
        if path == "/api/spare":  # ORCH-6409: Settings > Computers, the owner's own session only
            from . import spareops

            doc = {"owner_only": True}
            if self._owner_session():
                try:
                    doc = spareops.status(self.root, check="check=1" in self.path.partition("?")[2])
                except Exception as e:  # noqa: BLE001  never "none yet" for a list that was not read
                    print(
                        f"dashboard: spare computers could not be read ({type(e).__name__})", file=sys.stderr
                    )
                    return self._send(503, b"The list could not be read.", "text/plain; charset=utf-8")
            return self._send(
                200, json.dumps(doc).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        if path in (
            "/api/reach",
            "/api/reach/ok",
        ):  # ORCH-5235: computers in a customer's network, the owner only
            return self._reach_get(path, query)
        if path == "/api/allowed":  # ORCH-3274: the commands helpers may run without asking here, read only
            from orch import runonce

            # another person is told whose list it is, not "None yet" (ORCH-4924)
            doc: dict = {"allowed": [], "owner_only": True}
            if self._owner_session():  # as running them (ORCH-4350: the owner's own sign-in too)
                try:
                    doc = {"allowed": runonce.listing(self.root)}
                except Exception as e:  # noqa: BLE001  never "None yet" for a list that was not read (ORCH-4856)
                    print(
                        f"dashboard: the allowed list could not be read ({type(e).__name__})", file=sys.stderr
                    )
                    return self._send(503, b"The list could not be read.", "text/plain; charset=utf-8")
            return self._send(
                200, json.dumps(doc).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        m = re.fullmatch(r"/api/role/(t_[a-z0-9]{6,16})", path)
        if m:  # a repeating ticket's runs, results, findings and totals for the role page (ORCH-827)
            return self._send(
                200,
                json.dumps(rolefiles.listing(self.root, self.orch_bin, m.group(1))).encode(),
                "application/json",
                {"Cache-Control": "no-store"},
            )
        m = re.fullmatch(r"/api/artifacts/(t_[a-z0-9]{6,16})", path)
        if m:  # the file list of one ticket (orch lists them); no file content here
            return self._send(
                200,
                json.dumps(ticketfiles.listing(self.root, self.orch_bin, m.group(1))).encode(),
                "application/json",
            )
        if path == "/api/copy-changes":  # read-only: what a ticket's copy would add to the project
            q = parse_qs(query, keep_blank_values=True)
            one = lambda k: (q.get(k) or [""])[0]
            if one("path"):
                code, data = copychanges.diff(self.root, one("t"), one("path"))
            else:
                code, data = 200, copychanges.listing(self.root, one("t"))
            return self._send(code, json.dumps(data).encode(), "application/json")
        if path == "/api/file-info":
            q = parse_qs(query, keep_blank_values=True)
            one = lambda k: (q.get(k) or [""])[0]
            code, data = ticketfiles.info(
                self.root,
                one("t"),
                one("k"),
                one("n"),
                int(one("s")) if one("s").isascii() and one("s").isdigit() else 0,
            )
            return self._send(code, json.dumps(data).encode(), "application/json")
        if (
            path == "/api/file"
        ):  # one file of a ticket's artifacts or evidence folder: plain text and pictures only
            q = parse_qs(query, keep_blank_values=True)
            one = lambda k: (q.get(k) or [""])[0]
            code, body, ctype, extra = ticketfiles.read_file(
                self.root, one("t"), one("k"), one("n"), one("dl") == "1"
            )
            # the content security policy this file is served with; a 304 below carries the same one
            if one("k") == "reviewed":  # a card's own copy: inert, sandboxed, never sniffed
                csp = ticketfiles.REVIEWED_CSP
            elif ctype == "application/pdf":
                csp = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; object-src 'self'"
            else:
                csp = "default-src 'none'; img-src 'self'; media-src 'self'; sandbox"
            if code == 200 and not self.headers.get("Range"):
                # ORCH-517: the same pictures were sent again on every redraw (no-store). Now the browser keeps
                # them and asks "still this?" by content hash; an unchanged file answers 304 with no body, and
                # with the file's own sandbox rule (a 304's headers update the kept copy's headers).
                # ORCH-524: a link that names its version (a reviewed copy's content folder, or `v`: the file's
                # time and size, which the page adds) is kept a year without asking again: a new version of the
                # file has a new link. A link without one keeps asking by content hash.
                kept = one("dl") != "1" and (one("k") == "reviewed" or 0 < len(one("v")) <= FILE_STAMP_MAX)
                cache = FILE_KEPT if kept else "private, no-cache"
                tag = '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"'
                extra = {**extra, "ETag": tag, "Cache-Control": cache}
                if tag in [t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")]:
                    return self._send(304, b"", ctype, {"ETag": tag, "Cache-Control": cache}, csp=csp)
            if one("k") == "reviewed":
                return self._send(code, body, ctype, extra, csp=csp)
            rng = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", self.headers.get("Range") or "")
            if (
                code == 200
                and rng
                and ctype.startswith(("audio/", "video/"))
                and body
                and (rng.group(1) or rng.group(2))
            ):  # Safari plays a sound only with byte ranges
                size = len(body)
                if rng.group(1):
                    a = int(rng.group(1))
                    b = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
                else:
                    a, b = max(0, size - int(rng.group(2))), size - 1
                if a >= size:
                    return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
                if a <= b:
                    return self._send(
                        206,
                        body[a : b + 1],
                        ctype,
                        {**extra, "Content-Range": f"bytes {a}-{b}/{size}"},
                        csp="default-src 'none'; sandbox",
                    )
            return self._send(
                code,
                body,
                ctype,
                {"Accept-Ranges": "bytes", **extra} if ctype.startswith(("audio/", "video/")) else extra,
                csp=csp,
            )
        # a listed read-only add-on verb (the Sync card's status): the rights of /api/state, no page secret (ORCH-413)
        if path == "/api/addon-read":
            q = parse_qs(query)
            try:
                code, text, out = actions.addon_read(
                    self.root, self.orch_bin, (q.get("addon") or [""])[0], (q.get("verb") or [""])[0]
                )
            except actions.BadRequest as e:
                return self._send(400, str(e).encode(), "text/plain; charset=utf-8")
            except actions.Unavailable as e:
                return self._send(503, str(e).encode(), "text/plain; charset=utf-8")
            if code != 200:
                return self._send(code, text.encode(), "text/plain; charset=utf-8")
            return self._send(
                200, json.dumps(out).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        if (
            path == "/api/addon-place"
        ):  # ORCH-4320: a Home card or a ticket panel of an add-on that is on here
            q = parse_qs(query)
            name, place, i, tid = ((q.get(k) or [""])[0] for k in ("addon", "place", "i", "ticket"))
            kind = {"home": "home_card", "ticket": "ticket_panel"}.get(place)
            a = (
                next((a for a in load_addons(self.root, self.orch_bin) if a["name"] == name), None)
                if kind
                else None
            )
            items = (a or {}).get(kind) or []
            well_formed = (
                kind
                and re.fullmatch(r"[a-z][a-z0-9-]{1,31}", name)
                and i.isascii()
                and i.isdigit()
                and len(i) <= 2
                and (place != "ticket" or re.fullmatch(r"t_[a-z0-9]{1,32}", tid))
            )
            if not well_formed:
                return self._send(404, b"not found", "text/plain")
            if int(i) >= len(
                items
            ):  # turned off or changed since the page last read the add-ons: said plainly
                gone = {
                    "state": "error",
                    "view": None,
                    "as_of": None,
                    "message": "This add-on is not on here now.",
                }
                return self._send(
                    200, json.dumps(gone).encode(), "application/json", {"Cache-Control": "no-store"}
                )
            argv = [tid if x == "{ticket}" else x for x in items[int(i)]["args"]]
            key = f"{name}#{place}{int(i)}" + (f"@{tid}" if place == "ticket" else "")
            return self._send(
                200,
                json.dumps(self.puller.pull_place(key, name, argv)).encode(),
                "application/json",
                {"Cache-Control": "no-store"},
            )
        if path.startswith("/api/addon/"):  # only names that are active here and have a tab
            name = path[len("/api/addon/") :]
            if not any(a["name"] == name and a["dashboard"] for a in load_addons(self.root, self.orch_bin)):
                return self._send(404, b"not found", "text/plain")
            page = (parse_qs(query).get("page") or ["1"])[0]  # ORCH-3614: one page of a long list
            page = int(page) if page.isascii() and page.isdigit() and len(page) <= 5 else 1
            return self._send(200, json.dumps(self.puller.pull(name, page)).encode(), "application/json")
        # the style guide's own address; its files sit next to it under /styleguide/
        if path == "/styleguide":
            return self._send(302, b"", "text/plain", {"Location": "/styleguide/"})
        if path.startswith("/styleguide/"):  # the same master kit as kit/, with the gallery as its front page
            path = "/kit/" + (path[len("/styleguide/") :] or "gallery.html")
        name = {"/": "index.html"}.get(path, path.lstrip("/"))
        if BUNDLE_NAME.fullmatch(name):  # the page's scripts joined (bundled_page): its name is its version
            body = bundle_body(name)
            if body is None:
                return self._send(404, b"not found", "text/plain")
            return self._send_static(body, TYPES[".js"], query="v=" + name[7 : 7 + VERSION_LEN])
        if name.startswith("kit/"):  # the master kit, served from orch_ui (no copy next to the page)
            got = kit_file(name[4:])
            if got is None:
                return self._send(404, b"not found", "text/plain")
            static = name == "kit/gallery.html" or name.startswith("kit/samples/")
            return self._send_static(got[0], got[1], csp=GALLERY_CSP if static else None, query=query)
        if re.fullmatch(
            r"pages/(home|tickets|ticket|newticket|settings|chat|report|desktop)\.(js|css)|pages/(review|docs|renew|serversignin|start|ticketchat|ticketsetup|helperchats|chatwork|chatlive|chatfiles|chatapp|chatappcard|chatat|onechat|chatresult|chatcards|chatacts|chatwords|chatsaid|chatfollow|inbox|webhooks|spaces|spacechat|pulse|manager|rules|rules-name|live|soft|addon-add|settings-home|settings-limits|settings-recorded|settings-spare|settings-reach|live-layer|live-history|live-start|live-end|live-model|live-perm|livebar|livesessions|livegroups|livewall|livechat|livestopped|livepinned|pinned|role|results-feed|livevoice|search|addons|addon-places|addon-own|queue|owneronly|livescreen|browsesignins|livebrowse|liveterm)\.js",
            name,
        ):  # the page modules
            return self._send_static(web_file(name), TYPES["." + name.rsplit(".", 1)[1]], query=query)
        if name in (
            "index.html",
            "app.js",
            "people.js",
            "login.js",
            "look.js",
            "look-icons.js",
            "look-colors.css",
            "places.js",
            "switcher.js",
            "blocks.js",
            "helpers.js",
            "session.js",
            "speed.js",
            "update.js",
            "style.css",
            "logo.svg",
            "favicon.svg",
            "apple-touch-icon.png",
            "icon-192.png",
            "icon-512.png",
            "icon-maskable-512.png",
        ):
            if name == "index.html":  # the page itself is never kept: it is where the sign-in starts
                if (
                    self._signin_only()
                ):  # ORCH-3438: nothing of the dashboard before the sign-in, not even a frame
                    return self._send(200, versioned_page(web_file("signin.html")), TYPES[".html"])
                return self._send(
                    200, named_page(versioned_page(web_file(name)), app_name(self.root)), TYPES[".html"]
                )
            return self._send_static(web_file(name), TYPES["." + name.rsplit(".", 1)[1]], query=query)
        if (
            name == APP_MANIFEST
        ):  # ORCH-4388: install as an app (Dock, Start menu, home screen) in its own window
            # The workspace's name only for a signed-in browser (the link sends the cookie: use-credentials); the
            # sign-in page names no workspace, so a browser that is not signed in gets the plain orch one. Never kept:
            # what it says depends on the sign-in.
            name = "" if self._signin_only() else app_name(self.root)
            return self._send(200, app_manifest(name), "application/manifest+json")
        # Browsers still ask for favicon.ico on some pages; a 404 there is a page error in the console.
        if name == "favicon.ico":
            return self._send_static(web_file("favicon.svg"), TYPES[".svg"])
        self._send(404, b"not found", "text/plain")

    def _events(self):
        revisions = self.server.revisions
        if not revisions.join():
            return self._send(503, b"Too many open pages.", "text/plain")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            if getattr(self, "_frame_cors", False):
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Vary", "Origin")
            self.end_headers()
            last = None
            ping = time.monotonic()
            while not revisions.closed:
                with revisions.condition:
                    rev = revisions.rev
                    if rev == last:
                        revisions.condition.wait(timeout=min(1, max(0, 15 - (time.monotonic() - ping))))
                        rev = revisions.rev
                if rev == last and _client_gone(getattr(self, "connection", None)):
                    break  # a closed or reloaded page gives its place back within a second, not at the next ping
                if rev != last:
                    self.wfile.write(f"event: rev\ndata: {rev}\n\n".encode())
                    self.wfile.flush()
                    last = rev
                elif time.monotonic() - ping >= 15:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    ping = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            revisions.leave()

    def _chat_words(self):
        """GET /api/chat/words: server-sent events for a Chat page that waits for an answer (chatwords.stream)."""
        from . import chatwords

        if self._frame:  # an add-on page never reads the person's Chat as it is written
            return self._send(403, b"forbidden", "text/plain")
        if not chatwords.join():
            return self._send(503, b"Too many open pages.", "text/plain")

        def write(b: bytes) -> None:
            self.wfile.write(b)
            self.wfile.flush()

        sock = getattr(self, "connection", None)
        if sock is not None:  # a page that stops reading gives its place back, as in _activity
            sock.settimeout(30)
        try:
            signed_out = self._sign_in_watch()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            chatwords.stream(
                self.root, write, lambda: _client_gone(getattr(self, "connection", None)) or signed_out()
            )
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            chatwords.leave()

    def _activity_viewer(self) -> tuple[bool, str | None]:
        """(the owner reads, the sign-in person id or None) for /api/activity: the sign-in link's session and its
        frames are the owner; any other sign-in is the owner only when the sign-in record says so
        (tokenlogin.is_owner, never from the request)."""
        frame = getattr(self, "_frame", None)
        tok = (
            getattr(self, "_frame_tok", None)
            if frame is not None
            else tokenlogin.current(self, need_page=True)
        )
        if frame is not None and not getattr(self, "_frame_owner", None):
            return True, None  # a frame pass of the sign-in link's own session (as _vouch_person)
        if frame is None and self._launch_session():
            return True, None
        person = tok.get("person") if isinstance(tok, dict) and tok.get("door") == "password" else None
        return tokenlogin.is_owner(self, tok), person if isinstance(person, str) else None

    def _activity(self, query: str):
        """GET /api/activity?since=&ticket=[&follow=1]: orch.feed/1 as JSON, or with follow=1 as server-sent
        events (activity.stream). A page that comes back sends Last-Event-ID (the last line's time)."""
        from . import activity

        try:
            since, ticket, follow = activity.params(parse_qs(query))
            if follow and self.headers.get("Last-Event-ID"):
                since, _, _ = activity.params({"since": [self.headers.get("Last-Event-ID")]})
        except activity.Bad as e:
            return self._send(400, str(e).encode(), "text/plain; charset=utf-8")
        owner, person = self._activity_viewer()

        def view(answer: dict) -> dict:
            return whole_links(self.root, activity.for_viewer(answer, owner, person))

        if not follow:
            answer = activity.read(self.orch_bin, self.root, since, ticket)
            if answer is None:
                return self._send(503, b"The activity cannot be read just now.", "text/plain; charset=utf-8")
            body = json.dumps(view(answer), ensure_ascii=False).encode()
            return self._send(200, body, "application/json", {"Cache-Control": "no-store"})
        if not activity.join():
            return self._send(503, b"Too many open pages.", "text/plain")

        def write(b: bytes) -> None:
            self.wfile.write(b)
            self.wfile.flush()

        signed_out = self._sign_in_watch()

        def gone() -> bool:  # the page closed, or its sign-in ended
            return _client_gone(getattr(self, "connection", None)) or signed_out()

        sock = getattr(self, "connection", None)
        if (
            sock is not None
        ):  # a page that stops reading: a write gives up, the stream ends, its place is free
            sock.settimeout(30)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            if getattr(self, "_frame_cors", False):
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Vary", "Origin")
            self.end_headers()
            activity.stream(self.orch_bin, self.root, since, ticket, view, write, gone)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            activity.leave()

    def _refuse(self):
        self._send(405, b"read only", "text/plain")

    do_PUT = do_DELETE = do_PATCH = _refuse

    def _fence(self, at_login: bool = False) -> str | None:
        """Host + Origin check of orch_ui.origin on every POST. A missing Origin is refused too: the
        dashboard page always sends one, so only a script outside the browser lacks it. Any host name passes
        with the session cookie (or for the sign-in itself, whose one-time token is the proof)."""
        try:
            from orch_ui.origin import check_request
        except ImportError:
            return "Actions are not available in this install."
        if (
            getattr(self, "_frame", None) and not at_login
        ):  # a sandboxed add-on page of ours: its pass, checked
            return None
        if self.headers.get("Origin") is None:
            return "This request was refused (no origin)."
        if self._remote() and not (at_login or self._signed_in()):
            from orch.pagesession import SIGNIN_MSG

            return self._refused_text(SIGNIN_MSG)
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return "This request came from another website and was refused."
        return check_request(
            "POST",
            self.headers,
            self._page_port(),
            api=True,
            signed_in=at_login or self._signed_in(),
        )

    def _diag_post(self, path: str):
        """The page's action trail (any page of this app, a fence only) and Report a problem (the person's own
        session: a report holds ticket text)."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        report = path != "/api/diag"
        if report and not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        limit = diagapi.MAX_REPORT if path == "/api/diag/report" else diagapi.MAX_TRAIL
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= limit:
                raise ValueError
            body = diagapi.parse_json(self.rfile.read(n))
        except (ValueError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        if path == "/api/diag":
            return self._send(
                200, json.dumps(diagapi.accept_trail(self.root, body)).encode(), "application/json"
            )
        code, out = (
            diagapi.make_report(self.root, body)
            if path == "/api/diag/report"
            else diagapi.share_report(self.root, body)
            if path == "/api/diag/share"
            else diagapi.open_folder(self.root, body)
        )
        if code != 200:
            return self._send(code, str(out).encode(), "text/plain; charset=utf-8")
        self._send(200, json.dumps(out).encode(), "application/json")

    def _file_opened(self):
        """POST /api/file-opened?t=&k=&n=: the file viewer showed a ticket file (ORCH-827: files nobody opened). A
        POST, because it writes (ORCH-4981: as a GET a link preview or a prefetch counted as opened). Whoever may
        read the file may say so: the sign-in, no page key; never an add-on page's pass."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if self._frame or not self._signed_in():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        q = parse_qs(self.path.partition("?")[2], keep_blank_values=True)
        one = lambda k: (q.get(k) or [""])[0]
        ok = rolefiles.note_open(self.root, one("t"), one("k"), one("n"))
        return self._send(204 if ok else 404, b"", "text/plain", {"Cache-Control": "no-store"})

    def _term_confirm(self):
        """POST /api/term/confirm {ticket, answer: yes|no, digest}: Allow once or Don't allow on the OK card
        (ORCH-2197). The person's own dashboard session only (cookie + page secret, as /api/term/keys); only the
        confirm prompt the card showed (its digest, read again from the screen now), only its plain Yes or its No.
        Not behind the typing setting: a person who only uses Chat must be able to answer it (owner, ORCH-2188 C)."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if self._type_refused():
            return
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= 4096:
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict) or set(body) != {"ticket", "answer", "digest"}:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        from . import termsession

        code, text = termsession.answer(
            self.root, self.orch_bin, str(body["ticket"]), body["answer"], body["digest"]
        )
        self._send(code, text.encode(), "application/json" if code == 200 else "text/plain; charset=utf-8")

    def _term_keys(self):
        """Type into the live helper session: the person's own dashboard session only (cookie + page secret: the
        same rule as a human-only action, from any computer). A script or an agent has none of it."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if self._type_refused():
            return
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= 16384:
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict) or set(body) != {"ticket", "items"}:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        if not _typing_allowed(self.root):  # the setting is checked here, not only hidden in the page
            return self._send(403, TYPING_OFF.encode(), "text/plain; charset=utf-8")
        from . import termsession

        code, text = termsession.keys(self.root, self.orch_bin, str(body["ticket"]), body["items"])
        self._send(code, text.encode(), "application/json" if code == 200 else "text/plain; charset=utf-8")

    def _term_stream(self, query: str):
        """GET /api/term/stream?ticket=<id>: server-sent events of the live session's screen (termbridge.stream),
        after a `hello` that says whether typing is on. A session that is not there: `end` with why."""
        from . import termbridge

        tid = (parse_qs(query).get("ticket") or [""])[0]
        # this stream's id: the one page that types is named by it (ORCH-883)
        page = secrets.token_urlsafe(12)
        t0 = time.monotonic()
        w = termbridge.join(self.root, self.orch_bin, tid, page)
        found = time.monotonic()
        told = []

        def opened(state: str) -> None:
            """ORCH-5299: one line per open in the debug log (contracts/diag.md, `term.open`): how long finding
            the session took and when the first screen (or the reason there is none) went out, so a report of
            a terminal that stays empty shows where the time went. Never the screen's content."""
            if told or not diag:
                return
            told.append(state)
            ms = int((time.monotonic() - t0) * 1000)
            diag.log(
                "term.open",
                "debug" if state == "screen" and ms < TERM_OPEN_SLOW_MS else "info",
                root=self.root,
                ticket=tid if termbridge.termsession.TID.fullmatch(tid) else None,
                state=state,
                find_ms=int((found - t0) * 1000),
                ms=ms,
            )

        if w == "busy":
            opened("busy")
            return self._send(503, b"Too many open terminals.", "text/plain")

        def write(b: bytes) -> None:
            self.wfile.write(b)
            self.wfile.flush()
            if not told and b.startswith(b"event: screen\n"):
                opened("screen")
            elif not told and b.startswith(b"event: end\n"):
                opened(w if isinstance(w, str) else "ended")

        signed_out = self._sign_in_watch()

        def gone() -> bool:  # the page closed, or its sign-in ended (Sign out everywhere, a link used twice)
            return _client_gone(getattr(self, "connection", None)) or signed_out()

        try:  # from here on the watch is given back whatever happens, also when the page left before the headers
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            if getattr(self, "_frame_cors", False):
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Vary", "Origin")
            self.end_headers()
            # the setting and who is signed in, as /api/term says it: a stream cannot carry the page secret, typing checks it
            other = self._other_person()
            typing = not other and _typing_allowed(self.root, getattr(w, "plain", False))
            write(
                f"event: hello\ndata: {json.dumps({'typing_allowed': typing, 'page': page, **({'owner_only': True} if other else {})})}\n\n".encode()
            )
            if isinstance(w, str):
                write(f"event: end\ndata: {json.dumps({'state': w})}\n\n".encode())
                return
            termbridge.stream(w, write, gone, page=page)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            opened("gone")  # the page left (or its sign-in ended) before a screen went out
            if not isinstance(w, str):
                termbridge.leave(w, page)

    def _browse_stream(self, query: str):
        """GET /api/browse/stream?ticket=<id>: server-sent events of the ticket's browser (browseview.stream):
        hello, tabs, frame (JPEG as base64), clear, event, beat, end. The sign-in is checked again on every
        message and heartbeat; the stream ends when it is gone."""
        from . import browseview

        tid = (parse_qs(query).get("ticket") or [""])[0]
        # a person's own page: the broker mints its page id for take over (ORCH-1495); an add-on frame gets none
        person = not getattr(self, "_frame", None)
        sock = getattr(self, "connection", None)
        if sock is not None:  # a page that stops reading: a write gives up after this, the stream ends
            sock.settimeout(browseview.WRITE_TIMEOUT)

        def write(b: bytes) -> None:
            self.wfile.write(b)
            self.wfile.flush()

        signed_out = self._sign_in_watch()

        def gone() -> bool:
            return _client_gone(sock) or signed_out()

        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            if getattr(self, "_frame_cors", False):
                self.send_header("Access-Control-Allow-Origin", "null")
                self.send_header("Vary", "Origin")
            self.end_headers()
            if browseview.stream(self.root, tid, write, gone, person) == "busy":
                write(b'event: end\ndata: {"why": "Too many people are watching.", "final": false}\n\n')
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _screen_refused(self) -> str | None:
        """Why this request may not see or drive the workspace's one browser (ORCH-4536): never an add-on page, the
        person's own session (cookie and page key), the owner only. Read afresh each time, never from this request's
        cache: an open stream asks again and again."""
        if getattr(self, "_frame", None) is not None:
            return "Only the dashboard itself can do that."
        self.__dict__.pop("_tok_cache", None)
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._refused_text(SIGNIN_MSG)
        return actions.BROWSE_OWNER_ONLY if self._other_person() else None

    def _browse_screen_stream(self):
        """GET /api/browse/screen/stream with the one-time pass in X-Orch-Pass (screenview.stream). Never in the address:
        that would reach a log or the history."""
        from . import browseview, screenview

        why = None if self._same_origin() else "forbidden"
        why = why or self._screen_refused()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        given = screenview.spend(self.headers.get("X-Orch-Pass") or "", self._browser_tag())
        if given is None:
            return self._send(403, screenview.NO_PASS.encode(), "text/plain; charset=utf-8")
        sock = getattr(self, "connection", None)
        if sock is not None:  # a page that stops reading: a write gives up after this, the view ends
            sock.settimeout(browseview.WRITE_TIMEOUT)

        def write(b: bytes) -> None:
            self.wfile.write(b)
            self.wfile.flush()

        signed_out = self._sign_in_watch()  # the rule of every open stream (ORCH-6113)
        with contextlib.suppress(OSError):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True
            screenview.stream(
                self.root,
                given,
                write,
                lambda: _client_gone(sock),
                signed_out,
                lambda: self._screen_refused() is None,
            )

    def _browse_screen(self, path: str):
        """POST /api/browse/screen/pass | input | act (screenview): the action fence, then _screen_refused, JSON only, a size
        cap, exactly these fields."""
        why = self._fence() or self._screen_refused()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        fields, most = BROWSE_SCREEN[path]
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= most:
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict) or set(body) != fields:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        from . import screenview

        tag = self._browser_tag()
        if path.endswith("/pass"):
            code, text = screenview.new_pass(self.root, body, tag, actions.actor_name(self.root))
        else:
            code, text = (screenview.send if path.endswith("/input") else screenview.act)(
                self.root, body, tag
            )
        kind = "application/json" if code == 200 else "text/plain; charset=utf-8"
        self._send(code, text.encode(), kind, {"Cache-Control": "no-store"})

    def _browse_stop(self):
        """POST /api/browse/stop {ticket, generation}: the person's Stop for that one browser (fence + session)."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= 1024:
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict) or set(body) != {"ticket", "generation"}:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        from . import browseview

        code, text = browseview.stop(self.root, str(body["ticket"]), body["generation"])
        self._send(code, text.encode(), "application/json" if code == 200 else "text/plain; charset=utf-8")

    def _browse_own(self, path: str):
        """POST /api/browse/sites {scope, ticket, add, remove, check}, /api/browse/open {address} (O-20, O-21) and
        /api/browse/locked {on} (ORCH-4538): the same checks as taking over a browser: the action fence, the person's own session, never an add-on
        frame, JSON only, a size cap, exactly these fields. Only a person changes which sites may open."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if getattr(self, "_frame", None) is not None:
            return self._send(403, b"Only the dashboard itself can do that.", "text/plain; charset=utf-8")
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if (
            self._other_person()
        ):  # which sites open is a setting, the browser runs on this computer (ORCH-4980)
            said = actions.BROWSE_OWNER_ONLY if path == "/api/browse/open" else actions.OWNER_ONLY
            return self._send(403, said.encode(), "text/plain; charset=utf-8")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        fields, most = BROWSE_OWN[path]
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= most:
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict) or set(body) != fields:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        from . import browseview

        if path == "/api/browse/open":
            code, text = browseview.open_own(self.root, body["address"])
        elif path == "/api/browse/locked":
            code, text = browseview.locked_change(self.root, body, self.orch_bin)
        elif path == "/api/browse/signins":
            code, text = browseview.signins_forget(self.root, body, self.orch_bin)
        else:
            code, text = browseview.sites_change(self.root, body, self.orch_bin)
        self._send(
            code,
            text.encode(),
            "application/json" if code == 200 else "text/plain; charset=utf-8",
            {"Cache-Control": "no-store"},
        )

    def _browse_person(self, path: str):
        """POST /api/browse/take {ticket, generation, page, epoch, action: take|renew|cancel}, /api/browse/give
        {ticket, generation, page, epoch} and /api/browse/input {ticket, generation, page, epoch, w, h, events}
        (ORCH-1495): the action fence (host, origin, no other site), the person's own session, never an add-on
        frame, JSON only, a size cap; page is the id its stream's hello gave (browseview.person)."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if getattr(self, "_frame", None) is not None:  # an add-on page never drives the helper's browser
            return self._send(403, b"Only the dashboard itself can do that.", "text/plain; charset=utf-8")
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        if (
            path != "/api/browse/give" and self._other_person()
        ):  # as typing into a helper's screen (ORCH-4980)
            return self._send(403, actions.BROWSE_OWNER_ONLY.encode(), "text/plain; charset=utf-8")
        cmd, fields, most = BROWSE_PERSON[path]
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= most:
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict) or set(body) != fields:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        from . import browseview

        code, text = browseview.person(self.root, cmd, body)
        self._send(
            code,
            text.encode(),
            "application/json" if code == 200 else "text/plain; charset=utf-8",
            {"Cache-Control": "no-store"},
        )

    def _term_post(self, path: str):
        """POST /api/term/input {ticket, data, page?}, /api/term/size {ticket, cols, rows, page?} and /api/term/typing
        {ticket, page, on} (one page types at a time, ORCH-883; page: the id its stream's hello gave): the person's own dashboard
        session (as /api/term/keys; the sign-in is the only check, R4.1a) and, for keys and taking the typing, the typing
        setting on (a size needs only the sign-in, ORCH-2461); only into a session a page of this server watches now
        (termbridge)."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        if path.endswith("/input") and self._type_refused():
            return
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        from . import termbridge

        want = (
            {"ticket", "data"}
            if path.endswith("/input")
            else {"ticket", "page", "on"}
            if path.endswith("/typing")
            else {"ticket", "cols", "rows"}
        )
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= termbridge.MAX_INPUT * 6 + 1024:  # a long paste, every character escaped in JSON
                raise ValueError
            body = json.loads(self.rfile.read(n))
            if (
                not isinstance(body, dict)
                or set(body) - {"page"} != want - {"page"}
                or not want <= set(body)
                or not isinstance(body["ticket"], str)
                or not isinstance(body.get("page", ""), str)
            ):
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        # giving the typing back: always; the box size too (ORCH-2461): a size is no key, so a watching page of the
        # signed-in person sizes the helper's screen also with typing off, and its lines no longer wrap at the pane
        off = (path.endswith("/typing") and body.get("on") is False) or path.endswith("/size")
        if not off and self._type_refused():  # taking the typing; giving it back and the size are open
            return
        root = self.root

        def may(plain: bool) -> str:
            """The setting, checked here and not only hidden in the page, for the very watch that takes the keys
            (termbridge asks it under that watch's lock); the plain terminal has its own switch (ORCH-261)."""
            if off or _typing_allowed(root, plain):
                return ""
            return TERMINAL_OFF if plain else TYPING_OFF

        if not off and not _typing_allowed(root) and not _typing_allowed(root, True):
            return self._send(
                403, TYPING_OFF.encode(), "text/plain; charset=utf-8"
            )  # both off: nothing to look up
        if path.endswith("/input"):
            code, text = termbridge.type_text(body["ticket"], body["data"], body.get("page"), may)
        elif path.endswith("/typing"):
            code, text = termbridge.claim(body["ticket"], body["page"], body["on"], may)
        else:
            code, text = termbridge.resize(body["ticket"], body["cols"], body["rows"], body.get("page"), may)
        self._send(code, text.encode(), "application/json" if code == 200 else "text/plain; charset=utf-8")

    def _reach_get(self, path: str, query: str):
        """What Settings > Computers shows of a customer's network, and the customer's letter as a download."""
        if not self._owner_session():
            return self._send(200, b'{"owner_only": true}', "application/json", {"Cache-Control": "no-store"})
        if path == "/api/reach":
            doc = reachops.status(self.orch_bin, self.root)
            if doc is None:  # never "none yet" for a list that was not read
                return self._send(503, b"The list could not be read.", "text/plain; charset=utf-8")
            return self._send(
                200, json.dumps(doc).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        got = reachops.ok_file(self.orch_bin, self.root, (parse_qs(query).get("customer") or [""])[0])
        if got is None:
            return self._send(404, b"This file is not there any more.", "text/plain; charset=utf-8")
        hdr = {
            "Content-Disposition": ticketfiles.download_disposition(got[0]),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        }
        return self._send(200, got[1], "application/octet-stream", hdr)

    def _owner_value(self, ask, refused):
        """A secret value for the owner's eyes: POST /api/chat/key (ORCH-4590, Show or Copy on a connection or key
        card in Chat) and POST /api/copy-code (ORCH-5201, the encrypted copy's recovery code). The owner's own
        session only (the sign-in link's or the owner's own sign-in, never an add-on page's pass or another
        person's token login); the answer is never stored or cached and nothing logs the value."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if not self._owner_session():
            return self._send(403, refused.encode(), "text/plain; charset=utf-8")
        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= 1024:
                raise ValueError
            args = json.loads(self.rfile.read(n))
        except (ValueError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        try:
            code, text, out = ask(self.root, self.orch_bin, args, session=True)
        except actions.BadRequest as e:
            return self._send(400, str(e).encode(), "text/plain; charset=utf-8")
        except actions.NeedsPerson as e:
            return self._send(403, str(e).encode(), "text/plain; charset=utf-8")
        except actions.Unavailable as e:
            return self._send(503, str(e).encode(), "text/plain; charset=utf-8")
        if code != 200:
            return self._send(code, text.encode(), "text/plain; charset=utf-8")
        return self._send(
            200,
            json.dumps(out).encode(),
            "application/json",
            {"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    def _voice_words(self):
        """POST /api/voice/words (ORCH-696): the sound of the message box's microphone in, its words out, through
        the connected speech service (voice.py). The person's own dashboard session only, as typing; nothing is sent on."""
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if not self._can_act():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        from . import voice

        try:
            n = int(self.headers.get("Content-Length") or "")
            if not 0 < n <= voice.MAX_AUDIO:
                raise ValueError
        except ValueError:
            return self._send(413, voice.LONG.encode(), "text/plain; charset=utf-8")
        try:
            audio = self._read_body(n)
        except (OSError, ValueError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        if audio is None:
            self.close_connection = True
            return self._send(503, BIG_BUSY.encode(), "text/plain; charset=utf-8")
        code, body, kind = voice.words(
            self.root, self.orch_bin, audio, self.headers.get("Content-Type") or ""
        )
        self._send(code, body, kind)

    def _read_body(self, n: int) -> bytes | None:
        """A big body (one at a time in memory, _BIG_READS), read in slices under a total deadline (ORCH-3705: the
        socket timeout is per read, so a trickle of one byte every few seconds held the slot for hours). None when
        the slot stays taken for BIG_WAIT s. Raises ValueError when the body is cut short or comes too slowly."""
        if not _BIG_READS.acquire(timeout=BIG_WAIT):
            return None
        try:
            end = time.monotonic() + BIG_GRACE + n / BIG_MIN_RATE
            parts, left = [], n
            read = getattr(
                self.rfile, "read1", self.rfile.read
            )  # read1: what has come, so the deadline is seen
            while left > 0:
                if time.monotonic() > end:
                    raise ValueError("too slow")
                chunk = read(min(left, 1 << 16))
                if not chunk:
                    raise ValueError("cut short")
                parts.append(chunk)
                left -= len(chunk)
            return b"".join(parts)
        finally:
            _BIG_READS.release()

    def _retired_bookmark(self):
        """GET /go/<anything>: the standing sign-in link (a bookmark) is retired (ORCH-3034, Login 4). Every such
        address leads to the sign-in page, which says the bookmark no longer works and how to sign in now. The
        old secret is never read or compared (its file is removed when the dashboard starts), so the answer is the
        same for every address and nothing signs in from it. The secret leaves the address bar with the
        redirect."""
        self._send(
            303,
            b"",
            "text/plain",
            {"Location": "/#signin=bookmark", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"},
        )

    def _device_link(self):
        """Mint the existing single-use launch link from a signed-in dashboard, never on a GET. Only the
        sign-in link's own session may: the new link opens that same session, so any other sign-in (password and
        code, an outside account, a retired token's last session) must never get one."""
        why = self._fence()
        if why or getattr(self, "_frame", None) or not self._launch_session():
            # a token login IS signed in: "Sign in" would send it in a circle (ORCH-2571)
            said = (
                tokenlogin.NO_DEVICE_LINK
                if tokenlogin.current(self, need_page=False)
                else DEVICE_LINK_SIGN_IN
            )
            return self._send(403, said.encode(), "text/plain; charset=utf-8")
        from orch import pagelaunch, services

        base = pagelaunch.remote_base(self.root, "dashboard")
        closed = services.network_problems(self.root, "dashboard", os.getpid())
        if closed:  # no link to an address that did not open (ORCH-5419); the page shows a 403's sentence
            return self._send(403, " ".join(closed).encode(), "text/plain; charset=utf-8")
        token = pagelaunch.write_launch_token(self.root, "dashboard", life=pagelaunch.PRINTED_LIFE)
        if not token:
            return self._send(503, b"The link could not be made. Try again.", "text/plain")
        return self._send(
            200,
            json.dumps(
                {
                    "fragment": "#launch=" + token,
                    "base": base,
                    "valid_seconds": pagelaunch.PRINTED_LIFE,
                }
            ).encode(),
            "application/json",
            {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    def _session_post(self):
        """POST /session: the page hands over the one-time sign-in token it got in the URL fragment; the server
        spends it and sets the session cookie (H1). Same fence as an action, from any computer."""
        why = self._fence(at_login=True)
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        try:
            n = int(self.headers.get("Content-Length") or "")
            body = json.loads(self.rfile.read(n)) if 0 < n <= 300 else None
        except (ValueError, OSError, RecursionError):
            body = None
        if (
            isinstance(body, dict) and "login" in body
        ):  # a retired login token (ORCH-3034): how to sign in now
            return self._send(410, tokenlogin.TOKEN_RETIRED.encode(), "text/plain; charset=utf-8")
        if self.session is None:
            return self._send(403, b"forbidden", "text/plain")
        token = body.get("token") if isinstance(body, dict) else None
        from orch.pagesession import KEPT

        cookie = self.session.launch(token, tokenlogin.device(self), self.headers, self._page_port())
        if not cookie:
            return self._send(403, _link_msg(self.session, "dashboard"), "text/plain; charset=utf-8")
        if cookie == KEPT:  # this browser is signed in already (its own link opened again): it stays as it is
            return self._send(
                200, json.dumps({"kept": True}).encode(), "application/json", {"Cache-Control": "no-store"}
            )
        # the cookie plus the page secret (PAGE_HEADER); the page keeps the secret in its localStorage
        from orch.pagesession import set_cookie_header

        cookie_line = set_cookie_header(
            "dashboard", self._page_port(), cookie, self.session.cookie_life(cookie)
        )
        self._send(
            200,
            json.dumps({"secret": self.session.secret_for(cookie)}).encode(),
            "application/json",
            {"Set-Cookie": cookie_line + tokenlogin.secure_attr(self), "Cache-Control": "no-store"},
        )

    def _inbox_file(self, mid: str, name: str):
        """ORCH-4001: the Inbox copy of a file, byte for byte. Only a picture, PDF or recording orch itself
        recognised is shown inline (ORCH-6720); any other file (office, HTML, text) is a download, sandboxed,
        never run on the page."""
        from orch import inbox_drop
        from orch.errors import Refused

        try:
            p, inline = inbox_drop.file_info(self.root, mid, name)
            raw = p.read_bytes()
        except (Refused, OSError):
            return self._send(404, b"not found", "text/plain")
        mime = inbox_drop._mime(raw[:200000], name)
        inline = inline and mime in inbox_drop.INLINE + inbox_drop.PLAYED
        hdr = {
            "Content-Disposition": ticketfiles.download_disposition(name, inline=inline),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        }
        csp = "sandbox; default-src 'none'"
        if inline and mime == "application/pdf":
            csp = chatfiles.PDF_CSP  # a sandbox would stop the browser's own PDF viewer (as /api/file)
        if inline and mime.startswith("audio/"):
            csp = chatfiles.MEDIA_CSP
            hdr["Accept-Ranges"] = "bytes"
            rng = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", self.headers.get("Range") or "")
            if rng and raw and (rng.group(1) or rng.group(2)):  # Safari plays sound only with byte ranges
                size = len(raw)
                if rng.group(1):
                    a = int(rng.group(1))
                    b = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
                else:
                    a, b = max(0, size - int(rng.group(2))), size - 1
                if a >= size or a > b:
                    return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
                hdr["Content-Range"] = f"bytes {a}-{b}/{size}"
                return self._send(206, raw[a : b + 1], mime, hdr, csp=csp)
        return self._send(200, raw, mime if inline else "application/octet-stream", hdr, csp=csp)

    def _chat_peer_file(self, mid: str):
        """ORCH-5126: the file another workspace sent with a message of a conversation, for the chip in Chat.
        Always a download, never shown or run on the page: it is data from outside."""
        from .mobile import peer_file

        got = peer_file(self.root, mid)
        if got is None:
            gone = "This file can no longer be fetched. Ask the workspace to send it again."
            return self._send(404, gone.encode(), "text/plain; charset=utf-8", {"Cache-Control": "no-store"})
        name, raw = got
        hdr = {
            "Content-Disposition": ticketfiles.download_disposition(name),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        }
        return self._send(200, raw, "application/octet-stream", hdr)

    def _space_file(self, sid: str, name: str, download: bool = False):
        """ORCH-4224: a to-do's file in its space's folder, byte for byte. Only a picture is shown inline (sandboxed,
        never sniffed); any other file is a download."""
        try:
            from orch import safefile, spaces, tickets
        except ImportError:
            return self._send(404, b"not found", "text/plain")
        try:
            # ORCH-4981: the one reader for tampered files: no hard link, no more than one attached file may hold
            ok = spaces._file(self.root, sid, name) is not None
            raw = safefile.read_space_file(self.root, sid, name, tickets.ATTACH_MAX) if ok else None
        except Exception:  # noqa: BLE001 - a bad name or an unreadable file: not found
            raw = None
        if raw is None:
            return self._send(404, b"not found", "text/plain")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        mime = {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "gif": "image/gif",
            "webp": "image/webp",
        }.get(ext)
        magic = {
            "image/png": raw[:8] == b"\x89PNG\r\n\x1a\n",
            "image/jpeg": raw[:3] == b"\xff\xd8\xff",
            "image/gif": raw[:6] in (b"GIF87a", b"GIF89a"),
            "image/webp": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP",
        }
        inline = bool(mime) and magic.get(mime, False) and not download
        hdr = {
            "Content-Disposition": ticketfiles.download_disposition(name, inline=inline),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        }
        return self._send(200, raw, mime if inline else "application/octet-stream", hdr)

    def do_POST(self):
        self._trace()
        path = self.path.split("?", 1)[0]
        self._frame_begin(path)
        if path == "/api/frame-pass":
            return self._frame_pass_post()
        if self._frame_bad:
            return self._frame_refused()
        if path == "/session/device-link":
            return self._device_link()
        if path == "/session":
            return self._session_post()
        if path in pwlogin.ROUTES:  # name, password and authenticator code (ORCH-3035)
            return pwlogin.post(self, path)
        if path == relaylogin.START:  # sign in through the outside sign-in page (ORCH-3033)
            return relaylogin.start_post(self)
        if path == relaylogin.FINISH:  # the way back's page finishes the sign-in (ORCH-3867)
            return relaylogin.finish_post(self)
        if path == "/session/profile":  # the profile picker is retired (ORCH-3034)
            return self._send(410, tokenlogin.PROFILE_RETIRED.encode(), "text/plain; charset=utf-8")
        if path in ("/session/logout", "/session/end"):
            why = self._fence()
            if why:
                return self._send(403, why.encode(), "text/plain; charset=utf-8")
            if path == "/session/end":  # Settings > Sign-in: sign out one device or every device (ORCH-3032)
                return tokenlogin.end_post(self)
            return tokenlogin.logout_post(self)
        if path == "/api/file-opened":
            return self._file_opened()
        if path == "/api/places/hidden":  # ORCH-4525: Hide and Show in the switcher
            why = self._fence()
            if why:
                return self._send(403, why.encode(), "text/plain; charset=utf-8")
            return relaylogin.places_hide_post(self)
        if path == "/api/term/keys":
            return self._term_keys()
        if path == "/api/term/confirm":
            return self._term_confirm()
        if path == "/api/browse/stop":
            return self._browse_stop()
        if path in BROWSE_PERSON:  # take over and give back (ORCH-1495)
            return self._browse_person(path)
        if path in BROWSE_OWN:  # the allowed sites and the person's own browser (O-20, O-21)
            return self._browse_own(path)
        if path in BROWSE_SCREEN:  # the workspace's one browser, watch or control (ORCH-4536)
            return self._browse_screen(path)
        if path in ("/api/term/input", "/api/term/size", "/api/term/typing"):
            return self._term_post(path)
        if path == "/api/voice/words":
            return self._voice_words()
        if path == "/api/chat/key":
            return self._owner_value(
                actions.chat_key, "Only the workspace owner sees a kept password, signed in here."
            )
        if path == "/api/copy-code":
            return self._owner_value(
                actions.copy_code, "Only the workspace owner sees the recovery code, signed in here."
            )
        if path in ("/api/diag", "/api/diag/report", "/api/diag/open", "/api/diag/share"):
            return self._diag_post(path)
        px = PROXY.fullmatch(path)
        if path != "/api/act" and not (px and px.group(2) == "/api/act"):
            return self._refuse()
        why = self._fence()
        if why:
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if px:
            # ORCH-3700: an add-on acts on a POST only for someone who may act here (the person's session, a token
            # login's picked profile, or a frame pass that may act): the add-on's own fence sees only our Origin.
            if not self._can_act():
                from orch.pagesession import SIGNIN_MSG

                return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
            return self._proxy("POST", px.group(1), px.group(2), "")
        _PORTS.clear()  # an action may start, stop or restart add-ons: every port is looked up live next time
        self.puller.forget()  # and change what an add-on's view says: the next open pulls it again
        sessionlist.forget()  # and start, stop or reopen a session: its ticket's list is read again
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._refuse_type()
        try:
            n = int(self.headers.get("Content-Length") or "")
            # The limit comes from the header (checked before the body is read); the body must say the same op.
            claimed = self.headers.get("X-Orch-Op")
            limit = MAX_BIG_BODY if claimed in BIG_OPS else MID_BODY if claimed in MID_OPS else MAX_BODY
            if not 0 < n <= limit:
                raise ValueError
            if n > MAX_BODY and self._frame is None and not self._signed_in():
                # ORCH-3705: a big body is read only for a signed-in browser (or an add-on page's pass); one slow
                # unsigned upload held the one big-read slot for hours
                from orch.pagesession import SIGNIN_MSG

                self.close_connection = True  # the unread body never reaches the next request
                return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
            raw = self._read_body(n) if n > MAX_BODY else self.rfile.read(n)
            if raw is None:
                self.close_connection = True
                return self._send(503, BIG_BUSY.encode(), "text/plain; charset=utf-8")
            body = json.loads(raw)
            if not isinstance(body, dict) or set(body) - {"op", "args"}:
                raise ValueError
            if claimed is not None and body.get("op") != claimed:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self._send(400, b"That request could not be read.", "text/plain; charset=utf-8")
        if not isinstance(body.get("op"), str):  # a list or object as op (ORCH-3704): unhashable below
            return self._send(400, b"That action is not available.", "text/plain; charset=utf-8")
        if (
            self._frame is not None
        ):  # an add-on page's pass: only that add-on's own list of actions (review M1)
            why = framepass.op_refusal(self._frame[0], body)
            if why:
                return self._send(403, why.encode(), "text/plain; charset=utf-8")
        op_name = re.sub(r"[^A-Za-z0-9_.-]", "?", str(body.get("op"))[:40])
        args = body.get("args")
        tid0 = args.get("ticket") if isinstance(args, dict) else None
        self._act = (
            op_name,
            time.monotonic(),
            tid0 if isinstance(tid0, str) and actions.TID.fullmatch(tid0) else None,
        )
        from . import update as _update

        if self._frame is None and not self._signed_in():
            from orch.pagesession import SIGNIN_MSG

            return self._send(403, self._refused_text(SIGNIN_MSG).encode(), "text/plain; charset=utf-8")
        actions.REQUEST_SESSION.set(self._browser_tag())
        session = self._can_act()  # a retired token's last session: as the profile it picked (REQUEST_PERSON)
        launch = self._launch_session()
        if str(body.get("op") or "").startswith(actions.PEOPLE_OPS) and (
            self._frame is not None or not launch
        ):
            # the people list is the owner's at this computer: the sign-in link's session only (ORCH-1486)
            return self._send(403, actions.PEOPLE_OWNER_ONLY.encode(), "text/plain; charset=utf-8")
        if body.get("op") in actions.LOCAL_RUN_OPS and (
            self._frame is not None or not (launch or self._owner_session())
        ):
            # a "!" line is a shell with the owner's logins and keys: the sign-in link's session or the owner's
            # own password or remote sign-in only (ORCH-3279, ORCH-4350); never another person or a page's pass
            return self._send(403, actions.LOCAL_RUN_OWNER_ONLY.encode(), "text/plain; charset=utf-8")
        if self._frame is None and not launch and self._owner_session():
            actions.REQUEST_OWNER.set(True)  # the owner's own sign-in (ORCH-4350): run_op does not refuse it
        if body.get("op") in actions.OWNER_ONLY_OPS and (self._frame is not None or not launch):
            return self._send(403, actions.WEB_APP_OWNER_ONLY.encode(), "text/plain; charset=utf-8")
        if body.get("op") == "addon.link":
            # outside code that runs as the owner: the sign-in link's session only (ORCH-4320); one made in this
            # workspace: any sign-in of the owner (ORCH-5304); never a page's pass
            top = self._frame is None
            why = actions.addon_link_refusal(
                body.get("args"), link=top and launch, owner=top and self._owner_session()
            )
            if why:
                return self._send(403, why.encode(), "text/plain; charset=utf-8")
        if self._other_person() and not actions.everyone_may(body.get("op"), body.get("args"), self.root):
            why = actions.owner_only_why(body.get("op"))  # ORCH-4980
            return self._send(403, why.encode(), "text/plain; charset=utf-8")
        tok = None if launch or self._frame is not None else tokenlogin.current(self, need_page=True)
        # a password, outside-account or (retired) token sign-in acts as its own person, never the computer's "You: ..."
        if tok is not None and body.get("op") == "person.set":
            return self._token_person(body)
        if not session:
            # every op needs the page key (ORCH-4978): the cookie alone, or a pass that may not act, names no person,
            # and the command would run as the computer's own person
            from orch.pagesession import SIGNIN_MSG

            person = self._frame is None and tokenlogin.current(self, need_page=False)
            said = SIGNIN_MSG if person else self._refused_text(SIGNIN_MSG)
            return self._send(403, said.encode(), "text/plain; charset=utf-8")
        # no automatic update starts during a person's click (or right after it), and no full build of the state
        with _update.click(), self.server.state_cache.clicking():
            return self._act_run(body, op_name, session)

    def _token_person(self, body):
        """person.set from a browser signed in as its own person: never the computer's "You: ..."
        (that would change who every other browser acts as)."""
        return self._send(400, tokenlogin.PROFILE_RETIRED.encode(), "text/plain; charset=utf-8")

    def _run_once(self, body, session: bool):
        """actions.run_op, once per click id (X-Orch-Act-Id, ORCH-580): a repeat of an id that was done gets the
        first result and runs nothing (a retry after a lost answer, a double click); a repeat of an id still
        running waits for it. A request without an id runs as before."""
        op, args = body.get("op"), body.get("args", {})
        act_id = self.headers.get("X-Orch-Act-Id") or ""
        if not actids.ID.fullmatch(act_id):
            return actions.run_op(self.root, self.orch_bin, op, args, session=session)
        mem = self.server.act_ids
        caller = self._act_caller(session)
        what = mem.what(op, args)  # keyed with this run's random value: args can hold a password
        while True:
            entry, first = mem.claim(act_id, str(op), caller, what)
            if first:
                break
            if entry.caller != caller or entry.op != str(op):  # an id is only ever answered to who sent it
                raise actions.BadRequest("That request could not be read. Reload the page and try again.")
            if entry.what != what:  # the same id with other contents: never run it as well, never answer it
                raise actions.BadRequest(
                    "This was already sent with other contents. Close this window and look in the ticket list."
                )
            if not entry.done.wait(actids.WAIT):
                raise actions.Unavailable("This is still being saved. Wait a moment, then look again.")
            if entry.result is not None:
                self._act_log(f"{entry.op} repeat answered with the first result")
                return entry.result
        result = None
        try:
            result = actions.run_op(self.root, self.orch_bin, op, args, session=session)
        finally:
            mem.finish(entry, result, act_reply(body, result[2]) if result and result[0] == 200 else None)
        return result

    def _act_caller(self, session: bool) -> tuple:
        """Who sends a click (ORCH-580): with the person's session or not, through which add-on page's pass, and
        which person signed in (ORCH-4981: two people are two callers; the same person signed in again is one)."""
        frame = getattr(self, "_frame", None)
        tok = getattr(self, "_frame_tok", None) if frame else tokenlogin.current(self, need_page=False)
        who = (tok.get("door"), tok.get("person")) if tok else None
        return (bool(session), frame[0] if frame else None, who)

    def _send_state(self, state: dict, reply: dict):
        """A click's answer: the state plus the click's own few keys. The page says which revision it holds
        (X-Orch-Have): then only what changed since (ORCH-580: the whole state, about 6 MB on a big workspace, was
        cut on a slow remote link). Gzipped when the browser takes it."""
        have = (self.headers.get("X-Orch-Have") or "")[:200]
        out = self.server.state_cache.answer(state, have) if have else state
        if out is state:
            out = {**state, **reply}
        elif reply:  # a delta: the click's keys ride in it as set keys (the page keeps only the listed keys)
            out["set"] = {**out["set"], **reply}
            out["keys"] = [*out["keys"], *(k for k in reply if k not in out["keys"])]
            out["reply"] = list(
                reply
            )  # which set keys are the click's own (kept when the delta does not fit)
        body = json.dumps(out).encode()
        hdr = {"X-Orch-Boot": self.server.act_ids.boot}
        if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            import gzip

            body = gzip.compress(body, 3)
            hdr.update({"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        self._send(200, body, "application/json", hdr)

    def _decided_already(self, body) -> bool:
        """A refused answer to a card that is decided already (answered elsewhere, taken back, out of Review): the
        page says so and goes on (ORCH-6431), and the copy that still showed it is put right for every page."""
        a = body.get("args")
        if body.get("op") not in actions.CARD_OPS or not isinstance(a, dict):
            return False
        tid, key = a.get("ticket"), a.get("key" if body.get("op") == "review.answer" else "question")
        if not (isinstance(tid, str) and actions.TID.fullmatch(tid) and isinstance(key, str)):
            return False
        from .data import card_closed

        if not card_closed(self.root, tid, key):
            return False
        cache = getattr(self.server, "state_cache", None)
        if cache is not None:
            threading.Thread(target=cache.follow_cards, args=([tid],), daemon=True).start()
        return True

    def _act_run(self, body, op_name, session: bool):
        self._act_log(f"{op_name} start")
        if getattr(self.server, "state_cache", None) is not None:
            self.server.state_cache.active()  # ORCH-3671: somebody works on the page, builds are prompt again
        try:
            if body.get("op") == "update.start":  # the Update button in Settings
                from . import update

                if not session:
                    raise actions.NeedsPerson(actions.SIGNIN)
                args = body.get("args") or {}
                to = args.get("to") if isinstance(args, dict) else None
                if not update.target_ok(to):
                    raise actions.BadRequest("Choose release, development build or a release number.")
                code, text = update.start_update(
                    self.root,
                    self.orch_bin,
                    actions.human_env(self.root, self.orch_bin),
                    session=self.session,
                    to=to,
                )
                return self._send(code, text.encode(), "text/plain; charset=utf-8")
            if (
                body.get("op") == "dashboard.restart"
            ):  # Restart dashboard in Settings (a person only, ORCH-3781)
                from . import update

                if not session:
                    raise actions.NeedsPerson(actions.SIGNIN)
                code, text = update.start_restart(
                    self.root,
                    self.orch_bin,
                    actions.human_env(self.root, self.orch_bin),
                    session=self.session,
                )
                return self._send(code, text.encode(), "text/plain; charset=utf-8")
            if body.get("op") == "tools.update":  # Update on one tool in Settings (a person only)
                from . import update

                if not session:
                    raise actions.NeedsPerson(actions.SIGNIN)
                args = body.get("args") or {}
                code, text = update.start_tool_update(
                    self.root,
                    self.orch_bin,
                    actions.human_env(self.root, self.orch_bin),
                    args.get("name") if isinstance(args, dict) else None,
                )
                return self._send(code, text.encode(), "text/plain; charset=utf-8")
            if body.get("op") == "addon.add":  # several add-ons in one run (ORCH-1739): 202 + the job at once
                if not session:
                    raise actions.NeedsPerson(actions.SIGNIN)
                code, text, job = actions.addon_add(self.root, self.orch_bin, body.get("args"))
                hdr = {"X-Orch-Boot": self.server.act_ids.boot, "Cache-Control": "no-store"}
                if code != 202:  # refused: nothing restarts, so no hand-over is armed
                    return self._send(code, text.encode(), "text/plain; charset=utf-8", hdr)
                # only now: the run restarts this server at its end (after its install, never this quick)
                _arm_resume(self.root, self.session)
                return self._send(202, json.dumps({"job": job}).encode(), "application/json", hdr)
            if body.get("op") in RESTARTING_OPS and session:
                _arm_resume(self.root, self.session)
            code, text, extra = self._run_once(body, session)
        except actions.NeedsPerson as e:
            msg = self._refused_text(str(e))
            return self._send(403, msg.encode(), "text/plain; charset=utf-8")
        except actions.BadRequest as e:
            return self._send(400, str(e).encode(), "text/plain; charset=utf-8")
        except actions.Unavailable as e:
            return self._send(503, str(e).encode(), "text/plain; charset=utf-8")
        except (
            ValueError
        ) as e:  # a text subprocess cannot pass on (NUL, lone surrogate; ORCH-3704): still an answer
            self._act_log(f"{op_name} refused: {type(e).__name__}")
            return self._send(400, actions.UNSENDABLE.encode(), "text/plain; charset=utf-8")
        if code != 200:
            hdr = {"X-Revision": str(extra["revision"])} if extra and "revision" in extra else None
            if extra and isinstance(
                extra.get("held"), dict
            ):  # ORCH-3412: a refused start the page can take over
                hdr = {"X-Orch-Held": json.dumps(extra["held"], ensure_ascii=True)}
            elif extra and extra.get(
                "keep_key"
            ):  # Keep it as a key (ORCH-3022): the name offered, never a value
                hdr = {"X-Orch-Keep-Key": str(extra["keep_key"])}
                if isinstance(extra.get("keep_part"), int):  # ORCH-4312: which part of an epic holds it
                    hdr["X-Orch-Keep-Part"] = str(extra["keep_part"])
            if self._decided_already(body):
                hdr = {**(hdr or {}), "X-Orch-Decided": "1"}
            return self._send(code, text.encode(), "text/plain; charset=utf-8", hdr)
        tid = (body.get("args") or {}).get("ticket") if isinstance(body.get("args"), dict) else None
        if isinstance(extra, dict) and body.get("op") in ("ticket.new", "ticket.paste"):
            tid = extra.get("id")  # the new ticket
        state = None
        renew = _renew_answer(extra) if str(body.get("op")).startswith("logins.") else None
        reply = act_reply(body, extra)
        signin = reply.get("signin_result")
        if signin is not None and signin["state"] != "done":
            state = dict(self.server.state_cache.get()[0])  # polled while the person signs in
        if renew is not None and renew["state"] not in RENEWED:
            state = dict(
                self.server.state_cache.get()[0]
            )  # polled while the sign-in runs: nothing else changed
        if state is None and body.get("op") in LEAN_OPS:
            # A workspace text changes no ticket: answer with the cached state at once (a full rebuild took 10 s on a
            # big workspace and kept "Sending…" on screen), never as the new cache.
            state = dict(self.server.state_cache.get()[0])
        elif state is None and body.get("op") in MESSAGE_OPS:
            state = dict(self.server.state_cache.get()[0])
            self.server.state_cache.kick(urgent=True)  # the ticket and its run, for every open page, soon
        elif state is None and body.get("op") in SETTINGS_OPS:
            op = body.get("op")  # the quick copy is stored before the reply's own keys are added
            state = self.server.state_cache.patch(
                lambda held: patch_settings(self.root, self.orch_bin, held, op)
            )
        elif (
            state is None
            and isinstance(tid, str)
            and actions.TID.fullmatch(tid)
            and body.get("op") not in WIDE_OPS
        ):
            # A click on one ticket (accept, answer, save, a task ...): the cached state with that ticket read again,
            # at once; the full build runs in the background (ORCH-102: a click waited seconds for it).
            state = self.server.state_cache.patch_click(tid)
        if state is None:
            look = self.server.state_cache.look()  # before the read: a change during it makes the copy stale
            state = load_state(
                self.root,
                orch_bin=self.orch_bin,
                fresh=True,
                with_settings=True,
                parts=self.server.state_cache.parts_now(fresh=True),
            )
            self.server.state_cache.invalidate(state, look)  # before the reply's own keys are added
        self._send_state(state, reply)


RENEWED = (
    "done",
    "works",
    "soon",
)  # the login works again: the page reads the whole state (the warning goes)
_RENEW_STATES = (
    "none",
    "starting",
    "link",
    "checking",
    "done",
    "failed",
    "stopped",
    "works",
    "soon",
    "renew",
)


def act_reply(body: dict, extra) -> dict:
    """The few keys a click's answer carries next to the state (the new ticket's id, the files kept with it, an
    add-on's answer ...). Kept with the click's id too, so a lost answer can be asked for again (ORCH-580)."""
    reply: dict = {}
    renew = _renew_answer(extra) if str(body.get("op")).startswith("logins.") else None
    if renew is not None:  # the Renew window's answer (ORCH-46): a few plain facts, never a code or a key
        reply["renew_result"] = renew
    if str(body.get("op")).startswith("mcp.signin."):  # the Sign in window of an MCP server (ORCH-4619)
        reply["signin_result"] = _signin_answer(extra)
    # the card of an add-on from a link, or its result (ORCH-4320)
    if body.get("op") == "addon.link" and isinstance(extra, dict):
        reply["addon_link"] = extra
    if body.get("op") == "chat.send_ws" and isinstance(extra, dict):
        reply["chat_dm_result"] = extra
    if body.get("op") == "mcp-app.call" and isinstance(
        extra, dict
    ):  # ORCH-4671: what the app's server answered
        reply["mcp_app_result"] = extra
    if body.get("op") == "space.new" and isinstance(extra, dict) and isinstance(extra.get("space"), dict):
        sid = extra["space"].get("id")  # ORCH-4224: the page opens the new space
        if isinstance(sid, str) and re.fullmatch(r"s_[a-z0-9]{6,16}", sid):
            reply["space"] = {"id": sid}
    if body.get("op") == "space.run" and isinstance(extra, dict) and isinstance(extra.get("items"), list):
        # ORCH-4502: what each one did (started, waits for a free helper, waits for another), for the toast and rows
        reply["run_now"] = {
            "items": [
                {
                    "item": str(x.get("item"))[:20],
                    "key": str(x.get("key") or "")[:40],
                    "state": x.get("state") if x.get("state") in ("started", "line", "after") else "line",
                }
                for x in extra["items"][:20]
                if isinstance(x, dict)
            ]
        }
    if (
        body.get("op") == "run.start"
        and isinstance(extra, dict)
        and isinstance(extra.get("holder_ended"), str)
    ):
        reply["holder_ended"] = extra["holder_ended"][:300]  # ORCH-3412: the earlier outside session ended
    if body.get("op") == "workspace.propose" and isinstance(extra, dict):
        # a proposal only, shown in the edit fields; the page saves it with workspace.set after the person's Save
        tags = extra.get("tags") if isinstance(extra.get("tags"), list) else []
        reply["proposal"] = {
            "name": str(extra.get("name") or "")[:60],
            "description": str(extra.get("description") or "")[:280],
            "tags": [str(t)[:24] for t in tags if isinstance(t, str)][:4],
            "icon": str(extra["icon"])[:32] if isinstance(extra.get("icon"), str) else None,
        }
    if body.get("op") == "config.agent.test" and isinstance(
        extra, dict
    ):  # the answer of the try, plain words only
        reply["test"] = {
            "name": str(extra.get("name"))[:40],
            "ok": extra.get("ok") is True,
            "reason": str(extra.get("reason") or "")[:300],
        }
    if (
        body.get("op") == "addon.act" and isinstance(extra, dict) and isinstance(extra.get("changes"), list)
    ):  # refresh
        reply["act_result"] = {"changes": len(extra["changes"]), "say": str(extra.get("say") or "")[:300]}
    if body.get("op") == "addon.act" and isinstance(extra, dict):
        # the add-on's own answer to this click (a Sync card's status, a check): shown as plain text only
        answer = json.dumps(extra)
        if len(answer) <= 32_768:
            reply["act_answer"] = {
                "addon": str((body.get("args") or {}).get("addon"))[:32],
                "answer": extra,
            }
    if (
        body.get("op") in ("card.run", "card.term")
        and isinstance(extra, dict)
        and isinstance(extra.get("ok"), bool)
    ):
        # Run it now (ORCH-848): what the command printed, for the card to show (plain text, capped)
        reply["run_result"] = {
            "ok": extra["ok"],
            "exit": extra["exit"] if type(extra.get("exit")) is int else None,
            "output": str(extra.get("output") or "")[:8000],
            "error": str(extra.get("error") or "")[:400],
            "answered": extra.get("answered") is True,
        }
        term = extra.get("terminal")
        if (
            extra.get("in_terminal") is True
            and isinstance(term, str)
            and re.fullmatch(r"t_[a-z0-9]{6,16}", term)
        ):
            # a sign-in card (ORCH-865): its sign-in started in the plain terminal; the page opens that session
            reply["run_result"].update(in_terminal=True, terminal=term)
    if body.get("op") == "chat.say" and isinstance(extra, dict) and extra.get("talk") is True:
        reply["talk_result"] = {
            "id": str(extra.get("id") or "")[:64]
        }  # ORCH-7040: Start the work again names it
    if (
        body.get("op") in ("chat.say", "chat.start")
        and isinstance(extra, dict)
        and isinstance(extra.get("send"), dict)
        and isinstance((body.get("args") or {}).get("ticket"), str)
    ):  # a ticket chat (Chats page): what was done with the words for its helper, as run.send says it
        started = extra.get("again")
        if isinstance(started, dict) and isinstance(started.get("id"), str):  # ORCH-7040: Undo names it
            reply["again_result"] = {"id": started["id"][:64], "from": str(started.get("from") or "")[:20]}
        extra = {**extra["send"]}
        body = {**body, "op": "run.send"}
    if body.get("op") == "chat.unstart" and isinstance(extra, dict):
        reply["unstart_result"] = {
            "status": str(extra.get("status") or "")[:20],
            "read": extra.get("read") is True,
        }
    if body.get("op") == "run.send" and isinstance(extra, dict):
        # what orch did with the person's message: delivered to the agent now, or queued for it (an id). The
        # embedded Factory page says "Sent" only on one of these, never on a bare 200.
        sid, dlv, st = extra.get("id"), extra.get("delivered"), extra.get("state")
        reply["send_result"] = {
            "id": sid[:64] if isinstance(sid, str) and sid else None,
            "delivered": dlv if type(dlv) is int and dlv > 0 else 0,
            "state": st[:20] if isinstance(st, str) else None,
        }
    if body.get("op") == "run.continue" and isinstance(extra, dict):
        # ORCH-3272: a stopped helper goes on (starting) or its start waits in line (queued) with the message
        st, ag = extra.get("state"), extra.get("agent")
        reply["continue_result"] = {
            "state": st if st in ("starting", "queued", "failed") else None,
            "agent": ag[:40] if isinstance(ag, str) else None,
            "again": extra.get("again") is True,
        }
    if (
        body.get("op") == "chat.term"
        and isinstance(extra, dict)
        and isinstance(extra.get("terminal"), str)
        and re.fullmatch(r"t_[a-z0-9]{6,16}", extra["terminal"])
        and isinstance(extra.get("job"), str)
        and re.fullmatch(r"j_[a-z0-9]{10}", extra["job"])
    ):  # ORCH-4307: Run here's window (the chat mounts its terminal under the command) and its job
        reply["term_result"] = {"terminal": extra["terminal"], "job": extra["job"]}
    if body.get("op") == "chat.card" and isinstance(extra, dict):
        # ORCH-4585: what the card that makes a ticket from a chat shows (filled in from the chat)
        text = lambda v, n: v[:n] if isinstance(v, str) else ""
        reply["chat_card"] = {
            "chat": text(extra.get("chat"), 80),
            "title": text(extra.get("title"), 200),
            "about": text(extra.get("about"), 400),
            "done_when": text(extra.get("done_when"), 300),
            "files": [text(f, 255) for f in (extra.get("files") or [])[:10] if isinstance(f, str)],
            "steps": [text(x, 200) for x in (extra.get("steps") or [])[:8] if isinstance(x, str)],
            "from_helper": extra.get("from_helper") is True,
        }
    if body.get("op") == "chat.make" and isinstance(extra, dict) and isinstance(extra.get("id"), str):
        reply["chat_made"] = {
            k: extra[k][:200]
            for k in ("kind", "id", "key", "title", "space")
            if isinstance(extra.get(k), str)
        }
    if (
        body.get("op") in ("run.local", "card.once")
        and isinstance(extra, dict)
        and isinstance(extra.get("id"), str)
    ):
        reply["local_result"] = {
            "id": extra["id"][:20]
        }  # ORCH-3272: the "!" command's job, drawn in the chat
    if (
        body.get("op") in ("ticket.new", "triage.start")
        and isinstance(extra, dict)
        and isinstance(extra.get("id"), str)
    ):
        # the new ticket's id: New ticket and Triage open it by id, never by guessing from the title
        reply["created"] = {"id": extra["id"][:40]}
    if body.get("op") == "inbox.new" and isinstance(extra, dict) and isinstance(extra.get("ticket"), str):
        reply["created"] = {"id": extra["ticket"][:40]}  # ORCH-4702: Make ticket and start starts it by id
    if body.get("op") in ("reach.add", "reach.code") and isinstance(extra, dict):
        # ORCH-5235: what the customer's person types on their computer, shown once
        reply["reach"] = {k: str(extra.get(k) or "")[:300] for k in reachops.JOIN}
    if body.get("op") in ("triage.run", "triage.undo") and isinstance(extra, dict):
        # ORCH-4983: what the pass did, for the notice
        n = lambda k: len(extra[k]) if isinstance(extra.get(k), list) else 0
        asked = extra.get("asked")
        reply["triage"] = {
            "moved": n("moved"),
            "undone": n("undone"),
            "kept": n("kept"),
            "asked": asked if type(asked) is int else 0,
        }
    steps = extra.get("steps") if body.get("op") == "ticket.new" and isinstance(extra, dict) else None
    if isinstance(steps, dict):  # ORCH-185: the tickets of an epic made in the same request, by position
        made, failed = steps.get("made"), steps.get("failed")
        reply["steps"] = {
            "made": [
                {
                    "index": m["index"],
                    "id": str(m.get("id"))[:40],
                    "attached": {
                        "failed": [str(x)[:100] for x in (m.get("attached") or {}).get("failed", [])[:10]]
                    },
                }
                for m in (made if isinstance(made, list) else [])[:50]
                if isinstance(m, dict) and type(m.get("index")) is int
            ],
            "failed": [
                {"index": f["index"], "message": str(f.get("message"))[:300]}
                for f in (failed if isinstance(failed, list) else [])[:50]
                if isinstance(f, dict) and type(f.get("index")) is int
            ],
        }
    if body.get("op") == "inbox.drop" and isinstance(extra, dict):
        # ORCH-4281: the drop place on a ticket page says in one line what happened: on the ticket (and whether its
        # helper reads it now), or kept in the Inbox; Undo takes the group back by its id
        put = extra.get("put") if isinstance(extra.get("put"), dict) else None
        started = put.get("started") if put else None
        batch = extra.get("batch")
        reply["drop_result"] = {
            "batch": batch if isinstance(batch, str) and re.fullmatch(r"b_[a-z0-9]{6,32}", batch) else None,
            "put": bool(put and put.get("put")),
            "helper": started if started in ("woke", "started") else None,
            "kept_in_inbox": isinstance(extra.get("put_failed"), str),
            # parts orch refused (a file too big, a kind it does not take): the page names them, never "Added" alone
            "failed": [str(x)[:200] for x in (extra.get("failed") or [])[:10] if isinstance(x, str)]
            + [str(x)[:200] for x in ((put or {}).get("failed") or [])[:10] if isinstance(x, str)],
        }
    if body.get("op") in BIG_OPS and isinstance(extra, dict) and isinstance(extra.get("attached"), dict):
        att = extra["attached"]  # which files were kept with the new ticket (names are orch's own)
        reply["attached"] = {
            "id": str(extra.get("id"))[:40],
            "saved": [str(x)[:100] for x in att.get("saved", [])[:10]],
            "failed": [str(x)[:100] for x in att.get("failed", [])[:10]],
        }
    return reply


def _renew_answer(extra) -> dict | None:
    """`orch logins renew|replace --json` reduced to what the Renew window shows."""
    if not isinstance(extra, dict):
        return None
    st = extra.get("state")
    out: dict = {"state": st if st in _RENEW_STATES else "failed"}
    link = extra.get("link")
    if isinstance(link, str) and link.startswith("https://") and len(link) <= 2048:
        out["link"] = link
    if isinstance(extra.get("name"), str):
        out["name"] = extra["name"][:32]
    if extra.get("again") is True:  # the tool did not take the last code and waits for it once more
        out["again"] = True
    if isinstance(extra.get("ends_at"), str):
        out["ends_at"] = extra["ends_at"][:20]
    went = extra.get("went_on")
    out["went_on"] = [str(x)[:40] for x in went[:20]] if isinstance(went, list) else []
    return out


_SIGNIN_STATES = ("none", "starting", "link", "checking", "confirm", "done", "failed", "stopped")


def _signin_answer(extra) -> dict:
    """`orch mcp signin <name> --page ... --json` reduced to what the Sign in window shows: never a code or a token."""
    extra = extra if isinstance(extra, dict) else {}
    st = extra.get("state")
    out: dict = {"state": st if st in _SIGNIN_STATES else "failed"}
    link = extra.get("link")
    if isinstance(link, str) and link.startswith("https://") and len(link) <= 8192:
        out["link"] = link
        host = extra.get("host")
        if isinstance(host, str) and len(host) <= 260:  # whose page it opens, never a cut name (ORCH-5830)
            out["host"] = host
    for k, most in (("name", 64), ("id", 16), ("account", 120), ("error", 300)):
        if isinstance(extra.get(k), str):
            out[k] = extra[k][:most]
    if extra.get("direct") is True:  # the browser comes back by itself from any device
        out["direct"] = True
    return out


class _QuietGone:
    """A browser that closed the connection (a tab shut, a page left while loading) is no failure: nothing in the log.
    Windows says it as ConnectionAbortedError for nearly every one (ORCH-6621)."""

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)):
            super().handle_error(request, client_address)


class _Server(_QuietGone, BurstAccept, ThreadingHTTPServer):
    # Windows: SO_REUSEADDR lets a second program bind a port that is in use (ORCH-6486: two dashboards on
    # 8420, the newer one never reached); the port is taken exclusively
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self):
        looks = getattr(self, "stop_looks", None)
        if looks is not None:  # ORCH-6267: the background looks end with their server
            looks.set()
        for other in getattr(self, "remote_servers", ()):
            other.server_close()
        if hasattr(self, "revisions"):
            self.revisions.close()
        if hasattr(self, "state_cache"):
            self.state_cache.close()
        stop = getattr(self, "diag_writer", None)
        if stop is not None:
            stop(2.0)  # what is still queued is written
        super().server_close()

    request_queue_size = (
        128  # the page loads a dozen files at once; the default of 5 resets connections (seen on macOS)
    )


class _RemoteServer(_QuietGone, BurstAccept, ThreadingHTTPServer):
    """The second socket of remote listening: same handler, session, state cache and change feed as the
    loopback server (which owns and closes them). `remote` makes the handler trust no name of this computer."""

    remote = True
    request_queue_size = 128


def warm(srv) -> None:
    """Build the first state in a thread of its own before a page asks (ORCH-522: seconds with thousands of
    tickets; the first page would wait for all of it). Only the started server (cli.main) calls it."""

    def build():
        # the page and its script bundles are made before the first link opens, not by the first request (r12 #37:
        # the first paint took 4 s on Windows, every later one under 1 s)
        for page in ("index.html", "signin.html"):
            with contextlib.suppress(Exception):
                versioned_page(web_file(page))
        try:
            # the last run's copy first, served to the first pages while this builds (ORCH-3652), then the build
            srv.state_cache.warm()
        except Exception:  # noqa: BLE001, S110 - the first page builds it again and says what went wrong
            pass
        from . import ticketpages

        # then every ticket for the Tickets pages (ORCH-523), not side by side with the first state: both are
        # mostly Python and would take turns, so the first page waited for both (ORCH-1621)
        ticketpages.warm(srv.root)
        warm_views(srv)

    srv.state_cache.expect_saved()
    threading.Thread(target=build, daemon=True, name="state-warm").start()


def warm_views(srv) -> None:
    """Each add-on tab the dashboard draws from a view, pulled once, one after the other (ORCH-3584: the first open
    after a start waited for `orch <name> view`, 3 s for Services on a big workspace). It runs once and ends."""
    puller = getattr(srv, "puller", None)
    if puller is None:
        return
    try:
        names = [
            a["name"]
            for a in load_addons(srv.root, puller.orch_bin)
            if isinstance(a.get("dashboard"), dict)
            and not a.get("page")
            and a["dashboard"].get("panel") != "browser"
        ]  # as the page warms them (settings.js warmable): no own web page, no browser panel
    except Exception:  # noqa: BLE001 - no add-on list: the first open pulls its view as before
        return
    for name in names:
        with contextlib.suppress(Exception):
            puller.pull(name)


def _retire_old_signin(root: Path) -> None:
    """Migration of Login 4 (ORCH-3034) when the real dashboard starts: remove the retired bookmark's secret and,
    once no token session is left, the retired login tokens. Never stops the start."""
    try:
        from orch import dashlogin, pagelaunch
    except ImportError:  # a stand-alone dashboard: nothing of orch's to clean
        return
    for step in (pagelaunch.remove_standing_link, dashlogin.retire_tokens):
        with contextlib.suppress(Exception):
            step(root)


def make_server(
    root: Path,
    port: int = DEFAULT_PORT,
    orch_bin: str | None = None,
    remote: tuple[str, int] | list[tuple[str, int]] | None = None,
) -> ThreadingHTTPServer:
    """`remote`: (address, port) to listen on for other computers as well (the [dashboard] setting, see
    remote.py), or a list of them (an older all-addresses setting: the private network and 127.0.0.1). Each
    shares this server's sign-in; a port that cannot be had leaves the dashboard without that socket
    (`remote_error` says why) instead of not starting at all. `remote_server` is the first one."""
    # No ORCH_BIN from the environment (H1): the real server passes SELF (`sys.executable -I -m orch`); only a
    # test harness passes a fake path. None = standalone, reads files only.
    puller = ViewPuller(root, orch_bin)
    handler = partial(Handler, root=root, orch_bin=orch_bin, puller=puller, session=None)
    # The session is made AFTER the port is bound. A restarted server adopts the open tab's session ONCE
    # (PageSession reads and removes the resume file): made before the bind, a port that is still busy right
    # after the restart (Windows) would spend the file and the auto-port retry would start without it.
    srv = _Server(("127.0.0.1", port), handler)
    if orch_bin == actions.SELF:
        from orch.pagesession import PageSession

        try:
            handler.keywords["session"] = PageSession(root, "dashboard", srv.server_address[1])
        except BaseException:
            srv.server_close()
            raise
    if orch_bin == actions.SELF:
        _retire_old_signin(root)
        if diag:  # a request never waits on a log file: one writer thread writes the lines (ORCH-3569)
            diag.start_writer()
            srv.diag_writer = diag.stop_writer
    srv.page_port = srv.server_address[1]
    srv.frame_passes = framepass.FramePasses()
    srv.revisions = Revisions(root)
    srv.state_cache = StateCache(root, orch_bin, srv.revisions)
    srv.waiting = Waiting(srv.state_cache.note_slow)
    srv.act_ids = actids.ActIds()
    srv.root = root  # warm() reads every ticket for /api/tickets once the first state is built (ORCH-523)
    srv.puller = puller  # ... and pulls each add-on tab's view once (warm_views)
    srv.remote_servers, srv.remote_error, srv.remote_failed = [], None, []
    for where in [remote] if isinstance(remote, tuple) else remote or []:
        try:
            other = _RemoteServer(where, handler)
        except OSError as e:
            why = f"could not listen on {where[0]} port {where[1]} ({e.strerror or e})"
            srv.remote_error = f"{srv.remote_error}; {why}" if srv.remote_error else why
            srv.remote_failed.append(
                (where[0], where[1], e)
            )  # said by start, remote status, doctor (ORCH-4446)
        else:
            other.page_port = srv.page_port
            other.frame_passes = srv.frame_passes
            other.revisions, other.state_cache = srv.revisions, srv.state_cache
            other.act_ids, other.waiting = srv.act_ids, srv.waiting
            srv.remote_servers.append(other)
    srv.remote_server = srv.remote_servers[0] if srv.remote_servers else None
    if orch_bin == actions.SELF:  # the real server: the automatic update looks once a minute (off by default)
        from . import update

        srv.stop_looks = threading.Event()
        update.start_ticker(root, orch_bin, lambda: actions.human_env(root, orch_bin), stop=srv.stop_looks)
        from . import relaypull

        relaypull.start(root, orch_bin, lambda: puller.page_seen, puller.forget, stop=srv.stop_looks)
    return srv
