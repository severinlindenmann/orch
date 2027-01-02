"""The longer `orch ticket` commands: new, list, status, edit and the like (ORCH-4927, moved out of run() in
cli.py, which calls them and imports this file only then). What cli.py owns is asked here as `cli.<name>`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from orch import cli
from orch.errors import Refused
from orch.lazy import lazy

addons = lazy("orch.addons")
macheld = lazy("orch.macheld")
net = lazy("orch.net")
nextstep = lazy("orch.nextstep")
ownerpick = lazy("orch.ownerpick")
term = lazy("orch.term")
tickets = lazy("orch.tickets")


def new(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket new"""
    if cli._needs_setup(root):
        raise Refused(nextstep.NOT_SET_UP)  # before anything is read or written
    if args.human_review == "no":
        cli._person_only_review_off(args)
    title = args.title
    long_text = None  # ORCH-4312: a long text from stdin, kept as note.md
    fields = {k: getattr(args, k) for k in ("owner", "due", "note", "done_when") if getattr(args, k)}
    if args.texts_stdin:  # ORCH-3417: a refused password in a text never shows in the process list
        if title is not None or args.note or args.done_when:
            raise Refused("With --texts-stdin the title, note and done-when come only on stdin.")
        texts = cli._ticket_texts_stdin(root)
        title = texts.pop("title")
        long_text = texts.pop("long_text", None)
        fields.update(texts)
    elif title is None:  # the same usage error as before the title became optional
        sys.stderr.write(cli._EXAMPLES["orch ticket new"] + "\n")
        raise SystemExit(2)
    binding = None
    if getattr(args, "bind", False):  # ORCH-3976: checked before anything is made
        from orch import sessions

        binding = sessions.binding_of_caller(root)
        if binding is None:
            raise Refused(
                "--bind works inside an empty helper (a session without a ticket). Elsewhere bind one "
                "with: orch session bind <ticket> --session empty <number>"
            )
    start_when = None
    if args.event and not args.start_when:
        raise Refused("--event goes with --start-when <key>.")
    if args.workspace and not args.start_when:
        raise Refused("--workspace goes with --start-when <key>.")
    if args.start_when and args.workspace:  # ORCH-4062: a ticket of another workspace, asked by relay
        from orch import startwhen, watch

        start_when = watch.value(root, args.start_when, args.workspace, args.event or startwhen.DEFAULT)
    elif args.start_when:  # ORCH-4060: checked before anything is made
        from orch import startwhen

        ev = args.event or startwhen.DEFAULT
        ref = tickets.resolve_cli(root, args.start_when, json_output=getattr(args, "json", False))
        startwhen.check(root, None, ref, ev)
        start_when = startwhen.value(ref, ev)
    kept = None
    if args.keep_key is not None:  # ORCH-3022: keep the text's password or token as a key for this ticket
        from orch import keepkey, renew

        renew.not_helper(by(), renew.KEY_PERSON_ONLY)  # a person's action, like orch secret add
        texts = {"title": title, **{k: fields[k] for k in ("note", "done_when") if k in fields}}
        if long_text:
            texts[tickets.LONG_TEXT_FIELD] = long_text
        texts, kept = keepkey.take(root, args.keep_key, texts)
        title = texts.pop("title")
        long_text = texts.pop(tickets.LONG_TEXT_FIELD, None)
        fields.update(texts)
    elif long_text:  # ORCH-4312: the long text is checked with the other texts, before anything is made
        short = {k: fields[k] for k in ("note", "done_when") if k in fields}
        tickets.no_secret(root, {"title": title, **short, tickets.LONG_TEXT_FIELD: long_text}, "ticket")
    found_on = None
    if tickets.agent_actor(by()):  # ORCH-5931: a ticket a helper makes beside its own work is a finding
        from orch import worklimits

        found_on = worklimits.finding_of(root, cli._asking_ticket(root), args.parent)
        if found_on is not None:
            worklimits.refuse_finding(root, found_on)
    t = tickets.create(
        root,
        title,
        by(),
        args.parent,
        tickets.parse_ext_args(args.ext, lambda a: addons.active_ext_schema(root, a)),
        fields,
        title_auto=args.title_auto,
        plan_first=args.plan_first,
        epic=args.epic,
        release=args.release,
        human_review=None if args.human_review is None else args.human_review == "yes",
        waiting_on=start_when,
        space=args.space,
        pinned=args.pinned,
        found_on=found_on,
        choose=getattr(args, "choose", False) and tickets.is_person(by()),
    )
    if kept is not None:
        keepkey.store(root, args.keep_key, kept, t, by())
        kept = None  # the value is in the key store now; nothing here holds it any more
        t = {**t, "kept_key": args.keep_key}
    if long_text:  # ORCH-4312: kept as note.md (a request file); a refused file leaves the ticket, named
        try:
            note_file = tickets.attach(
                root, t["id"], tickets.PASTED_NAME, long_text.encode("utf-8"), by(), request=True
            )
            t = {**t, "long_text_file": note_file["name"]}
        except Refused:
            t = {**t, "long_text_failed": tickets.PASTED_NAME}
    watch_line = ""
    if start_when and start_when.get("workspace"):  # the ticket is kept: now the watch goes
        from orch import watch

        watch_line = watch.send_watch(root, t["id"])
    part = f" (sub-ticket of: {cli._lookup(root, args.parent)['title']})" if args.parent else ""
    bound_line = ""
    if binding is not None:
        from orch import sessions

        try:
            b = sessions.bind(root, binding[0], binding[1], t["id"], by())
            t = {**t, "bound_session": b.get("id")}
            bound_line = f"This session is bound to {t['key']} now: track the work there"
        except Refused as e:  # the ticket stays; only the binding failed
            bound_line = f"The session could not be bound to it: {e}"
    cli._out(
        args,
        t,
        f'Created {t["key"]} "{t["title"]}" [{t["id"]}]{part}'
        + (f". Kept the key {args.keep_key}; the text says [key {args.keep_key}]." if args.keep_key else "")
        + (f". {cli._start_when_line(root, start_when, t)}" if start_when else "")
        + (f". {watch_line}" if watch_line else "")
        + (f". {bound_line}." if bound_line else ""),
    )


