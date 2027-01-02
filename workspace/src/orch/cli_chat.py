"""`orch chat status|days|day|say|sorted|sort|guess|put|daily|points`: the Chat of this workspace.

Contracts: chat-groups.md section 1; local-files.md "Sorted" for sorted, sort, guess, put, daily and points.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from orch import (
    chat,
    history,
    inbox_chat,
    inbox_daily,
    inbox_place,
    inbox_points,
    inbox_sorted,
    inbox_suggest,
    macheld,
    nextstep,
    runs_live,
    ticketchats,
    tickets,
)
from orch.errors import Refused


def add_parsers(sub, common) -> None:
    s = sub.add_parser("chat", help="the Chat with your phones").add_subparsers(dest="sub", required=True)
    s.add_parser("status", parents=[common], help="today's texts, the activity strip, past days")
    s.add_parser("id", parents=[common], help="the Chat ticket (for the automation host)")
    s.add_parser("days", parents=[common], help="History: the days that have texts, newest first")
    x = s.add_parser("day", parents=[common], help="one past or present day, read only")
    x.add_argument("day", help="YYYY-MM-DD")
    x = s.add_parser("say", parents=[common], help="a person writes in Chat from the dashboard")
    x.add_argument("text", nargs="?", default="", help="the words (may be empty when --file is given)")
    x.add_argument("--new", action="store_true", help="start a new conversation")
    x.add_argument("--chat", help="write in this chat (its id, from orch chat chats)")
    x.add_argument(
        "--id", dest="mid", help="the message's own id (m_ and 16 letters): a second send is kept once"
    )
    x.add_argument("--ticket", help="write in this ticket's chat (and tell its helper)")
    x.add_argument("--name", help="the name the person typed (shown as typed, not signed in)")
    x.add_argument(
        "--work", action="store_true", help="with --ticket: a finished or closed ticket starts again with it"
    )
    x.add_argument(
        "--file",
        action="append",
        default=[],
        metavar="NAME",
        help="a file already attached to the Chat ticket that goes with the message (repeat)",
    )
    x.add_argument(
        "--mention",
        action="append",
        default=[],
        metavar="KIND:ID",
        help="a pick from the @ list (ticket, space, workspace, person, helper), repeat",
    )
    x.add_argument("--on", metavar="KIND:ID", help="a new chat works on this ticket (or its key) or space")
    x.add_argument(
        "--anyway", action="store_true", help="with --on: someone else's ticket, the person said yes"
    )
    x.add_argument("--model", help="a new chat answers on: auto, fast, best, haiku, sonnet or opus")
    x.add_argument("--fresh", metavar="CHAT", help="with --new: a fresh chat started from this chat")
    x.add_argument(
        "--talk", action="store_true", help="with --ticket: a finished or closed ticket stays as it is"
    )
    x = s.add_parser(
        "start", parents=[common], help="the person starts a finished ticket again with a message in its chat"
    )
    x.add_argument("ticket")
    x.add_argument("id", help="the message's id (m_...)")
    x = s.add_parser(
        "unstart",
        parents=[common],
        help="the person undoes the start their message in a finished ticket made",
    )
    x.add_argument("ticket")
    x.add_argument("id", help="the message's id (m_...)")
    x = s.add_parser("reply", parents=[common], help="the helper answers in Chat (with or without a phone)")
    x.add_argument("text", nargs="?")
    x.add_argument(
        "--said", action="store_true", help="the answer is what you just wrote as your message (Chat helper)"
    )
    x.add_argument("--ticket", help="the Chat ticket, or a ticket whose chat you answer")
    x.add_argument("--reply-to")
    x.add_argument("--ref", action="append", default=[], metavar="KIND:VALUE")
    x.add_argument(
        "--summary",
        metavar="LINE",
        help="with a long answer: one short line that says it (shown first; the answer opens in full)",
    )
    x.add_argument(
        "--follow",
        action="append",
        default=[],
        metavar="QUESTION",
        help="a short follow-up question (up to 3)",
    )
    x.add_argument("--about", help="with --ref proposal: what the ticket is about and why")
    x.add_argument("--done-when", help="with --ref proposal: what is true when it is done")
    x.add_argument(
        "--step", action="append", default=[], help="with --ref proposal: one step (repeat, up to 8)"
    )
    x = s.add_parser(
        "keep",
        parents=[common],
        help="keep a password or key you made (on stdin) for a card in Chat:"
        " orch chat reply ... --ref connection:<id>",
    )
    x.add_argument("title", help="what it is, e.g. Remote screen for the test machine")
    x.add_argument("--kind", choices=("screen", "login", "key"), default="login", help="the card's picture")
    x.add_argument(
        "--row",
        action="append",
        default=[],
        metavar="LABEL=VALUE",
        help="a shown row, e.g. User=demo (up to 4)",
    )
    x.add_argument("--secret-label", help="the hidden row's name (default: Password; Key for --kind key)")
    x.add_argument("--until", help="when it stops working: 18:00 today, or 2026-12-21T09:00")
    x.add_argument("--used-by", help="who uses it, e.g. Helper · ORCH-612")
    x = s.add_parser(
        "kept",
        parents=[common],
        help="a kept card: end (the helper closed it); show, copy, delete, undo (the person)",
    )
    x.add_argument("id", help="the card's id (ck_...)")
    x.add_argument("action", choices=("end", "show", "copy", "delete", "undo"))
    x = s.add_parser("chats", parents=[common], help="the list of chats, newest first")
    x = s.add_parser(
        "pick", parents=[common], help="the @ list: tickets, spaces, workspaces, people, helpers"
    )
    x.add_argument("q", nargs="?", default="", help="words to search for")
    x.add_argument(
        "--for", dest="purpose", choices=("at", "work"), default="at", help="work: tickets and spaces"
    )
    x = s.add_parser("on", parents=[common], help="a chat works on a ticket or a space (--leave: on nothing)")
    x.add_argument("chat")
    x.add_argument("target", nargs="?", help="ticket key or id, or space:<id>")
    x.add_argument("--leave", action="store_true", help="the chat works on nothing again")
    x.add_argument("--anyway", action="store_true", help="someone else's ticket: the person said yes")
    x = s.add_parser("model", parents=[common], help="the model a chat answers on")
    x.add_argument("chat")
    x.add_argument("model", choices=("auto", "fast", "best", "haiku", "sonnet", "opus"))
    x = s.add_parser("meter", parents=[common], help="the Chat helper's memory, fast replies and cost")
    x = s.add_parser("show", parents=[common], help="one chat's messages")
    x.add_argument("chat")
    x = s.add_parser("name", parents=[common], help="rename a chat (empty: its first words again)")
    x.add_argument("chat")
    x.add_argument("title", nargs="?", default="")
    x = s.add_parser("pin", parents=[common], help="pin a chat on top of the list")
    x.add_argument("chat")
    x.add_argument("--off", action="store_true", help="unpin it")
    x = s.add_parser("delete", parents=[common], help="take a chat off the list (Undo: --undo)")
    x.add_argument("chat")
    x.add_argument("--undo", action="store_true", help="put it back")
    x = s.add_parser("seen", parents=[common], help="mark a chat as read")
    x.add_argument("chat")
    x = s.add_parser("rate", parents=[common], help="Good or Not good on an answer")
    x.add_argument("message_id")
    x.add_argument("value", choices=("good", "bad", "none"))
    x = s.add_parser("again", parents=[common], help="ask the helper to try an answer again")
    x.add_argument("message_id")
    x = s.add_parser("card", parents=[common], help="what a ticket made from a chat would say")
    x.add_argument("chat")
    x = s.add_parser("make", parents=[common], help="make a chat a ticket, a space or an epic")
    x.add_argument("chat")
    x.add_argument("--kind", choices=("ticket", "space", "epic"), default="ticket")
    x.add_argument("--title")
    x.add_argument("--step", action="append", default=[], help="a ticket inside the epic (repeat)")
    x = s.add_parser("unmake", parents=[common], help="undo making a ticket from a chat")
    x.add_argument("chat")
    x = s.add_parser("make-ticket", parents=[common], help="make a ticket from a Chat proposal")
    x.add_argument("message_id")
    x.add_argument("--title")
    x = s.add_parser("list", parents=[common], help="ticket chats: chat lines or an open question")
    x.add_argument("--reader", help="whose unread count (default: you)")
    x = s.add_parser("read", parents=[common], help="mark a ticket chat as read up to now")
    x.add_argument("id", help="a ticket, or a workspace (ws_...) for the conversation with it")
    x.add_argument("--reader", help="who read it (default: you)")
    x = s.add_parser("sorted", parents=[common], help="what came in, where it went and why (search)")
    x.add_argument("words", nargs="?", default="", help="words to find (summary, sender, ticket, file name)")
    x.add_argument("--from", dest="sender", default="", help="only from this sender (id or part of its name)")
    x.add_argument("--ticket", default="", help="only what went to this ticket (key or id; chat for Chat)")
    x.add_argument("--source", default="", choices=["", *inbox_sorted.SOURCES], help="only from this source")
    x.add_argument("--since", default="", metavar="YYYY-MM-DD", help="only what came in on or after this day")
    x.add_argument("--limit", type=int, default=20, help="at most this many (default 20; 0 = all)")
    x = s.add_parser("sort", parents=[common], help="guess the ticket for items orch could not place")
    x.add_argument("--max", type=int, default=inbox_suggest.PASS_MAX, help="at most this many guesses now")
    x.add_argument("--spaces", action="store_true", help="only what waits for the Gatekeeper or a space")
    x = s.add_parser("guess", parents=[common], help="say whether a guess was right or wrong")
    x.add_argument("id", help="the item's id (the last part of its line in orch chat sorted)")
    x.add_argument("verdict", choices=("right", "wrong"))
    x = s.add_parser("put", parents=[common], help="put an item from orch chat sorted on a ticket")
    x.add_argument("id", help="the item's id (the last part of its line in orch chat sorted)")
    x.add_argument("ticket", help="the ticket's key or id")
    x = s.add_parser(
        "move", parents=[common], help="move an item that came in to another ticket (Undo: move it back)"
    )
    x.add_argument("id", help="the item's id (the last part of its line in orch chat sorted)")
    x.add_argument("to", help="a ticket's key or id, chat (keep it in Chat) or new (a new ticket)")
    x.add_argument(
        "--title", default="", help="with new: the new ticket's title (default: the item's summary)"
    )
    x = s.add_parser(
        "points", parents=[common], help="split a call transcript into points, each to its ticket"
    )
    x.add_argument(
        "file", help='a JSON file: {"id", "title", "transcript": [{"who", "at", "text"}], "link"?}'
    )
    x = s.add_parser(
        "daily", parents=[common], help="the daily card: what came in, where it went, the guesses"
    )
    x.add_argument("--day", default="", metavar="YYYY-MM-DD", help="this day (default: today so far)")
    x.add_argument("--post", action="store_true", help="write yesterday's card in Chat, once (automation)")
    _add_dm_parsers(s, common)


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def dispatch(args, root: Path) -> bool:
    if args.cmd != "chat":
        return False
    if args.sub == "status":
        d = chat.status(root, by=getattr(args, "by", None))
        a = d["activity"]
        _out(args, d, f"{d['helper']}: {len(d['messages'])} texts today, {a['phone_today']} from your phone.")
    elif args.sub == "id":
        d = chat.chat_id(root)
        _out(args, d, d["ticket"] or "No Chat yet.")
    elif args.sub == "days":
        d = chat.days(root)
        _out(args, d, "\n".join(f"{x['day']}  {x['count']}  {x['last']}" for x in d) or "No earlier days.")
    elif args.sub == "day":
        d = chat.read_day(root, args.day)
        _out(args, d, "\n".join(f"{m['by']}: {m['text']}" for m in d["messages"]) or "Nothing on that day.")
    elif args.sub == "list":
        d = ticketchats.chats(root, args.reader)
        _out(args, d, "\n".join(_chat_row(r) for r in d) or "No ticket chats yet.")
    elif args.sub == "read":
        if chat._DM_WS.fullmatch(args.id or ""):  # the conversation with a workspace (a person's own mark)
            d = chat.dm_mark_read(root, args.id, getattr(args, "by", None))
            _out(args, d, f"{_ws_name(root, args.id)}: read.")
            return True
        tid = tickets.resolve_cli(root, args.id, json_output=args.json)
        d = ticketchats.mark_read(root, tid, args.reader)
        _out(args, d, f"{d['key']}: read.")
    elif args.sub == "sorted":
        _sorted(args, root)
    elif args.sub == "sort":
        if args.max < 1:
            raise Refused("--max is a count: 1 or more.")
        from orch import inbox_space

        # ORCH-6223: first the Gatekeeper and the spaces, so the guess below leaves their items alone
        spaced = inbox_space.run(root, args.max)
        if args.spaces:
            _out(args, {"spaces": spaced}, inbox_space.text(spaced) or "Nothing waits for a space.")
            return
        r = inbox_suggest.run(root, args.max)
        said = [x for x in (inbox_space.text(spaced), inbox_suggest.text(r)) if x]
        _out(args, {**r, "spaces": spaced}, "\n".join(said))
    elif args.sub == "guess":
        who = tickets.acting_by(args)
        if not who.startswith("human:"):  # the count tells the owner whether guessing is safe: theirs alone
            raise Refused("Only a person checks a guess: orch chat guess in their own terminal.")
        inbox_sorted.mark(root, args.id, args.verdict == "right", by=who)
        c = inbox_sorted.guess_counts(inbox_sorted.items(root))
        _out(args, {"id": args.id, "right": args.verdict == "right", "guesses": c}, _counts_line(c))
    elif args.sub == "put":
        # ORCH-3061: a person's put may start the helper (within today's rules); a helper's only notes
        who = tickets.acting_by(args)
        how = "person" if who.startswith("human:") else "agent"
        r = inbox_place.put(
            root, args.id, tickets.resolve_cli(root, args.ticket, json_output=args.json), how=how, by=who
        )
        _out(args, r, inbox_place.text(r))
    elif args.sub == "move":
        # ORCH-3060: Move and Undo under an item in Chat, and the answers of its "Where does this go?" card
        who = tickets.acting_by(args)
        to = (
            args.to
            if args.to in ("chat", "new")
            else tickets.resolve_cli(root, args.to, json_output=args.json)
        )
        if args.title and args.to != "new":
            raise Refused("--title goes with new.")
        r = inbox_chat.move(root, args.id, to, by=who, title=args.title)
        _out(args, r, inbox_chat.text(r))
    elif args.sub == "points":
        # ORCH-3062: any tool hands a call in; suggest only unless a person put "call" in workflow.sort_on
        try:
            data = Path(args.file).read_bytes()
            macheld.refuse_if_held(root, data, "The call")  # mac.md §2.1: its card goes to the phone
            raw = json.loads(data.decode("utf-8"))
        except FileNotFoundError:
            raise Refused(f"There is no file {args.file}. Check the name and try again.") from None
        except OSError:
            raise Refused(f"orch cannot open {args.file}. Check that it is a file you may read.") from None
        except ValueError as e:  # the place in the file helps whoever wrote it
            raise Refused(f"{args.file} is not valid JSON ({e}). Correct it and try again.") from None
        r = inbox_points.take(root, raw)
        _out(args, r, inbox_points.text(r))
    elif args.sub == "daily":
        # ORCH-3063: the daily card. --post writes yesterday's once in Chat (the automation's inbox pass)
        if args.post:
            if args.day:
                raise Refused("--post writes yesterday's card; leave out --day.")
            r = inbox_daily.post(root)
            if r["posted"]:
                text = f"Wrote the card for {r['day']} in Chat."
            else:
                text = f"No card for {r['day']}: {r['why']}."
            _out(args, r, text)
            return True
        if args.day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.day):
            raise Refused(f"'{args.day}' is not a day. Use e.g. --day 2026-12-05.")
        c = inbox_daily.card(root, args.day or chat.day_key(root))
        # the card in Chat ends with its next step; here the command line adds that line itself (ORCH-6531)
        _out(args, c, inbox_daily.text(c).removesuffix(f"\nNext: {c['next']}"))
    elif args.sub == "keep":
        # ORCH-4590: the value on stdin only, never an argument (a list of running programs shows those)
        import sys

        from orch import chatkeys, term

        if term.is_terminal(sys.stdin):
            raise Refused("Give the password or key on stdin, e.g. printf '%s' \"$PW\" | orch chat keep ...")
        value = sys.stdin.read(chatkeys.VALUE_MAX + 2)
        who = tickets.acting_by(args)
        r = chatkeys.keep(
            root, args.title, value, args.kind, args.row, args.secret_label, args.until, args.used_by, by=who
        )
        _out(args, r, f'Kept. Put the card in your answer: orch chat reply "<text>" --ref {r["ref"]}')
    elif args.sub == "kept":
        from orch import chatkeys, renew

        who = tickets.acting_by(args)
        if args.action == "end":
            r = chatkeys.end(root, args.id, who)
            _out(args, r, "Ended: the value is gone from the key store.")
        elif args.action in ("show", "copy"):
            if not args.json:  # the dashboard reads JSON; a terminal never gets the value printed
                raise Refused("Show and Copy are in the dashboard's Chat.")
            renew.person_only(root, who)  # the signed-in dashboard session's grant only; never a helper
            value = chatkeys.reveal(root, args.id, args.action, who)
            print(json.dumps({"id": args.id, "value": value}))
        else:
            renew.person_only(root, who)
            r = chatkeys.delete(root, args.id, who, undo=args.action == "undo")
            _out(
                args,
                r,
                "Put back."
                if args.action == "undo"
                else "Deleted from the key store. Undo is on its card in Chat for one minute.",
            )
    elif args.sub == "make-ticket":
        # the phone path calls chat.make_ticket in this process with the relay-authenticated sender instead
        # (relay._apply_proposal_answer).
        who = tickets.acting_by(args)
        r = chat.make_ticket(root, args.message_id, args.title, who)
        _out(args, r, r["key"])
    elif args.sub == "reply":
        # ORCH-2551: a helper in an orch run whose tool orch does not know is still the helper (R1.5): this
        # is the one way to answer in Chat, so it must work for any agent command
        if not tickets.helper_tool():
            raise Refused("Only the helper answers with this. Write in Chat from the dashboard.")
        refs = [
            {
                "kind": k,
                {"ticket": "key", "reference": "url", "proposal": "title", "connection": "id"}.get(
                    k, "path"
                ): v,
            }
            for k, _, v in (r.partition(":") for r in args.ref)
        ]
        card = {"about": args.about, "done_when": args.done_when, "steps": args.step}
        if any(card.values()):
            props = [r for r in refs if r["kind"] == "proposal"]
            if not props:
                raise Refused("--about, --done-when and --step go with --ref proposal:<title>.")
            props[0].update({k: v for k, v in card.items() if v})
        gid = tickets.general_id(root)
        if args.said == (args.text is not None):
            raise Refused(
                'Give the answer, or --said for the words you just wrote: orch chat reply "<answer>"'
            )
        if args.said and gid and tickets.resolve(root, args.ticket or gid) == gid:
            from orch import livewords

            args.text, args.reply_to = livewords.take(root, gid, os.environ.get("ORCH_RUN"), args.reply_to)
        if not args.text:
            raise Refused(
                'orch has no new words of yours for that message. Give them: orch chat reply "<answer>"'
            )
        if args.ticket and tickets.resolve(root, args.ticket) != gid:
            if args.reply_to or refs:
                raise Refused("A ticket chat answer is plain text: no --reply-to or --ref.")
            r = chat.reply_ticket(root, args.ticket, args.text, args.summary)
            _out(args, r, f"Saved in the chat of {r['key']}.")
            return True
        r = chat.reply(
            root, args.text, args.ticket or gid or "", args.reply_to, refs, args.summary, args.follow
        )
        _out(args, r, "Sent." if r["sent"] else "Saved in the chat.")
    elif args.sub == "start":
        from orch import again

        r = again.start(root, args.ticket, "", tickets.acting_by(args), line=args.id)
        _out(args, r, f"The work on {r['key']} starts again. " + runs_live.send_text(r["send"], r["key"]))
    elif args.sub == "unstart":
        from orch import again

        r = again.undo(root, args.ticket, args.id, tickets.acting_by(args))
        _out(args, r, f"Taken back. {r['key']} is {tickets.STATUS_WORDS[r['status']]} again.")
    elif args.sub == "say":
        who = tickets.acting_by(args)
        if not who.startswith("human:"):
            raise Refused(
                "Only a person writes as themselves in Chat. Use: orch chat reply ... --ticket <chat>."
            )
        if args.ticket:
            if args.new:
                raise Refused("--new is for the workspace Chat, not a ticket chat.")
            if args.file:
                raise Refused("--file is for the workspace Chat; add files on the ticket page.")
            from orch import again

            if args.work and args.talk:
                raise Refused("--work starts the ticket again, --talk does not: use one of them.")
            say = again.start if args.work else again.talk if args.talk else chat.say_ticket
            r = say(root, args.ticket, args.text, who, args.name)
            s = r.get("send")
            _out(
                args,
                r,
                f"Saved in the chat of {r['key']}. "
                + (runs_live.send_text(s, r["key"]) if s else "Nothing starts."),
            )
            return True
        if args.name or args.work or args.talk:
            raise Refused(
                f"{'--name' if args.name else '--work' if args.work else '--talk'} goes with --ticket."
            )
        if args.anyway and not args.on:
            raise Refused("--anyway goes with --on.")
        r = chat.say(
            root,
            args.text,
            who,
            new=args.new,
            files=args.file,
            chat=args.chat,
            mid=args.mid,
            mentions=[_kind_id(root, m) for m in args.mention],
            on={**_kind_id(root, args.on), "anyway": args.anyway} if args.on else None,
            model=args.model,
            fresh=args.fresh,
        )
        _out(
            args, r, "Sent." if r["sent"] else "Saved. It reaches your phone once the workspace is connected."
        )
    elif args.sub in CHAT_LIST_SUBS:
        _dispatch_chats(args, root)
    else:
        return _dispatch_dm(args, root)
    return True


CHAT_LIST_SUBS = (
    "chats",
    "show",
    "name",
    "pin",
    "delete",
    "seen",
    "rate",
    "again",
    "card",
    "make",
    "unmake",
    "pick",
    "on",
    "model",
    "meter",
)


def _kind_id(root: Path, value: str) -> dict:
    """KIND:ID from the command line ({kind, id}); a bare key or id is a ticket; a key becomes its id."""
    kind, sep, ref = str(value or "").partition(":")
    if not sep:
        kind, ref = "ticket", kind
    return {"kind": kind, "id": tickets.resolve(root, ref) if kind == "ticket" else ref}


def _dispatch_work(args, root: Path, who: str | None) -> None:
    """ORCH-4588: the @ list, a chat on a ticket, a chat's model, the helper's memory."""
    from orch import chatlist, chatmeter, chatpick

    s = args.sub
    if s == "pick":
        d = chatpick.candidates(root, args.q, args.purpose, who)
        lines = [f"{g['name']}: " + ", ".join(i["label"] for i in g["items"]) for g in d["groups"]]
        _out(args, d, "\n".join(lines) or "Nothing found.")
    elif s == "on":
        if args.leave == bool(args.target):
            raise Refused("Name a ticket (or space:<id>), or --leave.")
        if args.leave:
            d = chatlist.work_on(root, args.chat, None, None, by=who)
            _out(args, d, "Back to a free chat.")
            return
        kind, ref = ("space", args.target[6:]) if args.target.startswith("space:") else ("ticket", "")
        if kind == "ticket":
            ref = tickets.resolve(root, args.target)
        d = chatlist.work_on(root, args.chat, kind, ref, args.anyway, who)
        _out(args, d, f"Now working on {d['on']['label']}.")
    elif s == "model":
        d = chatlist.set_model(root, args.chat, args.model, who)
        _out(args, d, f"This chat answers on {args.model}.")
    else:
        d = chatmeter.reading(root)
        _out(args, d, f"Memory {d['pct']}% full." if d else "Nothing to show yet.")


def _dispatch_chats(args, root: Path) -> None:
    """The list of chats (ORCH-4585): what the Chat page does to a chat."""
    from orch import chatlist

    who = tickets.acting_by(args) if args.sub not in ("chats", "show", "card", "meter") else None
    s = args.sub
    if s in ("pick", "on", "model", "meter"):
        _dispatch_work(args, root, who)
    elif s == "chats":
        d = chatlist.chats(root, by=getattr(args, "by", None))
        _out(
            args,
            d,
            "\n".join(f"{'* ' if c['pinned'] else ''}{c['title']}  ({c['id']})" for c in d)
            or "No chats yet.",
        )
    elif s == "show":
        d = chatlist.messages(root, args.chat, getattr(args, "by", None))
        _out(args, d, "\n".join(f"{m['by']}: {m.get('text', '')}" for m in d["messages"]))
    elif s == "name":
        d = chatlist.rename(root, args.chat, args.title, who)
        _out(
            args,
            d,
            f"Renamed to {d['title']}." if d["title"] else "The chat is named by its first words again.",
        )
    elif s == "pin":
        d = chatlist.pin(root, args.chat, not args.off, who)
        _out(args, d, "Pinned." if d["pinned"] else "Unpinned.")
    elif s == "delete":
        d = chatlist.delete(root, args.chat, args.undo, who)
        _out(args, d, "Chat deleted." if d["deleted"] else "Chat is back.")
    elif s == "seen":
        _out(args, chatlist.seen(root, args.chat, who), "Marked as read.")
    elif s == "rate":
        d = chatlist.feedback(root, args.message_id, args.value, who)
        _out(args, d, "Thanks, noted." if d["feedback"] else "Taken back.")
    elif s == "again":
        _out(args, chatlist.again(root, args.message_id, who), "Asked the helper to try again.")
    elif s == "card":
        d = chatlist.proposal(root, args.chat)
        _out(args, d, d["title"])
    elif s == "make":
        d = chatlist.make(root, args.chat, args.kind, args.title, args.step, who)
        _out(args, d, f"{d['key']} made.")
    elif s == "unmake":
        _out(args, chatlist.unmake(root, args.chat, who), "Undone.")


def _sorted(args, root: Path) -> None:
    """ORCH-3058: search the one stored list of what came in (inbox_sorted)."""
    if args.since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.since):
        raise Refused(f"'{args.since}' is not a day. Use e.g. --since 2026-12-01.")
    if args.limit < 0:
        raise Refused("--limit is a count: 0 for all, or a number like 20.")
    found = inbox_sorted.search(
        root,
        args.words,
        sender=args.sender,
        ticket=args.ticket,
        source=args.source,
        since=args.since,
        limit=args.limit or None,
    )
    if not tickets.acting_by(args).startswith("human:"):
        from orch import inbox_keeper

        found = inbox_keeper.for_helper(root, found)  # ORCH-6223: nothing an unchecked item says
    filtered = any((args.words, args.sender, args.ticket, args.source, args.since))
    if found:
        text = "\n".join(inbox_sorted.line(e) for e in found)
        c = inbox_sorted.guess_counts(inbox_sorted.items(root))
        if any(c.values()):
            text = _counts_line(c) + "\n" + text
        if args.limit and len(found) == args.limit:
            text += f"\nShowing the newest {args.limit}. All of them: orch chat sorted --limit 0"
    elif filtered:
        text = "Nothing came in that fits."
    else:
        text = "Nothing came in yet. Texts and files that reach this workspace show here."
    _out(args, found, text)


def _counts_line(c: dict) -> str:
    """ORCH-3059: the right/wrong count of the guesses (suggest only), visible on every list."""
    line = f"Guesses: {c['right']} right, {c['wrong']} wrong, {c['unchecked']} not checked."
    return line + (" Check one: orch chat guess <id> right|wrong" if c["unchecked"] else "")


def _chat_row(r: dict) -> str:
    new = f"  {r['unread']} new" if r["unread"] else ""
    ask = "  question" if r["open_questions"] else ""
    return f"{r['key']}  {r['title']}{new}{ask}\n    {r['last']['text']}"


# Workspace DMs stay outside HELPER_COMMANDS: the helper is default-denied.
def _add_dm_parsers(sub, common):
    sub.add_parser("contacts", parents=[common], help="workspace contacts")
    p = sub.add_parser("thread", parents=[common], help="messages with a workspace")
    p.add_argument("workspace")
    p.add_argument("--sync", action="store_true", help="import new messages first (writes)")
    p = sub.add_parser("sync", parents=[common], help="import and reconcile workspace messages")
    p.add_argument("workspace", nargs="?")
    p = sub.add_parser("send", parents=[common], help="send a workspace a message")
    p.add_argument("workspace")
    p.add_argument("text")
    p.add_argument("--client-id", help="idempotent message id")
    p.add_argument("--retry", help="replace a failed message")


def _dm_line(m: dict, root=None, me: str = "") -> str:
    """One message of a workspace conversation as a line: its words, or the file or task it carried. A text
    that another person of this workspace wrote starts with their name (ORCH-6586)."""
    said = m.get("text") or (m.get("file") or {}).get("name") or (m.get("task") or {}).get("title") or ""
    who = m["by"]
    if who == "you" and isinstance(m.get("who"), str) and m["who"] != me:
        from orch import people

        who = people.show(root, m["who"]).removeprefix("human:")
    return f"{who}: {said}"


def _ws_name(root, ws):
    """The workspace's name for a sentence (never its raw id when a name is known)."""
    from orch import relay

    try:
        return relay.name_of(root, ws) or ws
    except Exception:  # noqa: BLE001 - a name is a nicety
        return ws


