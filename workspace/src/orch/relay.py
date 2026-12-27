"""orch relay client: inbox, send, allow, refresh, webhooks (contracts/relay-api.md, local-files.md)."""

from __future__ import annotations

import base64
import binascii
import contextlib
import contextvars
import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import time
import unicodedata
import urllib.parse
from pathlib import Path

from orch import (
    diag,
    harness,
    history,
    keystore,
    net,
    people,
    relay_space,
    runs,
    secretscan,
    skillrender,
    skills,
    tickets,
)
from orch import (
    home as orch_home,
)
from orch import (
    review as review,
)
from orch.errors import LockBusy, Refused
from orch.text import clean_untrusted

ALNUM = "abcdefghijklmnopqrstuvwxyz0123456789"
MAX_BLOB = 100 * 1024 * 1024
SKILL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SHARED_MARK = ".orch-shared"
LOCK_STALE = 30  # seconds before a relay.lock counts as left behind
ARRIVALS_MAX = 5000  # lines in arrivals.jsonl before the oldest half goes
RESERVED = {"orch", "orch-publish", "orch-relay"}  # plus every "orch-*": add-on skills (see _stage)


def new_id(prefix: str = "m_", n: int = 16) -> str:
    return prefix + "".join(secrets.choice(ALNUM) for _ in range(n))


def _cfg(root: Path) -> dict:
    return net.load_service(root, "relay")


scan_outgoing = secretscan.refuse_if_secret_in  # one shared check (secretscan.py), also used by publish


def scan_blob(data: bytes, root: Path | None = None, name: str | None = None) -> None:
    from orch import macheld  # a file from This Mac stays on the workspace (mac.md §2.1)

    macheld.refuse_if_held(root, data)
    secretscan.refuse_if_secret(data, "file", root, name=name)  # name: program code is read as code


def _api(root: Path, method: str, path: str, body=None, timeout: float = 60, name: str | None = None):
    if body is not None:  # whatever leaves with a body, any method, is scanned (R5.2)
        if isinstance(body, (bytes, bytearray, memoryview)):
            scan_blob(bytes(body), root=root, name=name)
        elif isinstance(body, (dict, list)):
            scan_outgoing(root, body, "request")
        else:
            raise Refused("orch can only send text or a file here, so nothing was sent.")
    return _call(root, method, path, body, timeout)


def post_v2(root: Path, msg: dict):
    """Post one `orch.msg/2` message (a read mark, a command's state to the phones) signed like every other
    message (ORCH-2743): a relay with signed messages only refuses one without its envelope. The message is
    scanned as written; the envelope then only repeats it in base64 (its random signature bytes are no
    secret to scan)."""
    from orch import msgtrust, signkey

    scan_outgoing(root, msg, "request")
    sealed = msgtrust.seal_v2(root, msg)
    return signkey.with_own_key(root, 30, lambda: _call(root, "POST", "/v1/messages", sealed, 60))


def local_port(root: Path) -> int | None:
    """The port of the page `orch start` opens for this workspace (its first running add-on, by name, with a
    link to 127.0.0.1), or None. Sent as X-Orch-Local-Port so the person's own browser on the relay web app
    can offer an "On <computer>" link (ORCH-4249, contracts/relay-api.md). Never fails a call."""
    try:
        from orch import services

        mine = sorted(
            (e for e in services.running() if e.get("workspace") == str(root)),
            key=lambda e: str(e.get("addon")),
        )
        for e in mine:
            port = services._url_port(services.local_url(e.get("url")))
            if port:
                return port if 1024 <= port <= 65535 else None
    except Exception:  # noqa: BLE001 - best effort: the call goes on without a port
        return None
    return None


def _headers(root: Path, cfg: dict) -> dict:
    port = local_port(root)
    hdrs = net.auth_headers(cfg)
    return {**hdrs, "X-Orch-Local-Port": str(port)} if port else hdrs


def _call(root: Path, method: str, path: str, body, timeout: float, limit: int | None = None):
    """`limit`: the most bytes of an answer that are read (a bigger one is refused)."""
    cfg = _cfg(root)
    more = {} if limit is None else {"limit": limit}
    try:
        got = net.call_json(method, cfg["url"] + path, _headers(root, cfg), body, timeout, **more)
        _set_key_refused(root, None)  # the relay took the access key
        return got
    except Refused as e:
        if why := key_refusal(e):
            _set_key_refused(root, why)
        if getattr(e, "status", 0) is None and not getattr(e, "blocked", False):  # no answer at all
            err = Refused("The relay can't be reached right now. Check your internet and try again.")
            err.status = None
            raise err from None
        raise


AWAY_EVERY = 15.0  # seconds a "no answer" is believed before the page asks the relay again
AWAY_TIMEOUT = 4.0  # the page's `view` has 10 s in all


def _away_path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "away"


def away(root: Path) -> bool:
    """ORCH-5125: can the relay not be reached right now? One short look for an open page. A "no" is kept
    AWAY_EVERY seconds, so a relay that never answers does not cost every look its time. A relay that answers,
    also with a refusal, is not away. Never raises."""
    stamp = _away_path(root)
    with contextlib.suppress(OSError, ValueError):
        if 0 <= time.time() - float(stamp.read_text(encoding="utf-8")) < AWAY_EVERY:
            return True
    try:
        _api(root, "GET", "/v1/whoami", timeout=AWAY_TIMEOUT)
    except Refused as e:
        if _unreachable(e):
            with contextlib.suppress(OSError, Refused):
                stamp.parent.mkdir(parents=True, exist_ok=True)
                net.write_atomic(stamp, repr(time.time()).encode(), True)
            return True
    except Exception:  # noqa: BLE001 - the view is shown whatever happens here
        return False
    with contextlib.suppress(OSError):
        stamp.unlink(missing_ok=True)
    return False


def connect(root: Path, url: str, workspace: str, token: str) -> tuple[dict, str]:
    # a (re)connection never inherits the last relay's admin policy (a stale "off" or "on"), and a FAILED one
    # (a wrong token, the relay not answering) leaves the current connection's policy alone: it is cleared
    # once connect_service succeeded, or when it stopped half-way after writing the new relay.json (written
    # atomically: net.write_json). refresh below writes the policy of THIS connection. While disconnected (no
    # relay.json) it counts for nothing (config.share_counts_state reads relay.json first); orch has no
    # disconnect command that removes relay.json.
    secrets = net.secrets_dir(root)
    before = net.read_json(secrets / "relay.json", None)
    connected = False
    door_was_on = False
    try:
        who = net.connect_service(root, "relay", "orch-relay", url, workspace, token, "orn_")
        connected = True
        _away_path(root).unlink(missing_ok=True)  # what the last relay did not answer says nothing here
    finally:
        if connected or net.read_json(secrets / "relay.json", None) != before:
            (secrets / "policy.json").unlink(missing_ok=True)
            # ORCH-3033: Sign in with the relay turns off and its sessions end; the next sign-in, after a
            # person turned it on again, pins the key of this relay
            from orch import signin_relay

            door_was_on = signin_relay.forget_pin(root)
    from orch import phone_view

    with contextlib.suppress(
        Refused, OSError, ValueError
    ):  # blobs of another relay or workspace are useless here
        phone_view.forget_blobs(root, keep_scope=phone_view.blob_scope(root))
    line = refresh(root)
    if door_was_on:
        line += (
            "\nSign in with the relay is now off and everyone who signed in that way is signed out."
            " A person turns Sign in with the relay on again: orch relay signin on"
        )
    from orch import signkey  # the key pair is made here and its public half registered (ORCH-1200)

    try:
        key = signkey.register(root)
        who["signing_key"] = {k: key[k] for k in ("alg", "public_key", "key_id", "fingerprint", "state")}
        line += "\n" + signkey.line(key)
    except (Refused, OSError, ValueError, TimeoutError) as e:
        line += f"\nThe signing key could not be registered yet ({e}). orch tries again later."
    return who, line


def whoami(root: Path) -> dict:
    who = _api(root, "GET", "/v1/whoami")[1]
    from orch import onesend

    onesend.note_serves(root, who)  # what the relay serves (§12: send once to person, a chat or a workspace)
    note_web_app(root, who)
    return who


# Web app (ORCH-4190): the relay admin turns the browser app on per workspace; whoami says so. The answer is
# kept in a small file so the dashboard shows it without a network call. An older relay has no `web_app`.
def _web_app_path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "web-app.json"


def _web_app_clean(raw) -> dict | None:
    """The web_app object of the relay, field by field (short strings, booleans), or None."""
    if not isinstance(raw, dict) or not isinstance(raw.get("on"), bool):
        return None

    def text(v, n):
        return v[:n] if isinstance(v, str) else None

    return {
        "on": raw["on"],
        "by": text(raw.get("by"), 40),
        "at": text(raw.get("at"), 40),
        # a relay from before ORCH-5464 says only `workspace_off`
        "off_here": raw.get("off_here") is True or raw.get("workspace_off") is True,
        "url": text(raw.get("url"), 300),
    }


def note_web_app(root: Path, doc) -> dict | None:
    """Keep the `web_app` of a whoami answer for the dashboard. Never fails the caller."""
    state = _web_app_clean(doc.get("web_app") if isinstance(doc, dict) else None)
    with contextlib.suppress(OSError, Refused):
        p = _web_app_path(root)
        if state is None:
            p.unlink(missing_ok=True)
        elif net.read_json(p, None) != state:
            net.write_json(p, state)
    return state


def web_app_state(root: Path) -> dict | None:
    """What whoami last said about the Web app, or None (an older relay, or not read yet)."""
    return _web_app_clean(net.read_json(_web_app_path(root), None))


def web_app_off(root: Path, off: bool) -> dict:
    """Turn the Web app off (or on again) for this workspace alone: `PUT /v1/me/web-app {"off": bool}`.
    Returns the relay's web_app object."""
    if not isinstance(off, bool):
        raise Refused("Choose to turn the Web app off or on again.")
    ans = _api(root, "PUT", "/v1/me/web-app", {"off": off})[1]
    state = note_web_app(root, {"web_app": ans.get("web_app", ans) if isinstance(ans, dict) else None})
    if state is None:
        raise Refused("The relay did not say whether the Web app is on. Try again later.")
    return state


# After a relay upgrade (ORCH-3266) the workspace notices the new release by itself: at most every
# RELEASE_LOOK_EVERY seconds an inbox pull reads the relay's `/health` line (`ok <release>`, a few bytes). A
# new line, or no whoami for SERVES_READ_EVERY seconds (a relay built without a release name), reads `serves`
# again through whoami. No person has to run `orch relay refresh` for the phones to get `seq` again.
RELEASE_LOOK_EVERY = 300
SERVES_READ_EVERY = 6 * 3600


def _release_path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "release.json"


def notice_upgrade(root: Path, now: float | None = None) -> bool:
    """Read `serves` again when the relay runs a new release. True when it did. Never fails the caller."""
    now = time.time() if now is None else now
    p = _release_path(root)
    seen = net.read_json(p, {})
    seen = seen if isinstance(seen, dict) else {}
    looked, read = seen.get("looked"), seen.get("read")
    looked = looked if isinstance(looked, (int, float)) else 0
    read = read if isinstance(read, (int, float)) else 0
    if 0 <= now - looked < RELEASE_LOOK_EVERY:
        return False
    from orch import onesend

    try:
        cfg = _cfg(root)
        _, raw = net.call(
            "GET", cfg["url"] + "/health", net.auth_headers(cfg), None, timeout=5, limit=256, retry=False
        )
    except (Refused, OSError, ValueError, KeyError):
        raw = None
    line = raw.decode("utf-8", "replace").strip()[:80] if isinstance(raw, bytes) else seen.get("release")
    stale = not onesend._serves_path(root).exists() or not 0 <= now - read < SERVES_READ_EVERY
    changed = raw is not None and line != seen.get("release")
    keep = {"release": line, "looked": now, "read": read}
    did = False
    if changed or stale:
        try:
            whoami(root)
            keep["read"], did = now, True
        except (Refused, OSError, ValueError):
            keep["release"] = seen.get("release")  # look again next time: the new release is not read yet
    with contextlib.suppress(OSError, Refused):
        if not onesend._linked(p, root):
            net.write_json(p, keep)
    return did


def whoami_quick(root: Path) -> dict:
    """The same call with a short wait, for `orch relay status`."""
    return _api(root, "GET", "/v1/whoami", timeout=5)[1]


def invite(root: Path, name: str, folder: str, group: str | None, admin_url: str, token: str) -> dict:
    """`orch relay invite`: add a workspace on the relay (admin API) and connect `folder` to it.
    `group`: a group id (grp_…) or name; without it the workspace is in no group."""
    body = _invite_body(name, group, admin_url, token)
    r = net.invite_service(root, "relay", folder, connect, admin_url, token, body)
    return {**r, "group": body.get("group")}


def _invite_body(name: str, group: str | None, admin_url: str, token: str) -> dict:
    body: dict = {"name": name.strip(), "description": "", "tags": []}
    if not body["name"]:
        raise Refused("Give the new workspace a name.")
    if group:
        groups = net.items(net.admin_call(admin_url, token, "GET", "/admin/api/groups"))
        hit = [g for g in groups if group in (g.get("id"), g.get("name"))]
        if not hit:
            names = ", ".join(str(g.get("name")) for g in groups) or "none yet"
            raise Refused(f"There is no group {group} on the relay (groups: {names}). Pick one of them.")
        body["group"] = hit[0]["id"]
    return body


CODE_PREFIX = "orcc_"
CODE_FILE = "relay-code.json"  # in the private folder, only while a code is being used
_CODE_RE = re.compile(r"orcc_[A-Za-z0-9_-]{43}")


def invite_code(root: Path, name: str, group: str | None, admin_url: str, token: str, move: bool) -> dict:
    """`orch relay invite --code`: a one-time connect code for a workspace on another computer (ORCH-4461).
    `move`: `name` (or id) is a workspace the relay has already; using the code disconnects its old computer.
    Returns {id, name, group, url, code, expires, moved}; the code is shown once and saved nowhere."""
    name = name.strip()
    if not name:
        raise Refused("Give the new workspace a name.")
    if move:
        if group:
            raise Refused("A moved workspace keeps its group. Leave out --group.")
        all_ws = net.items(net.admin_call(admin_url, token, "GET", "/admin/api/workspaces"))
        hit = [w for w in all_ws if w.get("id") == name] or [w for w in all_ws if w.get("name") == name]
        if len(hit) != 1:
            why = f"more than one workspace is called {name}" if hit else f"there is no workspace {name}"
            raise Refused(f"On the relay {why}. Pass the workspace's id (ws_…) from the relay admin page.")
        ws, body = hit[0]["id"], {}
    else:
        body = _invite_body(name, group, admin_url, token)
        made = net.admin_call(admin_url, token, "POST", "/admin/api/workspaces", body)
        if not isinstance(made, dict) or not made.get("id"):
            raise Refused("The admin page answered without a new workspace; nothing was made.")
        ws = made["id"]
    path = f"/admin/api/workspaces/{urllib.parse.quote(ws)}"
    try:
        got = net.admin_call(admin_url, token, "POST", f"{path}/connect-code", {"move": move})
        if not isinstance(got, dict) or not _CODE_RE.fullmatch(str(got.get("code"))) or not got.get("url"):
            raise Refused("the admin page answered without a code")
    except Refused as e:
        why = str(e)
        if getattr(e, "status", None) == 404:
            why = "this relay is too old for connect codes; update it first"
        if move:
            raise Refused(f"No connect code was made: {why}") from None
        try:
            net.admin_call(admin_url, token, "DELETE", path)
        except Refused:
            raise Refused(
                f"No connect code was made: {why}. The new workspace {name} ({ws}) is still on the relay; "
                "delete it on the relay admin page."
            ) from None
        raise Refused(f"No connect code was made: {why}. The new workspace was taken back.") from None
    return {
        "id": ws,
        "name": got.get("name") or name,
        "group": body.get("group"),
        "url": got["url"],
        "code": got["code"],
        "expires": got.get("expires"),
        "moved": move,
    }


def connect_code(root: Path, url: str, code: str) -> tuple[dict, str]:
    """`orch relay connect <address> --code`: become the workspace of a one-time code. This computer makes the
    access key itself and keeps it privately until the connect is through, so the same line can simply be run
    again when the answer was lost; the signing key is this computer's own too. No key file is ever copied."""
    url = net.clean_url(url)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise Refused("A connect code is only sent to an https:// address. Check the relay's address.")
    if not _CODE_RE.fullmatch(code):
        raise Refused("That is not a whole connect code (orcc_ and 43 characters). Copy it again.")
    # everything that can fail here comes before the code is used
    net.ensure_init(root)
    skills.ensure_gitignore(root)
    orch_home.key_dir(root, create=True)
    f = net.secrets_dir(root) / CODE_FILE
    mark = hashlib.sha256(code.encode("ascii")).hexdigest()
    kept = net.read_json(f, None)
    if isinstance(kept, dict) and kept.get("code_sha256") == mark and kept.get("token"):
        token = kept["token"]
    else:
        token = "orn_" + secrets.token_urlsafe(32)
        net.write_json(f, {"code_sha256": mark, "token": token}, True)
    try:
        # never after a redirect: the code goes to the address the person typed and nowhere else
        body = {"code": code, "token": token}
        _, got = net.call_json("POST", url + "/v1/connect", {}, body, timeout=30, redirects=False)
    except Refused as e:
        st = getattr(e, "status", None)
        if st is None or st >= 500:
            raise Refused(f"{e} Nothing is lost: run the same line again with the same code.") from None
        f.unlink(missing_ok=True)
        if st == 404:
            raise Refused(
                f"{net.shown_host(url)} does not know connect codes. Check the address, or ask your relay "
                "admin to update the relay."
            ) from None
        raise
    if not isinstance(got, dict) or not got.get("workspace"):
        raise Refused("The relay answered without a workspace. Run the same line again with the same code.")
    done = connect(root, url, got["workspace"], token)
    f.unlink(missing_ok=True)
    return done


# Speech to text through the relay's own service (relay-api.md: POST /v1/transcribe, workspace auth).
# The key never comes here; the relay answers {text, language, duration}. Used by the dashboard's message box
# (ORCH-696). Safari records audio/mp4, which the relay takes as audio/m4a.
TRANSCRIBE_TYPES = {
    "audio/webm": "audio/webm",
    "audio/wav": "audio/wav",
    "audio/m4a": "audio/m4a",
    "audio/mp4": "audio/m4a",
}
TRANSCRIBE_MAX = 10 * 1024 * 1024  # the relay's limit (transcribe.rs MAX_AUDIO)
TRANSCRIBE_TEXT = 4000  # characters kept: two minutes of speech (the relay's limit) is far below


def _transcribe_refused(text: str, status: int) -> Refused:
    err = Refused(text)
    err.status = status
    return err


def transcribe(root: Path, audio: bytes, mime: str, timeout: float = 60) -> dict:
    """The words of one short recording, from the connected relay. Returns {text, language, duration}; text
    is "" when nothing could be heard. Raises Refused (with .status as the relay answered: 503
    transcription_off, 429, 413, 422, 502; None when unreachable). The words are the person's own: shown in
    the box, never acted on here."""
    kind = TRANSCRIBE_TYPES.get(str(mime or "").split(";", 1)[0].strip().lower())
    if kind is None:
        raise _transcribe_refused("This kind of recording can't be turned into words.", 422)
    if not audio:
        raise _transcribe_refused("The recording is empty.", 422)
    if len(audio) > TRANSCRIBE_MAX:
        raise _transcribe_refused("The recording is too long.", 413)
    scan_blob(bytes(audio), root=root)  # whatever leaves is scanned (R5.2), as every blob
    cfg = _cfg(root)
    headers = {**net.auth_headers(cfg), "Content-Type": kind}
    _, out = net.call_json("POST", cfg["url"] + "/v1/transcribe", headers, bytes(audio), timeout)
    out = out if isinstance(out, dict) else {}
    text = out.get("text") if isinstance(out.get("text"), str) else ""
    lang = out.get("language") if isinstance(out.get("language"), str) else ""
    dur = out.get("duration")
    return {
        "text": clean_untrusted(text, TRANSCRIBE_TEXT).strip(),
        "language": lang[:16],
        "duration": dur if isinstance(dur, (int, float)) and not isinstance(dur, bool) else None,
    }


def _age_seconds(stamp) -> float | None:
    from datetime import UTC, datetime

    try:
        then = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return (datetime.now(UTC) - then).total_seconds()


def profile(root: Path, description: str | None, tags: list[str] | None) -> dict:
    return net.profile(root, "relay", description, tags)


def _break_stale(lock: Path) -> bool:
    """A lock left behind (its holder is gone, or it is older than LOCK_STALE) is taken over the way the
    core's ticket lock is (tickets.break_stale, ORCH-2369): under a marker, judged again there, removed in
    place. Before (ORCH-2411) it was renamed away and put back, and in that gap another writer could make a
    lock of its own, so two held it."""
    return tickets.break_stale(lock, after=LOCK_STALE)


_WINDOWS = os.name == "nt"


@contextlib.contextmanager
def locked(root: Path, wait: float = 10.0, name: str = "relay.lock"):
    """`.orch/<name>` (relay.lock): one writer of the inbox files at a time (O_EXCL, any OS). Not reentrant.
    Only the owner removes it again (a token in the file), so a slow holder never frees a successor's lock."""
    lock = root / ".orch" / name
    lock.parent.mkdir(parents=True, exist_ok=True)
    from orch import procs

    token = procs.lock_token()  # names its holder: a holder that died frees the lock at once
    looked: dict[str, float] = {}
    end = time.monotonic() + wait
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, token)
            os.close(fd)
            break
        except PermissionError:
            # Windows: a lock file another holder is deleting right now ("delete pending") refuses O_EXCL with
            # EACCES instead of EEXIST; it is gone a moment later (winvm red on develop e38df1fc).
            if not _WINDOWS:
                raise
            if time.monotonic() > end:
                raise LockBusy("The relay inbox is busy right now. Try again in a moment.") from None
            time.sleep(0.02)
        except FileExistsError:
            if tickets.left_behind(lock, LOCK_STALE, looked) and _break_stale(lock):
                continue
            if time.monotonic() > end:
                raise LockBusy("The relay inbox is busy right now. Try again in a moment.") from None
            time.sleep(0.02)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            if lock.read_bytes() == token:
                procs.unlink(lock)


