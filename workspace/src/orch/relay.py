"""orch relay client: inbox, send, allow, refresh, webhooks (contracts/relay-api.md, local-files.md)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import tempfile
import time
import urllib.parse
from pathlib import Path

from orch import (
    harness,
    history,
    net,
    relay_space,
    runs,
    secretscan,
    skills,
    startnote,
    tickets,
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
        from orch import relay_relink

        with contextlib.suppress(OSError):  # the link stands: without the note, Chat says what did not go
            relay_relink.note(root, before)  # what still waits names the id from before (ORCH-6634)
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
    browser is removed (and must sign in again), a workspace unlinked (and must be linked again) at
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
                f"{net.when(until)} unless it opens orch. After that it must sign in again."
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
    "To add one: install the orch app and sign in with your relay account."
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


def _hand_over_title(root: Path, t: dict, hand_over: str) -> str:
    """The task's title as the other workspace wrote it (its own words back to it), else our ticket's."""
    title = ""
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        b = load_message(root, hand_over).get("body") or {}
        title = " ".join(str(b.get("title") or b.get("key") or "").split())[:200]
    return title or " ".join((startnote.shown_title(root, t) or "the task").split())[:200]


def _helper_not_started(t: dict) -> bool:
    """The ticket waits because its helper could not start (core's start failure, shown on Home)."""
    w = t.get("waiting_on")
    return t.get("status") == "waiting" and isinstance(w, dict) and w.get("start") is True


RESULT_FILE = "Result file of: "  # how the words of a result file start (_closes reads it on the other side)


def _send_peer_result(
    root: Path, t: dict, r: dict, n: int, asked: bool = False, files: list | None = None
) -> str:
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
    files = _result_files(root, t, asked) if files is None else files
    wanted = len(_result_evidence(t, asked))
    row = next((w for w in _directory(root) if isinstance(w, dict) and w.get("id") == to), None)
    if not ((row or {}).get("can_send") or {}).get("files"):
        files = []  # the admin's rule lets no file through: the text still goes
    sent = 0
    for i, (name, data) in enumerate(files):
        try:
            scan_blob(data, root=root, name=name)
        except (Refused, OSError):
            continue  # a secret in the file: it stays here, the rest goes
        try:
            fid = _result_id(tid, hand_over, n, f"file{i}")
            with tempfile.TemporaryDirectory(prefix="orch-result-") as tmp:
                f = Path(tmp) / name  # a copy of what was read: the ticket's own file may change meanwhile
                f.write_bytes(data)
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


TOLD = {  # what this workspace told another one by itself, as its own ticket says it
    "result": "Result sent to {who}",
    "failure": "Told {who}: the helper could not start",
    "dropped": "Told {who}: the task was closed without a result",
}
NOT_TOLD = {  # the same when the relay refused the message in the end
    "result": "The result was not sent to {who}: {why}",
    "failure": "{who} was not told that the helper could not start: {why}",
    "dropped": "{who} was not told that the task was closed: {why}",
}


def _told_later(rr: dict) -> list[dict]:
    """The rows of ext.relay.told_later that are what _tell_when_out wrote. A ticket file can come from
    somewhere else (sync): anything else in it is left out, and its words are never taken from there."""
    rows = rr.get("told_later")
    return [
        {k: x[k] for k in ("message", "kind", "to")}
        for x in (rows if isinstance(rows, list) else [])
        if isinstance(x, dict)
        and all(isinstance(x.get(k), str) for k in ("message", "kind", "to"))
        and x["kind"] in TOLD
        and x["to"].startswith("ws_")
    ]


def _tell_when_out(root: Path, tk: dict, mid: str, kind: str, to: str, line: str | None = None) -> None:
    """Write "Result sent to ..." (TOLD) on the ticket, but not while its message still waits in the outbox
    (the relay is away or refused our access key): then _say_what_went_out writes it later. `line`: other
    words, for a message that did not go."""
    if line is None and mid in {m["id"] for m in outbox_list(root)}:
        rr = tk["ext"]["relay"]
        rr["told_later"] = [*_told_later(rr), {"message": mid, "kind": kind, "to": to}]
        return
    who = _shown_name(root, to, "the other workspace")
    tickets.add_history(tk, RECEIPT_BY, line or TOLD[kind].format(who=who), "relay")


def _say_what_went_out(root: Path, t: dict) -> None:
    """The kept words of _tell_when_out whose message has left this computer now go on the ticket; for
    one the relay refused in the end the ticket says so with the reason (before, it said "Result sent")."""
    if "told_later" not in t["ext"]["relay"]:
        return
    rows = _told_later(t["ext"]["relay"])
    waiting = {m["id"] for m in outbox_list(root)}  # before posted_ids: a message is noted there first
    if rows and all(x["message"] in waiting for x in rows):
        return
    posted, refused = set(posted_ids(root)), not_sent(root)

    def op(tk):
        rr = tk["ext"]["relay"]
        rows = _told_later(rr)
        rr.pop("told_later", None)
        if left := [x for x in rows if x["message"] in waiting]:
            rr["told_later"] = left
        for x in rows:
            mid, words = x["message"], None
            if mid in posted:
                words = TOLD[x["kind"]]
            elif mid in refused:
                words = NOT_TOLD[x["kind"]]
            if words and mid not in waiting:
                who = _shown_name(root, x["to"], "the other workspace")
                line = words.format(who=who, why=clean_untrusted(refused.get(mid, ""), 200))
                tickets.add_history(tk, RECEIPT_BY, line, "relay")

    with contextlib.suppress(Refused, OSError):
        tickets.apply_op(root, t["id"], op, by=tickets.SYSTEM)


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


def _next_ask(root: Path, t: dict, msg: dict) -> None:
    """A later request about the same ticket of theirs (rule their_ticket) after its result went back: the
    next result answers that one. Before the first result a second message is part of the same request."""
    for a in t["ext"]["relay"].get("asks") or []:
        if isinstance(a, dict) and a.get("from") == msg["from"] and a.get("results"):
            here = startnote.from_here(root, t, a["from"], a.get("message"))
            if here and not startnote.group_task(root, t):  # its result waits for Done (ORCH-6697)
                startnote.made_for(root, t["id"], a["from"], msg["id"])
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
        if isinstance(a, dict)
        and _asked_here(root, a)
        and startnote.from_here(root, t, a["from"], a["message"])
        and ticket_words_for(root, a["from"])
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
        mid, change, line, frm = a["message"], {}, "", a["from"]  # line None: it went, in the words of TOLD
        if not finished:  # opened again: its next finish is told again
            change = {"result_sent": None}
        else:
            if not startnote.from_here(root, t, a["from"], a["message"]):
                continue  # ORCH-6681: the file names it, orch did not make the ticket for it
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
                    sent, line = _send_peer_result(root, t, a, n, asked=True), None
                except Refused as e:
                    if _unreachable(e):
                        continue  # the relay is away: the next pass tries again
                    sent = NOT_SENT  # tried again when the words or files are different
                    line = NOT_TOLD["result"].format(who=who, why=clean_untrusted(str(e), 200))
                change = {"result_sent": sent, "results": n + 1, "told": mark}

        def op(tk, mid=mid, change=change, line=line, frm=frm):
            rows = ((tk.get("ext") or {}).get("relay") or {}).get("asks") or []
            row = next((x for x in rows if isinstance(x, dict) and x.get("message") == mid), None)
            if row is None:
                return tickets.NO_WRITE
            if line != "" and row.get("results") == change["results"]:
                return tickets.NO_WRITE  # another process told it at the same moment (the relay dropped one)
            row.update(change)
            if row["result_sent"] is None:
                del row["result_sent"]
            if line != "":
                _tell_when_out(root, tk, change["result_sent"], "result", frm, line)

        with contextlib.suppress(Refused, OSError):
            tickets.apply_op(root, tid, op, by=tickets.SYSTEM)
            told = told or line != ""
    return told


def _tell_dropped(root: Path, t: dict, r: dict, n: int, who: str) -> bool:
    """ORCH-6226: a task handed over to us was closed here without a result. The other workspace hears it once
    (no reason, no name: those are ours), marked failure so its own helper goes on. False: the relay is away,
    the next pass tries again."""
    title = _hand_over_title(root, t, r["message"])
    text = f"Not done: {title}\nThe task was closed there without a result."
    mid = _result_id(t["id"], r["message"], n, "dropped")
    line = None
    try:
        send_text(root, r["from"], text, t["id"], "failure", reply_to=r["message"], view=False, mid=mid)
    except Refused as e:
        if _unreachable(e):
            return False
        if getattr(e, "status", None) != 409:
            why = clean_untrusted(str(e), 200)
            mid, line = NOT_SENT, NOT_TOLD["dropped"].format(who=who, why=why)

    def op(tk):
        rr = tk["ext"]["relay"]
        if rr.get("dropped_sent") is not None:
            return tickets.NO_WRITE
        rr["dropped_sent"], rr["results"] = mid, n + 1  # the next round gets its own message ids
        rr.pop("failure_sent", None)
        _tell_when_out(root, tk, mid, "dropped", r["from"], line)

    with contextlib.suppress(Refused, OSError):
        tickets.apply_op(root, t["id"], op, by=tickets.SYSTEM)
        return True
    return False


def sync_peer_results(root: Path) -> list[str]:
    """Tell each handed-over ticket's result once per finish, and the result of each ticket made from another
    workspace's message. Returns the ticket ids told now."""
    told: list[str] = []
    with contextlib.suppress(Refused, OSError):  # not taken in: then no note, and nothing goes
        startnote.fields_once(root)
    for t in tickets.list_all(root, ext="relay"):
        r = (t.get("ext") or {}).get("relay")
        if isinstance(r, dict):
            _say_what_went_out(root, t)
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
        # a group task's result leaves only once this workspace's person accepted it (chat-groups.md 3.4)
        files = None  # a group task: read once, checked against the accept, and exactly these are sent
        if startnote.group_task(root, t):  # with the sandbox on not only by what the file says (ORCH-6697)
            done = t.get("status") == "done"
            if done and startnote.result_went(root, t):
                continue
            files = _result_files(root, t) if done and not r.get("result_sent") else None
            finished = startnote.accepted_here(root, t, files)
            if done and not finished:
                continue  # orch did not set it to Done, or the result was changed since
        else:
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
        if not _handed_over_here(root, r) or not startnote.from_here(root, t, r["from"], r["message"]):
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

                def failed(tk, fid=fid, frm=r["from"]):
                    rr = tk["ext"]["relay"]
                    if rr.get("failure_sent"):
                        return tickets.NO_WRITE
                    rr["failure_sent"] = fid
                    if fid != "not sent":
                        _tell_when_out(root, tk, fid, "failure", frm)

                with contextlib.suppress(Refused, OSError):
                    tickets.apply_op(root, t["id"], failed, by=tickets.SYSTEM)
                    told.append(t["id"])
            continue
        if r.get("result_sent"):
            continue
        try:
            mid, line = _send_peer_result(root, t, r, n, files=files), None
        except Refused as e:
            if _unreachable(e):
                continue  # the relay is away: the next pass tries again
            # said once, never tried in a loop: the person sees why and can send it by hand
            why = clean_untrusted(str(e), 200)
            mid, line = "not sent", NOT_TOLD["result"].format(who=who, why=why)

        def mark(tk, mid=mid, line=line, n=n, frm=r["from"]):
            rr = tk["ext"]["relay"]
            startnote.result_goes(root, tk["id"])  # cannot be noted: the next pass sends the same message id
            if rr.get("result_sent"):
                return tickets.NO_WRITE
            rr["result_sent"], rr["results"] = mid, n + 1
            rr.pop("failure_sent", None)  # a later round that cannot start is told again
            _tell_when_out(root, tk, mid, "result", frm, line)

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
    read: {<workspace>: {id, at, read_at}}} (ORCH-3017: read up to our message `id`, sent `at`),
    gone: {<workspace>: since when it is no longer linked with this one} (ORCH-6634, relay_gone)."""
    data = net.read_json(root.joinpath(".orch", *RECEIPTS), {})
    data = data if isinstance(data, dict) else {}
    return {
        k: data[k] if isinstance(data.get(k), dict) else {}
        for k in ("given", "got", "asked", "declined", "read", "request", "gone")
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
        body["request_state"] = "declined"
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
        wake={"kind": "peer_text", "msg": m["id"]},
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


def quoted_text(e: dict) -> str:
    """The words of sent message `e` for a question to the person, "" when none were kept. ORCH-7069: it says
    who wrote them when the sent log does (`by`, or `given_by` of a delegated task), else neutral words."""
    said = _line(e.get("preview") or "", 120)
    if not said or said == "-":
        return ""
    who = e.get("by") or e.get("given_by")
    neutral = "The file sent" if e.get("type") == "file" else "The message said"
    lead = {"person": "You wrote", "helper": "A helper wrote"}.get(who, neutral)
    return f' {lead}: "{said}".'


def ask_no_answer(root: Path) -> list[str]:
    """A missing answer becomes ONE question for the person on the ticket the message was about (instead of
    a helper looking again and again), once per message. A ticket that waits on a workspace the admin took
    away is asked about at once, in its own words (relay_gone). Returns the ticket ids asked on."""
    from orch import relay_gone

    due = no_answer(root)
    if not due and not relay_gone.unlinked(root) and not receipts(root)["gone"]:
        return []
    asked_on = []
    with locked(root):
        gone = relay_gone.mark(root)
        first = relay_gone.waits_on(root, gone)
        due = first + [e for e in due if e["id"] not in {x["id"] for x in first}]
        asked = receipts(root)["asked"]
        for e in due:
            key = f"{e['ticket']}/{e['to']}"
            before = asked.get(key) or {}
            if before.get("message") == e["id"] and (e["to"] not in gone or before.get("gone")):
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
                if qid is not None and e["to"] in gone:
                    continue  # the third day's question is still open: this one comes once it is answered
                if qid is None and e["to"] in gone and e.get("to_name"):
                    text, options, best = relay_gone.question(e)
                    _, q = tickets.ask(
                        root, e["ticket"], text, options, best, RECEIPT_BY, kind=NO_ANSWER_KIND
                    )
                    qid = q["id"]
                    asked_on.append(e["ticket"])
                elif qid is None:  # one such question per ticket at a time
                    who = _shown_name(root, e["to"], "the other workspace")
                    got = receipt_label(receipts(root)["got"].get(e["id"]))
                    _, q = tickets.ask(
                        root,
                        e["ticket"],
                        f"No answer from {who} for {e['days']} days."
                        + quoted_text(e)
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
                if e["to"] in gone:
                    data["asked"][key]["gone"] = True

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
    out = _api(root, "POST", "/v1/webhooks", body)[1]
    from orch import webhooklog

    webhooklog.made(root)
    return out


def webhook_list(root: Path) -> list[dict]:
    return net.items(_api(root, "GET", "/v1/webhooks")[1])


def webhook_delete(root: Path, wid: str) -> None:
    _api(root, "DELETE", f"/v1/webhooks/{urllib.parse.quote(wid, safe='')}")


from orch.relay_files import (  # noqa: E402, F401
    _FILE_MARKER,
    _WIN_RESERVED,
    _ZIP,
    NOT_FETCHED,
    NOT_ITS_NAME,
    NOT_SAVED,
    NOT_THIS_KIND,
    NOTE_CHANGE_MAX,
    NOTE_CHANGES_MAX,
    NOTE_WORDS_MAX,
    PEER_RESULT_FILE_BYTES,
    PEER_RESULT_FILES,
    PEER_RESULT_SUMMARY,
    PHONE_BLOB_MAX,
    PHONE_RETRY_SECONDS,
    PHONE_TRIES,
    TOGETHER_S,
    TRANSCRIBE_MAX,
    TRANSCRIBE_TEXT,
    TRANSCRIBE_TYPES,
    VERDICT_FILES_MAX,
    VERDICT_VOICE_MAX,
    Transient,
    _attach_request_file,
    _fetch_blob,
    _file_evidence,
    _files_room,
    _no_file_marker,
    _note_with_files,
    _other_text,
    _phone_final,
    _phone_try_again,
    _request_file,
    _result_evidence,
    _result_files,
    _result_id,
    _save_into,
    _save_phone_file,
    _save_received,
    _sent_together,
    _transcribe_refused,
    _verdict_files,
    download,
    received_file,
    safe_name,
    transcribe,
)


def push_times(root: Path) -> dict:
    """How long this workspace's pushes took to reach the browser page and the app (ORCH-7021)."""
    got = _api(root, "GET", "/v1/push-times")
    return got if isinstance(got, dict) else {}


