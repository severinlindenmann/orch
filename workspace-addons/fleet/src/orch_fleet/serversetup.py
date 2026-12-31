"""orch server setup: relay and publish on this server from the server part of a fleet file, or from flags that stand
for one (setupflags.py).

Steps, each check, change, check again, in this order: checks before setup, the pinned orch (its deploy scripts
are used), Kiri (publish never runs without it), relay and publish with the existing install scripts (keys come
back from the store first; new keys go into it), Caddy sites through one import line (checked, put back when
Caddy refuses them), the self-update timers off, the server file, health. A second run with the same file
changes nothing. The firewall step and its SSH safety net are in firewall.py.
"""

from __future__ import annotations

import json
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from . import checks, firewall, guard, pinned, runstate, setupflags
from .fleetfile import FleetFile, Refused, workspace_addons

SUPPORTED = {("ubuntu", "24.04"), ("debian", "12"), ("debian", "13")}
SERVICE_PORT = {"relay": 8103, "publish": 8102}
SECRETS = {  # files install.sh makes; kept in the store so a rebuilt server keeps its keys
    "relay": ("master.key", "admin-token"),
    "publish": ("admin-token", "app-env.key", "app-backup.key"),
}
# Made here, as 32 raw bytes, when neither the server nor the store has them: install.sh keeps a key that is there.
# It comes from the pinned orch and may be newer than the pinned publish, which then cannot read the text form the
# script writes (publish 0.3.2 did not start, seen on the test VMs); every publish release reads the raw form.
RAW_KEYS = {"publish": ("app-env.key", "app-backup.key")}
CADDY_IMPORT = "import /etc/caddy/orch/*.caddy"
# Caddy's own unit gives up after one slow start (90 s, seen after a reboot of a slow VM) and never restarts:
# the public side of relay and publish would stay down until someone came
CADDY_DROPIN = "/etc/systemd/system/caddy.service.d/orch-fleet.conf"
CADDY_DROPIN_TEXT = """# orch fleet: Caddy carries relay and publish; a slow or failed start is tried again
[Unit]
StartLimitIntervalSec=0
[Service]
TimeoutStartSec=300
Restart=on-failure
RestartSec=10
""" + guard.free_line("caddy")


@dataclass
class Paths:
    """Where things live; tests give a folder as root."""

    root: Path = Path("/")

    def __call__(self, p: str) -> Path:
        return self.root / p.lstrip("/")


class Steps:
    """Collects one line per step and writes it to the journal."""

    def __init__(self, journal: runstate.Journal | None, out=print):
        self.journal = journal
        self.lines: list[dict] = []
        self.out = out

    def __call__(self, step: str, outcome: str, line: str = "") -> str:
        if self.journal is not None:
            self.journal.step(step, outcome, line)
        self.lines.append({"step": step, "outcome": outcome, "line": line})
        if self.out:
            self.out(f"{step}: {outcome}{' - ' + line if line else ''}")
        return outcome


# --- checks before setup -----------------------------------------------------------------------------------------


def os_release(text: str | None) -> tuple[str, str]:
    vals = {}
    for line in (text or "").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            vals[k.strip()] = v.strip().strip('"')
    return vals.get("ID", ""), vals.get("VERSION_ID", "")