def _received_token(root: Path, peer: str, kind: str, key: str | None) -> str | None:
    for r in allows(root)["received"]:
        if r.get("peer") == peer and r.get("kind") == kind and (kind != "start" or r.get("key") == key):
            return r["token"]
    return None


# ---- sending ------------------------------------------------------------------------------------


def _read_dir(root: Path) -> dict:
    return net.read_json(root / ".agents" / "skills" / "orch-relay" / "workspaces.json", {})


def relist_if_missing(root: Path) -> str | None:
    """The relay turned on again while still connected (ORCH-1770): turning it off removed its skill folder
    and the list of workspaces in it, so Contacts said "No other workspace or phone yet". Fetch the list once
    now. Returns the line to print, or None when nothing was missing."""
    have = (root / ".agents" / "skills" / "orch-relay" / "workspaces.json").is_file()
    if have or not (net.secrets_dir(root) / "relay.json").is_file():
        return None
    try:
        return refresh(root)
    except (Refused, OSError, ValueError, TimeoutError) as e:
        return f"The workspaces you can reach could not be fetched yet ({e}). Next: orch relay refresh"


def _directory(root: Path) -> list[dict]:
    """Workspaces and paired phones from workspaces.json (refresh writes it)."""
    d = _read_dir(root)
    return [*d.get("workspaces", []), *d.get("phones", [])]


def partner_of(root: Path, ws_id: str) -> str | None:
    """ORCH-3386: the other company's name when this workspace belongs to a relay partner (contracts/
    relay-partners.md section 10), else None. A label from the relay: data, one cleaned line."""
    for w in _directory(root):
        if w.get("id") == ws_id and isinstance(p := w.get("partner"), dict):
            name = clean_untrusted(str(p.get("name") or ""), 80)
            return " ".join(name.split()) or "another company"
    return None


def ticket_words_for(root: Path, ws_id: str) -> bool:
    """May a message to this workspace say what our ticket is about (its title, ticket_line)? Only for one the
    list names as a workspace of our own relay: another company never gets it, and an id the list does not
    have (an old list) may be one (ORCH-3386)."""
    return any(w.get("id") == ws_id and not w.get("partner") for w in _directory(root))


def shown_names(root: Path) -> list[str]:
    """Who this workspace can write to, by the names in workspaces.json. The list also holds workspaces that
    may only write to this one: they are left out (an entry that does not say, as a phone, counts).
    The relay sent the names, so they are data (R3.2): control and invisible characters go, line breaks become
    a space, each is cut to 60 characters."""
    out = []
    for w in _directory(root):
        can = w.get("can_send")
        if isinstance(can, dict) and can.get("text") is not True:
            continue
        name = " ".join(clean_untrusted(str(w.get("name") or ""), 60).split())
        if name:
            out.append(name)
    return out


def resolve(root: Path, target: str) -> str:
    """ws_/ph_ id, 'phones', or a workspace or phone name from workspaces.json."""
    if re.fullmatch(r"ws_[a-z0-9]{10}|phones|ph_[a-z0-9]{10}", target):
        return target
    entries = _directory(root)
    for w in entries:
        if w.get("id") == target:
            return w["id"]
    # Workspaces are matched before phones. Two entries with the same name: ask for the id.
    d = _read_dir(root)
    for kind, label in (("workspaces", "workspaces"), ("phones", "phones")):
        hits = [w for w in d.get(kind, []) if target.lower() == str(w.get("name", "")).lower()]
        if len(hits) == 1:
            return hits[0]["id"]
        if len(hits) > 1:
            count = {2: "Two"}.get(len(hits), str(len(hits)))
            raise Refused(
                f"{count} {label} are called {target}: {', '.join(h['id'] for h in hits)}. Send to the id."
            )
    raise Refused(_not_listed(root, target, shown_names(root)))


def _not_listed(root: Path, who: str, names: list[str]) -> str:
    """The one sentence for a workspace this one cannot write to: its name and the next step."""
    known = " You can message: " + ", ".join(names) + "." if names else ""
    return (
        f"{who} is not in your list yet: your admin chooses who you can write to on the relay admin page."
        f"{known} After that, run: orch relay refresh"
    )


def _said_no(root: Path, mid: str, to, e: Refused, queued: bool = False) -> Refused:
    """ORCH-5122: the relay refused message `mid` (a clear 4xx): it never went out. Its line leaves the sent
    log (relay_view.not_sent) and Chat shows it as "Not sent" with the reason; before, the line stayed and
    everything read it as sent. Returns the refusal to raise, with `message_id`. The relay's own sentence for
    a workspace the admin took away names an id and no next step: it is said like the refusal of a name that
    is not in the list (resolve), because the list here still has the name until the next refresh."""
    status = getattr(e, "status", None)
    if status == 404 and str(to).startswith("ws_") and str(e).startswith("No reachable workspace"):
        name = " ".join(clean_untrusted(str(name_of(root, to)), 60).split()) or str(to)
        others = [n for n in shown_names(root) if n != name]
        e = Refused(_not_listed(root, name, others))
        e.status = status
    e.message_id = mid
    went_out = status == 409  # the relay has this id already: its line stays in the sent log
    if queued or not went_out:
        _record_not_sent(root, mid, str(e), went_out)
    return e


def name_of(root: Path, ws_id: str) -> str:
    """A workspace's or phone's name from workspaces.json, else the id (phones, admin, unknown)."""
    for w in _directory(root):
        if w.get("id") == ws_id:
            return w["name"]
    return {"phones": "the phones", "admin": "the admin"}.get(ws_id, ws_id)


def idle_notices(root: Path) -> list[dict]:
    """ORCH-2798: the phones and workspaces in the last list that the relay warned for silence: a phone or
    browser is removed (and must be paired again), a workspace unlinked (and must be linked again) at
    `idle_until` unless it makes contact. [{id, kind, name, until, text}]; the names come from the relay, so
    they are data (R3.2)."""
    d = _read_dir(root)
    out = []
    for kind, items in (("phone", d.get("phones")), ("workspace", d.get("workspaces"))):
        for w in items if isinstance(items, list) else []:
            if not isinstance(w, dict) or w.get("idle_warning") is not True:
                continue
            wid, until = str(w.get("id") or ""), w.get("idle_until")
            if not re.fullmatch(r"(ph|ws)_[a-z0-9]{10}", wid) or not isinstance(until, str):
                continue
            name = " ".join(clean_untrusted(str(w.get("name") or ""), 60).split()) or wid
            word = "browser" if w.get("kind") == "browser" else "phone"
            text = (
                f'The {word} "{name}" ({wid}) has had no contact for a while: the relay removes it '
                f"{net.when(until)} unless it opens orch. After that it must be paired again."
                if kind == "phone"
                else f'The workspace "{name}" has had no contact for a while: the relay unlinks it '
                f"{net.when(until)} unless it connects. After that the admin must link it again."
            )
            out.append({"id": wid, "kind": kind, "device": word, "name": name, "until": until, "text": text})
    return out


def phone_label(root: Path, ph: str) -> str:
    """ORCH-2797: a phone named for a person: its name from the last list and its id
    ('"Ann's iPhone" (ph_…)'), or the id alone when the list does not know it (any more)."""
    name = name_of(root, ph)
    return ph if name == ph else f'"{" ".join(clean_untrusted(name, 60).split())}" ({ph})'


def message_summary(m: dict, limit: int = 60) -> str:
    """A saved message in a few words for a notice: its text (or file name, or kind), cut to `limit`."""
    b = m.get("body") if isinstance(m.get("body"), dict) else {}
    env = m.get("envelope")
    if not b and isinstance(env, dict):  # a signed v2 message: what it says is inside the signed bytes
        from orch import msgsig

        with contextlib.suppress(Exception):
            inner = json.loads(msgsig.read_envelope(env).signed)
            b = inner.get("body") if isinstance(inner.get("body"), dict) else {}
            b = b or {"text": inner.get("summary") or inner.get("subtype") or ""}
    t = b.get("text") or b.get("title") or b.get("name") or b.get("question") or m.get("type") or ""
    t = " ".join(clean_untrusted(str(t), 400).split())
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


# ORCH-2550 (owner 29 Nov, break 7): a workspace with no paired phone was told "Message sent to the phones."
# The one plain line instead, with the person's next step ({} = message or question).
NO_PHONE = (
    "No phone is paired with this workspace, so no phone got this {}. "
    "To pair one: ask your admin for a phone code and scan it with the orch app."
)


def no_phone(root: Path, check: bool = False) -> bool:
    """True when the list of who this workspace can reach names no paired phone. check: the list may be
    older than a phone paired a minute ago, so an empty one is fetched once more before saying so (never a
    reason to fail: without the relay the saved list counts)."""

    def none() -> bool:
        phones = _read_dir(root).get("phones", [])
        return not any(isinstance(p, dict) and str(p.get("id", "")).startswith("ph_") for p in phones)

    if not none():
        return False
    if check:
        with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
            refresh(root)
    return none()


def _shown_name(root: Path, ws_id: str, fallback: str) -> str:
    """A name to read, never a raw workspace id (name_of falls back to the id when the list lacks it)."""
    n = clean_untrusted(name_of(root, ws_id), 100)
    return fallback if not n or n == ws_id else n


def _unreachable(e: Refused) -> bool:
    """No answer, a server error (5xx), too many requests (429) or a timeout (408): keep and retry.
    Only a clear 4xx from the relay means it will never take this message. `blocked`: something to fix
    first (a certificate, an access key the relay no longer takes); the message is kept for after."""
    status = getattr(e, "status", None)
    return status is None or status >= 500 or status in (408, 429) or bool(getattr(e, "blocked", False))


# ORCH-5605: the relay answered 401 to this workspace's own access key. It said nothing about the message, so
# a waiting message is kept (it was deleted as "refused"), and the person is told what happened and what to
# do instead of "Can't reach".
UNLINKED = (
    "The relay unlinked this workspace after a long time without contact. "
    "Ask your admin for a new access key, then connect again."
)
KEY_REFUSED = (
    "The relay no longer accepts this workspace's access key. "
    "Ask your admin for a new one, then connect again."
)


def key_refusal(e: BaseException) -> str | None:
    """The words for a 401 from the relay (unlinked for silence, or the key was replaced), else None."""
    if getattr(e, "status", None) != 401:
        return None
    return UNLINKED if getattr(e, "code", None) == "unlinked" else KEY_REFUSED


def _key_refused_path(root: Path) -> Path:
    return _outbox(root) / ".key-refused"


def key_refused(root: Path) -> str | None:
    """What the relay last said to this workspace's access key when it refused it, else None. Kept until a
    call goes through again, so `orch relay status` and the Relay page can say it without a call."""
    p = _key_refused_path(root)
    try:
        return None if p.is_symlink() else (p.read_text(encoding="utf-8").strip() or None)
    except OSError:
        return None


def key_refused_since(root: Path) -> str | None:
    """When the relay first refused the key (ORCH-5547), for the row on Home."""
    try:
        at = _key_refused_path(root).lstat().st_mtime
    except OSError:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def _set_key_refused(root: Path, text: str | None) -> None:
    """Bookkeeping: never fails the call it belongs to."""
    p = _key_refused_path(root)
    if (root / ".orch").is_symlink() or p.parent.is_symlink():  # never follow a link
        return
    with contextlib.suppress(OSError, Refused):
        if text:
            if key_refused(root) != text:
                p.parent.mkdir(parents=True, exist_ok=True)
                net.write_atomic(p, text.encode("utf-8"))  # replaces a planted link, never writes through it
        elif p.is_file() or p.is_symlink():
            p.unlink(missing_ok=True)


POST_TIMEOUT = 15  # seconds; a message is small (files go as blobs) and stays in the outbox when cut


_post_timeout: contextvars.ContextVar[float] = contextvars.ContextVar("orch_relay_post_timeout", default=0)


def _with_push_copy(root: Path, raw: bytes) -> bytes:
    """`raw` with `push_envelope` (ORCH-5809) for a relay that takes it. Built at each post, never saved: the
    outbox keeps the message as it was sealed."""
    from orch import msgtrust, onesend

    if not onesend.serves(root, onesend.PUSH_COPY):
        return raw
    try:
        msg = json.loads(raw)
    except ValueError:
        return raw
    env = msgtrust.push_copy(root, msg) if isinstance(msg, dict) else None
    return raw if env is None else json.dumps({**msg, "push_envelope": env}).encode("utf-8")


def _post_message(root: Path, raw: bytes) -> None:
    raw = _with_push_copy(root, raw)
    cfg = _cfg(root)
    headers = {**net.auth_headers(cfg), "Content-Type": "application/json"}
    wait = _post_timeout.get() or POST_TIMEOUT
    from orch import signkey

    try:
        with net.server_time() as clock:
            url = cfg["url"] + "/v1/messages"
            signkey.with_own_key(root, wait, lambda: net.call_json("POST", url, headers, raw, wait))
    except Refused as e:
        if not (why := key_refusal(e)):
            raise
        _set_key_refused(root, why)
        err = Refused(why)  # not about this message: it stays in the outbox (ORCH-5605)
        err.status, err.blocked = 401, True
        raise err from None
    _set_key_refused(root, None)
    _refuse_wrong_clock(raw, max(clock, default=None))


def _refuse_wrong_clock(raw: bytes, relay_ms: int | None) -> None:
    """ORCH-5859: a signed message to another workspace whose time is more than 5 minutes ahead of the relay's
    is refused there as from the future, while here it read Delivered. The sender hears it instead: it counts
    as not sent, with what to do. Nothing is resent by itself: the clock comes first."""
    from orch import msgsig

    if relay_ms is None:
        return
    try:
        m = json.loads(raw)
        if not str(m["to"]).startswith("ws_") or not isinstance(m.get("envelope"), dict):
            return
        s = msgsig.read_strict_json(msgsig.read_envelope(m["envelope"]).signed)
        ahead = s["created_ms"] - relay_ms
    except (ValueError, KeyError, TypeError, msgsig.SigError):
        return
    if ahead <= msgsig.FUTURE_SKEW_MS:
        return
    err = Refused(
        f"This computer's clock is {round(ahead / 60000)} minutes ahead, so the other workspace does not "
        "take the message. Set the clock right, then send it again."
    )
    err.status = 422  # an answer about this message: it does not wait in the outbox
    raise err


def _outbox(root: Path) -> Path:
    return root / ".orch" / "outbox"


