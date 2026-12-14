"""Two-step sign-in on a network address (ORCH-3035, Login 2 of the login plan ORCH-3027, part 2.3).

A person signs in to the dashboard from another device with their name, a password and the 6-digit code of an
authenticator app (TOTP, RFC 6238: SHA-1, 6 digits, 30 s, one step either side). A lost authenticator is
replaced with one of ten one-time recovery codes, or by a person who manages people (a reset link). After the
second step the browser gets a session record of orch.dashlogin (door "password"): 30 days from its last use,
at most 180, like every other sign-in.

People: the first person comes from a setup link (`orch login --setup`, one use, 10 minutes), which
exists only while nobody is set up yet. Everyone after that is invited from Settings > Sign-in by a person
who manages people (one use, 24 hours). Every person has a fixed id; the name is a label.

Storage, in the key folder of the guarded orch home (0600, written under keys.lock, atomic replace):
- `signin-people.json`: per person `{id, name, admin, owner, pw, totp, totp_last, recovery, fails, created}`;
  the open links (only the sha256 of a link); a short sign-in log (no secret in it).
  - `pw`: scrypt (n=2^15, r=8, p=1, 16-byte random salt), the parameters kept per hash so they can be raised.
  - `totp`: the authenticator secret, AES-GCM encrypted with `signin.key` (32 random bytes, its own file), so
    the people file alone (a copy, a backup) does not give the codes away.
  - `recovery`: HMAC-SHA256 of each unused code under the same key, never the code.
  - `totp_last`: the last code step used: a code is accepted once (no replay).
- Nothing here is ever logged: no password, code, link or secret goes to diag, stderr or the sign-in log.

Limits: 5 wrong tries per person (or per unknown name) in 15 minutes, then a wait (a right password is refused
too until then). Each password try is counted under keys.lock before the slow check and taken back when it was
right, and a wrong code is counted under the same lock as its check, so parallel guesses cannot all pass the
check before the first wrong try is stored (ORCH-3716). There is no limit per address: behind a reverse proxy
every client has the proxy's address, so one would let anyone lock everyone out. Every compare is
constant-time; an unknown name costs the same scrypt as a known one.

The password door opens only over https or on this computer's own address (the page server checks the
request). Nothing here looks at where a request comes from.
"""

from __future__ import annotations

import base64
import contextlib
import getpass
import hashlib
import hmac
import json
import re
import secrets
import struct
import threading
import time
from pathlib import Path
from urllib.parse import quote

from orch import home as orch_home
from orch.errors import Refused

FILE = "signin-people.json"
KEY_FILE = "signin.key"
SCHEMA = "orch.signin/1"
SETUP_LIFE = 600  # the first person's setup link and a reset link: 10 minutes, one use
INVITE_LIFE = 86400  # an invite link: 24 hours, one use
HALF_LIFE = 300  # between the password and the code: 5 minutes
FRESH = 600  # a sign-in younger than this may change sign-in settings without another code (step-up)
PW_MIN, PW_MAX = 12, 200
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
STEP, DIGITS, WINDOW = 30, 6, 1
RECOVERY_N = 10
FAIL_MAX, FAIL_WINDOW = 5, 15 * 60
MAX_PEOPLE = 50
MAX_LINKS = 50
LOG_KEEP = 200
_LINK_RE = re.compile(r"[A-Za-z0-9_-]{32,64}")
_PID_RE = re.compile(r"p_[a-f0-9]{12}")
_CODE_RE = re.compile(r"\d{6}")
_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
# a short list of the most used long passwords (the length rule already stops the short ones)
COMMON = frozenset(
    """
123456789012 1234567890123 12345678901234 123456789123 password1234 password12345 passwordpassword
qwertyuiopas qwertyuiop12 qwertyuiop123 qwerty123456 1q2w3e4r5t6y 1qaz2wsx3edc abcdefghijkl abc123456789
iloveyou1234 letmein12345 welcome12345 welcome123456 administrator admin1234567 changeme1234 trustno1trustno1
111111111111 000000000000 123123123123 aaaaaaaaaaaa passw0rd1234 p@ssw0rd1234 football1234 baseball1234
sunshine1234 princess1234 starwars1234 dragon123456 monkey123456 master123456 superman1234 batman123456
correcthorsebatterystaple
""".split()
) | {"correct horse battery staple"}

BAD_SIGNIN = "That name and password do not match. Check both and try again."
BAD_CODE = "That code is not right. Use the newest code in your app."
BAD_RECOVERY = "That recovery code does not work. Each code works once; try another one."
BAD_LINK = "This setup link does not work any more. Ask for a new one."
EXPIRED_STEP = "That took too long. Start again with your name and password."
NEEDS_HTTPS = "Sign-in with a password only works over https. Open the https address of this dashboard."


