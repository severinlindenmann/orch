"""Remote listening: the dashboard also answers other computers, without a proxy in front (opt-in, off by default).

The setting is the [dashboard] table of .orch/config.toml:

    [dashboard]
    listen = "100.73.60.197"    # the address to listen on for other computers (an IPv4 address)
    listen_port = 8791          # a fixed port, so a link or bookmark keeps working across restarts
    listen_name = "my-server"   # the name other computers use for this computer (in sign-in links)
    listen_url = "https://dash.example"  # a gateway on this computer in front of it (listen = 127.0.0.1)
    listen_all = true           # only with listen = "0.0.0.0": all addresses were asked for by name

No `listen` = off. Never all addresses by default (ORCH-4310, MGMT-118): `remote on` takes the private network
address of this computer (100.64.0.0/10), or 127.0.0.1 behind a gateway (`--url`); 0.0.0.0 only when typed. A
0.0.0.0 saved by an older orch (its default) without `listen_all` is read as the private network address
and 127.0.0.1 on the same port (ORCH-4391: a gateway on this computer reached it there). The loopback server stays as it was (its own port, the local links); the second socket shares
its sign-in. On that socket nothing counts as "this computer": every page and action needs the person's session,
which only a sign-in link gives (Settings > Sign-in > Create sign-in link, a person only, single use). No pairing here.

A change of what any of these settings means gets an entry in orch's update_notes.json, with the command that keeps
the old way (ORCH-4446).
"""

from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import subprocess
from pathlib import Path

TABLE = "dashboard"
ALL = "0.0.0.0"
LOOPBACK = "127.0.0.1"
PORT_KEY = "port"  # [dashboard] port: the port this workspace's dashboard keeps on this computer
PRIVATE_NET = ipaddress.IPv4Network("100.64.0.0/10")  # the private network's addresses


class Invalid(ValueError):
    """A setting that cannot be used; the text says why in plain words."""


def _config():
    """orch's settings file module; a stand-alone dashboard (no orch to import) has no remote listening."""
    try:
        from orch import config
    except ImportError:
        return None
    return config


def _address(v: object) -> str:
    try:
        return str(ipaddress.IPv4Address(str(v).strip()))
    except ValueError:
        raise Invalid(
            f"'{v}' is not an address this computer can listen on (an IPv4 address such as 0.0.0.0)."
        ) from None


def _port(v: object) -> int:
    if isinstance(v, bool) or not (str(v).isascii() and str(v).isdigit()) or not 1024 <= int(v) <= 65535:
        raise Invalid(f"'{v}' is not a port between 1024 and 65535.")
    return int(v)


def _name(v: object) -> str:
    try:
        from orch_ui.origin import any_host_ok
    except ImportError:
        raise Invalid("This install cannot check a computer name.") from None

    name = str(v).strip().lower()
    if not name or ":" in name or not any_host_ok(name):
        raise Invalid(f"'{v}' is not a computer name (a name such as my-server.example or an address).")
    return name


def _bindable(ip: str) -> bool:
    """This computer has the address (a socket can be bound to it)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((ip, 0))
        return True
    except OSError:
        return False


def _interface_addresses() -> list[str]:
    """IPv4 addresses named by the computer's interface list (ip, ifconfig or ipconfig); unchecked."""
    for argv in (["ip", "-4", "-o", "addr", "show"], ["ifconfig", "-a"], ["ipconfig"]):
        exe = shutil.which(argv[0]) or next(
            (p for p in (f"/sbin/{argv[0]}", f"/usr/sbin/{argv[0]}") if Path(p).is_file()), None
        )
        if not exe:
            continue
        try:
            out = subprocess.run(
                [exe, *argv[1:]], capture_output=True, text=True, timeout=5, check=False
            ).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        found = own_addresses(out)
        if found:
            return found
    return []


_IP = r"(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])"


def own_addresses(text: str) -> list[str]:
    """The computer's own IPv4 addresses in the output of ip, ifconfig or ipconfig: the `inet <address>` and
    `IPv4 Address ...: <address>` fields only, never a broadcast, peer, mask or gateway address."""
    return re.findall(rf"\binet (?:addr:)?{_IP}", text) + re.findall(rf"IPv4[^:\n]*:\s*{_IP}", text)


