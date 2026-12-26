"""orch fleet apply, part 2: groups and workspaces on relay and publish, connecting each workspace, its dashboard.

Admin calls run only here, in the root process, with the admin tokens of this server's relay and publish; each
workspace user gets only its own workspace token, on stdin. The truth is the admin APIs: a workspace is ours when it
carries the tag fleet-<install>. A workspace that exists but whose folder is not connected to it (a run that stopped
after the create) gets a fresh token and connects; a second run with nothing to do makes no admin write.
"""

from __future__ import annotations

import json
import subprocess
import tomllib

from .fleetfile import FleetFile, Refused

ADMIN = {"relay": (8412, "X-Orch-Admin"), "publish": (8411, "x-orch-admin")}
DASH_UNIT = "orch-dashboard.service"


def tag(ff: FleetFile) -> str:
    return f"fleet-{ff.install}"


class Admin:
    """One service's admin API on the private address; counts its writes (a second run must make none)."""

    def __init__(self, sysm, paths, role: str, private_ip: str):
        port, self.header = ADMIN[role]
        self.role, self.sysm, self.base = role, sysm, f"http://{private_ip}:{port}/admin/api"
        from .serversetup import _read_key

        f = paths(f"/etc/orch-{role}/admin-token")
        token = _read_key(f)  # never through a link: the folder is the service user's
        if token is None:
            raise Refused(
                f"{role} is not set up on this server ({f} is missing): run orch fleet server setup first."
            )
        self.token = token.strip()
        self.writes = 0
        self._list: list[dict] | None = None

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        if method != "GET":
            self.writes += 1
        status, data = self.sysm.http_json(method, self.base + path, {self.header: self.token}, body)
        if status not in (200, 201, 204):
            why = (data or {}).get("error") if isinstance(data, dict) else None
            raise Refused(
                f"{self.role} answered {status} to {method} {path}{': ' + str(why) if why else ''}."
            )
        return data or {}

    def all(self, path: str) -> list[dict]:
        """Every item of a list, page by page."""
        items, after = [], None
        while True:
            page = self.call("GET", path + (f"?after={after}" if after else ""))
            items += page.get("items", [])
            after = page.get("next")
            if not after:
                return items

    def workspaces(self) -> list[dict]:
        if self._list is None:
            self._list = self.all("/workspaces")
        return self._list


def groups(ff: FleetFile, relay: Admin, steps) -> dict[str, str]:
    """Relay groups of the file by name -> id (made when missing)."""
    have = {g["name"].lower(): g["id"] for g in relay.all("/groups")}
    out, made = {}, []
    for g in ff.data.get("groups", []):
        gid = have.get(g["name"].lower())
        if gid is None:
            gid = relay.call("POST", "/groups", {"name": g["name"]})["id"]
            made.append(g["name"])
        out[g["name"]] = gid
    steps("relay groups", "changed" if made else "ok", ", ".join(made or out) or "none")
    return out


def _connected_to(me, w: dict, role: str) -> str | None:
    try:
        data = json.loads(me.read(f"{w['folder']}/.orch/secrets/{role}.json") or "{}")
        return data.get("workspace") if isinstance(data, dict) else None
    except (Refused, ValueError):
        return None


def _find(ff: FleetFile, admin: Admin, name: str) -> dict | None:
    item = next((x for x in admin.workspaces() if x.get("name") == name), None)
    if item is not None and tag(ff) not in (item.get("tags") or []):
        raise Refused(f"{admin.role} already has a workspace named {name} that this installation did not make "
                      f"(no tag {tag(ff)}). Rename one of them.")  # fmt: skip
    return item


def relay_workspace(ff: FleetFile, w: dict, relay: Admin, gids: dict, me, paths, steps) -> str:
    step = f"{w['name']}: relay"
    url = f"https://{ff.server['relay']['host']}"
    item = _find(ff, relay, w["name"])
    gid = gids.get(w["group"]) if w.get("group") else None
    did = []
    if item is None:
        made = relay.call(
            "POST", "/workspaces", {"name": w["name"], "tags": [tag(ff)], **({"group": gid} if gid else {})}
        )
        wid, token = made["id"], made["token"]
        did.append("registered")
    else:
        wid, token = item["id"], None
        if gid and item.get("group") != gid:
            relay.call("PATCH", f"/workspaces/{wid}", {"group": gid})
            did.append("group changed")
    if _connected_to(me, w, "relay") != wid:
        if token is None:  # made earlier, never connected (a stopped run): a fresh token, the old one is void
            token = relay.call("POST", f"/workspaces/{wid}/token")["token"]
        me.orch_cmd(w["folder"], "relay", "connect", url, "--workspace", wid, stdin=token + "\n")
        did.append("connected")
    return steps(step, "changed" if did else "ok", ", ".join(did) or wid)


