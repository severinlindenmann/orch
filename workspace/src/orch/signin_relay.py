"""Sign in to the dashboard through the relay (ORCH-3033, Login 3 of the login plan ORCH-3027, part 2.4).

Contract: contracts/relay-signin.md. The relay this workspace is connected to keeps the people (name,
password, authenticator code); the dashboard is its client, over the workspace's own relay token (no new
pairing):

1. `start`: the dashboard makes `state`, `nonce`, a PKCE verifier (S256) and a value for the browser (kept
   in an HttpOnly cookie, only its sha256 here), and asks the relay for a flow with `return_to` =
   `<origin>/signin/relay/back`. The browser goes to the relay's sign-in page.
2. The relay sends the browser back with `code` and `state`. `finish` takes the pending flow out first (one
   use), checks the browser's value, exchanges the code with the verifier, and checks the relay's hand-over:
   the Ed25519 seal against the relay key pinned on the first exchange, `v`, `iss`, `aud`, `nonce`,
   `iat`/`exp` (30 s clock skew), the right (owner or member) and the name (never a password person's name
   or one of the owner's names at this computer, unless the relay right is owner).
3. The browser gets a session record of orch.dashlogin (door "relay"). On use it is checked with the relay
   at most every CHECK_EVERY seconds: a removed person or right ends it; while the relay cannot be reached it
   keeps working at most OFFLINE_MAX after its last good check.

The door is pinned by the owner (`orch relay signin on|off`, off by default): while it is on, the login
screen shows only "Sign in with <relay>" and never falls back to the password door when the relay is down.

Files in the key folder of the guarded orch home (0600, written under keys.lock, atomic replace):
- `relay-signin.json`: `{on, pin: {key, iss, at} | null}`. `orch relay connect` clears the pin and turns the
  door off (a person turns it on again for the new relay).
- `relay-signin-flows.json`: the open flows (`state` sha256, verifier, nonce, browser value sha256, origin,
  relay origin, created), at most FLOW_LIFE old, at most MAX_FLOWS.

The relay counts every flow against the workspace (contracts/relay-signin.md: 20 open, 60 an hour), and the
start needs no sign-in. So `start` gives each client address (an IPv6 address by its /64) its own budget,
ADDR_STARTS, kept in memory by the page server like the password door's address tries (ORCH-3684): one
caller cannot use up the workspace's budget and lock everyone else out. Callers whose address is not known
share one budget (UNKNOWN_STARTS), also under the relay's.
Nothing here logs a code, verifier, nonce or browser value.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

from orch import home as orch_home
from orch import net
from orch.errors import Refused

SETTINGS = "relay-signin.json"
FLOWS = "relay-signin-flows.json"
FLOW_LIFE = 600  # a started sign-in waits 10 minutes for the person at the relay
MAX_FLOWS = 100
SKEW = 30  # clock difference allowed between the relay and this computer
CHECK_EVERY = 600  # a relay session asks the relay again after 10 minutes of use
CHECK_TIMEOUT = 3
OFFLINE_MAX = (
    24 * 3600
)  # a relay that cannot be reached: the session keeps working this long after its last check
RIGHTS = ("owner", "member")
# Starts per client address: (window in seconds, most starts in it). Far under the relay's 20 open and 60 an
# hour per workspace, so one address never holds more than a quarter of it.
ADDR_STARTS = ((FLOW_LIFE, 5), (3600, 10))
# Starts whose address is not known (UNKNOWN: a proxy in front that does not say who called) share one budget,
# still under the relay's, so a caller hidden that way cannot use up what callers with an address have left.
UNKNOWN = "?"
UNKNOWN_STARTS = ((FLOW_LIFE, 10), (3600, 30))
ADDR_KEEP = 5000  # addresses remembered at most (memory stays bounded)
BACK_PATH = "/signin/relay/back"
_STATE_RE = re.compile(r"[A-Za-z0-9_-]{22,128}")
_CODE_RE = re.compile(r"[A-Za-z0-9_-]{16,256}")
_PERSON_RE = re.compile(r"rp_[A-Za-z0-9_-]{4,64}")
_B64URL_RE = re.compile(r"[A-Za-z0-9_-]*")
_HANDOVER_RE = re.compile(
    r"sh_[A-Za-z0-9_-]{3,100}"
)  # the relay's id of one sign-in, for `places` (ORCH-4249)
PLACES_FRESH = 60  # a places list older than a minute is asked again (ORCH-4525)
PLACES_MAX = 200
RIGHT_FRESH = 60  # a person's right is asked again after a minute (current_right)
RIGHTS_FILE = "relay-rights.json"  # the relay's last answer per person, in the key folder
PLACES_TIMEOUT = 4
_COLOR_RE = re.compile(r"[a-z0-9-]{1,32}")  # what the dashboard's look accepts for an icon id or a colour
_WSID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

ENDED = "This sign-in has ended or was already used. Start again."
BAD_BROWSER = "This sign-in was started in another browser. Start again in this one."
NOT_ON = "This workspace does not sign in through the relay. Ask the person who runs it how to sign in."
KEY_CHANGED = (
    "The relay's sign-in key changed, so orch refused this sign-in. "
    "The person who runs this workspace connects the relay again: orch relay connect"
)
BAD_HANDOVER = "The relay's answer could not be checked, so orch refused this sign-in. Try again."
NO_RIGHT = "The relay did not give you a right to this workspace. Ask your relay admin."
BAD_NAME = "Your relay name has characters this workspace cannot show. Ask your relay admin to rename you."


class TooMany(Refused):
    """Too many sign-in attempts came from this client address: `wait` seconds until the next may start."""

    def __init__(self, wait: int):
        super().__init__("Too many sign-in attempts came from here. Wait a few minutes, then try again.")
        self.wait = max(1, int(wait))


class Unreachable(Refused):
    """The relay gave no answer (or a gateway answered for it): the login screen says so, no fallback."""


def _now() -> int:
    return int(time.time())


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _unb64url(s) -> bytes:
    if not isinstance(s, str) or not _B64URL_RE.fullmatch(s) or len(s) % 4 == 1 or len(s) > 400:
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _dir(root: Path, create: bool) -> Path:
    return orch_home.key_dir(root, create=create)


def _read(d: Path, name: str) -> dict:
    """A JSON object of the key folder, or {} when missing or unreadable (fail closed: nothing signs in)."""
    try:
        data = json.loads(orch_home._read_guarded(d / name).decode("utf-8"))
    except (FileNotFoundError, Refused, OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(d: Path, name: str, data: dict) -> None:
    orch_home._write_private(d / name, json.dumps(data, indent=1, sort_keys=True) + "\n")


def origin_of(url) -> str | None:
    """`scheme://host[:port]` of an http(s) address (lowercase, no path), or None."""
    try:
        p = urllib.parse.urlsplit(url) if isinstance(url, str) else None
        if p is None or p.scheme not in ("http", "https") or not p.hostname or "@" in p.netloc:
            return None
        port = p.port
    except ValueError:
        return None
    host = p.hostname.lower()
    host = f"[{host}]" if ":" in host else host
    default = {"http": 80, "https": 443}[p.scheme]
    return f"{p.scheme}://{host}" + (f":{port}" if port and port != default else "")


def _loopback(origin: str) -> bool:
    host = urllib.parse.urlsplit(origin).hostname or ""
    return host in ("127.0.0.1", "localhost", "::1")


# ---- the owner's switch -----------------------------------------------------------------------------


def _connected(root: Path) -> dict | None:
    try:
        return net.load_service(root, "relay")
    except Refused:
        return None


def relay_name(root: Path) -> str | None:
    """How the relay is named on screen ("Sign in with <name>"): its host. None when not connected."""
    cfg = _connected(root)
    return net.shown_host(cfg["url"]) if cfg else None


def relay_web_url(root: Path) -> str | None:
    """The relay's own https address (origin only) for the link "All my workspaces", or None."""
    cfg = _connected(root)
    return _https_origin(cfg["url"]) if cfg else None


