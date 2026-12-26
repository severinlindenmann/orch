"""The workspaces on this computer for orch Companion (ORCH-1722): a list, an additive start, the
"Start with my Mac" switch and the record card (find a ticket, add a meeting transcript, make a ticket).

orch Companion (the Mac menu bar app) never reads orch's files and never starts or stops anything itself:
it runs `orch workspace companion ... --json` and shows the answer. Everything it may see is in this
module, so what leaves orch is decided here:

- Only workspaces the person set up on THIS computer: a consent record whose workspace id still matches the
  folder's own `.orch/.local-id` (that id is random, gitignored and never synced: a moved, copied or replaced
  folder does not inherit the switch or the listing).
- Per workspace only: id, name, path, state, the dashboard link (127.0.0.1/localhost only), the switch and
  whether the folder sits where macOS may block background jobs. No environment, no pid, no ticket text, no
  add-on error text (errors are fixed codes with orch's own plain line).
- A start is additive: it starts only the background add-ons that are not running and never stops, restarts or
  retires anything (services.start(..., retire=False)).
- The switch lives in ORCH_HOME/start-with-mac.json (this computer only). Off by default. The login start runs
  once per boot of the computer, re-reads the switch right before each workspace and never stops anything.
- The record card: `tickets` hands out only key and title of the open tickets (no note, description, person).
  `deliver` reads one Markdown file of at most 2 MB that really sits (no link followed out) inside the
  Companion's own recordings folder, and attaches it through orch's normal attach, secret scan included.
  `new-ticket` makes a ticket from a typed title. Both are idempotent per recording id
  (ORCH_HOME/companion-delivered.json for new tickets, the file name meeting-<id>.md for transcripts).
- The other computer: `remotes` lists only the display names of the workspaces (never phones) this workspace
  can write to over the relay, read from what orch already saved (no call to the relay; empty while the relay
  is not on for it). `send` hands one transcript, under the same file rules and secret scan as `deliver`, to
  orch's normal relay file send, which keeps it in the outbox when the relay cannot be reached. No key,
  id, address or relay text is ever handed back. Idempotent per (workspace, recording, name).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from orch import addons, config, procs, relay, services, ticketindex, tickets, ticketsearch
from orch.errors import Refused

V = 1
ID_RE = re.compile(r"^[0-9a-f]{32}$")
# Folders macOS guards with its privacy rules: a background job started there may be refused or ended.
PROTECTED = ("Documents", "Desktop", "Downloads", "Library/Mobile Documents")

MESSAGES = {
    "unknown_workspace": "This workspace is not set up on this computer any more.",
    "moved": "This workspace folder changed. Open it in orch once, then switch it on again.",
    "nothing_to_run": "Nothing in this workspace runs in the background.",
    "did_not_start": "Some parts did not start. Open the workspace folder in Terminal and run: orch start",
    "busy": "orch is busy starting or stopping something. Try again in a minute.",
    "no_boot": "orch could not tell when this computer started, so it started nothing by itself.",
    "unknown_ticket": "That ticket was not found in this workspace.",
    "bad_file": "orch cannot use that file. It must be a Markdown file in the Companion recordings folder.",
    "too_big": "That transcript is too big to add. The limit is 2 MB.",
    "refused": "orch did not add the transcript. It may hold something that must stay private.",
    "bad_title": "A ticket title needs 3 to 120 characters.",
    "bad_recording": "That recording is not known to orch Companion.",
    "unknown_remote": "That workspace is not one this workspace can send to.",
    "relay_off": "Sending to another computer is not turned on for this workspace.",
    "failed": "orch could not do this. Open Terminal and run: orch doctor",
}


def _path() -> Path:
    return addons.home() / "start-with-mac.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"v": V, "on": {}}
    if not isinstance(data, dict):
        return {"v": V, "on": {}}
    on = data.get("on")
    out = {
        "v": V,
        "on": {
            k: v
            for k, v in (on.items() if isinstance(on, dict) else [])
            if isinstance(k, str) and ID_RE.match(k) and isinstance(v, str)
        },
    }
    if isinstance(data.get("last_boot"), int):
        out["last_boot"] = data["last_boot"]
    return out


def _save(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    procs.write_text_atomic(p, json.dumps(data, indent=2) + "\n")


def _known() -> dict[str, Path]:
    """{workspace id: folder} of every workspace set up here whose folder still carries that id."""
    out: dict[str, Path] = {}
    for rec in addons._consents():
        wid, w = rec.get("workspace_id"), rec.get("workspace")
        if not (isinstance(wid, str) and ID_RE.match(wid) and isinstance(w, str)) or wid in out:
            continue
        p = Path(w)
        try:
            if p.is_absolute() and (p / ".orch").is_dir() and addons.read_local_id(p) == wid:
                out[wid] = p.resolve()
        except OSError:
            continue
    return out


def protected(p: Path) -> bool:
    try:
        rel = p.resolve().relative_to(Path.home().resolve())
    except (ValueError, OSError):
        return False
    return any(rel.as_posix() == f or rel.as_posix().startswith(f + "/") for f in PROTECTED)


def _state(root: Path, alive: list[dict]) -> tuple[str, str | None]:
    """(running | partly | stopped | nothing_to_run, dashboard link or None). An add-on that is off on purpose
    (its own idle file) counts as fine."""
    try:
        svc = services._services(root)
    except Exception:  # a broken add-on manifest must not hide the other workspaces
        return "unknown", None
    if not svc:
        return "nothing_to_run", None
    mine = {e["addon"]: e for e in alive if e["workspace"] == str(root)}
    up = [n for n in svc if n in mine]
    fine = [n for n in svc if n in mine or services._idle(root, n)]
    # the page `orch start` opens: the first running add-on (by name) with a link to this computer
    url = next((u for n in sorted(mine) if (u := services.local_url(mine[n].get("url")))), None)
    if not up:
        return "stopped", None
    return ("running" if len(fine) == len(svc) else "partly"), url


def listing() -> dict:
    data = _load()
    alive = services.running()
    rows = []
    for wid, p in _known().items():
        state, url = _state(p, alive)
        rows.append(
            {
                "id": wid,
                "name": services._printable(config.workspace_name(p) or p.name)[:80],
                "path": str(p),
                "state": state,
                "dashboard_url": url,
                "start_with_mac": data["on"].get(wid) == str(p),
                "protected_folder": protected(p),
            }
        )
    rows.sort(key=lambda r: (r["name"].lower(), r["path"]))
    return {"v": V, "ok": True, "workspaces": rows}


def _err(code: str, **extra) -> dict:
    return {"v": V, "ok": False, "error": code, "message": MESSAGES[code], **extra}


def _find(wid: str) -> Path | None:
    return _known().get(wid) if ID_RE.match(wid or "") else None


def start(wid: str, switched_on_only: bool = False) -> dict:
    """Start what is not running in one workspace; never stops anything. switched_on_only (the login start):
    the switch is read again inside the lock, so one turned off while this waited starts nothing."""
    root = _find(wid)
    if root is None:
        return _err("unknown_workspace", id=wid)
    try:
        with services.locked(timeout=30):
            if switched_on_only and _load()["on"].get(wid) != str(root):
                return {"v": V, "ok": True, "id": wid, "started": [], "skipped": "switched_off"}
            svc = services._services(root)
            if not svc:
                return _err("nothing_to_run", id=wid)
            running = {e["addon"] for e in services.running() if e["workspace"] == str(root)}
            missing = {n for n in svc if n not in running and not services._idle(root, n)}
            rows = services.start(root, only=missing, retire=False) if missing else []
    except Refused:
        return _err("busy", id=wid)
    failed = sorted(r["addon"] for r in rows if r.get("error") or not (r.get("running") or r.get("idle")))
    started = sorted(r["addon"] for r in rows if r.get("running"))
    if failed:
        return _err("did_not_start", id=wid, started=started, failed=failed)
    return {"v": V, "ok": True, "id": wid, "started": started}


def switch(wid: str, on: bool) -> dict:
    """Turn "Start with my Mac" on or off for one workspace. Off never stops it."""
    root = _find(wid)
    if root is None and on:
        return _err("unknown_workspace", id=wid)
    try:
        with services.locked(timeout=30):  # the same lock as the login start: no lost update either way
            data = _load()
            if on:
                data["on"][wid] = str(root)
            else:
                data["on"].pop(wid, None)
            _save(data)
    except Refused:
        return _err("busy", id=wid)
    return {"v": V, "ok": True, "id": wid, "start_with_mac": on}


def boot_time() -> int | None:
    """When this computer last started (seconds), or None when it cannot be told."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(
                ["/usr/sbin/sysctl", "-n", "kern.boottime"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
                stdin=subprocess.DEVNULL,
            ).stdout
            m = re.search(r"sec = (\d+)", out)
            return int(m.group(1)) if m else None
        if sys.platform.startswith("linux"):
            for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
                if line.startswith("btime "):
                    return int(line.split()[1])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def at_login() -> dict:
    """Start every switched-on workspace once per boot. A second call in the same boot (orch Companion
    restarted or updated) starts nothing."""
    boot = boot_time()
    if boot is None:  # fail closed: without a boot to compare, every Companion start would start them again
        return _err("no_boot")
    try:
        with services.locked(timeout=30):
            data = _load()
            if data.get("last_boot") == boot:
                return {"v": V, "ok": True, "already": True, "results": []}
            data["last_boot"] = boot
            _save(data)
    except Refused:
        return _err("busy")
    results = []
    for wid in list(_load()["on"]):
        cur = _load()["on"].get(wid)  # read again right before each start: switched off meanwhile = skipped
        if cur is None:
            continue
        root = _find(wid)
        if root is None or str(root) != cur:
            results.append(_err("moved", id=wid))
            continue
        results.append(start(wid, switched_on_only=True))
    return {"v": V, "ok": all(r.get("ok") for r in results), "already": False, "results": results}


