"""orch fleet server check: the publish docs' "Check once after setup" list and the admin and user checks, as code.

isolation  a probe container on a fresh app network tries what an app must never reach: another app (directly and
           through the gateway), the private network, the cloud metadata address, the host's SSH and admin ports;
           every connect must fail, and the probe has no global or ULA IPv6 address.
admin      the admin ports listen on the private address only; the public listeners do not serve the admin API.
users      the port protection (guard.py) stands; a workspace user cannot reach the admin ports, Kiri's web
           routers (they lead into every app) or the metadata address, nor read another user's home.

Each check returns lines {check, ok, line}. It also runs before publish starts (a systemd drop-in) and every day (a
timer); the last result is in check.json in the state folder for `orch fleet check`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import firewall, guard, pinned, runstate
from .fleetfile import FleetFile

# python:3.12-slim, multi-arch index, read from Docker Hub on 18 Dec 2026; pulled once by digest during setup
PROBE_IMAGE = "python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
# what publish itself runs for Python apps and to clear an app's folder when it is deleted (its runner.rs)
APP_IMAGE = "python:3.12-slim"
NET = {"a": ("orch-fleet-probe-a", "10.213.255.224/28"), "b": ("orch-fleet-probe-b", "10.213.255.240/28")}
TARGET = "orch-fleet-probe-target"
TARGET_PORT = 8000
TARGET_HOST_PORT = 18765
PUBLIC_PORTS = {"relay": 8103, "publish": 8102}

# runs inside the probe and as a workspace user: connects that must fail, IPv6 addresses, folders that must stay shut
PROBE = r"""
import json, os, socket, sys
want = json.loads(sys.argv[1])
out = {"open": [], "ipv6": [], "readable": []}
for host, port in want.get("connect", []):
    s = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    s.settimeout(3)
    try:
        s.connect((host, port))
        out["open"].append(f"{host}:{port}")
    except OSError:
        pass
    finally:
        s.close()
try:
    for line in open("/proc/net/if_inet6"):
        addr, scope = line.split()[0], line.split()[3]
        if scope == "00" and not addr.startswith("fe80"):
            out["ipv6"].append(addr)
except OSError:
    pass
for d in want.get("shut", []):
    try:
        os.listdir(d)
        out["readable"].append(d)
    except OSError:
        pass