class TooMany(Refused):
    """Too many wrong tries: `wait` seconds until the next try."""

    def __init__(self, wait: int):
        self.wait = max(1, int(wait))
        mins = max(1, (self.wait + 59) // 60)
        super().__init__(
            f"Too many wrong tries. Wait {mins} minute{'s' if mins != 1 else ''}, then try again."
        )


# ---- small parts --------------------------------------------------------------------------------------


def _now() -> int:
    return int(time.time())


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s) -> bytes:
    return base64.b64decode(s.encode("ascii"), validate=True) if isinstance(s, str) else b""


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode("utf-8")).hexdigest()


def _dir(root: Path, create: bool) -> Path:
    return orch_home.key_dir(root, create=create)


def _empty() -> dict:
    return {"schema": SCHEMA, "people": [], "links": [], "log": []}


def _load(d: Path) -> dict:
    """The people file, or an empty one when missing. A file that cannot be read is treated as empty for
    reads (nobody signs in: fail closed); writers refuse instead (see _load_for_write)."""
    try:
        data = json.loads(orch_home._read_guarded(d / FILE).decode("utf-8"))
    except FileNotFoundError:
        return _empty()
    except (Refused, OSError, ValueError):
        return _empty()
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return _empty()
    for k in ("people", "links", "log"):
        if not isinstance(data.get(k), list):
            data[k] = []
        data[k] = [x for x in data[k] if isinstance(x, dict)]
    return data


def _load_for_write(d: Path) -> dict:
    """Like _load, but a file that is there and cannot be read refuses (a write would drop every person)."""
    p = d / FILE
    if not p.exists():
        return _empty()
    try:
        data = json.loads(orch_home._read_guarded(p).decode("utf-8"))
    except (Refused, OSError, ValueError):
        raise Refused("The sign-in file cannot be read. Run orch doctor.") from None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise Refused("The sign-in file has a format this orch does not know. Run orch update.")
    return _load(d)


def _save(d: Path, data: dict) -> None:
    data["log"] = data.get("log", [])[-LOG_KEEP:]
    orch_home._write_private(d / FILE, json.dumps(data, indent=1, sort_keys=True) + "\n")


def _key(d: Path, create: bool) -> bytes | None:
    """The 32-byte key that encrypts the authenticator secrets and keys the recovery code hashes."""
    p = d / KEY_FILE
    try:
        raw = _unb64(orch_home._read_guarded(p).decode("ascii").strip())
        if len(raw) == 32:
            return raw
    except FileNotFoundError:
        pass
    except (Refused, OSError, ValueError):
        return None
    if not create:
        return None
    if p.exists():  # there but broken: never replace it (every authenticator would stop working)
        return None
    key = secrets.token_bytes(32)
    orch_home._write_private(p, _b64(key) + "\n")
    return key


def _seal(key: bytes, pid: str, secret: bytes) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    return {
        "nonce": _b64(nonce),
        "ct": _b64(AESGCM(key).encrypt(nonce, secret, b"orch-totp:" + pid.encode())),
    }


def _open(key: bytes, pid: str, box) -> bytes | None:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not isinstance(box, dict):
        return None
    try:
        return AESGCM(key).decrypt(
            _unb64(box.get("nonce")), _unb64(box.get("ct")), b"orch-totp:" + pid.encode()
        )
    except (InvalidTag, ValueError, TypeError):
        return None


# ---- password -----------------------------------------------------------------------------------------


def hash_password(password: str) -> dict:
    salt = secrets.token_bytes(16)
    n, r, p = SCRYPT_N, SCRYPT_R, SCRYPT_P
    h = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=128 * r * n * 2, dklen=32)
    return {"alg": "scrypt", "n": n, "r": r, "p": p, "salt": _b64(salt), "hash": _b64(h)}


_DUMMY: dict | None = None


