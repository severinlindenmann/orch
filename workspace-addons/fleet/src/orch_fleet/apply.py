"""orch fleet apply, part 1: per workspace the Linux user, its folder, orch init, add-ons, the model key and budget.

Every step checks first and acts only on a difference, so a second run with the same file changes nothing. Steps
that touch a workspace run as its user (runuser, a bare environment, the shared orch of this server); the model key
comes from the store and goes to orch on stdin, never on a command line. A failing workspace does not stop the
others: the run goes on, ends with exit 1 and lists what failed. Relay, publish and dashboards are part 2.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import guard, pinned, runstate
from .fleetfile import FleetFile, Refused, workspace_addons

ORCH = pinned.TOOL_BASE / "current" / "venv" / "bin" / "orch"


def account_label(ff: FleetFile) -> str:
    return f"fleet:{ff.install}"


class AsUser:
    """orch and small commands as one workspace user, never with root's environment."""

    def __init__(self, sysm, user: str, home: str, orch: Path = ORCH):
        self.sysm, self.user, self.home, self.orch = sysm, user, home, orch

    def env(self) -> dict:
        return {"HOME": self.home, "USER": self.user, "LOGNAME": self.user, "LANG": "C.UTF-8",
                "PATH": f"{self.orch.parent}:/usr/local/bin:/usr/bin:/bin",
                "XDG_RUNTIME_DIR": f"/run/user/{self.sysm.uid_of(self.user)}"}  # fmt: skip

    def run(self, argv: list[str], cwd: str | None = None, stdin: str | None = None, check: bool = True):
        # root stays in "/": the user's side changes into the folder (pinned.USER_CD, ORCH-5003)
        folder = str(cwd or self.home)
        r = self.sysm.run(pinned.as_user(self.user, folder, argv), cwd=Path("/"), env=self.env(), stdin=stdin,
                          check=False)  # fmt: skip
        if r.returncode == pinned.NO_FOLDER:
            raise Refused(
                f"{self.user} cannot open the folder {folder}: it is missing, closed to that user or a link to "
                "somewhere else. Make it a plain folder of that user, then run again."
            )
        if check and r.returncode != 0:
            last = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
            shown = " ".join(a for a in argv[:4] if not a.startswith("-"))[:120]
            raise Refused(f"{shown} failed for {self.user} (exit {r.returncode}): {last[0][:300]}")
        return r

    def read(self, path: str) -> str | None:
        """A file of the user's, read as the user (root never opens it: no link, pipe or huge file can steer or
        stall root). None when it is missing; Refused when it cannot be read."""
        r = self.run(["sh", "-c", 'test -e "$1" || exit 3; exec timeout 10 head -c 262144 -- "$1"', "sh", path],
                     check=False)  # fmt: skip
        if r.returncode == 3:
            return None
        if r.returncode != 0:
            raise Refused(f"{path} cannot be read; fix or remove it, then run again.")
        return r.stdout

    def orch_cmd(self, folder: str, *args: str, stdin: str | None = None, check: bool = True):
        return self.run([str(self.orch), *args], cwd=folder, stdin=stdin, check=check)

    def orch_json(self, folder: str, *args: str):
        r = self.orch_cmd(folder, *args, "--json", check=False)
        try:
            out = json.loads(r.stdout)
        except ValueError:
            raise Refused(f"orch {' '.join(args)} gave no readable answer for {self.user}.") from None
        if r.returncode != 0 or (isinstance(out, dict) and out.get("error")):
            # a failed list must never read as an empty one (apply would add a second account)
            why = out.get("error") if isinstance(out, dict) else ""
            raise Refused(
                f"orch {' '.join(args[:2])} failed for {self.user}: {str(why or r.returncode)[:200]}"
            )
        return out


def shared_orch(ff: FleetFile, sysm, steps, tool_base: Path = pinned.TOOL_BASE) -> str:
    """The server's one orch with every add-on the file's workspaces list, before any workspace step: a
    workspace user can only turn on an add-on that is already in it (found on a Debian 13 harness VM, ORCH-4482:
    a file with a new add-on, run with apply alone). Unchanged commit and add-ons: nothing is done."""
    from .serversetup import tool_addons

    commit = ff.data["releases"]["orch"]["commit"]
    return steps("orch", pinned.orch_tool(commit, tool_addons(ff), sysm, tool_base), commit[:12])


def _home(user: str) -> str:
    return f"/home/{user}"


