"""orch publish client: encrypted files and small apps (contracts/publish-api.md, crypto.md, app.toml.md)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import mimetypes
import os
import re
import shlex
import struct
import sys
import tarfile
import tomllib
import unicodedata
import urllib.parse
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from orch import locks, macheld, net, secretscan, term
from orch.errors import Refused

MAGIC = b"OPF1"
MAGIC2 = b"OPF2"
MAX_FILE = 100 * 1024 * 1024  # until the publish server said its own limit (file_limit)
MAX_APP = 100 * 1024 * 1024
NAME_RE = re.compile(r"^[a-z0-9-]{2,40}$")  # existing apps (stop, remove, ...)
# a NEW app name also starts and ends with a letter or digit (it becomes part of a container image name)
DEPLOY_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".DS_Store"}
BROKEN = "wrong key or broken file"
# The dashboard page (`publish view`) waits 10 s for the whole answer. One request that stalls (a lost
# connection, the server busy) must not use that up: it is cut after VIEW_TIMEOUT and tried again (net retries
# GETs), so a single stall costs about 4 s instead of the page falling back to its old copy (ORCH-403).
VIEW_TIMEOUT = 3.0


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---- the encrypted blob (crypto.md section 1): OPF2 in pieces, OPF1 in one block for older servers ------


NOTE_MAX = 280
PIECE = 1024 * 1024


def _header(name: str, mime: str, size: int, note: str | None) -> bytes:
    head = {"name": name, "type": mime, "size": size}
    if note:
        head["note"] = note
    return json.dumps(head, ensure_ascii=False, separators=(",", ":")).encode()


def _count_iv(k: int) -> bytes:
    return k.to_bytes(12, "big")


class SealedPieces:
    """The OPF2 blob of `content` (ORCH-5321): pieces of 1 MB, each locked on its own while it is sent, so the
    person who opens the link sees a video start at once. `key` is the link's key; it only locks a new inner
    key, made here for every upload, so a replaced file never uses a key and number pair again. It can be read
    again from the start (a retry): the same bytes in memory give the same blob."""

    def __init__(
        self, content: bytes, name: str, mime: str, key: bytes | None = None, note: str | None = None
    ):
        self.content, self.key = content, key or os.urandom(32)
        inner, iv = os.urandom(32), os.urandom(12)
        self._gcm = AESGCM(inner)
        header = _header(name, mime, len(content), note)
        start = (
            MAGIC2 + iv + AESGCM(self.key).encrypt(iv, inner, MAGIC2) + struct.pack(">I", len(header) + 16)
        )
        self.start = start + self._gcm.encrypt(_count_iv(0), header, start)
        self.size = len(self.start) + len(content) + 16 * -(-len(content) // PIECE)

    def __iter__(self):
        bind = hashlib.sha256(self.start).digest()
        yield self.start
        view = memoryview(self.content)
        for i, at in enumerate(range(0, len(view), PIECE)):
            yield self._gcm.encrypt(_count_iv(i + 1), view[at : at + PIECE], bind)


class Sealed:
    """The OPF1 blob of `content`, encrypted piece by piece while it is sent, so a big file is in memory once,
    not four times (ORCH-5204). It can be read again from the start (a retry): one key and IV over the same
    bytes give the same blob. `net.call` sends it like any body that has `size`."""

    def __init__(
        self,
        content: bytes,
        name: str,
        mime: str,
        key: bytes | None = None,
        iv: bytes | None = None,
        note: str | None = None,
    ):
        self.content, self.key, self.iv = content, key or os.urandom(32), iv or os.urandom(12)
        header = _header(name, mime, len(content), note)
        self.head = struct.pack(">I", len(header)) + header
        self.size = len(MAGIC) + len(self.iv) + len(self.head) + len(content) + 16

    def __iter__(self):
        enc = Cipher(algorithms.AES(self.key), modes.GCM(self.iv)).encryptor()
        enc.authenticate_additional_data(MAGIC)
        yield MAGIC + self.iv + enc.update(self.head)
        view = memoryview(self.content)
        for at in range(0, len(view), PIECE):
            yield enc.update(view[at : at + PIECE])
        yield enc.finalize() + enc.tag


def encrypt(
    content: bytes,
    name: str,
    mime: str,
    key: bytes | None = None,
    iv: bytes | None = None,
    note: str | None = None,
):
    """Returns (blob, key). plaintext = u32 BE header length | header JSON | file bytes.
    `note` (optional, crypto.md) travels inside the ciphertext; the server never sees it."""
    sealed = Sealed(content, name, mime, key, iv, note)
    return b"".join(sealed), sealed.key


def _decrypt_pieces(blob: bytes, key: bytes) -> tuple[dict, bytes]:
    try:
        inner = AESGCM(AESGCM(key).decrypt(blob[4:16], blob[16:64], MAGIC2))
        at = 68 + struct.unpack(">I", blob[64:68])[0]
        if not 68 + 17 <= at <= 68 + 65536 + 16 or len(blob) < at:
            raise Refused(BROKEN)
        header = json.loads(inner.decrypt(_count_iv(0), blob[68:at], blob[:68]).decode("utf-8"))
        size = header.get("size") if isinstance(header, dict) else None
        if type(size) is not int or size < 0 or len(blob) != at + size + 16 * -(-size // PIECE):
            raise Refused(BROKEN)
        bind = hashlib.sha256(blob[:at]).digest()
        pieces = [
            inner.decrypt(_count_iv(i + 1), blob[a : a + PIECE + 16], bind)
            for i, a in enumerate(range(at, len(blob), PIECE + 16))
        ]
    except (InvalidTag, ValueError, struct.error):
        raise Refused(BROKEN) from None
    return header, b"".join(pieces)


def decrypt(blob: bytes, key: bytes) -> tuple[dict, bytes]:
    """Reader rules of crypto.md, both formats. Any failure raises Refused('wrong key or broken file')."""
    if blob[:4] == MAGIC2 and len(key) == 32:
        return _decrypt_pieces(blob, key)
    if len(blob) < 32 or blob[:4] != MAGIC or len(key) != 32:
        raise Refused(BROKEN)
    try:
        plain = AESGCM(key).decrypt(blob[4:16], blob[16:], MAGIC)
    except InvalidTag:
        raise Refused(BROKEN) from None
    if len(plain) < 4:
        raise Refused(BROKEN)
    n = struct.unpack(">I", plain[:4])[0]
    if not 1 <= n <= 65536 or len(plain) < 4 + n:
        raise Refused(BROKEN)
    try:
        header = json.loads(plain[4 : 4 + n].decode("utf-8"))
    except ValueError:
        raise Refused(BROKEN) from None
    content = plain[4 + n :]
    if not isinstance(header, dict) or header.get("size") != len(content):
        raise Refused(BROKEN)
    return header, content


# ---- commands -----------------------------------------------------------------------------------


def connect(root: Path, url: str, workspace: str, token: str) -> dict:
    return net.connect_service(root, "publish", "orch-publish", url, workspace, token, "orp_")


def _words(line: str) -> list[str]:
    try:
        return shlex.split(line)
    except ValueError:  # an unbalanced quote from a copy: plain words still work
        return line.split()


# The relay admin's text keeps the token off the connect line (ORCH-2748: running that line must not put it in
# shell history or the process list). It is then the one word with the service's token prefix in the text.
_TOKEN_PREFIX = {"publish": "orp_", "relay": "orn_"}


def parse_connect_text(text: str, service: str = "publish") -> tuple[str, str, str]:
    """The (address, workspace, token) in the text a person pastes from the admin: orch finds the
    `orch <service> connect <address> --workspace <id> [--token <token>]` line itself and ignores the rest
    (the curl and PowerShell lines, the greeting). Without --token on that line the token is the word with the
    service's token prefix elsewhere in the text. Nothing here is ever sent or printed back."""
    other = "relay" if service == "publish" else "publish"
    found = False
    text = str(text)
    for line in text.splitlines():
        m = re.search(rf"\borch\s+{service}\s+connect\b(.*)", line)
        if not m:
            continue
        found = True
        url = ws = tok = None
        words = [w.strip("`'\"") for w in _words(m.group(1))]
        for i, w in enumerate(words):
            for flag in ("--workspace", "--token"):
                if w == flag and i + 1 < len(words):
                    val = words[i + 1]
                elif w.startswith(flag + "="):
                    val = w.split("=", 1)[1]
                else:
                    continue
                val = val.strip("`'\"")
                if flag == "--workspace":
                    ws = val
                else:
                    tok = val
            if url is None and re.match(r"https?://", w):
                url = w
        if url and ws and not tok:
            t = re.search(rf"(?<![A-Za-z0-9_-]){_TOKEN_PREFIX[service]}[A-Za-z0-9_-]{{8,300}}", text)
            tok = t.group(0) if t else None
        if url and ws and tok:
            return url, ws, tok
    if found:
        raise Refused(
            "The connect line in that text is cut off (it needs the address, the workspace and the token). "
            "Ask your admin to send the text again and paste all of it."
        )
    if re.search(rf"\borch\s+{other}\s+connect\b", text):
        said = {"relay": ("the relay", "Relay"), "publish": ("publish", "Publish")}
        raise Refused(
            f"That text is for {said[other][0]}, not for {said[service][0]}. "
            f"Paste it on the {said[other][1]} page instead."
        )
    raise Refused(
        "orch did not find a connect line in that text. Paste everything your admin sent you, "
        "from “Connect this workspace” to the end."
    )


def _cfg(root: Path) -> dict:
    try:
        return net.load_service(root, "publish")
    except Refused:
        raise Refused(
            "Publish isn't connected yet. Your admin gives you a short text: paste it on the Publish page "
            "of the dashboard, or run: orch publish connect --paste"
        ) from None


GATEWAY = (502, 503, 504)


def unreachable(e: Exception) -> bool:
    """The server gave no answer (or a proxy said it could not reach it), as opposed to a refusal."""
    return getattr(e, "status", 0) is None or getattr(e, "status", 0) in GATEWAY


INVITE_RIGHTS = {"files": True, "apps": True, "permanent": False, "public": False}


def invite(root: Path, name: str, folder: str, admin_url: str, token: str) -> dict:
    """`orch publish invite`: add a workspace on the publish server (admin API) and connect `folder`.
    It may share files and apps; permanent and public stay off until the admin turns them on."""
    if not name.strip():
        raise Refused("Give the new workspace a name.")
    body = {"name": name.strip(), "description": "", "tags": [], "rights": dict(INVITE_RIGHTS)}
    r = net.invite_service(root, "publish", folder, connect, admin_url, token, body)
    return {**r, "rights": body["rights"]}


def _api(root: Path, method: str, path: str, body=None, timeout: float = 120, retry: bool = True):
    cfg = _cfg(root)
    try:
        return net.call_json(method, cfg["url"] + path, net.auth_headers(cfg), body, timeout, retry=retry)[1]
    except Refused as e:
        if getattr(e, "status", 0) is None and not getattr(e, "blocked", False):
            err = Refused(
                "Publish can't be reached right now. People may not be able to open your links until it is "
                "back. Try again in a few minutes."
            )
            err.status = None
            err.timed_out = getattr(e, "timed_out", False)
            err.cut_off = getattr(e, "cut_off", False)
            raise err from None
        raise