def _dispatch_dm(args, root):
    if args.sub in ("contacts", "thread"):  # send and sync check this in chat.py; reading is a person's too
        if tickets.agent_tool() or not tickets.current_actor(getattr(args, "by", None)).startswith("human:"):
            raise Refused("Only a person reads workspace messages in Chat.")
    if args.sub == "contacts":
        data = chat.contacts(root, getattr(args, "by", None))
        text = "\n".join(f"{c['ws']}  {c['name']}" for c in data) or "No contacts."
    elif args.sub == "thread":
        if args.sync:
            chat.dm_sync(root, args.workspace, getattr(args, "by", None))
        data = chat.dm_conversation(root, args.workspace, getattr(args, "by", None))
        me = tickets.current_actor(getattr(args, "by", None))
        text = "\n".join(_dm_line(m, root, me) for m in data["messages"]) or "No messages."
    elif args.sub == "sync":
        data = (
            chat.dm_sync(root, args.workspace, getattr(args, "by", None))
            if args.workspace
            else chat.dm_sync_all(root, getattr(args, "by", None))
        )
        text = "Synced."
    elif args.sub == "send":
        who = tickets.acting_by(args)
        data = chat.dm_send(
            root,
            args.workspace,
            args.text,
            who,
            retry=args.retry,
            client_id=args.client_id,
        )
        text = {"sending": "Sending…", "delivered": "Delivered.", "failed": "Not sent."}[data["state"]]
        if data["state"] == "failed" and data.get("error"):
            text = f"Not sent: {data['error']}"  # ORCH-6537: why, and what to do
    else:
        return False
    _out(args, data, text)
    return True
