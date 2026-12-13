"""Sign in with name, password and authenticator code (ORCH-3035, Login 2): the dashboard's routes for orch.signin.

The door for a network address: a person opens the dashboard's https address on any device, types their name
and password, then the 6-digit code of their authenticator app (or one recovery code), and the browser gets a
session record (orch.dashlogin, door "password": 30 days from its last use, at most 180). They act as
themselves (`--by human:<name>`), like a token login with a picked profile.

Before anyone is set up, the person who runs the workspace makes a setup link (`orch login --setup`); after
that a person who manages people invites others and resets a lost sign-in (Settings > Sign-in). A change to
sign-in (a new authenticator, new recovery codes, an invite, a reset, a removal) needs a sign-in from the last
10 minutes or a fresh code (step-up).

Transport: the password and the codes are only taken over https (the page's Origin is https, checked to equal
this Host by the fence), or on this computer's own address. Plain http from another computer is refused with
one line. Nothing here logs a password, code or link.

Routes (all POST, the fence ran; the first four need no sign-in, like the sign-in link):
  /signin/password {name, password} -> {half}            /signin/code {half, code | recovery} -> session
  /signin/link {link} -> {kind, name}                     /signin/setup {link, name, password} -> {otpauth, key}
  /signin/setup/finish {link, code} -> session + {recovery}
  /signin/authenticator {code?} -> {otpauth, key}         /signin/authenticator/finish {code} -> {recovery}
  /signin/recovery-codes {code?} -> {recovery}            /signin/invite {name, admin, code?} -> {fragment}
  /signin/reset {id, code?} -> {fragment}                 /signin/remove {id, code?}
  GET /signin/people -> {people, me, log}
"""

from __future__ import annotations

import ipaddress
import json
import time

from . import tokenlogin

OPEN = ("/signin/password", "/signin/code", "/signin/link", "/signin/setup", "/signin/setup/finish")
SIGNED_IN = (
    "/signin/authenticator",
    "/signin/authenticator/finish",
    "/signin/recovery-codes",
    "/signin/invite",
    "/signin/reset",
    "/signin/remove",
)
ROUTES = OPEN + SIGNED_IN
NEEDS_CODE = "Type the code from your authenticator app to make this change."
NOT_PASSWORD = "Sign in with your name and password to change this."


def _mods():
    try:
        from orch import dashlogin, signin
    except ImportError:  # a stand-alone dashboard without orch next to it: no password sign-in
        return None, None
    return signin, dashlogin


def secure(h) -> bool:
    """The page is on https (a TLS proxy in front), or on this computer's own address (loopback, not the port
    for other computers). The fence already checked that Origin equals this Host."""
    origin = (h.headers.get("Origin") or "").lower()
    if origin.startswith("https://"):
        return True
    raw = (h.headers.get("Host") or "").strip().lower()
    host = raw.rsplit("]", 1)[0] + "]" if raw.startswith("[") else raw.split(":", 1)[0]
    return host in ("127.0.0.1", "localhost", "[::1]") and not h._remote()


def _addr(h) -> str:
    """Who counts for the wrong-try limit: the socket peer; when the peer is this machine (the https proxy in front),
    the right-most X-Forwarded-For entry, the one that proxy added (as the relay's client_addr). Without this every
    person behind the proxy shared one count, and 30 wrong tries locked everyone out (ORCH-3706). It only keys the
    count; it never lets anyone in."""
    try:
        peer = str(h.client_address[0])
    except (AttributeError, IndexError, TypeError):
        return ""
    try:
        loopback = ipaddress.ip_address(peer.removeprefix("::ffff:")).is_loopback
    except ValueError:
        return peer
    if not loopback:
        return peer
    try:
        values = h.headers.get_all("X-Forwarded-For") or []
    except AttributeError:
        return peer
    parts = [x.strip() for v in values for x in str(v).split(",")]
    try:
        return str(ipaddress.ip_address(parts[-1])) if parts else peer
    except ValueError:
        return peer