class _Body(bytes):
    """Bytes to upload. Their `size` has orch.net send them like a big file: an answer that comes before all
    of it is sent ("another deploy is still running", no room left) is read, or over TLS at least noticed
    (ORCH-6137)."""

    @property
    def size(self) -> int:
        return len(self)


def _upload(root: Path, method: str, path: str, body, stopped: str, **kw):
    """`_api` for a body the server may refuse while it is still arriving. When its words are lost on the way,
    `stopped` is said instead of "can't be reached": publish was reached (ORCH-6941, ORCH-6942)."""
    try:
        return _api(root, method, path, body, **kw)
    except Refused as e:
        if not getattr(e, "cut_off", False):
            raise
        # A small request brings out a refusal that stands (a token that was taken back) or that publish is
        # down; only then is `stopped` true
        _api(root, "GET", "/v1/whoami", timeout=30)
        err = Refused(stopped)
        err.status = None
        raise err from None


_FILE_STOPPED = (
    "Publish stopped taking the file before all of it was sent. It may be busy or have no room left: try "
    "again in a few minutes."
)


def whoami(root: Path) -> dict:
    who = _api(root, "GET", "/v1/whoami")
    from orch import skillrender

    skillrender.remember_rights(root, who)  # the skill lists what this workspace may share
    skillrender.refresh_skills(root)
    return who


def file_limit(root: Path | None, size: int = 0) -> int:
    """The biggest file, in bytes, the publish server takes: what it last said (max_file_mb of whoami). Asked
    again only when `size` is over that, so a limit the server's owner raised counts at once (ORCH-5077)."""

    def known() -> int:
        cfg = net.read_json(net.secrets_dir(root) / "publish.json", {})
        mb = cfg.get("max_file_mb") if isinstance(cfg, dict) else None
        return mb * 1024 * 1024 if type(mb) is int and mb > 0 else MAX_FILE

    if root is None:
        return MAX_FILE
    limit = known()
    if size > limit:
        try:
            whoami(root)
        except Refused:  # not connected or not reachable: what is known counts
            return limit
        limit = known()
    return limit


def _seal(root: Path, content: bytes, name: str, mime: str, key: bytes | None, note: str | None):
    """The blob to upload, in pieces when the server takes that (ORCH-5321). Asked at each share and not kept:
    a server that was updated, or set back to an older version, counts at once."""
    who = _api(root, "GET", "/v1/whoami")
    formats = who.get("file_formats") if isinstance(who, dict) else None
    if isinstance(formats, list) and MAGIC2.decode() in formats:
        return SealedPieces(content, name, mime, key=key, note=note)
    return Sealed(content, name, mime, key=key, note=note)


def _refuse_too_big(root: Path | None, size: int, what: str) -> None:
    limit = file_limit(root, size)
    if size > limit:
        mb = limit // (1024 * 1024)
        raise Refused(f"The {what} is bigger than {mb} MB, the server's limit. Share a smaller one.")


def profile(root: Path, description: str | None, tags: list[str] | None) -> dict:
    return net.profile(root, "publish", description, tags)


def _life(days: int | None, permanent: bool) -> str:
    if permanent and days is not None:
        raise Refused("Use either --days or --permanent, not both.")
    if permanent:
        return "permanent=1"
    if days is not None and not 1 <= days <= 90:
        raise Refused("--days must be between 1 and 90.")
    return f"days={days}" if days is not None else ""


def _keys_path(root: Path) -> Path:
    return net.secrets_dir(root) / "files" / "keys.json"


def _names_path(root: Path) -> Path:
    return _keys_path(root).with_name("file-names.json")


def _tokens_path(root: Path) -> Path:
    return net.secrets_dir(root) / "apps" / "view-tokens.json"


def _ledger_path(root: Path) -> Path:
    return _keys_path(root).with_name("shares.json")


class _Held(Refused):
    """A file this computer keeps for publish is there but can't be read right now."""


HELD_WAITS = (0.05, 0.2, 0.5)  # a virus scanner or a sync program lets go within moments


def _read_to_change(path: Path) -> dict:
    """The JSON file a write is about to change (read, change, write back). net.read_json gives an empty
    answer for a file that another program holds (antivirus, OneDrive, a Windows sharing violation), and the
    write would then save over everything in it (ORCH-5514). Here a held file is tried again a few times and
    then refused, so no write ever follows a failed read. A missing or broken file is empty, as before."""
    import time

    for wait in (*HELD_WAITS, None):
        try:
            d = net.read_json_for_write(path, {})
            return d if isinstance(d, dict) else {}
        except OSError:
            if wait is None:
                raise _Held(
                    f"Another program is using {path.name} right now, so nothing was changed. "
                    "Try again in a moment."
                ) from None
            time.sleep(wait)
    return {}  # never reached


def _now_iso() -> str:
    import datetime as dt

    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ledger(root: Path, to_change: bool = False) -> dict:
    """What this workspace shared, kept on this computer next to the keys: {"synced_at", "files": {id: {name,
    note, ticket, shared_at, expires_at, size}}}. It is what the Publish page lists when publish can't be
    reached. No key and no secret in it; a missing or odd file reads as empty. `to_change`: the caller writes
    it back, so a file that can't be read right now is refused (_read_to_change)."""
    d = _read_to_change(_ledger_path(root)) if to_change else net.read_json(_ledger_path(root), {})
    files = d.get("files") if isinstance(d, dict) else None
    apps = d.get("apps") if isinstance(d, dict) else None
    return {
        "synced_at": d.get("synced_at") if isinstance(d, dict) else None,
        "files": {k: v for k, v in files.items() if isinstance(v, dict)} if isinstance(files, dict) else {},
        # the apps as last seen (no link key), so the page still lists them when publish can't be reached
        "apps": [a for a in apps if isinstance(a, dict) and NAME_RE.match(str(a.get("name", "")))]
        if isinstance(apps, list)
        else [],
    }


def _remember(root: Path, ident: str, **fields) -> None:
    led = _ledger(root, to_change=True)
    row = {**led["files"].get(ident, {}), **{k: v for k, v in fields.items() if v is not None}}
    if led["files"].get(ident) != row:
        led["files"][ident] = row
        net.write_json(_ledger_path(root), led, True)


def _forget(root: Path, ident: str) -> None:
    led = _ledger(root, to_change=True)
    if led["files"].pop(ident, None) is not None:
        net.write_json(_ledger_path(root), led, True)


FILE_ID_RE = re.compile(r"^f_[a-z0-9]+$")


def _pins_path(root: Path) -> Path:
    return _keys_path(root).with_name("pins.json")


def _pin_kind(ident: str) -> str:
    if FILE_ID_RE.match(ident):
        return "file"
    if NAME_RE.match(ident):
        return "app"
    raise Refused("Give a shared file's id (f_...) or an app's name. See them with: orch publish list")


def pins(root: Path, to_change: bool = False) -> list[dict]:
    """What the person pinned on the Publish page, oldest first so rows never jump: [{"kind", "id", "at"}].
    Kept on this computer next to the share record, no server call: pinning works while publish is down. A pin
    of something that ended stays until it is unpinned or deleted here; the page simply does not show it.
    `to_change`: the caller writes the list back (_read_to_change)."""
    d = _read_to_change(_pins_path(root)) if to_change else net.read_json(_pins_path(root), {})
    rows = d.get("pins") if isinstance(d, dict) else None
    out, seen = [], set()
    for p in rows if isinstance(rows, list) else []:
        if (
            not isinstance(p, dict)
            or p.get("kind") not in ("file", "app")
            or not isinstance(p.get("id"), str)
        ):
            continue
        if (FILE_ID_RE if p["kind"] == "file" else NAME_RE).match(p["id"]) and (
            p["kind"],
            p["id"],
        ) not in seen:
            seen.add((p["kind"], p["id"]))
            out.append({"kind": p["kind"], "id": p["id"], "at": p.get("at")})
    from orch import service_guard

    if not to_change and service_guard.visiting(root):
        # a plain file's id is part of its address (ORCH-6296): only files known to be encrypted
        files = _ledger(root)["files"]
        out = [p for p in out if p["kind"] != "file" or (p["id"] in files and not files[p["id"]].get("raw"))]
    return out


MAX_PINS = 200  # pins of shares that ended stay (the person unpins them); this keeps the file small


def pin(root: Path, ident: str, on: bool = True) -> dict:
    """Pin (or unpin) a shared file by id or an app by name. Both are safe to repeat."""
    kind = _pin_kind(ident)
    rows = pins(root, to_change=True)
    was = any(p["kind"] == kind and p["id"] == ident for p in rows)
    if on and not was:
        if len(rows) >= MAX_PINS:
            raise Refused(f"{MAX_PINS} things are pinned already. Unpin one first: orch publish pins")
        rows.append({"kind": kind, "id": ident, "at": _now_iso()})
    elif not on and was:
        rows = [p for p in rows if not (p["kind"] == kind and p["id"] == ident)]
    if on != was:
        net.write_json(_pins_path(root), {"pins": rows}, True)
        _pins_changed(root)
    led = _ledger(root)
    known = ident in led["files"] if kind == "file" else any(a["name"] == ident for a in led["apps"])
    return {"ok": True, "kind": kind, "id": ident, "pinned": on, "changed": on != was, "known": known}


def _pinned_ids(root: Path) -> dict[tuple[str, str], int]:
    """(kind, id) -> place in the pin order."""
    return {(p["kind"], p["id"]): i for i, p in enumerate(pins(root))}


def _mark_pinned(root: Path, r: dict) -> dict:
    marks = _pinned_ids(root)
    for f in r.get("files", []):
        if isinstance(f, dict) and ("file", f.get("id")) in marks:
            f["pinned"] = True
    for a in r.get("apps", []):
        if isinstance(a, dict) and ("app", a.get("name")) in marks:
            a["pinned"] = True
    return r


APP_KEEP = ("name", "stack", "reach", "auth", "public", "url", "stable_url", "expires_at", "updated_at")


def _remember_app(root: Path, app: dict) -> None:
    """A deployed app goes on the Publish list kept on this computer at once (no key in it), so its address is
    known before the next list: the own phones get its private-network link whole (ORCH-3999). Best effort."""
    if not isinstance(app, dict) or not NAME_RE.match(str(app.get("name", ""))):
        return
    try:
        raw = _read_to_change(_ledger_path(root))  # every other key of the list stays as it is
        row = {k: app[k] for k in APP_KEEP if k in app}
        raw["apps"] = [a for a in _ledger(root, to_change=True)["apps"] if a.get("name") != row["name"]] + [
            row
        ]
        net.write_json(_ledger_path(root), raw, True)
    except (_Held, OSError, ValueError, TypeError):
        pass


