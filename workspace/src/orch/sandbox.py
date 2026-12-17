"""Helper sandbox, step 1 (ORCH-4378, plan ORCH-4110): the setting, the start line, the refusal under
`required`. Nothing is enforced yet: every engine says "not limited yet" until its own step builds it.

The setting is kept per machine in the orch home, keyed by the workspace's real path, never in the
workspace (like the permission mode): a committed .orch/config.toml or a helper editing workspace files cannot
change it.
The engines of later steps keep the orch home out of a helper's reach.

    mode     off (no limits, today) | on (limit when this computer can, say so when not) | required (refuse
             the start when this computer cannot limit)
    network  off | list (the helper's AI service and the addresses in `hosts`) | open
    hosts    the person's extra addresses for `list`

A ticket may only narrow the workspace (a stricter mode, a smaller network); what is in force is the
stricter of the two. A helper may make a setting stricter, never wider; removing a ticket's narrowing and
anything wider is a person's choice (settingrules: "Helpers may only make it stricter").
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from orch.errors import Refused

MODES = ("off", "on", "required")  # stricter to the right
NETWORKS = ("open", "list", "off")  # stricter to the right
DEFAULT = {"mode": "off", "network": "open", "hosts": []}
KEYS = ("sandbox.mode", "sandbox.network", "sandbox.hosts")
TICKET_KEYS = ("sandbox.mode", "sandbox.network")
CLEAR = "workspace"  # `orch config set sandbox.mode workspace --ticket <id>`: the workspace's value again
MAX_HOSTS = 50
_LABEL = r"[a-z0-9]([a-z0-9-]*[a-z0-9])?"
_HOST = re.compile(rf"^(?=.{{1,253}}\Z){_LABEL}(\.{_LABEL})*(:[0-9]{{1,5}})?\Z")
_TID = re.compile(r"^t_[a-z0-9]{1,32}\Z")

# One engine per system: the step that builds it sets `limits` once every escape test passes there.
ENGINES = {
    "darwin": {"system": "macOS", "engine": "Seatbelt", "limits": False},
    "linux": {"system": "Linux", "engine": "bubblewrap", "limits": False},
    "win32": {"system": "Windows", "engine": "AppContainer", "limits": False},
}


def engine(platform: str | None = None) -> dict:
    """The engine that would limit helpers on this computer, and whether it does yet."""
    p = platform or sys.platform
    key = "linux" if p.startswith("linux") else p
    e = ENGINES.get(key) or {"system": p, "engine": "none", "limits": False}
    return dict(e)


# ------------------------------------------------------------------ storage (orch home)


def _file() -> Path:
    from orch import addons

    return addons.home() / "sandbox.json"


def _mine(root: Path) -> dict:
    import json

    from orch import config

    try:
        doc = json.loads(_file().read_text(encoding="utf-8"))
        mine = doc.get(config._perm_key(root)) if isinstance(doc, dict) else None
    except (OSError, ValueError, Refused):  # no usable orch home: the defaults
        return {}
    return mine if isinstance(mine, dict) else {}


def _save(root: Path, change) -> None:
    from orch import config

    p = _file()
    with config._writing(p.with_name(".sandbox.lock"), p):
        doc = config._read_for_write(p)
        mine = doc.get(config._perm_key(root))
        mine = dict(mine) if isinstance(mine, dict) else {}
        change(mine)
        doc[config._perm_key(root)] = mine
        config._write_private(p, doc)


def _clean(d: dict) -> dict:
    out = {}
    if d.get("mode") in MODES:
        out["mode"] = d["mode"]
    if d.get("network") in NETWORKS:
        out["network"] = d["network"]
    hosts = d.get("hosts")
    if isinstance(hosts, list):
        out["hosts"] = [h for h in hosts if isinstance(h, str) and _HOST.match(h)][:MAX_HOSTS]
    return out


def workspace(root: Path | None) -> dict:
    """The workspace's setting, defaults filled in."""
    if root is None:
        return dict(DEFAULT, hosts=[])
    return {**DEFAULT, "hosts": [], **_clean(_mine(root))}


def ticket(root: Path | None, tid: str | None) -> dict:
    """The ticket's own narrowing (only the keys it set)."""
    if root is None or not tid:
        return {}
    all_t = _mine(root).get("tickets")
    t = all_t.get(tid) if isinstance(all_t, dict) else None
    return {k: v for k, v in _clean(t).items() if k != "hosts"} if isinstance(t, dict) else {}


def _stricter(key: str, a: str, b: str) -> str:
    order = MODES if key == "mode" else NETWORKS
    return a if order.index(a) >= order.index(b) else b


def effective(root: Path | None, tid: str | None = None) -> dict:
    """What is in force for a run of this ticket: the stricter of the workspace and the ticket."""
    ws = workspace(root)
    own = ticket(root, tid)
    out = dict(ws)
    for k in TICKET_KEYS:
        name = k.split(".", 1)[1]
        if name in own:
            out[name] = _stricter(name, ws[name], own[name])
    out["narrowed"] = any(out[k.split(".", 1)[1]] != ws[k.split(".", 1)[1]] for k in TICKET_KEYS)
    return out


# ------------------------------------------------------------------ changing it


def _parse(key: str, value: str):
    v = str(value).strip().lower()
    if key == "sandbox.mode":
        if v not in MODES:
            raise Refused(f"'{value}' is not a sandbox mode. Pick one of: {', '.join(MODES)}.")
        return v
    if key == "sandbox.network":
        if v not in NETWORKS:
            raise Refused(f"'{value}' is not a network choice. Pick one of: off, list, open.")
        return v
    if v in ("", "none"):
        return []
    hosts = sorted({h.strip() for h in v.split(",") if h.strip()})
    bad = [h for h in hosts if not _HOST.match(h) or int(h.rpartition(":")[2] if ":" in h else 1) > 65535]
    if bad:
        raise Refused(
            f"'{bad[0][:80]}' is not an address. Give host names like api.example.com, comma separated."
        )
    if len(hosts) > MAX_HOSTS:
        raise Refused(f"At most {MAX_HOSTS} addresses.")
    return hosts


