"""The phone's Start tab (ORCH-3542, relay-api.md `PUT /v1/me/pins`).

What the person pinned in Publish goes to the relay, which hands it only to the phones that have this
workspace on their list, next to the dashboard address the relay admin set. Sent after every pin or unpin
(and a delete that unpins) and on every relay `connect`; a failed send is tried again the next time. Never
fails the pin or the connect, and does nothing while the relay is off.

A shared file's pin carries its key (`#k=`), as the phone's link buttons already do (ORCH-2540), so it
opens on the phone. An app's pin carries the view token this workspace saved for it (`?token=apv_…`,
ORCH-4420), as links to the own phones do since A1 (ORCH-3539): the relay hands pins only to those phones
and keeps them sealed at rest. A token found in the app's address itself is never sent, only the saved one,
and only in a link to exactly that app on this workspace's publish server (phone_view._with_token)."""

from __future__ import annotations

import hashlib
import json
import time
import unicodedata
import urllib.parse
from pathlib import Path

from orch import net

MAX = 50  # the relay keeps at most 50 (relay-api.md)
TITLE_MAX = 80
URL_MAX = 2048  # the relay's limit for a pin's url
RETRY_S = 600  # after a failed send, `sync` waits this long before it tries again (one log line per try)


def _state_path(root: Path) -> Path:
    return root / ".orch" / "run" / "pins-push.json"


def _relay_on(root: Path) -> bool:
    return (net.secrets_dir(root) / "relay.json").is_file()


def _opens(url: str) -> bool:
    """What the relay takes: https, or http only to this computer (local tests); no user part."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if u.username is not None or u.password is not None or not u.hostname:
        return False
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"))


def _app_url(url: str, origins: list) -> str:
    """An app's address with no query and no fragment, then with the saved view token of that app when this
    workspace published it (ORCH-4420): a private app opens on the phone instead of asking for its link."""
    u = urllib.parse.urlsplit(url)
    bare = urllib.parse.urlunsplit((u.scheme, u.netloc, u.path or "/", "", ""))
    from orch import phone_view

    for origin, tokens in origins:
        whole = phone_view._with_token(bare, origin, tokens)
        if whole != bare:
            return whole if len(whole) <= URL_MAX else bare  # one item too long: the relay refuses the list
    return bare


def _app_origins(root: Path) -> list:
    """phone_view's [(origin, {app: token})]; none when the saved tokens cannot be read (the bare address)."""
    try:
        from orch import phone_view

        return phone_view._app_origins(root)
    except Exception:
        return []


def _title(text, fallback: str, root: Path) -> str:
    from orch import secretscan

    text = "".join(" " if unicodedata.category(c).startswith("C") else c for c in str(text or ""))
    t = " ".join(text.split())[:TITLE_MAX].strip()
    if not t:
        return fallback
    try:  # R5.2: a file name is text that leaves the machine; one that reads as a secret is not sent
        return fallback if secretscan.find(t, root, strict=False, shape=True) else t
    except Exception:
        return fallback


def items(root: Path) -> list[dict]:
    """[{kind, title, url}] in pin order: only what still opens (a file whose key is on this computer, an app
    publish still lists), never an ended share."""
    from orch import publish

    cfg = net.read_json(net.secrets_dir(root) / "publish.json", None)
    if not isinstance(cfg, dict) or not isinstance(cfg.get("url"), str):
        return []
    base = cfg["url"].rstrip("/")
    if not _opens(base):
        return []
    led = publish._ledger(root)
    keys = net.read_json(publish._keys_path(root), {})
    names = net.read_json(publish._names_path(root), {})
    keys = keys if isinstance(keys, dict) else {}
    names = names if isinstance(names, dict) else {}
    apps = {a["name"]: a for a in led["apps"]}
    origins = _app_origins(root)
    out: list[dict] = []
    for p in publish.pins(root):
        if p["kind"] == "file":
            row = led["files"].get(p["id"], {})
            key = keys.get(p["id"])
            name = names.get(p["id"]) or row.get("name")
            plain = row.get("raw") is True and bool(name)  # a plain link has no key (ORCH-5069)
            if not (plain or isinstance(key, str) and key) or publish._is_past(row.get("expires_at")):
                continue
            title = _title(name, "Shared file", root)
            if plain:
                url = publish.plain_url(base, p["id"], name)
                out.append({"kind": "file", "title": title, "url": url})
                continue
            out.append({"kind": "file", "title": title, "url": f"{base}/f/{p['id']}#k={key}"})
        else:
            a = apps.get(p["id"])
            if a is None or publish._is_past(a.get("expires_at")):
                continue
            url = a.get("stable_url") or a.get("url") or f"{base}/a/{p['id']}/"
            if not isinstance(url, str) or not _opens(url):
                continue
            url = _app_url(url, origins)
            out.append({"kind": "app", "title": _title(p["id"], "App", root), "url": url})
        if len(out) >= MAX:
            break
    return out


