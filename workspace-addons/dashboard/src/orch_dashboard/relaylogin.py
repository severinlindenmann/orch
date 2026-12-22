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
  GET /signin/relay/back?code=&state=: the browser comes back from the relay. Sets no cookie, asks nothing: a
      small page whose one script (relay-back.js, pinned by its sha256 in the page's CSP) takes code and state out
      of the address and POSTs them to /finish with the verifier login.js kept in this tab's sessionStorage.
  POST /signin/relay/finish {query, verifier} -> {secret}: needs the flow cookie (cleared here) and the verifier
      whose sha256 the start carried, BEFORE the relay is asked (ORCH-3867). Browsers send a host's cookies to every
      port of it, and a program sends any Origin, so another server on this host can plant its own flow and read
      every cookie; only the verifier (per origin, port included) is this page's alone (PKCE's idea). Then the
      relay exchange (orch.signin_relay.finish, all its checks), then the session: the session cookie like the
      password door (HttpOnly, SameSite=Strict, Secure over https) and the page key in the same answer's body, so
      no session exists before every check passed and none is left without its key. The key is never in a
      cookie (pagesession). A refusal answers its one line; the page shows it with "Try again". The page then
      goes to `/`: always `/`, never an address from the request.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import ipaddress
import json
import re
import threading
import time
from urllib.parse import parse_qs

from . import pwlogin, tokenlogin

START = "/signin/relay/start"
UNKNOWN = (
    "?"  # orch.signin_relay.UNKNOWN: a caller whose address is not known (kept here: orch may be missing)
)
BACK = "/signin/relay/back"
FLOW_COOKIE = "orch_relay_flow"
FINISH = "/signin/relay/finish"
CHECK = re.compile(r"[0-9a-f]{64}")  # sha256 hex of the page's verifier
OLD_PAGE = "This page is out of date. Reload it and try again."
CHECKS_MAX = (
    4096  # flow checks kept at once (a start needs no sign-in, so many starts must not push real ones out)
)
NOT_HERE = "This sign-in was not started in this tab. Start again here."

# sha256(flow binding) -> (check, expires): the start's check, until the finish of that flow takes it.
_checks: dict[str, tuple[str, float]] = {}
_checks_lock = threading.Lock()


def _keep(store: dict, key: str, value: tuple, expires: float, most: int) -> None:
    """Keep `value` under `key` until `expires`; ended ones leave, and the oldest past `most`."""
    now = time.time()
    with _checks_lock:
        for k in [k for k, v in store.items() if v[-1] <= now]:
            del store[k]
        while len(store) >= most:
            del store[next(iter(store))]
        store[key] = (*value, expires)


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _verifier_fits(binding: str, verifier) -> bool | None:
    """Whether `verifier` is the one whose sha256 the start of this flow carried. None: no kept check (the flow
    ended, or the dashboard restarted during the sign-in). A wrong verifier does not spend the check: the real
    page of this flow can still finish it (a program that read the flow cookie cannot end someone's sign-in)."""
    with _checks_lock:
        rec = _checks.get(_sha(binding))
    if rec is None or rec[1] <= time.time():
        return None
    if not isinstance(verifier, str) or not verifier or len(verifier) > 200:
        return False
    return hmac.compare_digest(rec[0], _sha(verifier))


def _flow_name(check: str) -> str:
    """Each flow's own cookie name, from the page's check: two tabs starting a sign-in at once never overwrite each other's,
    and the finish reads exactly the cookie of this tab's verifier (ORCH-3867). The check is a sha256 of the
    verifier, so the name tells nothing that would finish the flow."""
    return f"{FLOW_COOKIE}_{check[:16]}"


def _cookie_values(h, name: str) -> list[str]:
    """Every value the browser sent under `name` (another port of this host can set one with the same name and a
    longer path, which the browser sends first). Split by hand: one broken cookie never hides the others."""
    got = []
    for part in (h.headers.get("Cookie") or "").split(";"):
        k, sep, v = part.strip().partition("=")
        if sep and k == name and v.strip():
            got.append(v.strip())
    return got


def _spend_check(binding: str) -> None:
    with _checks_lock:
        _checks.pop(_sha(binding), None)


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
    cookie = f"{_flow_name(check)}={binding}; HttpOnly; SameSite=Lax; Path=/signin/relay; Max-Age={sr.FLOW_LIFE}{secure}"
    return pwlogin._json(h, 200, {"url": url}, {"Set-Cookie": cookie})