def _sync_ledger(root: Path, files: list, apps: list | None = None) -> None:
    """The server's list is the truth: the record follows it (new files in, stopped or ended files out)."""
    import datetime as dt

    try:
        led, names = _ledger(root, to_change=True), _read_to_change(_names_path(root))
    except _Held:
        return  # the record can't be read right now: it stays as it is and follows on the next list
    rows = {}
    for f in files:
        if not isinstance(f, dict) or not re.fullmatch(r"f_[a-z0-9]+", str(f.get("id"))):
            continue
        old = led["files"].get(f["id"], {})
        rows[f["id"]] = {
            **old,
            "name": names.get(f["id"]) or f.get("name") or old.get("name"),
            "size": f.get("size", old.get("size")),
            "expires_at": f.get("expires_at"),
            **({"raw": True} if f.get("raw") else {}),
        }
    last = led["synced_at"]
    try:
        fresh = last and (dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(last)).total_seconds() < 60
    except ValueError:
        fresh = False
    seen = led["apps"]
    if apps is not None:
        seen = [
            {k: a[k] for k in APP_KEEP if k in a}
            for a in apps
            if isinstance(a, dict) and NAME_RE.match(str(a.get("name", "")))
        ]
    if rows != led["files"] or seen != led["apps"] or not fresh:
        try:
            net.write_json(_ledger_path(root), {"synced_at": _now_iso(), "files": rows, "apps": seen}, True)
        except OSError:
            # a full disk, a folder that cannot be written: a list only reads, so it still answers with what
            # the server said; the record stays as it is and follows on the next list
            return


def _is_past(iso) -> bool:
    import datetime as dt

    try:
        t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return False
    return (t if t.tzinfo else t.replace(tzinfo=dt.UTC)) <= dt.datetime.now(dt.UTC)


def _link_secrets(root: Path, path: Path) -> dict:
    """The saved file keys or view tokens, for the links a list shows. None for a helper run of another
    workspace: it may see what is shared there, not open it (ORCH-5873)."""
    from orch import service_guard

    return {} if service_guard.visiting(root) else net.read_json(path, {})


def local_files(root: Path) -> list:
    """The shared files this computer knows of, without asking the server: the record, plus files only the key
    file knows (shared before the record existed). Ended links are left out."""
    led, keys = _ledger(root), net.read_json(_keys_path(root), {})  # which files there are
    shown = _link_secrets(root, _keys_path(root))
    names = net.read_json(_names_path(root), {})
    out = []
    for ident in [*led["files"], *[k for k in keys if k not in led["files"]]]:
        if not re.fullmatch(r"f_[a-z0-9]+", str(ident)):
            continue
        row = led["files"].get(ident, {})
        if row.get("expires_at") and _is_past(row["expires_at"]):
            continue
        f = {"id": ident, "name": names.get(ident) or row.get("name"), "size": row.get("size", 0)}
        f["expires_at"] = row.get("expires_at")
        for k in ("note", "ticket", "shared_at", "raw"):
            if row.get(k):
                f[k] = row[k]
        if ident in shown:
            f["key"] = shown[ident]
        out.append(f)
    return out


BUNDLE_TYPE = "application/vnd.orch.bundle"


SECRET_NAMES = re.compile(
    r"(?i)^(id_rsa|id_ed25519|id_ecdsa|id_dsa).*|.*\.(pem|key|p8|p12|pfx|keystore|jks)$|^credentials.*\.json$"
    r"|^secrets?\..*|^service-account.*\.json$"
)


# folders whose files never go into a share, beside SKIP_DIRS and every folder whose name starts with "."
SECRET_DIRS = {"secrets"}
# the places under .orch that hold files made to be shared: what a person sent to a ticket, what helpers
# made for it (ORCH-6244) and the dashboard's upload folder
_ORCH_SHARE_ROOTS = (("tickets", None, "files"), ("tickets", None, "artifacts"), ("run", "share"))
LEFT_OUT = (
    "Nothing was shared: this file looks like a key or a secrets file (a name such as .env or id_rsa, or a "
    "folder such as .orch, .ssh or secrets), and orch never shares those. Put what you want to share in a "
    "file with a plain name and share that."
)


def _left_out_name(name: str) -> bool:
    """The file names a folder share leaves out (ORCH-4021, R5.2)."""
    return name.startswith(".") or name in SKIP_DIRS or bool(SECRET_NAMES.match(name))


def _left_out_dir(name: str) -> bool:
    return name.startswith(".") or name in SKIP_DIRS or name.lower() in SECRET_DIRS


def _orch_share_rest(parts: tuple[str, ...]) -> tuple[str, ...] | None:
    """Inside the workspace's .orch: the folders below one of orch's own share places, else None."""
    for want in _ORCH_SHARE_ROOTS:
        if len(parts) >= len(want) and all(w is None or w == p for w, p in zip(want, parts, strict=False)):
            return parts[len(want) :]
    return None


def left_out_words(why: str) -> str:
    """ORCH-4159 (e2e r12 #12): the sentence for a refused single file. A plain .md inside a hidden folder
    was told it "looks like a key or a secrets file"; now the folder is named. A key name keeps LEFT_OUT."""
    if why == "name":
        return LEFT_OUT
    folder = why[:60]
    if folder.startswith("."):
        return (
            f"Nothing was shared: it is inside the hidden folder {folder}; move it to a plain folder and "
            "share it from there (orch never shares what is in a hidden folder)."
        )
    return (
        f"Nothing was shared: it is inside the folder {folder}, which orch never shares; move it to a plain "
        "folder and share it from there."
    )


def _left_out_why(root: Path | None, path: Path) -> str | None:
    """ORCH-4024: a single file follows the folder rule. Its own name, the name it links to and every folder
    on the way (inside the workspace from the workspace folder, else the whole path) must be ones a folder
    share would keep. Inside .orch only a ticket's files and artifacts and the dashboard's upload folder are
    shared.
    None: it may be shared; "name": its own (or its link's) name is left out; else the folder that is."""
    real = path.resolve()
    if _left_out_name(path.name) or _left_out_name(real.name):
        return "name"
    return _left_out_place(root, (path.absolute().parent, real.parent))


def _copy_rest(root: Path, folder: Path) -> tuple[str, ...] | None:
    """ORCH-6426: inside a ticket's own copy of THIS workspace (tickets.own_copy: made and listed by orch),
    the folders below that copy, else None. The copies live in a hidden folder beside the orch home, which
    says nothing about what is in them; every folder below the copy still follows the rule."""
    from orch import tickets, worktrees

    base = worktrees.copies_dir(root)
    if base is None:
        return None
    try:
        parts = Path(os.path.normpath(folder)).relative_to(base).parts
    except ValueError:
        return None
    if not parts or tickets.own_copy(root, parts[0]) is None:
        return None
    return parts[1:]


def _refuse_whole_copy(root: Path | None, folder: Path) -> None:
    """A ticket's whole copy stands for the workspace folder, which is never shared as one either."""
    if root is not None and _copy_rest(root, folder.resolve()) == ():
        raise Refused("This folder is the ticket's whole copy of the project. Share a folder inside it.")


def _left_out_place(root: Path | None, folders: tuple[Path, ...]) -> str | None:
    """The first folder on the way that is never shared, else None: the rule of _left_out_why for folders.
    `folders`: where a thing sits as written and where its links lead."""
    for folder in folders:
        dirs: tuple[str, ...] = Path(os.path.normpath(folder)).parts[1:]
        if root is not None:
            for top in {root.absolute(), root.resolve()}:
                try:
                    dirs = Path(os.path.normpath(folder)).relative_to(top).parts
                except ValueError:
                    continue
                if dirs[:1] == (".orch",):
                    rest = _orch_share_rest(dirs[1:])
                    if rest is None:
                        return ".orch"
                    dirs = rest
                break
            else:
                rest = _copy_rest(root, folder)
                dirs = dirs if rest is None else rest
        for d in dirs:
            if _left_out_dir(d):
                return d
    return None


def _bundle_path(rel: str) -> str:
    """Refuses names the viewer would reject (crypto.md reader rules)."""
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        raise Refused(f"Rename {rel!r}: its name is not valid text.") from None
    if "\\" in rel or "\0" in rel or len(rel) > 255 or any(s in ("", ".", "..") for s in rel.split("/")):
        raise Refused(f"Rename {rel!r}: names with \\ or paths over 255 characters can't be shared.")
    return rel


def scan_names(root: Path | None, names: list[str], outer: str | None = None, what: str = "file") -> None:
    """R5.2: the names a recipient sees (the shared file, folder or app name and every path inside) go through
    the one scanner before upload. A hit names the kind and where, never the name itself."""
    texts = ([outer] if outer is not None else []) + list(names)
    if not texts:
        return
    starts, lines = [], 1
    for t in texts:
        starts.append(lines)
        lines += t.count("\n") + 1
    try:
        found = secretscan.find("\n".join(texts), root, strict=False)
    except Exception:  # noqa: BLE001 - a scan that cannot run is never a pass
        raise Refused(
            "orch could not check the names for secrets, so nothing was shared. Try again."
        ) from None
    if not found:
        return
    first = found[0]
    idx = max(i for i, s in enumerate(starts) if s <= first["line"])
    kind = secretscan.WORDS.get(first["kind"], "a secret")
    more = f" (and {len(found) - 1} more)" if len(found) > 1 else ""
    where = f"The {what}'s name" if outer is not None and idx == 0 else f"A file or folder name in the {what}"
    raise Refused(f"Nothing was shared: {where} has {kind}{more}. Rename it and share again.")


NAME_HIDDEN = "(a name that is not shown: it has a secret in it)"


def _shown_skipped(root: Path | None, rel: str) -> str:
    """A left-out file's path for the list the person reads ("Left out (look like secrets)"). It is not
    uploaded, but the list is printed and lands in a helper's log: a path that itself holds a secret (R5.2)
    is not repeated there. A scan that cannot run hides the name too."""
    try:
        return NAME_HIDDEN if secretscan.find(rel, root, strict=False) else rel
    except Exception:  # noqa: BLE001 - a scan that cannot run is never a pass
        return NAME_HIDDEN


def bundle(folder: Path, report: dict | None = None, root: Path | None = None) -> bytes:
    """Folder -> bundle bytes (crypto.md "Folder bundle"): u32 BE index length, index JSON, files.
    `report` gets "files" (bundled paths) and "skipped" (secret-looking files left out)."""
    if (folder / ".orch").exists():
        raise Refused("This folder is the workspace root. Share a folder inside it.")
    _refuse_whole_copy(root, folder)
    # ORCH-6258: where the folder itself sits follows the single file's rule
    if why := _left_out_place(root, (folder.absolute(), folder.resolve())):
        raise Refused(left_out_words(why))
    files, skipped = [], []
    for dirpath, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not _left_out_dir(d))
        for f in sorted(names):
            p = Path(dirpath) / f
            if p.is_symlink() or f in SKIP_DIRS or f.startswith(".") or not p.is_file():
                continue
            rel = p.relative_to(folder).as_posix()
            if SECRET_NAMES.match(f):
                skipped.append(rel)
                continue
            files.append((rel, p))
    # the names first: a refusal below quotes a name, and the folder's own name goes into the file header
    outer = folder.resolve().name
    scan_names(root, [r for r, _ in files], outer, "folder")
    files = sorted((_bundle_path(r), p) for r, p in files)
    if report is not None:
        report["files"], report["skipped"] = (
            [r for r, _ in files],
            sorted(_shown_skipped(root, r) for r in skipped),
        )
    pages = [r for r, _ in files if r.lower().endswith((".html", ".htm"))]
    if not pages:
        raise Refused("The folder needs at least one .html page to be shared.")
    if len(files) > 2000:
        raise Refused("The folder has more than 2000 files.")
    _refuse_too_big(root, sum(p.stat().st_size for _, p in files), "folder")
    # ORCH-4021 (owner, R5.2): what is inside the files is not scanned; the names were, above
    datas = [p.read_bytes() for _, p in files]
    macheld.refuse_any(root, [(r, d) for (r, _), d in zip(files, datas, strict=True)])  # mac.md §2.1
    index = {
        "v": 1,
        "entry": "index.html" if "index.html" in pages else pages[0],
        "files": [
            {"path": r, "type": mimetypes.guess_type(r)[0] or "application/octet-stream", "size": len(d)}
            for (r, _), d in zip(files, datas, strict=True)
        ],
    }
    raw = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode()
    return struct.pack(">I", len(raw)) + raw + b"".join(datas)