def _json(h, code: int, obj: dict, extra: dict | None = None):
    return h._send(
        code, json.dumps(obj).encode(), "application/json", {"Cache-Control": "no-store", **(extra or {})}
    )


def _text(h, code: int, text: str, extra: dict | None = None):
    return h._send(
        code, text.encode(), "text/plain; charset=utf-8", {"Cache-Control": "no-store", **(extra or {})}
    )


def _refusal(h, e: Exception):
    signin, _ = _mods()
    if signin is not None and isinstance(e, signin.TooMany):
        return _text(h, 429, str(e), {"Retry-After": str(e.wait)})
    return _text(h, 403, str(e))


def _session_answer(h, pid: str, gen: int, extra: dict | None = None):
    """Open the session record and hand the browser its cookie and page key (once)."""
    signin, dl = _mods()
    s = dl.open_password_session(h.root, pid, tokenlogin.device(h), gen=gen)
    if not s:
        return _text(h, 503, "The sign-in could not be saved. Try again.")
    p = signin.person(h.root, pid) or {}
    # the cookie lives to the hard cap; the server record ends the session IDLE_DAYS after its last use (a use
    # renews only the record, the cookie is never sent again), like the link door's cookie_life (ORCH-3714)
    max_age = dl.CAP_DAYS * 86400
    body = {"secret": s["page"], "login": "password", "person": p.get("name"), **(extra or {})}
    return _json(
        h,
        200,
        body,
        {"Set-Cookie": tokenlogin.cookie_header(h, dl.cookie_name(h.root), s["cookie"], max_age)},
    )


def current(h) -> dict | None:
    """This request's password session (cookie + page key), or None."""
    tok = tokenlogin.current(h, need_page=True)
    return tok if tok and tok.get("door") == "password" else None


def _fresh(tok: dict) -> bool:
    signin, _ = _mods()
    return isinstance(tok.get("created"), int) and time.time() - tok["created"] < signin.FRESH


def _workspace(h) -> str:
    return h.root.name[:40]


def post(h, path: str):
    """One /signin/* POST (do_POST ran the frame check). The fence runs here."""
    signin, dl = _mods()
    if signin is None:
        return _text(h, 404, "Sign-in with a password is not available in this install.")
    why = h._fence(at_login=path in OPEN)
    if why:
        return _text(h, 403, why)
    if getattr(h, "_frame", None):
        return _text(h, 403, "This request was refused.")
    if not secure(h):
        return _text(h, 403, signin.NEEDS_HTTPS)
    if path in ROUTES:
        from . import relaylogin

        relay = relaylogin.door(h)
        if relay:  # ORCH-3033: the owner pinned the door through the relay; no password route stays open
            return _text(
                h, 403, f"This workspace signs in with {relay['name']}. Use Sign in with {relay['name']}."
            )
    body = tokenlogin._read_json(h, limit=1000)
    if body is None:
        return _text(h, 400, "That request could not be read.")
    try:
        return _route(h, path, body, signin, dl)
    except signin.Refused as e:  # Refused and TooMany
        return _refusal(h, e)


