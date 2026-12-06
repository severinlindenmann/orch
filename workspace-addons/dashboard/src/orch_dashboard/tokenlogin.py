"""The dashboard's login screen with a token (ORCH-1035): the routes and checks of the server side.

A person makes a token on the command line (`orch dashboard token new`), pastes it on the login screen, and the
browser gets its own session (orch.dashlogin): a cookie (HttpOnly, SameSite=Strict, Secure over https) plus a
page key the page sends as X-Orch-Page, like the sign-in link's session. Then the browser picks a profile (a
name from people.py); that profile is the acting person of this browser only (`--by human:<profile>`), and a
token session acts only once one is picked.

Unlike the sign-in link, a token session works on every dashboard server, whoever started it (a person or an
agent): the token, made by a person on the command line, is the proof. Revoking the token, or its end after
30 days, logs the browser out on its next request.

Routes: POST /session {"login": token} · GET /session/me · POST /session/profile {"name", "add"} ·
POST /session/logout · GET /session/list · POST /session/end {"sid"} or {"all": true}.

Settings > Sign-in (ORCH-3032) lists every signed-in browser, whatever its way in (a sign-in link or a token):
its device, how it signed in and when it was last used, with Sign out per device and Sign out everywhere. Any
signed-in person who may act can sign out any device (it only takes access away).
"""

from __future__ import annotations

import json
import threading
import time

PICK_PROFILE = "Pick a profile first."
# asked for the link for another device: that link opens the sign-in link's own session, never a token login
NO_DEVICE_LINK = "A token login cannot make this link. Log in with your token on the other device."
BAD_TOKEN = (
    "This token does not work: it may have ended or been turned off. "
    "Ask the person who gave it to you for a new one."
)
TOO_MANY = "Too many tries. Wait a minute, then try again."
MAX_FAILS = 10  # failed logins per minute per server (a token is 256 bits: this only keeps the noise down)

_FAILS_LOCK = threading.Lock()


def _dashlogin():
    try:
        from orch import dashlogin
    except ImportError:  # a stand-alone dashboard without orch next to it: no token login
        return None
    return dashlogin


def current(h, need_page: bool = True) -> dict | None:
    """The token session of this request (cached per request), or None. `need_page` False: the cookie alone
    (enough to READ, like the sign-in link's cookie)."""
    cache = h.__dict__.setdefault("_tok_cache", {})
    if need_page in cache:
        return cache[need_page]
    dl = _dashlogin()
    found = dl.from_headers(h.root, h.headers, need_page=need_page) if dl is not None else None
    cache[need_page] = found
    return found


def alive(h, sid: str) -> dict | None:
    """The token login session `sid` while it still works (a frame pass minted from it checks this)."""
    dl = _dashlogin()
    return dl.alive(h.root, sid) if dl is not None else None


def person_of(h, tok: dict | None) -> str | None:
    """The profile of a token session when it is still in the people list, else None (pick again)."""
    from . import people

    if tok and tok.get("door") == "password":  # ORCH-3035: the person who signed in with password and code
        return _password_name(h, tok)
    if tok and tok.get("door") == "relay":  # ORCH-3033: the person the relay signed in (checked on use)
        from . import relaylogin

        return relaylogin.name_of(tok)
    p = tok.get("person") if tok else None
    return p if isinstance(p, str) and p in people.load(h.root)["people"] else None


def _password_name(h, tok: dict | None) -> str | None:
    """The name of the person of a password session while they can still sign in, else None."""
    try:
        from orch import signin
    except ImportError:
        return None
    p = signin.person(h.root, tok.get("person")) if tok else None
    return p["name"] if p else None


def _read_json(h, limit: int = 400) -> dict | None:
    try:
        n = int(h.headers.get("Content-Length") or "")
        if not 0 < n <= limit:
            return None
        body = json.loads(h.rfile.read(n))
    except (ValueError, OSError, RecursionError):
        return None
    return body if isinstance(body, dict) else None


def _too_many(h) -> bool:
    now = time.monotonic()
    with _FAILS_LOCK:
        fails = [t for t in getattr(h.server, "_login_fails", []) if now - t < 60]
        h.server._login_fails = fails
        return len(fails) >= MAX_FAILS


def _failed(h) -> None:
    with _FAILS_LOCK:
        h.server._login_fails = [*getattr(h.server, "_login_fails", []), time.monotonic()]


