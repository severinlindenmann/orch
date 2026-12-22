"""What the fleet file wants, what is there, and the list of changes between them (the plan view).

Objects have a kind and a name ("workspace/kunde-a"). Each kind turns the file into a flat dict of fields; the
plan compares it with what was found. The finder is the saved state in this version; later versions read the
servers' admin lists and the workspaces themselves and give the same shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .fleetfile import FleetFile, Refused

# Fields of a workspace that cannot change once it exists (the Linux user, its folder, the ticket key code).
FIXED = {"workspace": ("user", "folder", "code")}
ORDER = ("server", "release", "group", "workspace")


@dataclass
class Change:
    action: str  # add | change | keep | orphan
    kind: str
    name: str
    fields: dict = field(default_factory=dict)  # field -> [old, new] for change; field -> new for add

    @property
    def key(self) -> str:
        return f"{self.kind}/{self.name}"

    def as_json(self) -> dict:
        return {"action": self.action, "kind": self.kind, "name": self.name, "fields": self.fields}


def wanted(ff: FleetFile) -> dict[str, dict]:
    """The file as flat objects: key -> fields. Store items appear by name only, never by value."""
    d = ff.data
    s = ff.server
    out: dict[str, dict] = {}
    fw = s.get("firewall", {})
    out[f"server/{s['name']}"] = {
        "roles": sorted(s["roles"]),
        "private_if": s["private_if"],
        "apps": s.get("apps", "none"),
        "relay_host": s.get("relay", {}).get("host"),
        "publish_host": s.get("publish", {}).get("host"),
        "private_wait": s.get("private_wait", 120),
        "firewall": fw.get("enabled", True),
        "keep_public_ssh": fw.get("keep_public_ssh", False),
        "private_udp_port": fw.get("private_udp_port"),
        "rollback_after": fw.get("rollback_after", 600),
        "store": d.get("store", {}).get("kind", "file"),
    }
    for k, r in d["releases"].items():
        if k.startswith("x-"):
            continue
        out[f"release/{k}"] = (
            {"commit": r["commit"]}
            if k == "orch"
            else {"version": r["version"], **{f"sha256_{a}": v for a, v in sorted(r["sha256"].items())}}
        )
    for g in d.get("groups", []):
        out[f"group/{g['name']}"] = {}
    for w in d.get("workspaces", []):
        m = w.get("model", {})
        pub = w.get("publish", False)
        fields = {
            "user": w["user"],
            "folder": w["folder"],
            "code": w["code"],
            "group": w.get("group"),
            "agent": w.get("agent"),
            "addons": sorted(w.get("addons", [])),
            "relay": w.get("relay", False),
            "publish": {k: pub.get(k, False) for k in ("files", "apps", "permanent", "public")}
            if pub
            else False,
            "model": m.get("source"),
            "model_item": m.get("item"),
            "budget_usd": m.get("budget", {}).get("usd"),
            "budget_period": m.get("budget", {}).get("period", "month") if "budget" in m else None,
            "subscription_fallback": m.get("subscription_fallback", False) if m else None,
            "dashboard_port": w.get("dashboard", {}).get("port"),
        }
        out[f"workspace/{w['name']}"] = fields
    return out


def found(state: dict) -> dict[str, dict]:
    """What is there, from the saved state (key -> fields)."""
    return {k: dict(v.get("fields", {})) for k, v in state.get("objects", {}).items() if isinstance(v, dict)}


def _sort_key(key: str):
    kind, _, name = key.partition("/")
    return (ORDER.index(kind) if kind in ORDER else len(ORDER), name)


def plan(ff: FleetFile, state: dict) -> list[Change]:
    if state.get("install") and state["install"] != ff.install:
        raise Refused(f"{ff.path}: this server was set up for install '{state['install']}', the file says "
                      f"'{ff.install}'. One server holds one installation: use the file of '{state['install']}'.")  # fmt: skip
    want = wanted(ff)
    have = found(state)
    changes: list[Change] = []
    for key in sorted(set(want) | set(have), key=_sort_key):
        kind, _, name = key.partition("/")
        if key not in have:
            changes.append(
                Change("add", kind, name, {k: v for k, v in want[key].items() if v not in (None, [])})
            )
            continue
        if key not in want:
            changes.append(Change("orphan", kind, name))
            continue
        diff = {k: [have[key].get(k), v] for k, v in want[key].items() if have[key].get(k) != v}
        for f in FIXED.get(kind, ()):
            if f in diff and have[key].get(f) is not None:
                idx = next(i for i, w in enumerate(ff.data["workspaces"]) if w["name"] == name)
                line = ff.line(("workspaces", idx, f))
                raise Refused(f"Line {line}: workspace {name} has {f} '{have[key][f]}' on this server; {f} cannot "
                              "change. Put the old value back, or add a workspace with a new name.")  # fmt: skip
        changes.append(Change("change" if diff else "keep", kind, name, diff))
    return changes


def _show(v) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        return ", ".join(map(str, v)) or "none"
    if isinstance(v, dict):
        on = [k for k, x in v.items() if x]
        return ", ".join(on) or "none"
    if isinstance(v, str) and len(v) == 64 and all(ch in "0123456789abcdef" for ch in v):
        return v[:12] + "..."  # a checksum: the start is enough to see it changed
    return "none" if v is None else str(v)


LABEL = {
    "private_if": "private network", "relay_host": "relay host", "publish_host": "publish host",
    "keep_public_ssh": "public SSH", "model_item": "key item", "budget_usd": "budget USD",
    "budget_period": "budget period", "subscription_fallback": "subscription fallback",
    "dashboard_port": "dashboard port", "private_wait": "wait for private network (s)",
    "private_udp_port": "private network port", "rollback_after": "firewall rollback after (s)",
    "store": "store", "sha256_x86_64": "checksum x86_64", "sha256_aarch64": "checksum aarch64",
}  # fmt: skip


def lines(ff: FleetFile, changes: list[Change]) -> list[str]:
    mark = {"add": "+", "change": "~", "keep": "=", "orphan": "!"}
    out = [f"Plan for install {ff.install} ({ff.path.name}):"]
    for c in changes:
        if c.action == "add":
            detail = "; ".join(f"{LABEL.get(k, k)} {_show(v)}" for k, v in c.fields.items())
            text = f"new{': ' + detail if detail else ''}"
        elif c.action == "change":
            text = "; ".join(f"{LABEL.get(k, k)} {_show(o)} -> {_show(n)}" for k, (o, n) in c.fields.items())
        elif c.action == "keep":
            text = "nothing to change"
        else:
            text = "on this server but not in the file (kept; it is only reported)"
        out.append(f"  {mark[c.action]} {c.kind} {c.name}: {text}")
    n = {a: sum(1 for c in changes if c.action == a) for a in ("add", "change", "orphan")}
    if not n["add"] and not n["change"]:
        out.append("Nothing to change." + (f" {n['orphan']} not in the file." if n["orphan"] else ""))
    else:
        out.append(f"{n['add']} to add, {n['change']} to change, {n['orphan']} not in the file. "
                   "This is the plan only: nothing was changed.")  # fmt: skip
    return out
