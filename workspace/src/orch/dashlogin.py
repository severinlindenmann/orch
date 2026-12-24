"""The dashboard's session records (ORCH-3032, one sign-in session).

Every browser that signs in gets its own session record, whatever the way in: a one-time sign-in link (`orch
login`, the orch menu, a link for another device made in Settings > Sign-in), name + password + authenticator
code (ORCH-3035) or the relay (ORCH-3033). A session lasts IDLE_DAYS (30) from its last use and at most
CAP_DAYS (180) from its sign-in; a use renews it, so a person who uses it weekly is never asked again.
Settings > Sign-in lists the records (device, way in, last use) with Sign out per device and Sign out
everywhere.

Login tokens (`odt_…`, ORCH-1035) and the profile a token browser picked are retired (ORCH-3034, Login 4): no
token makes a new session any more, and no browser picks or switches a profile. A token session that already
acts as a picked profile keeps working until it runs out (its token's end, at most 30 days), so nobody who is
signed in loses access at the update; a token session without a profile is no session.

Both files live in the key folder of the guarded orch home (0600, written under keys.lock, atomic replace):
- `dashboard-tokens.json`: the retired tokens, `{id, label, sha256, created, expires, revoked}` each, read
  only so the last token sessions end with their token. Removed once no token session is left.
- `dashboard-sessions.json`: `{sid, door, cookie_sha256, page_sha256, token, created, last_used, expires,
  device, person}` per browser; a relay session (door "relay", ORCH-3033) also `{name, right, iss,
  gen, relay_checked}`: the relay person id is `person`, and the session ends signin_relay.OFFLINE_MAX after
  its last good check with the relay. Never the cookie or the page key themselves, so the file cannot be
  replayed.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path

from orch import home as orch_home
from orch.errors import Refused

MAX_SESSIONS = 50
# One session record per signed-in browser (ORCH-3032, plan 2.1): it lasts IDLE_DAYS from its last use and at
# most CAP_DAYS from its sign-in, then the person signs in again. A use renews it at most every
# TOUCH_EVERY seconds (one write, not one per request).
IDLE_DAYS = 30
CAP_DAYS = 180  # the relay's hand-over lasts as long: HANDOVER_SECS in relay/src/places.rs
TOUCH_EVERY = 600
DOORS = (
    "link",
    "token",
    "password",
    "relay",
)  # how the browser signed in: a one-time sign-in link, a retired
# login token (ORCH-3034: only sessions made before the retirement, until they run out), name + password +
# authenticator code (ORCH-3035, orch.signin), or through the relay (ORCH-3033, orch.signin_relay)
DEVICE_MAX = 60
_TOKENS = "dashboard-tokens.json"
_SESSIONS = "dashboard-sessions.json"
_SID_RE = re.compile(r"[a-z0-9]{16}")


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> int:
    return int(time.time())


def _dir(root: Path, create: bool) -> Path:
    return orch_home.key_dir(root, create=create)


def _load(d: Path, name: str, key: str) -> list[dict]:
    """The list under `key`, or [] when the file is missing. A file that cannot be read or parsed is
    treated as empty (fail closed: nothing in it logs anyone in)."""
    try:
        data = json.loads(orch_home._read_guarded(d / name).decode("utf-8"))
    except FileNotFoundError:
        return []
    except (Refused, OSError, ValueError):
        return []
    items = data.get(key) if isinstance(data, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def _save(d: Path, name: str, key: str, items: list[dict]) -> None:
    orch_home._write_private(d / name, json.dumps({key: items}, indent=1, sort_keys=True) + "\n")


def _state(t: dict, now: int) -> str:
    if t.get("revoked"):
        return "revoked"
    if not isinstance(t.get("expires"), int) or t["expires"] <= now:
        return "expired"
    return "active"


# ---- sessions (dashboard server) ------------------------------------------------------------------------


def until(s: dict, now: int | None = None) -> int:
    """When the session `s` ends unless it is used again: IDLE_DAYS after its last use, never later than
    CAP_DAYS
    after its sign-in, and for a token login never after its token (`expires`)."""
    created = s.get("created") if isinstance(s.get("created"), int) else 0
    last = s.get("last_used") if isinstance(s.get("last_used"), int) else created
    end = min(last + IDLE_DAYS * 86400, created + CAP_DAYS * 86400)
    if isinstance(s.get("expires"), int):
        end = min(end, s["expires"])
    return end


def _door(s: dict) -> str:
    return s.get("door") if s.get("door") in DOORS else "token"


def device_label(user_agent) -> str:
    """A short, plain name of the browser and device from its User-Agent ("Safari on Mac"), for the signed-in
    list. Only a label: nothing is decided by it."""
    ua = user_agent if isinstance(user_agent, str) else ""
    browser = next(
        (
            name
            for key, name in (
                ("Edg/", "Edge"),
                ("OPR/", "Opera"),
                ("Firefox/", "Firefox"),
                ("CriOS/", "Chrome"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if key in ua
        ),
        "",
    )
    device = next(
        (
            name
            for key, name in (
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Android", "Android"),
                ("Windows", "Windows"),
                ("Mac OS X", "Mac"),
                ("Macintosh", "Mac"),
                ("CrOS", "Chromebook"),
                ("Linux", "Linux"),
            )
            if key in ua
        ),
        "",
    )
    if browser and device:
        return f"{browser} on {device}"[:DEVICE_MAX]
    return (browser or device or "A browser")[:DEVICE_MAX]


def _alive_sessions(d: Path, now: int, sid: str | None = None) -> list[dict]:
    """The session records that still work. A token session (retired, ORCH-3034) also needs its token and the
    profile it picked before the retirement. `sid`: only that session is checked (a request looks up its own;
    checking every other one re-read the people file per session, ORCH-3724)."""
    tokens = {t.get("id"): t for t in _load(d, _TOKENS, "tokens")}
    out = []
    for s in _load(d, _SESSIONS, "sessions"):
        if until(s) <= now or (sid is not None and s.get("sid") != sid):
            continue
        if _door(s) == "token":
            t = tokens.get(s.get("token"))
            if t is None or _state(t, now) != "active" or not isinstance(s.get("person"), str):
                continue
        if _door(s) == "password" and not _person_ok(d, s.get("person"), s.get("gen")):
            continue  # removed, or their sign-in was reset
        if _door(s) == "relay" and not _relay_ok(d, s, now):
            continue  # the door is off, or no good check with the relay for too long
        out.append(s)
    return out


def _person_ok(d: Path, pid, gen) -> bool:
    """A password session's person can still sign in (orch.signin): not removed, not reset, and no new
    authenticator since this session's sign-in (the person's `gen` is still the session's)."""
    from orch import signin

    try:
        data = signin._load(d)
    except Exception:  # noqa: BLE001 - an unreadable people file: nobody
        return False
    p = signin._person(data, pid)
    return (
        p is not None and isinstance(p.get("totp"), dict) and isinstance(gen, int) and signin.gen_of(p) == gen
    )