def refresh_lists(done: list, steps) -> str:
    """Each relay workspace takes the relay's list of who it may write to (no admin call). A workspace connected
    before its group's others has an old list until it refreshes (harness VM: walk-a could not write to walk-b).
    Only after a run that registered, connected or moved a relay workspace; a failed refresh is said, not fatal."""
    late = []
    for w, me in done:
        try:
            if me.orch_cmd(w["folder"], "relay", "refresh", check=False).returncode:
                late.append(w["name"])
        except (
            OSError,
            subprocess.SubprocessError,
            Refused,
        ):  # one that cannot refresh never stops the others
            late.append(w["name"])
    if late:
        return steps("relay lists", "failed", "not refreshed: " + ", ".join(late) + "; run again")
    return steps("relay lists", "changed", "refreshed for " + ", ".join(w["name"] for w, _ in done))


def _rights(w: dict) -> dict:
    p = w.get("publish") or {}
    return {k: bool(p.get(k, False)) for k in ("files", "apps", "permanent", "public")}


def publish_workspace(ff: FleetFile, w: dict, pub: Admin, me, paths, steps) -> str:
    step = f"{w['name']}: publish"
    url = f"https://{ff.server['publish']['host']}"
    want = _rights(w)
    item = _find(ff, pub, w["name"])
    did = []
    if item is None:
        made = pub.call("POST", "/workspaces", {"name": w["name"], "tags": [tag(ff)], "rights": want})
        wid, token = made["id"], made["token"]
        did.append("registered")
    else:
        wid, token = item["id"], None
        if {k: bool((item.get("rights") or {}).get(k)) for k in want} != want:
            pub.call("PATCH", f"/workspaces/{wid}", {"rights": want})  # the whole set: a missing right is off
            did.append("rights " + ", ".join(k for k, v in want.items() if v))
    if _connected_to(me, w, "publish") != wid:
        if token is None:
            token = pub.call("POST", f"/workspaces/{wid}/token")["token"]
        text = f"orch publish connect {url} --workspace {wid} --token {token}\n"  # on stdin only, never argv
        me.orch_cmd(w["folder"], "publish", "connect", "--paste", stdin=text)
        did.append("connected")
    return steps(step, "changed" if did else "ok", ", ".join(did) or wid)


def dashboard(ff: FleetFile, w: dict, me, sysm, paths, steps, private_ip: str) -> str:
    """The workspace dashboard as the user's own background service, reachable on the private address only."""
    port = (w.get("dashboard") or {}).get("port")
    step = f"{w['name']}: dashboard"
    if not port:
        return steps(step, "skipped", "no dashboard port in the file")
    did = []
    try:
        dash = tomllib.loads(me.read(f"{w['folder']}/.orch/config.toml") or "").get("dashboard", {})
    except (Refused, tomllib.TOMLDecodeError):
        dash = {}
    if (dash.get("listen"), dash.get("listen_port"), dash.get("listen_name")) != (
        private_ip,
        port,
        w["name"],
    ):
        me.orch_cmd(w["folder"], "dashboard", "remote", "on", "--listen", private_ip, "--port", str(port),
                    "--name", w["name"])  # fmt: skip
        did.append(f"on {private_ip}:{port}")
    unit_path = f"/home/{w['user']}/.config/systemd/user/{DASH_UNIT}"
    # The private listener opens only when the dashboard starts. orch addon add dashboard starts a background one
    # at once (before remote on: 127.0.0.1 only, seen on a harness VM); serve then says "already runs" and ends.
    # So apply stops the background one before it starts the service. Not in the service itself: a stop before
    # every start took over 90 s on a busy VM and systemd gave up the start; after a boot nothing else runs one.
    # Restart only on a failure: "already runs" ends with 0, and restarting that every few seconds piles up.
    # --port: its own page on 127.0.0.1 gets the file's port too (next to the private address). Without it every
    # workspace takes the default 8420 and the second one on a server fails: "Port 8420 is taken" (harness VM).
    text = (f"[Unit]\nDescription=orch dashboard of {w['name']} (orch fleet)\n\n[Service]\n"
            f"WorkingDirectory={w['folder']}\n"
            f"ExecStart={me.orch} dashboard serve --port {port}\nRestart=on-failure\nRestartSec=5\n\n"
            "[Install]\nWantedBy=default.target\n")  # fmt: skip
    if me.read(unit_path) != text:
        me.run(["mkdir", "-p", f"/home/{w['user']}/.config/systemd/user"])
        me.run(["tee", f"/home/{w['user']}/.config/systemd/user/{DASH_UNIT}"], stdin=text)
        me.run(["systemctl", "--user", "daemon-reload"])
        me.run(["systemctl", "--user", "enable", DASH_UNIT])
        did.append("service set up")
    active = me.run(["systemctl", "--user", "is-active", DASH_UNIT], check=False).stdout.strip() == "active"
    if did or not active:
        me.orch_cmd(w["folder"], "dashboard", "stop", check=False)  # the background one addon add started
        me.run(["systemctl", "--user", "restart", DASH_UNIT])
        if not did:
            did.append("service started")
    return steps(step, "changed" if did else "ok", ", ".join(did) or f"{private_ip}:{port}")