print(json.dumps(out))
"""


def _line(check: str, ok: bool, line: str) -> dict:
    return {"check": check, "ok": ok, "line": line}


def _engine(sysm, *args, check=False):
    return sysm.run(["kiri", *args], check=check)


def _probe_result(text: str) -> dict | None:
    for ln in reversed(text.strip().splitlines()):
        try:
            return json.loads(ln)
        except ValueError:
            continue
    return None


def prepare(sysm) -> str:
    """The probe image by its digest and publish's own app image, once (the checks themselves never pull). Without
    the second one the first app delete on a fresh server pulls it inside the request, which then runs out of time
    (seen in the full walk of 21 Dec, ORCH-4486)."""
    did = "ok"
    for image in (PROBE_IMAGE, APP_IMAGE):
        if _engine(sysm, "image", "inspect", image).returncode != 0:
            _engine(sysm, "pull", image, check=True)
            did = "changed"
    return did


def isolation(ff: FleetFile, sysm, private_ip: str | None) -> list[dict]:
    if not (ff.server.get("apps") == "kiri" and "publish" in ff.server["roles"]):
        return [_line("isolation", True, "no apps on this server")]
    if _engine(sysm, "image", "inspect", PROBE_IMAGE).returncode != 0:
        return [_line("isolation", False, "the probe image is missing: run orch fleet server setup again")]
    for name, subnet in NET.values():  # like publish, app networks stay (Kiri DNS)
        if (_engine(sysm, "network", "inspect", name).returncode != 0
                and _engine(sysm, "network", "create", "--subnet", subnet, name).returncode != 0):  # fmt: skip
            return [_line("isolation", False, f"could not make the probe network {name} ({subnet})")]
    _engine(sysm, "rm", "-f", TARGET)
    guard.free(sysm, [TARGET_HOST_PORT])  # a user who holds the port must not keep publish from starting
    run = _engine(sysm, "run", "-d", "--rm", "--pull", "never", "--name", TARGET, "--network", NET["b"][0],
                  "-p", f"127.0.0.1:{TARGET_HOST_PORT}:{TARGET_PORT}", PROBE_IMAGE,
                  "python", "-m", "http.server", str(TARGET_PORT))  # fmt: skip
    try:
        if run.returncode != 0:
            said = (run.stderr or run.stdout or "").strip().splitlines()[-1:] or ["no reason given"]
            return [_line("isolation", False, f"could not start the probe's target app: {said[0][:200]}")]
        fmt = "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
        target_ip = _engine(sysm, "inspect", "-f", fmt, TARGET).stdout.strip()
        gw = {k: _engine(sysm, "network", "inspect", "-f", "{{(index .IPAM.Config 0).Gateway}}", n).stdout.strip()
              for k, (n, _) in NET.items()}  # fmt: skip
        if not (target_ip and all(gw.values())):
            return [
                _line("isolation", False, "the probe's addresses could not be read, so nothing was proven")
            ]
        for _ in range(15):  # refused connects prove something only when the target does answer
            sysm.sleep(1)
            if sysm.http_status(f"http://127.0.0.1:{TARGET_HOST_PORT}/") == 200:
                break
        else:
            return [
                _line("isolation", False, "the probe's target app does not answer, so nothing was proven")
            ]
        connect = [[target_ip, TARGET_PORT], [gw["a"], TARGET_HOST_PORT], [gw["b"], TARGET_HOST_PORT],
                   [firewall.METADATA["4"], 80], [gw["a"], 22]]  # fmt: skip
        connect += [[gw["a"], p] for r in ("relay", "publish") if r in ff.server["roles"]
                    for p in firewall.ADMIN_PORTS[r]]  # fmt: skip
        if private_ip:
            connect += [[private_ip, p] for p in (22, *(p for r in ("relay", "publish") if r in ff.server["roles"]
                                                        for p in firewall.ADMIN_PORTS[r]))]  # fmt: skip
        res = _engine(sysm, "run", "--rm", "--pull", "never", "--network", NET["a"][0], PROBE_IMAGE,
                      "python", "-c", PROBE, json.dumps({"connect": connect}))  # fmt: skip
        got = _probe_result(res.stdout)
        if got is None:
            return [_line("isolation", False, "the probe did not run")]
        out = [_line("isolation: apps reach nothing private", not got["open"],
                     f"{len(connect)} connects refused" if not got["open"] else "reachable from an app: "
                     + ", ".join(got["open"]))]  # fmt: skip
        out.append(_line("isolation: no public IPv6 in apps", not got["ipv6"],
                         "none" if not got["ipv6"] else ", ".join(got["ipv6"])))  # fmt: skip
        return out
    finally:
        _engine(sysm, "rm", "-f", TARGET)


def admin(ff: FleetFile, sysm, private_ip: str | None) -> list[dict]:
    roles = [r for r in ff.server["roles"] if r in ("relay", "publish")]
    if not roles:
        return [_line("admin", True, "no relay or publish on this server")]
    out = []
    listen = sysm.run(["ss", "-H", "-ltn"], check=False).stdout
    for r in roles:
        for p in firewall.ADMIN_PORTS[r]:
            where = sorted({ln.split()[3].rsplit(":", 1)[0] for ln in listen.splitlines()
                            if len(ln.split()) >= 4 and ln.split()[3].rsplit(":", 1)[-1] == str(p)})  # fmt: skip
            ok = bool(where) and where == [private_ip]
            out.append(_line(f"admin: {r} port {p} private only", ok,
                             f"listens on {', '.join(where) or 'nothing'}"))  # fmt: skip
        status = sysm.http_status(f"http://127.0.0.1:{PUBLIC_PORTS[r]}/admin/api/workspaces")
        out.append(_line(f"admin: {r} public side has no admin page", status != 200, f"answer {status}"))
    return out


def users(ff: FleetFile, sysm, private_ip: str | None, paths=None) -> list[dict]:
    names = [w["user"] for w in ff.data.get("workspaces", []) if sysm.user_exists(w["user"])]
    stands = guard.standing(sysm, paths or (lambda p: Path(p)))
    out = [_line("users: port protection", stands, "stands" if stands else "missing or changed by hand: run orch "
                 "fleet server setup again")]  # fmt: skip
    if not names:
        return [*out, _line("users", True, "no workspace users on this server yet")]
    ports = [p for r in ("relay", "publish") if r in ff.server["roles"] for p in firewall.ADMIN_PORTS[r]]
    for u in names:
        others = [f"/home/{o}" for o in names if o != u]
        want = {"connect": [[firewall.METADATA["4"], 80], [firewall.METADATA["6"], 80], ["127.0.0.1", guard.CADDY_ADMIN]]
                + [[lo, p] for lo in ("127.0.0.1", "::1") for p in guard.KIRI_ROUTER_PORTS]
                + ([[private_ip, p] for p in ports] if private_ip else []),
                "shut": others}  # fmt: skip
        # the system's python, isolated (-I: no user site, no PYTHON* settings; -S: no site), a bare environment,
        # from /: nothing the user wrote runs, and the answer must be the one line the probe prints
        res = sysm.run([pinned.RUNUSER, "-u", u, "--", "/usr/bin/python3", "-I", "-S", "-c", PROBE, json.dumps(want)],
                       cwd=Path("/"), env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, check=False)  # fmt: skip
        lines = res.stdout.strip().splitlines()
        got = _probe_result(lines[0]) if len(lines) == 1 else None
        if got is None:
            out.append(_line(f"users: {u} kept out", False, "the check did not run as this user"))
            continue
        bad = got["open"] + got["readable"]
        out.append(_line(f"users: {u} kept out", not bad,
                         "admin ports, app routers, metadata and other homes shut" if not bad else "reaches: " + ", ".join(bad)))  # fmt: skip
    return out


KINDS = {"isolation": isolation, "admin": admin, "users": users}


def run(ff: FleetFile, sysm, private_ip: str | None, kinds: list[str], d: Path | None = None) -> list[dict]:
    lines = [ln for k in kinds for ln in KINDS[k](ff, sysm, private_ip)]
    rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "kinds": kinds,
           "ok": all(ln["ok"] for ln in lines), "lines": lines}  # fmt: skip
    runstate._write_private(runstate.ensure_dir(d) / "check.json", json.dumps(rec, indent=1) + "\n")
    return lines


# --- before publish starts, and every day -------------------------------------------------------------------------

DROPIN = "/etc/systemd/system/orch-publish.service.d/orch-fleet-check.conf"
TIMER = "orch-fleet-check"


def schedule(ff: FleetFile, sysm, paths, python: str, fleet_file: str) -> str:
    """publish starts only after the isolation check passed; all checks run once a day."""
    cmd = f"{python} -P -m orch_fleet server check --file {fleet_file}"
    want = {}
    if ff.server.get("apps") == "kiri" and "publish" in ff.server["roles"]:
        want[paths(DROPIN)] = (f"[Service]\n# orch fleet: apps start only when they are kept apart\n"
                               f"ExecStartPre=+{cmd} isolation\n")  # fmt: skip
    want[paths(f"/etc/systemd/system/{TIMER}.service")] = (
        f"[Unit]\nDescription=orch fleet: server checks\n\n[Service]\nType=oneshot\nExecStart={cmd} all\n"
    )
    want[paths(f"/etc/systemd/system/{TIMER}.timer")] = (
        "[Unit]\nDescription=orch fleet: server checks every day\n\n[Timer]\nOnCalendar=daily\n"
        "RandomizedDelaySec=1h\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n")  # fmt: skip
    changed = False
    for p, text in want.items():
        if not p.exists() or p.read_text() != text:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
            changed = True
    if changed:
        sysm.run(["systemctl", "daemon-reload"])
        sysm.run(["systemctl", "enable", "--now", f"{TIMER}.timer"])
    return "changed" if changed else "ok"
