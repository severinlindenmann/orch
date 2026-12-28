"""Protections that stand on their own: a kernel rule table (nftables) next to ufw, never part of the firewall change
that a timer may put back, and there from early boot on (security review ORCH-4873, fixed in ORCH-4881).

What it holds:
- listening: on the ports of relay, publish, Caddy's admin address and each dashboard only the program's own user (or
  root) can answer. The kernel drops every packet that opens a connection from there for anyone else (the listener's
  first answer, and a connect out of that port to a waiting client), so a workspace user who takes a port while the
  real service is down gets no connection: no request, no token. Works for every way a process can start
  (ssh, cron, user services), unlike systemd's SocketBindDeny, which Debian 12 and Ubuntu 24.04 build without.
- connecting: the admin ports, Caddy's admin address, the cloud metadata address and the apps' own network are for
  root and the services, Kiri's web routers for root alone; workspace users are refused.
- apps never reach the host or anything private; nobody reaches the ports above from the public side.

SSH can never be cut here: packets from the private network, from the server itself and SSH from the public side are
never dropped (test_guard.py), so this table needs no rollback. ufw decides about the rest.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
from pathlib import Path

from .fleetfile import FleetFile, Refused

TABLE = "orch_fleet_guard"
RULES = "/etc/orch-fleet/guard.nft"
LISTING = "/etc/orch-fleet/guard.listing"
UNIT = "orch-fleet-guard.service"
UNIT_TEXT = f"""# orch fleet: port and sign-in protection, before the network and before any user's program
[Unit]
Description=orch fleet: protect the service ports and the metadata address
DefaultDependencies=no
After=local-fs.target systemd-modules-load.service nftables.service
Before=sysinit.target network-pre.target
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f {RULES}

[Install]
WantedBy=sysinit.target
"""
# the system's own nftables service empties every table when it starts, reloads or stops: ours comes back right after
FLUSH_DROPIN = "/etc/systemd/system/nftables.service.d/orch-fleet.conf"
FLUSH_DROPIN_TEXT = f"""# orch fleet: this service empties all tables; the port protection comes back right after
[Service]
ExecStartPost=-/usr/sbin/nft -f {RULES}
ExecReload=-/usr/sbin/nft -f {RULES}
ExecStopPost=-/usr/sbin/nft -f {RULES}
"""
CADDY_ADMIN = (
    2019  # Caddy's admin address on 127.0.0.1 has no sign-in: whoever reaches it owns the web server
)
# Kiri's own web routers (http, https) on loopback (serversetup.kiri_routers puts them here). They have no sign-in and
# pass a request on to any running app by its Host name, as root, so past the rule for the apps' network.
KIRI_ROUTER_PORTS = (8490, 8491)
LISTENERS = {  # port -> the user whose program listens there (always covered, also while a role is not installed)
    8103: "orch-relay", 8412: "orch-relay",
    8102: "orch-publish", 8411: "orch-publish", 8410: "orch-publish",
    CADDY_ADMIN: "caddy",
}  # fmt: skip
ADMIN = (8412, 8411, 8410)
SERVICES = ("orch-relay", "orch-publish")
APP_NET = "10.213.0.0/16"
APP_PORTS = "9100-9199"  # publish/src/config.rs: an app's port on 127.0.0.1
# where cloud providers answer with a server's own data, first the common address, then the others (#5887)
METADATA = {
    "ip": ("169.254.169.254", "100.100.100.200", "169.254.42.42"),  # most; Alibaba; Scaleway
    # Amazon; Google; Oracle; Scaleway; OpenStack
    "ip6": ("fd00:ec2::254", "fd20:ce::254", "fd00:c1::a9fe:a9fe", "fd00:42::42", "fe80::a9fe:a9fe"),
}
PRIVATE = "10.0.0.0/8, 100.64.0.0/10, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16"
MARK = "0x0f1ee7"  # on root's and publish's own connections to app ports


def _uid(sysm, user: str) -> int | None:
    return sysm.uid_of(user) if sysm.user_exists(user) else None


def _set(uids) -> str:
    return "{ " + ", ".join(str(u) for u in sorted({0, *(u for u in uids if u is not None)})) + " }"


def table(
    private_if: str, public_if: str | None, uids: dict[str, int | None], dashboards: dict[int, int | None]
) -> str:
    """The whole table as nft reads it. A user that does not exist yet leaves its ports to root alone."""
    ports = ", ".join(map(str, sorted({*LISTENERS, *dashboards})))
    listen = "\n".join(
        f"    tcp sport {p} meta skuid {_set([uid])} accept"
        for p, uid in sorted({**{p: uids[u] for p, u in LISTENERS.items()}, **dashboards}.items())
    )
    services, caddy, publish = (
        _set(uids[u] for u in SERVICES),
        _set([uids["caddy"]]),
        _set([uids["orch-publish"]]),
    )
    public = f'    iifname "{public_if}" accept\n' if public_if else ""
    return f"""# written by orch fleet; change the fleet file, not this file
