"""The dashboard's sign-in session routes (ORCH-3032): who this browser is, the signed-in list, sign out.

Every way in (a one-time sign-in link, name + password + code, the relay) gives the browser its own session
(orch.dashlogin): a cookie (HttpOnly, SameSite=Strict, Secure over https) plus a page key the page sends as
X-Orch-Page. A password or relay session acts as the person who signed in.

Retired (ORCH-3034, Login 4): the login token (`odt_…`, ORCH-1035) and the profile picker ("Who is using
orch?"). POST /session {"login": …} and POST /session/profile answer 410 with how to sign in now. A token session
made before the retirement keeps acting as the profile it picked until it runs out (orch.dashlogin).

Routes: GET /session/me · POST /session/logout · GET /session/list · POST /session/end {"sid"} or {"all": true}.

Settings > Sign-in lists every signed-in browser, whatever its way in: its device, how it signed in and when it
was last used, with Sign out per device and Sign out everywhere. Any signed-in person who may act can sign out
any device (it only takes access away).
"""

from __future__ import annotations

import json

# asked for the link for another device: that link opens the sign-in link's own session, never another sign-in's
NO_DEVICE_LINK = (
    "This sign-in cannot make that link. On the other device, sign in the way you signed in here."
)
TOKEN_RETIRED = (
    "Login tokens were retired. Sign in with a link from the person who runs this workspace"
    " (they see how with orch login --status)."
)
PROFILE_RETIRED = "You act as the person you signed in as. Sign out to sign in as someone else."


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


def label_of(h, tok: dict | None) -> str | None:
    """What a token session acts under (`--by human:<label>`): a password or relay sign-in its stable id
    (`pw.p_…`, `relay.rp_…`, ORCH-3473), taken from the session record on this server, never from the request;
    a retired token its picked profile. None: it may not act. The person's current name is kept for the pages."""
    name = person_of(h, tok)
    if name is None or not tok or tok.get("door") not in ("password", "relay"):
        return name
    try:
        from orch import personid
    except ImportError:  # a stand-alone dashboard without orch next to it: the name, as before
        return name
    label = personid.signin_label(tok.get("door"), tok.get("person"))
    if label is None:
        return None  # a record without a well-formed id never acts (never falls back to the name)
    personid.remember(h.root, label, name)
    return label


def is_owner(h, tok: dict | None) -> bool:
    """A password or relay session of the workspace's owner while it may still act (ORCH-3948): the owner's own
    sign-in from another computer. A relay session is the owner when the relay gave it the right owner; a
    password session when that person is the owner here. Taken from the session record, never from the request."""
    if not tok or tok.get("door") not in ("password", "relay") or label_of(h, tok) is None:
        return False
    if tok.get("door") == "relay":
        return tok.get("right") == "owner"
    try:
        from orch import signin

        p = signin.person(h.root, tok.get("person"))
    except Exception:  # noqa: BLE001 - no core, or a sign-in file that cannot be read: not the owner (fail closed)
        return False
    return bool(p and p.get("owner") is True)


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


def _shown_sessions(h, dl) -> list[dict]:
    """The signed-in browsers this person may see and sign out: the owner every one, anyone else only the ones they
    signed in themselves (ORCH-4980)."""
    rows = dl.list_sessions(h.root)
    if not h._other_person():
        return rows
    tok = current(h, need_page=False) or {}
    who = (tok.get("door"), tok.get("person"))
    return [
        r
        for r in rows
        if r["sid"] == tok.get("sid") or (who[1] is not None and (r["door"], r.get("person")) == who)
    ]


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
    for r in _shown_sessions(h, dl):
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
    if h._other_person():  # their own devices only: the owner's sign-in is not theirs to end (ORCH-4980)
        sids = {r["sid"] for r in _shown_sessions(h, dl)}
        if body.get("all") is not True:
            sids &= {body.get("sid")} if isinstance(body.get("sid"), str) else set()
        if not sids:
            return _text(
                h, 403, "Only the owner can sign out other people's devices, so ask the owner to do it."
            )
        ended, own = sum(dl.logout(h.root, sid) for sid in sorted(sids)), mine in sids
    elif body.get("all") is True:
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
    """GET /session/me: how this browser is signed in and as whom (the page shows the sign-in screen or the
    dashboard from it). Never a secret."""
    from . import people

    listed = people.load(h.root)
    tok = current(h, need_page=True)
    if tok and tok.get("door") in ("password", "relay"):  # ORCH-3033: the relay door acts the same way
        out = {
            "login": tok["door"],
            "own_name": True,  # the person signed in as themselves (no profile to pick)
            "person": person_of(h, tok),
            # the workspace's owner on their own sign-in: runs "!" lines and command cards (ORCH-4350)
            "owner": is_owner(h, tok),
            "expires": tok["expires"],
        }
    elif tok:  # a retired token's last session (ORCH-3034): the profile it picked, until it runs out
        out = {"login": "token", "person": person_of(h, tok), "expires": tok["expires"]}
    elif h._can_act():
        out = {"login": "link", "person": listed["me"]}
    else:
        out = {"login": None, "person": None}
    if h._other_person():  # ORCH-4980: the page greys what only the owner may do, from the server's own list
        from . import actions

        out["may"] = {
            "ops": sorted(actions.EVERYONE_OPS),
            "acts": sorted(actions.EVERYONE_ACTS),
            "why": actions.OWNER_ONLY,
        }
    out["people"] = listed["people"]
    out["sign_in_page"] = (
        _dashlogin() is not None
    )  # the full-page sign-in (orch installed next to the dashboard)
    out["password_login"] = _password_door(h)  # ORCH-3035: someone here signs in with password and code
    out["sid"] = own_sid(h) if out["login"] else None
    h._send(200, json.dumps(out).encode(), "application/json", {"Cache-Control": "no-store"})


def logout_post(h) -> None:
    """POST /session/logout: end this browser's session (a token login, or a sign-in link's session record) and
    clear its cookies (the fence ran)."""
    dl = _dashlogin()
    sid = own_sid(h)
    if dl is not None and sid:
        dl.logout(h.root, sid)
    h._send(200, b"{}", "application/json", {"Cache-Control": "no-store", "Set-Cookie": _clear_cookies(h)})