def _on_in(d: Path) -> bool:
    return _read(d, SETTINGS).get("on") is True


def door_on(root: Path) -> bool:
    """The relay door is on: the owner turned it on, the relay is connected and its add-on is on here (while
    it is off nothing names the relay, R1.1)."""
    from orch import addons

    try:
        d = _dir(root, create=False)
        on = "relay" in addons.active(root)
    except (Refused, OSError, ValueError):
        return False
    return on and _on_in(d) and _connected(root) is not None


def turn_on(root: Path) -> dict:
    """`orch relay signin on`: a person only (refused under an agent tool), and only with a connected relay
    that offers sign-in. Returns the status."""
    from orch import pagelaunch, tickets

    if tickets.helper_tool() is not None and not pagelaunch.is_test_workspace(root):
        raise Refused("Only a person can change how people sign in. Run this in your own terminal.")
    cfg = net.load_service(root, "relay")  # not connected: says how to connect
    try:
        _, got = net.call_json(
            "GET", cfg["url"] + "/v1/signin/key", net.auth_headers(cfg), timeout=10, redirects=False
        )
    except Refused as e:
        if getattr(e, "status", None) == 404:
            raise Refused(
                f"{net.shown_host(cfg['url'])} does not offer sign-in yet. Ask your relay admin to update it."
            ) from None
        raise
    if not isinstance(got, dict) or got.get("alg") != "ed25519":
        raise Refused(
            f"{net.shown_host(cfg['url'])} does not offer sign-in yet. Ask your relay admin to update it."
        )
    d = _dir(root, create=True)
    with orch_home._key_lock(d):
        data = _read(d, SETTINGS)
        data["on"] = True
        _write(d, SETTINGS, data)
    from orch import dashlogin

    dashlogin.end_door(root, "password")  # the door is pinned to the relay: no password session stays open
    return status(root)


