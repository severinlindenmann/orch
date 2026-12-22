"""A helper's call that waits for a person to sign in again (ORCH-4619).

When a server's sign-in runs out during a run and cannot be renewed, orch's MCP door (mcpdoor_up.py) holds
the helper's tool call for WAIT seconds instead of failing it, and writes here who waits for what. Home,
the ticket, Chat and the phone show it with one Sign in again button; the call goes on as soon as the
person signed in.

    .orch/run/mcp-waits/<run>-<server>.json   {schema, server, run, ticket, until, left}

No secret is in it, and nothing trusts it: a row shows only while the server's kept sign-in really ran out,
so a file a helper writes by itself can at most name a server that needs a sign-in anyway.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import time
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = "orch.mcp-wait/1"
WAIT = 300  # seconds a call waits for the person
KEEP = 7 * 86400  # an old record of a server nobody signed in to again
SIZE = 4096  # bytes of a record: a helper can write here, so nothing in it is trusted
# a link is not followed and a pipe never blocks the page or a sign-out
_OPEN = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_RUN = re.compile(r"[A-Za-z0-9_-]{1,80}")


def folder(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "mcp-waits"


def _file(root: Path, run: str, server: str) -> Path:
    return folder(root) / f"{run if _RUN.fullmatch(run or '') else 'run'}-{server}.json"


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(p: Path, doc: dict) -> None:
    from orch import runs

    p.parent.mkdir(parents=True, exist_ok=True)
    runs._atomic(p, json.dumps(doc) + "\n", 0o600)


def begin(root: Path, run: str, server: str, ticket: str, until: float) -> None:
    doc = {"schema": SCHEMA, "server": server, "run": run, "ticket": ticket, "until": until, "left": False}
    with contextlib.suppress(OSError):
        _write(_file(root, run, server), doc)


def left(root: Path, run: str, server: str, ticket: str, until: float) -> None:
    """The helper goes on without the server: the notice stays, in other words, until the person signs in."""
    doc = {"schema": SCHEMA, "server": server, "run": run, "ticket": ticket, "until": until, "left": True}
    with contextlib.suppress(OSError):
        _write(_file(root, run, server), doc)


def _records(root: Path):
    try:
        files = sorted(folder(root).glob("*.json"))
    except OSError:
        return
    for p in files:
        try:
            fd = os.open(p, _OPEN)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    continue
                raw = os.read(fd, SIZE)  # a longer one is cut, so it is no JSON
            finally:
                os.close(fd)
            doc = json.loads(raw)
        except (OSError, ValueError, RecursionError):
            continue
        if (
            isinstance(doc, dict)
            and doc.get("schema") == SCHEMA
            and all(isinstance(doc.get(k), str) for k in ("server", "run", "ticket"))
            and type(doc.get("until")) in (int, float)
            and 0 <= doc["until"] <= time.time() + WAIT + 60  # not NaN, not endless
        ):
            yield p, doc


def clear(root: Path, server: str) -> None:
    """The person signed in (or signed out): nobody waits for this server any more. It never raises: a notice
    must not stop a sign-in or a sign-out."""
    with contextlib.suppress(Exception):
        for p, doc in _records(root):
            if doc["server"] == server or time.time() - doc["until"] > KEEP:
                with contextlib.suppress(OSError):
                    p.unlink()


def label(entry: dict) -> str:
    """The server as the person calls it: its label, else its name in plain words."""
    given = entry.get("label")
    if isinstance(given, str) and given.strip() and given.isprintable():
        return given.strip()[:64]
    words = re.sub(r"[-_]+", " ", entry["name"]).strip() or entry["name"]
    return words[0].upper() + words[1:]


def rows(root: Path) -> list[dict]:
    """[{name, label, waits: [{ticket, until, waiting}]}] per server whose sign-in ran out while a helper used
    it, the soonest first. One wait per ticket. [] when nothing waits (no server list is read then)."""
    found = list(_records(root))
    if not found:
        return []
    from orch import mcplist, mcpsignin, tickets

    now, by = time.time(), {}
    on = {e["name"]: e for e in mcplist.entries(root) if e["state"] == "on"}
    for _p, doc in found:
        e = on.get(doc["server"])
        if e is None or now - doc["until"] > KEEP:
            continue
        if mcpsignin.state(root, e["name"], e["source"], e["server"]) != mcpsignin.AGAIN:
            continue
        try:
            if tickets.load(root, doc["ticket"]).get("status") in ("done", "dropped"):
                continue
        except Exception:  # noqa: BLE001 - its ticket is gone or cannot be read: nobody to name
            continue
        waits = by.setdefault(e["name"], {"name": e["name"], "label": label(e), "waits": {}})["waits"]
        waiting = doc.get("left") is not True and doc["until"] > now
        old = waits.get(doc["ticket"])
        if old is None or (waiting, doc["until"]) > (old["waiting"], old["at"]):
            waits[doc["ticket"]] = {"waiting": waiting, "at": doc["until"]}
    out = []
    for r in by.values():
        ws = sorted(r["waits"].items(), key=lambda kv: (not kv[1]["waiting"], kv[1]["at"]))
        waits = [{"ticket": t, "until": _iso(w["at"]), "waiting": w["waiting"]} for t, w in ws]
        out.append({**r, "waits": waits})
    return sorted(out, key=lambda r: (not r["waits"][0]["waiting"], r["waits"][0]["until"]))


def tell_phone(root: Path, server: str, ticket: str, until: float) -> bool:
    """One push per wait: "Migros Online: sign in again. A helper waits until 11:31: ORCH-12". It belongs to
    the ticket, so a tap opens it. Never the ticket's title (contracts/tool-alert.md). True when sent."""
    from orch import addons, mcplist, notify, phone_view, relay, tickets

    if "relay" not in addons.active(root) or not phone_view._paired(root):
        return False
    if notify.may_send(root, "logins", urgent=True) != notify.SEND:  # its switch in Settings > Notifications
        return False
    e = next((x for x in mcplist.entries(root) if x["name"] == server), {"name": server})
    t = tickets.load(root, ticket)
    where = "Chat" if t.get("general") is True else t.get("key") or "a ticket"
    at = datetime.fromtimestamp(until).strftime("%H:%M")
    body = {"text": f"{label(e)}: sign in again. A helper waits until {at}: {where}"}
    relay._message(root, "phones", "text", body, ticket=ticket)
    return True
