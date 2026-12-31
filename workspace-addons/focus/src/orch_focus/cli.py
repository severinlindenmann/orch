"""`orch focus`: open (Focus for one ticket, in the dashboard), needs (rows for `orch needs`) and setup (what
Focus needs on this computer: tmux on a Mac and on Linux, ORCH-2482)."""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from pathlib import Path

from orch.plainargs import PlainParser

TID_RE = re.compile(r"t_[a-z0-9]{6,16}")
KEY_RE = re.compile(r"[A-Za-z0-9]{2,4}-[1-9][0-9]{0,8}")  # the shape of a core ticket key (DM1-12, any case)


def find_workspace(start: Path) -> Path | None:
    p = start.resolve()
    for d in (p, *p.parents):
        if (d / ".orch").is_dir():
            return d
    return None


def _ticket_id(root: Path, ref: str) -> tuple[str | None, str | None]:
    """(the ticket id, None) for a ticket id or key (DM1-12, any case) of this workspace; else (None, why).
    Only a well-formed reference with no ticket file is "no such ticket"; a file that is there but cannot be read
    is never called missing. The why names nothing but the checked reference (no path, no exception text)."""
    from orch import tickets
    from orch.errors import Refused

    ref = ref.strip()
    if TID_RE.fullmatch(ref):
        name = ref
    elif KEY_RE.fullmatch(ref):
        name = ref.upper()
    else:
        return None, "Give a ticket id like t_ab12cd or its key like DM1-12."
    missing = f"There is no ticket {name} in this workspace. Run `orch ticket list` to see your tickets."
    unread = (
        f"Ticket {name} could not be read, so Focus can't open it. Run `orch ticket show {name}` to see why."
    )
    try:
        tid = tickets.resolve(root, ref)  # a key the index doesn't know: Refused, it is not here
    except Refused:
        return None, missing
    except (OSError, ValueError, KeyError, TypeError):
        return None, unread
    try:
        tickets.ticket_path(root, tid).stat()
    except FileNotFoundError:
        return None, missing
    except (Refused, OSError, ValueError):
        return None, unread
    try:
        found = tickets.load(root, tid).get("id")
    except (Refused, OSError, ValueError, KeyError, AttributeError):
        return None, unread
    return (found, None) if found == tid and TID_RE.fullmatch(str(found)) else (None, unread)


def _open(args, root: Path) -> int:
    def refuse(text: str) -> int:
        _hand_words(getattr(args, "hand", None), text)
        print(
            json.dumps({"error": text}) if args.json else f"Refused: {text}",
            file=None if args.json else sys.stderr,
        )
        return 2

    tid, why = _ticket_id(root, args.ticket)
    if tid is None:
        return refuse(why)
    from orch import pagelaunch, term

    base, why = pagelaunch.dashboard_url(root, "Focus")
    if base is None:
        return refuse(why)
    page = f"{base}/#addon/focus/t/{tid}"
    print(json.dumps({"url": page}) if args.json else page)
    # a person at a terminal opens it: the one-time sign-in token rides along (H1)
    if not args.no_open and not args.json and term.is_terminal(sys.stdout):
        pagelaunch.open_browser(pagelaunch.launch_url(root, "dashboard", page))
    return 0


def _needs(args, root: Path) -> int:
    from .needs import rows

    rs = rows(root)
    print(
        json.dumps(rs)
        if args.json
        else "\n".join(f"{r['title']}: {r['text']}" for r in rs) or "Nothing needs you here."
    )
    return 0


def _setup(args, root: Path) -> int:
    """Run by orch when Focus is turned on and after every update (manifest `setup`): says whether this
    computer can show a helper's live terminal. A missing tmux is installed here the way the installer does it
    (ORCH-2579: an install from before the installer did that only ever got updates, and never tmux); the
    last line is what orch shows."""
    from orch import runs_live

    why = runs_live.tmux_missing(root)
    if why is None:
        print(json.dumps({"ready": True}) if args.json else "ready.")
        return 0
    if not args.json:
        print(
            f"Installing tmux (a helper's live terminal runs in it): {runs_live.tmux_how()}", file=sys.stderr
        )
    if runs_live.install_tmux() and runs_live.tmux_missing(root) is None:
        print(json.dumps({"ready": True, "installed": "tmux"}) if args.json else "ready (tmux installed).")
        return 0
    text = f"No helper starts until tmux is installed: {runs_live.tmux_how()}"
    _hand_words(getattr(args, "hand", None), text)
    print(
        json.dumps({"error": text}) if args.json else f"Refused: {text}",
        file=None if args.json else sys.stderr,
    )
    return 2


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def _hand_words(hand, text: str) -> None:
    """A refusal that is only words: raised and caught, so the count can tell which are orch's own (#6821)."""
    if hand is None:
        return
    try:
        raise ValueError(text)
    except ValueError as e:
        hand(e)


def main(argv: list[str] | None = None) -> int:
    ap = PlainParser(prog="orch focus", description="Focus: the live page of every helper session.")
    ap.add_argument(
        "--dir", default=".", help="workspace folder (default: current, searched upwards for .orch/)"
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    op = sub.add_parser("open", help="open Focus on one ticket's session (in the dashboard)")
    op.add_argument("ticket")
    op.add_argument("--no-open", action="store_true", help="only print the address")
    op.add_argument("--json", action="store_true")
    sub.add_parser("needs", help="rows for `orch needs`").add_argument("--json", action="store_true")
    sub.add_parser("setup", help="check what Focus needs on this computer").add_argument(
        "--json", action="store_true"
    )
    args = ap.parse_args(argv)
    args.hand = lambda e: _hand(e, ap, argv)
    root = find_workspace(Path(args.dir))
    if root is None:
        text = "No orch workspace here (no .orch/ folder). Run `orch init` first."
        _hand_words(args.hand, text)
        print(text, file=sys.stderr)
        return 2
    return {"open": _open, "setup": _setup}.get(args.cmd, _needs)(args, root)
