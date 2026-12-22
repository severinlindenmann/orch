"""The server firewall (ufw) with an SSH safety net (plan ORCH-4400 section 5 and V3 point 2).

Order: work out the rules, refuse a set that would cut SSH, save the firewall as it is (never over a save that a
pending rollback still needs), arm a rollback timer that also fires after a reboot, add the rules one by one (stop at
the first failure), then the default policies, then turn ufw on or reload it. It confirms by itself only when a
private-network peer shook hands after the change (its packets passed the new firewall) and sshd still listens on
the private address; otherwise the timer puts the saved firewall back. `orch fleet server confirm` confirms by hand.

Only rules this module added are ever removed (firewall.json in the state folder). The rollback covers only the
firewall step.
"""

from __future__ import annotations

import ipaddress
import json
import pwd
import shlex
import shutil
import time
from pathlib import Path

from . import runstate
from .fleetfile import FleetFile, Refused

COMMENT = "orch-fleet"
ADMIN_PORTS = {"relay": (8412,), "publish": (8411, 8410)}
SERVICE_USERS = {"relay": "orch-relay", "publish": "orch-publish"}
METADATA = {"4": "169.254.169.254", "6": "fd00:ec2::254"}
APP_SUBNETS = "10.213.0.0/16"
PRIVATE_RANGES = ("169.254.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
SAVED = ("/etc/ufw/user.rules", "/etc/ufw/user6.rules", "/etc/ufw/before.rules", "/etc/ufw/before6.rules",
         "/etc/ufw/ufw.conf", "/etc/default/ufw")  # fmt: skip
BEFORE = {"4": "/etc/ufw/before.rules", "6": "/etc/ufw/before6.rules"}
LO_ACCEPT = "-A ufw-before-output -o lo -j ACCEPT"
LO_ACCEPT6 = "-A ufw6-before-output -o lo -j ACCEPT"
UNIT = "orch-fleet-firewall-rollback"
BEGIN = "# orch-fleet begin"
END = "# orch-fleet end"
CHAIN = "orch-fleet-owner"
HANDSHAKE_WAIT = 150  # WireGuard renews a handshake at least every 2 minutes while peers talk


def settings(ff: FleetFile) -> dict:
    fw = ff.server.get("firewall") or {}
    return {"enabled": fw.get("enabled", True), "keep_public_ssh": fw.get("keep_public_ssh", False),
            "private_udp_port": fw.get("private_udp_port"), "rollback_after": fw.get("rollback_after", 600)}  # fmt: skip


def _sh(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)


def _roles(ff: FleetFile) -> list[str]:
    return [r for r in ff.server["roles"] if r in ("relay", "publish")]


def _private_ports(ff: FleetFile) -> list[int]:
    ports = [p for r in _roles(ff) for p in ADMIN_PORTS[r]]
    ports += [
        w["dashboard"]["port"]
        for w in ff.data.get("workspaces", [])
        if (w.get("dashboard") or {}).get("port")
    ]
    return ports


def rules(ff: FleetFile, public_if: str | None, kiri_gw: str | None, udp_port: int) -> list[list[str]]:
    """The ufw rules for this server, in the order they must stand (deny before allow)."""
    priv = ff.server["private_if"]
    out = [["allow", "in", "on", priv, "to", "any", "port", "22", "proto", "tcp"]]
    if settings(ff)["keep_public_ssh"]:
        # on the public interface only: a plain "allow 22/tcp" also lets apps on Kiri's networks reach the host's SSH
        # (found by the isolation check on a harness VM, ORCH-4481)
        out.append(["allow", "in", "on", public_if, "to", "any", "port", "22", "proto", "tcp"] if public_if
                   else ["allow", "22/tcp"])  # fmt: skip
    out.append(["allow", f"{udp_port}/udp"])  # the private network's own port: without it the network drops
    if _roles(ff):
        out += [["allow", "80/tcp"], ["allow", "443/tcp"], ["allow", "443/udp"]]
    out += [
        ["allow", "in", "on", priv, "to", "any", "port", str(p), "proto", "tcp"] for p in _private_ports(ff)
    ]
    if ff.server.get("apps") == "kiri" and "publish" in _roles(ff):
        if not public_if:
            raise Refused("No default route found: the firewall rules for apps need the public interface.")
        if not kiri_gw:
            raise Refused("Kiri's default network has no address yet (kiri0, or kiri network inspect bridge): the "
                          "firewall rules for apps need it. Check that Kiri is installed and running, then run "
                          "again.")  # fmt: skip
        # apps never reach SSH, the admin ports or the dashboards on the host; Kiri's image mirror port changes
        # between runs, so the rest of the gateway address stays open to apps (docs/publish.md)
        out += [["deny", "in", "on", "kiri0", "to", "any", "port", str(p), "proto", "tcp"]
                for p in (22, *_private_ports(ff))]  # fmt: skip
        out.append(["allow", "in", "on", "kiri0", "to", kiri_gw, "proto", "tcp"])
        out += [["route", "deny", "in", "on", "kiri0", "to", net] for net in PRIVATE_RANGES]
        out.append(["route", "allow", "in", "on", "kiri0", "out", "on", public_if, "from", APP_SUBNETS])
        out += [["route", "deny", "from", APP_SUBNETS, "to", net] for net in PRIVATE_RANGES]
        out.append(["route", "allow", "out", "on", public_if, "from", APP_SUBNETS])
        out += [
            ["allow", "from", APP_SUBNETS, "to", APP_SUBNETS, "port", "53", "proto", p]
            for p in ("udp", "tcp")
        ]
    return out


def owner_lines(ff: FleetFile, fam: str, uids: list[int]) -> tuple[str, str]:
    """(chain declaration, rules) for before.rules / before6.rules: programs on this server (workspace users and the
    apps they run) cannot reach the admin ports or the cloud metadata address; root and the service users can. The
    rules stand before ufw's own loopback accept, so traffic to the server's own addresses is checked too."""
    out_chain = "ufw-before-output" if fam == "4" else "ufw6-before-output"
    ports = ",".join(str(p) for r in _roles(ff) for p in ADMIN_PORTS[r])
    decl = f"{BEGIN}\n:{CHAIN} - [0:0]\n{END}\n"
    lines = [BEGIN]
    if ports:
        lines.append(f"-A {out_chain} -p tcp -m multiport --dports {ports} -j {CHAIN}")
    lines.append(f"-A {out_chain} -d {METADATA[fam]} -j {CHAIN}")
    lines += [f"-A {CHAIN} -m owner --uid-owner {u} -j RETURN" for u in uids]
    lines += [f"-A {CHAIN} -j REJECT", END]
    return decl, "\n".join(lines) + "\n"


def strip_blocks(text: str) -> str:
    while BEGIN in text:
        a = text.index(BEGIN)
        b = text.index(END, a) + len(END)
        text = text[:a] + text[b + 1 :]
    return text


def with_owner(before_rules: str, decl: str, block: str) -> str:
    """before.rules with our chain declared after *filter and our rules just before the loopback accept."""
    text = strip_blocks(before_rules)
    f = text.find("*filter\n")
    lo = max(text.find(LO_ACCEPT + "\n"), text.find(LO_ACCEPT6 + "\n"))
    if f < 0 or lo < 0:
        raise Refused("The ufw rules file has no *filter part with its loopback rule. Check the ufw package.")
    text = text[:lo] + block + text[lo:]
    f += len("*filter\n")
    return text[:f] + decl + text[f:]


def service_uids(ff: FleetFile) -> list[int]:
    uids = [0]
    for r in _roles(ff):
        try:
            uids.append(pwd.getpwnam(SERVICE_USERS[r]).pw_uid)
        except KeyError:
            raise Refused(f"The user {SERVICE_USERS[r]} does not exist: the {r} install did not finish. "
                          "Run again.") from None  # fmt: skip
    return uids


# --- facts about the server --------------------------------------------------------------------------------------


def public_if(sysm) -> str | None:
    words = sysm.run(["ip", "route", "show", "default"], check=False).stdout.split()
    return words[words.index("dev") + 1] if "dev" in words else None


def if_addr(sysm, iface: str) -> str | None:
    out = sysm.run(["ip", "-4", "-o", "addr", "show", "dev", iface], check=False).stdout
    return next((w.split("/")[0] for w in out.split() if "/" in w and w[0].isdigit()), None)


def kiri_gateway(sysm) -> str | None:
    """The gateway of Kiri's default network (where its image mirror listens). Kiri 0.3 makes the kiri0 bridge only
    when a first container uses it, so on a fresh server the address comes from Kiri itself (ORCH-4481)."""
    gw = if_addr(sysm, "kiri0")
    if gw:
        return gw
    out = sysm.run(["kiri", "network", "inspect", "-f", "{{(index .IPAM.Config 0).Gateway}}", "bridge"],
                   check=False)  # fmt: skip
    try:
        return str(ipaddress.IPv4Address(out.stdout.strip())) if out.returncode == 0 else None
    except ValueError:
        return None


def udp_port(ff: FleetFile, sysm) -> int:
    if settings(ff)["private_udp_port"]:
        return int(settings(ff)["private_udp_port"])
    iface = ff.server["private_if"]
    out = sysm.run(["wg", "show", iface, "listen-port"], check=False).stdout.strip()
    if not out.isdigit():
        raise Refused(f"Could not read the UDP port of the private network on {iface}. Write it in the file as "
                      "firewall.private_udp_port, then run again.")  # fmt: skip
    return int(out)


def sshd_listens(sysm, private_ip: str) -> bool:
    """sshd takes connections on the private address (all addresses, or that one)."""
    out = sysm.run(["ss", "-H", "-ltn", "sport", "=", ":22"], check=False).stdout
    local = [ln.split()[3] for ln in out.splitlines() if len(ln.split()) >= 4]
    return any(a.rsplit(":", 1)[0] in ("0.0.0.0", "*", "[::]", private_ip) for a in local)


def safe_to_apply(ff: FleetFile, sysm, private_ip: str | None) -> None:
    """Refuse a firewall that would cut SSH: the private address must be up and sshd must answer there, unless the
    file keeps public SSH."""
    if settings(ff)["keep_public_ssh"]:
        return
    iface = ff.server["private_if"]
    if not private_ip:
        raise Refused(f"The firewall would cut SSH: {iface} has no address, and public SSH is not kept. Join the "
                      "private network first (or set firewall.keep_public_ssh: true).")  # fmt: skip
    if not sshd_listens(sysm, private_ip):
        raise Refused(f"The firewall would cut SSH: sshd does not listen on the private address {private_ip}. "
                      "Let sshd listen there (ListenAddress) or keep public SSH, then run again.")  # fmt: skip


def foreign_public_ssh(sysm) -> list[str]:
    """Rules someone else added that keep SSH open to everyone (left alone, but said)."""
    out = sysm.run(["ufw", "show", "added"], check=False).stdout
    return [ln.strip() for ln in out.splitlines() if ln.startswith("ufw ") and COMMENT not in ln
            and " on " not in ln and (" 22" in ln or "OpenSSH" in ln)]  # fmt: skip


# --- save, rollback, confirm -------------------------------------------------------------------------------------


DEFAULTS = "Default: deny (incoming), allow (outgoing), deny (routed)"
# ufw says "disabled (routed)" while the server forwards nothing yet (Kiri turns forwarding on with its first app
# network): no packet is routed at all, as safe as deny (seen from orch-edge on a fresh server, ORCH-4484)
DEFAULTS_NO_FORWARDING = "Default: deny (incoming), allow (outgoing), disabled (routed)"


def defaults_ok(verbose: str, forward_policy: str) -> bool:
    """ufw's own defaults as fleet set them. "disabled (routed)" hides the routed policy, so it counts only with
    DEFAULT_FORWARD_POLICY="DROP" in /etc/default/ufw (else forwarding, once on, would route)."""
    return DEFAULTS in verbose or (DEFAULTS_NO_FORWARDING in verbose and forward_policy.strip() == '"DROP"')


def forward_policy(sysm) -> str:
    out = sysm.run(["grep", "-h", "^DEFAULT_FORWARD_POLICY=", "/etc/default/ufw"], check=False).stdout
    return out.strip().partition("=")[2]


def live_ours(sysm, known: list[list[str]]) -> list[list[str]]:
    """Our rules as ufw has them now, in ufw's order."""
    by_line = {f"ufw {_sh(r)} comment '{COMMENT}'": r for r in known}
    return [by_line[ln.strip()] for ln in sysm.run(["ufw", "show", "added"], check=False).stdout.splitlines()
            if ln.strip() in by_line]  # fmt: skip


def live_matches(sysm, want: list[list[str]]) -> bool:
    """ufw is on with our default policies and our rules stand in the wanted order (a rule removed or moved by hand
    is drift)."""
    verbose = sysm.run(["ufw", "status", "verbose"], check=False).stdout
    if not verbose.startswith("Status: active") or not defaults_ok(verbose, forward_policy(sysm)):
        return False
    return live_ours(sysm, want) == want


def _ufw_active(sysm) -> bool:
    return sysm.run(["ufw", "status"], check=False).stdout.startswith("Status: active")


def save(sysm, paths, d: Path) -> Path:
    keep = runstate.ensure_dir(d) / "firewall-before"
    if keep.exists():
        shutil.rmtree(keep)
    keep.mkdir(mode=0o700)
    absent = []
    for f in SAVED:
        src = paths(f)
        if src.is_file():
            shutil.copy2(src, keep / Path(f).name)
        else:
            absent.append(f)
    (keep / "absent").write_text("".join(a + "\n" for a in absent))
    (keep / "was-active").write_text("yes\n" if _ufw_active(sysm) else "no\n")
    return keep


def rollback_script(keep: Path, d: Path) -> str:
    copies = "\n".join(f'[ -f "$K/{Path(f).name}" ] && cp -p "$K/{Path(f).name}" {f}' for f in SAVED)
    units = " ".join(f"/etc/systemd/system/{UNIT}.{u}" for u in ("timer", "service"))
    return f"""#!/bin/sh
# orch fleet: the last firewall change was not confirmed in time; put the saved firewall back.
set -u
K={shlex.quote(str(keep))}
date -u +%Y-%m-%dT%H:%M:%SZ > {shlex.quote(str(d / "firewall-rolled-back"))}
{copies}
while read -r f; do [ -n "$f" ] && rm -f "$f"; done < "$K/absent"
if [ "$(cat "$K/was-active")" = yes ]; then ufw reload; else ufw --force disable; fi
for t in iptables ip6tables; do $t -F {CHAIN} 2>/dev/null; $t -X {CHAIN} 2>/dev/null; done
systemctl disable --now {UNIT}.timer
rm -f {units}
systemctl daemon-reload
logger -t orch-fleet "firewall rolled back to the saved one (change not confirmed)"
"""


def arm(sysm, paths, keep: Path, d: Path, after: int, clock=time.time) -> str:
    """A timer for a fixed time of day (OnCalendar), and counted from its start (OnActiveSec), whichever is first; at
    the end the saved firewall comes back. The count alone is not enough: every `systemctl daemon-reload` (setup's own,
    a package's) starts it again, so the deadline moved (walk 22 Dec, ORCH-4486). It stays for a boot after the fixed
    time has passed. No OnBootSec: that fires at once on a server up longer than the delay. Checked to be running
    before the firewall is touched."""
    end = time.gmtime(clock() + after)
    script = d / "firewall-rollback.sh"
    script.write_text(rollback_script(keep, d))
    script.chmod(0o700)
    units = paths("/etc/systemd/system")
    units.mkdir(parents=True, exist_ok=True)
    (units / f"{UNIT}.service").write_text(f"""[Unit]
Description=orch fleet: put the firewall back unless its last change was confirmed

[Service]
Type=oneshot
ExecStart=/bin/sh {script}
""")
    (units / f"{UNIT}.timer").write_text(f"""[Unit]
Description=orch fleet: firewall rollback deadline

[Timer]
OnCalendar={time.strftime("%Y-%m-%d %H:%M:%S UTC", end)}
OnActiveSec={after}
AccuracySec=1s

[Install]
WantedBy=timers.target
""")
    (d / "firewall-rolled-back").unlink(missing_ok=True)
    sysm.run(["systemctl", "daemon-reload"])
    sysm.run(["systemctl", "enable", f"{UNIT}.timer"])
    sysm.run(["systemctl", "restart", f"{UNIT}.timer"])  # restart: the count starts again from now
    if sysm.run(["systemctl", "is-active", f"{UNIT}.timer"], check=False).stdout.strip() != "active":
        raise Refused("The firewall safety timer did not start, so the firewall was not touched.")
    return time.strftime("%H:%M UTC", end)


def armed(paths) -> bool:
    return paths(f"/etc/systemd/system/{UNIT}.timer").exists()


def confirm(sysm, paths) -> str:
    """The change stays: the timer and its units go."""
    if not armed(paths):
        return "ok"
    sysm.run(["systemctl", "disable", "--now", f"{UNIT}.timer"], check=False)
    for u in ("timer", "service"):
        paths(f"/etc/systemd/system/{UNIT}.{u}").unlink(missing_ok=True)
    sysm.run(["systemctl", "daemon-reload"])
    return "changed"


def fresh_handshake(ff: FleetFile, sysm, since: float) -> bool:
    """A peer of the private network shook hands after `since`: its packets came in through the new firewall."""
    out = sysm.run(["wg", "show", ff.server["private_if"], "latest-handshakes"], check=False).stdout
    stamps = [int(w) for ln in out.splitlines() for w in ln.split()[1:2] if w.isdigit()]
    return bool(stamps) and max(stamps) > since


# --- the whole step ------------------------------------------------------------------------------------------------


def apply(ff: FleetFile, sysm, paths, steps, private_ip: str | None, d: Path | None = None,
          clock=time.time, uids: list[int] | None = None) -> str:  # fmt: skip
    fw = settings(ff)
    if not fw["enabled"]:
        return steps("firewall", "skipped", "firewall.enabled is false in the file")
    d = runstate.ensure_dir(d)
    if not sysm.which("ufw"):
        sysm.run(["apt-get", "install", "-y", "ufw"])
    kiri_gw = kiri_gateway(sysm) if ff.server.get("apps") == "kiri" and "publish" in _roles(ff) else None
    want = rules(ff, public_if(sysm), kiri_gw, udp_port(ff, sysm))
    safe_to_apply(ff, sysm, private_ip)
    uids = service_uids(ff) if uids is None else uids
    files = {}
    for fam, f in BEFORE.items():
        p = paths(f)
        old = p.read_text() if p.exists() else ""
        files[p] = (old, with_owner(old, *owner_lines(ff, fam, uids)) if old else old)
    defaults = paths("/etc/default/ufw")
    dtext = defaults.read_text() if defaults.exists() else ""
    files[defaults] = (
        dtext,
        "\n".join("IPV6=yes" if ln.startswith("IPV6=") else ln for ln in dtext.split("\n")),
    )
    rec_path = d / "firewall.json"
    had = json.loads(rec_path.read_text()) if rec_path.exists() else {"rules": [], "ours": []}
    ours = had.get("ours", [])
    gone = [r for r in ours if r not in want]
    warn = foreign_public_ssh(sysm) if not fw["keep_public_ssh"] else []
    note = f"; still open to everyone by another rule: {warn[0]}" if warn else ""
    if (had["rules"] == want and not gone and all(o == n for o, n in files.values()) and not armed(paths)
            and live_matches(sysm, want)):  # fmt: skip
        return steps("firewall", "ok", f"{len(want)} rules{note}")
    if armed(paths) and (d / "firewall-before").is_dir():
        keep = (
            d / "firewall-before"
        )  # an earlier change was never confirmed: its save is the one to go back to
    else:
        keep = save(sysm, paths, d)
    at = arm(sysm, paths, keep, d, int(fw["rollback_after"]), clock)
    steps("firewall safety net", "changed", f"the old firewall comes back at {at} unless confirmed")
    # order matters (denies before the gateway allow): keep the rules that already stand in the wanted order from
    # the top (SSH first, so it is never taken away), take the rest of ours away and add them again in order
    live = live_ours(sysm, [*want, *[r for r in ours if r not in want]])
    k = 0
    while k < min(len(live), len(want)) and live[k] == want[k]:
        k += 1
    for r in live[k:]:
        sysm.run(["ufw", "--force", "delete", *r], check=False)
    added = 0
    for n, r in enumerate(want, 1):  # one by one, stop at the first failure (the timer puts it back)
        res = sysm.run(["ufw", *r, "comment", COMMENT], check=False)
        if res.returncode != 0:
            raise Refused(f"Firewall rule {n} of {len(want)} failed: ufw {_sh(r)}. Stopped there; the old "
                          f"firewall comes back at {at}.")  # fmt: skip
        if "Skipping" not in res.stdout:
            added += 1
            if r not in ours:
                ours.append(r)
        runstate._write_private(rec_path, json.dumps({"rules": had["rules"], "ours": ours}, indent=1) + "\n")
    for r in gone:
        if r in live[:k]:  # an old rule of ours inside the kept top part
            sysm.run(["ufw", "--force", "delete", *r], check=False)
        ours.remove(r)
    for p, (old, new) in files.items():
        if new != old:
            tmp = p.with_name(p.name + ".orch-fleet")
            tmp.write_text(new)
            tmp.replace(p)
    sysm.run(["ufw", "default", "deny", "incoming"])  # after the SSH rule stands
    sysm.run(["ufw", "default", "allow", "outgoing"])
    sysm.run(["ufw", "default", "deny", "routed"])
    since = clock()
    if _ufw_active(sysm):
        sysm.run(["ufw", "reload"])
    else:
        sysm.run(["ufw", "--force", "enable"])
    runstate._write_private(rec_path, json.dumps({"rules": want, "ours": ours}, indent=1) + "\n")
    line = f"{added} rule(s) added, {len(gone)} removed, {len(want)} in all{note}"
    stays = bool(private_ip) and sshd_listens(sysm, private_ip) and _wait_handshake(ff, sysm, since, clock)
    if stays:
        confirm(sysm, paths)
    if (
        d / "firewall-rolled-back"
    ).exists():  # rollback_after can be shorter than the wait: the timer was first
        raise Refused("The old firewall came back: no peer of the private network answered before the safety timer "
                      "ended. Check the private network (or raise firewall.rollback_after), then run "
                      "again.")  # fmt: skip
    if stays:
        return steps("firewall", "changed", line + "; the private network still works, so it stays")
    return steps("firewall", "changed", line + f"; not confirmed yet: reconnect over the private network and run "
                 f"orch fleet server confirm before {at}, or the old firewall comes back")  # fmt: skip


def _wait_handshake(ff, sysm, since, clock) -> bool:
    end = clock() + HANDSHAKE_WAIT
    while True:
        if fresh_handshake(ff, sysm, since):
            return True
        if clock() >= end:
            return False
        sysm.sleep(5)
