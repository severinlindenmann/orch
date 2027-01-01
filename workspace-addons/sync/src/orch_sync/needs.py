"""Plain Needs rows consumed by the core's existing add-on collector."""

import hashlib
import re
import shlex
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import parked

from . import approval, cli, heldline, paths, pause, problems, safecopy


def action(label, verb=None, target=None, *, review=None, op=None, later=False, view=None):
    """One button of a row for the dashboard (`orch sync act <verb> -- <target>`, or a core op it already has).
    review = the words the page shows for it (plain text)."""
    out = {"label": label}
    if verb:
        out.update(verb=verb, target=target)
    if op:
        out["op"] = op
    if review:
        from .act import plain

        out["review"] = {k: plain(v, 400) for k, v in review.items() if v}
    if later:
        out["later"] = True
    if view:
        out["view"] = view
    return out


def look_again():
    """ORCH-3868: every pause (and a storage problem the person fixes) has this button: one pass that checks
    everything again; a cause that is still there pauses again as it was."""
    return action("Look again", "look-again", "sync")


def _quiet(*acts):
    """A row with no choice the page can make: Look again, and Not now for the day."""
    return [*acts, look_again(), action("Not now", later=True)]


FIELDS = (
    ("title", "Title"),
    ("status", "Status"),
    ("due", "Due"),
    ("owner", "Owner"),
    ("note", "Note"),
    ("done_when", "Done when"),
    ("summary", "Summary"),
)