def _name_addresses(name: str) -> list[str]:
    try:
        return [i[4][0] for i in socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        return []


def _private(addrs: list[str]) -> list[str]:
    out = []
    for a in addrs:
        try:
            ip = ipaddress.IPv4Address(a)
        except ValueError:
            continue
        if ip in PRIVATE_NET and str(ip) not in out and _bindable(str(ip)):
            out.append(str(ip))
    return out


def private_address(name: str | None = None) -> str:
    """This computer's private network address: the one `name` stands for, else the only one of its
    interfaces. Refused (Invalid) when there is none or more than one, never all addresses."""
    if name:
        hit = _private(_name_addresses(name))
        if hit:
            return hit[0]
    hit = _private(_interface_addresses())
    if len(hit) == 1:
        return hit[0]
    if hit:
        raise Invalid(
            f"This computer has several private network addresses ({', '.join(hit)}). Say which: --listen <address>."
        )
    raise Invalid(
        "No private network address found on this computer. Say where: --listen <address>, or behind a gateway"
        " on this computer: --listen 127.0.0.1 --url https://<gateway address>."
    )


def _gateway(v: object) -> str:
    from orch import pagelaunch

    u = pagelaunch.gateway_url(v)
    if u is None:
        raise Invalid(f"'{v}' is not a gateway address (an address such as https://dash.example).")
    return u


def settings(root: Path) -> dict | None:
    """{"listen", "port", "name", "url"} when remote listening is on and valid; None when off. A broken setting
    raises Invalid (the server then stays local and says why)."""
    config = _config()
    if config is None:
        return None
    table = config.read(root).get(TABLE)
    if not isinstance(table, dict) or table.get("listen") in (None, ""):
        return None
    listen = _address(table.get("listen"))
    if table.get("listen_port") is None:
        raise Invalid("Remote listening needs a fixed port: set listen_port.")
    port = _port(table.get("listen_port"))
    raw_name = table.get("listen_name")
    name = _name(raw_name) if raw_name not in (None, "") else None
    url = _gateway(table.get("listen_url")) if table.get("listen_url") not in (None, "") else None
    if listen.startswith("127.") and url is None:
        raise Invalid("Listening on this computer only needs the gateway's address: set listen_url.")
    if url is not None and not listen.startswith("127."):
        raise Invalid("A gateway's address (listen_url) goes with listen = 127.0.0.1 only.")
    older = listen == ALL and table.get("listen_all") is not True
    if older:
        # an older orch saved all addresses as its default (MGMT-118): the private network address now, and
        # 127.0.0.1 on the same port, which all addresses covered too (a gateway on this computer, ORCH-4391)
        try:
            listen = private_address(name)
        except Invalid:
            listen = LOOPBACK  # no private network address: a gateway on this computer still reaches it
    if name is None and listen != ALL and not listen.startswith("127."):
        name = listen
    out = {"listen": listen, "port": port, "name": name, "url": url}
    if older:
        out["older_setting"] = True
        out["also"] = [] if listen == LOOPBACK else [LOOPBACK]
    return out


def addresses(s: dict) -> list[tuple[str, int]]:
    """Every (address, port) the dashboard listens on for other computers with these settings."""
    return [(a, s["port"]) for a in (s["listen"], *s.get("also", []))]


def older_note(s: dict) -> str:
    """What an older all-addresses setting means now and how to set it yourself; empty for a current one."""
    if not s.get("older_setting"):
        return ""
    where = " and ".join(a for a, _ in addresses(s))
    gateway = f"orch dashboard remote on --port {s['port']} --url https://<gateway address>"
    keep = (
        f"behind a gateway on this computer: {gateway}"
        if s["listen"] == LOOPBACK
        else f"orch dashboard remote on --port {s['port']} (private network), or behind a gateway on this"
        f" computer: {gateway}"
    )
    return (
        f"An older setting (listen = 0.0.0.0) now listens on {where} only, never the home or public network."
        f" To set it yourself: {keep}. All addresses only when typed: --listen 0.0.0.0."
    )


def url(s: dict) -> str | None:
    """The address other computers open: the gateway's, else this computer's name and port; None when no name
    is known (listening on all addresses)."""
    if s.get("url"):
        return s["url"]
    return f"http://{s['name']}:{s['port']}" if s.get("name") else None


def saved_ports(root: Path) -> tuple[object, object]:
    """(the port the dashboard keeps on this computer, the port other computers use), each as saved or None.
    The two must differ: both sockets can sit on 127.0.0.1 (behind a gateway), and the second one then fails.
    Both ways of saving one (`orch dashboard start --port`, `orch dashboard remote on`) check with this."""
    table = _config().read(root).get(TABLE)
    if not isinstance(table, dict):
        return None, None
    # the port for other computers counts also when the rest of that setting cannot be used now (no private
    # network address here)
    return table.get(PORT_KEY), table.get("listen_port") if table.get("listen") else None


def turn_on(
    root: Path, listen: str | None, port: object, name: str | None, gateway: str | None = None
) -> dict:
    config = _config()
    if config is None:
        raise Invalid("This dashboard runs without orch; other computers cannot be let in from here.")

    from orch import pagelaunch, tickets

    if tickets.agent_tool() is not None and not pagelaunch.is_test_workspace(root):
        raise Invalid("Only a person can let other computers in. Run this in your own terminal.")
    p = _port(port)
    n = _name(name) if name else None
    u = _gateway(gateway) if gateway else None
    if listen in (None, ""):
        listen = "127.0.0.1" if u else private_address(n)
    a = _address(listen)
    if u is not None and not a.startswith("127."):
        raise Invalid(
            "A gateway on this computer passes it on over 127.0.0.1: leave out --listen with --url."
        )
    if a.startswith("127.") and u is None:
        raise Invalid(
            "That address is this computer only; other computers cannot reach it. Behind a gateway on this"
            " computer, give its address: --url https://<gateway address>."
        )
    if saved_ports(root)[0] == p:
        raise Invalid(
            f"Port {p} is the one this dashboard keeps on this computer; give other computers another port"
            " (--port <number>), or free this one first: orch dashboard start --port auto."
        )
    config.set_key(root, TABLE, "listen", a)
    config.set_key(root, TABLE, "listen_port", p)
    config.set_key(root, TABLE, "listen_name", n)
    config.set_key(root, TABLE, "listen_url", u)
    config.set_key(root, TABLE, "listen_all", True if a == ALL else None)
    return settings(root) or {"listen": a, "port": p, "name": n, "url": u}


def turn_off(root: Path) -> None:
    config = _config()
    if config is None:
        return
    for key in ("listen", "listen_port", "listen_name", "listen_url", "listen_all"):
        config.set_key(root, TABLE, key, None)