def check_password(stored, password: str) -> bool:
    """Constant-time check of `password` against a stored scrypt hash. A missing or broken hash still costs
    one scrypt (an unknown name takes as long as a known one)."""
    global _DUMMY
    ok_shape = (
        isinstance(stored, dict)
        and stored.get("alg") == "scrypt"
        and all(isinstance(stored.get(k), int) for k in ("n", "r", "p"))
        and 2**14 <= stored["n"] <= 2**20
        and 1 <= stored["r"] <= 32
        and 1 <= stored["p"] <= 16
    )
    if not ok_shape:
        if _DUMMY is None:
            _DUMMY = hash_password(secrets.token_urlsafe(16))
        stored, real = _DUMMY, False
    else:
        real = True
    try:
        n, r, p = stored["n"], stored["r"], stored["p"]
        got = hashlib.scrypt(
            str(password).encode("utf-8")[:1024],
            salt=_unb64(stored["salt"]),
            n=n,
            r=r,
            p=p,
            maxmem=128 * r * n * 2,
            dklen=32,
        )
        want = _unb64(stored["hash"])
    except (ValueError, TypeError, KeyError):
        return False
    return hmac.compare_digest(got, want) and real


def password_problem(password, name: str = "") -> str | None:
    """Why a new password cannot be used (one sentence), or None."""
    if not isinstance(password, str) or len(password) < PW_MIN:
        return f"Use at least {PW_MIN} characters."
    if len(password) > PW_MAX:
        return f"Use at most {PW_MAX} characters."
    low = password.lower()
    if low in COMMON or len(set(low)) < 4:
        return "That password is too easy to guess. Try a few words that belong together only for you."
    if name and len(name) >= 3 and name.lower() in low and len(low) - len(name) <= 8:
        return "That password is too close to your name. Try a few other words."
    return None


# ---- authenticator (TOTP, RFC 6238) and recovery codes -------------------------------------------------


def new_secret() -> bytes:
    return secrets.token_bytes(20)


def secret_text(secret: bytes) -> str:
    """The key in base32 as an authenticator app takes it (no padding)."""
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def code_at(secret: bytes, step: int) -> str:
    mac = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    val = (struct.unpack(">I", mac[off : off + 4])[0] & 0x7FFFFFFF) % (10**DIGITS)
    return f"{val:0{DIGITS}d}"


def _match_step(secret: bytes, code, last: int, now: float | None = None) -> int | None:
    """The step of `code` within one step either side of now, newer than `last` (a code works once)."""
    if not isinstance(code, str):
        return None
    code = re.sub(r"\s", "", code)
    if not _CODE_RE.fullmatch(code):
        return None
    t = int((time.time() if now is None else now) // STEP)
    hit = None
    for step in range(t - WINDOW, t + WINDOW + 1):  # every step is checked (no early exit on a match)
        if hmac.compare_digest(code_at(secret, step).encode(), code.encode()) and step > last:
            hit = step if hit is None else hit
    return hit


def otpauth_uri(secret: bytes, name: str, workspace: str) -> str:
    issuer = "orch"
    label = quote(f"{issuer}:{name} ({workspace})" if workspace else f"{issuer}:{name}", safe="")
    return f"otpauth://totp/{label}?secret={secret_text(secret)}&issuer={issuer}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def _recovery_codes() -> list[str]:
    out = []
    for _ in range(RECOVERY_N):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out


def _norm_recovery(code) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper()) if isinstance(code, str) else ""


def _recovery_hash(key: bytes, pid: str, code: str) -> str:
    return hmac.new(key, f"orch-recovery:{pid}:{_norm_recovery(code)}".encode(), hashlib.sha256).hexdigest()


# ---- people -------------------------------------------------------------------------------------------


def _clean_name(value) -> str:
    from orch import whoami

    try:
        return whoami.clean_name(value)
    except whoami.BadName as e:
        raise Refused(str(e)) from None


def _person(data: dict, pid) -> dict | None:
    return next((p for p in data["people"] if p.get("id") == pid), None) if isinstance(pid, str) else None


def _by_name(data: dict, name: str) -> dict | None:
    key = name.strip().lower() if isinstance(name, str) else ""
    return next((p for p in data["people"] if str(p.get("name", "")).lower() == key), None) if key else None


def gen_of(p: dict) -> int:
    """The person's sign-in generation: raised by a reset or a new authenticator (a session from before
    ends)."""
    return int(p.get("gen") or 0) if isinstance(p.get("gen"), int) else 0


def _public(p: dict, data: dict | None = None) -> dict:
    return {
        "id": p.get("id"),
        "gen": gen_of(p),
        "name": p.get("name"),
        "admin": bool(p.get("admin")),
        "owner": bool(p.get("owner")),
        "created": p.get("created"),
        "recovery_left": len(p.get("recovery") or []),
        "ready": isinstance(p.get("totp"), dict),
    }


def _log(data: dict, what: str, pid: str | None, device: str = "", by: str | None = None) -> None:
    entry = {"at": _now(), "what": what, "person": pid}
    if device:
        entry["device"] = str(device)[:60]
    if by:
        entry["by"] = by
    data["log"].append(entry)
    with contextlib.suppress(Exception):
        from orch import diag

        diag.log("signin." + what, "info", person=pid or "", by=by or "")