def _doc(data):
    import json

    try:
        doc = json.loads(data) if data else {}
    except (ValueError, RecursionError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _sides(root, path):
    """(title, here, there): a ticket's title and, per side, the fields that differ between the two copies."""
    from . import repo, step

    try:
        live = repo.safe(root, path)
        mine = live.read_bytes() if live.is_file() else step.blob(root, step.entries(root, "HEAD").get(path))
        saved = repo.safe(root, "run/sync/theirs/" + path)
        theirs = saved.read_bytes() if saved.is_file() else None
    except Exception:  # noqa: BLE001 - only the wording suffers: the row still shows
        return None, "", ""
    if not paths.TICKET.fullmatch(path):
        return (
            None,
            "Changed on this computer." if mine else "Removed here.",
            "Changed on the other computer." if theirs else "Removed there.",
        )
    a, b = _doc(mine), _doc(theirs)

    def clip(v):
        return " ".join(str(v).split())[:60] if v not in (None, "") else "empty"

    diff = [(label, a.get(k), b.get(k)) for k, label in FIELDS if a.get(k) != b.get(k)]
    here = "; ".join(f"{label}: {clip(x)}" for label, x, _ in diff[:3]) or (
        "Other changes." if mine else "Removed here."
    )
    there = "; ".join(f"{label}: {clip(y)}" for label, _, y in diff[:3]) or (
        "Other changes." if theirs else "Removed there."
    )
    title = a.get("title") or b.get("title")
    return (str(title)[:80] if isinstance(title, str) and title.strip() else None), here, there


def file_key(path):
    return hashlib.sha256(path.encode()).hexdigest()[:24]


def _clickable(path):
    """Can a button name this file as it is? A page sends one short line without hidden characters (a family emoji
    has some between its people); any other file is named by its key (file_of)."""
    from .act import hidden_char

    return len(path) <= 400 and not any(hidden_char(c) for c in path)


def _waiting_row(root, state, since):
    """ORCH-6567: one question for every file that waits because it cannot be checked; nothing else is paused."""
    held = pause.waiting(root, state)
    if not held:
        return []
    named, more = held[: pause.ASKED], len(held) - pause.ASKED
    names = [Path(p).name if len(Path(p).name) <= 60 else Path(p).name[:59] + "\u2026" for p in named]
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    one = len(named) == 1
    try:
        target = pause.group_key(root, named)  # the buttons mean exactly the bytes named now
    except (OSError, ValueError):
        return []  # a file moved just now: the next look shows it as it is
    text = f"Not backed up: {listed} could not be checked for passwords or keys. Everything else is saved."
    if more > 0:
        text += (
            f" {more} more {'file waits' if more == 1 else 'files wait'} after {'this' if one else 'these'}."
        )
    them = "it" if one else "them"
    include = action(
        f"Include {them}",
        "include",
        target,
        review={
            "title": f"Include {listed if one else f'these {len(named)} files'} in the backup?",
            "body": ("It" if one else f"{listed}. They")
            + f" could not be checked for passwords or keys. Include {them} only if you know what is in {them}.",
            "done": "Included.",
        },
    )
    leave = action(
        f"Leave {them} out",
        "leave-out",
        target,
        review={
            "title": f"Leave {listed if one else f'these {len(named)} files'} out of the backup?",
            "body": "It stays on this computer only." if one else f"{listed} stay on this computer only.",
            "done": "Left out. It stays on this computer."
            if one
            else "Left out. They stay on this computer.",
        },
    )
    acts = [include, leave]
    if one:
        path = named[0]
        view = {"ticket": path.split("/")[1], "name": path.split("/artifacts/", 1)[-1]}
        acts.append(action("View file", view=view))
    quoted = shlex.quote(named[0] if one else target)
    return [
        row(
            "unchecked",
            file_key(named[0]) if one else "files",
            text,
            since,
            f"orch sync act include -- {quoted} (or orch sync act leave-out -- {quoted})",
            [f"Include {them}", f"Leave {them} out"],
            title=names[0] if one else f"{len(named)} files wait for you",
            actions=[*acts, look_again()],
        )
    ]


def file_of(root, target):
    """The path a button of a row means."""
    if not target.startswith("file:"):
        return target
    paused = pause.verified_pause(root, cli.read(root, "state")) or {"files": []}
    return next((p for p in paused["files"] if f"file:{file_key(p)}" == target), target)


def _needs_move(root):
    """True when this workspace's orch files are kept in the team repository (sync can't start then)."""
    from . import repo

    try:
        return not repo.safe(root, ".git").exists() and repo.state(root) == "needs-move"
    except Exception:  # noqa: BLE001 - no row rather than a wrong one
        return False


def _unconfirmed(root):
    """Remote mode with an address the person did not confirm (cli.address_confirmed): sync makes no network call."""
    try:
        settings = cli.DEFAULTS | cli.read(root, "settings")
    except Exception:  # noqa: BLE001 - no row rather than a wrong one (the step reports the bad file)
        return False
    return settings.get("mode") == "remote" and not cli.address_confirmed(root, settings.get("remote"))


def row(
    kind,
    key,
    text,
    since,
    command,
    options,
    ticket=None,
    title="Backup needs you",
    tone="needs-you",
    actions=None,
):
    # whole seconds (the core's collector drops other times); a non-text value becomes now, still a valid time
    since = (
        re.sub(r"\.\d+(?=Z$)", "", since)
        if isinstance(since, str)
        else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    )
    # peer, file or agent text (titles, names, reasons): one line, nothing hidden (L-2)
    from .act import plain

    out = {
        "id": f"sync:{kind}:{key}",
        "source": "sync",
        "kind": f"sync:{kind}",
        "ticket": ticket,
        "title": plain(title),
        "text": plain(text, 500),
        "tone": tone,
        "since": since,
        "answer": {"question": "q1", "options": [plain(o) for o in options or ()], "recommended": None},
        "cli": command[:300],
    }
    if options is None:  # nothing to answer: a notice the person sees until it clears
        del out["answer"]
    if actions:
        out["actions"] = actions
    return out


TID = re.compile(r"t_[a-z0-9]{6,16}")


def _ticket_of(path):
    parts = path.split("/")
    tid = parts[1].removesuffix(".json") if len(parts) > 1 and parts[0] == "tickets" else None
    return tid if tid and TID.fullmatch(tid) else None


def _ticket_name(root, tid):
    """A ticket's title and code ("Fix login (ORCH-12)"); the code alone, the title alone, or None."""
    from . import repo, step

    try:
        live = repo.safe(root, f"tickets/{tid}.json")
        data = (
            live.read_bytes()
            if live.is_file()
            else step.blob(root, step.entries(root, "HEAD").get(f"tickets/{tid}.json"))
        )
    except Exception:  # noqa: BLE001 - only the wording suffers
        return None
    doc = _doc(data)
    title, key = doc.get("title"), doc.get("key")
    title = " ".join(title.split())[:80] if isinstance(title, str) else ""
    key = " ".join(key.split())[:20] if isinstance(key, str) else ""
    if title and key:
        return f"{title} ({key})"
    return title or key or None


def _deleted_items(root, state):
    """Missing-ticket notices still worth showing, oldest first. A notice for a ticket that is no longer in
    the synced copy nor on disk has nothing left to say and is dropped."""
    from . import repo, step

    entries = {}
    try:
        entries = step.entries(root, "HEAD")
    except Exception:  # noqa: BLE001 - keep the notices rather than hide them
        entries = None
    items = []
    for tid, since in sorted((state.get("deleted") or {}).items(), key=lambda kv: str(kv[1])):
        if not TID.fullmatch(str(tid)):
            continue
        path = f"tickets/{tid}.json"
        try:
            gone = entries is not None and path not in entries and not repo.safe(root, path).exists()
        except Exception:  # noqa: BLE001
            gone = False
        if not gone:
            items.append((tid, since))
    return items


def _deleted_group(root, items):
    """One grouped row for several missing-ticket notices."""
    ids = ",".join(tid for tid, _ in items)
    names = [n for n in (_ticket_name(root, tid) for tid, _ in items[:3]) if n]
    text = f"{len(items)} ticket files were missing and are restored."
    if names:
        text += " " + ", ".join(names) + (" and more." if len(items) > len(names) else ".")
    return [
        row(
            "deleted",
            "all",
            text,
            items[0][1],
            f"orch sync deleted {shlex.quote(ids)} --keep",
            ["OK, all"],
            title="Backup",
            actions=[action("OK, all", "restored", ids)],
        )
    ]


def _since(value, now):
    """A pause's start time as an aware ISO time; a missing or unreadable one (an old or edited pause) is now,
    so one odd field never breaks the whole list."""
    try:
        when = datetime.fromisoformat(value)
    except (AttributeError, TypeError, ValueError):
        return now
    return value if when.tzinfo else now


def rows(root):
    state = cli.read(root, "state")
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    out = []
    paused = pause.verified_pause(root, state)  # an edited or planted pause shows nothing
    if not paused and cli.read(root, "settings").get("mode", cli.DEFAULTS["mode"]) != "off":
        out += _waiting_row(root, state, _since(state.get("last_ok"), now))
    if paused:
        paused = {**paused, "since": _since(paused.get("since"), now)}
        if paused.get("kind") == "history" and paused["reason"] == pause.EMPTY_REMOTE:
            out.append(
                row(
                    "history",
                    "state",
                    "Backup paused: the other copy of your tickets is empty or was made again. Your files stay as "
                    "they are. Send your copy there, or wait for its next change.",
                    paused["since"],
                    "orch sync send-mine",
                    ["Send my copy", "Wait"],
                    tone="warn",
                    actions=_quiet(),
                )
            )
        elif paused.get("kind") == "history":
            # no file to choose: take the other computer's history, or it clears by itself
            out.append(
                row(
                    "history",
                    "state",
                    "Backup paused: the histories of the two computers cannot be combined automatically. Your "
                    "files stay as they are. Take the other computer's copy (Done, ticket numbers and add-on "
                    "changes are still checked here; files only you have stay), or wait for its next change.",
                    paused["since"],
                    "orch sync take-remote",
                    ["Take theirs", "Wait"],
                    tone="warn",
                    actions=_quiet(),
                )
            )
        elif not paused["files"]:
            out.append(
                row(
                    "paused",
                    "state",
                    "Backup paused: the incoming files could not be accepted.",
                    paused["since"],
                    "orch sync status --json",
                    ["Check address", "Stop Backup"],
                    actions=_quiet(),
                )
            )
        clash_paths = set()
        for key, candidates in sorted(paused.get("key_clashes", {}).items()):
            clash_paths.update(f"tickets/{t['id']}.json" for t in candidates)
            out.append(
                row(
                    "key-clash",
                    key,
                    f"Two tickets have the same number {key}. Which keeps it?",
                    paused["since"],
                    f"orch sync keep-key {shlex.quote(key)} <ticket-id>",
                    (
                        [f"{t['title'][: 77 - len(t['id'])]} ({t['id']})" for t in candidates]
                        if len(candidates) <= 8
                        else []
                    ),
                    title=key,
                    actions=_quiet(),
                )
            )
        case = paused.get("case_names") if isinstance(paused.get("case_names"), dict) else {}
        for path in paused["files"]:
            if path in clash_paths:
                continue
            key = file_key(path)
            target = path if _clickable(path) else f"file:{key}"
            if isinstance(case.get(path), str):
                out.append(
                    row(
                        "case",
                        key,
                        f'"{Path(path).name}" from the other computer has the same name as your '
                        f'"{Path(case[path]).name}" except for capital letters. Keep your name, or rename '
                        "your file?",
                        paused["since"],
                        f"orch sync resolve {shlex.quote(path)} --keep-local-name "
                        "(or --rename-local <new name>)",
                        ["Keep my name", "Rename my file"],
                        title=Path(path).name,
                        actions=_quiet(),
                    )
                )
                continue
            reason = paused["reason"]
            # ORCH-5713: asked first, so a file called "secret.pdf" is not read as a password
            unread = None if reason.startswith(pause.MANY) else pause.unchecked(root, path)
            secret = not unread and "secret" in reason
            name, here, there = _sides(root, path) if not (secret or unread) else (None, "", "")
            name = name or Path(path).name
            text = (
                f"Not backed up: {Path(path).name} may contain a password or access key."
                if secret
                else f"Backup paused: “{name}” changed here and on another computer."
            )
            many = reason.startswith(pause.MANY) and paths.ARTIFACT.fullmatch(path)
            if many:
                text = reason + " Delete them removes them on every computer; Keep mine keeps them."
            if reason == pause.JUMP and path == "ticket-counter.json":
                # LOW-5: either choice lets the far-numbered tickets you reviewed arrive; only the counter differs.
                text = (
                    f"{reason}. Keep mine keeps your counter, Keep theirs takes theirs; either way the tickets "
                    "with the far numbers arrive."
                )
            leave = view = None
            if paths.ARTIFACT.fullmatch(path):
                leave = action(
                    "Leave it out",
                    "leave-out",
                    target,
                    review={
                        "title": f"Leave {Path(path).name} out of the backup?",
                        "body": "It stays on this computer only.",
                        "done": "Left out. It stays on this computer.",
                    },
                )
                view = action(
                    "View file",
                    view={"ticket": path.split("/")[1], "name": path.split("/artifacts/", 1)[-1]},
                )
            if unread:
                text = f"Not backed up: {Path(path).name} could not be checked for passwords or keys."
                include = action(
                    "Include it",
                    "include",
                    target,
                    review={
                        "title": f"Include {Path(path).name} in the backup?",
                        "body": "It could not be checked for passwords or keys. Include it only if you know "
                        "what is in it.",
                        "done": "Included.",
                    },
                )
                acts = [include, *((leave, view) if unread == "here" else ())]
            elif secret:
                acts = [leave, view]
            else:
                acts = [
                    action(
                        "Keep mine",
                        "keep-mine",
                        target,
                        review={
                            "title": f"Keep your version of “{name}”?",
                            "body": "The change from the other computer is set aside.",
                            "here": here,
                            "there": there,
                            "done": "Kept your version.",
                        },
                    ),
                    action(
                        "Keep theirs",
                        "keep-theirs",
                        target,
                        review={
                            "title": f"Keep the other computer’s version of “{name}”?",
                            "body": "The change made here is set aside.",
                            "here": here,
                            "there": there,
                            "done": "Kept the other version.",
                        },
                    ),
                ]
                if many:
                    n = sum(bool(paths.ARTIFACT.fullmatch(p)) for p in paused["files"])
                    acts.insert(
                        0,
                        action(
                            "Delete them",
                            "delete-them",
                            target,
                            review={
                                "title": f"Delete {'these ' + str(n) + ' files' if n > 1 else 'this file'}?",
                                "body": "They are removed on every computer that shares this backup."
                                if n > 1
                                else "It is removed on every computer that shares this backup.",
                                "done": "Deleted.",
                            },
                        ),
                    )
            choice = "--delete|--keep mine|theirs" if many else "--keep mine|theirs"
            command = f"orch sync resolve {shlex.quote(path)} {choice}"
            options = (["Delete them"] if many else []) + ["Keep mine", "Keep theirs"]
            if unread:
                command = f"orch sync resolve {shlex.quote(path)} --keep mine"
                options = ["Include it"]
                if unread == "here":
                    command += f" (or orch sync act leave-out -- {shlex.quote(path)})"
                    options.append("Leave it out")
            out.append(
                row(
                    "secret" if secret else "paused",
                    key,
                    text,
                    paused["since"],
                    command,
                    # a secret with no file to leave out has no choice to offer: a notice, not a question
                    None if secret and not any(acts) else options,
                    title=Path(path).name,
                    actions=[*(a for a in acts if a), look_again()],
                )
            )
        if (datetime.now(UTC) - datetime.fromisoformat(paused["since"])).days >= 7:
            out.append(
                row(
                    "paused",
                    "week",
                    "Backup has been paused for 7 days.",
                    paused["since"],
                    "orch sync needs --json",
                    ["Review files"],
                    actions=_quiet(),
                )
            )
    problem = problems.of(state.get("last_error"))
    if problem and problem.needs and not paused:
        # ORCH-3868: a storage problem waiting does not fix (sign-in, address, a rule there): the person acts,
        # then Look again (a waiting kind, offline or slow, clears by itself and has no row)
        out.append(
            row(
                "storage",
                problem.kind,
                problem.needs,
                now,
                "orch sync look-again",
                None,
                title="Backup",
                actions=_quiet(),
            )
        )
    grouped, dates = {}, {}
    for _, block in approval.held(root):
        grouped.setdefault(block["ticket"], []).append(block)
        dates[block["ticket"]] = min(dates.get(block["ticket"], now), block.get("since", now))
    installed = approval.manifests()
    for tid, blocks in grouped.items():
        # one change at a time (ORCH-6688): the line says exactly what its buttons mean. LOW-7: text of the other
        # computer (an unknown add-on's or setting's name, free text) is never in a person's row or --json
        blocks.sort(key=lambda b: (not heldline.installed(b["addon"], installed), b["addon"]))
        name, more = blocks[0]["addon"], len(blocks) - 1
        text, code = heldline.look(root, tid, blocks[0], installed)
        known = heldline.installed(name, installed)
        if known:
            text += " Allow?"
        if more:
            text += f" {more} more {'change waits' if more == 1 else 'changes wait'} after this."
        target = f"{tid}:{name}:{code}"
        said = heldline.label(name, installed)
        out.append(
            row(
                "held",
                tid,
                text,
                dates[tid],
                heldline.command(tid, name, code) if known else "orch sync needs --json",
                ["Allow", "Ignore"] if known else None,
                ticket=tid,
                actions=[
                    action(
                        "Allow",
                        "allow",
                        target,
                        review={
                            "title": f"Allow this change of {said}?",
                            "body": text,
                            "done": "Allowed.",
                        },
                    ),
                    action(
                        "Ignore",
                        "ignore",
                        target,
                        review={
                            "title": f"Ignore this change of {said}?",
                            "body": "It is not used here. A different change asks again.",
                            "done": "Ignored.",
                        },
                    ),
                ]
                if known
                else None,
            )
        )
    # Fable A2: a path that could not be applied this tick (the local file is kept as it is). Until it applies.
    unapplied = state.get("unapplied") if isinstance(state.get("unapplied"), dict) else {}
    for path, since in sorted(unapplied.items()):
        if not isinstance(path, str) or not isinstance(since, str):
            continue
        out.append(
            row(
                "unapplied",
                hashlib.sha256(path.encode()).hexdigest()[:24],
                f"A file couldn't be updated: {Path(path).name}. orch will try again.",
                since,
                "orch sync status --json",
                None,
                ticket=_ticket_of(path),
                title=Path(path).name or "Backup",
                tone="warn",
            )
        )
    items = _deleted_items(root, state)
    if len(items) > 1:  # several: one grouped card with "OK, all"
        out.extend(_deleted_group(root, items))
    for tid, since in items if len(items) == 1 else []:
        # the ticket's title and code, never only its id (the dashboard hides ids, which left the name blank)
        name = _ticket_name(root, tid)
        # a parked ticket (Backlog, waiting) gives no row at all (ORCH-2431), but this asks about the backup, not
        # about work on it: without its id the row stays (ORCH-6972)
        shown = None if tid in parked.ids(root) else tid
        out.append(
            row(
                "deleted",
                tid,
                f"A ticket file is missing: {name}. Restored it."
                if name
                else "A ticket file is missing. Restored it.",
                since,
                f"orch sync deleted {shlex.quote(tid)} --keep",
                ["Leave deleted", "OK"],
                ticket=shown,
                actions=[
                    action(
                        "Leave deleted",
                        "leave-deleted",
                        tid,
                        review={
                            "title": "Leave this ticket deleted?",
                            "body": "The ticket and its files are removed here. Another computer that shares "
                            "this backup asks there first.",
                            "done": "Left deleted.",
                        },
                    ),
                    action("OK", "restored", tid),
                ],
            )
        )
    if _unconfirmed(root):
        out.append(
            row(
                "address",
                "remote",
                cli.UNCONFIRMED,
                datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "orch sync set --mode remote --remote <address>",
                None,
                title="Backup",
                tone="warn",
            )
        )
    if change := cli.address_change(root):
        old, new = cli.safe_address(change["old"]), cli.safe_address(change["new"])
        who = f" Changed by {change['by']}." if change["by"] else ""
        out.append(
            row(
                "address-change",
                "remote",
                cli.address_change_text(change) + who,
                change["at"],
                "orch sync address undo|keep",
                ["Undo", "Keep"],
                title="Backup",
                actions=[
                    action(
                        "Undo",
                        "undo-address",
                        "remote",
                        review={
                            "title": f"Send to {old} again?",
                            "body": f"Backup stops sending to {new} and sends to {old} again.",
                            "done": f"Backup sends to {old} again.",
                        },
                    ),
                    action("Keep", "keep-address", "remote"),
                ],
            )
        )
    copy = safecopy.status(root)
    if safecopy.late(root):
        out.append(
            row(
                "copy",
                "late",
                "Your encrypted copy was not made for 3 days or more. "
                + (copy["last_error"] or "Backup may not be running: orch sync start"),
                copy["last_ok"] or copy["since"],
                "orch sync copy now",
                None,
                title="Your encrypted copy is 3 days late or more",
                tone="needs-you",
            )
        )
    if copy["on"] and not copy["code_seen"] and not copy["no_key"] and not copy["key_damaged"]:
        out.append(
            row(
                "copy",
                "code",
                "Write down the recovery code of your encrypted copy. Without it nobody can read the copy, not "
                "even you. It is in Settings, Backup: press Show code.",
                copy["since"],
                "orch sync copy code",
                None,
                title="Write down the recovery code of your encrypted copy",
                tone="needs-you",
            )
        )
    if _needs_move(root):
        out.append(
            row(
                "move",
                "orch-files",
                "Move your orch files out of the team repository?",
                datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "orch private move",
                None,
                title="Backup",
                actions=[
                    action(
                        "Move",
                        op="private.move",
                        review={
                            "title": "Move your orch files out of the team repository?",
                            "body": "Why: your tickets sit in your team’s repository, so everyone on the team sees each "
                            "change. Where: they stay in this folder on this computer; the team repository no "
                            "longer keeps them. Your team’s files are not touched.",
                            "done": "Moved your orch files.",
                        },
                    ),
                    action("Not now", later=True),
                ],
            )
        )
    return out