def wider(root: Path, key: str, value: str, tid: str | None = None) -> bool:
    """Would this value let helpers do more than what is in force now (for the ticket, when given)?
    Fails closed: a value that cannot be read counts as wider."""
    try:
        new = None if tid and str(value).strip().lower() == CLEAR else _parse(key, value)
    except Refused:
        return True
    now = effective(root, tid) if tid else workspace(root)
    name = key.split(".", 1)[1]
    if new is None:  # back to the workspace's value: wider whenever the ticket narrowed this
        return now[name] != workspace(root)[name]
    if key == "sandbox.hosts":
        return not set(new) <= set(now["hosts"])
    return _stricter(name, now[name], new) != new


def _check_tid(root: Path, tid: str) -> str:
    from orch import tickets

    tid = tickets.resolve(root, tid)  # a key (ORCH-12) becomes its id
    tid = tickets.load(root, tid)["id"]  # an unknown ticket is refused
    if not _TID.match(tid):
        raise Refused("That ticket cannot carry a sandbox setting.")
    return tid


def set_value(root: Path, key: str, value: str, who: str, tid: str | None = None) -> dict:
    """Save one sandbox key for the workspace, or (tid) narrow one ticket. A helper may only make it
    stricter. Returns what is in force afterwards (for the ticket when given)."""
    if key not in KEYS:
        raise Refused(f"Unknown sandbox setting {key}.")
    person = str(who).startswith("human:")
    if tid:
        tid = _check_tid(root, tid)
        if key not in TICKET_KEYS:
            raise Refused("A ticket narrows only sandbox.mode and sandbox.network.")
    if (
        not person
        and key == "sandbox.mode"
        and str(value).strip().lower() == "required"
        and not engine()["limits"]
    ):
        # stricter on paper, but with no engine it stops every start: a helper must not lock the person out
        raise Refused(
            "Only a person sets the sandbox to required while orch cannot limit helpers on "
            f"{engine()['system']}: "
            "it would stop every helper start. Ask the person on your ticket with orch ask."
        )
    if not person and wider(root, key, value, tid):
        import shlex

        target = f" --ticket {tid}" if tid else ""
        raise Refused(
            "Only a person loosens the sandbox; making it stricter is fine. Ask with a card they apply in "
            'one click: orch ask <ticket> "Loosen the sandbox?" --run '
            + shlex.quote(f"orch config set {key} {shlex.quote(str(value))}{target}")
        )
    name = key.split(".", 1)[1]
    clear = bool(tid) and str(value).strip().lower() == CLEAR
    new = None if clear else _parse(key, value)

    def change(mine: dict) -> None:
        if not tid:
            mine[name] = new
            return
        all_t = mine.get("tickets")
        all_t = dict(all_t) if isinstance(all_t, dict) else {}
        own = dict(all_t.get(tid) or {})
        if new is None:
            own.pop(name, None)
        else:
            own[name] = new
        if own:
            all_t[tid] = own
        else:
            all_t.pop(tid, None)
        mine["tickets"] = all_t

    _save(root, change)
    return effective(root, tid)


# ------------------------------------------------------------------ the start line


def start_line(root: Path | None, tid: str | None = None, platform: str | None = None) -> str:
    """One plain line for every run start: what the sandbox limits for this run, and whether this computer
    really limits it."""
    s = effective(root, tid)
    e = engine(platform)
    whose = " (narrowed for this ticket)" if s.get("narrowed") else ""
    if s["mode"] == "off":
        return "Sandbox off: this helper can read and change every file you can and reach any address."
    net = {
        "off": "only its AI service",
        "list": f"only its AI service and {len(s['hosts'])} more address"
        + ("" if len(s["hosts"]) == 1 else "es")
        + " (data can still leave through them)",
        "open": "any address",
    }[s["network"]]
    meant = f"Sandbox {s['mode']}{whose}. Files: only the workspace and this ticket's copy. Network: {net}."
    if e["limits"]:
        return meant
    return (
        f"{meant} Not limited yet: orch cannot limit helpers on {e['system']} yet, so this helper can still "
        "read and change every file you can and reach any address."
    )


def prompt_lines(root: Path | None, tid: str | None = None) -> list[str]:
    """For the helper's start text: only when the sandbox is not off."""
    if effective(root, tid)["mode"] == "off":
        return []
    return [start_line(root, tid) + " Never try to get around it; ask the person on your ticket instead."]


def wrap(argv: list[str], root: Path, tid: str | None = None) -> list[str]:
    """The command line that runs `argv` inside this computer's engine. Step 1 has no engine: unchanged.
    The steps that build an engine (Seatbelt, bubblewrap, AppContainer) put it here, and the escape tests
    (sandboxescape) prove it before `limits` is set."""
    return list(argv)


def check_start(root: Path, tid: str | None, platform: str | None = None) -> None:
    """`required` and this computer cannot limit helpers: no start."""
    s = effective(root, tid)
    e = engine(platform)
    if s["mode"] == "required" and not e["limits"]:
        raise Refused(
            "No helper started: the sandbox is required here, but orch cannot limit helpers on "
            f"{e['system']} yet. A person can set it to on (start with a warning): "
            "orch config set sandbox.mode on"
        )