def preflight(ff: FleetFile, sysm, paths: Paths, steps: Steps) -> str:
    """The system, root, systemd and the private network address (waited for); returns that address."""
    ident = os_release(sysm.read(paths("/etc/os-release")))
    if ident not in SUPPORTED:
        raise Refused(f"This server runs {' '.join(ident).strip() or 'an unknown system'}. Fleet sets up "
                      "Ubuntu 24.04, Debian 12 or Debian 13.")  # fmt: skip
    if sysm.euid() != 0:
        raise Refused("orch server setup changes the whole server: run it as root (sudo).")
    if not paths("/run/systemd/system").is_dir():
        raise Refused("This server does not run systemd, which relay and publish need.")
    iface = ff.server["private_if"]
    wait = ff.server.get("private_wait", 120)
    deadline = sysm.now() + wait
    while True:
        out = sysm.run(["ip", "-4", "-o", "addr", "show", "dev", iface], check=False).stdout
        addr = next((w.split("/")[0] for w in out.split() if "/" in w and w[0].isdigit()), None)
        if addr:
            steps("private network", "ok", f"{iface} has {addr}")
            return addr
        if sysm.now() >= deadline:
            raise Refused(f"The private network interface {iface} has no address after {wait} s. Join the "
                          "private network first, then run again.")  # fmt: skip
        sysm.sleep(3)


# --- keys: back from the store before install, into it after ---------------------------------------------------


def _item(ff: FleetFile, role: str, name: str) -> str:
    return f"{ff.install}/{role}/{name}"


MAX_KEY = 64 * 1024