def _note(note: str | None) -> str | None:
    note = " ".join((note or "").split())
    if len(note) > NOTE_MAX:
        raise Refused(f"The note is longer than {NOTE_MAX} characters.")
    return note or None


def _ticket_of(root: Path, ref: str | None, path: Path) -> str | None:
    """The ticket a shared file belongs to: the one named with --ticket (key or id), else the ticket whose
    files folder the file sits in. Stored as the ticket id; the Publish page shows its key and title."""
    from orch import tickets

    if ref:
        tid = tickets.resolve(root, ref)
        if not isinstance(tid, str) or not re.fullmatch(r"t_[a-z0-9]+", tid):
            raise Refused(f"Ticket {ref} doesn't exist. Run `orch ticket list` to see your tickets.")
        tickets.load(root, tid)  # refuses an id that is not a ticket here
        return tid
    try:
        parts = path.resolve().relative_to((root / ".orch" / "tickets").resolve()).parts
    except (ValueError, OSError):
        return None
    return parts[0] if len(parts) > 1 and re.fullmatch(r"t_[a-z0-9]+", parts[0]) else None


def _file_id(ident: str) -> str:
    if not re.fullmatch(r"f_[a-z0-9]+", ident):
        raise Refused("A file id looks like f_8c2kq0z4m1x7b3na. Find it with: orch publish list")
    return ident


def _file_content(root: Path, path: Path, shown: dict) -> tuple[bytes, str]:
    """Prepare the same bytes for checking and sharing (the name is scanned, the contents not: ORCH-4021)."""
    if path.is_dir():
        content, mime = bundle(path, shown, root), BUNDLE_TYPE
        _refuse_too_big(root, len(content), "folder")
    elif not path.is_file():
        raise Refused("No file or folder found. Give an existing path to check or share.")
    else:
        _refuse_too_big(root, path.stat().st_size, "file")
        content = path.read_bytes()
        scan_names(root, [], path.name)  # the name only: contents are not scanned (ORCH-4021, R5.2)
        macheld.refuse_if_held(root, content, path.name)  # mac.md §2.1: a file from This Mac never leaves
        if why := _left_out_why(
            root, path
        ):  # ORCH-4024: what a folder share leaves out is never shared alone
            raise Refused(left_out_words(why))
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return content, mime


def check(root: Path, path: Path) -> dict:
    """Check locally with the upload preparation path; no connection or upload is needed."""
    shown: dict = {}
    if path.is_dir() and (path / "app.toml").is_file():
        manifest = read_manifest(path)
        pack(path, root=root, name=manifest["name"], report=shown)
        kind = "app"
    else:
        _file_content(root, path, shown)
        kind = "folder" if path.is_dir() else "file"
    if kind == "app":
        shown["name"] = manifest["name"]
    return {"ok": True, "kind": kind, **shown}


def _must_be_free(root: Path, *paths) -> None:
    """Refuses now when one of the files a share writes afterwards can't be read: nothing is uploaded yet."""
    for p in paths:
        _read_to_change(p(root))


def _keep(path: Path, ident: str, value: str) -> None:
    d = _read_to_change(path)
    if d.get(ident) != value:
        d[ident] = value
        net.write_json(path, d, True)


def _drop(path: Path, ident: str) -> None:
    """After a delete the server confirmed. Best effort: a left-over entry of a file that is gone harms
    nothing, a file saved over an unread one does."""
    try:
        d = _read_to_change(path)
    except _Held:
        return
    if d.pop(ident, None) is not None:
        net.write_json(path, d, True)


def _save_token(root: Path, name: str, res: dict) -> dict:
    """After the server made or dropped an app's private link: keep that on this computer, and give the saved
    links. The change is done by now, so a file that is held never fails the call: a new link that can't be
    saved is still given, with a line that says so."""
    new = res.get("view_token")
    try:
        tokens = _read_to_change(_tokens_path(root))
    except _Held:
        if not new:
            return net.read_json(_tokens_path(root), {})
        print(
            f"The change was made, but the private link of {name} could not be saved: another program is "
            "using view-tokens.json. Keep the link shown here.",
            file=sys.stderr,
        )
        return {name: new}
    if new:
        tokens[name] = new
        net.write_json(_tokens_path(root), tokens, True)
    elif res.get("auth") is False and tokens.pop(name, None) is not None:
        net.write_json(_tokens_path(root), tokens, True)
    return tokens


def share_file(
    root: Path,
    path: Path,
    days: int | None,
    permanent: bool,
    note: str | None = None,
    replace: str | None = None,
    ticket: str | None = None,
    preview: str | None = None,
    preview_text: str | None = None,
) -> dict:
    """`preview`: None = the workspace's switch decides (on unless turned off), "off" = none for this share,
    "on", "page" or "pixelate" = asked for."""
    from orch import linkpreview, look

    note = _note(note)
    said = _preview_text(preview_text)
    if preview == "off" and said:
        raise Refused("--preview-text needs the preview. Leave out --no-preview.")
    linkpreview.check_mode(path, preview)
    if (preview not in (None, "off") or said) and not look.link_previews(root):
        raise Refused(
            "Chat previews are turned off for this workspace. The person can turn them on in Settings."
        )
    tid = _ticket_of(root, ticket, path)
    if note:  # R5.2: the note leaves inside the file header; the one scanner first, like the file itself
        secretscan.refuse_if_secret_in(root, {"text": note}, "note")
    if said:  # leaves unencrypted
        secretscan.refuse_if_secret_in(root, {"text": said}, "preview text")
    key = None
    if replace:
        _file_id(replace)
        if days is not None or permanent:
            raise Refused("A replaced file keeps its expiry. Use orch publish extend to change it.")
        k = _read_to_change(_keys_path(root)).get(replace)
        if not k:
            raise Refused(
                f"Can't replace {replace}: its key is only kept on the computer that shared it. "
                "Share the file again instead: orch publish file <path>"
            )
        key = b64u_decode(k)
    shown: dict = {}
    content, mime = _file_content(root, path, shown)
    name = path.resolve().name if path.is_dir() else path.name
    _must_be_free(root, _keys_path, _names_path, _ledger_path)  # before anything is uploaded
    if preview is None and replace:  # what was chosen for this link stays: off, the first page, a mosaic
        preview = _ledger(root, to_change=True)["files"].get(replace, {}).get("preview")
        if preview == "off" and said:  # a text was asked for: on again
            preview = "on"
    keep = preview or "on"
    try:
        linkpreview.check_mode(path, preview)
    except Refused:  # the new file is of another kind: only its kind now, the choice stays for the next one
        preview = "on"
    if replace:
        # same link key, so the link keeps working; a fresh inner key for the new content
        blob = _seal(root, content, name, mime, key, note)
        res = _upload(root, "PUT", f"/v1/files/{replace}?size={len(content)}", blob, _FILE_STOPPED)
    else:
        q = _life(days, permanent)
        blob = _seal(root, content, name, mime, None, note)
        url = "/v1/files" + (f"?{q}&" if q else "?") + f"size={len(content)}"
        res = _upload(root, "POST", url, blob, _FILE_STOPPED)
    k = b64u(blob.key)
    try:
        _keep(_keys_path(root), res["id"], k)
    except _Held as e:
        if not replace:  # a replaced link keeps its key, which is the one already saved
            # a link nobody can open again is worse than no link: the upload is taken back
            try:
                _api(root, "DELETE", f"/v1/files/{res['id']}")
            except Refused:
                raise Refused(
                    f"{e} The file was uploaded as {res['id']}, but its key could not be saved: "
                    f"stop it with orch publish delete {res['id']} and share the file again."
                ) from None
            raise Refused(f"{e} Nothing was shared.") from None
    try:  # the key is saved and the link works: the name and the record never fail the share
        _keep(_names_path(root), res["id"], name)
        # the record the Publish page lists (note and ticket stay on this computer; a replaced file keeps
        # its own)
        _remember(
            root,
            res["id"],
            name=name,
            size=res.get("size", len(content)),
            expires_at=res.get("expires_at"),
            note=note,
            ticket=tid,
            **({} if replace else {"shared_at": _now_iso()}),
            preview=keep,
        )
    except _Held:
        pass
    res["link"] = f"{res['url']}#k={k}"
    res["name"] = name
    if path.is_dir():
        res["files"], res["skipped"] = shown["files"], shown["skipped"]
    # last, and never a reason to fail: the file is shared and its link works
    if preview == "off" or not look.link_previews(root):
        res["preview"] = {"on": False}
    else:
        mode = preview if preview in linkpreview.MODES else None
        res["preview"] = linkpreview.send(root, _cfg(root), res["id"], path, content, mode, said)
    return res


RAW_HOURS = 168  # a plain link lives 7 days at most
RAW_WORDS = "Not encrypted: anyone with the link can download it, and the publish server can read it."


def plain_url(base: str, ident: str, name: str) -> str:
    """The address of a plain download link: it ends in the file's name (contracts/publish-api.md)."""
    return f"{base.rstrip('/')}/d/{ident}/{urllib.parse.quote(name, safe='')}"