def _relay_ok(d: Path, s: dict, now: int) -> bool:
    """A relay session still counts: the owner keeps the relay door on, and its last good check with the
    relay is less than signin_relay.OFFLINE_MAX ago (the check itself runs on use, in session())."""
    from orch import signin_relay

    checked = s.get("relay_checked")
    return (
        isinstance(checked, int)
        and now - checked < signin_relay.OFFLINE_MAX
        and signin_relay._on_in(d)
        and isinstance(s.get("name"), str)
    )


def _add_session(d: Path, entry: dict, now: int) -> None:
    """Store a new session record (under the key lock), dropping ended ones and, past MAX_SESSIONS, the ones
    unused longest (never by sign-in time: a phone signed in long ago and used every day stays, ORCH-3715)."""
    sessions = [s for s in _load(d, _SESSIONS, "sessions") if until(s) > now]
    sessions.sort(key=_last_use)
    sessions = sessions[-(MAX_SESSIONS - 1) :] if MAX_SESSIONS > 1 else []
    sessions.append(entry)
    _save(d, _SESSIONS, "sessions", sessions)


def _last_use(s: dict) -> int:
    last = s.get("last_used") if isinstance(s.get("last_used"), int) else s.get("created")
    return last if isinstance(last, int) else 0


def _new_sid(d: Path) -> str:
    taken = {s.get("sid") for s in _load(d, _SESSIONS, "sessions")}
    sid = secrets.token_hex(8)
    while sid in taken:
        sid = secrets.token_hex(8)
    return sid


