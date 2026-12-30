"""`orch-reach`: what the person at the computer in the customer's network decides (ORCH-5233)."""

from __future__ import annotations

import argparse
import contextlib
import getpass
import platform
import sys

from orch.errors import Refused
from orch.plainargs import PlainParser

from . import computer


def _parser() -> argparse.ArgumentParser:
    p = PlainParser(
        prog="orch-reach",
        description="Network reach on this computer: which addresses commands of one connected workspace may reach. "
        "Off until you switch it on.",
    )
    sub = p.add_subparsers(dest="what", required=True)
    a = sub.add_parser("join", help="give this computer to one workspace, with the code from there")
    a.add_argument("relay", help="the address that came with the code")
    a.add_argument("code")
    a.add_argument("--name", help="how the workspace sees this computer (default: its own name)")
    sub.add_parser("check", help="compare the two codes with the person in the workspace, by phone")
    sub.add_parser("run", help="take commands from the workspace, until you stop it with Ctrl+C")
    sub.add_parser("status", help="what is set, and whether it is on")
    a = sub.add_parser("address", help="the addresses commands may reach, like db.intern:5432")
    a.add_argument("do", choices=["add", "remove"])
    a.add_argument("address", nargs="+")
    a = sub.add_parser("until", help="the last day, at most 12 months from today")
    a.add_argument("date", help="like 2027-06-30")
    a = sub.add_parser("login", help="a password a command uses by its name; it stays on this computer")
    a.add_argument("do", choices=["set", "remove"])
    a.add_argument("name", help="like PGPASSWORD")
    a = sub.add_parser("program", help="more programs of this computer for commands, like psql")
    a.add_argument("do", choices=["add", "remove"])
    a.add_argument("name", nargs="+")
    sub.add_parser("on", help="allow commands")
    sub.add_parser("off", help="stop at once, also a running command")
    a = sub.add_parser("log", help="every command, also the refused ones")
    a.add_argument("--lines", type=int, default=20)
    sub.add_parser("leave", help="remove network reach; the log stays")
    return p


def _changed(have: list[str], do: str, names: list[str]) -> list[str]:
    if do == "add":
        return [*have, *(n for n in names if n not in have)]
    if missing := [n for n in names if n not in have]:
        raise Refused(f"{missing[0]} is not on the list. See: orch-reach status")
    return [n for n in have if n not in names]


def _secret(name: str) -> str:
    if sys.stdin.isatty():
        return getpass.getpass(f"{name}: ")
    return sys.stdin.readline().rstrip("\r\n")


def _next(c: computer.Computer) -> str:
    """The one step that is missing."""
    s, ws = c.settings(), c._read("keys.json").get("workspace") or {}
    if not ws:
        return "orch-reach join <address> <code>  (a person in the workspace gives you both)"
    if not ws.get("checked"):
        return "orch-reach check"
    if not s["addresses"]:
        return "orch-reach address add <computer:port>"
    if not s["until"]:
        return "orch-reach until <date>"
    return (
        "orch-reach run  (takes commands while it runs; every one is in: orch-reach log)"
        if s["on"]
        else "orch-reach on"
    )


def _tell(c: computer.Computer) -> None:
    """The switch, told right away when the relay answers; else `orch-reach run` tells it."""
    from . import link

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        link.tell_switch(c, link.Relay.of(c), 5)


def run(argv: list[str], c: computer.Computer) -> None:
    from . import link, wire

    a = _parser().parse_args(argv)
    if a.what == "join":
        ws = link.join(c, a.relay, a.code, a.name or platform.node()[:60] or "computer")
        print(f"Joined {ws['name']}. It can do nothing here yet.")
    elif a.what == "check":
        link.check(c, link.Relay.of(c), input, print)
    elif a.what == "run":
        relay = link.Relay.of(c)  # refuses a computer that belongs to no workspace, before anything is said
        print("Taking commands. Stop with Ctrl+C; switch off with: orch-reach off")
        with contextlib.suppress(KeyboardInterrupt):
            link.Service(c, relay).run()
        return
    elif a.what == "status":
        print(computer.settings_text(c))
        if not sys.platform.startswith("linux"):
            print(c.no_engine())
            return
    elif a.what == "address":
        names = [wire.address(x) for x in a.address]
        print(
            "Allowed addresses:",
            ", ".join(c.set_addresses(_changed(c.settings()["addresses"], a.do, names))) or "none",
        )
    elif a.what == "until":
        print(f"Nothing runs after {c.set_until(a.date)}.")
    elif a.what == "login":
        c.set_login(a.name, _secret(a.name) if a.do == "set" else None)
        print(f"{a.name} is {'stored on this computer only' if a.do == 'set' else 'removed'}.")
    elif a.what == "program":
        have = c.set_programs(_changed(c.settings()["programs"], a.do, a.name))
        print("Commands can use:", ", ".join(have))
    elif a.what == "on":
        c.turn_on()
        print("On. Commands of the connected workspace may reach the addresses on your list.")
        _tell(c)
    elif a.what == "off":
        c.turn_off()
        print("Off. Nothing runs, and what commands had stored here is deleted.")
        _tell(c)
    elif a.what == "log":
        p = c.folder / "log.txt"
        lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
        print("\n".join(lines[-max(1, a.lines) :]) or "Nothing yet.")
        print(f"The whole log: {p}")
        return
    elif a.what == "leave":
        with contextlib.suppress(Refused, OSError):  # gone here also when the relay does not answer
            link.Relay.of(c).call("POST", "/v1/reach/computer/leave", {})
        c.leave()
        print(f"Removed. The log stays: {c.folder / 'log.txt'}")
        return
    print(f"Next: {_next(c)}")


def main(argv: list[str] | None = None) -> int:
    try:
        run(sys.argv[1:] if argv is None else argv, computer.Computer(computer.home()))
    except Refused as e:
        print(e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