ADMIN_GROUPS = {"sudo", "adm", "wheel", "admin", "root", "kiri", "docker", "lxd", "incus-admin", "incus", "libvirt",
                "disk", "shadow", "staff", "ssl-cert", "kmem", "systemd-journal", "orch-relay", "orch-publish", "caddy"}  # fmt: skip


def linux_user(w: dict, sysm, paths, steps, state: dict) -> str:
    u = w["user"]
    changed = []
    made = state.setdefault("objects", {}).setdefault(f"user:{u}", {})
    if not sysm.user_exists(u):
        sysm.run(["useradd", "--create-home", "--user-group", "--shell", "/bin/bash", u])
        made["made_by_fleet"] = True
        changed.append("made")
    elif not made.get("made_by_fleet"):
        # a user fleet did not make: only a plain one (it gets a workspace and its model key)
        uid, home, groups = sysm.user_info(u)
        bad = sorted(set(groups) & ADMIN_GROUPS)
        if uid < 1000 or home != _home(u) or bad:
            why = (
                f"in group {', '.join(bad)}" if bad else (f"user id {uid}" if uid < 1000 else f"home {home}")
            )
            raise Refused(f"The user {u} exists already and is not a plain user ({why}). Fleet gives each "
                          "workspace its own plain user: pick another name.")  # fmt: skip
    home = paths(_home(u))
    if home.exists() and home.stat().st_mode & 0o077:
        home.chmod(0o700)
        changed.append("home closed to others")
    unit = f"user@{sysm.uid_of(u)}.service"
    if not paths(f"/var/lib/systemd/linger/{u}").exists():
        sysm.run(["loginctl", "enable-linger", u])
        sysm.run(["systemctl", "start", unit])  # its user services can start now
        changed.append("services keep running after logout")
    elif sysm.run(["systemctl", "is-active", unit], check=False).stdout.strip() in ("failed", "inactive"):
        # its service manager failed to start (seen on a busy harness VM: a timeout), and every user service
        # (the dashboard) fails until it runs: start it again
        sysm.run(["systemctl", "start", unit])
        changed.append("its service manager started again")
    return steps(f"{w['name']}: user {u}", "changed" if changed else "ok", ", ".join(changed))


def workspace(w: dict, me: AsUser, paths, steps) -> str:
    folder = w["folder"]
    if paths(f"{folder}/.orch/config.toml").is_file():  # init writes it last: a half-done init is run again
        return steps(f"{w['name']}: workspace", "ok", folder)
    me.run(["mkdir", "-p", folder])
    me.orch_cmd(folder, "init", "--yes", "--code", w["code"], "--no-starter")
    return steps(f"{w['name']}: workspace", "changed", f"{folder} made with code {w['code']}")


def addons(w: dict, me: AsUser, paths, steps) -> str:
    """Adds the missing add-ons; never takes one away (that is for a later --prune)."""
    rel = f"{w['folder']}/.orch/addons.json"
    unreadable = Refused(f"{rel} cannot be read; fix or remove it, then run again.")
    text = me.read(rel)
    try:
        data = json.loads(text) if text is not None else {}
    except ValueError:
        raise unreadable from None
    listed = data.get("active", {}) if isinstance(data, dict) else None
    if not isinstance(listed, dict):  # a broken file stops only this workspace
        raise unreadable
    want = workspace_addons(w)
    missing = [a for a in want if a not in listed]
    for a in missing:
        me.orch_cmd(w["folder"], "addon", "add", a, "--yes")
    if not missing:
        return steps(f"{w['name']}: add-ons", "ok", ", ".join(want) or "none")
    return steps(f"{w['name']}: add-ons", "changed", "turned on: " + ", ".join(missing))