def turn_off(root: Path) -> dict:
    """`orch relay signin off`: the door closes and every relay session ends. Open to anyone (it only takes
    access away)."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return status(root)
    with orch_home._key_lock(d):
        data = _read(d, SETTINGS)
        data["on"] = False
        _write(d, SETTINGS, data)
        _write(d, FLOWS, {"flows": []})
    from orch import dashlogin

    dashlogin.end_door(root, "relay")
    return status(root)


def status(root: Path) -> dict:
    cfg = _connected(root)
    try:
        d = _dir(root, create=False)
        data = _read(d, SETTINGS)
    except (Refused, OSError):
        data = {}
    pin = data.get("pin") if isinstance(data.get("pin"), dict) else None
    return {
        "on": data.get("on") is True and cfg is not None,
        "connected": cfg is not None,
        "relay": net.shown_host(cfg["url"]) if cfg else None,
        "key_pinned": bool(pin),
    }


def forget_pin(root: Path) -> bool:
    """`orch relay connect` (again): the door turns off and every relay session ends (an agent may run
    connect, so a new relay never inherits the owner's "on"); the next exchange pins the key of the relay
    connected now, after a person turned the door on again. Returns True when the door was on."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return False
    was_on = False
    # a pin that could not be cleared stays: sign-in then refuses (KEY_CHANGED) and never lets a new key in
    with contextlib.suppress(Refused, OSError), orch_home._key_lock(d):
        data = _read(d, SETTINGS)
        was_on = data.get("on") is True
        if data.get("pin") is not None or was_on:
            data["pin"], data["on"] = None, False
            _write(d, SETTINGS, data)
            _write(d, FLOWS, {"flows": []})
    from orch import dashlogin

    dashlogin.end_door(root, "relay")
    return was_on


# ---- start and finish -------------------------------------------------------------------------------


_ADDR: dict[str, list[float]] = {}  # start times per client address key (this page server)
_ADDR_LOCK = threading.Lock()


def addr_key(addr: str) -> str:
    """The budget key of a client address: an IPv6 address by its /64 (one network hands out many), an
    IPv4-mapped IPv6 address as IPv4, anything else as given."""
    import ipaddress

    raw = (addr or "").strip()
    try:
        ip = ipaddress.ip_address(raw.split("%", 1)[0])
    except ValueError:
        return raw[:100]
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network((ip, 64), strict=False))
    return str(ip)