def people(root: Path) -> list[dict]:
    """Everyone who can sign in with a password here (no secret in it), first set up first."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return []
    data = _load(d)
    return [_public(p) for p in sorted(data["people"], key=lambda p: p.get("created") or 0)]


def person(root: Path, pid) -> dict | None:
    """One person (public fields) while they can still sign in, else None."""
    if not isinstance(pid, str) or not _PID_RE.fullmatch(pid):
        return None
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return None
    p = _person(_load(d), pid)
    return _public(p) if p and isinstance(p.get("totp"), dict) else None


def has_people(root: Path) -> bool:
    return any(p.get("ready") for p in people(root))


def log(root: Path, limit: int = 50) -> list[dict]:
    """The newest sign-in events (sign-in, wrong tries, recovery, resets): no secret in them."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return []
    return list(reversed(_load(d)["log"][-limit:]))


# ---- links: the first person's setup, invites, resets ---------------------------------------------------


def _new_link(data: dict, kind: str, life: int, **extra) -> str:
    now = _now()
    data["links"] = [x for x in data["links"] if (x.get("expires") or 0) > now][-(MAX_LINKS - 1) :]
    token = secrets.token_urlsafe(32)
    data["links"].append(
        {"sha256": _sha(token), "kind": kind, "expires": now + life, "created": now, **extra}
    )
    return token


def _link(data: dict, token) -> dict | None:
    if not isinstance(token, str) or not _LINK_RE.fullmatch(token):
        return None
    digest, now, hit = _sha(token), _now(), None
    for x in data["links"]:
        if (
            hmac.compare_digest(str(x.get("sha256", "")).encode(), digest.encode())
            and (x.get("expires") or 0) > now
        ):
            hit = x
    if hit and hit.get("kind") == "setup" and any(isinstance(p.get("totp"), dict) for p in data["people"]):
        return None  # the first person's link dies once anyone is set up
    if hit and hit.get("kind") in ("invite", "reset"):
        by = _person(data, hit.get("by"))
        # a self-reset removed its maker's own authenticator: that link stays good (ORCH-3246, L1)
        own = hit.get("kind") == "reset" and hit.get("by") == hit.get("person")
        if by is None or not by.get("admin") or not (own or isinstance(by.get("totp"), dict)):
            return None  # the person who made it was removed, reset or no longer manages people
    return hit


def setup_link(root: Path) -> str:
    """A setup link for the first person (one use, SETUP_LIFE). Only while nobody is set up, and only a
    person: refused under an agent tool. Returns the link token (shown once, never stored)."""
    from orch import pagelaunch, tickets

    if tickets._helper_tool() is not None and not pagelaunch.is_test_workspace(root):  # any orch run too
        raise Refused("Only a person can set up sign-in. Run orch login --setup in your own terminal.")
    d = _dir(root, create=True)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        if any(isinstance(p.get("totp"), dict) for p in data["people"]):
            raise Refused(
                "Someone is set up already. New people come by invite: Settings > Sign-in > Invite someone."
            )
        _key(d, create=True)
        data["links"] = [x for x in data["links"] if x.get("kind") != "setup"]  # a new link ends the old one
        token = _new_link(data, "setup", SETUP_LIFE)
        _save(d, data)
    return token


def link_info(root: Path, token) -> dict | None:
    """What a setup, invite or reset link is for: `{kind, name, expires}`, or None when it does not work."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        return None
    x = _link(_load(d), token)
    if not x:
        return None
    return {"kind": x.get("kind"), "name": x.get("name") or "", "expires": x.get("expires")}


def setup_begin(root: Path, token, name, password, workspace: str = "") -> dict:
    """Step 1 of a setup link: name and password checked, a new authenticator secret made (kept, encrypted, in
    the link until step 2). Returns `{otpauth, key, name}`; the key is shown to the person once, here."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        x = _link(data, token)
        if not x:
            raise Refused(BAD_LINK)
        if x.get("kind") == "reset":
            target = _person(data, x.get("person"))
            if not target:
                raise Refused(BAD_LINK)
            name = target["name"]
        elif x.get("kind") == "invite":
            # the name is the one the inviter chose: the form shows it, the person cannot change it (security
            # review of #4157, M1: otherwise an invited person could sign in as the owner's name)
            name = _clean_name(x.get("name"))
            if _by_name(data, name) is not None:
                raise Refused("Someone here already signs in with that name. Ask for a new invite.")
        else:
            name = _clean_name(name)
            other = _by_name(data, name)
            if other is not None:
                raise Refused("Someone here already signs in with that name. Pick another one.")
        why = password_problem(password, name)
        if why:
            raise Refused(why)
        key = _key(d, create=True)
        if key is None:
            raise Refused("The sign-in key cannot be read. Run orch doctor.")
        pid = x.get("person") or x.setdefault("pid", "p_" + secrets.token_hex(6))
        secret = new_secret()
        x["pending"] = {"name": name, "pw": hash_password(password), "totp": _seal(key, pid, secret)}
        _save(d, data)
    return {"otpauth": otpauth_uri(secret, name, workspace), "key": secret_text(secret), "name": name}