def _https(h) -> bool:
    """The page is on https (Origin was already checked to equal this Host by the fence)."""
    return (h.headers.get("Origin") or "").lower().startswith("https://")


def secure_attr(h) -> str:
    """`; Secure` for a cookie set over https (a TLS proxy in front), nothing over plain http."""
    return "; Secure" if _https(h) else ""


def cookie_header(h, name: str, value: str, max_age: int) -> str:
    return f"{name}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max(0, max_age)}{secure_attr(h)}"


def _text(h, code: int, text: str, headers: dict | None = None):
    return h._send(code, text.encode(), "text/plain; charset=utf-8", headers)


def login_post(h, token) -> None:
    """POST /session {"login": token}: the fence ran (at_login). A new browser session, or 403."""
    dl = _dashlogin()
    if dl is None:
        return _text(h, 403, "Login with a token is not available in this install.")
    token = token.strip() if isinstance(token, str) else token
    s = dl.login(
        h.root, token, device(h)
    )  # a right token always gets in: wrong tries of others never lock it out
    if not s:
        if _too_many(h):
            return _text(h, 429, TOO_MANY, {"Retry-After": "60"})
        _failed(h)
        return _text(h, 403, BAD_TOKEN)
    from . import people

    max_age = int(s["expires"] - time.time())
    h._send(
        200,
        json.dumps({"secret": s["page"], "login": "token", "people": people.load(h.root)["people"]}).encode(),
        "application/json",
        {
            "Set-Cookie": cookie_header(h, dl.cookie_name(h.root), s["cookie"], max_age),
            "Cache-Control": "no-store",
        },
    )


def _password_door(h) -> bool:
    try:
        from orch import signin
    except ImportError:
        return False
    return signin.has_people(h.root)


def device(h) -> str:
    """A plain label of the browser that signs in ("Safari on Mac"), for the signed-in list."""
    dl = _dashlogin()
    return dl.device_label(h.headers.get("user-agent")) if dl is not None else ""  # names ignore case


def own_sid(h) -> str | None:
    """The session record id of this browser (a token login's, or a sign-in link's), or None."""
    tok = current(h, need_page=False)
    if tok:
        return tok.get("sid")
    sess = getattr(h, "session", None)
    rec = sess.record(h.headers, h._page_port(), need_page=False) if sess is not None else None
    return rec.get("sid") if rec else None


def _clear_cookies(h) -> list[str]:
    """Set-Cookie lines that drop this browser's session cookies (token login and sign-in link)."""
    from orch.pagesession import cookie_name

    dl = _dashlogin()
    out = []
    if dl is not None:
        out.append(cookie_header(h, dl.cookie_name(h.root), "", 0))
    if getattr(h, "session", None) is not None:
        out.append(cookie_header(h, cookie_name("dashboard", h._page_port()), "", 0))
    return out


def list_get(h) -> None:
    """GET /session/list: the signed-in browsers (Settings > Sign-in). Never a secret."""
    from . import people

    dl = _dashlogin()
    if dl is None or not h._can_act():
        from orch.pagesession import SIGNIN_MSG

        return _text(h, 403, SIGNIN_MSG)
    me = people.load(h.root)["me"]
    mine = own_sid(h)
    rows = []
    for r in dl.list_sessions(h.root):
        rows.append(
            {
                "sid": r["sid"],
                "door": r["door"],
                "device": r["device"] or "A browser",
                "person": me
                if r["door"] == "link"
                else _password_name(h, r)
                if r["door"] == "password"
                else r.get("name")
                if r["door"] == "relay"
                else r.get("person"),
                "last_used": r["last_used"],
                "until": r["expires"],
                "this": r["sid"] == mine,
            }
        )
    out = {"sessions": rows, "idle_days": dl.IDLE_DAYS, "cap_days": dl.CAP_DAYS}
    if any(r["door"] == "relay" for r in rows):  # "Signed in with <relay>" (ORCH-3033)
        from . import relaylogin

        via = (relaylogin.door(h) or {}).get("name") or "the relay"
        for r in rows:
            if r["door"] == "relay":
                r["via"] = via
    h._send(200, json.dumps(out).encode(), "application/json", {"Cache-Control": "no-store"})