def _addr_take(addr: str):
    """Count one start for this client address, or raise TooMany when its budget is used up. Counted before
    the relay is asked, so parallel starts cannot pass the limit. UNKNOWN shares one budget (UNKNOWN_STARTS);
    "" (a caller that is not a browser, such as a test) is not counted.
    Returns what `_addr_give_back` needs."""
    if not addr:
        return None
    key, now = addr_key(addr), time.monotonic()
    budget = UNKNOWN_STARTS if key == UNKNOWN else ADDR_STARTS
    longest = max(w for w, _ in budget)
    with _ADDR_LOCK:
        times = [t for t in _ADDR.get(key, []) if now - t < longest]
        wait = 0.0
        for window, most in budget:
            inside = [t for t in times if now - t < window]
            if len(inside) >= most:
                wait = max(wait, window - (now - inside[-most]))
        if wait <= 0:
            times.append(now)
        _ADDR.pop(key, None)
        _ADDR[key] = times  # the last seen at the end (refused ones too): the oldest addresses go first below
        if len(_ADDR) > ADDR_KEEP:
            for k in list(_ADDR)[: ADDR_KEEP // 5]:
                _ADDR.pop(k, None)
        if wait > 0:
            raise TooMany(int(wait) + 1)
    return key, now


def _addr_give_back(taken) -> None:
    """The relay made no flow (unreachable, refused): the start does not count."""
    if taken is None:
        return
    key, at = taken
    with _ADDR_LOCK:
        times = _ADDR.get(key)
        if times and at in times:
            times.remove(at)


def reset_memory() -> None:
    """Forget the start counts per address and the asked rights (tests)."""
    with _ADDR_LOCK:
        _ADDR.clear()
    _ASKED.clear()


def start(root: Path, origin: str, addr: str) -> tuple[str, str]:
    """Start a sign-in for a browser on `origin` (scheme://host[:port], the address the browser used; the
    relay decides whether it may send people back there) from the client address `addr`. Returns (the relay
    page to send the browser to, the value for the browser's cookie). Raises TooMany when `addr` started too
    many sign-in attempts (ADDR_STARTS); UNKNOWN = not known (one shared budget); "" = not counted."""
    if not door_on(root):
        raise Refused(NOT_ON)
    clean = origin_of(origin)
    if clean is None or clean != origin.rstrip("/").lower():
        raise Refused("This address cannot be used to sign in. Open the dashboard's own address.")
    taken = _addr_take(addr)
    try:
        return _start(root, clean)
    except BaseException:
        _addr_give_back(taken)
        raise


def _start(root: Path, clean: str) -> tuple[str, str]:
    cfg = net.load_service(root, "relay")
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    verifier, binding = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    body = {
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "return_to": clean + BACK_PATH,
    }
    try:
        _, got = net.call_json(
            "POST",
            cfg["url"] + "/v1/signin/flows",
            net.auth_headers(cfg),
            body,
            timeout=10,
            redirects=False,
            retry=False,
        )
    except Refused as e:
        raise _start_refusal(cfg, e, clean) from None
    url = got.get("url") if isinstance(got, dict) else None
    iss = origin_of(url)
    if (
        iss is None
        or not url.startswith(iss + "/signin/")
        or (iss.startswith("http://") and not _loopback(iss))
    ):
        raise Refused(BAD_HANDOVER)
    d = _dir(root, create=True)
    now = _now()
    with orch_home._key_lock(d):
        flows = [f for f in _read(d, FLOWS).get("flows") or [] if isinstance(f, dict) and _fresh(f, now)]
        flows.append(
            {
                "state": _sha(state),
                "verifier": verifier,
                "nonce": nonce,
                "browser": _sha(binding),
                "origin": clean,
                "iss": iss,
                "created": now,
            }
        )
        _write(d, FLOWS, {"flows": flows[-MAX_FLOWS:]})
    return url, binding


def _fresh(f: dict, now: int) -> bool:
    return isinstance(f.get("created"), int) and 0 <= now - f["created"] < FLOW_LIFE


def _start_refusal(cfg: dict, e: Refused, origin: str = "") -> Refused:
    host = net.shown_host(cfg["url"])
    st = getattr(e, "status", None)
    if st is None or st >= 500:
        return Unreachable(
            f"{host} cannot be reached right now."
            " Your workspace is fine; sign-in works again when it is back."
        )
    if st == 429:
        return Refused("Too many sign-in attempts were started. Wait a minute, then try again.")
    if st == 409:
        this = origin or "this address"
        return Refused(
            f"{host} does not send people back to this address. Ask your relay admin to open Workspaces"
            f" on the relay admin page, choose this workspace and add {this} to its Dashboard addresses."
        )
    return Refused(str(e))


def _take(d: Path, state: str) -> dict | None:
    """The pending flow of `state`, removed from the file before anything is checked (one use)."""
    key = _sha(state)
    now = _now()
    with orch_home._key_lock(d):
        flows = [f for f in _read(d, FLOWS).get("flows") or [] if isinstance(f, dict)]
        hit = next((f for f in flows if hmac.compare_digest(str(f.get("state", "")), key)), None)
        left = [f for f in flows if f is not hit and _fresh(f, now)]
        if hit is not None or len(left) != len(flows):
            _write(d, FLOWS, {"flows": left})
    return hit if hit is not None and _fresh(hit, now) else None


def finish(root: Path, code, state, binding, host: str | None = None) -> dict:
    """The browser came back from the relay. Returns the person `{id, name, right, iss, origin}` (`origin`:
    the address the sign-in started on); refuses with one line otherwise. `host`: the Host the browser came
    back to (it must be the one it started on)."""
    if not isinstance(state, str) or not _STATE_RE.fullmatch(state):
        raise Refused(ENDED)
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        raise Refused(ENDED) from None
    flow = _take(d, state)
    if flow is None:
        raise Refused(ENDED)
    if not isinstance(binding, str) or not hmac.compare_digest(
        str(flow.get("browser", "")).encode(), _sha(binding).encode()
    ):
        raise Refused(BAD_BROWSER)
    if host is not None and urllib.parse.urlsplit(str(flow.get("origin"))).netloc != host.strip().lower():
        raise Refused(BAD_BROWSER)
    if not isinstance(code, str) or not _CODE_RE.fullmatch(code):
        raise Refused(ENDED)
    if not _on_in(d):
        raise Refused(NOT_ON)
    cfg = net.load_service(root, "relay")
    try:
        _, got = net.call_json(
            "POST",
            cfg["url"] + "/v1/signin/exchange",
            net.auth_headers(cfg),
            {"code": code, "code_verifier": flow["verifier"]},
            timeout=10,
            redirects=False,
            retry=False,
        )
    except Refused as e:
        if getattr(e, "status", None) in (None, 502, 503, 504):
            raise _start_refusal(cfg, e) from None
        raise Refused(ENDED) from None
    if not isinstance(got, dict):
        raise Refused(BAD_HANDOVER)
    ticket, seal, key = got.get("ticket"), got.get("sig"), got.get("key")
    if not isinstance(ticket, str) or len(ticket) > 4000:
        raise Refused(BAD_HANDOVER)
    try:
        key_raw, seal_raw = _unb64url(key), _unb64url(seal)
    except ValueError:
        raise Refused(BAD_HANDOVER) from None
    pin = _read(d, SETTINGS).get("pin")
    pinned = pin.get("key") if isinstance(pin, dict) else None
    if pinned is not None and not hmac.compare_digest(str(pinned).encode(), _b64url(key_raw).encode()):
        _diag("relay_signin.key_changed")
        raise Refused(KEY_CHANGED)
    if not _verify(key_raw, ticket.encode("utf-8"), seal_raw):
        raise Refused(BAD_HANDOVER)
    try:
        t = json.loads(ticket)
    except ValueError:
        raise Refused(BAD_HANDOVER) from None
    person = _check_ticket(t, flow, cfg["workspace"])
    _name_guard(root, person["name"], person["right"])
    if pinned is None:
        with orch_home._key_lock(d):
            data = _read(d, SETTINGS)
            cur = data.get("pin")
            if isinstance(cur, dict) and cur.get("key") != _b64url(key_raw):
                raise Refused(KEY_CHANGED)  # another sign-in pinned another key meanwhile
            data["pin"] = {"key": _b64url(key_raw), "iss": flow["iss"], "at": _now()}
            _write(d, SETTINGS, data)
    _diag("relay_signin.signed_in", person=person["id"])
    handover = got.get("handover")  # additive (ORCH-4249): an older relay sends none; a bad one is dropped
    extra = {"handover": handover} if isinstance(handover, str) and _HANDOVER_RE.fullmatch(handover) else {}
    return {**person, "origin": flow["origin"], **extra}


def _verify(key: bytes, data: bytes, seal: bytes) -> bool:
    """The Ed25519 check of the hand-over (orch.msgsig's, which also refuses weak keys)."""
    try:
        from orch import msgsig
    except ImportError:  # no cryptography here: nobody signs in through the relay (fail closed)
        return False
    return msgsig.verify_raw(key, data, seal)


def _check_ticket(t, flow: dict, workspace: str) -> dict:
    """The fields of the hand-over (contract: v, iss, aud, sub, name, right, nonce, iat, exp, gen)."""
    if not isinstance(t, dict) or t.get("v") != 1:
        raise Refused(BAD_HANDOVER)
    if t.get("iss") != flow.get("iss") or t.get("aud") != workspace:
        raise Refused(BAD_HANDOVER)
    nonce = t.get("nonce")
    if not isinstance(nonce, str) or not hmac.compare_digest(nonce.encode(), str(flow.get("nonce")).encode()):
        raise Refused(BAD_HANDOVER)
    iat, exp, now = t.get("iat"), t.get("exp"), _now()
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (iat, exp)):
        raise Refused(BAD_HANDOVER)
    if iat > now + SKEW or exp < now - SKEW or exp < iat or exp - iat > 600:
        raise Refused(BAD_HANDOVER)
    sub = t.get("sub")
    if not isinstance(sub, str) or not _PERSON_RE.fullmatch(sub):
        raise Refused(BAD_HANDOVER)
    gen = t.get("gen")
    if not _is_gen(gen):
        raise Refused(BAD_HANDOVER)
    if t.get("right") not in RIGHTS:
        raise Refused(NO_RIGHT)
    return {
        "id": sub,
        "name": _clean_name(t.get("name")),
        "right": t["right"],
        "iss": flow["iss"],
        "gen": gen,
    }