def setup_finish(root: Path, token, code, device: str = "") -> dict:
    """Step 2 of a setup link: the first code from the new authenticator. The person is set up (or, for a
    reset link, their password and authenticator replaced and every session of theirs ended); the link is
    spent. Returns `{person, recovery}` with the ten recovery codes, shown once."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        x = _link(data, token)
        pend = x.get("pending") if x else None
        if not x or not isinstance(pend, dict):
            raise Refused(BAD_LINK)
        key = _key(d, create=False)
        pid = x.get("person") or x.get("pid")
        secret = _open(key, pid, pend.get("totp")) if key and isinstance(pid, str) else None
        if secret is None:
            raise Refused(BAD_LINK)
        step = _match_step(secret, code, -1)
        if step is None:
            raise Refused(BAD_CODE)
        codes = _recovery_codes()
        kind = x.get("kind")
        if kind == "reset":
            p = _person(data, pid)
            if p is None:
                raise Refused(BAD_LINK)
        else:
            if kind == "setup" and any(isinstance(q.get("totp"), dict) for q in data["people"]):
                raise Refused(BAD_LINK)
            if _by_name(data, pend["name"]) is not None:
                raise Refused("Someone here already signs in with that name. Pick another one.")
            if len(data["people"]) >= MAX_PEOPLE:
                raise Refused(f"There are already {MAX_PEOPLE} people here. Remove one first.")
            p = {
                "id": pid,
                "name": pend["name"],
                "created": _now(),
                "admin": kind == "setup" or bool(x.get("admin")),
            }
            p["owner"] = kind == "setup"
            data["people"].append(p)
        p.update(
            pw=pend["pw"],
            totp=pend["totp"],
            totp_last=step,
            recovery=[_recovery_hash(key, pid, c) for c in codes],
            fails=[],
            gen=int(p.get("gen") or 0) + 1,
        )
        data["links"] = [y for y in data["links"] if y is not x]
        _log(data, "reset_done" if kind == "reset" else "set_up", pid, device)
        _save(d, data)
    if kind == "reset":
        _end_sessions(root, pid)
    return {"person": _public(p), "recovery": codes}


# ---- the two steps --------------------------------------------------------------------------------------

# half-done sign-in tries of this page server: token -> (person id, until)
_HALF: dict[str, tuple[str, float]] = {}
_MEM = threading.Lock()
# at most this many password checks (32 MB of scrypt each) at once; more wait their turn. With no limit per
# address a flood of made-up names must not take all memory.
_CHECKS = threading.BoundedSemaphore(4)


# Wrong tries per unknown name, one entry per name. Ended entries are dropped first; only a table still full
# then drops its oldest (a dropped entry only lets someone try a name nobody here has again).
MAX_GHOSTS = 5000


def _ghost_key(name) -> str:
    return _sha(name.strip().lower())[:32] if isinstance(name, str) else ""


def _ghost_wait(data: dict, name) -> int:
    """Wrong tries for a name nobody here has, kept in the people file like a person's, so the lockout never
    tells whether a name is here (also not after a restart)."""
    now = _now()
    g = data.get("ghosts") if isinstance(data.get("ghosts"), dict) else {}
    fails = [t for t in g.get(_ghost_key(name), []) if isinstance(t, int) and now - t < FAIL_WINDOW]
    return (fails[0] + FAIL_WINDOW - now) if len(fails) >= FAIL_MAX else 0


def _ghost_fail(data: dict, name) -> None:
    now = _now()
    g = data.get("ghosts") if isinstance(data.get("ghosts"), dict) else {}
    g = {
        k: [t for t in v if isinstance(t, int) and now - t < FAIL_WINDOW]
        for k, v in g.items()
        if isinstance(v, list)
    }
    g = {k: v for k, v in g.items() if v}  # only ended entries are dropped
    k = _ghost_key(name)
    if k:
        g[k] = (g.get(k, []) + [now])[-FAIL_MAX:]
        if len(g) > MAX_GHOSTS:
            g = dict(sorted(g.items(), key=lambda kv: kv[1][-1])[-MAX_GHOSTS:])
    data["ghosts"] = g


def _person_wait(p: dict, now: int) -> int:
    fails = [t for t in p.get("fails") or [] if isinstance(t, int) and now - t < FAIL_WINDOW]
    p["fails"] = fails
    return (fails[0] + FAIL_WINDOW - now) if len(fails) >= FAIL_MAX else 0


def _count_fail(data: dict, p: dict | None, ghost=None, when: int | None = None) -> None:
    """One wrong try for person `p` (or for the unknown name `ghost`). The caller holds keys.lock, saves."""
    if p is not None:
        p.setdefault("fails", []).append(_now() if when is None else when)
    elif ghost is not None:
        _ghost_fail(data, ghost)


def _note(d: Path, pid: str | None, what: str) -> None:
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        _log(data, what, pid)
        _save(d, data)


def password_step(root: Path, name, password, addr: str = "") -> str:
    """Step 1 of 2: the name and password. Returns a short-lived token for step 2 (in memory, HALF_LIFE).
    The try is counted as wrong under keys.lock BEFORE the slow password check and taken back when the
    password was right: parallel guesses each see the ones before them (ORCH-3716). `addr` is not used (no
    limit per address: behind a proxy every client has the same one)."""
    try:
        d = _dir(root, create=False)
    except (Refused, OSError):
        raise Refused(BAD_SIGNIN) from None
    now = _now()
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        p = _by_name(data, name) if isinstance(name, str) else None
        ready = p is not None and isinstance(p.get("totp"), dict)
        # a name nobody has locks out after the same tries, so the answer never tells whether a name is here
        wait = _person_wait(p, now) if ready else _ghost_wait(data, name)
        if not wait:
            _count_fail(data, p if ready else None, ghost=None if ready else name, when=now)
            _save(d, data)
    with _CHECKS:
        if wait:
            check_password(None, "x")  # the same time as a real check
            raise TooMany(wait)
        ok = check_password(p.get("pw") if ready else None, password if isinstance(password, str) else "")
    pid = p.get("id") if ready else None
    if not (ok and ready):
        _note(d, pid, "wrong_password")
        raise Refused(BAD_SIGNIN)
    with orch_home._key_lock(d):  # the right password: take this try back
        data = _load_for_write(d)
        q = _person(data, pid)
        if q is not None and now in (q.get("fails") or []):
            q["fails"].remove(now)
            _save(d, data)
    half = secrets.token_urlsafe(32)
    mono = time.monotonic()
    with _MEM:
        for k in [k for k, v in _HALF.items() if v[1] < mono]:
            _HALF.pop(k, None)
        if len(_HALF) > 1000:
            _HALF.clear()
        _HALF[half] = (pid, mono + HALF_LIFE)
    return half


def _take_half(half) -> str | None:
    if not isinstance(half, str):
        return None
    with _MEM:
        v = _HALF.get(half)
        if not v or v[1] < time.monotonic():
            _HALF.pop(half, None)
            return None
        return v[0]


def code_step(root: Path, half, code=None, recovery=None, addr: str = "", device: str = "") -> dict:
    """Step 2 of 2: the authenticator code (or one recovery code). Returns `{person, recovery_left,
    recovered}`;
    the half token is spent. The caller then opens the session (orch.dashlogin.open_password_session).
    A wrong code is counted under the same keys.lock as its check (ORCH-3716); `addr` is not used."""
    pid = _take_half(half)
    if pid is None:
        raise Refused(EXPIRED_STEP)
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        p = _person(data, pid)
        if p is None or not isinstance(p.get("totp"), dict):
            raise Refused(EXPIRED_STEP)
        wait = _person_wait(p, _now())
        if wait:
            raise TooMany(wait)
        key = _key(d, create=False)
        ok, recovered = False, False
        if recovery is not None:
            want = _recovery_hash(key, pid, recovery) if key and _norm_recovery(recovery) else ""
            left = []
            for h in p.get("recovery") or []:
                if want and hmac.compare_digest(str(h).encode(), want.encode()) and not ok:
                    ok = True
                    continue
                left.append(h)
            if ok:
                p["recovery"] = left
                recovered = True
        else:
            secret = _open(key, pid, p.get("totp")) if key else None
            step = _match_step(secret, code, int(p.get("totp_last") or -1)) if secret else None
            if step is not None:
                p["totp_last"] = step
                ok = True
        if ok:
            with _MEM:
                _HALF.pop(half, None)
            p["fails"] = []
            _log(data, "signed_in_recovery" if recovered else "signed_in", pid, device)
            _save(d, data)
            return {
                "person": _public(p),
                "recovery_left": len(p.get("recovery") or []),
                "recovered": recovered,
            }
        _count_fail(data, p)
        _log(data, "wrong_recovery" if recovery is not None else "wrong_code", pid)
        _save(d, data)
    raise Refused(BAD_RECOVERY if recovery is not None else BAD_CODE)


# ---- changes by a signed-in person ----------------------------------------------------------------------


def verify_code(root: Path, pid: str, code, addr: str = "") -> bool:
    """A fresh authenticator code of `pid` (step-up for a change). Wrong codes count like at the sign-in,
    under the same keys.lock as the check (ORCH-3716); `addr` is not used."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        p = _person(data, pid)
        if p is None:
            return False
        wait = _person_wait(p, _now())
        if wait:
            raise TooMany(wait)
        key = _key(d, create=False)
        secret = _open(key, pid, p.get("totp")) if key else None
        step = _match_step(secret, code, int(p.get("totp_last") or -1)) if secret else None
        if step is not None:
            p["totp_last"] = step
            _save(d, data)
            return True
        _count_fail(data, p)
        _log(data, "wrong_code", pid)
        _save(d, data)
    return False