def open_link_session(root: Path, device: str = "", current=None) -> dict | None:
    """A session record for a browser that spent a one-time sign-in link (the page server checked the link).
    Returns `{sid, cookie, page, until}` (cookie and page key only here, once) or None when the key folder is
    not there. `current`: the link cookie the browser already sends. When it belongs to a link session that
    still works, that record is kept (same id, a new cookie secret and page key, used now), so opening the
    dashboard again and again does not fill Settings > Sign-in with one browser (ORCH-3715). Otherwise a new
    id; nothing of an older session is reused."""
    try:
        d = _dir(root, create=True)
    except (Refused, OSError):
        return None
    now = _now()
    with orch_home._key_lock(d):
        kept = _renew_link(d, current, device, now)
        if kept:
            return kept
        sid = _new_sid(d)
        cookie = f"{sid}.{secrets.token_urlsafe(32)}"
        page = secrets.token_urlsafe(32)
        entry = {
            "sid": sid,
            "door": "link",
            "cookie_sha256": _sha(cookie),
            "page_sha256": _sha(page),
            "token": None,
            "created": now,
            "last_used": now,
            "device": str(device or "")[:DEVICE_MAX],
            "person": None,
        }
        _add_session(d, entry, now)
    return {"sid": sid, "cookie": cookie, "page": page, "until": until(entry)}


def _renew_link(d: Path, cookie, device: str, now: int) -> dict | None:
    """Under the key lock: the link session of `cookie` with a new page key, or None (no such working link
    session, or a wrong cookie)."""
    if not isinstance(cookie, str) or "." not in cookie or len(cookie) > 200:
        return None
    sid = cookie.split(".", 1)[0]
    if not _SID_RE.fullmatch(sid):
        return None
    if not any(s.get("sid") == sid and _door(s) == "link" for s in _alive_sessions(d, now)):
        return None
    sessions = _load(d, _SESSIONS, "sessions")
    s = next((x for x in sessions if x.get("sid") == sid), None)
    if s is None or not hmac.compare_digest(str(s.get("cookie_sha256", "")).encode(), _sha(cookie).encode()):
        return None
    # a new cookie secret too, never the one the browser sent: a cookie planted in the browser by someone
    # else is never kept as this person's session (no session fixation)
    cookie = f"{sid}.{secrets.token_urlsafe(32)}"
    page = secrets.token_urlsafe(32)
    s["cookie_sha256"] = _sha(cookie)
    s["page_sha256"] = _sha(page)
    s["last_used"] = now
    if device:
        s["device"] = str(device)[:DEVICE_MAX]
    _save(d, _SESSIONS, "sessions", sessions)
    return {"sid": sid, "cookie": cookie, "page": page, "until": until(s, now)}


def open_password_session(root: Path, pid: str, device: str = "", gen: int | None = None) -> dict | None:
    """A new session record for a person who just passed both steps of orch.signin (name + password, then the
    authenticator or a recovery code). Returns `{sid, cookie, page, expires}` (cookie and page key only here,
    once). A new id on every sign-in."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return None
    now = _now()
    with orch_home._key_lock(d):
        sid = _new_sid(d)
        cookie = f"{sid}.{secrets.token_urlsafe(32)}"
        page = secrets.token_urlsafe(32)
        entry = {
            "sid": sid,
            "door": "password",
            "cookie_sha256": _sha(cookie),
            "page_sha256": _sha(page),
            "token": None,
            "created": now,
            "last_used": now,
            "device": str(device or "")[:DEVICE_MAX],
            "person": pid,
            "gen": gen if isinstance(gen, int) else _gen_now(d, pid),
        }
        _add_session(d, entry, now)
    return {"sid": sid, "cookie": cookie, "page": page, "expires": until(entry)}


def open_relay_session(root: Path, person: dict, device: str = "") -> dict | None:
    """A new session record for a person the relay signed in (orch.signin_relay.finish checked the hand-over).
    `person`: `{id, name, right, iss, gen}`. Returns `{sid, cookie, page, expires}` (cookie and page key only
    here, once). A new id on every sign-in."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return None
    now = _now()
    with orch_home._key_lock(d):
        sid = _new_sid(d)
        cookie = f"{sid}.{secrets.token_urlsafe(32)}"
        page = secrets.token_urlsafe(32)
        entry = {
            "sid": sid,
            "door": "relay",
            "cookie_sha256": _sha(cookie),
            "page_sha256": _sha(page),
            "token": None,
            "created": now,
            "last_used": now,
            "device": str(device or "")[:DEVICE_MAX],
            "person": person["id"],
            "name": person["name"],
            "right": person["right"],
            "iss": person.get("iss"),
            "gen": person.get("gen"),
            "relay_checked": now,
        }
        handover = person.get("handover")  # the relay's id of this sign-in for `places` (ORCH-4249)
        if isinstance(handover, str) and re.fullmatch(r"sh_[A-Za-z0-9_-]{3,100}", handover):
            entry["handover"] = handover  # kept in the session record only: never shown, never logged
        _add_session(d, entry, now)
    return {"sid": sid, "cookie": cookie, "page": page, "expires": until(entry)}