LIST_MAX = 30
TITLE_CUT = 80
FILE_MAX = 2 * 1024 * 1024
REC_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
KEY_RE = re.compile(r"^[A-Za-z0-9]{2,4}-[1-9][0-9]{0,8}$")
ACTOR = "human:companion"
HISTORY_LINE = "Meeting transcript added by orch Companion"


def _clean(text: object, limit: int) -> str:
    return "".join(c for c in str(text or "") if c.isprintable() and not 0x80 <= ord(c) <= 0x9F)[:limit]


def ticket_list(wid: str, q: str = "") -> dict:
    """Open tickets (everything not done or dropped), newest change first, at most 30: key and title only."""
    root = _find(wid)
    if root is None:
        return _err("unknown_workspace", id=wid)
    words = ticketsearch.needle(q)
    rows = [
        r
        for r in ticketindex.rows(root)
        if r.get("status") not in ("done", "dropped")
        and isinstance(r.get("key"), str)
        and ticketsearch.matches(r, str(r.get("title") or "").lower(), words)
    ]
    rows.sort(key=lambda r: (r.get("updated_at") or "", r["id"]), reverse=True)
    out = [{"key": r["key"], "title": _clean(r.get("title"), TITLE_CUT)} for r in rows[:LIST_MAX]]
    return {"v": V, "ok": True, "tickets": out}