table inet {TABLE}
delete table inet {TABLE}
table inet {TABLE} {{
  chain output {{
    type filter hook output priority -10; policy accept;
    tcp flags & syn == syn jump listen
    ip daddr {{ {", ".join(METADATA["ip"])} }} jump metadata
    ip6 daddr {{ {", ".join(METADATA["ip6"])} }} jump metadata
    tcp dport {{ {", ".join(map(str, sorted(ADMIN)))} }} meta skuid != {services} reject with tcp reset
    oifname "lo" tcp dport {CADDY_ADMIN} meta skuid != {caddy} reject with tcp reset
    oifname "lo" tcp dport {{ {", ".join(map(str, KIRI_ROUTER_PORTS))} }} meta skuid != 0 reject with tcp reset
    ip daddr {APP_NET} ct state new meta skuid != {publish} reject
    oifname "lo" tcp dport {APP_PORTS} meta skuid {publish} ct mark set {MARK}
  }}
  chain listen {{
{listen}
    tcp sport {{ {ports} }} drop
    oifname "lo" tcp sport {APP_PORTS} ct mark {MARK} meta skuid != 0 drop
    oifname "lo" tcp sport {APP_PORTS} ct mark != {MARK} meta skuid 0 drop
  }}
  chain metadata {{
    meta skuid 0 accept
    udp dport 53 accept
    tcp dport 53 accept
    reject
  }}
  chain input {{
    type filter hook input priority -10; policy accept;
    iifname {{ "lo", "{private_if}" }} accept
    tcp dport {{ {ports} }} drop
{public}    ct state established,related accept
    iifname "kiri0" tcp dport 22 drop
    iifname "kiri0" tcp dport != {{ 80, 443 }} fib daddr . iif type != local drop
    iifname "kiri0" accept
    ip saddr {APP_NET} udp dport 53 accept
    ip saddr {APP_NET} tcp dport {{ 53, 80, 443 }} accept
    ip saddr {APP_NET} meta l4proto {{ tcp, udp }} drop
  }}
  chain forward {{
    type filter hook forward priority -10; policy accept;
    ct state established,related accept
    iifname "kiri0" ip daddr {{ {PRIVATE} }} drop
    ip saddr {APP_NET} ip daddr {{ {PRIVATE} }} drop
  }}
}}
"""


def _listing(sysm) -> str | None:
    r = sysm.run(["nft", "-nn", "list", "table", "inet", TABLE], check=False)
    return r.stdout if r.returncode == 0 and r.stdout.strip() else None


def standing(sysm, paths) -> bool:
    """The kernel holds exactly the table that fleet loaded."""
    now = _listing(sysm)
    return now is not None and now == sysm.read(paths(LISTING))


def ensure(ff: FleetFile, sysm, paths) -> str:
    """The table for this file and the users there are now, in the kernel and at every boot. Called again when a
    service or workspace user was just made. nft takes a file as a whole or not at all, and a refusal stops the run:
    no workspace user is made and no token is sent without it."""
    from .firewall import public_if

    did = "ok"
    if not sysm.which("nft"):
        sysm.run(["apt-get", "update", "-q"])
        sysm.run(["apt-get", "install", "-y", "--no-install-recommends", "nftables"])
        did = "changed"
    uids = {u: _uid(sysm, u) for u in {*LISTENERS.values()}}
    dashboards = {w["dashboard"]["port"]: _uid(sysm, w["user"]) for w in ff.data.get("workspaces", [])
                  if (w.get("dashboard") or {}).get("port")}  # fmt: skip
    text = table(ff.server["private_if"], public_if(sysm), uids, dashboards)
    rules = paths(RULES)
    if sysm.read(rules) != text or not standing(sysm, paths):
        rules.parent.mkdir(parents=True, exist_ok=True)
        new = rules.with_name(rules.name + ".new")
        new.write_text(text, encoding="utf-8")
        sysm.run(["nft", "-f", str(new)])
        new.replace(rules)
        now = _listing(sysm)
        if now is None:
            raise Refused(
                "The port protection did not load (nft list shows no table). Nothing else was changed."
            )
        paths(LISTING).write_text(now, encoding="utf-8")
        did = "changed"
    units = {paths(f"/etc/systemd/system/{UNIT}"): UNIT_TEXT, paths(FLUSH_DROPIN): FLUSH_DROPIN_TEXT}
    if any(sysm.read(p) != text for p, text in units.items()):
        for p, text in units.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        sysm.run(["systemctl", "daemon-reload"])
        sysm.run(["systemctl", "enable", UNIT])
        did = "changed"
    return did


# --- a port someone else holds ----------------------------------------------------------------------------------------


def _listeners(proc: Path, ports: list[int]) -> dict[str, tuple[int, int]]:
    """Socket inode -> (port, user id) of every listener on these ports, from the kernel's own tables (never from a
    program's name, which its user chooses)."""
    out = {}
    for name in ("tcp", "tcp6"):
        try:
            rows = (proc / "net" / name).read_text().splitlines()[1:]
        except OSError:
            continue
        for c in (ln.split() for ln in rows):
            port = int(c[1].rsplit(":", 1)[1], 16)
            if c[3] == "0A" and port in ports:
                out[c[9]] = (port, int(c[7]))
    return out