def relay_handover(root: Path, sid) -> str | None:
    """The relay's hand-over id kept with the relay session `sid` (for orch.signin_relay.places), or None."""
    try:
        d = _dir(root, create=False)
        for s in _load(d, _SESSIONS, "sessions"):
            if s.get("sid") == sid and _door(s) == "relay":
                h = s.get("handover")
                return h if isinstance(h, str) else None
    except (Refused, OSError):
        return None
    return None


def relay_checked(root: Path, sid, name: str, right: str, now: int) -> None:
    """A good check with the relay for the relay session `sid`: its time, and the name and right it gave."""
    with contextlib.suppress(Refused, OSError):
        d = _dir(root, create=False)
        with orch_home._key_lock(d):
            sessions = _load(d, _SESSIONS, "sessions")
            for s in sessions:
                if s.get("sid") == sid and _door(s) == "relay":
                    s.update(name=name, right=right, relay_checked=now)
                    _save(d, _SESSIONS, "sessions", sessions)
                    return


def end_session(root: Path, sid) -> None:
    """End one session (a relay session the relay no longer vouches for)."""
    if isinstance(sid, str):
        logout(root, sid)


def end_door(root: Path, door: str) -> int:
    """Sign out every session of one door (the owner turned the relay door off). Returns how many ended."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return 0
    with orch_home._key_lock(d):
        sessions = _load(d, _SESSIONS, "sessions")
        left = [s for s in sessions if _door(s) != door]
        if len(left) != len(sessions):
            _save(d, _SESSIONS, "sessions", left)
    return len(sessions) - len(left)


def _gen_now(d: Path, pid) -> int:
    from orch import signin

    p = signin._person(signin._load(d), pid)
    return signin.gen_of(p) if p else -1


def end_person(root: Path, pid: str, keep: str | None = None, gen: int | None = None) -> int:
    """Sign out every password session of the person `pid` (a reset, a removal, a new authenticator), except
    the session `keep`. Returns how many ended."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return 0
    with orch_home._key_lock(d):
        sessions = _load(d, _SESSIONS, "sessions")
        left = [
            s
            for s in sessions
            if not (_door(s) == "password" and s.get("person") == pid and s.get("sid") != keep)
        ]
        for s in left:  # the kept session takes the person's new generation
            if keep and s.get("sid") == keep and isinstance(gen, int):
                s["gen"] = gen
        _save(d, _SESSIONS, "sessions", left)
    return len(sessions) - len(left)


def _public_session(s: dict) -> dict:
    return {
        "sid": s.get("sid"),
        "door": _door(s),
        "token": s.get("token"),
        "expires": until(s),
        "person": s.get("person"),
        "device": s.get("device") or "",
        "created": s.get("created"),
        "last_used": s.get("last_used") or s.get("created"),
        **({"name": s.get("name"), "right": s.get("right")} if _door(s) == "relay" else {}),
    }


def _touch(d: Path, sid: str, now: int) -> None:
    """Renew the session on use: its last use moves to now (at most every TOUCH_EVERY seconds)."""
    with contextlib.suppress(Refused, OSError), orch_home._key_lock(d):
        sessions = _load(d, _SESSIONS, "sessions")
        for s in sessions:
            if s.get("sid") == sid and until(s) > now:
                s["last_used"] = now
                _save(d, _SESSIONS, "sessions", sessions)
                return


def session(
    root: Path,
    cookie,
    page=None,
    *,
    need_page: bool = True,
    door: str | tuple = ("token", "password", "relay"),
) -> dict | None:
    """The browser session for this cookie (and page key, unless `need_page` is False: a read), or None.
    `door`: the kind of cookie this is (a token or password login's cookie, or a sign-in link's). Checked
    against the store
    every time: an ended session, a signed-out one or (for a token login) a revoked or expired token is no
    session. A use renews the session (IDLE_DAYS from now, never past CAP_DAYS)."""
    if not isinstance(cookie, str) or "." not in cookie or len(cookie) > 200:
        return None
    sid = cookie.split(".", 1)[0]
    if not _SID_RE.fullmatch(sid):
        return None
    if need_page and (not isinstance(page, str) or not page or len(page) > 200):
        return None
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return None
    now = _now()
    _relay_recheck(root, d, sid, cookie, now)
    for s in _alive_sessions(d, now, sid):
        if s.get("sid") != sid or _door(s) not in ((door,) if isinstance(door, str) else door):
            continue
        if not hmac.compare_digest(str(s.get("cookie_sha256", "")).encode(), _sha(cookie).encode()):
            return None
        if need_page and not hmac.compare_digest(str(s.get("page_sha256", "")).encode(), _sha(page).encode()):
            return None
        last = s.get("last_used") if isinstance(s.get("last_used"), int) else s.get("created") or 0
        if now - last >= TOUCH_EVERY:
            _touch(d, sid, now)
            s["last_used"] = now
        return _public_session(s)
    return None