def _read_key(f: Path) -> str | None:
    """A key file of the service folder (owned by the service user): never through a link, a plain file only."""
    try:
        fd = os.open(f, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    except OSError:
        raise Refused(f"{f} is a link or cannot be opened. Nothing was read: check the file.") from None
    with os.fdopen(fd, "rb") as h:
        st = os.fstat(h.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_KEY:
            raise Refused(f"{f} is not a plain key file. Nothing was read: check the file.")
        return key_text(h.read(MAX_KEY))


# a key file that is not text (publish's app-env.key: 32 raw bytes) is kept in the store as hex
BINARY = "hex:"


def key_text(raw: bytes) -> str:
    """The store value of a key file: its text, or hex:<bytes> when it is not text (found on a Debian 13 VM)."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return BINARY + raw.hex()
    return BINARY + raw.hex() if text.startswith(BINARY) else text


def key_bytes(value: str) -> bytes:
    """The key file's bytes back from its store value."""
    if value.startswith(BINARY):
        try:
            return bytes.fromhex(value[len(BINARY) :])
        except ValueError:
            raise Refused("A key in the store starts with hex: but is not hex. Nothing was written.") from None  # fmt: skip
    return value.encode("utf-8")


def restore_keys(ff: FleetFile, role: str, store, paths: Paths) -> int:
    """Keys the store has and the server lacks are written before install.sh runs, so it keeps them."""
    etc = paths(f"/etc/orch-{role}")
    n = 0
    for name in SECRETS[role]:
        f = etc / name
        if os.path.lexists(f):
            continue
        value = store.get(_item(ff, role, name))
        if value is None:
            continue
        etc.mkdir(mode=0o750, parents=True, exist_ok=True)
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as h:
            h.write(key_bytes(value))
        n += 1
    return n


def make_keys(role: str, paths: Paths) -> None:
    """The role's RAW_KEYS the server lacks (after restore_keys); install.sh sets owner and mode."""
    etc = paths(f"/etc/orch-{role}")
    for name in RAW_KEYS.get(role, ()):
        f = etc / name
        if os.path.lexists(f):
            continue
        etc.mkdir(mode=0o750, parents=True, exist_ok=True)
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as h:
            h.write(os.urandom(32))


def save_keys(ff: FleetFile, role: str, store, paths: Paths) -> int:
    """The server's keys into the store (same value: nothing written; another value: refused, never replaced)."""
    n = 0
    for name in SECRETS[role]:
        value = _read_key(paths(f"/etc/orch-{role}") / name)
        if value is None:
            continue
        try:
            if store.put(_item(ff, role, name), value) == "changed":
                n += 1
        except Refused:
            raise Refused(f"The store holds another {role} {name} than this server. Nothing was replaced: "
                          "decide which one is right, remove the other, then run again.") from None  # fmt: skip
    return n


# --- Kiri, relay, publish ---------------------------------------------------------------------------------------


KIRI_SOCKET = "/run/kiri/docker.sock"
APPARMOR_ON = "/sys/module/apparmor/parameters/enabled"
KIRI_ROUTER_PORTS = guard.KIRI_ROUTER_PORTS  # 80 and 443 are Caddy's; the port protection covers these two


def kiri(ff: FleetFile, sysm, steps: Steps, cache: Path, paths: Paths | None = None) -> str:
    paths = paths or Paths()
    rel = ff.data["releases"]["kiri"]
    have = sysm.run(["dpkg-query", "-W", "-f=${Version}", "kiri"], check=False).stdout.strip()
    armor = apparmor(sysm, paths)
    if have != rel["version"]:
        deb, _ = pinned.kiri_package(rel, sysm, cache)
        sysm.run(["apt-get", "install", "-y", "--no-install-recommends", str(deb)])
    # The package leaves its engine off until Kiri is set up (seen on Debian 13, Kiri 0.3.3): turn it on
    started = kiri_engine(sysm, paths)
    moved = kiri_routers(sysm)
    extra = "; its web routers moved off ports 80 and 443 (Caddy's)" if moved else ""
    extra += "; AppArmor's tools installed" if armor else ""
    if have == rel["version"]:
        return steps("kiri", "changed" if started or moved or armor else "ok",
                     f"Kiri {have}" + ("; engine turned on" if started else "") + extra)  # fmt: skip
    return steps("kiri", "changed", f"Kiri {have or 'none'} -> {rel['version']}, engine on" + extra)


def apparmor(sysm, paths: Paths) -> bool:
    """AppArmor's tools where the kernel has it on: without apparmor_parser Kiri starts no container that needs its
    default profile (found on a small Ubuntu 24.04 image: the isolation check's app did not start). True when they
    were installed now; a Kiri that already runs starts again to load its profile."""
    if (sysm.read(paths(APPARMOR_ON)) or "").strip() != "Y" or sysm.which("apparmor_parser"):
        return False
    sysm.run(["apt-get", "update", "-q"])
    sysm.run(["apt-get", "install", "-y", "--no-install-recommends", "apparmor"])
    sysm.run(["systemctl", "try-restart", "kiri.service"], check=False)
    return True


def kiri_routers(sysm) -> bool:
    """Kiri's engine starts web routers for container names on 127.0.0.1:80 and :443 (Kiri 0.3.3); there they
    keep Caddy off its ports (found on a Debian 13 VM: Caddy did not start). They have no off switch, so they
    move to loopback ports of their own. True when they had to move."""
    r = sysm.run(["kiri", "domains", "--json"], check=False)
    try:
        now = json.loads(r.stdout or "")
        ports = (int(now["http"]["port"]), int(now["https"]["port"]))
    except (ValueError, KeyError, TypeError):
        raise Refused("Could not read which ports Kiri's web routers use (kiri domains). See: journalctl -u kiri") from None  # fmt: skip
    if ports == KIRI_ROUTER_PORTS:
        return False
    http, https = KIRI_ROUTER_PORTS
    sysm.run(["kiri", "domains", "set", "--http", str(http), "--https", str(https)])
    return True


def kiri_engine(sysm, paths: Paths, wait: int = 60) -> bool:
    """kiri.service on (also after a reboot) and its socket there; True when it had to be turned on."""
    on = sysm.run(["systemctl", "is-enabled", "kiri.service"], check=False).stdout.strip() == "enabled"
    up = sysm.run(["systemctl", "is-active", "kiri.service"], check=False).stdout.strip() == "active"
    if on and up and paths(KIRI_SOCKET).exists():
        return False
    sysm.run(["systemctl", "enable", "--now", "kiri.service"])
    deadline = sysm.now() + wait
    while not paths(KIRI_SOCKET).exists():
        if sysm.now() >= deadline:
            raise Refused(f"Kiri's engine did not start within {wait} s. See: journalctl -u kiri")
        sysm.sleep(1)
    return True


def _root_owned(role: str, sysm, paths: Paths) -> None:
    """The settings folder is root's (install.sh gives it to the service user): its env file sets the environment of
    the root steps before the service starts. The service only reads there (ProtectSystem=strict in its unit)."""
    sysm.run(["chown", f"root:orch-{role}", str(paths(f"/etc/orch-{role}"))])


def install_role(ff: FleetFile, role: str, private_ip: str, source: Path, sysm, store, paths: Paths,
                 steps: Steps, cache: Path) -> str:  # fmt: skip
    rel = ff.data["releases"][role]
    binary, _ = pinned.server_binary(role, rel, sysm, cache)
    installed = paths(f"/opt/orch/bin/orch-{role}")
    env = paths(f"/etc/orch-{role}/env")
    if installed.is_file() and env.is_file() and pinned.sha256_file(installed) == pinned.sha256_file(binary):
        _root_owned(role, sysm, paths)  # a run that stopped after install.sh
        save_keys(ff, role, store, paths)  # a store added later still gets the keys
        return steps(role, "ok", f"{role} {rel['version']}")
    was = pinned.upgrade_needs_backup(role, rel["version"], sysm)
    if was:
        out = pinned.backup(role, was)
        steps(f"{role} backup", "changed", f"keys and data of {role} {was} saved to {out}")
    back = restore_keys(ff, role, store, paths)
    upgrade = installed.is_file()
    script = source / role / "deploy" / "install.sh"
    if not script.is_file():
        raise Refused(f"The pinned orch has no {role} install script ({script}). Check releases.orch.commit.")
    host = ff.server[role]["host"]
    make_keys(role, paths)
    sysm.run(["sh", str(script), str(binary), ff.server["private_if"], f"https://{host}"])
    _root_owned(role, sysm, paths)
    if upgrade:  # install.sh starts a stopped service but leaves a running one on the old program
        sysm.run(["systemctl", "restart", f"orch-{role}"])
    new = save_keys(ff, role, store, paths)
    detail = f"{role} {rel['version']} installed for https://{host}"
    if back:
        detail += f"; {back} key(s) from the store"
    if new:
        detail += f"; {new} new key(s) saved in the store"
    return steps(role, "changed", detail)


# --- Caddy ------------------------------------------------------------------------------------------------------


def _caddy_dropin(sysm, paths: Paths) -> bool:
    """Our systemd drop-in for Caddy (longer start, restart on failure); True when it was written now."""
    p = paths(CADDY_DROPIN)
    if p.is_file() and p.read_text(encoding="utf-8") == CADDY_DROPIN_TEXT:
        return False
    p.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    p.write_text(CADDY_DROPIN_TEXT, encoding="utf-8")
    os.chmod(p, 0o644)
    sysm.run(["systemctl", "daemon-reload"])
    return True


def caddy(ff: FleetFile, roles: list[str], source: Path, sysm, paths: Paths, steps: Steps) -> str:
    """Our sites in /etc/caddy/orch, one import line in the Caddyfile; Caddy checks them first, and when it refuses
    them the earlier files are put back and nothing is reloaded."""
    unit_changed = _caddy_dropin(sysm, paths)  # first: the package starts Caddy at once
    if not sysm.which("caddy"):
        pinned.caddy_source(sysm, paths(str(pinned.CADDY_KEYRING)), paths(str(pinned.CADDY_SOURCES)))
        sysm.run(["apt-get", "update", "-q"])
        sysm.run(["apt-get", "install", "-y", "caddy"])
        guard.ensure(ff, sysm, paths)  # its user is there now: only it may use Caddy's admin address
    caddyfile = paths("/etc/caddy/Caddyfile")
    sites = paths("/etc/caddy/orch")
    want: dict[Path, str] = {}
    for role in roles:
        # from the pinned source, never from the service's own folder (its user could change that file)
        template = source / role / "deploy" / f"{role}.caddy"
        if not template.is_file():
            raise Refused(
                f"The pinned orch has no {role} Caddy block ({template}). Check releases.orch.commit."
            )
        text = template.read_text(encoding="utf-8")
        want[sites / f"{role}.caddy"] = text.replace(
            "__PUBLIC_ORIGIN__", f"https://{ff.server[role]['host']}"
        )
    old_cf = caddyfile.read_text(encoding="utf-8") if caddyfile.exists() else None
    new_cf = old_cf or ""
    if CADDY_IMPORT not in new_cf.splitlines():
        new_cf = new_cf + ("" if not new_cf or new_cf.endswith("\n") else "\n") + CADDY_IMPORT + "\n"
    before = {p: (p.read_text(encoding="utf-8") if p.exists() else None) for p in want}
    if new_cf == old_cf and all(before[p] == t for p, t in want.items()):
        line = "sites " + ", ".join(ff.server[r]["host"] for r in roles)
        if unit_changed:
            return steps("caddy", "changed", line + "; restarts after a failed start")
        return steps("caddy", "ok", line)
    sites.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chmod(sites, 0o755)
    for p, t in want.items():
        p.write_text(t, encoding="utf-8")
        os.chmod(p, 0o644)  # Caddy runs as its own user: under root's umask 077 it could not read a new file
    caddyfile.parent.mkdir(parents=True, exist_ok=True)
    caddyfile.write_text(new_cf, encoding="utf-8")
    if old_cf is None:
        os.chmod(caddyfile, 0o644)
    r = sysm.run(["caddy", "validate", "--config", str(caddyfile), "--adapter", "caddyfile"], check=False)
    if r.returncode != 0:
        for p, t in before.items():
            if t is None:
                p.unlink(missing_ok=True)
            else:
                p.write_text(t, encoding="utf-8")
        if old_cf is None:
            caddyfile.unlink(missing_ok=True)
        else:
            caddyfile.write_text(old_cf, encoding="utf-8")
        why = next((ln.strip() for ln in (r.stderr or r.stdout or "").splitlines() if "rror" in ln), "")
        raise Refused(f"Caddy refused the new sites{': ' + why[:200] if why else ''}. The earlier Caddy files "
                      "are back and Caddy was not reloaded.")  # fmt: skip
    active = sysm.run(["systemctl", "is-active", "caddy"], check=False).stdout.strip() == "active"
    sysm.run(["systemctl", "reload" if active else "restart", "caddy"])
    return steps("caddy", "changed", "sites " + ", ".join(ff.server[r]["host"] for r in roles))


# --- server file, health, status --------------------------------------------------------------------------------


def server_record(ff: FleetFile, private_ip: str) -> dict:
    s = ff.server
    roles = [r for r in s["roles"] if r in ("relay", "publish")]
    return {
        "version": 1,
        "install": ff.install,
        "server": s["name"],
        "roles": roles,
        "private_if": s["private_if"],
        "private_ip": private_ip,
        "hosts": {r: s[r]["host"] for r in roles},
        "versions": {r: ff.data["releases"][r]["version"] for r in roles},
        "kiri": ff.data["releases"].get("kiri", {}).get("version") if "publish" in roles else None,
        "orch": ff.data["releases"]["orch"]["commit"],
        **({"from": "flags"} if ff.flags else {}),
    }


def write_server_file(ff: FleetFile, private_ip: str, steps: Steps, d: Path | None = None) -> str:
    d = runstate.ensure_dir(d)
    p = d / "server.json"
    old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    if old and old.get("install") != ff.install:
        raise Refused(f"This server was set up for install '{old.get('install')}'; the file says '{ff.install}'. "
                      "One server holds one installation.")  # fmt: skip
    new = server_record(ff, private_ip)
    if old == new:
        return steps("server file", "ok")
    runstate._write_private(p, json.dumps(new, indent=1, sort_keys=True) + "\n")
    return steps("server file", "changed", str(p))


def health(ff: FleetFile, roles: list[str], sysm, steps: Steps, tries: int = 20) -> str:
    """Each service answers on its own port, and Caddy answers for its host name (port 80, redirect or page)."""
    bad = []
    for role in roles:
        host = ff.server[role]["host"]
        local = f"http://127.0.0.1:{SERVICE_PORT[role]}/health"
        for _ in range(tries):
            ok_local = sysm.http_status(local) == 200
            via = sysm.http_status("http://127.0.0.1/health", host=host)
            if ok_local and via is not None and 200 <= via < 400:
                break
            sysm.sleep(3)
        else:
            bad.append(role)
    if bad:
        steps("health", "failed", "no answer from " + ", ".join(bad))
        raise Refused(f"{' and '.join(bad)} did not answer after setup. Look at: journalctl -u orch-{bad[0]}")
    return steps("health", "ok", ", ".join(f"{r} answers behind Caddy" for r in roles))


def status(d: Path | None = None) -> dict:
    p = (d or runstate.state_dir()) / "server.json"
    if not p.exists():
        return {"set_up": False}
    return {"set_up": True, **json.loads(p.read_text(encoding="utf-8"))}


# --- the whole setup ----------------------------------------------------------------------------------------------


def tool_addons(ff: FleetFile) -> list[str]:
    """The add-ons of the shared orch: the workspaces' ones (relay and publish too when they connect), and fleet
    itself (its checks run from there)."""
    return sorted({"fleet", *(a for w in ff.data.get("workspaces", []) for a in workspace_addons(w))})


def setup(ff: FleetFile, sysm, store, paths: Paths | None = None, steps: Steps | None = None,
          tool_base: Path = pinned.TOOL_BASE, cache: Path = pinned.DOWNLOADS, state: Path | None = None) -> list[dict]:  # fmt: skip
    # first boot runs under umask 077: service users must still read what is shared
    old_umask = os.umask(0o022)
    try:
        return _setup(ff, sysm, store, paths, steps, tool_base, cache, state)
    finally:
        os.umask(old_umask)


def _setup(ff: FleetFile, sysm, store, paths: Paths | None, steps: Steps | None, tool_base: Path, cache: Path,
           state: Path | None) -> list[dict]:  # fmt: skip
    paths = paths or Paths()
    steps = steps or Steps(runstate.Journal(d=state))
    roles = [r for r in ff.server["roles"] if r in ("relay", "publish")]
    private_ip = preflight(ff, sysm, paths, steps)
    guarded = guard.ensure(ff, sysm, paths)  # before anything listens and before any user is made
    addons = tool_addons(ff)
    commit = ff.data["releases"]["orch"]["commit"]
    steps("orch", pinned.orch_tool(commit, addons, sysm, tool_base), commit[:12])
    source = pinned.tool_dir(commit, addons, tool_base) / "src"
    if "publish" in roles:
        kiri(ff, sysm, steps, cache, paths)
        if ff.server.get("apps") == "kiri":
            steps("app images", checks.prepare(sysm), "for the isolation check and for apps")
    for role in roles:
        guarded = "changed" if guard.service_dropin(sysm, paths, role) == "changed" else guarded
        install_role(ff, role, private_ip, source, sysm, store, paths, steps, cache)
        guarded = "changed" if guard.ensure(ff, sysm, paths) == "changed" else guarded
    steps("port protection", guarded, "only relay, publish and Caddy answer on their ports; it stays when the "
          "old firewall comes back")  # fmt: skip
    if roles:
        caddy(ff, roles, source, sysm, paths, steps)
        steps("self-update", pinned.update_policy(sysm), "only setup with a newer orch upgrades" if ff.flags
              else "only a new version in the fleet file upgrades")  # fmt: skip
    firewall.apply(ff, sysm, paths, steps, private_ip, state)
    if ff.flags:
        steps("saved settings", setupflags.save(ff), str(ff.path))
    write_server_file(ff, private_ip, steps, state)
    if roles:
        health(ff, roles, sysm, steps)
        found = checks.run(ff, sysm, private_ip, ["isolation", "admin", "users"], state)
        bad = [x for x in found if not x["ok"]]
        if bad:
            steps("server checks", "failed", "; ".join(f"{x['check']}: {x['line']}" for x in bad))
            raise Refused("A server check failed: " + bad[0]["check"] + " (" + bad[0]["line"] + "). Fix it, then "
                          "run again; orch fleet server check all shows every check.")  # fmt: skip
        steps("server checks", "ok", f"{len(found)} checks passed")
        tool = pinned.TOOL_BASE / "current" / "venv" / "bin" / "python"
        steps("check schedule", checks.schedule(ff, sysm, paths, str(tool), str(ff.path.resolve())),
              "before publish starts and every day")  # fmt: skip
    return steps.lines


class RealSystem(pinned.System):
    def euid(self) -> int:
        return os.geteuid()

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def http_json(self, method: str, url: str, headers: dict, body: dict | None = None):
        """(status, JSON) of one admin call; redirects are never followed (the admin token stays here)."""
        import urllib.error
        import urllib.request

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None

        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={**headers, "Content-Type": "application/json"})  # fmt: skip
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=30) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"null")
            except ValueError:
                return e.code, None
        except OSError as e:
            raise Refused(f"No answer from {url.split('/admin')[0]}: {e}") from None

    def get(self, url: str, follow: bool = False) -> tuple[int | None, str]:
        """(status, first 4 KB of text) of a GET; (None, reason) when nothing answers. Redirects are not followed,
        or with follow only those to the same scheme and host (a publish app link moves to its own address)."""
        import urllib.error
        import urllib.parse
        import urllib.request

        def _where(u: str) -> tuple[str, str]:
            x = urllib.parse.urlsplit(u)
            return x.scheme, x.netloc

        class _Redirect(urllib.request.HTTPRedirectHandler):
            max_redirections = 5

            def redirect_request(self, req, fp, code, msg, headers, newurl):
                if not follow or _where(newurl) != _where(url):
                    return None
                return super().redirect_request(req, fp, code, msg, headers, newurl)

        try:
            with urllib.request.build_opener(_Redirect).open(url, timeout=15) as r:
                return r.status, r.read(4096).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except OSError as e:
            return None, str(e)

    def get_json(self, url: str, headers: dict) -> tuple[int | None, dict | None]:
        return self.http_json("GET", url, headers)

    def tcp_open(self, host: str, port: int) -> bool:
        import socket

        try:
            with socket.create_connection((host, port), timeout=5):
                return True
        except OSError:
            return False

    def user_info(self, name: str) -> tuple[int, str, list[str]]:
        import grp
        import pwd

        pw = pwd.getpwnam(name)
        groups = [grp.getgrgid(g).gr_name for g in os.getgrouplist(name, pw.pw_gid)]
        return pw.pw_uid, pw.pw_dir, groups

    def uid_of(self, name: str) -> int:
        import pwd

        return pwd.getpwnam(name).pw_uid

    def user_exists(self, name: str) -> bool:
        import pwd

        try:
            pwd.getpwnam(name)
            return True
        except KeyError:
            return False

    def which(self, name: str) -> bool:
        import shutil

        return shutil.which(name) is not None

    def http_status(self, url: str, host: str | None = None) -> int | None:
        import http.client
        import urllib.parse

        u = urllib.parse.urlsplit(url)
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=10)
        try:
            conn.request("GET", u.path or "/", headers={"Host": host} if host else {})
            return conn.getresponse().status
        except OSError:
            return None
        finally:
            conn.close()
