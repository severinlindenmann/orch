"""Reserved conn commands; no workspace access."""

import argparse
from pathlib import Path

from orch.errors import Refused

SUBCOMMANDS = ("list", "show", "allow")


def add_parsers(sub, common) -> None:
    r = sub.add_parser("conn", parents=[common], help=argparse.SUPPRESS).add_subparsers(dest="sub")
    for name in SUBCOMMANDS:
        r.add_parser(name, parents=[common], help="not built yet: see orch mcp list").add_argument(
            "rest", nargs="*"
        )


def dispatch(args, root: Path) -> bool:
    if args.cmd != "conn":
        return False
    name = f"orch conn {args.sub}" if args.sub else "orch conn"
    raise Refused(f"`{name}` is not built yet.", hint="see the connected services: orch mcp list")