def _companion_dir() -> Path:
    home = os.environ.get("ORCH_COMPANION_HOME")
    if home:
        return Path(home)
    return Path.home() / "Library" / "Application Support" / "orch Companion"


def _ticket_id(root: Path, key: str) -> str | None:
    if not KEY_RE.match(key or ""):
        return None
    want = key.upper()
    for r in ticketindex.rows(root):
        if str(r.get("key") or "").upper() == want:
            return r["id"]
    return None


def _read_recording(rec: str, path: str) -> bytes | None:
    """The file's bytes when it is a regular file right inside <Companion folder>/recordings/<rec>/; None
    otherwise. The recordings folder and the recording folder may not be links (a linked folder would make an
    outside folder the trusted one), the file is opened without following a link and checked after opening.
    Raises OverflowError when it is over 2 MB."""
    folder = _companion_dir() / "recordings" / rec
    if folder.parent.is_symlink() or folder.is_symlink() or not folder.is_dir():
        return None
    base = Path(os.path.realpath(folder))
    real = Path(os.path.realpath(path))
    if real.parent != base:
        return None
    fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        data = f.read(FILE_MAX + 1)
    if len(data) > FILE_MAX:
        raise OverflowError
    return data


def deliver(wid: str, key: str, path: str, rec: str) -> dict:
    """Attach a meeting transcript to a ticket as meeting-<recording>.md. The same recording again changes
    nothing and answers "already": true."""
    root = _find(wid)
    if root is None:
        return _err("unknown_workspace", id=wid)
    if not REC_RE.match(rec or ""):
        return _err("bad_recording", id=wid)
    tid = _ticket_id(root, key)
    if tid is None:
        return _err("unknown_ticket", id=wid)
    try:
        data = _read_recording(rec, path or "")
    except OverflowError:
        return _err("too_big", id=wid)
    except OSError:
        data = None
    if data is None or not path.lower().endswith(".md"):
        return _err("bad_file", id=wid)
    name = f"meeting-{rec}.md"
    try:
        tickets.no_secret(root, {"transcript": data.decode("utf-8")}, "file")
        tickets.mark_outside(root, tid)  # what people said in a call: never started by itself
        res = tickets.attach(root, tid, name, data, ACTOR, exact=name)
        if not res.get("existed"):
            tickets.apply_op(
                root,
                tid,
                lambda t: tickets.add_history(t, ACTOR, HISTORY_LINE),
                by=ACTOR,
            )
    except UnicodeDecodeError:
        return _err("bad_file", id=wid)
    except Refused:
        return _err("refused", id=wid)
    return {"v": V, "ok": True, "id": wid, "ticket": key.upper(), "already": bool(res.get("existed"))}