_BACK_SCRIPT: tuple[bytes, str] | None = None


def _back_script() -> tuple[bytes, str]:
    """relay-back.js and the CSP that lets only it run (its sha256)."""
    global _BACK_SCRIPT
    if _BACK_SCRIPT is None:
        from .server import web_file

        js = web_file("relay-back.js")
        pin = base64.b64encode(hashlib.sha256(js).digest()).decode()
        csp = (
            f"default-src 'none'; script-src 'sha256-{pin}'; style-src 'self'; img-src 'self'; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        _BACK_SCRIPT = (js, csp)
    return _BACK_SCRIPT


def _door_page(line: str, script: bytes | None = None, problem: bool = False) -> bytes:
    """The small door card of the way back: one line, and "Try again" for a problem."""
    words = html.escape(line)
    if problem:
        body = f'<p class="door-error" role="alert">{words}</p><a class="btn primary" href="/">Try again</a>'
    else:
        body = f'<p class="door-text" id="relay-line" role="status">{words}</p>'
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sign in · orch</title>'
        '<link rel="stylesheet" href="/kit/tokens.css"><link rel="stylesheet" href="/kit/components.css">'
        '<link rel="stylesheet" href="/kit/widgets.css"></head><body>'
        '<div class="door" role="main"><div class="door-inner"><img class="door-mark" src="/logo.svg" alt="">'
        f'<h1 class="door-title">Sign in</h1><div class="door-card" id="relay-card">{body}</div></div></div>'
    ).encode()
    if script is not None:
        page += b"<script>" + script + b"</script>"
    return page + b"</body></html>"


def back_get(h, query: str):
    """GET /signin/relay/back?code=&state=: the browser comes back from the relay. No cookie, no relay call:
    the page's script finishes the sign-in by a same-origin POST (FINISH)."""
    sr, _ = _mods()
    head = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    if sr is None:
        page = _door_page("Sign-in through the relay is not available in this install.", problem=True)
        return h._send(404, page, "text/html; charset=utf-8", head)
    js, csp = _back_script()
    return h._send(
        200, _door_page("Opening your workspace...", js), "text/html; charset=utf-8", head, csp=csp
    )


def finish_post(h):
    """POST /signin/relay/finish {query, verifier}: the way back's address and this tab's verifier. Answers the
    page key and sets the session cookie, or one line why not."""
    sr, dl = _mods()
    if sr is None:
        return pwlogin._text(h, 404, "Sign-in through the relay is not available in this install.")
    why = h._fence(at_login=True)
    if why:
        return pwlogin._text(h, 403, why)
    if getattr(h, "_frame", None):
        return pwlogin._text(h, 403, "This request was refused.")
    body = tokenlogin._read_json(h, limit=4000)
    query = body.get("query") if body else None
    if not isinstance(query, str) or len(query) > 3000:
        return pwlogin._text(h, 400, OLD_PAGE)
    q = parse_qs(query.lstrip("?"), keep_blank_values=True)
    code, state = (q.get("code") or [None])[0], (q.get("state") or [None])[0]
    verifier = body.get("verifier")
    if not isinstance(verifier, str) or not verifier or len(verifier) > 200:
        return pwlogin._text(h, 403, NOT_HERE)
    secure = "; Secure" if _origin(h).startswith("https://") else ""
    name = _flow_name(_sha(verifier))
    clear = f"{name}=; HttpOnly; SameSite=Lax; Path=/signin/relay; Max-Age=0{secure}"
    flows = _cookie_values(h, name)
    if not flows:  # no flow of this tab's verifier in this browser: another browser, or not this page at all
        return pwlogin._text(h, 403, sr.BAD_BROWSER)
    seen = [(b, _verifier_fits(b, verifier)) for b in flows]
    binding = next((b for b, fits in seen if fits), None)
    if binding is None:
        if all(
            fits is None for _, fits in seen
        ):  # the dashboard restarted during the sign-in, or the flow ended
            return pwlogin._text(h, 403, sr.ENDED, {"Set-Cookie": clear})
        return pwlogin._text(h, 403, NOT_HERE)  # the relay is not asked, the flow stays
    if len(q) > 3 or "error" in q:  # the person stopped at the relay, or something else came back
        _spend_check(binding)
        return pwlogin._text(h, 403, sr.ENDED, {"Set-Cookie": clear})
    try:
        person = sr.finish(h.root, code, state, binding, host=h.headers.get("Host") or "")
    except sr.Refused as e:
        _spend_check(binding)
        return pwlogin._text(h, 503 if isinstance(e, sr.Unreachable) else 403, str(e), {"Set-Cookie": clear})
    _spend_check(binding)
    https = person["origin"].startswith("https://")
    if not https and (
        not sr._loopback(person["origin"]) or h._remote()
    ):  # Login 2's rule: off this computer only over https
        return pwlogin._text(
            h,
            403,
            "Sign-in only works over https. Open the https address of this dashboard.",
            {"Set-Cookie": clear},
        )
    s = dl.open_relay_session(h.root, person, tokenlogin.device(h))
    if not s:
        return pwlogin._text(h, 403, "The sign-in could not be saved. Try again.", {"Set-Cookie": clear})
    secure = "; Secure" if https else ""
    max_age = dl.CAP_DAYS * 86400  # the hard cap; the record ends it sooner without use (ORCH-3714)
    cookies = [
        clear,
        f"{dl.cookie_name(h.root)}={s['cookie']}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}{secure}",
    ]
    return pwlogin._json(
        h, 200, {"secret": s["page"]}, {"Set-Cookie": cookies, "Referrer-Policy": "no-referrer"}
    )