def push_times_text(got: dict) -> str:
    lines = []
    for kind, name in (("web", "Browser page"), ("app", "Phone app")):
        t = got.get(kind) or {}
        if not t.get("count"):
            lines.append(f"{name}: not measured yet.")
            continue
        half, most, longest = (f"{t[k] / 1000:.1f} s" for k in ("median_ms", "p90_ms", "max_ms"))
        n = t["count"]
        count = "1 notification" if n == 1 else f"{n} notifications"
        took = f"half within {half}, 9 of 10 within {most}, longest {longest}"
        lines.append(f"{name}: {count}, {took}.")
    return f"Until a notification reached the phone, last {got.get('days', 30)} days:\n" + "\n".join(lines)


from orch.relay_inbox import (  # noqa: E402, F401
    _ALWAYS_CHATS,
    _ALWAYS_PREFIX,
    _BAD_MESSAGE,
    ACK_BATCH,
    ALLOW_OPTIONS,
    INBOX_KEEP,
    INBOX_MAX_ITEMS,
    INBOX_MAX_PAGES,
    NOT_READABLE,
    NOT_SHOWN,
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
from orch.relay_pairing import (  # noqa: E402, F401
    _CODE_RE,
    _OLD_SKILL,
    CODE_FILE,
    CODE_PREFIX,
    PLATFORM_WORDS,
    _admin_keys,
    _after_release,
    _applied_version,
    _commit,
    _drop_for_gone_phones,
    _invite_body,
    _keep_policy,
    _keys_to_turn_on,
    _platform_refusal,
    _safe_rel,
    _snapshot,
    _stage,
    _this_platform,
    connect_code,
    drop_phone,
    invite,
    invite_code,
    refresh,
)
from orch.relay_peers import (  # noqa: E402, F401
    _ANSWER_LABEL,
    _WORD,
    CHAT_ANSWER_WHY,
    CHAT_LINE_WHY,
    CLOSING_WHY,
    COPY_OPEN,
    FILE_FIRST_S,
    FITTING_MAX,
    HELLO_WHY,
    LANDED,
    LOOP_WHY,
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
    _had_answered,
    _hand_over_waits,
    _is_watch,
    _just_before,
    _keep_line,
    _linked_copy,
    _linked_to,
    _may_be_their_answer,
    _merge_allow,
    _note_came_back,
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
    _sent_line,
    _sent_ticket,
    _shared_card,
    _sorted,
    _stays_in_chat,
    _take_its_files,
    _target_ticket,
    _task_allow,
    _task_said_yes,
    _their_tickets,
    _typed_line,
    _update_kind,
    _waiting_on,
    _waiting_request,
    _waiting_task,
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
    _empty,
    _epoch,
    _finished_space,
    _frac,
    _inbox_batch,
    _int_in,
    _keep_empty,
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
    _tell_not_accepted,
    _ticket_exists,
    _to_group,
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
    PERSON_KINDS,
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
    _answer_text,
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
    _first_refusal,
    _is_mine,
    _note_group_refusal,
    _note_signed_question,
    _one_line,
    _open,
    _paired_phone,
    _people_check,
    _person_asked,
    _phone_action,
    _phone_by,
    _phone_name,
    _proposal_asked,
    _proposal_result_text,
    _question_because,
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
    _short_answer,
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
from orch.relay_send import (  # noqa: E402, F401
    _DE_WORDS,
    _DRY_RUN,
    _EN_WORDS,
    _OWN_SEND,
    CUT_OFF_AFTER,
    OUTBOX_TRIED,
    OUTBOX_TRY_EVERY,
    OUTBOX_TRY_TIMEOUT,
    PHONE_CHAT_UPDATES,
    POST_TIMEOUT,
    PROPOSAL_NOT_NOW,
    PROPOSAL_OPTIONS,
    SAME_UPDATE_SECONDS,
    TICKET_LINE_MAX,
    TOO_BIG,
    UNCHECKED_KEEP,
    UPDATE_KINDS,
    _build_message,
    _cut_off,
    _file_bytes,
    _flush_outbox,
    _for_scan,
    _guard_send,
    _hand_over_of,
    _is_general,
    _joined_topic,
    _key_copies,
    _line_mid,
    _message,
    _newest_saved_ns,
    _not_sent_path,
    _note_delegated,
    _outbox,
    _own_key,
    _phone_line,
    _post_message,
    _post_timeout,
    _posted_path,
    _problem_path,
    _question_wire,
    _queued_recently,
    _record_general,
    _record_not_sent,
    _record_phone_update,
    _record_posted,
    _refuse_wrong_clock,
    _replace_outbox,
    _retry_with_fresh_blobs,
    _scan_view,
    _seconds_since,
    _send_after_older,
    _send_proposal,
    _set_problem,
    _topic_of_message,
    _update_title,
    _with_push_copy,
    chat_wire,
    check_reply_to,
    cut_links,
    drop_from_outbox,
    dry_run,
    guess_lang,
    log_send_failure,
    not_sent,
    outbox_list,
    outbox_problem,
    own_phone,
    own_send,
    posted_ids,
    resend_outbox,
    send_delegate,
    send_file,
    send_start,
    send_text,
    send_waiting,
    speak_hint,
    ticket_line,
)
