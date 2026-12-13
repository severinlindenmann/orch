"""Sign in through the relay (ORCH-3033, Login 3): the dashboard's routes for orch.signin_relay.

When the owner turned the relay door on (`orch relay signin on`), the login screen shows one button, "Sign in with
<relay>". The person signs in on the relay's own page (name, password, authenticator code) and comes back here
signed in: a session record of orch.dashlogin (door "relay", 30 days from its last use, at most 180, checked with
the relay on use). They act as themselves (`--by human:<name>`), like a person with a password.

Routes:
  POST /signin/relay/start {check} -> {url}: the fence ran (Origin = this Host). Sets the browser's flow cookie
      (HttpOnly, SameSite=Lax: the way back is a top-level navigation from the relay's site; Path=/signin/relay,
      10 minutes) and answers the relay page the browser goes to. `check` is the sha256 of a verifier login.js
      keeps in this page's own storage; the server keeps it with the flow (never in a cookie another port could
      set). Only over https, or on this computer's own address (Login 2's rule). Each client address has its own
      budget of starts (orch.signin_relay ADDR_STARTS, ORCH-3684): over it, 429 with Retry-After, and the relay
      is not asked.
  GET /signin/relay/back?code=&state=: needs the flow cookie (cleared here). Signs in, sets the session cookie
      like the password door (HttpOnly, SameSite=Strict, Secure over https, 30 days) plus a one-time code for the
      page's script (a short cookie, never the page key itself: ORCH-3724), and goes to `/`: always `/`, never an
      address from the request. A problem: a small page with one line and "Try again".
  POST /signin/relay/key {code, verifier} -> {secret}: session.js trades the one-time code for the page key, in
      the answer body. The code works once, for 120 s, only with the session cookie it was made for and only with
      the verifier whose sha256 the start carried. Browsers send a host's cookies to every port of that host, so
      another local server can get both cookies (and send any Origin from outside a browser); the verifier lives
      in localStorage, per origin, so only this dashboard's own page has it (PKCE's idea). The key itself is never
      in a cookie (pagesession).
"""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

from . import pwlogin, tokenlogin

START = "/signin/relay/start"
UNKNOWN = (
    "?"  # orch.signin_relay.UNKNOWN: a caller whose address is not known (kept here: orch may be missing)
)
BACK = "/signin/relay/back"
FLOW_COOKIE = "orch_relay_flow"
KEY = "/signin/relay/key"
CHECK = re.compile(r"[0-9a-f]{64}")  # sha256 hex of the page's verifier
OLD_PAGE = "This page is out of date. Reload it and try again."
CODE_COOKIE = "orch_relay_code"  # a one-time code session.js reads and trades for the page key (not HttpOnly)
CODE_LIFE = 120  # seconds a code (and its cookie) lives
CODES_MAX = 256  # codes kept at once; the oldest leave first
CHECKS_MAX = (
    4096  # flow checks kept at once (a start needs no sign-in, so many starts must not push real ones out)
)
NO_KEY = "This sign-in did not finish. Sign in again."

# sha256(code) -> (sha256(session cookie), sha256(verifier), page key, expires). In memory: a restart between the way back and the
# first page load ends the hand-over, and the person signs in again (the cookie alone never acts).
_codes: dict[str, tuple[str, str, str, float]] = {}
_codes_lock = threading.Lock()
# sha256(flow binding) -> (check, expires): the start's check, until the way back of that flow takes it.
_checks: dict[str, tuple[str, float]] = {}


def _keep(store: dict, key: str, value: tuple, expires: float, most: int = CODES_MAX) -> None:
    """Keep `value` under `key` until `expires`; ended ones leave, and the oldest past `most`."""
    now = time.time()
    with _codes_lock:
        for k in [k for k, v in store.items() if v[-1] <= now]:
            del store[k]
        while len(store) >= most:
            del store[next(iter(store))]
        store[key] = (*value, expires)


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _hand_over(cookie: str, check: str, page: str) -> str:
    """A new one-time code that trades for `page` together with the session `cookie` and the verifier of `check`."""
    code = secrets.token_urlsafe(32)
    _keep(_codes, _sha(code), (_sha(cookie), check, page), time.time() + CODE_LIFE)
    return code


