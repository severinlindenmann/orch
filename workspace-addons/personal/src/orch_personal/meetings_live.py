"""Meetings, live (ORCH-1195): a recorder way in with a "now" action (orch Companion) says when a call runs.

The page server asks it every few seconds while Meetings is on, keeps the last answer and writes "Meeting started"
and "Meeting ended" to the activity. A stale or missing answer never ends a call: it only says orch Companion is not
running; a call ends only on a fresh "idle" from the same recorder.

    .orch/addons/personal/meetings-now.json   {"state": "none|idle|call|ended|quiet", "app", "since", "ended",
                                               "way", "name", "checked", "events": [{"what", "app", "at"}]}
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import meetings as meetings_mod
from . import store
from . import ways as ways_mod
from .store import Refused

LOOK_EVERY = 5.0
MAX_EVENTS = 20
COMPANION_WAY = "companion"
BY = "recorder:orch-companion"
CONSENTS = ("asked", "agreed", "declined")
CONSENT_HINTS = {
    "asked": "Waiting for your answer in orch Companion: did everyone agree?",
    "agreed": "Everyone agreed.",
    "declined": "Not recorded: you said no.",
}
_LOOK = threading.Lock()


def _file(root: Path) -> Path:
    return store.base(root) / "meetings-now.json"


def saved(root: Path) -> dict:
    data = store._read_json(_file(root), {})
    return data if isinstance(data, dict) else {}


def _save(root: Path, data: dict) -> None:
    store._atomic_write(_file(root), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


RECHECK_EVERY = (
    60  # seconds: a live recorder that waits for the person (not installed yet) is checked this often
)


def live_recorders(root: Path) -> list[dict]:
    """Recorders that are on and can say whether a call runs now."""
    found = ways_mod.found(root)
    return [w for w in meetings_mod.recorders(root) if "now" in found.get(w["way"], {}).get("actions", {})]


def _recheck_waiting(root: Path) -> None:
    """A live recorder turned on before its app was installed waits as "needs your permission"; look again every
    minute instead of once a day, so it starts working soon after the person opens the app."""
    found = ways_mod.found(root)
    limit = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - RECHECK_EVERY))
    for w in ways_mod.status(root):
        if (
            w["part"] == meetings_mod.PART
            and w["on"]
            and w["status"] == "permission"
            and "now" in found.get(w["way"], {}).get("actions", {})
            and str(ways_mod.saved(root).get(w["way"], {}).get("checked") or "") < limit
        ):
            ways_mod.check(root, w["way"])


def add_companion(root: Path) -> dict:
    """Put the orch Companion way in into the ways folder. It stays off until the person turns it on."""
    dest = ways_mod.folder(root) / COMPANION_WAY
    if dest.exists():
        raise Refused(f"There is already a way in called {COMPANION_WAY}. See it: orch personal ways")
    ways_mod.add_template(root, COMPANION_WAY)
    return {"way": COMPANION_WAY, "dir": str(dest)}


# Our transcription service (ORCH-1268): orch Companion sends finished recordings there itself. The workspace keeps
# the address and its key and hands both to orch Companion with each look (the way in writes them into its wanted
# file, 0600, in the person's own folder).
#     .orch/secrets/transcription.json   {"url": "https://...", "token": "ort_..."}   the person's own
#                                        {"off": true}                               the person turned it off
# No own file: the service the relay admin gives this workspace (ORCH-2903), the admin key RELAY_KEY = {url, token}
# from the relay refresh (guarded orch home). The person's own setting wins; an own file that cannot be read never
# falls back to the relay's (recordings never go somewhere the person did not expect).
RELAY_KEY = "orch-transcription"
TOKEN = re.compile(r"ort_[A-Za-z0-9_-]{43}")
PRIVATE = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7", "fe80::/10")
]


def _service_file(root: Path) -> Path:
    return root / ".orch" / "secrets" / "transcription.json"


def _private_host(host: str) -> bool:
    """True when every address of host is this computer or the private network (plain http is fine there)."""
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return False
    ips = [ipaddress.ip_address(a.split("%")[0]) for a in addrs]
    return bool(ips) and all(ip.is_loopback or any(ip in n for n in PRIVATE) for ip in ips)


def check_service_url(url: str) -> str:
    """The address as kept, or Refused: https anywhere, plain http only to this computer or the private network."""
    url = (url or "").strip().rstrip("/")
    try:
        u = urlsplit(url)
        _ = u.port  # a port that is not a number raises here
    except ValueError:
        raise Refused("That is not a web address. Write it like https://transcription.example:8104") from None
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username
        or u.password
        or u.query
        or u.fragment
    ):
        raise Refused("That is not a web address. Write it like https://transcription.example:8104")
    if u.scheme == "http" and not _private_host(u.hostname):
        raise Refused(
            "Plain http is only allowed inside the private network or on this computer. Use https, or the "
            "service's private network name."
        )
    # kept with a small "http(s)": every reader of the saved address (here and in orch Companion) expects that
    return u.scheme + url[len(u.scheme) :]


def set_service(root: Path, url: str, token: str) -> dict:
    url = check_service_url(url)
    token = (token or "").strip()
    if not TOKEN.fullmatch(token):
        raise Refused("That is not a transcription service key (it starts with ort_ and has 47 characters).")
    _write_service(root, {"url": url, "token": token})
    return {"set": True, "url": url}


def _write_service(root: Path, data: dict) -> None:
    p = _service_file(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(".transcription.json.part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, p)


def remove_service(root: Path) -> dict:
    """Turn off: orch Companion keeps new recordings on the Mac. An "off" mark, so a service the relay admin
    gives this workspace (now or after a later refresh) never turns it back on by itself."""
    _write_service(root, {"off": True})
    return service_status(root)


def use_relay(root: Path) -> dict:
    """Use the service the relay admin gives this workspace: the own setting (or the off mark) goes."""
    if not _from_relay(root):
        raise Refused("Your relay admin gives this workspace no transcription service.")
    with contextlib.suppress(FileNotFoundError):
        _service_file(root).unlink()
    return service_status(root)


def _checked(d) -> dict | None:
    if not isinstance(d, dict) or not isinstance(d.get("url"), str) or not isinstance(d.get("token"), str):
        return None
    if not TOKEN.fullmatch(d["token"]) or not d["url"].startswith(("http://", "https://")):
        return None
    return {"url": d["url"], "token": d["token"]}


def _own(root: Path) -> tuple[str, dict | None]:
    """("none", None) no own file; ("off", None) turned off; ("own", service); ("bad", None) not readable."""
    p = _service_file(root)
    if not p.exists() and not p.is_symlink():
        return "none", None
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return "bad", None
    if isinstance(d, dict) and d.get("off") is True:
        return "off", None
    s = _checked(d)
    return ("own", s) if s else ("bad", None)


_RELAY_URL_OK: dict[str, tuple[float, bool]] = {}


def _relay_url_ok(url: str) -> bool:
    """check_service_url for the relay's address (plain http only to the private network), kept 10 minutes
    (a failed check 30 seconds, so a name lookup that failed once is tried again soon): each look asks, and a
    name lookup per look is not needed."""
    hit = _RELAY_URL_OK.get(url)
    if hit and time.time() - hit[0] < (600 if hit[1] else 30):
        return hit[1]
    try:
        ok = check_service_url(url) == url
    except Refused:
        ok = False
    _RELAY_URL_OK[url] = (time.time(), ok)
    return ok


def _from_relay(root: Path) -> dict | None:
    """The service the relay admin gives this workspace, checked, or None (none given, an older orch, or not in
    the agreed form)."""
    try:
        from orch import keystore

        raw = keystore.admin_value(root, RELAY_KEY)
    except Exception:  # noqa: BLE001 - an older orch, no guarded home, a damaged key file: no relay service
        return None
    try:
        s = _checked(json.loads(raw)) if raw else None
    except ValueError:
        return None
    return s if s and _relay_url_ok(s["url"]) else None


def service(root: Path) -> dict | None:
    """The service orch Companion gets ({url, token}): the person's own, else the relay admin's; None when off,
    when none is set, or when the own setting is not in the agreed form."""
    kind, own = _own(root)
    if kind == "own":
        return own
    if kind == "none":
        return _from_relay(root)
    return None


def service_status(root: Path) -> dict:
    """What the Meetings page shows. Never the key. from: "own" | "relay" | None; relay: the relay admin gives
    one (also while off or while the own one is used)."""
    kind, own = _own(root)
    relay = _from_relay(root)
    s = own if kind == "own" else relay if kind == "none" else None
    return {
        "set": bool(s),
        "url": s["url"] if s else None,
        "from": None if not s else "own" if kind == "own" else "relay",
        "off": kind == "off",
        "relay": bool(relay),
    }


def on_mac() -> bool:
    """orch Companion is a Mac app (companion/mac): only a workspace that runs on a Mac can use it."""
    return sys.platform == "darwin"


def setup(root: Path) -> dict:
    """What the Meetings page shows about setting up orch Companion. Never the key.

    companion: "missing" | "off" | "on" | "changed" (turned on, then one of its files changed: it runs nothing
    until the person turns it on again, so the page offers that, not the download). mac: False on Windows and
    Linux, where orch Companion cannot run and the page offers nothing to turn on (ORCH-5635)."""
    row = next((w for w in ways_mod.status(root) if w["way"] == COMPANION_WAY), None)
    comp = "missing" if row is None else "off" if not row["on"] else "changed" if row["changed"] else "on"
    d = saved(root)
    seen = (
        comp == "on"
        and d.get("way") == COMPANION_WAY
        and bool(d.get("checked"))
        and d.get("state") in ("idle", "call", "ended")
    )
    return {"companion": comp, "companion_seen": seen, "mac": on_mac(), "service": service_status(root)}


NAME_MAX = 200


def workspace_name(root: Path) -> str:
    """The name orch Companion shows for this workspace when it asks which workspace gets a call.

    Handed over whole (to a sane length): the way in itself makes it single-spaced and cuts it to 40 characters
    (companion_files._name), the rule orch Companion uses to find the workspace again (wantedName in
    companion/mac/workspaces.swift). Cut to 40 here first, a name whose 40th character is a space lost that
    space in the way in, Companion found no workspace and the recording was never delivered (ORCH-5635)."""
    try:
        from orch import config

        name = config.workspace_name(root)
    except (ImportError, AttributeError, OSError, ValueError):  # an older orch: the folder name
        name = None
    return (name or root.resolve().name)[:NAME_MAX]


def _answer(root: Path, way: str) -> dict:
    svc = service(root)
    values = {"workspace": workspace_name(root)}
    if svc:
        values["service"] = svc
    try:
        data = json.loads(ways_mod.ask(root, way, "now", values)["text"])
    except (Refused, ValueError):
        return {"state": "unavailable"}
    return data if isinstance(data, dict) else {"state": "unavailable"}


def look(root: Path) -> dict:
    """Ask the first live recorder once and move the saved state on. Returns the saved state."""
    with _LOOK:
        _recheck_waiting(root)
        rec = live_recorders(root)
        old = saved(root)
        if not rec:
            if old.get("state") != "none":
                old = {"state": "none", "events": old.get("events", [])}
                _save(root, old)
            return old
        w = rec[0]
        ans = _answer(root, w["way"])
        st = ans.get("state")
        if old.get("way") not in (None, w["way"]):
            # A call belongs to the recorder that reported it: another recorder starts from nothing.
            old = {"state": "idle", "events": old.get("events", [])}
        new = dict(old, way=w["way"], name=w["name"], checked=store.now())
        if st in ("idle", "inactive", "call"):  # a fresh answer says it; otherwise the last one stays
            tp = ans.get("transcript_problem")
            new["transcript_problem"] = tp[:300] if isinstance(tp, str) and tp else None
        new.setdefault("events", [])
        # "quiet" remembers whether a call ran when the answers stopped; an ended call stays ended.
        was_call = old.get("state") == "call" or (old.get("state") == "quiet" and old.get("in_call") is True)
        if st == "call" and isinstance(ans.get("app"), str) and isinstance(ans.get("since"), str):
            app, since = ans["app"][:40], ans["since"][:32]
            if not (was_call and old.get("since") == since):  # a new call, not the same one seen again
                _event(root, new, "started", app)
            consent = ans.get("consent") if ans.get("consent") in CONSENTS else "asked"
            if consent != old.get("consent") or not (was_call and old.get("since") == since):
                if consent == "agreed":
                    store.log(
                        root, meetings_mod.PART, f"Everyone on the call agreed to record{' in ' + app}", BY
                    )
                elif consent == "declined":
                    store.log(root, meetings_mod.PART, f"Not recorded: you said no{' in ' + app}", BY)
            recording = ans.get("recording") is True and consent == "agreed"
            rec_since = ans.get("recording_since") if recording else None
            new.update(
                state="call",
                app=app,
                since=since,
                ended=None,
                consent=consent,
                in_call=None,
                recording=recording,
                recording_since=rec_since[:32] if isinstance(rec_since, str) else None,
            )
        elif st in ("idle", "inactive"):
            if was_call:
                _event(root, new, "ended", old.get("app") or "")
                new.update(
                    state="ended",
                    ended=store.now(),
                    consent=None,
                    in_call=None,
                    recording=False,
                    recording_since=None,
                )
            elif old.get("state") == "quiet":  # back after a pause without a call: the last call stays ended
                new.update(state="ended" if old.get("ended") else "idle", in_call=None)
            elif old.get("state") != "ended":
                new.update(state="idle", app=None, since=None, in_call=None)
        else:  # unavailable or missing: keep a running call as it is, only say orch Companion is not running
            new.update(state="quiet", in_call=was_call)
        if {k: v for k, v in new.items() if k != "checked"} != {
            k: v for k, v in old.items() if k != "checked"
        }:
            _save(root, new)
        return new


def _event(root: Path, data: dict, what: str, app: str) -> None:
    data["events"] = (data.get("events") or [])[-(MAX_EVENTS - 1) :] + [
        {"what": what, "app": app, "at": store.now()}
    ]
    words = "Meeting started" if what == "started" else "Meeting ended"
    store.log(root, meetings_mod.PART, f"{words}{' in ' + app if app else ''}", BY)


def live(root: Path) -> dict | None:
    """What Meetings shows about a call right now, or None when no live recorder is on."""
    if not live_recorders(root):
        return None
    d = saved(root)
    st = d.get("state") or "idle"
    out = {
        "state": st,
        "name": d.get("name") or "orch Companion",
        "app": d.get("app"),
        "since": d.get("since"),
    }
    if d.get("transcript_problem"):
        # Said by orch Companion while a transcript waits (service down, no key) or could not be made.
        out["transcript_problem"] = d["transcript_problem"]
    if st == "call":
        # Whether the call is recorded matters most (everyone must agree), so it is in the line itself.
        out["consent"] = d.get("consent") or "asked"
        out["recording"] = d.get("recording") is True and out["consent"] == "agreed"
        out["words"] = (
            f"{d.get('app') or 'Teams'} call · {'recording' if out['recording'] else 'not recording'}"
        )
        if out["recording"] and d.get("recording_since"):
            out["since"] = d["recording_since"]
        out["hint"] = CONSENT_HINTS[out["consent"]]
        if out["consent"] == "agreed" and not out["recording"]:
            out["hint"] = "Everyone agreed, but nothing is recorded. Look in orch Companion on your Mac."
    elif st == "ended":
        out.update(words="Meeting ended", ended=d.get("ended"))
    elif st == "quiet":
        out.update(words=f"{out['name']} is not running.", hint="Open it on your Mac.")
    else:
        out["words"] = f"{out['name']} is watching for calls"
    return out


def look_loop(root: Path, stop: threading.Event, every: float = LOOK_EVERY) -> threading.Thread:
    """In the Personal page server: ask the live recorder every few seconds while Meetings is on."""

    def loop():
        while not stop.is_set():
            with contextlib.suppress(Exception):  # a broken recorder must not end the page server
                if store.settings(root)["parts"].get(meetings_mod.PART, {}).get("on"):
                    look(root)
            stop.wait(every)

    t = threading.Thread(target=loop, name="personal-meetings-live", daemon=True)
    t.start()
    return t