def _route(h, path: str, body: dict, signin, dl):
    root, addr = h.root, _addr(h)
    if path == "/signin/password":
        half = signin.password_step(root, body.get("name"), body.get("password"), addr=addr)
        return _json(h, 200, {"half": half})
    if path == "/signin/code":
        rec = body.get("recovery")
        got = signin.code_step(
            root,
            body.get("half"),
            code=None if rec is not None else body.get("code"),
            recovery=rec,
            addr=addr,
            device=tokenlogin.device(h),
        )
        extra = {"recovered": got["recovered"], "recovery_left": got["recovery_left"]}
        return _session_answer(h, got["person"]["id"], got["person"]["gen"], extra)
    if path == "/signin/link":
        info = signin.link_info(root, body.get("link"))
        if not info:
            return _text(h, 403, signin.BAD_LINK)
        return _json(h, 200, {"kind": info["kind"], "name": info["name"]})
    if path == "/signin/setup":
        got = signin.setup_begin(
            root, body.get("link"), body.get("name"), body.get("password"), _workspace(h)
        )
        return _json(h, 200, got)
    if path == "/signin/setup/finish":
        done = signin.setup_finish(root, body.get("link"), body.get("code"), device=tokenlogin.device(h))
        return _session_answer(h, done["person"]["id"], done["person"]["gen"], {"recovery": done["recovery"]})
    # the rest: a signed-in password session only
    tok = current(h)
    if not tok:
        return _text(h, 403, NOT_PASSWORD)
    pid = tok["person"]
    # the new authenticator's first code goes in `code`: its pending secret was made only after a step-up
    # (/signin/authenticator, below) and dies after ten minutes, so finishing it needs no second one (review L3)
    if not _fresh(tok) and path != "/signin/authenticator/finish":
        code = body.get("code")
        if not code:
            return _text(h, 401, NEEDS_CODE)
        if not signin.verify_code(root, pid, code, addr=addr):
            return _text(h, 403, signin.BAD_CODE)
    if path == "/signin/authenticator":
        return _json(h, 200, signin.authenticator_begin(root, pid, _workspace(h)))
    if path == "/signin/authenticator/finish":
        codes = signin.authenticator_finish(
            root, pid, body.get("code"), keep_sid=tok["sid"], device=tokenlogin.device(h)
        )
        return _json(h, 200, {"recovery": codes})
    if path == "/signin/recovery-codes":
        return _json(h, 200, {"recovery": signin.new_recovery_codes(root, pid)})
    if path == "/signin/invite":
        link = signin.invite(root, pid, body.get("name"), admin=body.get("admin") is True)
        return _json(h, 200, {"fragment": "#setup=" + link, "valid_seconds": signin.INVITE_LIFE})
    if path == "/signin/reset":
        link = signin.reset(root, pid, body.get("id"))
        return _json(h, 200, {"fragment": "#setup=" + link, "valid_seconds": signin.SETUP_LIFE})
    if path == "/signin/remove":
        signin.remove(root, pid, body.get("id"))
        return _json(h, 200, {"removed": True})
    return _text(h, 404, "not found")


def people_get(h):
    """GET /signin/people: who signs in with a password here (Settings > Sign-in). A signed-in person only; the
    sign-in log only for a person who manages people. Never a secret."""
    signin, _ = _mods()
    if signin is None or not h._can_act():
        from orch.pagesession import SIGNIN_MSG

        return _text(h, 403, SIGNIN_MSG)
    tok = current(h)
    me = signin.person(h.root, tok["person"]) if tok else None
    rows = signin.people(h.root)
    out = {
        "people": [{k: r[k] for k in ("id", "name", "admin", "owner", "ready")} for r in rows],
        "me": me and {k: me[k] for k in ("id", "name", "admin", "recovery_left")},
        "fresh": bool(tok and _fresh(tok)),
    }
    if me and me["admin"]:
        names = {r["id"]: r["name"] for r in rows}
        out["log"] = [
            {
                "at": e.get("at"),
                "what": e.get("what"),
                "name": names.get(e.get("person"), ""),
                "by": names.get(e.get("by"), ""),
            }
            for e in signin.log(h.root, 30)
        ]
    return _json(h, 200, out)


def door_get(h):
    """GET /signin/door: whether this workspace has the password door (someone set up), or the door through the
    relay (ORCH-3033: `relay: {name}`, pinned by the owner: then the password door is not offered), for the login
    screen of a browser that is not signed in. No sign-in needed: it says nothing else."""
    from . import relaylogin

    signin, _ = _mods()
    relay = relaylogin.door(h)
    password = bool(relay is None and signin is not None and signin.has_people(h.root))
    return _json(h, 200, {"password": password, "relay": relay})
