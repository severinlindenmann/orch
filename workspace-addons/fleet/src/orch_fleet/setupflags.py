"""orch server setup with flags: they become the server part of a fleet file, and the same setup runs (ORCH-4543).

The versions and checksums come from the list that ships with orch (releases.py). What the flags said is saved as a
fleet file in the fleet's own folder, for the daily checks and for the next run's comparison; no one needs to write or
read it.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

from . import pinned, releases, runstate
from .fleetfile import HOST_RE, IFACE_RE, FleetFile, Refused, parse

SAVED = "server-setup.yaml"
NAME = "server"  # the install and the server: one server, one installation, nothing to name
ROLES = ("relay", "publish")
FLAGS = ("role", "relay_host", "publish_host", "private_if", "apps", "firewall", "keep_public_ssh")
HOWTO = ("orch server setup --role relay --relay-host relay.example.com --private-if wt0 "
         "(orch server setup --help shows all flags)")  # fmt: skip


def add_arguments(p) -> None:
    p.add_argument(
        "--role", action="append", choices=ROLES, help="what this server runs; give it twice for both"
    )
    p.add_argument(
        "--relay-host", metavar="NAME", help="public host name of the relay, such as relay.example.com"
    )
    p.add_argument("--publish-host", metavar="NAME", help="public host name of publish")
    p.add_argument(
        "--private-if", metavar="NAME", help="network interface of the private network, such as wt0"
    )
    p.add_argument(
        "--apps", choices=("kiri", "none"), help="run apps on publish in Kiri containers (default: none)"
    )
    p.add_argument("--firewall", choices=("on", "off"), help="default: on")
    p.add_argument("--keep-public-ssh", action="store_true", default=None,
                   help="leave SSH open on the public address")  # fmt: skip


def given(args) -> list[str]:
    return ["--" + f.replace("_", "-") for f in FLAGS if getattr(args, f, None) is not None]


def saved_file(d: Path | None = None) -> Path:
    return (d or runstate.state_dir()) / SAVED


def command(args) -> str:
    """The line to run again."""
    out = ["orch", "server", "setup"]
    for f in FLAGS:
        v = getattr(args, f, None)
        flag = "--" + f.replace("_", "-")
        if v is True:
            out.append(flag)
        elif v is not None:
            for one in v if isinstance(v, list) else [v]:
                out += [flag, one]
    return shlex.join(out)


def build(args, sysm, secret_check, status, d: Path | None = None) -> FleetFile:
    """The fleet file these flags stand for; refused with one sentence before anything on the server changes.
    status: reads what the server was set up with (serversetup.status), after the check for root."""
    if sysm.euid() != 0:
        raise Refused("orch server setup changes the whole server: run it as root (sudo).")
    roles = [r for r in ROLES if r in (args.role or [])]
    if not roles:
        raise Refused("Say what this server runs: --role relay, --role publish or both.")
    hosts = {}
    for r in ROLES:
        host = getattr(args, f"{r}_host")
        if r in roles and not host:
            raise Refused(f"--role {r} needs --{r}-host, its public host name such as {r}.example.com.")
        if host and r not in roles:
            raise Refused(f"--{r}-host is given without --role {r}. Add the role or leave the host name out.")
        if host and not HOST_RE.fullmatch(host):
            raise Refused(f"--{r}-host '{host}' is not a public host name such as {r}.example.com.")
        if host:
            hosts[r] = host
    if len(set(hosts.values())) != len(hosts):
        raise Refused("relay and publish need two different host names.")
    if not args.private_if:
        raise Refused("--private-if is missing: the network interface of the private network, such as wt0 "
                      "(ip -br addr lists them).")  # fmt: skip
    if not IFACE_RE.fullmatch(args.private_if):
        raise Refused(f"--private-if '{args.private_if}' is not a network interface name such as wt0.")
    firewall = args.firewall != "off"
    if args.apps == "kiri" and "publish" not in roles:
        raise Refused("--apps kiri needs --role publish: apps run on publish.")
    if args.apps == "kiri" and not firewall:
        raise Refused("--apps kiri needs the firewall: it keeps apps away from the admin ports and the private "
                      "network. Leave out --firewall off or --apps kiri.")  # fmt: skip
    _same_server(status(), roles, d)
    listed = releases.load()
    for r in roles:
        _not_older(r, listed[r]["version"], sysm)
    parts = [*roles, *(["kiri"] if "publish" in roles else [])]
    data = {
        "x-note": "Made by orch server setup from its flags. To change something, run it again with other flags.",
        "version": 1,
        "install": NAME,
        "servers": [
            {
                "name": NAME,
                "roles": roles,
                "private_if": args.private_if,
                "apps": args.apps or "none",
                **{r: {"host": h} for r, h in hosts.items()},
                "firewall": {"enabled": firewall, "keep_public_ssh": bool(args.keep_public_ssh)},
            }
        ],
        "releases": {"orch": {"commit": releases.orch_commit()}, **{n: listed[n] for n in parts}},
    }
    try:  # a fleet file is YAML, and JSON is YAML
        ff = parse(json.dumps(data, indent=1) + "\n", saved_file(d), secret_check)
    except Refused as e:  # no one wrote that file: its line numbers say nothing
        raise Refused(re.sub(r"^Line \d+: ", "", str(e))) from None
    ff.flags = True
    return ff


def _same_server(record: dict, roles: list[str], d: Path | None) -> None:
    """Flags never replace a fleet file (it says more than they can), nor drop a role without a word."""
    if record.get("set_up") and record.get("from") != "flags" or runstate.read_state(d).get("install"):
        raise Refused("This server was set up from a fleet file. Change that file and run: orch server setup "
                      "<fleet.yaml>")  # fmt: skip
    gone = [r for r in record.get("roles", []) if r not in roles]
    if gone:
        raise Refused(f"This server also runs {' and '.join(gone)}. Name everything it runs each time: add "
                      + " ".join(f"--role {r} --{r}-host {record['hosts'][r]}" for r in gone) + ".")  # fmt: skip


def _not_older(role: str, version: str, sysm) -> None:
    have = pinned.installed_version(role, sysm) or ""
    if re.fullmatch(r"\d+\.\d+\.\d+", have) and _parts(have) > _parts(version):
        raise Refused(f"This server runs {role} {have}; this orch would put back {version}. Update orch first, then "
                      "run again.")  # fmt: skip


def _parts(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def save(ff: FleetFile) -> str:
    text = json.dumps(ff.data, indent=1) + "\n"
    runstate.ensure_dir(ff.path.parent)
    if ff.path.is_file() and not ff.path.is_symlink() and ff.path.read_text(encoding="utf-8") == text:
        return "ok"
    runstate._write_private(ff.path, text)
    return "changed"