def share_raw(
    root: Path, path: Path, hours: int | None, ticket: str | None = None, yes: bool = False
) -> dict:
    """ORCH-5069: one file as it is, not encrypted, behind a plain link a program can fetch (a print shop).
    Needs the right `raw` from the publish admin and `yes`: the person agreed to share
    this very file openly."""
    hours = 24 if hours is None else hours
    if not 1 <= hours <= RAW_HOURS:
        raise Refused(f"--hours must be between 1 and {RAW_HOURS}.")
    if path.is_dir():
        raise Refused("A plain link holds one file, not a folder. Share the files one by one.")
    if not path.is_file():
        raise Refused("No file found. Give the path of an existing file to share.")
    tid = _ticket_of(root, ticket, path)
    # the same checks as for an encrypted file: the name, files that are never shared, files from This Mac
    scan_names(root, [], path.name)
    if why := _left_out_why(root, path):
        raise Refused(left_out_words(why))
    if not yes:
        raise Refused(
            f"Nothing was shared. {path.name} would get a plain link for {hours} hours. "
            f"{RAW_WORDS} Ask the person first, with the name of every file, then run it again with --yes."
        )
    who = _api(root, "GET", "/v1/whoami")
    cap = who.get("raw_max_mb") if isinstance(who, dict) else None
    if not isinstance(cap, int):
        raise Refused("This publish server can't make plain links yet. Its admin has to update it first.")
    if not (who.get("rights") or {}).get("raw"):
        raise Refused(
            "Plain links are off for this workspace. The publish admin can turn on "
            "“Plain download links” for it."
        )
    if path.stat().st_size > cap * 1024 * 1024:
        raise Refused(f"The file is bigger than {cap} MB.")
    content = path.read_bytes()
    if not content:
        raise Refused("The file is empty.")
    macheld.refuse_if_held(root, content, path.name)
    name = unicodedata.normalize("NFC", path.name)
    _must_be_free(root, _names_path, _ledger_path)  # before anything is uploaded
    q = urllib.parse.urlencode({"name": name, "hours": hours})
    # the server answers after it stored the whole file: more time than a small call
    res = _upload(root, "POST", f"/v1/files/raw?{q}", _Body(content), _FILE_STOPPED, timeout=600)
    try:  # the link works without them (no key): the name and the record never fail the share
        _keep(_names_path(root), res["id"], name)
        _remember(
            root,
            res["id"],
            name=name,
            size=res.get("size", len(content)),
            expires_at=res.get("expires_at"),
            ticket=tid,
            shared_at=_now_iso(),
            raw=True,
        )
    except _Held:
        pass
    res["name"], res["link"] = name, res["url"]
    return res


def _preview_action(ident: str) -> dict:
    return {"label": "Remove preview", "action": {"op": "link.unpreview", "args": {"id": ident}}}


def _preview_text(text: str | None) -> str | None:
    from orch import linkpreview

    text = " ".join((text or "").split())
    if len(text) > linkpreview.TEXT_MAX:
        raise Refused(f"The preview text is longer than {linkpreview.TEXT_MAX} characters.")
    return text or None


def preview_off(root: Path, ident: str) -> dict:
    """Take the chat preview of one link away; the link stays and shows the private card."""
    _file_id(ident)
    _api(root, "DELETE", f"/v1/files/{ident}/preview")
    if ident in _ledger(root)["files"]:
        _remember(root, ident, preview="off")
    return {"id": ident, "name": net.read_json(_names_path(root), {}).get(ident), "preview": {"on": False}}


def extend(root: Path, ident: str, days: int) -> dict:
    """PATCH /v1/files/<id> {days}. The link stays the same; an expired file is never revived. The server
    never makes a link end sooner: `changed` is False when it ended later than that already (ORCH-6918)."""
    _file_id(ident)
    before = _ledger(root)["files"].get(ident, {}).get("expires_at")
    try:
        res = _api(root, "PATCH", f"/v1/files/{ident}", {"days": days})
    except Refused as e:
        if getattr(e, "status", None) == 410:
            raise Refused("This link has expired.") from None
        raise
    res["name"] = net.read_json(_names_path(root), {}).get(ident)
    ends = res.get("expires_at")
    res["changed"] = bool(ends) and ends != before and not _ends_after(ends, days)
    if ends:
        _remember(root, ident, expires_at=ends)
    return res


def _ends_after(ends: str, days: int) -> bool:
    """Does it end later than `days` from now? An hour is left for two clocks that differ. For a link that
    this computer's record does not know (or knows with an old date)."""
    from datetime import UTC, datetime, timedelta

    try:
        at = datetime.fromisoformat(ends.replace("Z", "+00:00"))
        return at > datetime.now(UTC) + timedelta(days=days, hours=1)
    except (ValueError, TypeError):
        return False


def _all_files(root: Path, timeout: float = 120, retry: bool = True) -> list:
    files, after = [], None
    for _ in range(1000):  # a hard stop: 100 000 files
        q = "/v1/files?limit=100" + (f"&after={after}" if after else "")
        page = _api(root, "GET", q, timeout=timeout, retry=retry)
        files += net.items(page)
        after = page.get("next") if isinstance(page, dict) else None
        if not after:
            break
    return files


def list_all(root: Path, timeout: float = 120, quick: bool = False) -> dict:
    """The shared files and apps. `quick`: one short try, and when publish gives no answer the answer is what
    this computer recorded ({"unreachable": True, "as_of": when the record was last in step with the server}),
    never an error and never a wait of many seconds."""
    try:
        files = _all_files(root, timeout, retry=not quick)
        apps = net.items(_api(root, "GET", "/v1/apps", timeout=timeout, retry=not quick))
    except Refused as e:
        if not quick or not unreachable(e):
            raise
        led = _ledger(root)
        seen = [v["shared_at"] for v in led["files"].values() if v.get("shared_at")]
        return _mark_pinned(
            root,
            {
                "files": _file_links(root, local_files(root)),
                "apps": _app_links(
                    root, [{**a, "status": None} for a in led["apps"] if not _is_past(a.get("expires_at"))]
                ),
                "unreachable": True,
                "as_of": led["synced_at"] or max(seen, default=None),
            },
        )
    keys = _link_secrets(root, _keys_path(root))
    names = net.read_json(_names_path(root), {})
    _sync_ledger(root, files, apps)
    mine = _ledger(root)["files"]
    for f in files:
        if f["id"] in keys:
            f["key"] = keys[f["id"]]
        if f["id"] in names:
            f["name"] = names[f["id"]]
        for k in ("note", "ticket", "shared_at"):
            if mine.get(f["id"], {}).get(k):
                f[k] = mine[f["id"]][k]
    return _mark_pinned(root, {"files": _file_links(root, files), "apps": _app_links(root, apps)})


def _file_links(root: Path, files: list) -> list:
    """A file whose key is on this computer gets its whole link ("link"), so it can be given again
    (ORCH-6244). A plain link (no key) gets its address, which alone opens the file. A helper run of another
    workspace gets neither that, nor the one the server's list sends, nor the plain file's id: the server,
    the id and the name make the address (ORCH-6296)."""
    from orch import service_guard

    if service_guard.visiting(root):
        for n, f in enumerate(files):
            f.pop("url", None)  # every row, whether or not it says it is plain
            if f.get("raw"):
                f["id"] = f"f_hidden{n}"  # still an id for the list and the page, of no file
        return files
    cfg = net.read_json(net.secrets_dir(root) / "publish.json", {})
    base = str(cfg.get("url") or "").rstrip("/")
    for f in files:
        if base and f.get("raw") and f.get("name"):
            f["link"] = plain_url(base, f["id"], f["name"])
        elif base and f.get("key"):
            f["link"] = f"{base}/f/{f['id']}#k={f['key']}"
    return files


def _app_links(root: Path, apps: list) -> list:
    """An app that needs its private link gets it ("link", with the view token saved on this computer). An
    open private-network app gets its stable address (ORCH-2638): phones and scripts reach it there, the
    plain one only redirects a page visit."""
    tokens = _link_secrets(root, _tokens_path(root))
    for a in apps:
        if a.get("stable_url"):
            a["link"] = a["stable_url"]
        elif (
            ("auth" in a and a["auth"] or "auth" not in a and not a.get("public"))
            and a.get("url")
            and a["name"] in tokens
        ):
            a["link"] = f"{a['url']}/?token={tokens[a['name']]}"
    return apps


def _plain(text: str, limit: int = 200) -> str:
    """Text for a view block: no < or >, 1-200 characters."""
    t = " ".join(str(text).replace("<", "").replace(">", "").split())[:limit]
    return t or "(unnamed)"


