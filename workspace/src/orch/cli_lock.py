"""`orch lock`: helpers take turns on a shared thing (locks.py).

orch lock take <name> [--ticket <id>] [--for 15m] [--wait 90s]   exit 0 = yours, 2 = still taken
orch lock free <name>
orch lock list
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from orch import locks, tickets
from orch.errors import Refused


def add_parsers(sub, common) -> None:
    k = sub.add_parser("lock", help="take turns on a shared browser, mailbox or deploy").add_subparsers(
        dest="sub", required=True
    )
    x = k.add_parser("take", parents=[common], help="use a shared thing alone; waits for its turn")
    x.add_argument("name", help="what is shared: browser:<name>, mailbox:<name> or deploy:<app>")
    x.add_argument("--ticket", help="the ticket that uses it (default: the ticket of this run)")
    x.add_argument(
        "--for", dest="hold", default="15m", metavar="TIME", help="at most this long (15m; up to 2h)"
    )
    x.add_argument("--wait", metavar="TIME", help="wait this long for its turn (90s; up to 1h)")
    x = k.add_parser("free", parents=[common], help="give it back, right after the step")
    x.add_argument("name")
    x.add_argument("--ticket", help="the ticket that holds it (default: the ticket of this run)")
    k.add_parser("list", parents=[common], help="what is in use now, by which ticket")


def _ticket(root: Path, args) -> str | None:
    ref = args.ticket or os.environ.get("ORCH_TICKET")
    return tickets.resolve_cli(root, ref, json_output=args.json) if ref else None


def dispatch(args, root: Path) -> bool:
    if args.cmd != "lock":
        return False
    try:
        return _run(args, root)
    except OSError as e:
        where = root / ".orch" / "run" / "locks"
        raise Refused(
            f"The locks could not be saved ({e.strerror or e}). Check the folder {where}."
        ) from None


def _run(args, root: Path) -> bool:
    from orch.cli_health import _out

    if args.sub == "list":
        rows = locks.rows(root)
        text = "\n".join(
            f"{r['name']}  {r['key'] or r['by']}  since {locks.clock(r['since'])}, "
            f"until {locks.clock(r['until'])} at the latest"
            for r in rows
        )
        _out(args, rows, text or "Nothing is in use.")
        return True
    ticket, helper = _ticket(root, args), locks.is_helper()
    if args.sub == "free":
        name = locks.clean_name(args.name)
        was = locks.free(root, name, ticket, anyone=not helper)
        _out(args, {"name": name, "freed": was}, f"{name} is free." if was else f"{name} was free already.")
        return True
    if helper and not ticket:
        raise Refused(f"Say which ticket uses it: orch lock take {args.name} --ticket <id>")
    from orch.diag_query import duration

    r = locks.take(
        root,
        args.name,
        ticket,
        tickets.current_actor(getattr(args, "by", None)),
        duration(args.hold, "for"),
        duration(args.wait or ("90s" if helper else "0s"), "wait"),  # a person gets the answer at once
        say=lambda line: print(line, file=sys.stderr, flush=True),
    )
    _out(args, r, f"{r['name']} is yours until {locks.clock(r['until'])}.")
    return True