def model(ff: FleetFile, w: dict, me: AsUser, store, state: dict, steps, d: Path | None) -> str:
    """The workspace's own API key with its budget; helpers never fall back to a subscription."""
    m = w.get("model")
    if not m:
        return steps(f"{w['name']}: model", "skipped", "no model in the file")
    if m.get("source") != "api":
        return steps(f"{w['name']}: model", "skipped", f"source {m.get('source')} comes in a later version")
    if "usage" not in w.get("addons", []):
        raise Refused(f"{w['name']}: a model with a budget needs the usage add-on in its addons list.")
    key = store.get(m["item"])
    if not key:
        raise Refused(f"{w['name']}: the store has no {m['item']}. Put the API key there, then run again.")
    budget = m.get("budget") or {}
    usd, period = budget.get("usd"), budget.get("period", "month")
    label = account_label(ff)
    fp = runstate.fingerprint(key, d)
    seen = state.setdefault("objects", {}).setdefault(f"workspace:{w['name']}", {})
    accounts = me.orch_json(w["folder"], "usage", "list").get("accounts", [])
    acc = next((a for a in accounts if a.get("label") == label and not a.get("removed")), None)
    did = []
    if acc is None:
        args = ["usage", "add", label, "--provider", "anthropic", "--key", "-", "--first"]
        if usd is not None:
            args += ["--limit", f"${usd}", "--period", period]
        me.orch_cmd(w["folder"], *args, stdin=key + "\n")
        did.append("API key added" + (f" with ${usd} a {period}" if usd is not None else ""))
    else:
        if seen.get("key_fp") != fp:
            me.orch_cmd(w["folder"], "usage", "key", acc["id"], "--key", "-", stdin=key + "\n")
            did.append("new API key")
        lims = [x for x in acc.get("rule", {}).get("limits", []) if x.get("unit") == "$"]
        have = (lims[0].get("value"), lims[0].get("period")) if lims else (None, None)
        if usd is not None and have != (usd, period):
            if have[1] not in (None, period):
                me.orch_cmd(w["folder"], "usage", "period", acc["id"], period)
            me.orch_cmd(w["folder"], "usage", "limit", acc["id"], f"${usd}")
            did.append(f"budget ${usd} a {period}")
    if not me.orch_json(w["folder"], "usage", "only-keys").get("only_keys"):
        me.orch_cmd(w["folder"], "usage", "only-keys", "on")
        did.append("helpers start only on this key")
    seen["key_fp"] = fp
    return steps(f"{w['name']}: model", "changed" if did else "ok", "; ".join(did))


def workspaces(ff: FleetFile, sysm, store, paths, steps, d: Path | None = None, orch: Path = ORCH,
               private_ip: str | None = None) -> list[str]:  # fmt: skip
    """Every workspace of the file; returns the names that failed (the run goes on past them). With the private
    address, also relay, publish and the dashboards (part 2) for the roles this server has."""
    from . import register

    failed = []
    roles = ff.server["roles"]
    state = runstate.read_state(d)  # first: a server of another install gets no admin writes at all
    if state.get("install") not in (None, ff.install):
        raise Refused(f"This server belongs to install '{state['install']}'; the file says '{ff.install}'.")
    if private_ip is None and ({"relay", "publish"} & set(roles) or any(w.get("dashboard") for w in
                                                                         ff.data.get("workspaces", []))):  # fmt: skip
        raise Refused("The private network address is not there yet: relay, publish and the dashboards need it. "
                      "Join the private network, then run again.")  # fmt: skip
    # before any user is made and before an admin token is sent: also when the firewall is off, waits for its confirm
    # or was put back
    guarded = guard.ensure(ff, sysm, paths)
    relay = register.Admin(sysm, paths, "relay", private_ip) if private_ip and "relay" in roles else None
    pub = register.Admin(sysm, paths, "publish", private_ip) if private_ip and "publish" in roles else None
    gids = register.groups(ff, relay, steps) if relay else {}
    state["install"] = ff.install
    relay_done = []
    for w in ff.data.get("workspaces", []):
        try:
            linux_user(w, sysm, paths, steps, state)
            if guard.ensure(ff, sysm, paths) == "changed":  # a new user: its dashboard port is its own
                guarded = "changed"
            me = AsUser(sysm, w["user"], _home(w["user"]), orch)
            workspace(w, me, paths, steps)
            addons(w, me, paths, steps)
            model(ff, w, me, store, state, steps, d)
            if relay and w.get("relay"):
                if register.relay_workspace(ff, w, relay, gids, me, paths, steps) == "changed":
                    state["relay_refresh_due"] = (
                        True  # saved now (finally): a run that dies later still refreshes
                    )
                relay_done.append((w, me))
            if pub and w.get("publish"):
                register.publish_workspace(ff, w, pub, me, paths, steps)
            if private_ip:
                register.dashboard(ff, w, me, sysm, paths, steps, private_ip)
        except Refused as e:
            steps(f"{w['name']}", "failed", str(e))
            failed.append(w["name"])
        finally:
            runstate.write_state(state, d)
    if relay_done and state.get("relay_refresh_due"):  # cleared only by a refresh that worked for all of them
        state["relay_refresh_due"] = register.refresh_lists(relay_done, steps) == "failed"
        runstate.write_state(state, d)
    steps("port protection", guarded, "each dashboard port answers only for its workspace's user")
    writes = sum(a.writes for a in (relay, pub) if a)
    steps("admin writes", "changed" if writes else "ok", f"{writes} on relay and publish")
    return failed
