"""The server firewall (ufw) with an SSH safety net (plan ORCH-4400 section 5 and V3 point 2).

Order: work out the rules, refuse a set that would cut SSH, save the firewall as it is, arm a rollback timer that
also fires after a reboot, add the rules one by one (stop at the first failure), turn ufw on or reload it, then
confirm by itself when the private network still works (a fresh peer handshake and sshd answering on the private
address). Unconfirmed, the timer puts the saved firewall back. `orch fleet server confirm` confirms by hand.

Only rules this module added are ever removed (they are listed in firewall.json in the state folder). The rollback
covers only the firewall step.
"""

from __future__ import annotations

import json
import shlex
import shutil
import socket
import time
from pathlib import Path

from . import runstate
from .fleetfile import FleetFile, Refused

COMMENT = "orch-fleet"
ADMIN_PORTS = {"relay": (8412,), "publish": (8411, 8410)}
SERVICE_USERS = {"relay": "orch-relay", "publish": "orch-publish"}
METADATA = "169.254.169.254"
APP_SUBNETS = "10.213.0.0/16"
PRIVATE_RANGES = ("169.254.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
SAVED = ("/etc/ufw/user.rules", "/etc/ufw/user6.rules", "/etc/ufw/after.rules", "/etc/ufw/ufw.conf",
         "/etc/default/ufw")  # fmt: skip
UNIT = "orch-fleet-firewall-rollback"
BLOCK_BEGIN = (
    "# orch-fleet begin: only root and the service users reach the admin ports and the metadata address"
)
BLOCK_END = "# orch-fleet end"
HANDSHAKE_FRESH = 180


def settings(ff: FleetFile) -> dict:
    fw = ff.server.get("firewall") or {}
    return {"enabled": fw.get("enabled", True), "keep_public_ssh": fw.get("keep_public_ssh", False),
            "private_udp_port": fw.get("private_udp_port"), "rollback_after": fw.get("rollback_after", 600)}  # fmt: skip


def _sh(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)


def rules(ff: FleetFile, public_if: str | None, kiri_gw: str | None, udp_port: int) -> list[list[str]]:
    """The ufw rules for this server, in the order they must stand (deny before allow)."""
    s = ff.server
    priv = s["private_if"]
    roles = [r for r in s["roles"] if r in ("relay", "publish")]
    out = [["allow", "in", "on", priv, "to", "any", "port", "22", "proto", "tcp"]]
    if settings(ff)["keep_public_ssh"]:
        out.append(["allow", "22/tcp"])
    out.append(["allow", f"{udp_port}/udp"])  # the private network's own port: without it the network drops
    if roles:
        out += [["allow", "80/tcp"], ["allow", "443/tcp"], ["allow", "443/udp"]]
    for r in roles:
        out += [
            ["allow", "in", "on", priv, "to", "any", "port", str(p), "proto", "tcp"] for p in ADMIN_PORTS[r]
        ]
    for w in ff.data.get("workspaces", []):
        port = (w.get("dashboard") or {}).get("port")
        if port:  # the workspace's dashboard, reached by name over the private network
            out.append(["allow", "in", "on", priv, "to", "any", "port", str(port), "proto", "tcp"])
    if s.get("apps") == "kiri" and "publish" in roles:
        if not public_if:
            raise Refused("No default route found: the firewall rules for apps need the public interface.")
        if kiri_gw:
            out.append(["allow", "in", "on", "kiri0", "to", kiri_gw, "proto", "tcp"])
        out += [["route", "deny", "in", "on", "kiri0", "to", net] for net in PRIVATE_RANGES]
        out.append(["route", "allow", "in", "on", "kiri0", "out", "on", public_if])
        out += [["route", "deny", "from", APP_SUBNETS, "to", net] for net in PRIVATE_RANGES]
        out.append(["route", "allow", "out", "on", public_if, "from", APP_SUBNETS])
        out += [
            ["allow", "from", APP_SUBNETS, "to", APP_SUBNETS, "port", "53", "proto", p]
            for p in ("udp", "tcp")
        ]
    return out


def owner_block(ff: FleetFile, private_ip: str) -> str:
    """iptables lines for /etc/ufw/after.rules: programs on this server (workspace users, apps run by them) cannot
    reach the admin ports or the cloud metadata address; root and the service users can."""
    roles = [r for r in ff.server["roles"] if r in ("relay", "publish")]
    ports = ",".join(str(p) for r in roles for p in ADMIN_PORTS[r])
    lines = [BLOCK_BEGIN, ":orch-fleet-owner - [0:0]"]
    if ports:
        lines.append(
            f"-A ufw-after-output -d {private_ip} -p tcp -m multiport --dports {ports} -j orch-fleet-owner"
        )
    lines.append(f"-A ufw-after-output -d {METADATA} -j orch-fleet-owner")
    lines.append("-A orch-fleet-owner -m owner --uid-owner 0 -j RETURN")
    lines += [f"-A orch-fleet-owner -m owner --uid-owner {SERVICE_USERS[r]} -j RETURN" for r in roles]
    lines += ["-A orch-fleet-owner -j REJECT", BLOCK_END]
    return "\n".join(lines) + "\n"


def with_block(after_rules: str, block: str) -> str:
    """after.rules with our block just before the COMMIT of its *filter table (an older block replaced)."""
    text = after_rules
    if BLOCK_BEGIN in text:
        a = text.index(BLOCK_BEGIN)
        b = text.index(BLOCK_END, a) + len(BLOCK_END) + 1
        text = text[:a] + text[b:]
    i = text.find("*filter")
    j = text.find("\nCOMMIT", i) if i >= 0 else -1
    if j < 0:
        raise Refused("/etc/ufw/after.rules has no *filter part with COMMIT. Check the ufw package.")
    return text[: j + 1] + block + text[j + 1 :]


# --- facts about the server --------------------------------------------------------------------------------------


def public_if(sysm) -> str | None:
    words = sysm.run(["ip", "route", "show", "default"], check=False).stdout.split()
    return words[words.index("dev") + 1] if "dev" in words else None


def if_addr(sysm, iface: str) -> str | None:
    out = sysm.run(["ip", "-4", "-o", "addr", "show", "dev", iface], check=False).stdout
    return next((w.split("/")[0] for w in out.split() if "/" in w and w[0].isdigit()), None)


def udp_port(ff: FleetFile, sysm) -> int:
    if settings(ff)["private_udp_port"]:
        return int(settings(ff)["private_udp_port"])
    out = sysm.run(["wg", "show", ff.server["private_if"], "listen-port"], check=False).stdout.strip()
    return int(out) if out.isdigit() else 51820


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


# --- save, rollback, confirm -------------------------------------------------------------------------------------


def _ufw_active(sysm) -> bool:
    return sysm.run(["ufw", "status"], check=False).stdout.startswith("Status: active")


def save(sysm, paths, d: Path) -> Path:
    keep = runstate.ensure_dir(d) / "firewall-before"
    if keep.exists():
        shutil.rmtree(keep)
    keep.mkdir(mode=0o700)
    for f in SAVED:
        src = paths(f)
        if src.is_file():
            shutil.copy2(src, keep / Path(f).name)
    (keep / "was-active").write_text("yes\n" if _ufw_active(sysm) else "no\n")
    return keep


def rollback_script(keep: Path, d: Path) -> str:
    copies = "\n".join(f'[ -f "$K/{Path(f).name}" ] && cp -p "$K/{Path(f).name}" {f}' for f in SAVED)
    return f"""#!/bin/sh
# orch fleet: the last firewall change was not confirmed in time; put the saved firewall back.
K={shlex.quote(str(keep))}
{copies}
if [ "$(cat "$K/was-active")" = yes ]; then ufw reload; else ufw --force disable; fi
systemctl disable {UNIT}.timer
date -u +%Y-%m-%dT%H:%M:%SZ > {shlex.quote(str(d / "firewall-rolled-back"))}
"""


def arm(sysm, paths, keep: Path, d: Path, after: int, clock=time.time) -> str:
    """A timer that survives a reboot: at the deadline (or that long after a boot) the saved firewall comes back."""
    script = d / "firewall-rollback.sh"
    script.write_text(rollback_script(keep, d))
    script.chmod(0o700)
    at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(clock() + after))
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
OnCalendar={at}
OnBootSec={after}
Persistent=true
AccuracySec=1s