def list_(args: argparse.Namespace, root: Path) -> None:
    """orch ticket list"""
    from orch import reads, standing, ticketindex, ticketsearch

    search = ticketsearch.needle(args.search)
    every = args.all or args.pinned  # ORCH-6227: a pinned ticket stays listed after it is closed
    picked = bool(search or args.waiting or args.blocked)
    places = ""
    if args.ext:  # an add-on's own tickets, read once (ORCH-603)
        ts, everything = reads.ticket_rows(root, args.status, every, args.ext), []
    elif args.json or search:  # the dashboard reads these rows in-process; a search needs the full texts
        ts = reads.ticket_rows(root, args.status, every)
        everything = ticketindex.rows(root)
    else:  # the text list needs only the index rows (ORCH-521), and the broken files from the same look
        with ticketindex.reuse():
            ts, everything = reads.index_list(root, args.status, every)
            args._broken_tickets = ticketindex.broken(root)
            if ts and not (
                args.status or picked or args.pinned
            ):  # the whole list: the page's numbers, from the same look
                places = cli._places_line(root, ts, everything)
    if args.pinned:
        ts = [t for t in ts if tickets.pinned(t)]
    if picked:  # the dashboard's own search and waiting split (R4.3)
        ts = ticketsearch.pick(ts, search, only_blocked=args.blocked, only_waiting=args.waiting)
    ids = {x["id"] for x in everything}
    hidden = (
        0
        if args.status or every or args.ext or picked
        else sum(1 for t in everything if t["status"] in ("done", "dropped"))
    )
    held_by = {} if args.json else standing.cannot_start(everything)
    txt = "\n".join(
        cli._line(t, held_by.get(t["id"]))
        + (" - parent missing" if not args.ext and t.get("parent") and t["parent"] not in ids else "")
        for t in ts
    ) or (
        "No orch workspace here yet."
        if cli._needs_setup(root)
        # an empty pick is not "no open tickets": the open ones are just not in it
        else "No pinned tickets."
        if args.pinned
        else f"No tickets in {tickets.STATUS_WORDS[args.status]}."
        if args.status
        else "No tickets yet."
        if args.all and not args.ext
        else "No open tickets."
    )
    txt += f"\n\n{places}" if places else ""
    if hidden and not args.json:
        txt += f"\n({hidden} finished - show them with: orch ticket list --all)"
    for name in getattr(args, "_broken_tickets", ()):  # ORCH-2019: never left out silently
        txt += "\n" + tickets.broken_file(name)
    if picked and not args.json and not cli._needs_setup(root):
        txt = cli._picked_text(args, ts, txt)
    cli._out(args, ts, txt)