def _delivered_path() -> Path:
    return addons.home() / "companion-delivered.json"


def _record(part: str) -> dict:
    try:
        data = json.loads(_delivered_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    tk = data.get(part) if isinstance(data, dict) else None
    return (
        {k: v for k, v in tk.items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(tk, dict)
        else {}
    )


def _delivered() -> dict:
    return _record("tickets")


def _save_delivered(made: dict, part: str = "tickets") -> None:
    other = "sent" if part == "tickets" else "tickets"
    keep = {other: _record(other)} if _record(other) else {}
    p = _delivered_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    procs.write_text_atomic(p, json.dumps({"v": V, **keep, part: made}, indent=2) + "\n")


def new_ticket(wid: str, title: str, rec: str) -> dict:
    """Make a ticket from a typed title. The same (workspace, recording) again returns the same key."""
    root = _find(wid)
    if root is None:
        return _err("unknown_workspace", id=wid)
    if not REC_RE.match(rec or ""):
        return _err("bad_recording", id=wid)
    # Companion sends "<the meeting's calendar title, up to 120> <date>" as it is: every kind of space (a
    # no-break space is not printable) becomes a plain one and a long title is cut, so the meeting still
    # gets its ticket.
    clean = " ".join((title or "").split())
    if len(clean) > 120:
        clean = clean[:119].rstrip() + "…"
    if len(clean) < 3 or _clean(clean, 200) != clean:
        return _err("bad_title", id=wid)
    slot = f"{wid}:{rec}"
    try:
        with services.locked(timeout=30):
            made = _delivered()
            key = made.get(slot)
            if key and not key.startswith("pending:") and _ticket_id(root, key):
                return {"v": V, "ok": True, "id": wid, "key": key, "already": True}
            if key and key.startswith("pending:"):
                # an earlier try stopped between making the ticket and writing it down: take that ticket
                found = [r for r in ticketindex.rows(root) if r.get("title") == key[8:] and r.get("key")]
                if found:
                    made[slot] = found[-1]["key"]
                    _save_delivered(made)
                    return {"v": V, "ok": True, "id": wid, "key": found[-1]["key"], "already": True}
            made[slot] = "pending:" + clean  # written down before the ticket is made
            _save_delivered(made)
            try:
                # made for a recording, whose words follow: marked in the first write
                t = tickets.create(root, clean, ACTOR, ext=tickets.outside_ext())
            except Refused:
                made.pop(slot, None)
                _save_delivered(made)
                return _err("refused", id=wid)
            made[slot] = t["key"]
            _save_delivered(made)
    except Refused:
        return _err("busy", id=wid)
    return {"v": V, "ok": True, "id": wid, "key": t["key"], "already": False}


def _remote_rows(root: Path) -> list[dict]:
    """[{id, name}] of the workspaces this one can send to, from what orch saved (no relay call). A name that
    two workspaces share is left out: it could not be told apart. Raises Refused when the relay is not on."""
    from orch import msgtrust

    relay._cfg(root)  # not connected: Refused
    ids = {
        w.get("id")
        for w in (relay._read_dir(root).get("workspaces") or [])
        if isinstance(w, dict)
        and (w.get("can_send") is None or (w.get("can_send") or {}).get("files") is True)
    }
    names: dict[str, list[str]] = {}
    for c in msgtrust.contacts(root):
        if c["kind"] != "workspace" or c["id"] not in ids or c["state"] not in ("accepted", "not_accepted"):
            continue
        name = " ".join(_clean(relay.clean_untrusted(str(c.get("name") or ""), 60), 60).split())
        if name:
            names.setdefault(name, []).append(c["id"])
    return [{"id": v[0], "name": k} for k, v in sorted(names.items()) if len(v) == 1]


def remotes(wid: str) -> dict:
    """The names of the other workspaces this one can send to over the relay; empty while it is not on."""
    root = _find(wid)
    if root is None:
        return _err("unknown_workspace", id=wid)
    try:
        rows = _remote_rows(root)
    except (Refused, OSError, ValueError):
        rows = []
    return {"v": V, "ok": True, "remotes": [{"name": r["name"]} for r in rows]}


def send(wid: str, to: str, path: str, rec: str) -> dict:
    """Send a meeting transcript to a workspace on another computer as a relay file. The same (workspace,
    recording, name) again sends nothing and answers "already": true."""
    root = _find(wid)
    if root is None:
        return _err("unknown_workspace", id=wid)
    if not REC_RE.match(rec or ""):
        return _err("bad_recording", id=wid)
    try:
        rows = _remote_rows(root)
    except (Refused, OSError, ValueError):
        return _err("relay_off", id=wid)
    hit = next((r for r in rows if r["name"] == (to or "")), None)
    if hit is None:
        return _err("unknown_remote", id=wid)
    try:
        data = _read_recording(rec, path or "")
    except OverflowError:
        return _err("too_big", id=wid)
    except OSError:
        data = None
    if data is None or not path.lower().endswith(".md"):
        return _err("bad_file", id=wid)
    slot = f"{wid}:{rec}:{hit['name']}"
    if slot in _record("sent"):
        return {"v": V, "ok": True, "to": hit["name"], "already": True, "queued": False}
    name = f"meeting-{rec}.md"
    try:
        tickets.no_secret(root, {"transcript": data.decode("utf-8")}, "file")
    except UnicodeDecodeError:
        return _err("bad_file", id=wid)
    except Refused:
        return _err("refused", id=wid)
    try:
        with tempfile.TemporaryDirectory(prefix="orch-send-") as d:
            f = Path(d) / name  # the file goes out under its own plain name, from a copy of what was read
            f.write_bytes(data)
            mid = "m_" + hashlib.sha256(slot.encode("utf-8")).hexdigest()[:16]
            res = relay.send_file(
                root, hit["id"], f, f"Meeting transcript from orch Companion ({name})", mid=mid
            )
    except (Refused, OSError, ValueError, TimeoutError):
        return _err("failed", id=wid)
    try:
        with services.locked(timeout=30):
            made = _record("sent")
            made[slot] = tickets.now()
            _save_delivered(made, "sent")
    except Refused:
        pass  # sent (or kept in the outbox) already: the fixed message id makes a second try the same message
    return {"v": V, "ok": True, "to": hit["name"], "already": False, "queued": res.get("sent") is False}
