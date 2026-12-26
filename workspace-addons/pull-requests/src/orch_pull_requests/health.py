"""The Health card on Home (ORCH-4649): relay, publish, the base branch's checks the helpers and the merge queue in one row.

The background watcher asks every EVERY_SECS and keeps the answers in health.json; the card (`orch pull-requests
health --json`) only reads that file and the queue on this computer, so opening Home never waits for a server.
Relay and publish are asked, and named, only when they are turned on and connected here (R1.1). `/health` is an
open address: no token is sent.

health.json: {"schema": "orch.pull-requests-health/1", "checked_at", "servers": {"relay": true|false, ...},
"base": {"repo", "name", "state": "green" | "red" | "unknown"} | null}
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import poll, settings, store

SCHEMA = "orch.pull-requests-health/1"
EVERY_SECS = 300
OLD_SECS = 3 * EVERY_SECS  # older than this: the card says that nothing is checking
TIMEOUT = 5  # seconds for one server
SERVERS = (("relay", "Relay"), ("publish", "Publish"))
GREEN = ("success", "neutral")
BASE_CHIP = {"green": ("checks pass", "good"), "red": ("checks fail", "bad")}


def _file(root: Path) -> Path:
    return store.folder(root) / "health.json"


def load(root: Path) -> dict:
    try:
        poll._safe_dir(root, create=False)
        path = _file(root)
        data = {} if path.is_symlink() else json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) and data.get("schema") == SCHEMA else {}


def servers_on(root: Path) -> list[str]:
    """relay and publish, each only when it is turned on and connected in this workspace."""
    from orch import addons, look

    on, connected = addons.active(root), look.connected(root)
    return [name for name, _ in SERVERS if name in on and name in connected]


def server_ok(root: Path, name: str) -> bool:
    """Does the server answer `ok` at /health?"""
    from orch import net

    try:
        url = net.load_service(root, name)["url"] + "/health"
        _, raw = net.call("GET", url, timeout=TIMEOUT, limit=256, redirects=False, retry=False)
    except Exception:  # noqa: BLE001 - refused, down, garbled or a broken connection file: all "no answer"
        return False
    return raw.decode("utf-8", "replace").split()[:1] == ["ok"]


def base_state(root: Path, github) -> dict | None:
    """The checks of the branch the merge queue last worked on; None when nothing was ever in the queue."""
    row = next((r for r in reversed(store.read(root)) if r.get("repo")), None)
    names = settings.bases(root)
    if row is None or not names:
        return None
    base = row["base"] if row.get("base") in names else names[0]
    try:
        runs = github().base_runs(row["repo"], base)
    except store.Refused:  # no gh on this computer
        runs = None
    state = "unknown" if not runs else "green" if all(r["conclusion"] in GREEN for r in runs) else "red"
    return {"repo": row["repo"], "name": base, "state": state}


def tend(root: Path, github, now: float | None = None) -> bool:
    """Ask again when the last answers are EVERY_SECS old. True when it asked."""
    from orch import procs

    now = time.time() if now is None else now
    at = poll._stamp(load(root).get("checked_at"))
    if at is not None and 0 <= now - at < EVERY_SECS:
        return False
    data = {
        "schema": SCHEMA,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "servers": {name: server_ok(root, name) for name in servers_on(root)},
        "base": base_state(root, github),
    }
    poll._safe_dir(root, create=True)
    procs.write_text_atomic(_file(root), json.dumps(data, indent=1) + "\n")
    return True


def _helpers_chip(root: Path) -> dict:
    from orch import standstill as core

    got = core.helpers(root)
    return {"label": got["label"], "tone": "bad" if got["stands"] else "good"}


def _queue_chip(root: Path, now: float) -> dict:
    from . import standstill
    from .cli import blocking, without_runner

    waiting = without_runner(root)
    if waiting:
        return {"label": f"Merge queue: stopped, {waiting} waiting", "tone": "bad"}
    if blocking(root):
        return {"label": "Merge queue: a check blocks it", "tone": "bad"}
    got = standstill.look(root, now)
    return {"label": f"Merge queue: {standstill.label(got)}", "tone": "bad" if got["stands"] else "good"}


def problems(root: Path) -> list[tuple[str, str]]:
    """For the Manager's task (ORCH-4698): [(key, words)] of what the card shows as not working."""
    card = view(root)
    bad = [c["label"] for c in card["blocks"][0]["items"] if c["tone"] == "bad"]
    out = [(label.split(":")[0], label) for label in bad]
    return (
        [*out, ("old", f"Servers and checks: {card['notice']}")] if card.get("notice_tone") == "warn" else out
    )


def view(root: Path, now: float | None = None) -> dict:
    """The card: one row of chips (orch.addon-view/1). The helpers and the queue are read now, the rest is
    the last answer."""
    now = time.time() if now is None else now
    data = load(root)
    at = poll._stamp(data.get("checked_at"))
    old = at is None or now - at > OLD_SECS  # an old answer is never shown as good or bad
    servers = data.get("servers") if isinstance(data.get("servers"), dict) else {}
    on = servers_on(root)  # turned off since the last answer: not named any more
    chips = [
        {"label": f"{label}: not known", "tone": "neutral"}
        if old
        else {"label": f"{label}: works", "tone": "good"}
        if servers[name] is True
        else {"label": f"{label}: no answer", "tone": "bad"}
        for name, label in SERVERS
        if name in servers and name in on
    ]
    base = data.get("base")
    if isinstance(base, dict) and base.get("name"):
        words, tone = BASE_CHIP.get("" if old else base.get("state"), ("not known", "neutral"))
        chips.append({"label": f"{str(base['name'])[:24]}: {words}", "tone": tone})
    chips += [_helpers_chip(root), _queue_chip(root, now)]
    out = {
        "schema": "orch.addon-view/1",
        "generated_at": data["checked_at"] if at is not None else poll.now(),
        "blocks": [{"type": "chips", "items": chips}],
    }
    if at is None:
        out["notice"] = "The first check has not run yet."
    elif old:
        out["notice"] = "Not checked for a while."
        out["notice_tone"] = "warn"
    return out