def _check_of(binding: str) -> str | None:
    """The start's check for this flow, once."""
    with _codes_lock:
        rec = _checks.pop(_sha(binding), None)
    return rec[0] if rec and rec[1] > time.time() else None


def _take(code: str, cookie: str, verifier: str) -> str | None:
    """The page key for this code, session cookie and verifier, once; the code is spent by any try."""
    with _codes_lock:
        rec = _codes.pop(_sha(code), None)
    if rec is None or rec[3] <= time.time():
        return None
    ok = hmac.compare_digest(rec[0], _sha(cookie)) & hmac.compare_digest(rec[1], _sha(verifier))
    return rec[2] if ok else None


def _mods():
    try:
        from orch import dashlogin, signin_relay
    except ImportError:  # a stand-alone dashboard without orch next to it: no relay door
        return None, None
    return signin_relay, dashlogin


def door(h) -> dict | None:
    """`{name}` of the relay door when the owner turned it on, else None (for GET /signin/door)."""
    sr, _ = _mods()
    if sr is None or not sr.door_on(h.root):
        return None
    return {"name": sr.relay_name(h.root)}


def _origin(h) -> str:
    return (h.headers.get("Origin") or "").strip().lower()


def client_addr(h) -> str:
    """The browser's address: the socket peer; when the peer is this computer (the TLS proxy in front), the
    right-most `X-Forwarded-For` entry, the one the proxy added (the relay's own rule, signin_pages.rs).
    Without a usable X-Forwarded-For from a loopback peer: signin_relay.UNKNOWN, one shared budget (a browser on
    this computer, or a proxy that does not say who called; Host is the caller's own words, so it exempts
    nothing). One proxy hop is trusted."""
    try:
        peer = str(h.client_address[0])
    except (AttributeError, IndexError, TypeError):
        return UNKNOWN
    try:
        ip = ipaddress.ip_address(peer.split("%", 1)[0])
    except ValueError:
        return peer
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped  # a dual-stack server sees ::ffff:127.0.0.1
    if not ip.is_loopback:
        return peer
    entries = [e.strip() for v in (h.headers.get_all("X-Forwarded-For") or []) for e in v.split(",")]
    try:
        if entries:
            return str(ipaddress.ip_address(entries[-1]))
    except ValueError:
        pass
    return UNKNOWN


def start_post(h):
    """POST /signin/relay/start: the relay page to send this browser to."""
    sr, _ = _mods()
    if sr is None:
        return pwlogin._text(h, 404, "Sign-in through the relay is not available in this install.")
    why = h._fence(at_login=True)
    if why:
        return pwlogin._text(h, 403, why)
    if getattr(h, "_frame", None):
        return pwlogin._text(h, 403, "This request was refused.")
    if not pwlogin.secure(h):
        return pwlogin._text(
            h, 403, "Sign-in only works over https. Open the https address of this dashboard."
        )
    body = tokenlogin._read_json(h, limit=500)
    check = body.get("check") if body else None
    if not isinstance(check, str) or not CHECK.fullmatch(check):
        return pwlogin._text(h, 400, OLD_PAGE)
    try:
        url, binding = sr.start(h.root, _origin(h), client_addr(h))
    except sr.TooMany as e:
        return pwlogin._text(h, 429, str(e), {"Retry-After": str(e.wait)})
    except sr.Refused as e:
        return pwlogin._text(h, 503 if isinstance(e, sr.Unreachable) else 403, str(e))
    _keep(_checks, _sha(binding), (check,), time.time() + sr.FLOW_LIFE, CHECKS_MAX)
    secure = "; Secure" if _origin(h).startswith("https://") else ""
    cookie = (
        f"{FLOW_COOKIE}={binding}; HttpOnly; SameSite=Lax; Path=/signin/relay; Max-Age={sr.FLOW_LIFE}{secure}"
    )
    return pwlogin._json(h, 200, {"url": url}, {"Set-Cookie": cookie})