def _write_outbox(root: Path, mid: str, raw: bytes) -> Path:
    d = _outbox(root)
    d.parent.mkdir(parents=True, exist_ok=True)
    d.mkdir(exist_ok=True)
    if d.is_symlink():
        raise Refused(".orch/outbox is a link. Not sending.")
    p = d / f"{mid}.json"
    known = skills.ensure_gitignore(root, f".orch/outbox/{mid}.json")  # two git runs instead of four
    harness.check_private_path(root, p, known)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(p, flags, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    # the write time is the send order (outbox_list): a precise, strictly rising time, because a file system
    # may keep coarse times and two messages saved in a row must never share one. It also stays after every
    # file already waiting, so a restart (a new process, a clock set back) never sends a newer copy first
    global _LAST_SAVED_NS
    _LAST_SAVED_NS = max(time.time_ns(), _LAST_SAVED_NS + 1, _newest_saved_ns(d, p) + 1)
    with contextlib.suppress(OSError):
        os.utime(p, ns=(_LAST_SAVED_NS, _LAST_SAVED_NS))
    return p


_LAST_SAVED_NS = 0
CUT_OFF_AFTER = 5.0  # seconds: a younger file may be another command writing it right now


def _cut_off(p: Path, mid: str) -> bool:
    """The outbox file of `mid` is not that message (empty or half written) and nobody is writing it now."""
    try:
        if p.is_symlink() or abs(time.time() - p.lstat().st_mtime) < CUT_OFF_AFTER:
            return False
    except OSError:
        return False
    m = net.read_json(p, None)
    return not (isinstance(m, dict) and m.get("id") == mid)


def _replace_outbox(p: Path, raw: bytes) -> None:
    """New bytes for a waiting message (signed again, ORCH-3711), keeping its place in the send order (its
    write time): a crash before the post sends these same bytes next time. Not written: the old file stays,
    and the post below still sends the new bytes."""
    tmp = p.with_name(f".{p.stem}.reseal")
    try:
        st = p.lstat()
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        from orch import procs

        procs.replace(tmp, p)  # waits out a reader holding it on Windows (ORCH-3981)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _newest_saved_ns(d: Path, skip: Path) -> int:
    newest = 0
    for f in d.glob("m_*.json"):
        if f != skip:
            with contextlib.suppress(OSError):
                newest = max(newest, f.lstat().st_mtime_ns)
    return newest


def _own_key(root: Path, tid: str) -> str | None:
    try:
        return tickets.load(root, tid).get("key")
    except (Refused, OSError, ValueError):
        return None


_DRY_RUN: contextvars.ContextVar[bool] = contextvars.ContextVar("orch_relay_dry_run", default=False)


@contextlib.contextmanager
def dry_run():
    """Inside: every send builds its message the normal way and returns it with dry_run=True. Nothing is
    written (no outbox file, no history record, no ticket change) and nothing goes over the network."""
    tok = _DRY_RUN.set(True)
    try:
        yield
    finally:
        _DRY_RUN.reset(tok)


def _build_message(
    root: Path,
    to: str,
    type_: str,
    body: dict,
    ticket: str | None = None,
    reply_to: str | None = None,
    mid: str | None = None,
    created_at: str | None = None,
) -> dict:
    """The one place a message is made (a real send and --dry-run share it)."""
    msg = {
        "schema": "orch.msg/1",
        "id": mid or new_id(),
        "from": _cfg(root)["workspace"],
        "to": to,
        "type": type_,
        "created_at": created_at or tickets.now(),
        "body": body,
    }
    if ticket:
        msg["ticket"] = ticket
        key = _own_key(root, ticket) if type_ != "answer" else None  # an answer's ticket is the asker's
        if key:
            msg["key"] = key  # display key next to the id (relay-api.md): phones show it
    if reply_to:
        msg["reply_to"] = reply_to
    return msg


def _message(
    root: Path,
    to: str,
    type_: str,
    body: dict,
    ticket: str | None = None,
    reply_to: str | None = None,
    mid: str | None = None,
    created_at: str | None = None,
) -> dict:
    """Save the exact bytes first, then post. When the relay can't be reached the file stays in
    .orch/outbox/ and the result carries sent=False: the next orch relay command sends the same bytes."""
    msg = _build_message(root, to, type_, body, ticket, reply_to, mid, created_at)
    scan_outgoing(
        root, _for_scan(root, body, to)
    )  # before the outbox: a secret is never even kept on disk for a retry
    scan_outgoing(root, {k: v for k, v in msg.items() if k != "body"})  # envelope fields too (#915)
    if _DRY_RUN.get():
        return {**msg, "dry_run": True}
    from orch import msgtrust, onesend

    out = onesend.wire(root, msg)  # §12.8: for the person's devices, once as orch.msg/2 to `person`
    if out is not msg:
        scan_outgoing(root, _for_scan(root, out, to))
        sealed = onesend.signed(root, out)
    else:
        sealed = msgtrust.seal_outgoing(root, msg)  # every message carries its envelope (ORCH-1202)
        if type_ == "question" and isinstance(sealed.get("envelope"), dict):
            _note_signed_question(root, msg["id"], sealed["envelope"])
    raw = json.dumps(sealed).encode("utf-8")
    try:
        path = _write_outbox(root, msg["id"], raw)
    except FileExistsError:  # this id waits in the outbox already: the next flush sends it (ORCH-3724)
        path = _outbox(root) / f"{msg['id']}.json"
        if not _cut_off(path, msg["id"]):
            return {**msg, "sent": False}
        # a write that was cut off (a crash, a full disk) left a file that is no message: the flush skips
        # it, so this id "waited" for ever. It gets its bytes now and goes out like a new one
        _replace_outbox(path, raw)
    from orch import relay_view

    relay_view.record_sent(root, cut_links(root, msg))  # the sent log never keeps a link's key or token
    if any(x["id"] != msg["id"] for x in outbox_list(root)):
        return _send_after_older(root, msg)
    try:
        _post_message(root, raw)
    except Refused as e:
        if _unreachable(e):
            # kept in the outbox; a problem to fix first (certificate, broken install) is said in words
            if getattr(e, "blocked", False):
                _set_problem(root, str(e))
                return {**msg, "sent": False, "problem": str(e)}
            return {**msg, "sent": False}
        path.unlink(missing_ok=True)  # the relay said no: nothing to retry
        raise _said_no(root, msg["id"], to, e) from None
    _record_posted(root, msg["id"])
    path.unlink(missing_ok=True)
    _set_problem(root, None)  # it went out: whatever blocked it is fixed
    return {**msg, "sent": True}


def _posted_path(root: Path) -> Path | None:
    """relay-posted.json, or None when .orch or the file is a link (never follow one)."""
    p = root / ".orch" / "relay-posted.json"
    return None if (root / ".orch").is_symlink() or p.is_symlink() else p


def posted_ids(root: Path) -> list[str]:
    p = _posted_path(root)
    data = net.read_json(p, []) if p else []
    return [x for x in data if isinstance(x, str)] if isinstance(data, list) else []


def _record_posted(root: Path, mid: str) -> None:
    """Only called after the relay accepted a post, never when merely queued. Bookkeeping: a failure here must
    never turn a delivered message into a failed one or stop the outbox flush."""
    with contextlib.suppress(Exception):
        p = _posted_path(root)
        if p is None:
            return
        with tickets.locked(root, "relay-posted"):
            ids = [x for x in posted_ids(root) if x != mid]
            net.write_json(p, (ids + [mid])[-5000:], True)
    with contextlib.suppress(Exception):  # a question that waited in the outbox is on its way only now
        if mid in net.read_json(_asked_path(root), {}):
            _set_asked(root, mid, sent_at=tickets.now())


def _problem_path(root: Path) -> Path:
    return _outbox(root) / ".problem"


def outbox_problem(root: Path) -> str | None:
    """The problem that keeps the outbox from going out (a certificate, a broken install), else None."""
    try:
        return _problem_path(root).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _set_problem(root: Path, text: str | None) -> None:
    p = _problem_path(root)
    if text:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    else:
        p.unlink(missing_ok=True)


def log_send_failure(root: Path, what: str, why: object) -> None:
    """One `relay.send_failed` event in the debug log (diag.md) for a phone send that failed and was
    not shown to anybody (the proposal question): what, the exception class, its message.
    Never fails the caller, never printed."""
    reason = type(why).__name__ if isinstance(why, BaseException) else ""
    status = getattr(why, "status", None)
    diag.log(
        "relay.send_failed", "warn", root=root, what=" ".join(str(what).split()), reason=reason,
        why=" ".join(str(why).split()), status=status if isinstance(status, int) else None,
    )  # fmt: skip
    from orch import diag_incident

    diag_incident.note_failure(root, f"{what}:{reason}")  # the same failure a third time freezes an incident


def outbox_list(root: Path) -> list[dict]:
    """Messages saved but not taken by the relay yet, in the order they were saved (each file is written once,
    so its write time is the send order; created_at alone is whole seconds and a group copy keeps its
    origin's time): [{id, to, type, created_at}]."""
    rows: list[tuple[int, dict]] = []
    d = _outbox(root)
    if d.is_symlink() or not d.is_dir():
        return []
    for f in sorted(d.glob("m_*.json")):
        if f.is_symlink() or not re.fullmatch(r"m_[a-z0-9]{16}", f.stem):
            continue
        m = net.read_json(f, None)
        try:
            written = f.stat().st_mtime_ns
        except OSError:
            continue
        if isinstance(m, dict) and m.get("id") == f.stem:
            rows.append((written, {k: m.get(k) for k in ("id", "to", "type", "created_at")}))
    rows.sort(key=lambda x: (x[0], str(x[1]["created_at"]), x[1]["id"]))
    return [x[1] for x in rows]


def drop_from_outbox(root: Path, drop) -> list[str]:
    """Delete the messages still waiting in .orch/outbox/ for which `drop(message)` is true (e.g. copies for
    a workspace that was removed from a group). Returns the ids deleted. Unreadable entries are left alone."""
    gone = []
    for item in outbox_list(root):
        p = _outbox(root) / f"{item['id']}.json"
        m = net.read_json(p, None)
        if isinstance(m, dict) and drop(m):
            p.unlink(missing_ok=True)
            gone.append(item["id"])
    return gone


def _send_after_older(root: Path, msg: dict) -> dict:
    """Older messages wait in the outbox: a new one never overtakes them (R3.1, the receiver gets them in the
    order they were written). The whole outbox goes out in order; the result is this message's own."""
    res, errors = _flush_outbox(root)
    mid = msg["id"]
    if mid in errors:
        raise errors[mid]  # the relay said no to this very message, as a direct post would
    for d in res["dropped"] + res["failed"]:
        if d["id"] == mid:
            raise Refused(d["reason"])
    if mid in res["sent"] or mid in posted_ids(root):  # posted_ids: another command sent it meanwhile
        return {**msg, "sent": True}
    if res.get("problem"):
        return {**msg, "sent": False, "problem": res["problem"]}
    return {**msg, "sent": False}


def _not_sent_path(root: Path) -> Path:
    return _outbox(root) / ".not-sent.json"


def not_sent(root: Path) -> dict[str, str]:
    """{id: reason} of saved messages that were taken out of the outbox without going out (the relay refused
    one, a secret was found): what Chat shows as "Not sent." long after the command that found it."""
    p = _not_sent_path(root)
    data = net.read_json(p, {}) if not p.is_symlink() else {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def _record_not_sent(root: Path, mid: str, reason: str, went_out: bool = False) -> None:
    """Bookkeeping like _record_posted: never fails the flush."""
    with contextlib.suppress(Exception):
        p = _not_sent_path(root)
        if _outbox(root).is_symlink() or p.is_symlink():
            return
        with tickets.locked(root, "relay-not-sent"):
            data = {k: v for k, v in not_sent(root).items() if k != mid}
            data[mid] = clean_untrusted(reason, 200)
            net.write_json(p, dict(list(data.items())[-500:]), True)
    if not went_out:
        from orch import relay_view

        relay_view.not_sent(root, mid, reason)  # ORCH-5122: and it is no line of the sent log any more


def resend_outbox(root: Path, timeout: float | None = None) -> dict:
    """Post what is left in .orch/outbox/, byte for byte (same id: the relay never makes a second message).
    Returns {"sent": [ids], "waiting": [ids], "dropped": [{id, reason}], "failed": [{id, reason}]}.
    Stops at the first unreachable. R5.2: an entry written before the send-time scan is scanned here too;
    a hit is not sent, is removed from disk and reported as failed (one sentence, never the value).
    `timeout`: seconds one post may take (the page's own try keeps it short); None = POST_TIMEOUT."""
    with contextlib.suppress(Refused):
        apply_allow_answers(root)  # the next orch relay command applies an answered allow question
    token = _post_timeout.set(timeout or 0)
    try:
        return _flush_outbox(root)[0]
    finally:
        _post_timeout.reset(token)


OUTBOX_TRIED = (
    "run",
    "relay",
    "outbox-tried",
)  # under .orch/: when a try from the page left messages waiting
OUTBOX_TRY_EVERY = 15.0  # seconds between two tries from the page while the relay stays away
OUTBOX_TRY_TIMEOUT = 4.0  # the page's `view` has 10 s in all: a relay that never answers must not cost them


def send_waiting(root: Path) -> None:
    """ORCH-2312: what the Contacts page promises ("goes out by itself"). The page asks for its view while it
    is open, and that look sends what waits in .orch/outbox/. Before, only the next `orch relay` command did,
    so a person who uses the page alone waited for ever. While the relay stays away there is one short try
    every OUTBOX_TRY_EVERY seconds. Never raises: the view is shown whatever happens here. A helper run of
    another workspace that looks sends nothing (ORCH-5873)."""
    from orch import service_guard

    with contextlib.suppress(Exception):
        if service_guard.visiting(root) or not outbox_list(root):
            return
        stamp = root.joinpath(".orch", *OUTBOX_TRIED)
        # the stamp holds the try's own time.time(), not its file time: the kernel stamps files with its
        # own clock, which can differ from the one we read (a fake clock in CI, a clock set back), and a
        # stamp from the "future" never counted as recent, so the page tried on every look
        with contextlib.suppress(OSError, ValueError):
            if 0 <= time.time() - float(stamp.read_text(encoding="utf-8")) < OUTBOX_TRY_EVERY:
                return
        net.load_service(root, "relay")
        res = resend_outbox(root, OUTBOX_TRY_TIMEOUT)
        if res["waiting"]:
            net.write_atomic(stamp, repr(time.time()).encode(), True)
        else:
            stamp.unlink(missing_ok=True)


def _scan_view(msg: dict) -> dict:
    """What the outbox scan reads of a saved message: its envelope's signature bytes swapped for what they
    carry. `sig` is 64 random bytes and `signed` the message itself, both in base64url; read as text, about
    3 in 10,000 looked like an API key (a "-sk_" run, ORCH-2733) and the flush dropped a good message. The
    signed bytes are scanned decoded, so a secret inside them is still caught; an envelope that does not
    read as one (or bytes that are not JSON) is scanned as it is."""
    env = msg.get("envelope")
    if not isinstance(env, dict):
        return msg
    from orch import msgsig

    try:
        signed = json.loads(msgsig.read_envelope(env).signed)
    except (msgsig.SigError, ValueError):
        return msg
    rest = {k: v for k, v in env.items() if k not in ("signed", "sig")}
    return {**msg, "envelope": {**rest, "signed": signed}}


def _flush_outbox(root: Path) -> tuple[dict, dict[str, Refused]]:
    """resend_outbox without applying allow answers; also returns the relay's refusal per dropped id."""
    res: dict = {"sent": [], "waiting": [], "dropped": [], "failed": []}
    errors: dict[str, Refused] = {}
    items = outbox_list(root)
    for n, m in enumerate(items):
        p = _outbox(root) / f"{m['id']}.json"
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        try:
            try:
                msg = json.loads(raw)
            except ValueError:
                msg = None
            if isinstance(msg, dict):
                from orch import chat_groups

                if why := chat_groups.stale_copy(root, msg):  # removed from the group while it waited
                    if why == chat_groups.HELD:  # membership can't be checked now: kept, tried again later
                        res["waiting"].append(m["id"])
                        continue
                    res["dropped"].append({"id": m["id"], "reason": why})
                    p.unlink(missing_ok=True)
                    continue
                # every field, as decoded (escapes, signed bytes)
                scan_outgoing(root, _for_scan(root, _scan_view(msg), msg.get("to")))
                from orch import msgtrust

                # waited past its hour (ORCH-3711): signed again, else the receiver drops it as expired
                queued = p.lstat().st_mtime_ns // 1_000_000  # first saved: kept by every re-signing
                if (fresh := msgtrust.reseal_expiring(root, msg, queued_ms=queued)) is not None:
                    raw = json.dumps(fresh).encode("utf-8")
                    _replace_outbox(p, raw)
                    msg = fresh
            else:
                secretscan.refuse_if_secret(raw, "message", root)  # not a message we know: scan the bytes
        except Refused as e:
            if getattr(e, "unchecked", False) and _queued_recently(p):
                # the check itself could not run (nothing was found): it waits for the next try, as its
                # own words say ("Try again"). Before, it was deleted like a message with a secret in it
                res["waiting"].append(m["id"])
                continue
            res["failed"].append({"id": m["id"], "reason": str(e)})
            _record_not_sent(root, m["id"], str(e))
            p.unlink(missing_ok=True)  # a secret is not kept on disk for another try
            continue
        try:
            _post_message(root, raw)
        except Refused as e:
            if _unreachable(e):
                res["waiting"] += [x["id"] for x in items[n:]]
                if getattr(e, "blocked", False):
                    res["problem"] = str(e)  # not the network: needs fixing before anything goes out
                    _set_problem(root, res["problem"])
                break
            e = _said_no(root, m["id"], m.get("to"), e, queued=True)
            res["dropped"].append(
                {"id": m["id"], "reason": str(e), "to": m.get("to"), "summary": message_summary(msg or {})}
            )
            errors[m["id"]] = e
        else:
            _record_posted(root, m["id"])
            res["sent"].append(m["id"])
        p.unlink(missing_ok=True)
    if not res["waiting"] and "problem" not in res:
        _set_problem(root, None)  # nothing is blocked any more
    return res, errors


UNCHECKED_KEEP = 7 * 24 * 3600  # seconds a message waits for a secret check that could not run


def _queued_recently(p: Path) -> bool:
    """Saved less than UNCHECKED_KEEP ago (its write time is when it was first saved). Older, or not
    readable: no, so a message the check can never read does not wait for ever."""
    try:
        return 0 <= time.time() - p.lstat().st_mtime < UNCHECKED_KEEP
    except OSError:
        return False


UPDATE_KINDS = ("ack", "working", "note", "result", "question", "failure", "stopped")


def _update_title(root: Path, ticket: str) -> str | None:
    """The ticket's title as the phone's one-line title (letters, numbers, punctuation, symbols, spaces), with
    secrets and stored key values hidden like every text of the ticket view (send_text itself hides nothing).
    No value hider: no title (fail closed)."""
    try:
        title = tickets.load(root, ticket)["title"]
    except (Refused, ValueError, KeyError):
        return None
    return _phone_line(root, title)


def _phone_line(root: Path, raw_text, limit: int = 120) -> str | None:
    """One line of ticket text for a phone, hidden and cut like the title (fail closed: None)."""
    from orch import phone_results, phone_view

    if (h := phone_results.value_hider(root)) is None:
        return None
    # no cut before hiding (a cut ahead of a collapse can leave a prefix of a stored value inside the
    # shown 120): titles are short, a huge one gets no title. Then clean, collapse and filter (these can
    # join or split text into a secret), then hide the stored values and redact; the result must be a
    # fixed point of both, else no title (fail closed)
    raw = str(raw_text)
    if len(raw) > 4000:
        return None
    hidden = h.hide_text(raw)
    lim = len(hidden) * 3 + 64  # cleaning only drops characters (NFC grows a text at most threefold)
    cleaned = clean_untrusted(hidden, lim + 1)
    if len(cleaned) > lim:  # never true; if it ever is, a cut happened: no title
        return None
    line = " ".join(cleaned.split())
    line = "".join(c for c in line if unicodedata.category(c)[0] in "LMNPS" or c == " ")

    def stable(t: str) -> bool:
        return h.hide_text(t) == t and phone_view.redact(t) == t

    line = h.hide_text(phone_view.redact(h.hide_text(line)))
    if not stable(line):
        return None
    line = line[:limit].strip()  # a cut can only drop text, never join: but check the cut text as well
    return line if line and stable(line) else None


def _topic_of_message(root: Path, mid: str) -> str | None:
    """The ticket that `relay topic --from <mid>` (or a new-topic text) started, else None."""
    for t in tickets.list_all(root):
        if _relay_ext(root, t["id"]).get("message") == mid:
            return t["id"]
    return None


def _joined_topic(root: Path, msg: dict) -> str | None:
    """ORCH-3546: the ticket the new-topic text named by reply_to started here, when that text came from the
    same phone; else None."""
    first = msg.get("reply_to")
    if not isinstance(first, str) or not first:
        return None
    tid = _topic_of_message(root, first)
    if tid is None or _relay_ext(root, tid).get("from") != msg.get("from") or _is_general(root, tid):
        return None
    return tid


def _is_general(root: Path, ticket: str | None) -> bool:
    if not ticket:
        return False
    try:
        return tickets.load(root, ticket).get("general") is True
    except (Refused, ValueError, OSError):
        return False


_DE_WORDS = re.compile(
    r"\b(der|die|das|und|nicht|ist|ich|wir|ein|eine|f\u00fcr|mit|auf|den|dem|von|zu|wurde|haben|bitte|sind|auch|noch)\b",
    re.I,
)
_EN_WORDS = re.compile(r"\b(the|and|is|to|of|for|with|that|this|you|are|was|have|it|in|on|please)\b", re.I)


def guess_lang(text: str) -> str:
    """de or en from the words of a text (simple on purpose)."""
    de = len(_DE_WORDS.findall(text)) + len(re.findall("[\u00e4\u00f6\u00fc\u00df]", text, re.I))
    return "de" if de > len(_EN_WORDS.findall(text)) else "en"


def speak_hint(root: Path, ticket: str | None, text: str, summary: str | None = None) -> dict:
    """body.speak = {lang, summary?}; lang: the ticket's last voice message (de-CH is de), else guessed"""
    lang = None
    if ticket:
        last = str(_v3_state(root, strict=False).get("lang", {}).get(ticket, ""))[:2]
        lang = last if last in ("de", "en") else None
    hint = {"lang": lang or guess_lang(f"{text} {summary or ''}")}
    if summary is not None:
        summary = " ".join(clean_untrusted(summary, 600).split())
        if not summary:
            raise Refused("The spoken summary is empty.")
        hint["summary"] = summary[:600]
    return hint


TICKET_LINE_MAX = 280  # the summary part of a ticket line (R3.3: a short summary, never the whole ticket)


def ticket_line(root: Path, tid: str | None) -> dict | None:
    """ORCH-3521 (owner 9 Dec: "short line always"): the short line of one of our tickets that goes with every
    message to another workspace sent for it (body.ticket_line): key, title, status and one summary line, the
    short summary R3.3 allows by default. The whole ticket stays opt-in (--full). None for General, a ticket
    that cannot be read, or a line with something that looks like a secret (the text still goes, the line
    not: a ticket summary never blocks a send)."""
    if not tid:
        return None
    try:
        t = tickets.load(root, tid)
    except (Refused, OSError, ValueError):
        return None
    if t.get("general") is True:
        return None
    line: dict = {
        "title": _line(t.get("title") or "", 200) or "Ticket",
        "status": str(t.get("status") or "open"),
    }
    if t.get("key"):
        line["key"] = _line(t["key"], 20)
    full = str(t.get("summary") or "")  # the summary only (written to be read): never the description
    if about := _line(full, TICKET_LINE_MAX):
        line["summary"] = about
    try:  # the whole texts: a secret cut at the end still counts
        scan_outgoing(root, {**line, "title": str(t.get("title") or ""), "summary": full})
    except Refused:
        return None
    return line


def chat_wire(root: Path, to: str, text: str) -> tuple[str, str]:
    """(to, words) for a chat text to the person's phones (ORCH-4718, owner 22 Dec: no chat is refused).
    The words as written when the outgoing scan (R5.2) takes them. An app link of this workspace goes whole to
    a paired phone; with the relay's fan-out (§12) one phone's address reaches all of the person's devices.
    A subscriber gets only the first line, and the relay cuts the link's token there (ORCH-5632). Any other
    password or key leaves this computer only as [hidden]: the chat here keeps the words."""
    from orch import onesend, phone_results, phone_view

    def clean(words: str, target: str) -> bool:
        try:
            scan_outgoing(root, _for_scan(root, {"text": words}, target))
        except Refused:
            return False
        return True

    if clean(text, to):
        return to, text
    if to == "phones" and onesend.serves(root):
        phone = next(iter(sorted(phone_view._paired(root))), None)
        if phone and clean(text, phone):
            return phone, text
    hider = phone_results.value_hider(root)
    words = phone_view.redact(hider.hide_text(text) if hider is not None else text)
    return to, words if clean(words, to) else phone_view.HIDDEN


def _question_wire(root: Path, body: dict) -> tuple[str, dict]:
    """(to, body) of a question to the phones: as chat_wire does for a chat text (ORCH-4718). A card's own
    parts are hidden where they are built (phone_view.sync_cards). Options stay different from each other."""
    from orch import onesend, phone_view

    def clean(b: dict, to: str) -> bool:
        try:
            scan_outgoing(root, _for_scan(root, b, to))
        except Refused:
            return False
        return True

    if clean(body, "phones"):
        return "phones", body
    phone = next(iter(sorted(phone_view._paired(root))), None) if onesend.serves(root) else None
    if phone and clean(body, phone):
        return phone, body

    def hide(v):
        if isinstance(v, str):
            return chat_wire(root, "phones", v)[1]
        return [hide(x) for x in v] if isinstance(v, list) else v

    out = {k: v if k in ("card", "card_files") else hide(v) for k, v in body.items()}
    if isinstance(body.get("request_card"), dict):  # ORCH-6261: their words in it, as in the text
        rc = body["request_card"]
        out["request_card"] = {k: v if isinstance(v, dict) else hide(v) for k, v in rc.items()}
    seen: list[str] = []
    for shown in out["options"]:
        n, name = 2, shown
        while name in seen:
            name, n = f"{shown} ({n})", n + 1
        seen.append(name)
    real = dict(zip(body["options"], seen, strict=True))
    out["options"], out["recommended"] = seen, real.get(body["recommended"], out["recommended"])
    if isinstance(body.get("previews"), dict):
        out["previews"] = {real.get(k, k): v for k, v in body["previews"].items()}
    return "phones", out


_OWN_SEND: contextvars.ContextVar[bool] = contextvars.ContextVar("orch_relay_own_send", default=False)


@contextlib.contextmanager
def own_send():
    """orch sends what a person released (Send, Decline): not a helper's own send (relayask.py)."""
    token = _OWN_SEND.set(True)
    try:
        yield
    finally:
        _OWN_SEND.reset(token)


def _guard_send(root: Path, to: str, ticket: str | None, reply_to: str | None) -> None:
    """ORCH-6261: nothing goes to a workspace from a helper for a request that waits for the person."""
    if _OWN_SEND.get() or not to.startswith("ws_"):
        return
    from orch import relayask

    relayask.refuse_helper_send(root, ticket, reply_to)


def send_text(
    root: Path,
    target: str,
    text: str,
    ticket: str | None = None,
    update: str | None = None,
    reply_to: str | None = None,
    view: bool | dict | None = None,
    general: bool = False,
    speak: dict | None = None,
    refs: list[dict] | None = None,
    sender: str | None = None,
    via: str | None = None,
    mid: str | None = None,
    wire: str | None = None,
    request_state: str | None = None,
    by: str | None = None,
    hops: int = 0,
) -> dict:
    """wire: the words that leave this computer when not `text` (chat_wire); the History keeps `text`.
    by: the caller's --by, for who wrote a text to another workspace (the dashboard names its person so).
    hops: how often it was passed on by itself (body.hops, ORCH-6223).
    view: add the ticket snapshot for the phone (body.ticket_view); default for result, failure,
    stopped and question updates to a phone. A snapshot the relay refuses never blocks the text:
    it goes again without one. general (or a General ticket): the text goes to the General conversation
    (body.general, no ticket, only the ack and working updates). speak: body.speak.
    Chat texts carry body.by / via / day (chat-groups.md section 1): by = this workspace (its helper)
    unless sender is "you" (the person, from the dashboard), via = helper for an agent, else dashboard.
    A plain text to another workspace carries body.via the same way (who wrote it, ORCH-2458).
    refs: cards for the History (local only, never on the wire)."""
    from orch import chat, onesend, phone_view

    out = text if wire is None else wire
    body: dict = {"text": out}
    try:
        to = resolve(root, target)
    except Refused:
        scan_outgoing(root, {"text": out})  # a secret is named first, as before
        raise
    scan_outgoing(
        root, _for_scan(root, {"text": out}, to)
    )  # also for the paths that only record locally first (proposal)
    _guard_send(root, to, ticket, reply_to)
    if request_state:  # ORCH-6261: where their request stands
        body["request_state"] = request_state
    # ORCH-3539 (A1): the person's own phones get every link this workspace shared or published whole
    if not _DRY_RUN.get() and own_phone(root, to):
        body["text"] = phone_view.whole_links(root, out)
    if not ticket and not general and reply_to and not update:
        ticket = _topic_of_message(root, reply_to)  # answers a text that started a topic: stays in that topic
    general = general or _is_general(root, ticket)
    if general:
        ticket = None
        body["general"] = True
        body["day"] = chat.day_key(root)
        if not update:
            actor = tickets.current_actor()
            body["by"] = "you" if sender == "you" else _cfg(root)["workspace"]
            body["via"] = via or ("helper" if actor.startswith("agent:") else tickets.PERSON_VIA)
    tells = not to.startswith("ws_") or ticket_words_for(root, to)
    if to.startswith("ws_") and not general and tells and (tl := ticket_line(root, ticket)):
        body["ticket_line"] = tl  # ORCH-3521: the other workspace reads what the ticket is about
    if to.startswith("ws_") and not general and not update:
        # ORCH-2458: a text to another workspace says who wrote it (body.via, relay-api.md "Who wrote a
        # text"): the receiver's Chat shows a person's long text as written and folds only a helper's
        # ORCH-5614: the acting by, so a person's text from the dashboard (no terminal, --by human:<name>)
        # is the person's; a detected helper stays a helper whatever --by it passes
        helper = tickets.acting_actor(by).startswith("agent:")
        body["via"] = via or ("helper" if helper else tickets.PERSON_VIA)
    if speak:
        body["speak"] = speak
    if hops:
        body["hops"] = hops
    if update:
        if update not in UPDATE_KINDS:
            raise Refused(f"--update is one of: {', '.join(UPDATE_KINDS)}.")
        if general and update not in ("ack", "working"):
            raise Refused("In General only the updates ack and working exist.")
        if not ticket and not general:
            raise Refused("An update belongs to a ticket. Add --ticket <id>.")
        body["update"] = {"kind": update}
        if ticket and tells and (title := _update_title(root, ticket)):
            body["update"]["title"] = title
    to_phone = to == "phones" or to.startswith("ph_")
    if general and not update and sender != "you" and to_phone:
        if not _DRY_RUN.get() and (
            proposal := next((r for r in chat.clean_refs(root, refs or []) if r["kind"] == "proposal"), None)
        ):
            # the proposal is kept locally first: never with an app token (ORCH-3539)
            cut = tickets.VIEW_TOKEN_RE.sub(tickets.LINK_SECRET_KEPT, text)
            sent = tickets.VIEW_TOKEN_RE.sub(tickets.LINK_SECRET_KEPT, out)
            return _send_proposal(root, to, cut, proposal, {**body, "text": sent}, reply_to, refs)
    if _DRY_RUN.get():
        view = False  # the phone page of a ticket is built (and uploaded) only for a real send
    elif view is None:
        view = to_phone and update in phone_view.SEND_KINDS
    # ORCH-5925: a PDF, video or sound file goes along only to the own phones (as the link keys below)
    own = to_phone and (own_phone(root, to) or onesend.serves(root))
    if isinstance(view, dict):  # a ready (light) snapshot
        tv = view
    else:
        tv = view and update and ticket and phone_view.view_for(root, ticket, own=own)
    note = ""  # why a wanted ticket page is not in this message (the sender is told; never on the wire)
    if view and not isinstance(view, dict) and update and ticket and not tv:
        note = "orch could not read the ticket or check the stored keys"
    # ORCH-2540: the keys of this workspace's shared links go only to ONE paired phone (`ph_…`): the relay
    # shows a send to all `phones` to the admin's subscribers too (relay-api.md), never a send to one phone
    # §12 (D3): with the relay fanning out, the one item to `person` goes to the person's own devices only;
    # subscriber events never carry a body (message-standard.md §12.7), so the keys ride in it, no copies
    fanout = to_phone and onesend.serves(root)
    if own and tv and not isinstance(view, dict) and not (own_phone(root, to) or fanout):
        tv = phone_view.view_for(root, ticket)  # the relay stopped fanning out while the files went up
    if tv and (own_phone(root, to) or fanout):
        # A1: whole links (also in text, app tokens) only to the own phones; with fan-out a send to all
        # `phones` keeps the ORCH-2540 file keys in link addresses (subscriber events carry no body)
        tv = phone_view.with_link_keys(root, tv, whole=own_phone(root, to))
    if update and ticket and tv:
        mid = mid or new_id()  # the fallback reuses it: the relay drops a message it already stored
        try:
            msg = _message(root, to, "text", {**body, "ticket_view": tv}, ticket, reply_to, mid)
        except Refused as e:
            # only an explicit refusal by the relay (4xx, not 408/429) may drop the view; a timeout, 5xx or
            # connection error is ambiguous (the relay may have stored it) and is never sent a second time
            if isinstance(view, dict) or _unreachable(e) or getattr(e, "status", None) is None:
                raise  # a light update without its view says nothing: refused means refused
            note = "the relay refused it"
            # the relay does not have a blob the view names (another relay, or it expired it): forget those
            # cached ids, upload again and send the same message once WITH its view before any fallback
            msg = None
            if getattr(e, "status", None) == 404 and re.search(r"blob|attachment", str(e), re.I):
                msg = _retry_with_fresh_blobs(root, to, body, tv, ticket, reply_to, mid)
            if msg is not None:
                note = ""
            else:
                try:
                    if tv.get(
                        "results"
                    ):  # an older relay does not know results: the same update once without them
                        try:
                            msg = _message(
                                root,
                                to,
                                "text",
                                {**body, "ticket_view": {k: v for k, v in tv.items() if k != "results"}},
                                ticket,
                                reply_to,
                                mid,
                            )
                        except Refused as e1:
                            if _unreachable(e1) or getattr(e1, "status", None) is None:
                                raise
                            if getattr(e1, "status", None) == 409:
                                raise
                            msg = _message(root, to, "text", body, ticket, reply_to, mid)
                    else:
                        msg = _message(root, to, "text", body, ticket, reply_to, mid)
                except Refused as e2:
                    if getattr(e2, "status", None) != 409:
                        raise
                    # 409: the relay has this id already (stored): that is a send, not a failure
                    msg = {
                        "schema": "orch.msg/1",
                        "id": mid,
                        "to": to,
                        "type": "text",
                        "body": body,
                        "created_at": tickets.now(),
                        "ticket": ticket,
                        "sent": True,
                    }
    else:
        msg = _message(root, to, "text", body, ticket, reply_to, mid)
    if _DRY_RUN.get():
        return msg
    if note:
        msg["view_note"] = note
    if update in PHONE_CHAT_UPDATES and ticket and to_phone:
        # before remember(): the line is part of what the phone has, so no second quiet snapshot follows
        _record_phone_update(root, ticket, text, msg)
    if update and ticket and to_phone and not isinstance(view, dict):  # a light update follows nothing new
        phone_view.remember(root, ticket, to)
    sent_view = msg.get("body", {}).get("ticket_view")
    # a light view has no links; the update is sent already: a copy never fails it
    if to == "phones" and update and ticket and sent_view and not isinstance(view, dict) and not fanout:
        with contextlib.suppress(Refused, OSError, ValueError):
            _key_copies(root, ticket, body, sent_view)
    if general and not update and not sender == "you":
        # a real text to the General conversation: kept in its history: the dashboard shows both ways
        try:
            _record_general(root, msg, text, body, reply_to, refs)
        except (Refused, OSError):
            pass  # the text is sent; a missing history line never fails the send
    return msg


def own_phone(root: Path, to) -> bool:
    """ORCH-3539 (A1): `to` reaches only this workspace's own paired phones: one `ph_…` in its list, or
    `person` (§12 fan-out: the person's own devices only; subscriber events carry no body, and the relay
    cuts a key or token from the summary they keep, ORCH-5632). Never `phones`:
    without fan-out the admin's subscribers read it, and a message the fan-out does not rewrite (an older
    type, a fallback) goes out to `phones` as it is."""
    from orch import onesend, phone_view

    if not isinstance(to, str):
        return False
    if to.startswith("ph_"):
        return to in phone_view._paired(root)
    return to == onesend.PERSON and onesend.serves(root)


def _for_scan(root: Path, body, to):
    """What the outgoing scan (R5.2) reads. To the own phones only (A1), the view token of an app this
    workspace published is left out where it sits inside a link to exactly that app; every other secret is
    refused as always."""
    if own_phone(root, to):
        from orch import phone_view

        return phone_view.mask_own_links(root, body)
    return body


def cut_links(root: Path, msg: dict) -> dict:
    """`msg` for a local log: every link key and app token cut, as in a ticket file (R5.1)."""
    raw = json.dumps(msg)
    if not any(x in raw for x in ("#k", "%23", "apv_")):
        return msg
    return tickets.drop_link_keys(copy.deepcopy(msg), tickets.own_link_secrets(root))


def _key_copies(root: Path, ticket: str, body: dict, tv: dict) -> None:
    """ORCH-2540 (owner q2, 30 Nov): an update to all `phones` carries no link keys (the admin's subscribers
    read it too). When its view names a file this workspace shared, each paired phone gets a quiet copy of its
    own: the same text as kind note (never pushed, no chat line on the phone) with the keys in the view. A
    copy that fails is left out: the phone keeps the update and opens the link once a later copy comes."""
    from orch import phone_view

    phones = phone_view._paired(root)
    keyed = phone_view.with_link_keys(root, tv) if phones else tv
    if keyed == tv:
        return
    copy = {k: v for k, v in body.items() if k != "speak"}
    copy["update"] = {**body.get("update", {}), "kind": "note"}
    for ph in phones:
        with contextlib.suppress(Refused, OSError, ValueError):
            _message(root, ph, "text", {**copy, "ticket_view": keyed}, ticket, None, new_id())


def _retry_with_fresh_blobs(root, to, body, tv, ticket, reply_to, mid) -> dict | None:
    """After a 404 for a missing blob: drop the cached ids of this view, build it again (uploads) and send
    it once. None when there is nothing to retry or the retry is refused too (the caller falls back)."""
    from orch import onesend, phone_view

    ids = phone_view.blob_ids_in(tv)
    if not ids:
        return None
    phone_view.forget_blobs(root, blob_ids=ids)
    to_phone = to == "phones" or str(to).startswith("ph_")
    own = own_phone(root, to) or (to_phone and onesend.serves(root))
    fresh = phone_view.view_for(root, ticket, own=own)
    if not fresh:
        return None
    if own and not (own_phone(root, to) or onesend.serves(root)):
        own, fresh = False, phone_view.view_for(root, ticket)  # as send_text: no longer fanning out
        if not fresh:
            return None
    if own:
        # as send_text (ORCH-3994): a fan-out send keeps the file keys too; whole links only to the own phones
        fresh = phone_view.with_link_keys(root, fresh, whole=own_phone(root, to))
    try:
        return _message(root, to, "text", {**body, "ticket_view": fresh}, ticket, reply_to, mid)
    except Refused as e:
        if _unreachable(e):
            raise  # no answer is ambiguous: never sent a third time
        return None


# The updates the phone shows as bubbles in a ticket chat (message-standard.md §8: message result / update).
# Each one sent to the phones is also a chat line of the ticket, with the message id as the line id, so the
# dashboard's ticket chat shows the same messages as the phone (ORCH-2538) and the phone shows it once (it
# skips a chat line whose id it already has as a relay message).
PHONE_CHAT_UPDATES = ("result", "failure", "stopped")


SAME_UPDATE_SECONDS = 300


def _seconds_since(at) -> float:
    from datetime import datetime

    try:
        then = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return float("inf")
    if then.tzinfo is None:
        return float("inf")
    return (datetime.now(then.tzinfo) - then).total_seconds()


def _record_phone_update(root: Path, tid: str, text: str, msg: dict) -> None:
    """One chat line per message id (a message kept in the outbox goes out later with the same id); a retry
    with the same id writes nothing. No short line: orch never writes one (the views fold to the first line).
    Never fails the send (the text is out already)."""
    mid = _line_mid(msg)
    if mid is None:
        return

    def put(t):
        hist = [e for e in history.lines(root, t) if isinstance(e, dict)]
        if any(e.get("id") == mid for e in hist):
            return tickets.NO_WRITE
        # the same update sent to two phones one by one (two message ids) is one message in the chat
        last = next((e for e in reversed(hist) if e.get("chat_message") is True), None)
        if (
            last is not None
            and last.get("text") == text
            and _seconds_since(last.get("at")) < SAME_UPDATE_SECONDS
        ):
            return tickets.NO_WRITE
        tickets.add_history(t, tickets.current_actor(), text, chat=True, mid=mid)

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        tickets.apply_op(root, tid, put, by=tickets.current_actor())


def _line_mid(msg: dict) -> str | None:
    """The relay message id as the chat line's id (one id for the message everywhere), if it has that form."""
    mid = msg.get("id")
    return mid if isinstance(mid, str) and tickets.CHAT_LINE_ID_RE.fullmatch(mid) else None


def _record_general(root: Path, msg: dict, text: str, body: dict, reply_to, refs) -> None:
    from orch import chat

    gid = tickets.ensure_general(root, tickets.current_actor())
    tickets.apply_op(
        root,
        gid,
        lambda t: tickets.add_history(t, tickets.current_actor(), text, chat=True, mid=_line_mid(msg)),
        by=tickets.current_actor(),
    )
    text = tickets.VIEW_TOKEN_RE.sub(tickets.LINK_SECRET_KEPT, text)  # ORCH-3539: never a token in a log
    chat.record(root, msg["id"], body["by"], body["via"], text, msg["created_at"], reply_to, refs=refs)


PROPOSAL_OPTIONS = ["make", "not_now"]
PROPOSAL_NOT_NOW = "ticket proposal: not now"  # the note of a used "not_now" answer (onesend.device_answer)


def _send_proposal(
    root: Path, to: str, text: str, proposal: dict, general_body: dict, reply_to, refs
) -> dict:
    """The General helper's ticket proposal on the phones (relay-api.md 'Ticket proposal question'):
    ONE question
    instead of the text, bound to its own message id. The asked record is written BEFORE the send."""
    mid = new_id()
    # the very string chat.make_ticket gives the ticket (and the ack): what the person sees is what is made
    title = tickets.placeholder_title(str(proposal["title"]))
    body = {
        "question_id": f"proposal-{mid}",
        "title": title,
        "text": general_body["text"],
        "options": PROPOSAL_OPTIONS,
        "recommended": None,
        "proposal": "make_ticket",
    }
    # LOCAL FIRST: the proposal (chat entry + dashboard Make ticket card) exists whatever the relay says. The
    # phone question is best effort afterwards: a refusal (an older relay without the proposal rule) or an
    # outage never reaches the helper or the person and never removes the card.
    local = {
        "schema": "orch.msg/1",
        "id": mid,
        "to": to,
        "type": "question",
        "created_at": tickets.now(),
        "body": body,
    }
    with contextlib.suppress(Refused, OSError):
        _record_general(root, local, text, general_body, reply_to, refs)
    rec = {"ticket": None, "question_id": body["question_id"], "to": to, "proposal": True, "title": title}
    _asked_edit(root, lambda asked: asked.__setitem__(mid, rec))
    # The caller (the helper's command) always gets "sent": relay trouble is not its business; a message that
    # is only waiting offline goes out later from the outbox, the same bytes.
    try:
        return {**_message(root, to, "question", body, None, reply_to, mid), "sent": True, "problem": None}
    except (
        Refused,
        OSError,
    ) as e:  # a refusal, or the outbox could not be written: no card the phone never had
        _asked_edit(root, lambda asked: asked.pop(mid, None))
        log_send_failure(root, f"proposal question {mid} to {to} failed", e)
    try:  # the phone still hears the helper, as a plain text (no card), under the same message id
        return {
            **_message(root, to, "text", general_body, None, reply_to, mid),
            "sent": True,
            "problem": None,
        }
    except (Refused, OSError) as e:
        log_send_failure(root, f"proposal text {mid} to {to} failed", e)
        return {**local, "sent": True}


def send_file(
    root: Path,
    target: str,
    path: Path,
    text: str | None,
    ticket: str | None = None,
    reply_to: str | None = None,
    mid: str | None = None,
    extra: dict | None = None,
) -> dict:
    """extra: more body fields (ORCH-6211 `forward`).

    A file (with an optional text). With reply_to it answers that message, and stays in the topic that
    message started, as a text reply does. mid: a fixed message id (a send that may be tried twice)."""
    if not path.is_file():
        raise Refused(f"{path} is not a file.")
    if path.stat().st_size > MAX_BLOB:
        raise Refused("The file is bigger than 100 MB.")
    to = resolve(root, target)
    if not ticket and reply_to:
        ticket = _topic_of_message(root, reply_to)  # answers a text that started a topic: stays in that topic
    _guard_send(root, to, ticket, reply_to)
    data = path.read_bytes()
    if _DRY_RUN.get():  # nothing is uploaded: the body shows the file's name, size and fingerprint
        scan_blob(data, root=root, name=path.name)  # the preview blocks what the real upload would (R5.2)
        body = {"name": path.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        body.update(extra or {})
        if text:
            body["text"] = text
        return _message(root, to, "file", body, ticket, reply_to)
    blob = _api(root, "POST", "/v1/blobs", data, 300, name=path.name)[1]
    body = {"blob_id": blob["blob_id"], "name": path.name, "size": len(data), "sha256": blob["sha256"]}
    if blob["sha256"] != hashlib.sha256(data).hexdigest() or blob["size"] != len(data):
        raise Refused("The relay stored something different from the file. Not sent.")
    body.update(extra or {})
    if text:
        body["text"] = text
    return _message(root, to, "file", body, ticket, reply_to, mid)


def send_delegate(
    root: Path,
    target: str,
    title: str,
    text: str,
    checklist: list[str],
    ticket: str | None,
    group: bool = False,
    full: bool = False,
    by: str | None = None,
) -> dict:
    """by: who hands it over (the command's --by, or the detected helper): the ticket's line names them."""
    if full and not ticket:
        raise Refused("--full needs --ticket <id>.")
    if full and group:
        raise Refused("--full and --group do not go together. Use one.")
    to = resolve(root, target)
    _guard_send(root, to, ticket, None)
    if group and ticket and _DRY_RUN.get():
        raise Refused("--dry-run does not preview --group (the group card). Preview without --group.")
    if group and ticket and to.startswith("ws_") and not tickets.is_general(root, ticket):
        # only when asked for (--group): the ticket's group opens and its card is shared with the workspace
        # (chat-groups.md); a workspace that can't join gets the plain delegate, and is not left a member
        from orch import chat_groups

        try:
            return chat_groups.delegate(root, ticket, to, title, text, checklist)
        except Refused:
            pass  # any group-setup refusal: the task still goes, as a plain delegate
    body: dict = {"title": title, "text": text}
    if checklist:
        body["checklist"] = checklist
    if full and ticket:
        # opt-in per send (R3.3): the whole ticket as the same card the group shares, never more
        from orch import chat_groups

        card = chat_groups.card_of_ticket(root, ticket)
        if card is None:
            raise Refused(f"Ticket {ticket} could not be read. Nothing was sent.")
        body["ticket_card"] = chat_groups.fit_card(card)
    elif to.startswith("ws_") and (tl := ticket_line(root, ticket)):
        body["ticket_line"] = tl  # ORCH-3521: the short line by default; the whole card only with --full
    tok = _received_token(root, to, "delegate", None)
    if tok:
        body["allow_token"] = tok
    m = _message(root, to, "delegate", body, ticket)
    if ticket and not _DRY_RUN.get():
        _note_delegated(root, ticket, to, m, by)
    return m


def _note_delegated(root: Path, tid: str, to: str, m: dict, by: str | None = None) -> None:
    """The sender's ticket stays the owner: it records who holds a linked copy (ext.relay.delegated) and one
    history line. Bookkeeping: the message goes either way, so an unwritable ticket never fails it.
    by: who handed it over. ORCH-5126: without it a helper that said --by stood there as agent:unknown."""
    who = clean_untrusted(name_of(root, to), 60) or to
    by = by or tickets.current_actor()

    def op(tk):
        r = tk.setdefault("ext", {}).setdefault("relay", {})
        done = r.get("delegated") if isinstance(r.get("delegated"), list) else []
        done.append({"to": to, "message": m["id"], "at": m["created_at"]})
        r["delegated"] = done[-20:]
        tickets.add_history(tk, by, f"Handed to {who}", "relay")

    with contextlib.suppress(Refused, OSError):
        tickets.apply_op(root, tid, op, by=by)


def send_start(root: Path, target: str, key: str, text: str, ticket: str | None) -> dict:
    if not re.fullmatch(r"[a-z0-9-]{1,48}", key):
        raise Refused("A start key has lowercase letters, digits and dashes (max 48).")
    to = resolve(root, target)
    _guard_send(root, to, ticket, None)
    body = {"key": key, "text": text}
    tok = _received_token(root, to, "start", key)
    if tok:
        body["allow_token"] = tok
    return _message(root, to, "start", body, ticket)


VERDICT_FILES_MAX = 5  # message.schema.json $defs/verdict note.files
VERDICT_VOICE_MAX = 3  # note.words.voice
NOTE_WORDS_MAX, NOTE_CHANGES_MAX, NOTE_CHANGE_MAX = 2000, 20, 500  # review._note limits


def _verdict_files(root: Path, tid: str, answer_id: str, v: dict, final: bool) -> list[str]:
    """Download every recording and file of a phone verdict into the ticket's files (once per answer, see
    _save_phone_file) and return the lines the helper reads ("Photo: .orch/tickets/<tid>/files/x.jpg").
    Names come from the phone and are cleaned; nothing in a file is read here."""
    note = v.get("note") if isinstance(v.get("note"), dict) else {}
    words = note.get("words") if isinstance(note.get("words"), dict) else {}
    voice = words.get("voice") if isinstance(words.get("voice"), list) else []
    files = note.get("files") if isinstance(note.get("files"), list) else []
    atts = [
        {"blob_id": x.get("blob_id"), "kind": "voice", "name": f"voice-{i}.m4a"}
        for i, x in enumerate(voice[:VERDICT_VOICE_MAX], 1)
        if isinstance(x, dict)
    ]
    atts += [
        {k: x.get(k) for k in ("blob_id", "kind", "size")} | {"name": x.get("name") or "file"}
        for x in files[:VERDICT_FILES_MAX]
        if isinstance(x, dict)
    ]
    return [_save_phone_file(root, tid, answer_id, a, final) for a in atts]


def _note_with_files(note, saved: list[str]) -> dict:
    """The person's note with one line naming the files they added (as the dashboard's Send back does), at the
    end of their words and, when they listed changes, as one more change: the helper reads it either way.
    Their own words are kept whole: when the line with every file name does not fit the note's limits, a short
    line without the names is used (the files are in the ticket's files folder). Only a note already at the
    limits gives up its last characters for the short line."""
    n = len(saved)
    read = ". Read it first." if n == 1 else ". Read them first."
    full = f"I added {'a file' if n == 1 else f'{n} files'} to this ticket from the phone: {'; '.join(saved)}"
    full = full.rstrip(".") + read
    short = f"I added {'a file' if n == 1 else f'{n} files'} from the phone to this ticket's files{read}"

    def joined(own: str, limit: int, sep: str) -> str:
        for line in (full, short):
            if len(own) + len(sep) + len(line) <= limit or (not own and len(line) <= limit):
                return f"{own}{sep}{line}" if own else line
        return f"{own[: max(0, limit - len(short) - len(sep))].rstrip()}{sep}{short}"[:limit]

    note = dict(note) if isinstance(note, dict) else {}
    words = dict(note["words"]) if isinstance(note.get("words"), dict) else {}
    words["text"] = joined(str(words.get("text") or "").strip(), NOTE_WORDS_MAX, "\n\n")
    note["words"] = words
    changes = note.get("changes")
    if isinstance(changes, list) and changes:
        if len(changes) < NOTE_CHANGES_MAX:
            note["changes"] = [*changes, joined("", NOTE_CHANGE_MAX, "")]
        else:  # no room for one more change: the line goes with the last one
            note["changes"] = [*changes[:-1], joined(str(changes[-1]).strip(), NOTE_CHANGE_MAX, " ")]
    return note


PHONE_BLOB_MAX = 25 * 1024 * 1024
PHONE_TRIES = (
    5  # tries after a transient relay error, and at least PHONE_RETRY_SECONDS since the first failure,
)
PHONE_RETRY_SECONDS = 60  # then the last pull finishes the message without the files it could not fetch


class Transient(Refused):
    """The relay could not be reached just now: the phone message is kept and tried again on the next pull."""


def _phone_final(root: Path, mid: str) -> bool:
    """The last try of a phone message whose files could not be fetched: PHONE_TRIES tries and at least
    PHONE_RETRY_SECONDS since the first; it then goes on without those files."""
    tr = _v3_state(root)["tries"].get(mid)
    return (
        isinstance(tr, dict)
        and tr.get("n", 0) >= PHONE_TRIES
        and time.time() - float(tr.get("first", 0)) >= PHONE_RETRY_SECONDS
    )


def _phone_try_again(root: Path, mid: str) -> None:
    """Count one more try of a phone message (not marked seen, so the next pull takes it again). A state that
    cannot be read right now counts nothing: it is never saved over."""
    try:
        st = _v3_state(root)
    except Transient:
        return
    tr = st["tries"].get(mid)
    tr = tr if isinstance(tr, dict) else {"n": 0, "first": time.time()}
    st["tries"][mid] = {"n": int(tr.get("n", 0)) + 1, "first": tr.get("first")}
    st["tries"] = dict(list(st["tries"].items())[-V3_STATE_KEEP:])
    _v3_save(root, st)


def _fetch_blob(root: Path, blob_id, size, sha256=None) -> bytes | None:
    """The bytes of a phone upload, or None: bad id, over 25 MB, wrong size, a clear refusal, or (when the
    message names one) wrong sha256. No answer, 5xx or 429 raises Transient: retry later."""
    if not re.fullmatch(r"b_[a-z0-9]{16}", str(blob_id)):
        return None
    if isinstance(size, int) and not isinstance(size, bool) and size > PHONE_BLOB_MAX:
        return None
    cfg = _cfg(root)
    try:
        _, raw = net.call(
            "GET",
            f"{cfg['url']}/v1/blobs/{blob_id}",
            net.auth_headers(cfg),
            timeout=300,
            limit=PHONE_BLOB_MAX,
        )
    except Refused as e:
        if _unreachable(e):
            raise Transient(str(e)) from None  # no answer or a server error: tried again, nothing is dropped
        return None  # a clear 4xx (gone, not yours) or too big: it will never work
    if not isinstance(raw, bytes):
        return None
    if isinstance(size, int) and len(raw) != size:
        return None
    if isinstance(sha256, str) and hashlib.sha256(raw).hexdigest() != sha256.lower():
        return None
    return raw


def _save_phone_file(root: Path, tid: str, mid: str, att: dict, final: bool = False) -> str:
    """Download one attachment of a phone text into .orch/tickets/<tid>/files/ and return the line the agent
    sees. Name, kind and mime come from the phone and are not trusted: only a cleaned base name is used."""
    kind = att.get("kind")
    label = {"image": "Photo", "voice": "Voice recording"}.get(kind, "File")
    shown = _line(att.get("name", ""), 80) or "file"
    key = f"{mid}:{att.get('blob_id')}"
    st = _v3_state(root)
    if (done := st.setdefault("saved", {}).get(key)) and (root / done).is_file():
        return f"{label}: {done}"  # a retry of this message: never download or save it twice
    try:
        raw = _fetch_blob(root, att.get("blob_id"), att.get("size"), att.get("sha256"))
    except Transient:
        if not final:
            raise
        raw = None  # last try: the ticket is finished without this file
    if raw is None:
        return f"{label} {shown}: could not be downloaded."
    try:
        name = safe_name(att.get("name", ""))
    except Refused:
        name = "file"
    from orch import adapters

    with tickets.files_dir_locked(root, tid) as fdir:
        dest = _save_into(fdir, adapters.outside_name(name), raw)
    rel = dest.relative_to(root).as_posix()
    st["saved"][key] = rel
    st["saved"] = dict(list(st["saved"].items())[-V3_STATE_KEEP:])
    _v3_save(root, st)
    return f"{label}: {rel}"


def sync_groups(root: Path) -> None:
    """Group chats (chat-groups.md): host - ticket card and `closed`; member - task reports and `seen`.
    Best effort, like sync_phone_views: a relay that is down never blocks an inbox call."""
    from orch import chat_groups

    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        chat_groups.sync(root)


def sync_phone_views(root: Path, between=lambda: None) -> None:
    """Best effort: task changes of tickets the phone follows go out quietly (phone_view.sync). `between` runs
    between the parts that take long with many tickets (since: a phone's text does not wait for them)."""
    from orch import phone_find, phone_view

    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        phone_find.sync_finds(root)  # ORCH-5923: the person looks at the search on the phone
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        phone_view.sync_loads(root)  # ORCH-3541: a ticket the person opened on the phone goes first
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        phone_view.sync_open(root)
        between()
        phone_view.sync(root)
        between()
        phone_view.sync_light(root)
        between()
        phone_view.sync_reviews(root)
        between()
        phone_view.sync_cards(root)
        between()
        phone_view.sync_requests(root)
        sync_closed(root)
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        send_working(root)
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        send_sorted(root)  # ORCH-3430: where each phone text in Chat went
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        from orch import phone_inbox

        phone_inbox.send(root)  # ORCH-4005: the Inbox tab on each phone, when it changed
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        from orch import chatstate

        chatstate.sync(root)  # read on the dashboard: read on the phones too (ORCH-2596)
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        from orch import commands

        commands.sync(root)  # the state of each v2 command and every Always, to the phones (ORCH-2622)
    with contextlib.suppress(Exception):
        from orch import phone_pins

        phone_pins.sync(root)  # ORCH-3973: the Start tab's pins until the relay has the current list
    with contextlib.suppress(Exception):
        from orch import phone_spaces

        phone_spaces.sync(root)  # ORCH-4228: the open Spaces, when the list changed
        phone_spaces.sync_chats(root)  # and the Space chats a phone opened lately
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        from orch import phone_alerts

        phone_alerts.sync(root)  # tool logins, connections and keys that run out or stopped (ORCH-47)
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        from orch import phone_stuck

        phone_stuck.sync(root)  # stuck tickets, as at the top of dashboard Home (ORCH-426)
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        from orch import phone_needs

        phone_needs.sync(root)  # an add-on's Home row it marked for the phone, once (ORCH-3065)
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        from orch import notify

        notify.sync(root)  # ORCH-4150: one summary of what quiet hours held


def _hint_applied(root: Path, m: dict) -> bool:
    """A refresh-hint for a version `orch relay refresh` has already installed (or an older one)."""
    v = (m.get("body") or {}).get("version")
    have = net.read_json(net.secrets_dir(root) / "shared.json", {})
    return (
        isinstance(v, int)
        and isinstance(have, dict)
        and isinstance(have.get("version"), int)
        and v <= have["version"]
    )


def auto_refresh(root: Path) -> bool:
    """When the admin's "new settings are waiting" notice is pending, do what `orch relay refresh` does.
    The refresh marks the notices seen. Nothing pending: no call. A failed refresh keeps the notice. Never for
    a helper run of another workspace (ORCH-5873)."""
    from orch import service_guard

    if service_guard.visiting(root):
        return False
    done_ids = seen(root)
    for f in (root / ".orch" / "inbox").glob("m_*.json"):
        if f.stem in done_ids:
            continue
        m = net.read_json(f, None)
        if (
            isinstance(m, dict)
            and m.get("id") == f.stem
            and m.get("type") == "refresh-hint"
            and not _hint_applied(root, m)
        ):
            try:
                refresh(root)
            except (Refused, OSError, ValueError, TimeoutError):
                return False
            return True
    return False


# -- a handed-over task tells its result by itself (ORCH-2530) ------------------
# Owner 29 Nov: "hand-overs never send their result back". A ticket another workspace handed over (delegate or
# start) that reaches Review or Done sends that workspace one text marked result (title and summary) and the
# files marked as result. Each answers the hand-over message, so on their side it lands on the ticket the
# task came from and their helper goes on. Once per finish; a ticket opened again tells its next finish too.
PEER_RESULT_FILES = 3
PEER_RESULT_FILE_BYTES = 10 * 1024 * 1024
PEER_RESULT_SUMMARY = 1500


def _result_id(tid: str, hand_over: str, n: int, part: str = "") -> str:
    """The same id for the same finish: a second try (crash, two readers) is dropped by the relay."""
    raw = hashlib.sha256(f"{tid}:{hand_over}:{n}:{part}".encode()).digest()
    letters = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "m_" + "".join(letters[b % len(letters)] for b in raw[:16])


def _file_evidence(t: dict) -> list[dict]:
    return [
        ev
        for step in t.get("checklist") or []
        for ev in step.get("evidence") or []
        if isinstance(ev, dict) and ev.get("type") == "file"
    ]


def _result_evidence(t: dict, asked: bool = False) -> list[dict]:
    """The file evidence marked as the result. asked (ORCH-4711, a ticket made from a plain message): when
    none is marked, the files with no mark at all, never one marked check or support."""
    files = _file_evidence(t)
    marked = [ev for ev in files if ev.get("role") == "result"]
    return marked or ([ev for ev in files if not ev.get("role")] if asked else [])


def _result_files(root: Path, t: dict, asked: bool = False) -> list[Path]:
    """The files a helper marked as the result (`orch check done ... --file <f> --role result`; asked: see
    _result_evidence), newest last, at most PEER_RESULT_FILES; only copies inside the ticket's own evidence
    folder."""
    out: list[Path] = []
    for ev in _result_evidence(t, asked):
        parts = str(ev.get("ref", "")).split("/")
        if len(parts) != 5 or parts[:4] != [".orch", "tickets", t["id"], "evidence"]:
            continue
        f = root.joinpath(*parts)
        with contextlib.suppress(OSError):
            if f.is_file() and not f.is_symlink() and f.stat().st_size <= PEER_RESULT_FILE_BYTES:
                out.append(f)
    return out[-PEER_RESULT_FILES:]


def _hand_over_title(root: Path, t: dict, hand_over: str) -> str:
    """The task's title as the other workspace wrote it (its own words back to it), else our ticket's."""
    title = ""
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        b = load_message(root, hand_over).get("body") or {}
        title = " ".join(str(b.get("title") or b.get("key") or "").split())[:200]
    return title or " ".join(str(t.get("title") or "the task").split())[:200]


def _helper_not_started(t: dict) -> bool:
    """The ticket waits because its helper could not start (core's start failure, shown on Home)."""
    w = t.get("waiting_on")
    return t.get("status") == "waiting" and isinstance(w, dict) and w.get("start") is True


RESULT_FILE = "Result file of: "  # how the words of a result file start (_closes reads it on the other side)


def _send_peer_result(root: Path, t: dict, r: dict, n: int, asked: bool = False) -> str:
    """Send the files, then the text (the text last: it is what says Finished). Returns its message id.
    Raises Refused when the text itself may not go (a secret in the summary, no rule any more), and when the
    relay cannot be reached for a file or the text (_unreachable: the caller tries the whole result again)."""
    tid, to, hand_over = t["id"], r["from"], r["message"]
    title = _hand_over_title(root, t, hand_over)
    summary = " ".join(str(t.get("summary") or "").split())[:PEER_RESULT_SUMMARY]
    try:
        scan_outgoing(root, {"text": f"{title}\n{summary}"})
    except Refused as e:  # our own check, no answer of the relay: it has no status, and without one the
        e.status = 422  # callers took it for "the relay is away" and tried again for ever, saying nothing
        raise
    files = _result_files(root, t, asked)
    wanted = len(_result_evidence(t, asked))
    row = next((w for w in _directory(root) if isinstance(w, dict) and w.get("id") == to), None)
    if not ((row or {}).get("can_send") or {}).get("files"):
        files = []  # the admin's rule lets no file through: the text still goes
    sent = 0
    for i, f in enumerate(files):
        try:
            scan_blob(f.read_bytes(), root=root, name=f.name)
        except (Refused, OSError):
            continue  # a secret in the file: it stays here, the rest goes
        try:
            fid = _result_id(tid, hand_over, n, f"file{i}")
            send_file(root, to, f, f"{RESULT_FILE}{title}", tid, hand_over, mid=fid)
            sent += 1
        except Refused as e:
            if _unreachable(e):
                # ORCH-3712: no answer, a timeout or a server error is no refusal: the whole result waits for
                # the next pass (sync_peer_results), never a Finished without its file; the files that went
                # already have fixed ids, so the next pass counts them through 409
                raise
            if getattr(e, "status", None) == 409:
                sent += 1  # the relay has this file message already
            # any other refusal (a secret in the file, too big for the relay): the file stays here
        except (OSError, KeyError, TypeError):
            pass
    text = f"Finished: {title}"
    if summary:
        text += f"\n{summary}"
    if sent:
        text += f"\n{sent} result file{'s' if sent != 1 else ''} sent with it."
    if (left := wanted - sent) > 0:  # ORCH-6226: never a Finished that hides a file that stayed here
        text += f"\n{left} result file{'s' if left != 1 else ''} could not be sent."
    mid = _result_id(tid, hand_over, n)
    try:
        state = "done" if asked and (t.get("ext") or {}).get("relay", {}).get("request_message") else None
        more = {"request_state": state, "hops": relay_space.hops(r) + 1}  # it is passed on by itself
        send_text(root, to, text, tid, "result", reply_to=hand_over, view=False, mid=mid, **more)
    except Refused as e:
        if getattr(e, "status", None) != 409:  # 409: the relay has it already, that is a send
            raise
    return mid


DROPPED_TOLD_DAYS = 2  # a hand-over closed longer ago is history: an update of orch tells nobody about it


def _dropped_lately(root: Path, t: dict) -> bool:
    if t.get("status") != "dropped":
        return False
    import time

    # when it was closed, not its last change: a note on an old closed ticket must not send this to anyone
    moves = [h for h in history.lines(root, t) if str(h.get("text") or "").endswith("-> dropped")]
    at = moves[-1].get("at") if moves else t.get("updated_at")
    return time.time() - _epoch(at) < DROPPED_TOLD_DAYS * 86400


def _handed_over_here(root: Path, r: dict) -> bool:
    """The hand-over message is in this computer's own inbox, is a delegate or start, and came from the
    workspace the ticket names. ext.relay alone is never enough: a ticket file can come from somewhere else
    (sync), and a result must only ever go to the workspace that really handed the task over."""
    try:
        m = load_message(root, r["message"])
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return False
    return (
        m.get("type") in ("delegate", "start") and m.get("from") == r["from"] and m.get("id") == r["message"]
    )


NOT_SENT = "not sent"
ASKS_KEEP = 10


def add_ask(r: dict, frm: str, mid: str) -> None:
    """ORCH-4711: note in a ticket's ext.relay that it was made from message `mid` of workspace `frm`: when it
    reaches Review its result goes back there (sync_peer_results)."""
    asks = [a for a in r.get("asks") or [] if isinstance(a, dict)]
    if not any(a.get("from") == frm for a in asks):  # one answer per workspace, to its first message
        r["asks"] = [*asks, {"from": frm, "message": mid}][-ASKS_KEEP:]


def _next_ask(r: dict, msg: dict) -> None:
    """A later request about the same ticket of theirs (rule their_ticket) after its result went back: the
    next result answers that one. Before the first result a second message is part of the same request."""
    for a in r.get("asks") or []:
        if isinstance(a, dict) and a.get("from") == msg["from"] and a.get("results"):
            a["message"] = msg["id"]
            a.pop("told", None)  # result_sent stays until the ticket is opened again: no old result for it


def asked_by(root: Path, t: dict) -> list[str]:
    """The names of the workspaces whose message this ticket was made from (the start prompt names them)."""
    from orch import relayask

    r = (t.get("ext") or {}).get("relay")
    asks = r.get("asks") if isinstance(r, dict) and not relayask.guarded(root, t) else None
    out = [
        _shown_name(root, a["from"], "another workspace")
        for a in asks or []
        if isinstance(a, dict) and _asked_here(root, a) and ticket_words_for(root, a["from"])
    ]
    return list(dict.fromkeys(out))


def _asked_here(root: Path, a: dict) -> bool:
    """As _handed_over_here, for a plain text or file: it is in this computer's own inbox and came from
    exactly the workspace the ticket names."""
    try:
        m = load_message(root, a["message"])
        return m.get("from") == a["from"] and m.get("id") == a["message"] and is_peer_message(root, m)
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return False


def _told_mark(t: dict) -> str:
    """What a result says, as a short digest (no file is read): a ticket opened again and finished with the
    same words and files is not told twice, so two workspaces never thank each other in a circle."""
    files = [[ev.get("ref"), ev.get("at")] for ev in _result_evidence(t, True)]
    return hashlib.sha256(json.dumps([t.get("summary"), files]).encode()).hexdigest()[:16]


def _answer_asks(root: Path, t: dict) -> bool:
    """ORCH-4711: a ticket made from another workspace's plain message or file (by orch, from the Inbox or
    from Chat) sends its summary and files back when it reaches Review, as a handed-over task does. Once per
    finish. True when something was told or could not be sent."""
    tid, told = t["id"], False
    finished = t.get("status") in ("review", "done")
    for a in t["ext"]["relay"]["asks"]:
        if not (
            isinstance(a, dict)
            and isinstance(a.get("from"), str)
            and a["from"].startswith("ws_")
            and isinstance(a.get("message"), str)
        ):
            continue
        failed = finished and a.get("result_sent") == NOT_SENT and a.get("told") != _told_mark(t)
        if finished == bool(a.get("result_sent")) and not failed:
            continue  # told already, or at work: nothing to do (the usual case: no file is read for it)
        mid, change, line = a["message"], {}, ""
        if not finished:  # opened again: its next finish is told again
            change = {"result_sent": None}
        else:
            if not _asked_here(root, a) or _waiting_request(root, tid):
                continue  # not ours to answer, or no person here said yes to the request
            if not ticket_words_for(root, a["from"]):
                continue  # ORCH-3386: another company never gets our title, summary or files by itself
            n = a["results"] if isinstance(a.get("results"), int) else 0
            mark = _told_mark(t)
            if a.get("told") == mark:
                change = {"result_sent": "same"}
            else:
                who = _shown_name(root, a["from"], "the other workspace")
                try:
                    sent, line = _send_peer_result(root, t, a, n, asked=True), f"Result sent to {who}"
                except Refused as e:
                    if _unreachable(e):
                        continue  # the relay is away: the next pass tries again
                    sent = NOT_SENT  # tried again when the words or files are different
                    line = f"The result was not sent to {who}: {clean_untrusted(str(e), 200)}"
                change = {"result_sent": sent, "results": n + 1, "told": mark}

        def op(tk, mid=mid, change=change, line=line):
            rows = ((tk.get("ext") or {}).get("relay") or {}).get("asks") or []
            row = next((x for x in rows if isinstance(x, dict) and x.get("message") == mid), None)
            if row is None:
                return tickets.NO_WRITE
            if line and row.get("results") == change["results"]:
                return tickets.NO_WRITE  # another process told it at the same moment (the relay dropped one)
            row.update(change)
            if row["result_sent"] is None:
                del row["result_sent"]
            if line:
                tickets.add_history(tk, RECEIPT_BY, line, "relay")

        with contextlib.suppress(Refused, OSError):
            tickets.apply_op(root, tid, op, by=tickets.SYSTEM)
            told = told or bool(line)
    return told


def _tell_dropped(root: Path, t: dict, r: dict, n: int, who: str) -> bool:
    """ORCH-6226: a task handed over to us was closed here without a result. The other workspace hears it once
    (no reason, no name: those are ours), marked failure so its own helper goes on. False: the relay is away,
    the next pass tries again."""
    title = _hand_over_title(root, t, r["message"])
    text = f"Not done: {title}\nThe task was closed there without a result."
    mid = _result_id(t["id"], r["message"], n, "dropped")
    line = f"Told {who}: the task was closed without a result"
    try:
        send_text(root, r["from"], text, t["id"], "failure", reply_to=r["message"], view=False, mid=mid)
    except Refused as e:
        if _unreachable(e):
            return False
        if getattr(e, "status", None) != 409:
            why = clean_untrusted(str(e), 200)
            mid, line = NOT_SENT, f"{who} was not told that the task was closed: {why}"

    def op(tk):
        rr = tk["ext"]["relay"]
        if rr.get("dropped_sent") is not None:
            return tickets.NO_WRITE
        rr["dropped_sent"], rr["results"] = mid, n + 1  # the next round gets its own message ids
        rr.pop("failure_sent", None)
        tickets.add_history(tk, RECEIPT_BY, line, "relay")

    with contextlib.suppress(Refused, OSError):
        tickets.apply_op(root, t["id"], op, by=tickets.SYSTEM)
        return True
    return False


def sync_peer_results(root: Path) -> list[str]:
    """Tell each handed-over ticket's result once per finish, and the result of each ticket made from another
    workspace's message. Returns the ticket ids told now."""
    told: list[str] = []
    for t in tickets.list_all(root, ext="relay"):
        r = (t.get("ext") or {}).get("relay")
        if isinstance(r, dict) and isinstance(r.get("asks"), list) and _answer_asks(root, t):
            told.append(t["id"])
        if not (
            isinstance(r, dict)
            and isinstance(r.get("from"), str)
            and r["from"].startswith("ws_")
            and isinstance(r.get("message"), str)
        ):
            continue
        if r.get("several"):
            continue  # ORCH-5594: it holds another workspace's words too: a person or helper answers by hand
        finished = t.get("status") in ("review", "done")
        if finished and r.get("result_sent"):
            continue  # told already (the usual case: no file is read for it)
        dropped = _dropped_lately(root, t)  # ORCH-6226: closed as Won't do: they waited for ever
        # a result that went out already stands: closing the ticket afterwards is only tidying up
        tell_dropped = dropped and r.get("dropped_sent") is None and not r.get("result_sent")
        again_open = t.get("status") != "dropped" and r.get("dropped_sent") is not None
        if (
            not finished
            and not tell_dropped
            and not again_open
            and not r.get("result_sent")
            and (r.get("failure_sent") or not _helper_not_started(t))
        ):
            continue  # at work, or waiting: nothing to tell
        if not _handed_over_here(root, r):
            continue
        n = r.get("results") if isinstance(r.get("results"), int) else 0
        who = _shown_name(root, r["from"], "the other workspace")
        if t.get("status") == "dropped":
            if tell_dropped and _tell_dropped(root, t, r, n, who):
                told.append(t["id"])
            continue
        if again_open:  # opened again: closing it once more is told again

            def reopened(tk):
                tk["ext"]["relay"].pop("dropped_sent", None)

            with contextlib.suppress(Refused, OSError):
                tickets.apply_op(root, t["id"], reopened, by=tickets.SYSTEM)
        if not finished:
            if r.get("result_sent"):  # opened again: its next finish is told again

                def again(tk):
                    tk["ext"]["relay"].pop("result_sent", None)

                with contextlib.suppress(Refused, OSError):
                    tickets.apply_op(root, t["id"], again, by=tickets.SYSTEM)
            elif _helper_not_started(t) and not r.get("failure_sent"):
                # the helper here is dead: the workspace that handed the task over hears it once (before,
                # it waited for ever and never noticed), marked failure so its own helper is started
                title = _hand_over_title(root, t, r["message"])
                text = (
                    f"Not started: {title}\nThe helper there could not start. "
                    "The person there was told; the task waits for them."
                )
                fid = _result_id(t["id"], r["message"], n, "failure")
                try:
                    send_text(
                        root, r["from"], text, t["id"], "failure", reply_to=r["message"], view=False, mid=fid
                    )
                except Refused as e:
                    if _unreachable(e):
                        continue
                    if getattr(e, "status", None) != 409:
                        fid = "not sent"

                def failed(tk, fid=fid, who=who):
                    rr = tk["ext"]["relay"]
                    if rr.get("failure_sent"):
                        return tickets.NO_WRITE
                    rr["failure_sent"] = fid
                    if fid != "not sent":
                        tickets.add_history(
                            tk, RECEIPT_BY, f"Told {who}: the helper could not start", "relay"
                        )

                with contextlib.suppress(Refused, OSError):
                    tickets.apply_op(root, t["id"], failed, by=tickets.SYSTEM)
                    told.append(t["id"])
            continue
        if r.get("result_sent"):
            continue
        try:
            mid, line = _send_peer_result(root, t, r, n), f"Result sent to {who}"
        except Refused as e:
            if _unreachable(e):
                continue  # the relay is away: the next pass tries again
            # said once, never tried in a loop: the person sees why and can send it by hand
            mid, line = "not sent", f"The result was not sent to {who}: {clean_untrusted(str(e), 200)}"

        def mark(tk, mid=mid, line=line, n=n):
            rr = tk["ext"]["relay"]
            if rr.get("result_sent"):
                return tickets.NO_WRITE
            rr["result_sent"], rr["results"] = mid, n + 1
            rr.pop("failure_sent", None)  # a later round that cannot start is told again
            tickets.add_history(tk, RECEIPT_BY, line, "relay")

        with contextlib.suppress(Refused, OSError):
            tickets.apply_op(root, t["id"], mark, by=tickets.SYSTEM)
            told.append(t["id"])
    return told


# -- receipts and the no-answer question between workspaces (ORCH-2348) --------
# The receiver's orch answers a workspace's message by itself with one automatic text (an `ack` update with
# reply_to = that message, relay-api.md "Receipts between workspaces"): "Passed on to <KEY>" when it reached
# a ticket, "Delivered" when it waits for the person there. The sender keeps what it heard here, shows it on
# the ticket and the Relay page, and after NO_ANSWER_DAYS without an answer asks its person once.
RECEIPTS = ("run", "relay", "receipts.json")  # under .orch/ (not tracked by git)
RECEIPTS_KEEP = 500
NO_ANSWER_DAYS = 3
NO_ANSWER_LOOK_BACK_DAYS = 30  # an older message is not asked about any more
NO_ANSWER_KIND = "relay:no-answer"
NO_ANSWER_OPTIONS = ("Ask again", "Keep waiting", "Go on without an answer")
RECEIPT_BY = "agent:relay"
_PASSED_ON = re.compile(r"Passed on to (Chat|a ticket|[A-Z0-9]{2,4}-[1-9][0-9]{0,8})")


def receipts(root: Path) -> dict:
    """{given: {<their message>: at}, got: {<our message>: {state, where, at}},
    asked: {<ticket>/<workspace>: {message, question, at}}, declined: {<their task>: at},
    read: {<workspace>: {id, at, read_at}}} (ORCH-3017: read up to our message `id`, sent `at`)."""
    data = net.read_json(root.joinpath(".orch", *RECEIPTS), {})
    data = data if isinstance(data, dict) else {}
    return {
        k: data[k] if isinstance(data.get(k), dict) else {}
        for k in ("given", "got", "asked", "declined", "read", "request")
    }


def _receipts_edit(root: Path, fn) -> None:
    """Under relay.lock (the caller holds it). The oldest entries go when a list is full."""
    data = receipts(root)
    fn(data)
    for k in data:
        data[k] = dict(list(data[k].items())[-RECEIPTS_KEEP:])
    p = root.joinpath(".orch", *RECEIPTS)
    p.parent.mkdir(parents=True, exist_ok=True)
    net.write_atomic(p, json.dumps(data, indent=1).encode("utf-8"), True)


def receipt_label(rec) -> str | None:
    """The words for a receipt we got, about the other workspace: "On their ticket ORCH-12", "In their Chat"
    or "Delivered". The fixed wire text ("Passed on to Chat") did not say whose Chat (r-1130-1253-ws-6)."""
    if not isinstance(rec, dict):
        return None
    if rec.get("state") == "passed_on":
        where = str(rec.get("where") or "")
        if where == "Chat":
            return "In their Chat"
        if where != "a ticket" and _PASSED_ON.fullmatch(f"Passed on to {where}"):
            return f"On their ticket {where}"
        return "On one of their tickets"
    return {
        "delivered": "Delivered",
        "inbox": "In their Inbox",
        "declined": DECLINED,
        "allowed": ALLOWED,
        "failed": NOT_STARTED,
        "result": FINISHED,
        "not_delivered": NOT_CONFIRMED,
        "undelivered": NOT_DELIVERED,
    }.get(rec.get("state"))


ALLOWED = "Allowed"  # ORCH-2530: their person allowed the task we handed over (it runs there now)
NOT_STARTED = "Not started"  # ORCH-2530: their helper could not start; their person was told
FINISHED = "Finished"  # ORCH-2530: its result came back


def _note_task_state(root: Path, m: dict, state: str) -> None:
    """Under relay.lock: a task we handed over was allowed, or its result came back (`m` answers it). Kept
    with the receipts, so the conversation stops saying "Waiting for <name>"; said once on our ticket."""
    if not isinstance(m.get("reply_to"), str):
        return
    e = _receipt_for(root, m)
    if e is None or e.get("type") not in ("delegate", "start"):
        return
    changed = []

    def keep(data):
        old = data["got"].get(e["id"])
        order = ("delivered", "allowed", "failed", "result")
        if isinstance(old, dict) and (
            old.get("state") == "declined"
            or old.get("state") in order
            and state in order
            and order.index(old["state"]) >= order.index(state)
        ):
            return
        data["got"][e["id"]] = {"state": state, "at": tickets.now(), "from": m["from"]}
        changed.append(1)

    _receipts_edit(root, keep)
    if changed and state == "allowed" and isinstance(e.get("ticket"), str):
        who = _shown_name(root, m["from"], "the other workspace")
        with contextlib.suppress(Refused, OSError, ValueError, KeyError):
            tickets.apply_op(
                root,
                e["ticket"],
                lambda t: tickets.add_history(t, RECEIPT_BY, f"Task for {who}: {ALLOWED}", "relay"),
                by=tickets.SYSTEM,
            )


DECLINED = "Declined"  # relay-api.md "Receipts between workspaces": the one fixed line for a declined task


def _tell_declined(root: Path, mid: str) -> None:
    """ORCH-2189 (RP4 A): the person here pressed Decline on a workspace's 1:1 task. The sender hears it once,
    in one fixed line (no reason, no name); before, its page said "Waiting for <Name>" for ever. A group's
    task has its own note (chat_groups.denied). Never fails the Decline itself."""
    first: list[str] = []

    def mark(data):
        if mid not in data["declined"]:
            data["declined"][mid] = tickets.now()
            first.append(mid)

    try:
        msg = load_message(root, mid)
        frm = msg.get("from")
        if msg.get("type") not in ("delegate", "start") or msg_group(msg):
            return
        if not (isinstance(frm, str) and frm.startswith("ws_")):
            return
        with locked(root):
            _receipts_edit(root, mark)
        if not first:
            return
        from orch import chat

        body = {"text": DECLINED, "update": {"kind": "ack"}, "general": True, "day": chat.day_key(root)}
        _message(root, frm, "text", body, None, mid)
    except Refused:
        pass  # a one-way pair, or the message is gone: nothing to tell, nothing wrong
    except (OSError, ValueError, KeyError, TypeError) as e:
        log_send_failure(root, "the note that a task was declined", e)


IN_INBOX = "In the Inbox"  # ORCH-4711: a file waits there for a person to put it on a ticket
PLACED_LOOK_BACK = 2 * 86400  # seconds: an item put on a ticket longer ago is not told any more


def tell_placed(root: Path) -> list[str]:
    """ORCH-4711: a file of another workspace that waited in the Inbox is on a ticket now (a person or helper
    put it there): its sender hears which one, once. Here and not in the put itself, so a click never waits
    for the relay. Returns the message ids told."""
    from orch import inbox_sorted

    told: list[str] = []
    given = receipts(root)["given"]
    for e in inbox_sorted.items(root) if given else []:  # nothing ever came from a workspace: no list read
        mid, tid = e.get("relay_message"), (e.get("ticket") or {}).get("id")
        if not (isinstance(mid, str) and tid and e.get("source") == "workspace") or mid in told:
            continue
        age = _age_seconds(e.get("at"))
        if age is None or age > PLACED_LOOK_BACK or f"{mid}/placed" in given:
            continue
        with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
            msg = load_message(root, mid)
            if msg.get("from") == e.get("from") and is_peer_message(root, msg):
                _give_receipt(root, msg, tid, False, passed=True, step="/placed")
                told.append(mid)
    return told


def _give_receipt(
    root: Path,
    msg: dict,
    tid: str | None,
    general: bool,
    passed: bool,
    words: str = "Delivered",
    step: str = "",
    state: str | None = None,
) -> None:
    """The receiver's side, once per message and step (marked before it goes out; the outbox keeps it while
    the relay is away). Never fails the handling of the message itself. The words are fixed: no title, no
    content. words: what a message not passed on says. step: "/placed" for the second one, when it left the
    Inbox."""
    mid, first = msg["id"], []
    key = mid + step

    def mark(data):
        if key not in data["given"]:
            data["given"][key] = tickets.now()
            first.append(key)

    try:
        if key in receipts(root)["given"]:
            return  # the usual case for a task that still waits: no lock, no write
        with locked(root):
            _receipts_edit(root, mark)
        if not first:
            return
        where = "Chat"
        if not general:
            where = str(tickets.load(root, tid).get("key") or "") if tid else ""
            if not _PASSED_ON.fullmatch(f"Passed on to {where}"):
                where = "a ticket"
        body: dict = {"text": f"Passed on to {where}" if passed else words, "update": {"kind": "ack"}}
        if state:  # ORCH-6261: where their request stands (relay-api.md "Where a request stands")
            body["request_state"] = state
        if general or not tid or step:
            # step: a file put on a ticket names it in words only. With its id the sent log would link
            # that workspace to it (_linked_to), and its next message would reach a ticket of ours unasked
            from orch import chat

            body["general"], body["day"] = True, chat.day_key(root)
            _message(root, msg["from"], "text", body, None, mid)
        else:
            _message(root, msg["from"], "text", body, tid, mid)
    except Refused:
        pass  # the relay does not let us write to that workspace (a one-way pair): no receipt, nothing wrong
    except (OSError, ValueError, KeyError, TypeError) as e:
        log_send_failure(root, "the receipt for a workspace's message", e)


NOT_DELIVERED = "Not delivered"  # ORCH-3386: the partner's relay did not take it (relay-partners.md 10.5)
PARTNER_WHY = {
    "gave_up": "their relay could not be reached for 6 days",
    "link_off": "the link to them is off on your relay",
    "partner_removed": "they are no longer a partner of your relay",
    "no_link": "their admin does not let texts in on this link",
    "too_old": "it was more than 7 days old when it got there",
    "not_allowed": "their relay takes only plain texts",
    "unknown_key": "this workspace has a new key and must be shared again by your admin",
}


def _is_partner_failure(m: dict) -> bool:
    """The relay's own note that a text to a partner's workspace ended without being delivered."""
    body = m.get("body")
    return (
        m.get("type") == "control"
        and m.get("from") == "admin"
        and isinstance(body, dict)
        and body.get("control") == "partner_failed"
        and isinstance(m.get("reply_to"), str)
    )


def _note_partner_failure(root: Path, m: dict) -> str:
    """Under relay.lock: the message shows "Not delivered", its ticket gets one line and its helper hears it
    once. A receipt of ours that did not arrive changes nothing and is not mentioned."""
    from orch import relay_view

    e = next((x for x in reversed(relay_view._sent(root)) if x.get("id") == m["reply_to"]), None)
    if e is None or e.get("update") in ("ack", "working"):
        return "a note about a message this workspace no longer has"
    if (receipts(root)["got"].get(e["id"]) or {}).get("state") == "undelivered":
        return "a note this workspace has already"
    why = PARTNER_WHY.get(str(m["body"].get("why") or ""), "their relay refused it")
    who = _shown_name(root, str(e.get("to") or ""), "the other company")
    line = f"Message to {who}: {NOT_DELIVERED} ({why})"
    _request_failed(root, e)
    tid = e.get("ticket")
    if isinstance(tid, str):
        with contextlib.suppress(Refused, OSError, ValueError, KeyError):
            tickets.apply_op(
                root,
                tid,
                lambda t: tickets.add_history(t, RECEIPT_BY, line, "relay"),
                by=tickets.SYSTEM,
            )
            if tickets.load(root, tid).get("status") not in ("done", "dropped"):
                runs.pending_add(
                    root,
                    tid,
                    RECEIPT_BY,
                    "message",
                    # their name is their own words: only the id stands in a line a helper reads as orch's
                    f"Your message {e['id']} to another company's workspace ({e['to']}) was not delivered: "
                    f"{why}. "
                    "Do not wait for an answer to it.",
                    "relay",
                    "p_" + m["id"][2:],
                )
    # last: after a crash in between, the next pull says it again rather than never
    _receipts_edit(
        root,
        lambda data: data["got"].update(
            {e["id"]: {"state": "undelivered", "at": tickets.now(), "from": e["to"]}}
        ),
    )
    return line


def _is_receipt(m: dict) -> bool:
    """A workspace's automatic `ack` text about one message (reply_to): a receipt, never work to pass on."""
    frm, body = m.get("from"), m.get("body")
    if m.get("type") != "text" or not isinstance(frm, str) or not frm.startswith("ws_"):
        return False
    upd = body.get("update") if isinstance(body, dict) else None
    return (
        isinstance(upd, dict)
        and upd.get("kind") == "ack"
        and isinstance(m.get("reply_to"), str)
        and not msg_group(m)
    )


def _receipt_for(root: Path, m: dict) -> dict | None:
    """The sent-log line a receipt is about: only a message we sent to exactly that workspace counts."""
    from orch import relay_view

    for e in reversed(relay_view._sent(root)):
        if e.get("id") == m["reply_to"] and e.get("to") == m["from"] and not e.get("update"):
            return e
    return None


def _apply_receipt(root: Path, m: dict, e: dict) -> str:
    """Under relay.lock: keep what the other workspace says happened to our message and say it once on the
    ticket the message was about. Its words are data (R3.2): only the fixed forms are taken, else Delivered.
    Passed on and Declined are never turned back into Delivered."""
    from orch import relayask

    relayask.note_state(root, m)
    text = " ".join(clean_untrusted(str(m["body"].get("text") or ""), 80).split())
    if text == READ:
        return _apply_read(root, m, e)
    hit = _PASSED_ON.fullmatch(text)
    # Declined counts only for a task we handed over (ORCH-2189); for anything else it is just Delivered
    declined = text == DECLINED and e.get("type") in ("delegate", "start")
    state = "passed_on" if hit else "declined" if declined else "inbox" if text == IN_INBOX else "delivered"
    rec = {"state": state, "at": tickets.now(), "from": m["from"]}
    if hit:
        rec["where"] = hit.group(1)
    changed = []

    def keep(data):
        old = data["got"].get(e["id"])
        # passed on and declined are final; Delivered never comes back over either
        if isinstance(old, dict) and old.get("state") in (
            "passed_on",
            "declined",
            "allowed",
            "failed",
            "result",
            rec["state"],
        ):
            return
        if isinstance(old, dict) and old.get("state") == "inbox" and state == "delivered":
            return
        data["got"][e["id"]] = rec
        changed.append(1)

    _receipts_edit(root, keep)
    label = receipt_label(rec)
    who = _shown_name(root, m["from"], "the other workspace")
    if changed and isinstance(e.get("ticket"), str):
        with contextlib.suppress(Refused, OSError, ValueError, KeyError):
            tickets.apply_op(
                root,
                e["ticket"],
                lambda t: tickets.add_history(t, RECEIPT_BY, f"Message to {who}: {label}", "relay"),
                by=tickets.SYSTEM,
            )
        if state == "declined":
            with contextlib.suppress(Refused, OSError, ValueError, KeyError):
                _hand_back_declined(root, m, e)
    return f"{who}: {label}"


def _hand_back_declined(root: Path, m: dict, e: dict) -> None:
    """Under relay.lock (ORCH-5722): the task we handed over was declined there, so the ticket that asked
    gets it back: one line for its helper and a pickup, so the next pass starts that helper with the news,
    as for Not started. Before, the ticket kept waiting and nobody was told. The title is our own (the sent
    log's); of them only the id stands in a line a helper reads as orch's."""
    tid = e["ticket"]
    if tickets.load(root, tid).get("status") in ("done", "dropped"):
        return
    title = _line(str(e.get("preview") or "the task"), 120)
    runs.pending_add(
        root,
        tid,
        RECEIPT_BY,
        "message",
        f"Declined: {title}\n"
        f"The person at the other workspace ({e['to']}) declined the task you handed over (message "
        f"{e['id']}). Nobody works on it there: do not wait for its result. Go on without it, or ask your "
        "person what to do instead.",
        "relay",
        "p_" + m["id"][2:],
    )
    rec = {"from": m["from"], "ticket": tid, "general": False, "at": tickets.now(), "rule": "reply"}
    _pickups_edit(root, lambda data: data.setdefault(m["id"], {**rec, "receipt": True}))


NOT_CONFIRMED = "Not confirmed"  # the relay knows only that no receipt of it arrived


def _apply_not_delivered(root: Path, m: dict) -> str:
    """Under relay.lock (ORCH-4802): the relay dropped messages of ours after 90 days without the
    receiver confirming them. Kept with the receipts (the conversation reads Not confirmed) and said once
    on each ticket."""
    from orch import relay_view

    named = m.get("body", {}).get("ids")
    ids = {str(i) for i in named} if isinstance(named, list) else {str(m.get("reply_to"))}
    # ORCH-5409: also the short lines: the note comes long after the message left every conversation
    sent = relay_view._sent(root, short=True)
    lost = {x["id"]: x for x in sent if x.get("id") in ids and not x.get("update")}
    if not lost:
        return "a note about a message this workspace did not send"
    at = tickets.now()
    told: dict = {}

    def keep(data):
        for i, e in lost.items():
            old = data["got"].get(i)
            read = data["read"].get(e["to"])
            seen_by_them = str(read.get("at") or "") if isinstance(read, dict) else ""
            # a receipt or read mark that says more than Delivered stays: their answer to our ack was lost,
            # not the message
            if isinstance(old, dict) and old.get("state") != "delivered":
                continue
            if len(seen_by_them) == 20 and not _later(e.get("at"), seen_by_them):
                continue
            data["got"][i] = {"state": "not_delivered", "at": at, "from": e["to"]}
            told[i] = e

    _receipts_edit(root, keep)
    if not told:
        return "a note that a message was not confirmed: their receipt is here already"
    lost = told
    for e in lost.values():
        _request_failed(root, e)
    first = next(iter(lost.values()))
    who = _shown_name(root, first["to"], "the other workspace")
    what = "Message" if len(lost) == 1 else f"{len(lost)} messages"
    line = f"{what} to {who}: {NOT_CONFIRMED} as received in 90 days"
    for tid in {e["ticket"] for e in lost.values() if isinstance(e.get("ticket"), str)}:
        with contextlib.suppress(Refused, OSError, ValueError, KeyError):
            tickets.apply_op(
                root,
                tid,
                lambda t: tickets.add_history(t, RECEIPT_BY, line, "relay"),
                by=tickets.SYSTEM,
            )
    return line


READ = "Read"  # ORCH-3017: their person read the conversation up to this message (relay-api.md "Receipts")


def _apply_read(root: Path, m: dict, e: dict) -> str:
    """Under relay.lock: the other workspace's person read our messages to it up to `e` (a read mark: it only
    moves forward, by the time we sent the message). Shown on the messages, never a line on the ticket."""
    at = str(e.get("at") or "")

    def keep(data):
        old = data["read"].get(m["from"])
        if isinstance(old, dict) and len(str(old.get("at") or "")) == 20 and not _later(at, old["at"]):
            return  # the mark only grows
        data["read"][m["from"]] = {"id": e["id"], "at": at, "read_at": tickets.now()}

    _receipts_edit(root, keep)
    return f"{_shown_name(root, m['from'], 'the other workspace')}: {READ}"


def read_by(root: Path, ws: str) -> str:
    """When we sent the newest of our messages the other workspace's person has read ("" = none known)."""
    rec = receipts(root)["read"].get(ws)
    return str(rec.get("at") or "") if isinstance(rec, dict) else ""


def tell_read(root: Path, ws: str, mid: str) -> None:
    """ORCH-3017: our person read the conversation with workspace `ws` up to its message `mid`: its sender
    hears it once, in one fixed line (`ack`, reply_to = that message, no content). A newer orch shows "Read"
    on its messages; an older one reads the unknown line as Delivered. Never fails the read itself."""
    try:
        from orch import chat

        body = {"text": READ, "update": {"kind": "ack"}, "general": True, "day": chat.day_key(root)}
        _message(root, ws, "text", body, None, mid)
    except Refused:
        pass  # not connected, or a one-way pair: nothing to tell, nothing wrong
    except (OSError, ValueError, KeyError, TypeError) as e:
        log_send_failure(root, "the note that a message was read", e)


def _request_failed(root: Path, e: dict) -> None:
    """ORCH-6261: a request (or a message that waits for an answer) did not get there: the ticket shows it."""
    from orch import relayask

    if e.get("id") in receipts(root)["request"] or e.get("watch"):
        relayask.put_state(root, e, "failed")


def _later(a, b) -> bool:
    """ISO stamp a is after b (both as orch writes them; anything else: no)."""
    return isinstance(a, str) and isinstance(b, str) and len(a) == len(b) == 20 and a > b


def _answered(root: Path, e: dict, picked: list[dict]) -> bool:
    """A message from that workspace came after ours and reached the same ticket, or names ours as the one
    it answers. A receipt is not an answer."""
    for p in picked:
        if p.get("receipt") or p.get("from") != e["to"] or not _later(p.get("at"), e.get("at")):
            continue
        if p.get("ticket") == e.get("ticket"):
            return True
        got = net.read_json(root / ".orch" / "inbox" / f"{p['id']}.json", None)
        if isinstance(got, dict) and got.get("reply_to") == e["id"]:
            return True
    return False


def no_answer(root: Path) -> list[dict]:
    """Our texts and files to another workspace, about a ticket that is still open, that have had no answer
    for NO_ANSWER_DAYS: the newest one per ticket and workspace, each with `days`. Local files only."""
    from orch import relay_view

    newest: dict[tuple, dict] = {}
    for e in relay_view._sent(root):
        # `watch`: record_sent marks the lines an answer is looked for (never a group copy or a status note)
        if e.get("watch") is True and isinstance(e.get("ticket"), str) and isinstance(e.get("id"), str):
            newest[(e["ticket"], e["to"])] = e
    out, picked, waiting = [], None, None
    for e in newest.values():
        age = _age_seconds(e.get("at"))
        if age is None or not NO_ANSWER_DAYS * 86400 <= age <= NO_ANSWER_LOOK_BACK_DAYS * 86400:
            continue
        try:
            t = tickets.load(root, e["ticket"])
        except (Refused, ValueError, OSError):
            continue
        if t.get("general") is True or t.get("status") in ("done", "dropped"):
            continue
        if waiting is None:
            waiting = {m.get("id") for m in outbox_list(root)}
        if e["id"] in waiting:
            continue  # it never left this computer: that is "Not sent yet", not a missing answer
        if (receipts(root)["got"].get(e["id"]) or {}).get("state") == "undelivered":
            continue  # ORCH-3386: their relay never took it, and the ticket says so already
        picked = pickups(root) if picked is None else picked
        if not _answered(root, e, picked):
            out.append({**e, "days": int(age // 86400)})
    return out


def ask_no_answer(root: Path) -> list[str]:
    """A missing answer becomes ONE question for the person on the ticket the message was about (instead of
    a helper looking again and again), once per message. Returns the ticket ids asked on."""
    due = no_answer(root)
    if not due:
        return []
    asked_on = []
    with locked(root):
        asked = receipts(root)["asked"]
        for e in due:
            key = f"{e['ticket']}/{e['to']}"
            if (asked.get(key) or {}).get("message") == e["id"]:
                continue
            try:
                t = tickets.load(root, e["ticket"])
                qid = next(
                    (
                        q["id"]
                        for q in t.get("questions") or []
                        if q.get("kind") == NO_ANSWER_KIND and q.get("answer") is None
                    ),
                    None,
                )
                if qid is not None and any(
                    k != key and isinstance(v, dict) and v.get("question") == qid
                    for k, v in receipts(root)["asked"].items()
                ):
                    # the open question is about another workspace on this ticket: this one is not noted as
                    # asked under it (their answer would tell the helper to take that question back); it gets
                    # its own question once that one is closed
                    continue
                if qid is None:  # one such question per ticket at a time
                    who = _shown_name(root, e["to"], "the other workspace")
                    said = _line(e.get("preview") or "", 120)
                    got = receipt_label(receipts(root)["got"].get(e["id"]))
                    _, q = tickets.ask(
                        root,
                        e["ticket"],
                        f"No answer from {who} for {e['days']} days."
                        + (f' You wrote: "{said}".' if said and said != "-" else "")
                        + f" {got}." * bool(got)
                        + " What now?",
                        list(NO_ANSWER_OPTIONS),
                        NO_ANSWER_OPTIONS[0],
                        RECEIPT_BY,
                        kind=NO_ANSWER_KIND,
                    )
                    qid = q["id"]
                    asked_on.append(e["ticket"])
            except (Refused, OSError, ValueError, KeyError, TypeError) as err:
                log_send_failure(root, "the question about a missing answer", err)
                continue

            def keep(data, key=key, e=e, qid=qid):
                data["asked"][key] = {"message": e["id"], "question": qid, "at": tickets.now()}

            _receipts_edit(root, keep)
    return asked_on


def _open_no_answer(root: Path, tid: str, frm: str) -> str | None:
    """The id of the still open question about a missing answer from `frm` on this ticket, else None."""
    rec = receipts(root)["asked"].get(f"{tid}/{frm}")
    if not isinstance(rec, dict) or not isinstance(rec.get("question"), str):
        return None
    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        for q in tickets.load(root, tid).get("questions") or []:
            if q.get("id") == rec["question"] and q.get("kind") == NO_ANSWER_KIND and q.get("answer") is None:
                return q["id"]
    return None


TOGETHER_S = 120  # ORCH-4702: files sent this soon after a request's first message belong to it


def _sent_together(root: Path, msg: dict) -> str | None:
    """ORCH-4702: the ticket of the request this file was sent together with: one made here from a message of
    the same workspace (a new request, or a task it handed over) at most TOGETHER_S before this file. Counted
    from that ticket's FIRST message, by when they were sent, so a steady trickle never melts together and a
    computer that was off sorts the same way. The newest one when there are several; never a closed one."""
    sent = _epoch(msg.get("created_at"))
    best: tuple[float, str] | None = None
    if not sent:
        return None
    for t in tickets.list_all(root, ext="relay"):
        r = (t.get("ext") or {}).get("relay") or {}
        first = r.get("request_message") or r.get("message")
        if r.get("from") != msg["from"] or t.get("status") in tickets.CLOSED or not isinstance(first, str):
            continue
        if first == msg["id"]:  # a re-run after a crash: its own ticket, found again as the new request it is
            return None
        with contextlib.suppress(Refused, OSError, ValueError, KeyError):
            at = _epoch(load_message(root, first).get("created_at"))
            if at and 0 <= sent - at <= TOGETHER_S and (best is None or at > best[0]):
                best = (at, t["id"])
    return best[1] if best else None


def _files_room(root: Path, frm: str, size) -> bool:
    """Whether one more file of this workspace fits today: the Inbox's own daily room for a workspace
    (inbox_drop.LIMITS), counted over what reached a ticket and what waits. Over it the request still gets its
    ticket; only the file stays on the relay, to fetch by hand."""
    from orch import inbox_drop, inbox_sorted

    cap_n, cap_b = inbox_drop.LIMITS["workspace"]
    day, n, total = tickets.local_day(), 0, size if isinstance(size, int) else 0
    for e in inbox_sorted.items(root):
        if e.get("from") == frm and e.get("files") and tickets.local_day(e.get("came_at")) == day:
            n += 1
            total += sum(f["size"] for f in e["files"] if isinstance(f.get("size"), int))
    return n < cap_n and total <= cap_b


def _request_file(root: Path, msg: dict) -> bytes | None:
    """The bytes of a request's file, or None (over 25 MB, over today's room, gone, not what was sent: the
    ticket says how to fetch it). No answer from the relay: OSError, so the next pull tries again."""
    body = msg["body"]
    if not _files_room(root, msg["from"], body.get("size")):
        return None
    try:
        return _fetch_blob(root, body.get("blob_id"), body.get("size"), body.get("sha256"))
    except Transient as e:
        raise OSError(str(e)) from None


NOT_FETCHED = "too big, too many today, or not there any more"
NOT_THIS_KIND = "a kind of file that is not put on a ticket by itself"
NOT_ITS_NAME = "empty, or not what its name says"
NOT_SAVED = "it could not be saved"
_ZIP = (b"PK\x03\x04", b"PK\x05\x06")  # a zip, an empty zip


def _other_text(data: bytes) -> bool:
    """Text or a table in another encoding than UTF-8 (an Excel export): UTF-16 with its mark, or bytes with
    no NUL in them that do not start like a document, a picture or a recording."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        with contextlib.suppress(UnicodeDecodeError):
            return "\x00" not in data.decode("utf-16")
    kinds = (tickets.ATTACH_ORIGINALS, tickets.ATTACH_IMAGES, tickets.ATTACH_AUDIO)
    known = tuple(mark for kind in kinds for marks in kind.values() for mark in marks)
    return bool(data) and b"\x00" not in data and not data.startswith(known)


_FILE_MARKER = re.compile(r"\((?=\s*(?:on this ticket as|the file is not on this ticket))")


def _no_file_marker(words: str) -> str:
    return _FILE_MARKER.sub("[", words)


def _attach_request_file(
    root: Path, tid: str, name: str, data: bytes | None, by: str = tickets.SYSTEM
) -> tuple[str | None, str]:
    """Put a request's file on its ticket, byte for byte: (its name there, "") or (None, why not). Nobody
    clicked for it, so it takes attach's short lists (ORCH-4967) and on purpose only two things more: a zip
    (nothing in it runs until someone unpacks it) and text or a table that is not UTF-8. Everything else (a
    program, a shortcut, an Office file with macros, a web page, an SVG, code, a file that is not what its
    name says) stays on the relay: the ticket says how to fetch it. A re-run after a crash finds the same
    bytes under the same name and keeps them. `by`: whom the ticket's line names (its sender)."""
    if data is None or len(data) > tickets.ATTACH_MAX:
        return None, NOT_FETCHED
    from orch import adapters

    try:
        final = tickets.attach_name(name, any_type=True)  # only the name; the kind is decided right below
    except Refused:
        return None, NOT_THIS_KIND
    ext = final.rpartition(".")[2]
    text = ext in tickets.ATTACH_TEXT
    listed = text or any(
        ext in k for k in (tickets.ATTACH_IMAGES, tickets.ATTACH_AUDIO, tickets.ATTACH_ORIGINALS)
    )
    if not listed and ext != "zip":
        return None, NOT_THIS_KIND
    if ext == "zip" and not data.startswith(_ZIP):
        return None, NOT_ITS_NAME
    final = adapters.outside_name(final)  # the name it is saved under, never the one that was sent
    try:
        if listed:
            tickets.check_attach(final, data)
        plain = False
    except Refused:
        if not (text and _other_text(data)):
            return None, NOT_ITS_NAME
        plain = True  # attach takes UTF-8 only: saved as a plain file in the same folder
    with contextlib.suppress(Refused, OSError, ValueError):
        for f in tickets.artifacts_dir(root, tid).iterdir():
            same = f.is_file() and not f.is_symlink() and f.stat().st_size == len(data)
            same = same and f.suffix == Path(final).suffix and f.stem.startswith(Path(final).stem)
            if same and f.read_bytes() == data:
                return f.name, ""
    with contextlib.suppress(Refused, OSError, ValueError):
        if plain:
            return _save_into(tickets.artifacts_dir(root, tid), final, data).name, ""
        kept = tickets.attach(
            root,
            tid,
            final,
            data,
            tickets.SYSTEM,
            originals=True,
            any_type=ext == "zip",
            outside=True,
            line_by=by,
        )
        return kept["name"], ""
    return None, NOT_SAVED


_WIN_RESERVED = re.compile(
    r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])(\..*)?$", re.I
)


def safe_name(name: str) -> str:
    """Base name only; characters Windows refuses become _, reserved device names get a leading _."""
    name = clean_untrusted(str(name), 1000)  # the same cleaning as the inbox line: saved name == shown name
    base = re.split(r"[\\/]", name)[-1].strip().strip(". ")
    base = re.sub(r'[<>:"|?*\x00-\x1f]', "_", base)
    if not base:
        raise Refused("The file has no usable name (it was empty or only invisible characters). Not saved.")
    if _WIN_RESERVED.match(base):
        base = "_" + base
    if len(base.encode("utf-8")) <= 200:
        return base
    # too long: the front is cut, the ending stays (a .pdf saved without it opens with no program)
    stem, dot, ext = base.rpartition(".")
    ext = dot + ext if stem and 0 < len(ext.encode("utf-8")) <= 20 and " " not in ext else ""
    stem = (stem if ext else base).encode("utf-8")[: 200 - len(ext.encode("utf-8"))].decode("utf-8", "ignore")
    return (stem.rstrip(". ") or "_") + ext


def _save_received(root: Path, name: str, raw: bytes) -> Path:
    """received/<name>; a clash gets ' (2)', ' (3)' ... before the extension (created with O_EXCL)."""
    d = root / "received"
    if d.is_symlink():
        raise Refused("received is a link. Not saving.")
    if d.exists() and not d.is_dir():
        raise Refused(
            "There is a file called received in this folder. Move it away so downloads can go there."
        )
    d.mkdir(exist_ok=True)
    return _save_into(d, name, raw)


def _save_into(d: Path, name: str, raw: bytes) -> Path:
    """<d>/<name> (d exists and is not a link); a clash gets ' (2)', ' (3)' ... (created with O_EXCL)."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    else:
        ext = "." + ext
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for n in range(1, 1000):
        dest = d / (name if n == 1 else f"{stem} ({n}){ext}")
        try:
            fd = os.open(dest, flags, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        return dest
    raise Refused("Too many files with that name in received/.")


def received_file(root: Path, mid: str) -> tuple[str, bytes]:
    """The file another workspace sent with message `mid`, fetched from the relay and checked against the
    message: (the name it is saved under, its bytes). Nothing is written. The one fetch behind `orch relay
    download` and a page's file link (ORCH-5126)."""
    msg = load_message(root, mid)
    if msg.get("type") != "file":
        raise Refused(f"{mid} is not a file message.")
    b = msg["body"]
    if not re.fullmatch(r"b_[a-z0-9]{16}", str(b.get("blob_id", ""))):
        raise Refused("The message has no valid blob id.")
    cfg = _cfg(root)
    _, raw = net.call("GET", f"{cfg['url']}/v1/blobs/{b['blob_id']}", net.auth_headers(cfg), timeout=300)
    if len(raw) != b.get("size") or hashlib.sha256(raw).hexdigest() != b.get("sha256"):
        raise Refused("The downloaded file does not match the message (size or sha256). Not saved.")
    from orch import adapters

    return adapters.outside_name(safe_name(b["name"])), raw


def download(root: Path, mid: str) -> Path:
    name, raw = received_file(root, mid)
    return _save_received(root, name, raw)


# ---- refresh ------------------------------------------------------------------------------------


def _safe_rel(rel: str) -> Path:
    if (
        not isinstance(rel, str)
        or not rel
        or rel.startswith(("/", "\\"))
        or "\\" in rel
        or "\x00" in rel
        or re.match(r"^[A-Za-z]:", rel)
    ):
        raise Refused(f"unsafe path {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or any(":" in p for p in parts):
        raise Refused(f"unsafe path {rel!r}")
    return Path(*parts)


def _snapshot(root: Path) -> dict:
    _, snap = _api(root, "GET", "/v1/refresh")
    if not isinstance(snap, dict) or not isinstance(snap.get("version"), int):
        raise Refused("The relay sent an unreadable snapshot. Nothing changed.")
    return snap


def _applied_version(root: Path):
    """The version of the last refresh that went in whole (shared.json), else None."""
    d = net.read_json(net.secrets_dir(root) / "shared.json", None)
    return d.get("version") if isinstance(d, dict) else None


def _after_release(root: Path, notes: list[dict]) -> None:
    """What a refresh let in or refused of the messages that waited for the relay's list (ORCH-5606). They
    are acked already, so this is their only chance: a released one is journaled (`orch relay inbox --since`
    and every watcher hear of it), a late delegate or start is answered Not started. Never fails a refresh."""
    try:
        d = root / ".orch" / "inbox"
        let_in = []
        for n in notes:
            if n.get("result") == "released":
                m = net.read_json(d / f"{n['id']}.json", None)
                if isinstance(m, dict) and m.get("id") == n["id"]:
                    let_in.append(m)
            elif isinstance(n.get("message"), dict):
                _tell_expired(root, n["message"])
        if let_in:
            _journal(root, let_in)
    except (Refused, OSError, ValueError, KeyError, TypeError) as e:
        log_send_failure(root, "the messages a refresh let in", e)


def refresh(root: Path) -> str:
    """Apply the full snapshot whole or not at all. Returns a plain-words line."""
    # a cut phone the relay still lists: try again (ORCH-1162), before the snapshot, so it shows the result
    people.drop_cut_phones(root)
    had = _applied_version(root)
    snap = _snapshot(root)
    stage = root / ".orch" / "tmp-refresh"
    skipped: list[str] = []
    # ORCH-4459: one refresh writes at a time. The background service refreshes too (right after the relay was
    # turned on), and the one that ended first deleted the files the other was about to move into place.
    with locked(root, wait=LOCK_STALE, name="refresh.lock"):
        if _applied_version(root) not in (had, snap["version"]):
            snap = _snapshot(root)  # another refresh ended meanwhile: ours may be older, never put it back
        if stage.exists():
            shutil.rmtree(stage)
        removed = skills.removed_shared(root)
        notes: list[dict] = []
        before = {
            p.get("id"): p.get("name") for p in _read_dir(root).get("phones") or [] if isinstance(p, dict)
        }
        try:
            names = _stage(stage, snap, skipped, removed)
            _commit(root, stage, snap, names, skipped, notes)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            _after_release(root, notes)  # also when a later step of the refresh failed: they are let in
    gone_line = _drop_for_gone_phones(root, snap, before)
    _keep_policy(root, snap.get("policy"))
    from orch import onesend

    onesend.note_serves(root, snap)
    skillrender.refresh_skills(root)
    sync_phone_views(root)
    with locked(root):  # the refresh-hints waiting in the inbox are handled now
        for f in (root / ".orch" / "inbox").glob("m_*.json"):
            m = net.read_json(f, None)
            if isinstance(m, dict) and m.get("id") == f.stem and m.get("type") == "refresh-hint":
                _mark_seen(root, f.stem)
    n = len(snap.get("workspaces", {}).get("workspaces", []))
    p = len(snap.get("workspaces", {}).get("phones", []))
    msg = (
        f"Updated workspaces.json ({n} workspace{'s' if n != 1 else ''}"
        f" and {p} phone{'s' if p != 1 else ''} you can reach)"
    )
    if names:
        msg += f", shared skills: {', '.join(names)}"
    if skipped:
        msg += "\nSkipped: " + "; ".join(skipped)
    if gone_line:
        msg += "\n" + gone_line
    keys_line = _keys_to_turn_on(root, snap, names)
    if keys_line:
        msg += "\n" + keys_line
    with contextlib.suppress(Exception):  # the refresh itself already worked
        from orch import mcplist

        waits = mcplist.admin_waits(root)
        msg += "\n" + waits if waits else ""
    return msg


def _keys_to_turn_on(root: Path, snap: dict, names: list[str]) -> str:
    """MGMT-137: a shared skill names the keys it needs (`requires-logins` in its header); a stored key no
    profile uses yet is turned on for helpers with one click on the Skills page, said here once per refresh.
    Never raises (the refresh itself already worked)."""
    try:
        stored = {k["name"] for k in keystore.list_keys(root) if k.get("state") != keystore.NEEDS_REENTRY}
        used = {
            v
            for p in keystore.read_profiles(root).values()
            for sect in ("env", "files")
            for v in p.get(sect, {}).values()
        }
        need: dict[str, list[str]] = {}
        for sk in snap.get("skills", []):
            if not isinstance(sk, dict) or sk.get("name") not in names:
                continue
            meta = (sk.get("header") or {}).get("metadata") if isinstance(sk.get("header"), dict) else None
            raw = meta.get("requires-logins") if isinstance(meta, dict) else None
            for key in [x.strip() for x in raw.split(",")] if isinstance(raw, str) else []:
                if key in stored and key not in used:
                    need.setdefault(key, []).append(sk["name"])
        return "\n".join(
            f"The shared skill {', '.join(sks)} needs the key {key}: turn {key} on for helpers "
            "on the Skills page (Logins), one click."
            for key, sks in sorted(need.items())
        )
    except Exception:  # noqa: BLE001
        return ""


def _drop_for_gone_phones(root: Path, snap: dict, before: dict) -> str:
    """ORCH-2797/2798: saved messages for a phone the relay no longer lists (removed after a silent week,
    removed by the admin, signed out, or unticked for this workspace) would only be refused one by one with
    a notice that named no phone. They are taken out now, once, with one line that names the phone. A phone
    still listed keeps its messages. Never raises (the refresh itself already worked)."""
    try:
        listed = (snap.get("workspaces") or {}).get("phones")
        if not isinstance(listed, list):  # an older relay sends no phone list: nothing is known to be gone
            return ""
        now_ids = {p.get("id") for p in listed if isinstance(p, dict)}

        def gone(m: dict) -> bool:
            to = str(m.get("to") or "")
            return bool(re.fullmatch(r"ph_[a-z0-9]{10}", to)) and to not in now_ids

        per: dict[str, list[str]] = {}
        for item in outbox_list(root):
            if gone(item):
                per.setdefault(item["to"], []).append(item["id"])
        if not per:
            return ""
        ids = set(drop_from_outbox(root, gone))
        lines = []
        for ph, mids in per.items():
            mids = [x for x in mids if x in ids]
            if not mids:
                continue
            name = before.get(ph)
            who = f'"{" ".join(clean_untrusted(str(name), 60).split())}" ({ph})' if name else ph
            why = f"The phone {who} is no longer paired with this workspace: its saved messages were removed."
            for mid in mids:
                _record_not_sent(root, mid, why)
            n = len(mids)
            lines.append(
                f"{n} saved message{'s' if n != 1 else ''} for the phone {who} removed: it is no longer "
                "paired with this workspace. Pair it again to reach it."
            )
        return "\n".join(lines)
    except Exception:  # noqa: BLE001 - a damaged outbox entry never breaks a refresh
        return ""


def _keep_policy(root: Path, policy) -> None:
    """The admin's policy from the snapshot (usage-counts.md): kept so the core knows `off_by_admin`
    (config.share_counts_state) while the relay cannot be reached. A snapshot without one keeps the last."""
    if isinstance(policy, dict) and policy.get("usage_counts") in ("on", "off"):
        net.write_json(net.secrets_dir(root) / "policy.json", {"usage_counts": policy["usage_counts"]}, True)


PLATFORM_WORDS = {"macos": "macOS", "windows": "Windows", "linux": "Linux"}


def _this_platform() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def _platform_refusal(sk: dict) -> str | None:
    """Why a shared skill cannot run on this computer, from `metadata.platforms` in the header the relay sends
    (skill format, ORCH-531); None when it can, when no platform is named, or when no listed word is known."""
    header = sk.get("header")
    meta = header.get("metadata") if isinstance(header, dict) else None
    raw = meta.get("platforms") if isinstance(meta, dict) else None
    if not isinstance(raw, str):
        return None
    known = [w for w in (p.strip().lower() for p in raw.split(",")) if w in PLATFORM_WORDS]
    here = _this_platform()
    if not known or here in known:
        return None
    return (
        f"made for {', '.join(PLATFORM_WORDS[w] for w in dict.fromkeys(known))}, not {PLATFORM_WORDS[here]}"
    )


def _stage(stage: Path, snap: dict, skipped: list[str], removed: dict | None = None) -> list[str]:
    """Stage the shared skills; a name a person removed here (skills.removed_shared) is not taken. shared.json
    keeps the version the admin offers of every shared skill, taken or not (the Skills page compares them)."""
    names = []
    offered: dict[str, int] = {}
    versions: dict[str, str] = {}
    for sk in snap.get("skills", []):
        name = sk.get("name") if isinstance(sk, dict) else None
        v = sk.get("version") if isinstance(sk, dict) else None
        if isinstance(name, str) and SKILL_RE.match(name) and isinstance(v, int) and not isinstance(v, bool):
            offered[name] = v
        if isinstance(name, str) and name in (removed or {}):
            continue
        try:
            if (
                not isinstance(name, str)
                or not SKILL_RE.match(name)
                or name in RESERVED
                or name.startswith("orch-")
            ):
                raise Refused(f"bad skill name {name!r}")
            why = _platform_refusal(sk)
            if why:
                raise Refused(why)
            files = sk.get("files")
            if not isinstance(files, dict) or not files:
                raise Refused("no files")
            base = stage / "skills" / name
            for rel, b64 in files.items():
                rp = _safe_rel(rel)
                try:
                    data = base64.b64decode(b64, validate=True)
                except (binascii.Error, TypeError):
                    raise Refused(f"bad data for {rel}") from None
                net.write_atomic(base / rp, data)
            net.write_atomic(base / SHARED_MARK, b"")
            names.append(name)
            shown = sk.get("shown_version")
            if isinstance(shown, str) and shown:
                versions[name] = shown[:64]
        except Refused as e:
            if isinstance(name, str):
                shutil.rmtree(stage / "skills" / name, ignore_errors=True)
            skipped.append(f"skill {name}: {e}")
    mcp, cred = snap.get("mcp", {}), snap.get("credentials", {})
    if not isinstance(mcp, dict) or not isinstance(cred, dict):
        raise Refused("The snapshot has bad MCP or credentials. Nothing changed.")
    net.write_json(stage / "mcp.json", {"mcpServers": mcp}, True)
    net.write_json(
        stage / "shared.json",
        {"version": snap["version"], "skills": names, "offered": offered, "skill_versions": versions},
    )
    ws = snap.get("workspaces")
    if not isinstance(ws, dict) or not isinstance(ws.get("workspaces"), list):
        raise Refused("The snapshot has no workspace directory. Nothing changed.")
    net.write_json(stage / "workspaces.json", ws)
    return names


def _admin_keys(root: Path, cred: dict, skipped: list[str]) -> None:
    """The admin's keys go into the guarded orch home (keystore.set_admin: one rename, an interrupted refresh
    keeps the old keys), never into the workspace. No keys and no usable guarded home (nothing could be stored
    there): nothing to store. Keys but no usable home: Refused (_commit checks this first, before anything
    changes). A leftover credentials.json of an older refresh is always deleted (removing a secret is
    safe)."""
    paired = False
    try:
        orch_home.guarded_home(root)
        paired = True
    except Refused:
        if cred:
            raise
    if paired:
        skipped.extend(keystore.set_admin(root, cred))
    legacy = net.secrets_dir(root) / "credentials.json"
    if legacy.exists() or legacy.is_symlink():
        harness.check_private_path(root, legacy)
        legacy.unlink(missing_ok=True)


_OLD_SKILL = ".orch-old"


def _commit(
    root: Path, stage: Path, snap: dict, names: list[str], skipped: list[str], notes: list[dict]
) -> None:
    """notes: gets msgtrust.keep_listed's notes, what became of the messages that waited for this list."""
    from orch import procs

    agents = root / ".agents" / "skills"
    for n in names:  # refuse before changing anything
        dest = agents / n
        skills.check_inside(root, dest)
        if dest.exists() and not (dest / SHARED_MARK).exists():
            raise Refused(f"{dest} exists and is not a shared skill. Nothing changed.")
    skills.check_inside(root, agents / "orch-relay")
    sec = net.secrets_dir(root)
    sec.mkdir(parents=True, exist_ok=True)
    skills.ensure_gitignore(root)
    for fn in ("credentials.json", "mcp.json", "shared.json"):
        harness.check_private_path(root, sec / fn)  # refuse before changing anything
    try:
        orch_home.guarded_home(root)
        pairs = True
    except Refused:
        if snap["credentials"]:
            raise
        pairs = False
    if pairs:  # pairing, binding, rights and readable key files: refuse before any change, with keys or not
        keystore.preflight(root)
    (agents / "orch-relay").mkdir(parents=True, exist_ok=True)
    # every other command reads it without the lock: on Windows an open file is waited out
    procs.replace(stage / "workspaces.json", agents / "orch-relay" / "workspaces.json")
    if pairs:  # first contact pins only this copy, never the file in the workspace folder (ORCH-2349)
        from orch import msgtrust

        msgtrust.keep_listed(root, snap["workspaces"], notes)
    gone = skills.removed_shared(root)  # read again: a person may have removed one while this refresh ran
    names[:] = [n for n in names if n not in gone]
    for n in names:
        # ORCH-3981: the old copy is moved aside whole and put back when the new one can't go in (a Windows
        # lock); deleting it first left a skill missing or half there
        dest, old = agents / n, agents / f".{n}{_OLD_SKILL}"
        if old.exists() and not dest.exists():
            os.replace(old, dest)  # last time neither copy went back in: the old one is the only one
        elif old.exists():
            shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            os.replace(dest, old)
        try:
            os.replace(stage / "skills" / n, dest)
        except OSError:
            if old.exists() and not dest.exists():
                os.replace(old, dest)
            raise
        shutil.rmtree(old, ignore_errors=True)  # a lock here only leaves a hidden copy, removed next time
    if agents.is_dir():  # shared skills that are no longer assigned
        for d in sorted(agents.iterdir()):
            if d.name.startswith(".") and d.name.endswith(_OLD_SKILL):
                base = d.name[1 : -len(_OLD_SKILL)]
                if (agents / base).exists() or base not in names:  # else the only copy: the next refresh
                    shutil.rmtree(d, ignore_errors=True)  # an old copy a lock kept last time
                continue
            if d.is_dir() and not skills._is_link(d) and (d / SHARED_MARK).exists() and d.name not in names:
                shutil.rmtree(d)
                skills.unlink_skill(root, d.name)
    net.replace_private(stage / "mcp.json", sec / "mcp.json")
    if pairs:  # ORCH-4405: only a file that matches this hash (kept outside the folder) counts as the admin's
        from orch import mcplist

        mcplist.record_admin(root, snap["mcp"])
    # before shared.json: a failure here leaves the old version, so the next refresh retries
    _admin_keys(root, snap["credentials"], skipped)
    skills.apply_agent_files(root)
    net.replace_private(stage / "shared.json", sec / "shared.json")


# ---- cut phones (ORCH-1162) -------------------------------------------------------------------


def drop_phone(root: Path, phone: str) -> str:
    """Take this workspace off a cut phone's list on the relay (relay-api.md `DELETE /v1/phones/<ph_id>`):
    the phone then sees nothing of this workspace any more, also what goes to `phones`. "off" = the relay
    took it off (204); "absent" = the relay says the phone does not have this workspace on its list (its own
    404 "No such phone."). Raises Refused otherwise: not reached, or a relay without this call (any other
    404); people.drop_cut_phones tries again on the next refresh."""
    if not isinstance(phone, str) or not people.PHONE_RE.fullmatch(phone):
        raise Refused("That is not a phone id (ph_...).")
    try:
        _api(root, "DELETE", f"/v1/phones/{phone}")
    except Refused as e:
        if getattr(e, "status", None) == 404 and "No such phone" in str(e):
            return "absent"
        if getattr(e, "status", None) == 404:
            raise Refused("The relay can't cut off phones yet: it needs an update.") from None
        raise
    return "off"


# ---- webhooks -----------------------------------------------------------------------------------


def webhook_new(root: Path, mode: str, ticket: str | None, inbox: bool = False) -> dict:
    """A webhook address. `inbox` (ORCH-4006): an Inbox address that takes one file per call (up to 25 MB);
    each
    call waits in the Inbox from outside, and `ticket` is only proposed for it."""
    body: dict = {"mode": mode}
    if ticket:
        body["ticket"] = ticket
    if inbox:
        body["inbox"] = True
    return _api(root, "POST", "/v1/webhooks", body)[1]


def webhook_list(root: Path) -> list[dict]:
    return net.items(_api(root, "GET", "/v1/webhooks")[1])


def webhook_delete(root: Path, wid: str) -> None:
    _api(root, "DELETE", f"/v1/webhooks/{urllib.parse.quote(wid, safe='')}")


from orch.relay_inbox import (  # noqa: E402, F401
    _ALWAYS_CHATS,
    _ALWAYS_PREFIX,
    _BAD_MESSAGE,
    ACK_BATCH,
    ALLOW_OPTIONS,
    INBOX_KEEP,
    INBOX_MAX_ITEMS,
    INBOX_MAX_PAGES,
    NOT_STARTED_LATE,
    NOT_TAKEN,
    ONLY_A_PERSON_ALLOWS,
    SET_ASIDE,
    SET_ASIDE_AFTER,
    SET_ASIDE_DAYS,
    SET_ASIDE_KEEP,
    SET_ASIDE_PER_SENDER,
    SET_ASIDE_TRIES,
    SETTLE_AGAIN,
    TRIES,
    _a_person,
    _allow_history,
    _allow_ticket,
    _allowed_or_made,
    _allows_path,
    _answer_loads,
    _applied_or_none,
    _arrivals_path,
    _bad_form,
    _bad_message,
    _check_id,
    _drop_note,
    _edit_set_aside,
    _ensure_allow_question,
    _group_after_answer,
    _group_allow,
    _group_denied,
    _group_step,
    _group_waiting,
    _handled_here,
    _inbox_pages,
    _is_load,
    _is_words,
    _journal,
    _kept_here,
    _listed,
    _mark_seen,
    _note_set_aside,
    _person,
    _person_allows,
    _pull,
    _read_arrivals,
    _save_allows,
    _saved_here,
    _seen_path,
    _settle_allow_question,
    _settle_due,
    _still_needed,
    _stop_now,
    _take_stops,
    _take_texts,
    _task_of,
    _tell_expired,
    _tell_not_taken,
    _temporary,
    _texts_now,
    _ticket_by_message,
    _ticket_for,
    _tried_enough,
    _trim_set_aside,
    _unasked,
    _unsettled_device_writes,
    _use_once,
    _why_not_used,
    allow_choice,
    allow_options,
    allowed,
    allows,
    apply_allow_answers,
    edit_allows,
    from_device,
    give_allow,
    held_back,
    live_given,
    load_message,
    prune_inbox,
    seen,
    set_aside,
)
from orch.relay_inbox import done as done  # noqa: E402
from orch.relay_inbox import inbox as inbox  # noqa: E402
from orch.relay_inbox import since as since  # noqa: E402
from orch.relay_peers import (  # noqa: E402, F401
    _ANSWER_LABEL,
    _WORD,
    CHAT_ANSWER_WHY,
    CHAT_LINE_WHY,
    CLOSING_WHY,
    FILE_FIRST_S,
    FITTING_MAX,
    LANDED,
    PASSED_ON_RECENT_S,
    PEER_TEXT_MAX,
    PEER_UPDATES_ROUTED,
    PICKUPS,
    PICKUPS_KEEP,
    REQUEST_ALWAYS,
    REQUEST_ANSWER,
    REQUEST_GO,
    REQUEST_NO,
    REQUEST_NO_OLD,
    REQUEST_YES,
    THANKS_WHY,
    WAITING_ON_DAYS,
    _about_another,
    _answered_ticket,
    _answered_ticket_why,
    _answers_in_chat,
    _ask_request,
    _asked_without_ticket,
    _asking_ticket,
    _closes,
    _cut_hidden,
    _forward_id,
    _from_peer,
    _from_workspace,
    _go_counts,
    _is_watch,
    _just_before,
    _keep_line,
    _linked_copy,
    _linked_to,
    _may_be_their_answer,
    _merge_allow,
    _note_peer_status,
    _note_shared,
    _note_thanks,
    _open_topic,
    _own_receipt,
    _peer_file_drop,
    _peer_frame,
    _peer_target,
    _peer_ticket,
    _pickups_edit,
    _pickups_path,
    _received_line,
    _request_ticket,
    _route_peer_text,
    _say_not_applied,
    _sent_ticket,
    _shared_card,
    _sorted,
    _stays_in_chat,
    _take_its_files,
    _target_ticket,
    _their_tickets,
    _typed_line,
    _update_kind,
    _waiting_on,
    _waiting_request,
    _whole_message,
    apply_request_answers,
    chat_send_refusal,
    find_peer_line,
    fitting_tickets,
    is_peer_file,
    is_peer_message,
    is_peer_status,
    is_peer_text,
    landed_why,
    link_sent,
    may_give_tasks,
    move_peer,
    open_asks,
    passed_on_recently,
    peer_line_text,
    pickup_started,
    pickups,
    run_ticket,
    send_ticket,
    short_words,
    shortened,
)
from orch.relay_phone import (  # noqa: E402, F401
    _WEBHOOK_FROM,
    DESCRIBE_MAX,
    LISTED,
    SORTED_DAYS,
    SORTED_KEEP,
    SORTED_MAX,
    V3_STATE_KEEP,
    WORKING_DAYS,
    _ack_once,
    _by_relay,
    _chat_answers,
    _chat_record,
    _continue,
    _describe,
    _epoch,
    _finished_space,
    _frac,
    _inbox_batch,
    _int_in,
    _line,
    _long_phone_text,
    _mark_described,
    _more,
    _num,
    _parts,
    _phone_drop,
    _phone_move,
    _phone_text,
    _phone_text_checked,
    _phone_title,
    _pin_line,
    _relay_ext,
    _sorted_general,
    _ticket_exists,
    _v3_path,
    _v3_save,
    _v3_state,
    _webhook_drop,
    _working_add,
    _working_drop,
    frm_of,
    is_inbox_webhook,
    send_sorted,
    send_working,
    topic,
)
from orch.relay_questions import (  # noqa: E402, F401
    _NOT_ON_RELAY,
    _SIGNED_QUESTIONS,
    CLOSE_MAX,
    CLOSE_RETRY,
    PERMISSION_OPTIONS,
    QUESTION_UNCHECKABLE,
    REASON_ANSWERED,
    REASON_DONE,
    REASON_DROPPED,
    REASON_GONE,
    REASON_REVIEW,
    REVIEW_OPTIONS,
    REVIEW_RESULT_TEXT,
    REVIEW_TEXT,
    SPACE_NAME_MAX,
    TAKEN_BACK_REASON_MAX,
    _answer_asked,
    _answer_by,
    _applied_ticket,
    _apply_answer,
    _apply_answer_checked,
    _apply_discard,
    _apply_proposal_answer,
    _apply_review_answer,
    _apply_run,
    _apply_verdict,
    _ask_again,
    _asked_edit,
    _asked_path,
    _card_plain,
    _clean_note,
    _close_reason,
    _device_name,
    _drop_pasted_key,
    _is_mine,
    _note_group_refusal,
    _note_signed_question,
    _one_line,
    _paired_phone,
    _people_check,
    _person_asked,
    _phone_action,
    _phone_by,
    _phone_name,
    _proposal_asked,
    _proposal_result_text,
    _question_decision,
    _question_request_card,
    _question_space,
    _question_task,
    _ran_before,
    _real_option,
    _refusal_reason,
    _review_asked,
    _review_result_text,
    _review_was,
    _send_closed,
    _send_proposal_result,
    _send_review_result,
    _set_asked,
    _store_allow,
    _taken_back_asked,
    _to_waiting_agent,
    _verdict_result,
    _verdict_summary,
    ack_proposal,
    asked_to_phones,
    discard_question,
    msg_group,
    question_extras,
    send_question,
    send_review_question,
    send_taken_back,
    sync_closed,
)