def end_post(h) -> None:
    """POST /session/end {"sid"} or {"all": true}: sign out one device or every device (the fence ran). When this
    browser is among them, its cookies are dropped too."""
    dl = _dashlogin()
    if dl is None or not h._can_act():
        from orch.pagesession import SIGNIN_MSG

        return _text(h, 403, SIGNIN_MSG)
    body = _read_json(h)
    if body is None:
        return _text(h, 400, "That request could not be read.")
    mine = own_sid(h)
    if body.get("all") is True:
        ended, own = dl.end_all(h.root), True
        # the shared page session too (ORCH-3220): browsers signed in before session records hold it
        sess = getattr(h, "session", None)
        if sess is not None:
            sess.rotate()
    else:
        sid = body.get("sid")
        if not isinstance(sid, str) or not dl.logout(h.root, sid):
            return _text(h, 404, "That device is already signed out.")
        ended, own = 1, sid == mine
    # frame passes carry no device: drop them all, the open pages fetch new ones with their own sign-in
    passes = getattr(getattr(h, "server", None), "frame_passes", None)
    if passes is not None:
        passes.clear()
    hdr = {"Cache-Control": "no-store"}
    out = json.dumps({"ended": ended, "self": own}).encode()
    if not own:
        return h._send(200, out, "application/json", hdr)
    h._send(200, out, "application/json", {**hdr, "Set-Cookie": _clear_cookies(h)})


def me_get(h) -> None:
    """GET /session/me: how this browser is signed in and as whom (the page shows the login screen, the profile
    picker or the dashboard from it). Never a secret."""
    from . import people

    listed = people.load(h.root)
    tok = current(h, need_page=True)
    if tok and tok.get("door") in ("password", "relay"):  # ORCH-3033: the relay door acts the same way
        out = {
            "login": tok["door"],
            "own_name": True,  # the person signed in as themselves (no profile to pick)
            "person": person_of(h, tok),
            "needs_profile": False,
            "expires": tok["expires"],
        }
    elif tok:
        person = person_of(h, tok)
        out = {"login": "token", "person": person, "needs_profile": person is None, "expires": tok["expires"]}
    elif h._can_act():
        out = {"login": "link", "person": listed["me"], "needs_profile": False}
    else:
        out = {"login": None, "person": None, "needs_profile": False}
    out["people"] = listed["people"]
    out["token_login"] = _dashlogin() is not None
    out["password_login"] = _password_door(h)  # ORCH-3035: someone here signs in with password and code
    out["sid"] = own_sid(h) if out["login"] else None
    h._send(200, json.dumps(out).encode(), "application/json", {"Cache-Control": "no-store"})


def profile_post(h) -> None:
    """POST /session/profile {"name", "add"}: this browser's profile (token sessions only; the fence ran)."""
    from . import people

    tok = current(h, need_page=True)
    if not tok:
        from orch.pagesession import SIGNIN_MSG

        return _text(h, 403, SIGNIN_MSG)
    if tok.get("door") != "token":  # a password session is the person who signed in (ORCH-3246, H1)
        return _text(
            h, 403, "Your profile is the name you sign in with. Sign out to sign in as someone else."
        )
    body = _read_json(h)
    if body is None:
        return _text(h, 400, "That request could not be read.")
    try:
        name = people.clean_name(body.get("name"))
        listed = people.load(h.root)["people"]
        if name not in listed:
            if not body.get("add"):
                raise people.BadName("That profile is not in the list.")
            people.add(h.root, name)
    except people.BadName as e:
        return _text(h, 400, str(e))
    if not _dashlogin().set_person(h.root, tok["sid"], name):
        from orch.pagesession import SIGNIN_MSG

        return _text(h, 403, SIGNIN_MSG)
    h._send(
        200,
        json.dumps({"person": name, "people": people.load(h.root)["people"]}).encode(),
        "application/json",
        {"Cache-Control": "no-store"},
    )


def logout_post(h) -> None:
    """POST /session/logout: end this browser's session (a token login, or a sign-in link's session record) and
    clear its cookies (the fence ran)."""
    dl = _dashlogin()
    sid = own_sid(h)
    if dl is not None and sid:
        dl.logout(h.root, sid)
    h._send(200, b"{}", "application/json", {"Cache-Control": "no-store", "Set-Cookie": _clear_cookies(h)})