def name_of(tok: dict | None) -> str | None:
    """The name a relay session acts under (`human:<name>`), from its record (checked with the relay on use)."""
    if not tok or tok.get("door") != "relay":
        return None
    n = tok.get("name")
    return n if isinstance(n, str) and n else None


def computer_name() -> str:
    """This computer's name as the switcher says it ("On <name>"): the host name without its domain."""
    import socket
    import unicodedata

    try:
        raw = socket.gethostname().split(".", 1)[0]
    except OSError:
        raw = ""
    clean = "".join(c for c in raw if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp")).strip()
    return clean[:40] or "this computer"


def places_get(h) -> None:
    """GET /api/places (ORCH-4249): `{relay: [workspace] | null, relay_name, relay_url, computer}` for the workspace switcher.
    `relay` is the person's workspaces at the relay (orch.signin_relay.places), only for a session of the door
    "relay"; every other session, and an older relay, gets null (the switcher then looks as before). The
    request fence ran (same origin); the list is the one the relay gave for THIS session's hand-over."""
    out = {"relay": None, "relay_name": None, "relay_url": None, "computer": computer_name()}
    tok = tokenlogin.current(h, need_page=False)  # a read: the session cookie is enough, like /api/state
    if tok and tok.get("door") == "relay":
        try:
            from orch import signin_relay as sr

            out["relay"] = sr.places(h.root, tok)
            if out["relay"] is not None:
                out["relay_name"] = sr.relay_name(h.root)
                out["relay_url"] = sr.relay_web_url(h.root)
        except Exception:  # noqa: BLE001  a list that cannot be made: the switcher looks as before
            out["relay"] = None
    h._send(200, json.dumps(out).encode(), "application/json", {"Cache-Control": "no-store"})


def places_hide_post(h) -> None:
    """POST /api/places/hidden {id, hidden} (ORCH-4525): Hide and Show in the switcher, for the person of THIS relay
    session (the fence ran; the cookie and the page key are needed, so no add-on page and no other site can)."""
    tok = tokenlogin.current(h, need_page=True)
    if not tok or tok.get("door") != "relay":
        from orch.pagesession import SIGNIN_MSG

        return tokenlogin._text(h, 403, SIGNIN_MSG)
    body = tokenlogin._read_json(h) or {}
    wid, hidden = body.get("id"), body.get("hidden")
    if (
        not isinstance(wid, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", wid)
        or not isinstance(hidden, bool)
    ):
        return tokenlogin._text(h, 400, "That request could not be read.")
    from orch import signin_relay as sr
    from orch.errors import Refused

    try:
        out = sr.hide_place(h.root, tok, wid, hidden)
    except Refused as e:
        return tokenlogin._text(h, 409, str(e))
    h._send(200, json.dumps(out).encode(), "application/json", {"Cache-Control": "no-store"})