def free(sysm, ports: list[int], proc: Path = Path("/proc"), kill=os.kill) -> list[int]:
    """Ends every program that listens on one of these ports as another user than its owner (or root), so a service
    that comes back gets its port. Runs before relay, publish and Caddy start; returns the ports it freed."""
    owners = {p: _uid(sysm, LISTENERS[p]) for p in ports if p in LISTENERS}
    foreign = {f"socket:[{ino}]": (port, uid) for ino, (port, uid) in _listeners(proc, ports).items()
               if uid not in (0, owners.get(port))}  # fmt: skip
    freed = set()
    for d in proc.glob("[0-9]*") if foreign else ():
        with contextlib.suppress(OSError):  # a program that ended meanwhile
            held = {os.readlink(fd) for fd in (d / "fd").iterdir()} & foreign.keys()
            # only the socket owner's own programs: a socket can be handed to someone else's, to have root end that
            uid = int((d / "status").read_text().split("\nUid:")[1].split()[0])
            if uid in {foreign[s][1] for s in held}:
                kill(int(d.name), signal.SIGKILL)
                freed |= {foreign[s][0] for s in held}
    if freed:
        sysm.sleep(1)
    return sorted(freed)


def free_line(user: str) -> str:
    """The systemd line for a service: `+` as root, `-` so that it can never keep the service from starting."""
    ports = " ".join(str(p) for p, u in sorted(LISTENERS.items()) if u == user)
    return f"ExecStartPre=-+/opt/orch/fleet/current/venv/bin/python -P -m orch_fleet.guard {ports}\n"


def service_dropin(sysm, paths, role: str) -> str:
    p = paths(f"/etc/systemd/system/orch-{role}.service.d/orch-fleet-ports.conf")
    text = f"# orch fleet: the service gets its ports back from any other user\n[Service]\n{free_line(f'orch-{role}')}"
    if sysm.read(p) == text:
        return "ok"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    sysm.run(["systemctl", "daemon-reload"])
    return "changed"


if __name__ == "__main__":  # python -m orch_fleet.guard <port> ... (free_line)
    from .serversetup import RealSystem

    with contextlib.suppress(Refused):
        for port in free(RealSystem(), [int(a) for a in sys.argv[1:]]):
            print(f"port {port}: a program of another user listened there and was ended")