def show(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket show"""
    t = tickets.load(root, args.id)
    fresh = frozenset() if args.json else frozenset(q["id"] for q in tickets.new_answers(root, t))
    try:
        who = by()
    except Refused:
        who = ""
    if tickets.needs_pick_up(root, t, who, mark=not args.json):  # R2.6: the helper picks the answer up
        try:
            t = tickets.pick_up_answers(root, t["id"], who or tickets.SYSTEM, mark=not args.json)
        except (Refused, OSError):
            pass  # showing never fails on that note
    t = cli.visible(root, t)
    cli._out(args, t, cli._show(t, root, fresh))


def status(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket status"""
    if (
        args.summary is not None and args.summary.strip()
    ):  # ORCH-3553 (a long one changes nothing); ORCH-4802: an empty one is left out
        tickets.set_summary(root, args.id, args.summary, by())
    who, person = cli._status_who(root, args, args.id, json.dumps({"status": args.status}), by())
    looked = cli._looked_at_this(root, args, args.id, args.status, person)
    hint = tickets.recheck_hint(root, args.id, args.status, who)
    granted = ownerpick.person_granted(root, who)  # ORCH-582: always used up; a draft's Done needs it
    t = tickets.set_status(
        root,
        args.id,
        args.status,
        who,
        superseded_by=args.superseded_by,
        person=person and granted,
        no_picture=args.no_picture,
    )
    closed = None
    if t["status"] == "review":  # ORCH-1741: merged with nothing open, or a security ok: no card
        from orch import reviewer

        closed = reviewer.close_now(root, t["id"])
        t = closed or t
    warn = cli._child_warning(root, t)
    if args.status in ("done", "waiting") and who.startswith("agent:") and tickets.draft_without_card(t):
        line = tickets.DRAFT_NO_CARD.replace("<id>", t.get("key") or t["id"])
        print(f"Warning: {line}", file=sys.stderr)  # ORCH-3548: warned, never refused
        warn = [*warn, line]
    shown = cli._with_notice(t, warn, looked)
    if not hint and who.startswith("agent:") and not closed:
        from orch import stuck

        hint = stuck.finish_hint(root, t)  # its pull request is still open
    if hint and t["status"] == "review":
        shown = {**shown, "next_step": hint}
    text = (
        tickets.RESTS_MESSAGE
        if args.status in ("done", "review")
        and who.startswith("agent:")
        and t["status"] in ("ready", "waiting")
        and tickets.permanent(t)
        else tickets.KIDS_MESSAGE
        if args.status in ("done", "review") and tickets.waits_for_kids(t)
        else tickets.REVIEW_MESSAGE
        if args.status == "done" and t["status"] == "review"
        else tickets.PULL_WAIT_MESSAGE
        if args.status == "done" and t["status"] == "waiting"
        else tickets.CLOSED_ITSELF_MESSAGE
        if closed
        else shown.get("notice") or f"{t['title']} - {tickets.status_word(t)}"
    )
    cli._out(args, shown, text)


def edit(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket edit"""
    keys = ("owner", "due", "note", "done_when")
    fields = {k: getattr(args, k) for k in keys if getattr(args, k) is not None}
    if args.texts_stdin:  # ORCH-3417: a refused password in a text never shows in the process list
        if args.title is not None or args.note is not None or args.done_when is not None:
            raise Refused("With --texts-stdin the title, note and done-when come only on stdin.")
        texts = cli._ticket_texts_stdin(root, edit=True)
        args.title = texts.pop("title", None)
        fields.update(texts)
    kept = None
    if args.keep_key is not None:  # ORCH-4312: keep the new text's password or token as a key for it
        from orch import keepkey, renew

        renew.not_helper(by(), renew.KEY_PERSON_ONLY)  # a person's action, like orch secret add
        texts = {
            **({"title": args.title} if args.title is not None else {}),
            **{k: fields[k] for k in ("note", "done_when") if isinstance(fields.get(k), str)},
        }
        texts, kept = keepkey.take(root, args.keep_key, texts)
        if args.title is not None:
            args.title = texts.pop("title")
        fields.update(texts)
    if (
        args.title is None
        and not fields
        and args.parent is None
        and args.release is None
        and args.human_review is None
        and args.priority is None
        and args.keep_open is None
        and args.pinned is None
    ):
        raise Refused(
            "Say what to change: --title, --owner, --due, --note, --done-when, --parent, --release, "
            "--human-review, --priority, --keep-open or --pinned."
        )
    if args.human_review == "no":
        cli._person_only_review_off(args)
    if args.parent is not None:  # first, so a refused parent changes nothing else
        t = tickets.set_parent(root, args.id, args.parent, by(), args.if_revision)
        if args.if_revision is not None and t.get("revision") != args.if_revision:
            args.if_revision = t.get("revision")  # our own write: the other fields follow it
    if args.release is not None:
        t = tickets.set_release(root, args.id, args.release == "yes", by(), args.if_revision)
        if args.if_revision is not None and t.get("revision") != args.if_revision:
            args.if_revision = t.get("revision")  # our own write: the other changes follow it
    if args.human_review is not None:
        t = tickets.set_human_review(root, args.id, args.human_review == "yes", by(), args.if_revision)
        if args.if_revision is not None and t.get("revision") != args.if_revision:
            args.if_revision = t.get("revision")  # our own write: the other changes follow it
    if args.priority is not None:
        t = tickets.set_priority(root, args.id, args.priority, by(), args.if_revision)
        if args.if_revision is not None and t.get("revision") != args.if_revision:
            args.if_revision = t.get("revision")  # our own write: the other changes follow it
    if args.keep_open is not None:  # ORCH-2581
        t = tickets.set_kept_open(root, args.id, args.keep_open == "yes", by(), args.if_revision)
        if args.if_revision is not None and t.get("revision") != args.if_revision:
            args.if_revision = t.get("revision")  # our own write: the other changes follow it
    if args.pinned is not None:  # ORCH-6227
        t = tickets.set_pinned(root, args.id, args.pinned == "yes", by(), args.if_revision)
        if args.if_revision is not None and t.get("revision") != args.if_revision:
            args.if_revision = t.get("revision")  # our own write: the other changes follow it
    if args.title is not None or fields:
        t = tickets.edit(root, args.id, args.title, by(), fields, args.if_revision)
    if kept is not None:
        keepkey.store(root, args.keep_key, kept, t, by())
        kept = None  # the value is in the key store now; nothing here holds it any more
        t = {**tickets.load(root, t["id"]), "kept_key": args.keep_key}
    kept_line = (
        f" Kept the key {args.keep_key}; the text says [key {args.keep_key}]." if args.keep_key else ""
    )
    cli._out(args, t, f"Saved (revision {t['revision']}).{kept_line}")


def artifacts(args: argparse.Namespace, root: Path) -> None:
    """orch ticket artifacts"""
    from orch import copyfiles

    copyfiles.gather(root, args.id)  # ORCH-4726: also what a helper made in a working copy
    rows = tickets.artifacts_list(root, args.id)
    lines = [f"{r['name']}  {tickets.size_text(r['size'])}  {r['mtime']}  {r['path']}" for r in rows]
    words = {"proof": "evidence of a task", "phone": "from the phone"}
    lines += [
        f"{r['name']}  {tickets.size_text(r['size'])}  {words[r['from']]}  {r['path']}"
        for r in tickets.other_files(root, args.id)
    ]
    cli._out(
        args,
        rows,
        "\n".join(lines) or "No files yet. Put them in: orch ticket artifacts-dir " + args.id,
    )


def found(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket found"""
    if args.file:
        from orch import cli_inbox

        name, raw = cli_inbox._read(args.file)
    else:
        name, raw = "stdin", sys.stdin.buffer.read() if not term.is_terminal(sys.stdin) else b""
    macheld.refuse_if_held(root, raw, name)  # mac.md §2.1: it becomes part of the ticket
    try:
        data = json.loads(raw.decode("utf-8")) if raw.strip() else None
    except ValueError:
        raise Refused(
            'What I found is read as JSON: {"sources": [{"name": ..., "link": ..., '
            '"lines": ...}], "facts": [...]}. This was not valid JSON.'
        ) from None
    if data is None:
        raise Refused(f"Give the What I found JSON: orch ticket found {args.id} --file found.json")
    t = tickets.set_found(root, args.id, data, by())
    cli._out(
        args,
        t,
        f"What I found: {tickets.sources_words(t['found'])}.",
    )


def model_up(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket model up"""
    from orch import modelpick, runs

    tid = tickets.resolve(root, args.id)
    mine = os.environ.get("ORCH_TICKET")
    helper = os.environ.get("ORCH_RUN") or tickets.agent_tool()
    if helper and mine and tickets.resolve(root, mine) != tid:
        raise Refused(f"This run works on {mine}, not on {args.id}: a helper moves up only its own ticket.")
    from orch import runs_switch

    t, moved = tickets.move_up(root, tid, args.why or "", by())
    live = runs_switch.switch_model(root, t["id"], "opus", by()) if moved else False
    step = moved and not live and bool((runs.read(root, t["id"]) or {}).get("model_switch"))
    cli._out(
        args,
        t,
        f"It already runs on {modelpick.LABELS[(modelpick.chosen(t) or {}).get('name') or 'opus']}."
        if not moved
        else "Moved up to Opus. "
        + (
            "Finish this reply now: orch switches this conversation to Opus and you go on from there."
            if live
            # ORCH-5710: a one-step run: "the next start" read as the end of the helper's part
            else "End this reply now: orch starts the next turn on Opus by itself and you go on there."
            if step
            else "The next start runs on Opus."
        ),
    )


def choices(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket choices"""
    from orch import choices as chosen
    from orch import offers

    if args.all:
        rows = offers.available(root)
        cli._out(args, rows, "\n".join(f"{o['id']}: {o['name']}. {o['say']}" for o in rows))
        return
    if not args.id:
        raise Refused("Name the ticket: orch ticket choices <ticket>")
    tid = tickets.resolve_cli(root, args.id, json_output=getattr(args, "json", False))
    if args.ask:
        t, q = chosen.ask_yes(root, tid, args.ask[0], args.ask[1], by())
        cli._out(args, t, f"Asked {q['id']} on {t['key']}. Go on with what does not need the yes.")
        return
    if (args.change is None) != (args.to is None):
        raise Refused('Give both: orch ticket choices <ticket> --change "<the guess>" --to "<what is right>"')
    if args.fill:
        t = chosen.fill(root, tid)
    elif args.hold:
        t = chosen.pause(root, tid, args.hold, by())
    elif args.change is not None:
        t = chosen.change(root, tid, args.change, args.to, by())
    elif args.take_out:
        t = chosen.take_out(root, tid, args.take_out, by())
    elif args.add:
        t = chosen.add(root, tid, args.add, by())
    else:
        t = tickets.load(root, tid)
    if args.start and chosen.start_away(root, tid, by()):
        t = tickets.load(root, tid)
    cli._out(args, t, chosen.text(t))


def model(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket model"""
    from orch import modelpick

    if args.why:
        raise Refused("--why goes with up only.")

    from orch import runs_switch

    t = tickets.set_model(root, args.id, args.name, by())
    # a person's choice reaches a running helper at its next turn end (owner 17 Nov: no /model by hand)
    live = args.name in modelpick.MODELS and runs_switch.switch_model(
        root, t["id"], args.name, by(), up=False
    )
    cli._out(
        args,
        t,
        f"Model: {modelpick.label(t)}. "
        + ("The running helper switches when its turn ends." if live else "It applies from the next start.")
        if modelpick.label(t)
        else "orch picks the model again on the next start.",
    )


def attach(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket attach"""
    data = sys.stdin.buffer.read(tickets.ATTACH_MAX + 1)
    folder = tickets.FEEDBACK_DIR if args.feedback else None
    hit = None if folder or args.request else tickets.already_in_results(root, args.id, args.name, data)
    if hit:  # ORCH-3940: a file in the artifacts folder is on the ticket already, any type
        cli._out(
            args,
            {**hit, "already": True},
            f"Already on the ticket under Files: {hit['name']}. Every file in the artifacts folder shows "
            "there by itself; nothing to attach.",
        )
    else:
        # ORCH-2437: the command line keeps the original a helper made (pptx, docx, xlsx, pdf), not only
        # pictures of it; ORCH-2742: a person's request or feedback file from the page may be a PDF or an
        # Office document too (the dashboard attaches through this command)
        r = tickets.attach(
            root,
            args.id,
            args.name,
            data,
            by(),
            folder=folder,
            request=args.request,
            originals=True,
            any_type=True,  # ORCH-3941: a helper's result or the person's own file, any type
        )
        cli._out(args, r, f"Attached {r['name']} ({tickets.size_text(r['size'])}): {r['path']}")


def patch(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket patch"""
    who, person = cli._status_who(root, args, args.id, args.data, by())
    try:
        status = json.loads(args.data).get("status")
    except (ValueError, AttributeError):
        status = None
    looked = cli._looked_at_this(root, args, args.id, status, person)
    granted = ownerpick.person_granted(root, who)  # ORCH-582: always used up; a draft's Done needs it
    t = tickets.patch(root, args.id, args.if_revision, args.data, who, person=person and granted)
    warn = cli._child_warning(root, t)
    shown = cli._with_notice(t, warn, looked)
    cli._out(
        args,
        shown,
        tickets.REVIEW_MESSAGE
        if status == "done" and t["status"] == "review"
        else shown.get("notice") or f"{t['id']} changed (revision {t['revision']})",
    )


def wait(args: argparse.Namespace, root: Path, by) -> None:
    """orch ticket wait, orch wait"""
    t = tickets.wait(
        root,
        args.id,
        args.until,
        args.on,
        by(),
        args.clear,
        getattr(args, "event", None),
        getattr(args, "workspace", None),
        getattr(args, "also", False),
    )
    said = (
        cli._wait_said(root, t, args)
        if args.clear or len(tickets.waits_of(t)) > 1 or t.get("kept_question")
        else f"{t.get('key') or t['id']} is waiting"
        + (
            f" until {net.when(t['waiting_on']['until'])} (local time)"
            if args.until
            else f" {tickets.wait_words(t['waiting_on'], root)}"
        )
        + (f". {t['watch_note']}" if t.get("watch_note") else "")
        + (f". Added the link {t['added_link']} to the ticket" if t.get("added_link") else "")
        + (
            f". Note: this replaced the wait {t['replaced_wait']}; to keep it too, add --also"
            if t.get("replaced_wait")
            else ""
        )
    )
    later = cli._wait_start(root, t, args)
    cli._out(args, t, said.rstrip(".") + later if later else said)  # `later` starts with its own full stop
