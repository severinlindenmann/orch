"""`orch inbox list|drop|put|new|delete|restore`: the Inbox (ORCH-4001).

Drops wait in the Inbox until a person puts them on a ticket; nothing reads them before. Contract:
contracts/local-files.md "Inbox".
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from orch import history, inbox_drop, macheld, nextstep, tickets
from orch.errors import Refused


def add_parsers(sub, common) -> None:
    s = sub.add_parser("inbox", help="drops that wait until they are on a ticket").add_subparsers(
        dest="sub", required=True
    )
    x = s.add_parser("list", parents=[common], help="what waits in the Inbox, grouped by drop")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--put", action="store_true", help="what was put on tickets")
    g.add_argument("--bin", action="store_true", help="what was deleted (gone after 7 days)")
    g.add_argument("--came", action="store_true", help="what came into spaces, and where it went")
    g.add_argument("--all", action="store_true", help="waiting, put and in the bin")
    x = s.add_parser("drop", parents=[common], help="drop files and words into the Inbox")
    x.add_argument("files", nargs="*", help="files to drop (kept as they are, with their metadata)")
    x.add_argument("--text", default="", help="words that go with the files (or alone)")
    x.add_argument("--stdin", metavar="NAME", help="read one file's bytes from stdin, under this name")
    x.add_argument(
        "--text-stdin", action="store_true", help="read the words from stdin (they stay off the command line)"
    )
    x.add_argument("--ticket", help="the ticket it belongs to (from outside: a proposal only)")
    x.add_argument(
        "--from",
        dest="sender",
        default="",
        help="the name of the outside tool it comes from: never starts work, leaves after 14 days untouched",
    )
    x.add_argument(
        "--source",
        default="",
        choices=["", *inbox_drop.OUTSIDE],
        help="with --from: the kind of outside way in (default tool)",
    )
    x.add_argument("--mail-to", default="", help="a mail: the address or alias it was delivered to")
    x.add_argument("--mail-from", default="", help="a mail: who sent it")
    x.add_argument("--group", default=None, metavar="b_...", help="add to this group (one drop in parts)")
    x = s.add_parser("put", parents=[common], help="put items on a ticket as one note with all their files")
    x.add_argument("items", nargs="+", help="item ids (m_...) or group ids (b_...), then the ticket last")
    x.add_argument(
        "--to-closed",
        action="store_true",
        help="a person only: also onto a closed ticket; it stays closed and no helper starts",
    )
    x = s.add_parser("new", parents=[common], help="make one new ticket from items (a person only)")
    x.add_argument("items", nargs="+", help="item ids (m_...) or group ids (b_...)")
    x.add_argument(
        "--title", default="", help="the new ticket's title (default: the words of the first item)"
    )
    # no help line: listed nowhere while the relay is off (R1.1); the relay skill teaches it
    x = s.add_parser(
        "forward",
        parents=[common],
        help=argparse.SUPPRESS,
        description="Send items to other workspaces with their full words and every file (ORCH-6211).",
    )
    x.add_argument("items", nargs="+", help="item ids (m_...) or group ids (b_...)")
    x.add_argument("--to", action="append", default=[], help="a connected workspace (repeat)")
    x.add_argument("--note", default="", help="one line: why they get it")
    x.add_argument(
        "--context-file",
        help="the whole original as text (a full mail): they may not be able to open the source",
    )
    x.add_argument(
        "--context-stdin", action="store_true", help="read the whole original from stdin (the page does)"
    )
    x.add_argument("--file", action="append", default=[], help="one more file to send along (repeat)")
    x.add_argument("--complete", action="store_true", help="a mail item holds the whole mail already")
    x.add_argument("--delete", action="store_true", help="then move the items to the bin here")
    x.add_argument("--dry-run", action="store_true", help="show what would leave; send nothing")
    x = s.add_parser("space", parents=[common], help="give items to a space (a person only)")
    x.add_argument("items", nargs="+", help="item ids (m_...) or group ids (b_...), then the space last")
    x.add_argument("--always", action="store_true", help="always for this sender, from now on")
    x.add_argument("--out", action="store_true", help="take the items out of their space (no space named)")
    x = s.add_parser("through", parents=[common], help="let blocked items through (a person only)")
    x.add_argument("items", nargs="+", help="item ids (m_...) or group ids (b_...)")
    x = s.add_parser("gatekeeper", parents=[common], help="turn the Gatekeeper on or off (a person only)")
    x.add_argument("state", choices=["on", "off"])
    x = s.add_parser("level", parents=[common], help="what a space may do by itself (a person only)")
    x.add_argument("space", help="a space's name or id")
    x.add_argument("value", choices=["suggest", "sort", "start"])
    x = s.add_parser("rules", parents=[common], help="the senders that always go to a space")
    x.add_argument(
        "--always", nargs=2, metavar=("ITEM", "SPACE"), help="always for the sender of this item (a person)"
    )
    x.add_argument("--not-always", metavar="ITEM", help="take that back for the sender of this item")
    x.add_argument("--forget", nargs=2, metavar=("SOURCE", "SENDER"), help="drop one rule (a person only)")
    x.add_argument(
        "--address",
        nargs=2,
        metavar=("ADDRESS", "SPACE"),
        help="mail to one of your addresses always goes to this space (a person)",
    )
    x.add_argument("--forget-address", metavar="ADDRESS", help="drop the rule for one of your mail addresses")
    x.add_argument(
        "--sender", default="", help="with --address or --forget-address: only what this sender sends there"
    )
    x.add_argument(
        "--only-sender",
        action="store_true",
        help="with --always or --not-always, for a mail: only from its sender to this address",
    )
    x = s.add_parser("delete", parents=[common], help="move items to the bin (gone after 7 days)")
    x.add_argument("items", nargs="+", help="item ids (m_...) or group ids (b_...)")
    x = s.add_parser("restore", parents=[common], help="take items out of the bin again (Undo of delete)")
    x.add_argument("items", nargs="+", help="item ids (m_...)")
    x = s.add_parser("back", parents=[common], help="take put items back into the Inbox (Undo of a put)")
    x.add_argument("items", nargs="+", help="item ids (m_...) or group ids (b_...)")
    x = s.add_parser(
        "sort", parents=[common], help="put on the proposed ticket by itself, per source (a person only)"
    )
    x.add_argument(
        "words",
        nargs="+",
        metavar="SOURCE|on|off",
        help="one or more sources as Settings > Inbox names them, then on or off",
    )
    x.add_argument(
        "--sure",
        type=int,
        default=None,
        help="how sure orch must be, 50 to 100 (default 80); not for mail, webhook, tool",
    )


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def _read(path: str) -> tuple[str, bytes]:
    p = Path(path)
    shown = path if len(path) <= 200 else path[:200] + "..."
    try:
        if not p.is_file():
            raise Refused(f"No file {shown}.")
        if p.stat().st_size > inbox_drop.FILE_MAX:
            raise Refused(f"{p.name} is over 25 MB. Choose a smaller file.")
        return p.name, p.read_bytes()
    except OSError as e:  # ORCH-5048: a name too long for a file, or a file this account may not read
        why = e.strerror or "not readable"
        raise Refused(f"Could not read {shown} ({why}). Give a file you can open.") from None


def dispatch(args, root: Path) -> bool:
    if args.cmd != "inbox":
        return False
    who = tickets.acting_by(args)
    if args.sub == "list":
        view = "put" if args.put else "bin" if args.bin else "all" if args.all else "waiting"
        view = "came" if args.came else view
        d = inbox_drop.listing(root, view)
        if not who.startswith("human:"):
            d = inbox_drop.hide_blocked(d)
        _out(args, d, inbox_drop.text_list(d))
    elif args.sub == "drop":
        files = [_read(f) for f in args.files]
        text = args.text
        if args.text_stdin:  # ORCH-4172 L1: words that may hold a secret never sit in the process list
            if args.stdin or text:
                raise Refused("--text-stdin goes alone: not with --stdin or --text.")
            raw = sys.stdin.buffer.read(inbox_drop.FILE_MAX + 1)
            if len(raw) > inbox_drop.FILE_MAX:
                raise Refused("The words are over 25 MB. Make them shorter.")
            macheld.refuse_if_held(root, raw, "stdin")  # mac.md §2.1: the words show in the phone's Inbox
            text = raw.decode("utf-8", "replace")
        if args.stdin:
            raw = sys.stdin.buffer.read(inbox_drop.FILE_MAX + 1)
            if len(raw) > inbox_drop.FILE_MAX:
                raise Refused(f"{args.stdin} is over 25 MB. Choose a smaller file.")
            files.append((args.stdin, raw))
        if args.source and not args.sender:
            raise Refused("--source goes with --from <name>.")
        source = (args.source or "tool") if args.sender else "computer"
        ticket = tickets.resolve_cli(root, args.ticket, json_output=args.json) if args.ticket else None
        r = inbox_drop.drop(
            root,
            files,
            text=text,
            source=source,
            frm=args.sender,
            mail_to=args.mail_to,
            mail_from=args.mail_from,
            batch=args.group,
            ticket=ticket,
            by=who,
        )
        _out(args, r, inbox_drop.text_drop(r))
    elif args.sub == "put":
        if len(args.items) < 2:
            raise Refused("Name the items and then the ticket: orch inbox put <item> ... <ticket>")
        *items, ref = args.items
        tid = tickets.resolve_cli(root, ref, json_output=args.json)
        how = "person" if who.startswith("human:") else "agent"
        r = inbox_drop.put(root, items, tid, how=how, by=who, to_closed=args.to_closed)
        _out(args, r, inbox_drop.text_put(r))
    elif args.sub == "new":
        from orch import inbox_start

        sid = None if who.startswith("human:") else inbox_start.for_lead(root, args.items)
        if sid:  # ORCH-6224: only what its space handed to this lead helper
            r = inbox_start.new_by_lead(root, sid, args.items, args.title)
        else:
            r = inbox_drop.new(root, args.items, title=args.title, by=who)
        _out(args, r, inbox_drop.text_put(r))
    elif args.sub == "forward":
        from orch import inbox_forward

        context = ""
        if args.context_file:
            name, raw = _read(args.context_file)
            macheld.refuse_if_held(root, raw, name)  # here: inside the document it is no longer known
            if len(raw) > inbox_forward.CONTEXT_MAX:
                raise Refused("The context is over 2 MB. Send it with --file instead.")
            context = raw.decode("utf-8", "replace")
        if args.context_stdin:
            raw = sys.stdin.buffer.read(inbox_forward.CONTEXT_MAX + 1)
            macheld.refuse_if_held(root, raw, "stdin")
            if len(raw) > inbox_forward.CONTEXT_MAX:
                raise Refused("The context is over 2 MB. Send it with --file instead.")
            context = raw.decode("utf-8", "replace")
        r = inbox_forward.forward(
            root,
            args.items,
            args.to,
            note=args.note,
            context=context,
            extra=[_read(f) for f in args.file],
            complete=args.complete,
            delete=args.delete,
            dry_run=args.dry_run,
            by=who,
        )
        _out(args, r, inbox_forward.text(r))
        if any(t["state"] == "failed" for t in r["targets"]):
            raise Refused("Not every workspace got it. Run the same command again for the rest.")
    elif args.sub in ("space", "through", "gatekeeper", "level", "rules"):
        _spaces(args, root, who)
    elif args.sub == "delete":
        r = inbox_drop.delete(root, args.items, by=who)
        n = len(r["deleted"])
        _out(
            args,
            r,
            f"Moved {n} item{'s' if n != 1 else ''} to the bin (gone after {inbox_drop.BIN_DAYS} days). "
            f"Undo: orch inbox restore {' '.join(r['deleted'])}",
        )
    elif args.sub == "restore":
        r = inbox_drop.restore(root, args.items, by=who)
        n = len(r["restored"])
        _out(args, r, f"{n} item{'s' if n != 1 else ''} back in the Inbox.")
    elif args.sub == "back":
        r = inbox_drop.back_to_inbox(root, args.items, by=who)
        n = len(r["back"])
        kept = r["files_kept"]
        still = f" Still on the ticket (used there or changed since): {', '.join(kept)}." if kept else ""
        _out(args, r, f"{n} item{'s' if n != 1 else ''} back in the Inbox, waiting.{still}")
    elif args.sub == "sort":
        *sources, word = args.words
        if word not in ("on", "off") or not sources:
            raise Refused("Name the sources, then on or off: orch inbox sort workspace on --sure 80")
        r = inbox_drop.set_sort(root, sources, word == "on", args.sure, by=who)
        state = "on" if r["on"] else "off"
        names = ", ".join(r["sources"])
        when = [f"when at least {r['sure']}% sure"] if set(r["sources"]) - set(inbox_drop.CODE_ONLY) else []
        if codes := [x for x in r["sources"] if x in inbox_drop.CODE_ONLY]:
            when.append("only a clear booking code" + (f" for {', '.join(codes)}" if when else ""))
        text = f"Put by itself for {names}: {state}, {'; '.join(when)}."
        if r["on"] and r["outside"]:
            text += "\n" + inbox_drop.OUTSIDE_NOTE
        _out(args, r, text)
    return True


def _rule_words(r: dict) -> str:
    if not r.get("to"):
        return r["from"]
    return f"to {r['to']}" + (f" from {r['sender']}" if r.get("sender") else "")


def _spaces(args, root: Path, who: str) -> None:
    """ORCH-6223: the Gatekeeper and spaces as a target."""
    from orch import config, inbox_keeper, inbox_space, spaces

    if args.sub == "space":
        items = list(args.items)
        ref = None if args.out else items.pop()
        if not items:
            raise Refused("Name the items and then the space: orch inbox space <item> ... <space>")
        r = inbox_space.assign(root, items, ref, by=who, always=args.always)
        n = len(r["items"])
        text = f"{n} item{'s' if n != 1 else ''} " + (
            f"given to {r['name']}." if ref else "out of the space."
        )
        if r["rules"]:
            to = [x["to"] for x in r["rules"] if x.get("to")]
            text += (
                f" Always for mail to {', '.join(to)} from now on."
                if to
                else " Always for this sender from now on."
            )
    elif args.sub == "through":
        r = inbox_keeper.let_through(root, args.items, by=who)
        n = len(r["let_through"])
        text = f"{n} item{'s' if n != 1 else ''} let through."
    elif args.sub == "gatekeeper":
        r = {"gatekeeper": inbox_space.set_gatekeeper(root, args.state == "on", by=who)["gatekeeper"]}
        text = f"Gatekeeper {args.state}."
    elif args.sub == "level":
        r = inbox_space.set_level(root, args.space, args.value, by=who)
        text = f"{r['name']}: {r['level']}."
        if r["level"] == "start":
            if not inbox_space.settings(root)["gatekeeper"]:
                text += (
                    " While the Gatekeeper is off nothing from outside starts one: orch inbox gatekeeper on"
                )
            if not config.dispatcher_on(root):
                text += " No helper starts while Start tickets by themselves is off."
    else:
        if args.sender and not (args.address or args.forget_address):
            raise Refused("--sender goes with --address or --forget-address.")
        if args.only_sender and not (args.always or args.not_always):
            raise Refused("--only-sender goes with --always or --not-always.")
        if args.always:
            inbox_space.rule_from(root, args.always[0], args.always[1], only_sender=args.only_sender, by=who)
        if args.not_always:
            inbox_space.rule_from(root, args.not_always, None, only_sender=args.only_sender, by=who)
        if args.forget:
            inbox_space.set_rule(root, args.forget[0], args.forget[1], None, by=who)
        if args.address:
            to, ref = args.address
            inbox_space.set_rule(root, "mail", "", ref, to=to, sender=args.sender, by=who)
        if args.forget_address:
            inbox_space.set_rule(root, "mail", "", None, to=args.forget_address, sender=args.sender, by=who)
        names = {s["id"]: s["name"] for s in spaces.list_all(root)}
        r = {"rules": inbox_space.settings(root)["rules"]}
        text = (
            "\n".join(
                f"{x['source']} {_rule_words(x)} -> {names.get(x['space'], x['space'])}" for x in r["rules"]
            )
            or "No rules yet."
        )
    _out(args, r, text)
