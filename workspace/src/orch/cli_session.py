"""`orch session new|list|stop|end|bind|unbind`: sessions without a ticket (ORCH-364, sessions.py): empty
helper, chat helper, plain terminal, Manager. Stop ends the current step (the session stays); end ends the
session, which stays in History (ORCH-817). `close` is the older name of `end`. Several empty helpers and
plain terminals, numbered (`orch session new terminal 2`, `--another`), and binding one to a ticket
(ORCH-3976)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from orch import nextstep, ownerpick, sessionmode, sessions, tickets
from orch.errors import Refused


def add_parsers(sub, common) -> None:
    s = sub.add_parser("session", help="sessions without a ticket").add_subparsers(dest="sub", required=True)
    x = s.add_parser(
        "new", parents=[common], help="start a session without a ticket (or go to the one that is on)"
    )
    _session_args(x)
    x.add_argument(
        "--another",
        action="store_true",
        help="a new empty helper or plain terminal next to the open ones (the lowest free number)",
    )
    x.add_argument(
        "--permission-mode",
        choices=sessionmode.MODES,
        help="start in this permission mode (ask = Default, edits = Accept edits, auto, full = Bypass "
        "permissions), remembered for this kind; a session that is on goes on in it. Raising it needs the "
        "signed-in person on the dashboard",
    )
    x.add_argument(
        "--model",
        choices=("haiku", "sonnet", "opus", "fable"),
        help="the model the helper starts on (one already running keeps its model)",
    )
    x.add_argument(
        "--agent",
        help=(
            "the tool the helper starts on"
            " (default: the one chosen for this folder; one already running keeps its tool)"
        ),
    )
    s.add_parser("list", parents=[common], help="the sessions without a ticket and whether they are open")
    x = s.add_parser(
        "stop", parents=[common], help="stop the current step of a session without a ticket (it stays open)"
    )
    _session_args(x)
    for name in ("end", "close"):  # close: the older name of end
        x = s.add_parser(
            name,
            parents=[common],
            help="end a session without a ticket (a helper's conversation is kept in History)"
            if name == "end"
            else argparse.SUPPRESS,
        )
        _session_args(x)
    x = s.add_parser(
        "bind",
        parents=[common],
        help="bind an open empty helper or plain terminal to a ticket (inside an empty helper: this one)",
    )
    x.add_argument("ticket", help="the ticket it works on from now")
    x.add_argument(
        "--session",
        nargs="+",
        metavar="SESSION",
        help="which one: empty|terminal [number], or its id from orch session list (default: the empty "
        "helper this runs in)",
    )
    x = s.add_parser("unbind", parents=[common], help="end a session's binding to a ticket")
    _session_args(x)


def _session_args(x) -> None:
    x.add_argument("kind", help="empty, chat, terminal or manager, or a session's id from orch session list")
    x.add_argument("number", nargs="?", type=int, help="which empty helper or plain terminal (default 1)")


def _which(root: Path, args) -> tuple[str, int | None]:
    """(kind, number) the command names: a kind and maybe a number, or a session's hidden ticket id."""
    if args.kind in sessions.KINDS:
        return args.kind, args.number
    if args.number is not None:
        raise Refused("A session's id needs no number.")
    return sessions.find(root, args.kind)


def _bind_target(root: Path, words: list[str] | None) -> tuple[str, int | None]:
    if not words:
        mine = sessions.binding_of_caller(root)
        if mine is None:
            raise Refused(
                "Say which session: orch session bind <ticket> --session empty|terminal [number] "
                "(inside an empty helper it binds that one)."
            )
        return mine
    if len(words) > 2:
        raise Refused("--session takes a kind and a number, or a session's id.")
    num = None
    if len(words) == 2:
        try:
            num = int(words[1])
        except ValueError:
            raise Refused(f"{words[1]} is not a number.") from None
    if words[0] in sessions.KINDS:
        return words[0], num
    if num is not None:
        raise Refused("A session's id needs no number.")
    return sessions.find(root, words[0])


def _out(args, data, text: str) -> None:
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def _mode_words(row: dict) -> str:
    pm = row.get("permissions") or {}
    words = pm.get("running_label") or pm.get("label")
    return f" ({words})" if words else ""


def _bound_words(row: dict) -> str:
    b = row.get("bound") or {}
    return f", bound to {b.get('key') or b.get('id')}" if b else ""


def dispatch(args, root: Path) -> bool:
    if args.cmd != "session":
        return False
    by = tickets.acting_by(args)
    if args.sub == "new":
        mode = args.permission_mode
        # ORCH-818: only the dashboard's signed-in page hands this call a person grant. Used up first, needed
        # or not, so it never reaches the helper this call starts.
        person = ownerpick.person_granted(root, by)
        kind, number = _which(root, args)
        d = sessions.new(
            root,
            kind,
            by,
            model=getattr(args, "model", None),
            mode=mode,
            person=person,
            agent=getattr(args, "agent", None),
            number=number,
            another=bool(getattr(args, "another", False)),
        )
        for note in d.get("notes") or []:
            print(note, file=sys.stderr)
        name = d.get("title", kind)
        _out(args, d, f"Started the {name}." if d.get("started") else f"The {name} is already open.")
    elif args.sub in ("end", "close"):
        kind, number = _which(root, args)
        d = sessions.close(root, kind, by, number)
        name = d.get("title", kind)
        again = sessions.words(kind, number)
        kept = (
            ""
            if kind == "terminal" or not sessions.kept(root, kind, number)
            else f" Its conversation is in History: orch session new {again} continues it."
        )
        _out(args, d, f"Ended the {name}.{kept}" if d.get("closed") else f"The {name} is not open.")
    elif args.sub == "stop":
        kind, number = _which(root, args)
        d = sessions.interrupt(root, kind, number)
        name = d.get("title", kind)
        if not d.get("interrupted"):
            raise Refused(
                f"The {name} is not open, so there is no step to stop. Open it: "
                f"orch session new {sessions.words(kind, number)}"
            )
        _out(
            args,
            d,
            f"Stopped the {name}. Send it a message to go on."
            if d.get("ended")
            else f"Stopped the current step of the {name}. It stays open; send it a message to go on.",
        )
    elif args.sub == "bind":
        kind, number = _bind_target(root, args.session)
        ref = tickets.resolve_cli(root, args.ticket, json_output=bool(getattr(args, "json", False)))
        d = sessions.bind(root, kind, number, ref, by)
        for note in d.get("notes") or []:
            print(note, file=sys.stderr)
        b = d.get("bound") or {}
        name = d.get("title", kind)
        _out(
            args,
            d,
            f"The {name} is bound to {b.get('key') or ref} now."
            if d.get("changed")
            else f"The {name} is already bound to {b.get('key') or ref}.",
        )
    elif args.sub == "unbind":
        kind, number = _which(root, args)
        sessions._check(kind, number)
        hidden = sessions._id(root, kind, number or 1)
        was = sessions.unbind(root, hidden, by) if hidden and kind in sessions.NUMBERED else None
        d = {**(sessions.one(root, kind, number or 1) or {"kind": kind}), "unbound": was}
        name = d.get("title", kind)
        _out(args, d, f"The {name} is no longer bound to a ticket." if was else f"The {name} is not bound.")
    else:
        rows = sessions.listing(root)
        text = (
            "\n".join(
                f"{r['title']}: {'open' if r['open'] else 'closed'}{_mode_words(r)}{_bound_words(r)}"
                for r in rows
            )
            or "No session without a ticket yet."
        )
        _out(args, {"sessions": rows}, text)
    return True