def _is_gen(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _clean_name(value) -> str:
    """The relay name as it is: one this workspace would have to change to show is refused, never cleaned."""
    from orch import whoami

    if not isinstance(value, str):
        raise Refused(BAD_HANDOVER)
    try:
        clean = whoami.clean_name(value)
    except whoami.BadName:
        raise Refused(BAD_NAME) from None
    if clean != value:
        raise Refused(BAD_NAME)
    return clean


def name_taken(root: Path, name: str) -> bool:
    """`name` is a password person's name here, one of the owner's names at this computer or a name of the
    dashboard's people lists, compared on orch.personid.name_key: a look-alike (other script, fullwidth,
    accents, case) counts as taken (security review ORCH-3473: names may hold any letters now)."""
    from orch import personid, signin

    key = personid.name_key(name)
    names = {str(p.get("name") or "") for p in signin.people(root)}
    names |= signin._owner_names(root) | signin._profile_names(root)
    return bool(key) and key in {personid.name_key(n) for n in names}


def _name_guard(root: Path, name: str, right: str) -> None:
    """No identity switch: a relay name that is someone here already signs in only with the right owner."""
    if right != "owner" and name_taken(root, name):
        raise Refused(
            f"This workspace already has someone called {name}. Ask your relay admin to rename one."
        )


def _diag(event: str, **kw) -> None:
    with contextlib.suppress(Exception):
        from orch import diag

        diag.log(event, "info", **kw)


# ---- the check on use -------------------------------------------------------------------------------

_CHECKING: set[str] = set()
_CHECKING_LOCK = threading.Lock()


def recheck(root: Path, s: dict) -> str:
    """Ask the relay about the person of the relay session `s` (last good check CHECK_EVERY or more ago).
    Returns "ok" (checked now: name and right updated), "end" (removed, no right, a Reset at the relay (a
    higher `gen`), renamed onto someone here, another relay: the session is ended) or "offline" (no answer:
    the session keeps its last check). One request per session at a time; the others use the last check."""
    sid = str(s.get("sid") or "")
    with _CHECKING_LOCK:
        if sid in _CHECKING:
            return "offline"
        _CHECKING.add(sid)
    try:
        return _recheck(root, s)
    finally:
        with _CHECKING_LOCK:
            _CHECKING.discard(sid)


def _recheck(root: Path, s: dict) -> str:
    from orch import dashlogin

    cfg = _connected(root)
    pid = s.get("person")
    if cfg is None or not door_on(root) or not isinstance(pid, str) or not _PERSON_RE.fullmatch(pid):
        dashlogin.end_session(root, s.get("sid"))
        return "end"
    try:
        d = _dir(root, create=False)
        pin = _read(d, SETTINGS).get("pin")
    except (Refused, OSError):
        pin = None
    if isinstance(pin, dict) and s.get("iss") and pin.get("iss") != s.get("iss"):
        dashlogin.end_session(root, s.get("sid"))  # made with another relay
        return "end"
    try:
        _, got = net.call_json(
            "POST",
            cfg["url"] + "/v1/signin/check",
            net.auth_headers(cfg),
            {"people": [pid]},
            timeout=CHECK_TIMEOUT,
            redirects=False,
            retry=False,
        )
    except (Refused, OSError, TimeoutError) as e:
        if getattr(e, "status", None) in (401, 403):
            dashlogin.end_session(root, s.get("sid"))  # this workspace's relay token no longer works
            return "end"
        return "offline"
    people = got.get("people") if isinstance(got, dict) else None
    if not isinstance(people, dict) or pid not in people:
        return "offline"  # an answer orch cannot read: like no answer
    p = people[pid]
    if not isinstance(p, dict) or p.get("right") not in RIGHTS:
        dashlogin.end_session(root, s.get("sid"))
        _diag("relay_signin.ended", person=pid)
        return "end"
    if not _is_gen(p.get("gen")):
        return "offline"  # an answer orch cannot read: like no answer
    # after a Reset at the relay the person is signed out
    if not _is_gen(s.get("gen")) or p["gen"] > s["gen"]:
        dashlogin.end_session(root, s.get("sid"))
        _diag("relay_signin.ended", person=pid)
        return "end"
    try:
        name = _clean_name(p.get("name"))
        _name_guard(root, name, p["right"])
    except Refused:
        dashlogin.end_session(root, s.get("sid"))
        return "end"
    dashlogin.relay_checked(root, s.get("sid"), name, p["right"], _now())
    return "ok"


# ---- a person's right at the moment work takes effect (ORCH-6982) ------------------------------------

# (root, relay address, workspace id there, person) -> (when, right)
_ASKED: dict[tuple[str, str, str, str], tuple[float, str | None]] = {}


def current_right(root: Path, pid: str) -> str | None:
    """What the relay person `pid` (`rp_...`) may do in this workspace now: "owner", "member" or None
    (removed, no right, or it cannot be told). Asks the relay, at most once a minute. A relay that cannot be
    reached: its last answer counts for OFFLINE_MAX, as for a sign-in session; never asked before: None."""
    if not isinstance(pid, str) or not _PERSON_RE.fullmatch(pid):
        return None
    cfg = _connected(root)
    if cfg is None:
        return None
    key = (str(Path(root)), cfg["url"], cfg["workspace"], pid)
    hit = _ASKED.get(key)
    if hit and 0 <= time.monotonic() - hit[0] < RIGHT_FRESH:
        return hit[1]
    right = _ask_right(root, cfg, pid)
    _ASKED[key] = (time.monotonic(), right)
    return right


def _ask_right(root: Path, cfg: dict, pid: str) -> str | None:
    try:
        _, got = net.call_json(
            "POST",
            cfg["url"] + "/v1/signin/check",
            net.auth_headers(cfg),
            {"people": [pid]},
            timeout=CHECK_TIMEOUT,
            redirects=False,
            retry=False,
        )
    except (Refused, OSError, TimeoutError) as e:
        if getattr(e, "status", None) in (401, 403):
            _forget_rights(root)  # so that a later outage brings no old answer back, for anybody
            return None  # this workspace's relay token no longer works
        return _last_right(root, cfg, pid)
    people = got.get("people") if isinstance(got, dict) else None
    if not isinstance(people, dict) or pid not in people:
        return _last_right(root, cfg, pid)  # an answer orch cannot read: like no answer
    p = people[pid]
    right = p.get("right") if isinstance(p, dict) else None
    right = right if right in RIGHTS else None
    _keep_right(root, cfg, pid, right)
    return right


def _last_right(root: Path, cfg: dict, pid: str) -> str | None:
    try:
        rec = _read(_dir(root, create=False), RIGHTS_FILE).get(pid)
    except (Refused, OSError):
        return None
    if not isinstance(rec, dict) or not isinstance(rec.get("at"), int):
        return None  # never asked
    if (rec.get("url"), rec.get("workspace")) != (cfg["url"], cfg["workspace"]):
        return None  # said by another relay, or about another workspace there
    return rec.get("right") if _now() - rec["at"] < OFFLINE_MAX and rec.get("right") in RIGHTS else None


def _keep_right(root: Path, cfg: dict, pid: str, right: str | None) -> None:
    with contextlib.suppress(Refused, OSError):  # not kept: offline later reads as no right
        d = _dir(root, create=True)
        with orch_home._key_lock(d):
            kept = _read(d, RIGHTS_FILE)
            kept[pid] = {"right": right, "at": _now(), "url": cfg["url"], "workspace": cfg["workspace"]}
            _write(d, RIGHTS_FILE, kept)


def _forget_rights(root: Path) -> None:
    """Every kept and asked right of this workspace goes. A file that cannot be removed stays as it was."""
    here = str(Path(root))
    for key in [k for k in list(_ASKED) if k[0] == here]:
        _ASKED.pop(key, None)
    with contextlib.suppress(Refused, OSError):
        d = _dir(root, create=False)
        with orch_home._key_lock(d):
            (d / RIGHTS_FILE).unlink(missing_ok=True)


# ---- the person's other workspaces (ORCH-4249) -------------------------------------------------------

_PLACES: dict[str, tuple[float, list]] = {}  # sid -> (when asked, rows): the last good list of a session
_PLACES_LOCK = threading.Lock()
_PLACES_ASKING: set[str] = set()
_PLACES_FAILED: dict[str, float] = {}  # sid -> when the relay last failed (not asked again for PLACES_RETRY)
_PLACES_CHANGE: dict[str, int] = {}  # session -> how many Hide and Show it sent (a late list is dropped)
PLACES_RETRY = 60
HIDE_SIGNIN = "Your sign-in at the relay has ended. Sign in again, then try once more."
HIDE_FAILED = "The relay did not take the change. Try again."


def _text(v, n: int):
    """A string without control or format characters, at most n long; None for anything else."""
    import unicodedata

    if not isinstance(v, str):
        return None
    clean = "".join(c for c in v if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp")).strip()
    return clean[:n] or None


def _https_origin(v) -> str | None:
    o = origin_of(v) if isinstance(v, str) and len(v) <= 300 else None
    return o if o and o.startswith("https://") else None


def _row(it) -> dict | None:
    """One workspace of the relay's list in checked form, or None when it does not fit."""
    if not isinstance(it, dict):
        return None
    wid = it.get("id")
    name = _text(it.get("name"), 60)
    if not isinstance(wid, str) or not _WSID_RE.fullmatch(wid) or name is None:
        return None

    def look(v):
        return v if isinstance(v, str) and _COLOR_RE.fullmatch(v) else None

    seen = it.get("last_seen")
    if isinstance(seen, bool) or not isinstance(seen, int | str):
        seen = None
    elif isinstance(seen, str):
        seen = _text(seen, 40)
    return {
        "id": wid,
        "name": name,
        "icon": look(it.get("icon")),
        "color": look(it.get("color")),
        "current": it.get("current") is True,
        "dashboard_url": _https_origin(it.get("dashboard_url")),
        "online": it.get("online") is True,
        "last_seen": seen,
        "web_app": it.get("web_app") is True,
        # ORCH-4525: None = an older relay that keeps no hidden workspaces (the switcher then offers no Hide)
        "hidden": it["hidden"] if isinstance(it.get("hidden"), bool) else None,
    }


def _rows(got) -> list | None:
    items = got.get("items") if isinstance(got, dict) else None
    if not isinstance(items, list):
        return None
    rows = [r for r in (_row(i) for i in items[:PLACES_MAX]) if r is not None]
    return rows[:PLACES_MAX]


def places(root: Path, s: dict) -> list | None:
    """Every workspace the person of the relay session `s` may open, as the relay lists them (name, look,
    dashboard address, online). Asked with the sign-in's hand-over and kept PLACES_FRESH seconds per session;
    while the relay cannot be reached the last good list is kept, at most OFFLINE_MAX. None: the session has
    no hand-over (an older relay), the relay door is off, or there is no list. A 403 (`handover_ended`) drops
    the list and answers [] (the check on use decides about the session itself)."""
    from orch import dashlogin

    sid = str(s.get("sid") or "") if isinstance(s, dict) else ""
    if not sid or not door_on(root):
        return None
    handover = dashlogin.relay_handover(root, sid)
    if handover is None or not _HANDOVER_RE.fullmatch(handover):
        return None
    now = time.monotonic()
    with _PLACES_LOCK:
        hit = _PLACES.get(sid)
        if hit and now - hit[0] < PLACES_FRESH:
            return hit[1]
        if sid in _PLACES_ASKING or now - _PLACES_FAILED.get(sid, -PLACES_RETRY) < PLACES_RETRY:
            return hit[1] if hit and now - hit[0] < OFFLINE_MAX else None
        _PLACES_ASKING.add(sid)
    try:
        return _ask_places(root, sid, handover, hit)
    finally:
        with _PLACES_LOCK:
            _PLACES_ASKING.discard(sid)


def _ask_places(root: Path, sid: str, handover: str, hit) -> list | None:
    cfg = _connected(root)
    if cfg is None:
        return None
    with _PLACES_LOCK:
        change = _PLACES_CHANGE.get(sid, 0)
    stale = hit[1] if hit and time.monotonic() - hit[0] < OFFLINE_MAX else None
    try:
        _, got = net.call_json(
            "POST",
            cfg["url"] + "/v1/signin/places",
            net.auth_headers(cfg),
            {"handover": handover},
            timeout=PLACES_TIMEOUT,
            redirects=False,
            retry=False,
        )
    except (Refused, OSError, TimeoutError) as e:
        if (
            getattr(e, "status", None) == 403
        ):  # handover_ended: the old list goes; the ending is kept as a list
            with _PLACES_LOCK:  # of none, so the relay is not asked again at every page view
                _PLACES.pop(sid, None)
                _PLACES[sid] = (time.monotonic(), [])
            return []
        _failed(sid)
        return stale
    rows = _rows(got)
    if rows is None:
        _failed(sid)
        return stale
    with _PLACES_LOCK:
        if _PLACES_CHANGE.get(sid, 0) != change:  # a Hide or Show ran meanwhile: this answer may be from
            return _PLACES[sid][1] if sid in _PLACES else rows  # before it, so it is never kept
        _PLACES_FAILED.pop(sid, None)
        _PLACES.pop(sid, None)
        _PLACES[sid] = (time.monotonic(), rows)
        while len(_PLACES) > 200:
            _PLACES.pop(next(iter(_PLACES)), None)
    return rows


def hide_place(root: Path, s: dict, workspace: str, hidden: bool) -> dict:
    """Hide a workspace from (or show it in) the lists of the person of the relay session `s` (ORCH-4525).
    The relay keeps it, for every dashboard, its web app and the phone. Refused in plain words if not."""
    from orch import dashlogin

    sid = str(s.get("sid") or "") if isinstance(s, dict) else ""
    handover = dashlogin.relay_handover(root, sid) if sid and door_on(root) else None
    cfg = _connected(root)
    if cfg is None or handover is None or not _HANDOVER_RE.fullmatch(handover):
        raise Refused(HIDE_SIGNIN)
    try:
        net.call_json(
            "POST",
            cfg["url"] + "/v1/signin/places/hidden",
            net.auth_headers(cfg),
            {"handover": handover, "workspace": workspace, "hidden": hidden},
            timeout=PLACES_TIMEOUT,
            redirects=False,
            retry=False,
        )
    except (Refused, OSError, TimeoutError) as e:
        raise Refused(HIDE_SIGNIN if getattr(e, "status", None) == 403 else HIDE_FAILED) from None
    with _PLACES_LOCK:  # the kept list follows at once; a list asked before this never overwrites it
        _PLACES_CHANGE[sid] = _PLACES_CHANGE.pop(sid, 0) + 1
        while len(_PLACES_CHANGE) > 200:
            _PLACES_CHANGE.pop(next(iter(_PLACES_CHANGE)), None)
        hit = _PLACES.get(sid)
        if hit:
            _PLACES[sid] = (hit[0], [{**r, "hidden": hidden} if r["id"] == workspace else r for r in hit[1]])
    return {"id": workspace, "hidden": hidden}


def _failed(sid: str) -> None:
    with _PLACES_LOCK:
        _PLACES_FAILED[sid] = time.monotonic()
        while len(_PLACES_FAILED) > 200:
            _PLACES_FAILED.pop(next(iter(_PLACES_FAILED)), None)


def forget_places() -> None:
    """Forget the kept lists (tests)."""
    with _PLACES_LOCK:
        _PLACES_FAILED.clear()
        _PLACES_CHANGE.clear()
        _PLACES.clear()
        _PLACES_ASKING.clear()