def _relay_recheck(root: Path, d: Path, sid: str, cookie: str, now: int) -> None:
    """A relay session in use whose last good check is signin_relay.CHECK_EVERY or more ago asks the relay
    again (orch.signin_relay.recheck): a removed person or right ends it. Only for the right cookie, so a
    guessed session id makes no request to the relay."""
    s = next((x for x in _load(d, _SESSIONS, "sessions") if x.get("sid") == sid), None)
    if s is None or _door(s) != "relay" or until(s) <= now:
        return
    if not hmac.compare_digest(str(s.get("cookie_sha256", "")).encode(), _sha(cookie).encode()):
        return
    from orch import signin_relay

    checked = s.get("relay_checked") if isinstance(s.get("relay_checked"), int) else 0
    if now - checked >= signin_relay.CHECK_EVERY:
        signin_relay.recheck(root, s)


def alive(root: Path, sid) -> dict | None:
    """The session `sid` while it (and its token) still work (for a pass minted from it: an add-on page's
    frame
    pass ends when its browser signs out or its token is revoked), else None.
    `{sid, door, token, expires, person, device, created, last_used}`."""
    if not isinstance(sid, str) or not _SID_RE.fullmatch(sid):
        return None
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return None
    s = next((s for s in _alive_sessions(d, _now(), sid) if s.get("sid") == sid), None)
    return _public_session(s) if s else None


def list_sessions(root: Path) -> list[dict]:
    """Every signed-in browser, last used first (Settings > Sign-in). No secret in it."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return []
    rows = [_public_session(s) for s in _alive_sessions(d, _now())]
    return sorted(rows, key=lambda s: s.get("last_used") or 0, reverse=True)


def end_all(root: Path) -> int:
    """Sign out every browser (Settings > Sign out everywhere). Returns how many sessions ended."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return 0
    from orch.pagesession import end_insights_session

    with orch_home._key_lock(d):
        n = len(_load(d, _SESSIONS, "sessions"))
        _save(d, _SESSIONS, "sessions", [])  # first: a failed insights write never keeps a browser in
        end_insights_session(root)
    return n


def from_headers(root: Path, headers, need_page: bool = True) -> dict | None:
    """The browser session of a request (its Cookie and X-Orch-Page headers), or None. The one place the
    dashboard's token cookie and page key are read from a request."""
    from http.cookies import SimpleCookie

    try:
        c = SimpleCookie(headers.get("Cookie") or "").get(cookie_name(root))
    except Exception:  # noqa: BLE001 - a broken cookie header is no session
        return None
    if c is None:
        return None
    return session(root, c.value, headers.get("X-Orch-Page"), need_page=need_page)


def logout(root: Path, sid: str) -> bool:
    """End one browser session (sign out one device)."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return False
    with orch_home._key_lock(d):
        sessions = _load(d, _SESSIONS, "sessions")
        left = [s for s in sessions if s.get("sid") != sid]
        if len(left) == len(sessions):
            return False
        _save(d, _SESSIONS, "sessions", left)
    return True


def retire_tokens(root: Path) -> bool:
    """Migration of the retired login tokens (ORCH-3034): once no token session is left, remove the tokens
    file and the ended token session records. Called when the dashboard starts; True when the file was
    removed."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return False
    if not (d / _TOKENS).exists():
        return False
    now = _now()
    with orch_home._key_lock(d):
        alive = _alive_sessions(d, now)
        if any(_door(s) == "token" for s in alive):
            return False
        sessions = _load(d, _SESSIONS, "sessions")
        left = [s for s in sessions if _door(s) != "token"]
        if len(left) != len(sessions):
            _save(d, _SESSIONS, "sessions", left)
        with contextlib.suppress(FileNotFoundError):
            (d / _TOKENS).unlink()
    return True


def cookie_name(root: Path) -> str:
    """One name per workspace, not per port: a restart on another port (or behind a gateway) keeps the
    browser signed in."""
    with contextlib.suppress(Exception):
        name = re.sub(r"[^a-z0-9]", "", orch_home.key_dir(root, create=False).name.lower())[:16]
        if name:
            return f"orch_dash_{name}"
    return "orch_dash"