def authenticator_begin(root: Path, pid: str, workspace: str = "") -> dict:
    """A new authenticator for the signed-in person `pid` (after a recovery sign-in, or a new phone): a new
    secret kept pending until authenticator_finish. The caller checked the step-up. Returns `{otpauth,
    key}`."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        p = _person(data, pid)
        key = _key(d, create=True)
        if p is None or key is None:
            raise Refused("You are not signed in with a password here.")
        secret = new_secret()
        p["totp_pending"] = {**_seal(key, pid, secret), "until": _now() + SETUP_LIFE}
        _save(d, data)
    return {
        "otpauth": otpauth_uri(secret, p["name"], workspace),
        "key": secret_text(secret),
        "name": p["name"],
    }


def authenticator_finish(
    root: Path, pid: str, code, keep_sid: str | None = None, device: str = ""
) -> list[str]:
    """The first code from the new authenticator: it replaces the old one, ten new recovery codes are made
    (the old ones stop working), and every other session of this person ends. Returns the new codes."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        p = _person(data, pid)
        key = _key(d, create=False)
        pend = p.get("totp_pending") if p else None
        if not p or not key or not isinstance(pend, dict) or (pend.get("until") or 0) < _now():
            raise Refused("That took too long. Start the new authenticator again.")
        secret = _open(key, pid, pend)
        step = _match_step(secret, code, -1) if secret else None
        if step is None:
            raise Refused(BAD_CODE)
        codes = _recovery_codes()
        p.pop("totp_pending", None)
        p.update(
            totp={"nonce": pend["nonce"], "ct": pend["ct"]},
            totp_last=step,
            recovery=[_recovery_hash(key, pid, c) for c in codes],
            gen=int(p.get("gen") or 0) + 1,
        )
        _log(data, "new_authenticator", pid, device)
        _save(d, data)
    _end_sessions(root, pid, keep=keep_sid, gen=p["gen"])
    return codes