def ends(iso) -> tuple[str, bool]:
    """('Ends in 7 days', False): when a link stops working, in plain words. A link ending within a day is
    ('Ends today' | 'Ends tomorrow', True) so the page can mark it. No end date: it stays until deleted."""
    import datetime as dt

    if not iso:
        return "Kept until you delete it", False
    try:
        t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return "Ends later", False
    t = t if t.tzinfo else t.replace(tzinfo=dt.UTC)
    left = (t - dt.datetime.now(dt.UTC)).total_seconds()
    if left <= 0:
        return "Ended", False
    if left <= 86400:
        same_day = t.astimezone().date() == dt.datetime.now().astimezone().date()
        return ("Ends today" if same_day else "Ends tomorrow"), True
    days = -(-int(left) // 86400)
    return f"Ends in {days} days", False


def _ticket_label(root: Path, tid) -> str | None:
    """'MAR-1 Spring campaign landing page' for the ticket a file was shared on; None when it is gone."""
    from orch import tickets

    if not isinstance(tid, str):
        return None
    try:
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001 - a deleted or unreadable ticket: the row simply has no ticket
        return None
    return _plain(f"{t.get('key') or ''} {t.get('title') or ''}".strip() or tid)


CANT_REACH = "Publish can't be reached. People may not be able to open your links until it is back."
LINK_NOTE_WORDS = "Stop sharing to close the link. Your original file stays."


def view(root: Path) -> dict:
    """`orch publish view --json` (addon-view.schema.json): read-only, links without any key.
    One compact row per shared file: name and your note, the ticket, when it ends, and fixed ops on its id.
    When publish gives no answer the rows come from the workspace's local record, at once, with a notice."""
    import datetime as dt

    stamp = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        net.load_service(root, "publish")
    except Refused:  # no publish server yet: nothing is shared, which is an empty page, not an error
        return {
            "schema": "orch.addon-view/1",
            "generated_at": stamp,
            # the dashboard draws the paste box for this button (op link.connect: `publish connect --paste`)
            "header": {
                "status": {"label": "Not connected yet", "tone": "neutral"},
                "button": {"label": "Connect", "action": {"op": "link.connect"}},
            },
            "blocks": [
                {
                    "type": "list",
                    "title": "Shared now",
                    "compact": True,
                    "items": [],
                    "more": 0,
                    "empty": {
                        "title": "Publish isn't connected yet",
                        "text": (
                            "Your admin gives you a short text. Paste it here to connect, then share a file."
                        ),
                    },
                }
            ],
        }
    r = list_all(root, VIEW_TIMEOUT, quick=True)
    down = r.get("unreachable") is True
    marks = _pinned_ids(root)
    shown = [f for f in r["files"] if FILE_ID_RE.match(str(f.get("id")))]
    newest: dict = {}
    for f in shown:  # the same name shared twice: the older rows say so
        n = f.get("name")
        if f.get("shared_at") and f["shared_at"] > newest.get(n, ""):
            newest[n] = f["shared_at"]
    rows = []  # (group facts, item): every file and app once
    for f in shown:
        end, soon = ends(f.get("expires_at"))
        note = _plain(f["note"]) if f.get("note") else None
        older = f.get("shared_at") and newest.get(f.get("name")) not in (None, f["shared_at"])
        ticket = _ticket_label(root, f.get("ticket"))
        about = (
            f"“{note}”"
            if note
            else (f"Shared {net.when(f['shared_at'])}, an older copy" if older else "No note")
        )
        pinned = ("file", f["id"]) in marks
        plain = f.get("raw") is True
        if plain and not note:
            about = "Plain link"
        detail = (
            [{"label": "Who can open it", "value": "Anyone with the link, not encrypted"}]
            if plain
            else [{"label": "Note", "value": f"“{note}”" if note else "No note"}]
        )
        if ticket:
            detail.append({"label": "Ticket", "value": ticket})
        if f.get("shared_at"):
            detail.append({"label": "Shared", "value": _plain(_cap(net.when(f["shared_at"])))})
        detail.append({"label": "End", "value": end})
        if f.get("preview"):
            detail.append({"label": "Preview in chats", "value": "On"})
        rows.append(
            (
                {"pin": marks.get(("file", f["id"])), "at": f.get("shared_at"), "ends": f.get("expires_at")},
                {
                    "title": _plain(f.get("name") or "(unnamed file)"),
                    "subtitle": _plain(" · ".join(x for x in (about, ticket) if x)),
                    "meta": [] if soon else [_short_end(end)],
                    **({"chips": [{"label": end, "tone": "warn"}]} if soon else {}),
                    "tag": "file",
                    "icon": "file",
                    "when": {"at": _utc(f.get("shared_at")), "ends": _utc(f.get("expires_at"))},
                    "detail": detail,
                    "actions": [
                        {"label": "Copy link", "action": {"op": "link.copy", "args": {"id": f["id"]}}},
                        # the end of a plain link is fixed (ORCH-5069)
                        *(
                            []
                            if plain
                            else [
                                {"label": "Extend", "action": {"op": "link.extend", "args": {"id": f["id"]}}}
                            ]
                        ),
                        _pin_action("link", "id", f["id"], pinned),
                        *([_preview_action(f["id"])] if f.get("preview") else []),
                        {
                            "label": "Stop sharing",
                            "tone": "bad",
                            "action": {"op": "link.stop", "args": {"id": f["id"]}},
                        },
                    ],
                },
            )
        )
    for a in r["apps"]:
        if not isinstance(a, dict) or not NAME_RE.match(str(a.get("name", ""))):
            continue
        end, soon = ends(a.get("expires_at"))
        when = f"Published {net.when(a['updated_at'])}" if a.get("updated_at") else None
        access = _app_access(a)
        anyone = access.startswith("Anyone")
        pinned = ("app", a["name"]) in marks
        # Copy link and Settings act on the app's name; the link itself (with its key) never enters the view.
        # Open is a page op too: no plain link in a row action (ORCH-2465); the page opens it with its key
        # the first action is the row's button: Open for a running app, else Copy link
        acts = [{"label": "Copy link", "action": {"op": "app.copy", "args": {"name": a["name"]}}}]
        if a.get("status") == "running":
            acts.insert(0, {"label": "Open", "action": {"op": "app.open", "args": {"name": a["name"]}}})
        acts += [
            {"label": "Settings", "action": {"op": "app.settings", "args": {"name": a["name"]}}},
            _pin_action("app", "name", a["name"], pinned),
        ]
        chips = ([{"label": access, "tone": "warn"}] if anyone else []) + (
            [{"label": end, "tone": "warn"}] if soon else []
        )
        detail = [{"label": "Kind", "value": _app_stack(a) or "App"}]
        if a.get("updated_at"):
            detail.append({"label": "Published", "value": _plain(_cap(net.when(a["updated_at"])))})
        detail += [
            {"label": "State", "value": _app_state(a)},
            {"label": "Who can open it", "value": access},
            {"label": "End", "value": end},
        ]
        rows.append(
            (
                {
                    "pin": marks.get(("app", a["name"])),
                    "at": a.get("updated_at"),
                    "ends": a.get("expires_at"),
                },
                {
                    "title": _plain(a["name"]),
                    # the state first: it is what a person looks for in an app row
                    "subtitle": _plain(
                        " · ".join(
                            x
                            for x in (
                                _app_state(a).split(",")[0],
                                _app_stack(a),
                                when,
                                None if anyone else access,
                            )
                            if x
                        )
                    ),
                    "meta": [] if soon else [_short_end(end)],
                    **({"chips": chips} if chips else {}),
                    "tag": "app",
                    "icon": "globe",
                    "when": {"at": _utc(a.get("updated_at")), "ends": _utc(a.get("expires_at"))},
                    "detail": detail,
                    "actions": acts,
                },
            )
        )
    blocks = _fit(_groups(rows, down, r.get("as_of")))
    blocks.append(
        {
            "type": "footnote",
            "text": LINK_NOTE_WORDS,
            "link": {"label": "Publish settings", "to": "app:settings/addons"},
        }
    )
    out = {
        "schema": "orch.addon-view/1",
        "generated_at": stamp,
        "header": {"button": {"label": "Share a file", "action": {"op": "link.share"}}},
        "blocks": blocks,
    }
    if rows:
        out["find"] = {
            "placeholder": "Find by name, note or ticket",
            "filters": [{"label": "Files", "tag": "file"}, {"label": "Apps", "tag": "app"}],
        }
    if down:
        out["notice"] = CANT_REACH
        out["notice_tone"] = "warn"
        out["button"] = {"label": "Try again", "action": {"op": "addon.refresh"}}
    return out


SOON_DAYS = 3  # "Ending soon": ends within this many days
WEEK_DAYS = 7  # "Shared this week": shared or published within this many days
GROUP_ROWS = 6  # rows a group shows before "Show all"
PAGE = 50  # items in one list block (the contract's limit); a longer group is several blocks of one title


VIEW_BUDGET = 200 * 1024  # bytes of compact JSON; the dashboard refuses a view over 256 KB


def _fit(blocks: list) -> list:
    """Keep the view under VIEW_BUDGET whatever the mix: the oldest rows leave first, from Everything else,
    then Shared this week, then Ending soon, and Pinned only as the last resort. A group that lost rows
    says how many more on its last page (`orch publish list` has them all)."""

    def size() -> int:
        return len(json.dumps(blocks, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    for title in ("Everything else", "Shared this week", "Ending soon", "Pinned"):
        pages = [b for b in blocks if b.get("type") == "list" and b.get("title") == title]
        left_out = 0
        while pages and pages[-1]["items"] and size() > VIEW_BUDGET:
            last = pages[-1]
            cut = max(1, len(last["items"]) // 4)
            del last["items"][-cut:]
            left_out += cut
            if (
                not last["items"] and len(pages) > 1
            ):  # an emptied later page goes; the first keeps the heading
                blocks.remove(last)
                pages.pop()
        if left_out:
            pages[-1]["more"] = left_out
        if size() <= VIEW_BUDGET:
            break
    return blocks


def _utc(iso) -> str | None:
    """A time for the page's sort: '2026-12-08T10:00:00Z' (the contract's form), else None."""
    import datetime as dt

    try:
        t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    t = t if t.tzinfo else t.replace(tzinfo=dt.UTC)
    return t.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cap(text: str) -> str:
    """'today 18:02' -> 'Today 18:02'; 'Sun 29 Nov' stays as it is (str.capitalize would write 'nov')."""
    return text[:1].upper() + text[1:]


def _short_end(end: str) -> str:
    """The end in a row is short ("Kept"); the menu says it in full."""
    return "Kept" if end == "Kept until you delete it" else end


def _pin_action(kind: str, key: str, ident: str, pinned: bool) -> dict:
    verb = "unpin" if pinned else "pin"
    return {"label": "Unpin" if pinned else "Pin", "action": {"op": f"{kind}.{verb}", "args": {key: ident}}}


def _left_s(iso) -> float | None:
    import datetime as dt

    try:
        t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    t = t if t.tzinfo else t.replace(tzinfo=dt.UTC)
    return (t - dt.datetime.now(dt.UTC)).total_seconds()


def _groups(rows: list, down: bool, as_of) -> list:
    """Draft C (owner's pick, ORCH-3484): Pinned, Ending soon, Shared this week, Everything else. Every item
    stands in the first group that fits, once. A group longer than one block is several blocks of one title
    (its pages); the page joins them, folds them after GROUP_ROWS and searches all of them."""
    pinned, soon, week, rest = [], [], [], []
    for g, item in rows:
        left_end, left_at = _left_s(g["ends"]) if g["ends"] else None, _left_s(g["at"]) if g["at"] else None
        if g["pin"] is not None:
            pinned.append((g, item))
        elif left_end is not None and 0 < left_end <= SOON_DAYS * 86400:
            soon.append((g, item))
        elif left_at is not None and -left_at <= WEEK_DAYS * 86400:
            week.append((g, item))
        else:
            rest.append((g, item))
    pinned.sort(key=lambda x: x[0]["pin"])  # pin order: a new pin goes last, rows never jump
    soon.sort(key=lambda x: (x[0]["ends"] or "", x[1]["title"]))
    for grp in (week, rest):
        grp.sort(key=lambda x: (x[0]["at"] or "", x[1]["title"]), reverse=True)  # newest first
    groups = [
        ("Pinned", pinned, None, GROUP_ROWS),
        ("Ending soon", soon, "in the next 3 days", GROUP_ROWS),
        ("Shared this week", week, None, GROUP_ROWS),
        ("Everything else", rest, None, 0),
    ]
    blocks: list = []
    for title, grp, hint, fold in groups:
        items = [i for _, i in grp]
        if not items and title == "Pinned" and rows:  # where pins will go, said once in one quiet line
            blocks.append(
                {
                    "type": "list",
                    "title": title,
                    "compact": True,
                    "menu": True,
                    "items": [],
                    "empty": {
                        "title": "Nothing pinned yet",
                        "text": "Pin what you open often and it stays here",
                    },
                }
            )
            continue
        if not items:
            continue
        for at in range(0, len(items), PAGE):
            page = {
                "type": "list",
                "title": title,
                "compact": True,
                "menu": True,
                "items": items[at : at + PAGE],
            }
            if at == 0:
                page["count"] = len(items)
                if hint:
                    page["meta"] = hint
                if len(items) > fold + 1:
                    page["fold"] = fold
                if title == "Everything else":
                    page["sort"] = True
            blocks.append(page)
    if down:
        as_of_text = f"As of {net.when(as_of)}" if as_of else "From this workspace's record"
        if blocks:
            blocks[0]["meta"] = as_of_text
    if not blocks:
        blocks.append(
            {
                "type": "list",
                "title": "Shared",
                "compact": True,
                "items": [],
                **({"meta": as_of_text} if down else {}),
                "empty": {
                    "title": "Nothing recorded on this computer",
                    "text": (
                        "orch can only list what it knows when publish can't be reached. "
                        "Try again in a few minutes."
                    ),
                }
                if down
                else {"title": "No shared links", "text": "Share a file to create a private link."},
            }
        )
    return blocks


def delete(root: Path, ident: str) -> str:
    if ident.startswith("f_"):
        _api(root, "DELETE", f"/v1/files/{ident}")
        _drop(_keys_path(root), ident)
        _drop(_names_path(root), ident)
        try:
            _forget(root, ident)
        except _Held:
            pass  # the next list takes it out of the record
        _unpin_gone(root, "file", ident)
        return "file"
    _app_name(ident)
    _api(root, "DELETE", f"/v1/apps/{ident}")
    _unpin_gone(root, "app", ident)
    return "app"


def _unpin_gone(root: Path, kind: str, ident: str) -> None:
    """A delete the server confirmed is the one time a pin goes by itself."""
    try:
        rows = pins(root, to_change=True)
    except _Held:
        return  # the pin of something that is gone stays; the page does not show it
    keep = [p for p in rows if not (p["kind"] == kind and p["id"] == ident)]
    if len(keep) != len(rows):
        net.write_json(_pins_path(root), {"pins": keep}, True)
        _pins_changed(root)


def _pins_changed(root: Path) -> None:
    """ORCH-3542: the phones' Start tab gets the new list (nothing while the relay is off; never fails)."""
    from orch import phone_pins

    phone_pins.push(root)


def _app_name(name: str, new: bool = False) -> str:
    if not (DEPLOY_NAME_RE if new else NAME_RE).match(name):
        raise Refused(
            "An app name has 2 to 40 lowercase letters, digits or dashes"
            + (", and starts and ends with a letter or digit." if new else ".")
        )
    return name


def app_settings(
    root: Path,
    name: str,
    reach: str | None = None,
    auth: bool | None = None,
    days: int | None = None,
    permanent: bool = False,
    new_token: bool = False,
) -> dict:
    """Change a deployed app's settings without a new upload (PATCH /v1/apps/<name>). A new private link the
    server returns is saved on this computer, like a deploy's; an app opened up forgets its saved link."""
    _app_name(name)
    q = [
        x
        for x in (
            f"reach={reach}" if reach in ("public", "private") else "",
            {True: "auth=1", False: "auth=0"}.get(auth, ""),
            "new_token=1" if new_token else "",
            _life(days, permanent),
        )
        if x
    ]
    if not q:
        raise Refused(
            "Say what to change: --public/--private, --auth/--no-auth, --days/--permanent or --new-token."
        )
    _must_be_free(root, _tokens_path)  # before the server makes a link that could not be saved
    try:
        res = _api(root, "PATCH", f"/v1/apps/{name}?{'&'.join(q)}")
    except Refused as e:
        if getattr(e, "status", 0) == 405:  # an older server: the call is not there yet
            raise Refused(
                "Your publish server can't change app settings yet. Ask your admin to update it."
            ) from None
        raise
    _save_token(root, name, res)
    new = res.pop("view_token", None)
    _app_links(root, [res])
    if new and res.get("url") and not res.get("stable_url"):  # also when it could not be saved
        res["link"] = f"{res['url']}/?token={new}"
    res["link"] = res.get("link") or res.get("url")
    return res


def app_action(root: Path, name: str, action: str) -> dict:
    return _api(root, "POST", f"/v1/apps/{_app_name(name)}/{action}")


# ---- an app's own domain (ORCH-3268 server, ORCH-3269 client) ------------------------------------------
# One domain per public app, next to its default link (which stays). The server answers with the DNS entries
# to make and checks them; `domain.status` is waiting until they are right, then ready.

# a host name; its last label holds a letter (digits only would be an address), as the server checks
DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?=[a-z0-9-]*[a-z])[a-z0-9-]{2,63}$"
)
_DOMAIN_OLD = "Your publish server can't give apps their own domain yet. Ask your admin to update it."


def _domain_call(root: Path, method: str, path: str, body=None):
    try:
        return _api(root, method, path, body)
    except Refused as e:
        if getattr(e, "status", 0) == 405:  # an older server: the call is not there yet
            raise Refused(_DOMAIN_OLD) from None
        raise


def domain_of(root: Path, name: str) -> dict:
    """The app as the server lists it, with its `domain` (null: none)."""
    _app_name(name)
    for a in net.items(_api(root, "GET", "/v1/apps")):
        if a.get("name") == name:
            if "domain" not in a:
                raise Refused(_DOMAIN_OLD)
            return a
    raise Refused(f"There is no app called {name}. See your apps with: orch publish list")


def domain_set(root: Path, name: str, domain: str) -> dict:
    """Give the app its own domain (PUT /v1/apps/<name>/domain); a new one replaces the old. The answer is the
    app with `domain.records`, the DNS entries to make, and `domain.status`."""
    _app_name(name)
    host = domain.strip().lower().rstrip(".")
    if "://" in host or "/" in host or not DOMAIN_RE.match(host):
        raise Refused(
            "Write the domain as a name like travel.example.com: letters, digits, dots and hyphens only, "
            "no https:// and no path."
        )
    return _domain_call(root, "PUT", f"/v1/apps/{name}/domain", {"domain": host})


def domain_check(root: Path, name: str) -> dict:
    """Look the app's domain up again (POST /v1/apps/<name>/domain/check)."""
    return _domain_call(root, "POST", f"/v1/apps/{_app_name(name)}/domain/check")


def domain_remove(root: Path, name: str) -> None:
    """Take the app's own domain away; the default link stays."""
    _domain_call(root, "DELETE", f"/v1/apps/{_app_name(name)}/domain")


_WILDCARD_NOTE = (
    "\nAdd the A entry for the name itself, even if you already have a wildcard (*) entry: "
    "once the TXT entry exists, the wildcard no longer covers the name."
)


def domain_text(app: dict) -> str:
    """What `orch publish domain` prints: the state, the DNS entries while it waits, the next step."""
    name, d = app.get("name", ""), app.get("domain")
    if not d:
        return (
            f"{name} has no own domain; its default link is {app.get('url', '')}.\n"
            f"Give it one with: orch publish domain {name} <your domain>"
        )
    if d.get("status") == "ready":
        return (
            f"{d['host']} works: {d.get('url') or 'https://' + d['host']} (the default link stays).\n"
            "Keep its TXT entry: the server looks it up again now and then."
        )
    if app.get("reach") == "private":
        # an app on the private network answers nothing on its own domain. Its DNS entries are right already:
        # say why, never ask for the entries again (ORCH-5325)
        why = (
            _plain(str(d["problem"]), 400)
            if d.get("problem")
            else (f"{name} is on the private network now, so nothing answers on its own domain.")
        )
        return (
            f"{d['host']} does not work right now.\n{why}\n"
            f"Make the app public again: orch publish settings {name} --public\n"
            f"Or remove the domain: orch publish domain {name} --remove"
        )
    lines = [f"{d['host']} is waiting for its DNS entries."]
    if d.get("problem"):
        lines.append(_plain(str(d["problem"]), 400))
    recs = [r for r in d.get("records") or [] if isinstance(r, dict)]
    if recs:
        lines.append("Make these at the place where you bought the domain:")
        lines += [f"  {r.get('type', '')}  {r.get('name', '')}  {r.get('value', '')}" for r in recs]
    lines.append("A new entry can take up to an hour to show." + _WILDCARD_NOTE)
    return "\n".join(lines)


# ---- an app's own variables (ORCH-2484) ------------------------------------------------------------
# API keys, tokens and settings for an app. Values are secrets: they go to the server in the request body
# only, never on a command line, in an answer, a log or --json output. Names may be shown.

ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
ENV_ON_ARGV = (
    "Never put a value on the command line (it lands in the shell history). Type it when asked, pipe it "
    "in (orch publish env set <app> NAME < file) or read a .env file with --from."
)


def _env_name(n: str) -> str:
    if "=" in n:
        raise Refused(ENV_ON_ARGV)
    if not ENV_NAME_RE.match(n):
        raise Refused(
            f"{n!r} is not a variable name: 1 to 64 characters A-Z, 0-9 and _, not starting with a digit."
        )
    return n


def _dotenv_value(raw: str) -> str | None:
    """The value part of a .env line; None when its quotes are broken (the caller names the line only)."""
    v = raw.strip()
    if v[:1] in ("'", '"'):
        q, out, i = v[0], [], 1
        while i < len(v) and v[i] != q:
            if q == '"' and v[i] == "\\" and i + 1 < len(v):
                n = v[i + 1]
                out.append({"n": "\n", "r": "\r", "t": "\t"}.get(n, n))
                i += 2
                continue
            out.append(v[i])
            i += 1
        rest = v[i + 1 :].strip()
        if i >= len(v) or (rest and not rest.startswith("#")):
            return None
        return "".join(out)
    # unquoted: a ` #` starts a comment
    return re.split(r"\s+#", v, maxsplit=1)[0].strip()


def parse_dotenv(text: str) -> dict[str, str]:
    """NAME=value lines of a .env file: blank lines and # comments skipped, an `export ` prefix allowed,
    '...' kept as written, "..." with \\n \\" \\\\ escapes. Nothing is expanded or run. A bad line is refused
    by its number only (it may hold a value)."""
    out: dict[str, str] = {}
    for no, line in enumerate(text.splitlines(), 1):
        t = line.strip()
        if not t or t.startswith("#"):
            continue
        if t.startswith("export "):
            t = t[len("export ") :].lstrip()
        name, eq, raw = t.partition("=")
        name = name.strip()
        value = _dotenv_value(raw) if eq and ENV_NAME_RE.match(name) else None
        if value is None:
            raise Refused(f"Line {no} of the .env file is not NAME=value (or its quotes do not close).")
        out[name] = value
    return out


def env_list(root: Path, app: str) -> dict:
    return _api(root, "GET", f"/v1/apps/{_app_name(app)}/env")


def env_change(
    root: Path, app: str, set_: dict[str, str] | None = None, unset: list[str] | None = None
) -> dict:
    for k, v in (set_ or {}).items():
        if "\n" in v or "\r" in v:
            raise Refused(f"The value of {k} has a line break: give it as one line (base64 a PEM key first).")
    body = {
        "set": {_env_name(k): v for k, v in (set_ or {}).items()},
        "unset": [_env_name(n) for n in unset or []],
    }
    if not body["set"] and not body["unset"]:
        raise Refused("Name at least one variable.")
    return _api(root, "PATCH", f"/v1/apps/{_app_name(app)}/env", body)


def env_values(names: list[str], from_file: str | None, stdin, ask, root: Path | None) -> dict[str, str]:
    """The values for `orch publish env set`: from a .env file (only the named ones when names are given),
    else one piped value for one name, else asked for each name without echo (`ask(prompt)`)."""
    for n in names:
        _env_name(n)
    if from_file:
        p = Path(from_file)
        if not p.is_file():
            raise Refused(f"{from_file} is not a file.")
        raw = p.read_bytes()
        macheld.refuse_if_held(root, raw, p.name)  # mac.md §2.1: checked before its values are taken out
        vals = parse_dotenv(raw.decode("utf-8-sig"))  # Windows PowerShell 5 writes a byte order mark first
        if names:
            missing = [n for n in names if n not in vals]
            if missing:
                raise Refused(f"{from_file} has no {', '.join(missing)}.")
            vals = {n: vals[n] for n in names}
        if not vals:
            raise Refused(f"{from_file} has no NAME=value lines.")
        return vals
    if not names:
        raise Refused("Name the variable: orch publish env set <app> NAME (or --from .env).")
    if not term.is_terminal(stdin):
        if len(names) != 1:
            raise Refused("A piped value is for one variable: set them one by one, or use --from .env.")
        pipe = getattr(stdin, "buffer", None)  # the bytes as piped: the hold is by exact bytes (mac.md §2.1)
        raw = pipe.read() if pipe is not None else stdin.read().encode("utf-8")
        macheld.refuse_if_held(root, raw, names[0])
        v = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")  # as a text read does
        return {names[0]: v[:-1] if v.endswith("\n") else v}
    return {n: ask(f"Value for {n} (not shown): ") for n in names}


# ---- apps ---------------------------------------------------------------------------------------


def read_manifest(folder: Path) -> dict:
    mf = folder / "app.toml"
    if not mf.is_file():
        raise Refused(f"{folder} has no app.toml (see app.toml.md).")
    try:
        m = tomllib.loads(mf.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise Refused(f"app.toml is not valid: {e}") from None
    _app_name(str(m.get("name", "")), new=True)
    stack = m.get("stack")
    if stack not in ("static", "python", "node", "docker"):
        raise Refused("app.toml needs stack = static, python, node or docker.")
    if stack == "static" and (m.get("start") or m.get("health")):
        raise Refused("A static app has no start or health.")
    if stack == "docker":
        if not m.get("health"):
            raise Refused("A docker app needs health in app.toml.")
        if not (folder / "Dockerfile").is_file():
            raise Refused("A docker app needs a Dockerfile at the top of its folder.")
    elif stack != "static" and not (m.get("start") and m.get("health")):
        raise Refused(f"A {stack} app needs start and health in app.toml.")
    if m.get("store", "none") not in ("none", "json", "markdown", "sqlite"):
        raise Refused("store must be none, json, markdown or sqlite.")
    return m


def _set_line(text: str, key: str, value: str) -> str:
    """Replace the `key = ...` line of a manifest, else add one."""
    line = f"{key} = {value}"
    if re.search(rf"(?m)^{key}\s*=", text):
        return re.sub(rf"(?m)^{key}\s*=.*$", line, text)
    return text.rstrip("\n") + "\n" + line + "\n"


def _override(text: str, reach: str | None, auth: bool | None) -> str:
    if reach is not None:
        text = _set_line(text, "reach", f'"{reach}"')
    if auth is not None:
        # the server refuses `public` together with `auth`: the older line goes
        text = re.sub(r"(?m)^public\s*=.*\n?", "", text)
        text = _set_line(text, "auth", "true" if auth else "false")
    return text


# ORCH-6708: an app runs in a browser sandbox without its own origin (#614), so these throw or stay empty
_BROWSER_STORAGE = re.compile(rb"\b(?:localStorage|sessionStorage|indexedDB)\b|\bdocument\.cookie\b")
_PAGE_CODE = (".html", ".htm", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte")


def app_storage(files: list[str]) -> str:
    """The warning for app pages that use browser storage, "" when none. A warning, never a refusal."""
    if not files:
        return ""
    more = f" and {len(files) - 5} more" if len(files) > 5 else ""
    return (
        f"\nWarning, these files mention browser storage: {', '.join(files[:5])}{more}\n"
        "localStorage, sessionStorage, IndexedDB and cookies throw or stay empty in a published app. "
        "Keep saves on the app's server."
    )


def pack(
    folder: Path,
    reach: str | None = None,
    auth: bool | None = None,
    root: Path | None = None,
    name: str | None = None,
    report: dict | None = None,
) -> bytes:
    """tar.gz of the folder. `reach` ("public" | "private") and `auth` override app.toml (None keeps it).
    `name`: the app name, scanned with the paths inside (the contents are not: ORCH-4021).
    `report` gets "skipped": the secret-looking files left out, as bundle() reports them (ORCH-5479), and
    each secrets folder, by its name with a `/`."""
    if (folder / ".orch").exists():
        raise Refused("This folder is the workspace root. Publish an app folder inside it.")
    _refuse_whole_copy(root, folder)
    if why := _left_out_place(root, (folder.absolute(), folder.resolve())):  # ORCH-6258: as bundle()
        raise Refused(left_out_words(why))
    buf = io.BytesIO()
    scanned: list[str] = []
    skipped: list[str] = []
    stored: list[str] = []
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for dirpath, dirs, files in os.walk(folder):
            for d in dirs:  # ORCH-6478: a secrets/ folder stays here as for a folder share, and is named
                p = Path(dirpath) / d
                if d.lower() in SECRET_DIRS and not p.is_symlink() and any(p.iterdir()):
                    skipped.append(p.relative_to(folder).as_posix() + "/")
            dirs[:] = sorted(d for d in dirs if not _left_out_dir(d))
            for f in sorted(files):
                p = Path(dirpath) / f
                rel = p.relative_to(folder).as_posix()
                if p.is_symlink() or f in SKIP_DIRS or f.startswith(".") or not p.is_file():
                    continue
                if SECRET_NAMES.match(f):  # key files stay out of an app, as of a folder (ORCH-4021, R5.2)
                    skipped.append(rel)
                    continue
                raw = p.read_bytes()
                # mac.md §2.1: a file from This Mac never leaves. Checked on the bytes as they are on disk,
                # before an override changes the manifest (security review ORCH-4688)
                macheld.refuse_if_held(root, raw, rel)
                if rel.lower().endswith(_PAGE_CODE) and _BROWSER_STORAGE.search(raw):
                    stored.append(rel)
                if rel == "app.toml" and (reach is not None or auth is not None):
                    text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")  # as read_text does
                    raw = _override(text, reach, auth).encode("utf-8")
                    info = tarfile.TarInfo(rel)
                else:
                    info = tar.gettarinfo(str(p), arcname=rel)
                info.size = len(raw)
                # R5.2: nothing about this computer's account travels in the archive (tar keeps the owner's
                # login name, group and ids by default); the server gives the files its own owner anyway
                info.uname = info.gname = ""
                info.uid = info.gid = 0
                scanned.append(rel)
                tar.addfile(info, io.BytesIO(raw))
    scan_names(root, scanned, name, "app")  # the names only: contents are not scanned (ORCH-4021, R5.2)
    if report is not None:
        report["skipped"] = sorted(_shown_skipped(root, r) for r in skipped)
        if stored:
            report["browser_storage"] = sorted(stored)
    data = buf.getvalue()
    if len(data) > MAX_APP:
        raise Refused("The app folder is bigger than 100 MB.")
    return data


def app_left_out(skipped: list[str], app: str = "<app>") -> str:
    """The lines for an app's left-out files with the next step, "" when none (ORCH-5479): the app runs on
    the server without them, so a code file named secrets.py must be renamed and a key set on the server."""
    if not skipped:
        return ""
    return (
        f"\nLeft out (look like secrets): {', '.join(skipped)}\n"
        "The app runs without them. If one is code the app needs, rename it (for example secrets.py to "
        f"app_secrets.py) and deploy again. Set a key or token with: orch publish env set {app} NAME"
    )


def manifest_auth(m: dict) -> bool:
    """auth of a manifest: `auth`, else the older `public` (public = no auth), else true."""
    if "auth" in m:
        return bool(m["auth"])
    return not m["public"] if "public" in m else True


def _app_state(a: dict) -> str:
    # the server stops an idle app and starts it on the next visit: "running" but not awake
    if a.get("status") is None:  # publish gave no answer: this computer's record knows the app, not its state
        return "State unknown right now"
    if a.get("status") == "running" and a.get("awake") is False:
        return "Sleeping, starts on the next visit"
    return {"running": "Running", "stopped": "Stopped", "failed": "Failed"}.get(
        str(a.get("status")), "Not running"
    )


def _app_stack(a: dict) -> str | None:
    s = a.get("stack")
    return s.capitalize() + " app" if isinstance(s, str) and re.fullmatch(r"[a-z]{2,20}", s) else None


def _app_access(a: dict) -> str:
    """Who can open an app, in plain words (the reach and the link are one answer, not two)."""
    private = a.get("reach") == "private"
    auth = bool(a["auth"]) if "auth" in a else not a.get("public", False)
    if private:
        return "People on your private network" + (" with the link" if auth else "")
    return "Anyone with the link" if auth else "Anyone"


def describe(a: dict) -> str:
    """Plain words for an app: where it can be reached and whether it needs the link.

    An older server sends only `public`: that means reach public, auth = not public."""
    private = a.get("reach") == "private"
    auth = bool(a["auth"]) if "auth" in a else not a.get("public", False)
    return f"{'private network' if private else 'public'}, {'needs link' if auth else 'open'}"


# An app deploy is answered when the app is up. The server may build for 300 s, test for 120 s and wait 20 s
# for the health check (publish/src/config.rs), after the upload (ORCH-6137).
APP_WAIT = 900
# The server takes one app deploy of a workspace at a time, so the helpers of this computer take turns too. A
# name no app can have (`deploy:<app>` stays the lock of one app, which a helper may hold over several steps).
APPS_TURN = "publish:apps"


def _send_app(root: Path, path: str, bundle: bytes) -> dict:
    busy = "Another app deploy of this workspace is still running. Try again when it is done."
    with locks.during(root, APPS_TURN, say=lambda line: print(line, file=sys.stderr, flush=True), busy=busy):
        stopped = (
            "Publish stopped taking the app before all of it was sent. It may still be busy with another "
            "app deploy of this workspace: try again in a few minutes."
        )
        try:
            return _upload(root, "PUT", path, _Body(bundle), stopped, timeout=APP_WAIT)
        except Refused as e:
            if not getattr(e, "timed_out", False):
                raise
            err = Refused(
                "The app was sent, but publish did not answer in time. It may still be setting it up: "
                "look at the list of apps (orch publish list) in a few minutes, before you publish it "
                "again."
            )
            err.status = None
            raise err from None


def deploy(
    root: Path,
    folder: Path,
    days: int | None,
    permanent: bool,
    reach: str | None,
    auth: bool | None,
    new_token: bool,
) -> dict:
    m = read_manifest(folder)
    q = [x for x in (_life(days, permanent), "new_token=1" if new_token else "") if x]
    # helpers take turns per app (ORCH-4723). app.toml is read again once it is this helper's turn: another
    # helper may have changed it during the wait, and the answer must say who can open the app that went up
    shown: dict = {}
    with locks.during(root, f"deploy:{m['name']}", say=lambda line: print(line, file=sys.stderr, flush=True)):
        name, m = m["name"], read_manifest(folder)
        if m["name"] != name:
            raise Refused(
                f"The app's name changed from {name} to {m['name']} while waiting. Deploy it again."
            )
        _must_be_free(root, _tokens_path)  # before the server makes a link that could not be saved
        res = _send_app(
            root,
            f"/v1/apps/{m['name']}" + (f"?{'&'.join(q)}" if q else ""),
            pack(folder, reach, auth, root, m["name"], shown),
        )
    res["skipped"] = shown["skipped"]  # the files that stayed behind are named, never silent (ORCH-5479)
    if "browser_storage" in shown:
        res["browser_storage"] = shown["browser_storage"]
    needs_link = auth if auth is not None else manifest_auth(m)
    res.setdefault("reach", reach or m.get("reach", "public"))
    res["auth"] = needs_link
    tokens = _save_token(root, m["name"], {**res, "auth": None})  # a deploy never forgets a saved link
    _remember_app(root, {**res, "name": res.get("name") or m["name"]})
    if not needs_link:
        res["link"] = res.get("stable_url") or res["url"]
    elif tokens.get(m["name"]):
        res["link"] = f"{res['url']}/?token={tokens[m['name']]}"
        res["view_token"] = tokens[m["name"]]
    else:
        res["link"] = res["url"]
    return res