def _sha(items_: list[dict]) -> str:
    return hashlib.sha256(json.dumps(items_, sort_keys=True).encode()).hexdigest()


_tried: dict[str, float] = {}  # last failed try per workspace, for when the state file cannot be written


def _read_state(root: Path) -> dict:
    try:
        d = net.read_json(_state_path(root), {})
    except Exception:
        d = {}
    return d if isinstance(d, dict) else {}


def _held(root: Path, state: dict) -> bool:
    """May the relay hold pins from an earlier send? Not when nothing was ever sent: then an empty list has
    nothing to clear, and sending it on every inbox pull only adds failure lines (ORCH-3973). Fails closed:
    a lost or unreadable state counts as held once this computer ever had a pins file."""
    if state.get("relay") == "sent":
        return True
    if "held" in state:
        return state["held"] is True
    if state and "tried" not in state:
        return True  # an older orch's 'not yet sent': maybe a failed unpin
    try:
        from orch import publish

        return publish._pins_path(root).exists()
    except Exception:
        return True


def _send(root: Path, items_: list[dict]) -> bool:
    """PUT one list; the state file remembers what the relay took (its hash) or when the send failed."""
    ok = False
    try:
        cfg = net.load_service(root, "relay")
        net.call_json(
            "PUT",
            cfg["url"] + "/v1/me/pins",
            net.auth_headers(cfg),
            {"items": items_},
            timeout=3,  # a pin waits at most this long for a relay that does not answer
            retry=False,
        )
        ok = True
    except Exception as e:  # the Start tab never breaks a pin or a connect (Refused, network, odd files)
        # ORCH-3973: the first failure of a streak leaves a line in the debug log (a report shows it); the
        # tries after it stay quiet, so a relay that is down a while never turns pins into an incident
        if _read_state(root).get("relay") != "not yet sent":
            try:
                from orch import relay

                relay.log_send_failure(root, "pins to the phones", e)
            except Exception:
                pass
    now = time.time()
    held = _held(root, _read_state(root))
    if ok:
        _tried.pop(str(root), None)
    else:
        _tried[str(root)] = now
    state = (
        {"relay": "sent", "sha": _sha(items_)}
        if ok
        else {"relay": "not yet sent", "tried": int(now), "held": held}
    )
    try:
        net.write_json(_state_path(root), state)
    except OSError:
        pass
    return ok


def push(root: Path) -> bool:
    """PUT the list to the relay. False (and remembered as 'not yet sent') when the relay is off or the send
    failed; never raises. A list that cannot be read is not sent (an empty one would clear the phones)."""
    if not _relay_on(root):
        return False
    try:
        items_ = items(root)
    except Exception:
        return False
    if not items_ and not _held(root, _read_state(root)):
        return True  # nothing pinned and nothing ever sent: the relay already has this (empty) list
    return _send(root, items_)


def sync(root: Path) -> bool | None:
    """From each inbox pull (ORCH-3973): send the list when it differs from the last one the relay took,
    or was never sent (pins made before this code, a relay that was down). After a failure it waits
    RETRY_S. None when nothing had to go; never raises."""
    try:
        if not _relay_on(root):
            return None
        state = _read_state(root)
        tried = state.get("tried")
        last = _tried.get(str(root))
        if state.get("relay") != "sent" and isinstance(tried, int) and not isinstance(tried, bool):
            last = max(last or 0, tried)
        if last is not None and 0 <= time.time() - last < RETRY_S:
            return None
        items_ = items(root)
        if state.get("relay") == "sent" and state.get("sha") == _sha(items_):
            return None
        if not items_ and not _held(root, state):
            return None

        return _send(root, items_)
    except Exception:
        return None