def new_recovery_codes(root: Path, pid: str) -> list[str]:
    """Ten new recovery codes for `pid` (the old ones stop working). The caller checked the step-up."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        p = _person(data, pid)
        key = _key(d, create=False)
        if p is None or key is None:
            raise Refused("You are not signed in with a password here.")
        codes = _recovery_codes()
        p["recovery"] = [_recovery_hash(key, pid, c) for c in codes]
        _log(data, "new_recovery_codes", pid)
        _save(d, data)
    return codes


def _admin(data: dict, pid) -> dict:
    p = _person(data, pid)
    if p is None or not p.get("admin"):
        raise Refused("Only a person who manages people can do this.")
    return p


def _owner_names(root: Path) -> set[str]:
    """The names the owner acts under at this computer (casefolded): the "You: ..." name, the computer's user
    and the owner in the people list. Nobody signs in with one of them (security review of #4157, M1)."""
    names: set[str] = set()
    try:
        from orch import whoami

        me = whoami.current(root)
        if me:
            names.add(me)
    except Exception:  # noqa: BLE001 - no usable orch home: no "You: ..." name
        pass
    try:
        names.add(getpass.getuser())
    except (OSError, KeyError, ImportError):
        pass
    try:
        from orch import people as people_list

        o = people_list.owner(people_list.load(root))
        if o and o.get("name"):
            names.add(o["name"])
    except Exception:  # noqa: BLE001 - a broken or missing people list has no owner name
        pass
    return {n.strip().casefold() for n in names if isinstance(n, str) and n.strip()}


def _profile_names(root: Path) -> set[str]:
    """Every profile name in the dashboard's "You: ..." list and the people list (casefolded)."""
    names: set[str] = set()
    try:
        from orch import whoami

        names.update(whoami.load(root)["people"])
    except Exception:  # noqa: BLE001
        pass
    try:
        from orch import people as people_list

        doc = people_list.load(root) or {}
        names.update(p.get("name") for p in doc.get("people") or [] if not p.get("removed_at"))
    except Exception:  # noqa: BLE001
        pass
    return {n.strip().casefold() for n in names if isinstance(n, str) and n.strip()}


def invite(root: Path, by: str, name, admin: bool = False) -> str:
    """An invite link (one use, INVITE_LIFE) for a new person, made by `by`, who manages people. The caller
    checked the step-up. The name is fixed here: the invited person signs in under it and cannot change it.
    Never the owner's name; a profile name only when the owner invites (giving that profile a sign-in).
    Returns the link token (shown once)."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        maker = _admin(data, by)
        name = _clean_name(name)
        if _by_name(data, name) is not None:
            raise Refused("Someone here already signs in with that name. Pick another one.")
        key = name.strip().casefold()
        if key in _owner_names(root) or (not maker.get("owner") and key in _profile_names(root)):
            raise Refused("That name is already used by a person in this workspace. Pick another one.")
        if len(data["people"]) >= MAX_PEOPLE:
            raise Refused(f"There are already {MAX_PEOPLE} people here. Remove one first.")
        token = _new_link(data, "invite", INVITE_LIFE, name=name, admin=bool(admin), by=by)
        _log(data, "invited", None, by=by)
        _save(d, data)
    return token


def reset(root: Path, by: str, pid: str) -> str:
    """A person who manages people resets `pid`'s sign-in (the owner and people who manage people only by the
    owner, or by themselves): their authenticator and recovery codes stop
    working,
    every session of theirs ends, and a reset link (one use, SETUP_LIFE) lets them choose a new password and
    authenticator. Logged for everyone who manages people to see (Settings > Sign-in). Returns the link."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        maker = _admin(data, by)
        p = _person(data, pid)
        if p is None:
            raise Refused("That person is not here any more.")
        # the reset link goes to its maker, who then picks the new password and authenticator: so only the
        # owner resets the owner or another person who manages people (security review of #4157, M2)
        if pid != by and (p.get("owner") or p.get("admin")) and not maker.get("owner"):
            raise Refused("Only the owner can reset the owner or a person who manages people.")
        p.pop("totp", None)
        p.pop("totp_pending", None)
        p["recovery"] = []
        p["gen"] = int(p.get("gen") or 0) + 1
        data["links"] = [x for x in data["links"] if x.get("person") != pid and x.get("by") != pid]
        token = _new_link(data, "reset", SETUP_LIFE, person=pid, name=p["name"], by=by)
        _log(data, "reset", pid, by=by)
        _save(d, data)
    _end_sessions(root, pid)
    return token