[Install]
WantedBy=timers.target
""")
    (d / "firewall-rolled-back").unlink(missing_ok=True)
    sysm.run(["systemctl", "daemon-reload"])
    sysm.run(["systemctl", "enable", "--now", f"{UNIT}.timer"])
    return at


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


def private_network_works(ff: FleetFile, sysm, private_ip: str, clock=time.time) -> bool:
    """A peer handshake in the last 3 minutes and sshd answering on the private address."""
    out = sysm.run(["wg", "show", ff.server["private_if"], "latest-handshakes"], check=False).stdout
    stamps = [int(w) for ln in out.splitlines() for w in ln.split()[1:2] if w.isdigit()]
    if not stamps or clock() - max(stamps) > HANDSHAKE_FRESH:
        return False
    return sysm.tcp_open(private_ip, 22)


# --- the whole step ------------------------------------------------------------------------------------------------


def apply(ff: FleetFile, sysm, paths, steps, private_ip: str | None, d: Path | None = None,
          clock=time.time) -> str:  # fmt: skip
    fw = settings(ff)
    if not fw["enabled"]:
        return steps("firewall", "skipped", "firewall.enabled is false in the file")
    d = runstate.ensure_dir(d)
    if not sysm.which("ufw"):
        sysm.run(["apt-get", "install", "-y", "ufw"])
    kiri_gw = if_addr(sysm, "kiri0") if ff.server.get("apps") == "kiri" else None
    want = rules(ff, public_if(sysm), kiri_gw, udp_port(ff, sysm))
    safe_to_apply(ff, sysm, private_ip)
    rec_path = d / "firewall.json"
    had = json.loads(rec_path.read_text()) if rec_path.exists() else {"rules": [], "block": ""}
    gone = [r for r in had["rules"] if r not in want]
    block = owner_block(ff, private_ip) if private_ip else ""
    after = paths("/etc/ufw/after.rules")
    after_text = after.read_text() if after.exists() else ""
    new_after = with_block(after_text, block) if block else after_text
    if not gone and new_after == after_text and _ufw_active(sysm) and _all_present(sysm, want):
        return steps("firewall", "ok", f"{len(want)} rules")
    keep = save(sysm, paths, d)
    at = arm(sysm, paths, keep, d, int(fw["rollback_after"]), clock)
    steps("firewall safety net", "changed", f"the old firewall comes back at {at} unless confirmed")
    sysm.run(["ufw", "default", "deny", "incoming"])
    sysm.run(["ufw", "default", "allow", "outgoing"])
    sysm.run(["ufw", "default", "deny", "routed"])
    added = 0
    for n, r in enumerate(want, 1):  # one by one, stop at the first failure (the timer puts it back)
        res = sysm.run(["ufw", *r, "comment", COMMENT], check=False)
        if res.returncode != 0:
            raise Refused(f"Firewall rule {n} of {len(want)} failed: ufw {_sh(r)}. Stopped there; the old "
                          f"firewall comes back at {at}.")  # fmt: skip
        if "Skipping" not in res.stdout:
            added += 1
    for r in gone:
        sysm.run(["ufw", "delete", *r], check=False)
    if new_after != after_text:
        after.write_text(new_after)
    runstate._write_private(rec_path, json.dumps({"rules": want, "block": block}, indent=1) + "\n")
    if _ufw_active(sysm):
        sysm.run(["ufw", "reload"])
    else:
        sysm.run(["ufw", "--force", "enable"])
    line = f"{added} rule(s) added, {len(gone)} removed, {len(want)} in all"
    if private_ip and _wait_works(ff, sysm, private_ip, clock):
        confirm(sysm, paths)
        return steps("firewall", "changed", line + "; the private network still works, so it stays")
    return steps("firewall", "changed", line + f"; not confirmed yet: reconnect over the private network and run "
                 f"orch fleet server confirm before {at}, or the old firewall comes back")  # fmt: skip


def _all_present(sysm, want: list[list[str]]) -> bool:
    out = sysm.run(["ufw", "show", "added"], check=False).stdout
    return all(f"ufw {_sh(r)} comment '{COMMENT}'" in out for r in want)


def _wait_works(ff, sysm, private_ip, clock, tries: int = 10) -> bool:
    for _ in range(tries):
        if private_network_works(ff, sysm, private_ip, clock):
            return True
        sysm.sleep(3)
    return False


def tcp_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=5):
            return True
    except OSError:
        return False