def _problem(h, line: str, clear: list[str]):
    body = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sign in · orch</title>'
        '<link rel="stylesheet" href="/kit/tokens.css"><link rel="stylesheet" href="/kit/components.css">'
        '<link rel="stylesheet" href="/kit/widgets.css"></head><body>'
        '<div class="door" role="main"><div class="door-inner"><img class="door-mark" src="/logo.svg" alt="">'
        '<h1 class="door-title">Sign in</h1><div class="door-card">'
        f'<p class="door-error" role="alert">{html.escape(line)}</p>'
        '<a class="btn primary" href="/">Try again</a></div></div></div></body></html>'
    )
    return h._send(
        403,
        body.encode(),
        "text/html; charset=utf-8",
        {"Set-Cookie": clear, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def back_get(h, query: str):
    """GET /signin/relay/back?code=&state=: the browser comes back from the relay."""
    sr, dl = _mods()
    clear = [f"{FLOW_COOKIE}=; HttpOnly; SameSite=Lax; Path=/signin/relay; Max-Age=0"]
    if sr is None:
        return _problem(h, "Sign-in through the relay is not available in this install.", clear)
    q = parse_qs(query, keep_blank_values=True)
    code, state = (q.get("code") or [None])[0], (q.get("state") or [None])[0]
    try:
        c = SimpleCookie(h.headers.get("Cookie") or "").get(FLOW_COOKIE)
    except Exception:  # noqa: BLE001 - a broken cookie header is no cookie
        c = None
    binding = c.value if c is not None else ""
    if not binding:
        return _problem(h, sr.BAD_BROWSER, clear)
    if len(q) > 3 or "error" in q:  # the person stopped at the relay, or something else came back
        return _problem(h, sr.ENDED, clear)
    try:
        person = sr.finish(h.root, code, state, binding, host=h.headers.get("Host") or "")
    except sr.Refused as e:
        return _problem(h, str(e), clear)
    check = _check_of(binding)  # after finish: only a real flow of this browser spends it
    if check is None:  # the dashboard restarted during the sign-in, or the flow ended
        return _problem(h, sr.ENDED, clear)
    https = person["origin"].startswith("https://")
    if not https and (
        not sr._loopback(person["origin"]) or h._remote()
    ):  # Login 2's rule: off this computer only over https
        return _problem(h, "Sign-in only works over https. Open the https address of this dashboard.", clear)
    s = dl.open_relay_session(h.root, person, tokenlogin.device(h))
    if not s:
        return _problem(h, "The sign-in could not be saved. Try again.", clear)
    secure = "; Secure" if https else ""
    max_age = dl.CAP_DAYS * 86400  # the hard cap; the record ends it sooner without use (ORCH-3714)
    cookies = [
        *(x + secure for x in clear),
        f"{dl.cookie_name(h.root)}={s['cookie']}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{secure}",
        f"{CODE_COOKIE}={_hand_over(s['cookie'], check, s['page'])}; SameSite=Strict; Path=/; Max-Age={CODE_LIFE}{secure}",
    ]
    return h._send(
        303,
        b"",
        "text/plain",
        {
            "Location": "/",
            "Set-Cookie": cookies,
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


def key_post(h):
    """POST /signin/relay/key {code}: the page key for the one-time code of the way back (session.js)."""
    sr, dl = _mods()
    if sr is None:
        return pwlogin._text(h, 404, "Sign-in through the relay is not available in this install.")
    why = h._fence(at_login=True)
    if why:
        return pwlogin._text(h, 403, why)
    if getattr(h, "_frame", None):
        return pwlogin._text(h, 403, "This request was refused.")
    body = tokenlogin._read_json(h, limit=500)
    code = body.get("code") if body else None
    verifier = body.get("verifier") if body else None
    try:
        c = SimpleCookie(h.headers.get("Cookie") or "").get(dl.cookie_name(h.root))
    except Exception:  # noqa: BLE001 - a broken cookie header is no cookie
        c = None
    if not all(isinstance(x, str) and x for x in (code, verifier)) or c is None or not c.value:
        return pwlogin._text(h, 403, NO_KEY)
    page = _take(code, c.value, verifier)
    if page is None:
        return pwlogin._text(h, 403, NO_KEY)
    return pwlogin._json(h, 200, {"secret": page}, {"Referrer-Policy": "no-referrer"})


def name_of(tok: dict | None) -> str | None:
    """The name a relay session acts under (`human:<name>`), from its record (checked with the relay on use)."""
    if not tok or tok.get("door") != "relay":
        return None
    n = tok.get("name")
    return n if isinstance(n, str) and n else None