def remove(root: Path, by: str, pid: str) -> None:
    """A person who manages people removes `pid` (never the owner, never themselves): every session of theirs
    ends."""
    d = _dir(root, create=False)
    with orch_home._key_lock(d):
        data = _load_for_write(d)
        _admin(data, by)
        p = _person(data, pid)
        if p is None:
            raise Refused("That person is not here any more.")
        if p.get("owner") or pid == by:
            raise Refused("The owner and you yourself cannot be removed here.")
        data["people"] = [q for q in data["people"] if q is not p]
        data["links"] = [x for x in data["links"] if x.get("person") != pid and x.get("by") != pid]
        _log(data, "removed", pid, by=by)
        _save(d, data)
    _end_sessions(root, pid)


def _end_sessions(root: Path, pid: str, keep: str | None = None, gen: int | None = None) -> None:
    """Drop the person's session records. Even when this write fails, the sessions are dead: each holds the
    person's `gen` from its sign-in, and a reset, removal or new authenticator raised it (dashlogin
    checks)."""
    from orch import dashlogin

    try:
        dashlogin.end_person(root, pid, keep=keep, gen=gen)
    except Exception as e:  # noqa: BLE001 - the gen check still ends them
        with contextlib.suppress(Exception):
            from orch import diag

            diag.error("signin.end_sessions_failed", e)


def reset_memory() -> None:
    """Forget the in-memory half-done tries (tests)."""
    with _MEM:
        _HALF.clear()
