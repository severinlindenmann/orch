"""What the dashboard may do: one fixed table of ops, each building exactly one `orch` argv.

No shell is involved. Ids are checked by regex, text is limited to 2000 characters, and free text always goes
after `--` (or as `--flag=value`) so it can never be read as an option. The dashboard never names an add-on.
"""

from __future__ import annotations

import base64
import contextlib
import contextvars
import getpass
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import runfiles

from . import people, reachops, spareops
from .data import forget_static, publish_connected, publish_limit_mb, run_orch
from .look import LOOK_OPS
from .look import forget as look_forget
from .mobile import (
    EVERYONE_MOBILE_OPS,
    MOBILE_OPS,
    MOBILE_REPLY_OPS,
    MOBILE_REQUIRED_ADDONS,
    MOBILE_STDIN_OPS,
    OWNER_ONLY_OPS,
    WEB_APP_OWNER_ONLY,
    forget_webhooks,
)

_run = subprocess.run  # tests patch this name, never the global subprocess.run (other threads use that)
try:
    from orch.pagesession import SELF, argv0
except ImportError:  # standalone use without orch: nothing runs
    SELF = "orch:self"

    def argv0(orch_bin):
        return [str(orch_bin)]


MAX_TEXT = 2000
LONG_TEXT = 1500  # a longer new-ticket text is kept as a file (note.md), the Note stays short
PASTED = "note.md"  # tickets.PASTED_NAME
MAX_LONG = 500_000  # characters of one long text (core refuses a file over 2 MB)
# Mirror of orch.tickets (ATTACH_REFUSED/ATTACH_MAX): refuse early, before a ticket is made. orch decides. A file
# the person adds may be any type (ORCH-3941) but one that runs when opened: a program, an installer, an Office file
# with macros.
ATTACH_REFUSED = frozenset(
    {
        *("exe", "msi", "msix", "com", "scr", "bat", "cmd", "dll", "sys", "cpl", "pif", "vbs", "vbe", "wsf"),
        *("wsh", "hta", "lnk", "jar", "apk", "app", "dmg", "pkg", "reg", "url", "scf", "command", "jse"),
        *("wsc", "msp", "appx", "appxbundle", "msixbundle", "appref-ms", "chm", "msc", "jnlp", "gadget"),
        *("inf", "library-ms", "search-ms", "settingcontent-ms", "desktop", "diagcab", "iqy", "slk", "ws"),
        *("pyw", "terminal", "workflow", "scpt", "ade", "adp", "mde", "accde"),
        *("doc", "dot", "docm", "dotm", "xls", "xlt", "xlsm", "xltm", "xlsb", "xlam"),
        *("ppt", "pot", "pps", "pptm", "potm", "ppsm", "ppam", "xla", "xlm", "xlw", "xll", "wll", "ppa"),
        *("sldm",),
        *("webloc", "inetloc", "fileloc", "website", "rdp", "tool", "application", "xbap"),
        *("pyz", "pyzw", "mst"),
        *("mobileconfig", "mdb", "accdb"),
    }
)
ATTACH_TYPE = re.compile(r"[a-z0-9_-]{1,16}")
ATTACH_MAX = 25 * 1024 * 1024
TID = re.compile(r"t_[a-z0-9]{6,16}")
QID = re.compile(r"q[0-9]{1,4}")
SHA = re.compile(r"[0-9a-f]{40,64}")
DAY = re.compile(r"(\d{4}-\d\d-\d\d([T ]\d\d:\d\d)?)?")  # a day, or a day and a time (local)
ADDON = re.compile(r"[a-z][a-z0-9-]{1,31}")
VERB = re.compile(r"[a-z][a-z-]{0,20}")
# A name that is also a core command is never an add-on target, whatever the add-on list says.
RESERVED = frozenset(
    {
        "ticket",
        "check",
        "log",
        "ask",
        "answer",
        "review",
        "ref",
        "ext",
        "wait",
        "needs",
        "run",
        "start",
        "stop",
        "status",
        "init",
        "update",
        "addon",
        "agents",
        "config",
        "clients",
        "help",
        "setup",
        "dashboard",
    }
)
AGENT = re.compile(r"[a-z][a-z0-9-]{1,31}")
MAX_COMMAND = 500
MAX_TASK = 500
PERMISSIONS = ("ask", "auto", "full")
PATCH_KEYS = (
    "title",
    "status",
    "waiting_on",
    "superseded_by",
    "owner",
    "due",
    "note",
    "done_when",
    "summary",
)
STATUSES = ("open", "ready", "active", "waiting", "review", "done", "dropped")
TICKET_REF = re.compile(r"t_[a-z0-9]{6,16}|[A-Za-z][A-Za-z0-9]{0,15}-[0-9]{1,9}")
WORKSPACE_ID = re.compile(r"ws_[a-z0-9]{10}")


class BadRequest(Exception):
    """The request does not match the op table (HTTP 400)."""


class Unavailable(Exception):
    """No orch command to run (HTTP 503)."""


class NeedsPerson(Exception):
    """A human-only click without a page session (HTTP 403): the browser has not signed in."""


# the ONLY check is the sign-in (owner rule, 16 Nov): never a same-computer refusal, never a check of where the
# browser is. Kept equal to orch.pagesession.SIGNIN_MSG (the page shows the sign-in notice for it).
SIGNIN = "Sign in to do this: run orch login in your own terminal, or click Open dashboard in the orch menu."


def _tid(v) -> str:
    if not isinstance(v, str) or not TID.fullmatch(v):
        raise BadRequest("That is not a ticket id.")
    return v


def _qid(v) -> str:
    if not isinstance(v, str) or not QID.fullmatch(v):
        raise BadRequest("That is not a question id.")
    return v


def _text(v, name="text", empty=False, limit=MAX_TEXT) -> str:
    if not isinstance(v, str) or (not empty and not v.strip()):
        raise BadRequest(f"Please write the {name}.")
    if len(v) > limit:
        raise BadRequest(f"The {name} is too long (at most {limit} characters).")
    if "\x00" in v:
        raise BadRequest(f"The {name} has a character that is not allowed.")
    try:
        v.encode("utf-8")  # a lone surrogate (valid in JSON) cannot be passed on
    except UnicodeEncodeError:
        raise BadRequest(f"The {name} has a character that is not allowed.") from None
    return v


def _rev(v, required=False):
    if v is None and not required:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise BadRequest("The revision must be a whole number.")
    return v


def _flag(v) -> bool:
    if v is not None and not isinstance(v, bool):
        raise BadRequest("A yes/no value must be true or false.")
    return bool(v)


def _only(args: dict, allowed: tuple[str, ...]) -> None:
    extra = sorted(set(args) - set(allowed))
    if extra:
        raise BadRequest(f"Not allowed here: {', '.join(extra)}.")


def _question_digest(a):
    """The digest of the question as the page showed it (sent back with the answer): no digest, no answer."""
    d = a.get("digest")
    if not (isinstance(d, str) and re.fullmatch(r"[0-9a-f]{64}", d)):
        raise BadRequest("This question changed or can't be checked. Ask again.")
    return d


def _answer(a):
    _only(a, ("ticket", "question", "answer", "digest"))
    return (
        ["answer", _tid(a.get("ticket")), _qid(a.get("question"))],
        ["--via", "dashboard", "--question-digest", _question_digest(a)],
        [_text(a.get("answer"), "answer")],
    )


def _allow_take_back(a):
    """ORCH-4383: Take back on what a ticket was allowed: `orch answer <ticket> <q> --take-back`."""
    _only(a, ("ticket", "question"))
    return ["answer", _tid(a.get("ticket")), _qid(a.get("question"))], ["--take-back"], []


def _discard(a):
    """ORCH-3069: Discard on an open question card: `orch answer <ticket> <q> --discard` (the person only).
    ORCH-5522: with the digest of the question as the card showed it, as an answer has: one changed since is refused."""
    _only(a, ("ticket", "question", "digest"))
    return (
        ["answer", _tid(a.get("ticket")), _qid(a.get("question"))],
        ["--discard", "--via", "dashboard", "--question-digest", _question_digest(a)],
        [],
    )


REVIEW_KEY = re.compile(r"review|q[0-9]{1,4}")
REVIEW_VERDICTS = ("ok", "no", "talk")
MAX_REVIEW_NOTE = 8 * 1024  # the same cap as `orch review answer --note`


def _card_run(a):
    """Run it now on a run card (ORCH-848): `orch review run <ticket> <q> --digest D [--confirmed] --via dashboard`.
    A person-grant op: only the signed-in page session gets the one-time grant the core asks for."""
    _only(a, ("ticket", "key", "digest", "confirmed"))
    key = a.get("key")
    if not (isinstance(key, str) and REVIEW_KEY.fullmatch(key)) or key == "review":
        raise BadRequest("That is not a card.")
    flags = ["--digest", _question_digest(a), "--via", "dashboard"]
    if a.get("confirmed") is True:
        flags.append("--confirmed")
    return ["review", "run", _tid(a.get("ticket")), key], flags, []


def _card_undo(a):
    """Undo of a setting a run card's click changed (ORCH-7039): `orch review run <ticket> <q> --digest D --undo`. A
    person-grant op, as the click that ran it."""
    _only(a, ("ticket", "key", "digest"))
    key = a.get("key")
    if not (isinstance(key, str) and REVIEW_KEY.fullmatch(key)) or key == "review":
        raise BadRequest("That is not a card.")
    return ["review", "run", _tid(a.get("ticket")), key], ["--digest", _question_digest(a), "--via", "dashboard",
                                                           "--undo"], []  # fmt: skip


def _card_term(a):
    """Run in terminal on a card with a command orch did not check (ORCH-3600, draft A): `orch review run <ticket>
    <q> --digest D --terminal --via dashboard`. The core opens a terminal of the card's own (ORCH-7015), the command
    waiting for the person's Enter there. A person-grant op, the owner's own sign-in only (as Run once)."""
    _only(a, ("ticket", "key", "digest"))
    key = a.get("key")
    if not (isinstance(key, str) and REVIEW_KEY.fullmatch(key)) or key == "review":
        raise BadRequest("That is not a card.")
    return ["review", "run", _tid(a.get("ticket")), key], ["--digest", _question_digest(a), "--via", "dashboard",
                                                           "--terminal"], []  # fmt: skip


def _card_said(a):
    """The person says how a run card's command went (ORCH-7015): I ran it / It worked anyway, or It did not work:
    `orch review ran <ticket> <q> --digest D --worked|--failed --via dashboard`. A person-grant op."""
    _only(a, ("ticket", "key", "digest", "worked"))
    key = a.get("key")
    if not (isinstance(key, str) and REVIEW_KEY.fullmatch(key)) or key == "review":
        raise BadRequest("That is not a card.")
    if not isinstance(a.get("worked"), bool):
        raise BadRequest("Say whether it worked.")
    return ["review", "ran", _tid(a.get("ticket")), key], [
        "--digest", _question_digest(a), "--via", "dashboard", "--worked" if a["worked"] else "--failed"], []  # fmt: skip


def _card_stop(a):
    """Stop (or Cancel before Enter) on a run card whose command is in its own terminal (ORCH-7015):
    `orch review ran <ticket> <q> --stop`. The owner's own sign-in only, as the click that started it."""
    _only(a, ("ticket", "key"))
    key = a.get("key")
    if not (isinstance(key, str) and REVIEW_KEY.fullmatch(key)) or key == "review":
        raise BadRequest("That is not a card.")
    return ["review", "ran", _tid(a.get("ticket")), key], ["--stop"], []


def _review_answer(a):
    """`orch review answer <ticket> <key> --verdict v [--picked ID] [--note JSON] --digest D --via dashboard`.
    The core re-checks the digest and the size of the note; this only keeps the argv plain.
    picked is one of the question's own options, a plain option by its whole text (ORCH-4882): only the core says
    which options there are (review._decision), so there is no second rule on its length or first character here."""
    _only(a, ("ticket", "key", "verdict", "picked", "note", "digest", "change"))
    key = a.get("key")
    if not (isinstance(key, str) and REVIEW_KEY.fullmatch(key)):
        raise BadRequest("That is not a card.")
    verdict = a.get("verdict")
    if verdict not in REVIEW_VERDICTS:
        raise BadRequest("The answer must be ok, no or talk.")
    flags = ["--verdict", verdict]
    if "change" in a:  # ORCH-7038: Change on an answered card, never a second answer by accident
        if a["change"] is not True or key == "review":
            raise BadRequest("Only an answered question can be changed.")
        flags.append("--change")
    picked = a.get("picked")
    if picked is not None:
        if not (isinstance(picked, str) and picked):
            raise BadRequest("Your answer could not be read. Reload the page and pick an option again.")
        flags.append(f"--picked={picked}")  # one item: an option may start with "-"
    note = a.get("note")
    if note is not None:
        if not isinstance(note, dict):
            raise BadRequest("The note must be an object.")
        if (
            "text" in note and "words" not in note
        ):  # the page's {text, pins} is the core's {words: {text}, pins}
            note = {**{k: v for k, v in note.items() if k != "text"}, "words": {"text": note["text"]}}
        text = json.dumps(note, ensure_ascii=False, separators=(",", ":"))
        if len(text.encode("utf-8")) > MAX_REVIEW_NOTE:
            raise BadRequest("A note is at most 8 KB.")
        if "\x00" in text:
            raise BadRequest("The note has a character that is not allowed.")
        flags += ["--note", text]
    flags += ["--digest", _question_digest(a), "--via", "dashboard"]
    return ["review", "answer", _tid(a.get("ticket")), key], flags, []


def review_error(out, stderr: str, status: int) -> str:
    """The JSON the Review page reads for a refused card: {"ok": false, "error": {"code", "message"}}. The core's
    codes (changed, too_large, not_found, needs_person, refused, busy, decided) pass through; anything else is
    "refused". decided (ORCH-548): the Test results card was decided elsewhere; the message says who and when."""
    code = out.get("code") if isinstance(out, dict) else None
    msg = out.get("error") if isinstance(out, dict) else None
    if not isinstance(msg, str) or not msg:
        msg = (stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    if code not in ("changed", "too_large", "not_found", "needs_person", "refused", "busy", "decided"):
        code = "refused"
    return json.dumps({"ok": False, "error": {"code": code, "message": msg[:500]}}, ensure_ascii=False)


def _ticket_new(a):
    _only(
        a,
        (
            "title",
            "parent",
            "owner",
            "due",
            "note",
            "done_when",
            "long_text",
            "files",
            "title_auto",
            "plan_first",
            "epic",
            "steps",
            "human_review",
            "pinned",
            "keep_key",
            "start_when",
            "space",
            "choose",
        ),
    )
    flags = [f"--parent={_tid(a['parent'])}"] if a.get("parent") else []
    # ORCH-4500: the New ticket page's Space: a space, or "auto" (the one it clearly fits); none = no field
    if a.get("space"):
        flags.append("--space=auto" if a["space"] == "auto" else f"--space={_sid(a['space'])}")
    # ORCH-4061: Start after a ticket; the core checks the ticket and the event
    if a.get("start_when") is not None:
        flags += _start_when_flags(a["start_when"])
    if "keep_key" in a:  # ORCH-3022: Keep it as a key and save; the core finds the value and checks the name
        flags.append(f"--keep-key={_key_name(a['keep_key'])}")
    # ORCH-424: the Human review needed box; sent only when the person changed it from the workspace default
    if "human_review" in a:
        if not isinstance(a["human_review"], bool):
            raise BadRequest("human_review is true or false.")
        flags.append(f"--human-review={'yes' if a['human_review'] else 'no'}")
    if _flag(a.get("pinned")):  # ORCH-6227: Pin this ticket on New ticket
        flags.append("--pinned")
    if _flag(a.get("choose")):  # ORCH-6421: orch chooses what fits (choose_now does it after the answer)
        flags.append("--choose")
    if _flag(a.get("title_auto")):  # the title is a placeholder: the agent writes the real one
        flags.append("--title-auto")
    if _flag(a.get("plan_first")):
        flags.append("--plan-first")
    if _flag(
        a.get("epic")
    ):  # several tickets at once: this one holds them (they come as ticket.new with parent)
        flags.append("--epic")
    long_text = a.get("long_text")
    if long_text is not None:
        _text(long_text, "text", limit=MAX_LONG)
    for k in ("owner", "due"):
        v = a.get(k)
        if v:
            v = _text(v, k)
            if k == "due" and not DAY.fullmatch(v):
                raise BadRequest("The due day must look like 2026-11-30 or 2026-11-30 18:30.")
            flags.append(f"--{k}={v}")
    _new_texts(a)  # checked here, sent on stdin (new_ticket_input)
    flags.append("--texts-stdin")
    return ["ticket", "new"], flags, []


START_WHEN_EVENTS = ("review", "done")  # orch.startwhen.EVENTS


def _start_when_flags(v) -> list[str]:
    """{ref, on} from the New ticket page's Start after a ticket: `--start-when <ref> --event <on>`."""
    if not isinstance(v, dict) or set(v) - {"ref", "on"}:
        raise BadRequest("Start after a ticket needs the ticket and when it starts.")
    ref, on = v.get("ref"), v.get("on", "review")
    if not (isinstance(ref, str) and TICKET_REF.fullmatch(ref)):
        raise BadRequest("Pick the ticket it starts after.")
    if on not in START_WHEN_EVENTS:
        raise BadRequest("It starts when the other ticket is in Review or Done.")
    return [f"--start-when={ref}", f"--event={on}"]


def _new_texts(a) -> dict:
    """The title, note and done-when of a new ticket, checked. ORCH-3417: they go to `orch ticket new` on stdin,
    never as arguments: a refused password in them would show in the list of running programs."""
    texts = {"title": _text(a.get("title"), "title")}
    for k in ("note", "done_when"):
        if a.get(k):
            texts[k] = _text(a[k], k)
    if (
        a.get("long_text") is not None
    ):  # ORCH-4312: checked for secrets by the core, which keeps it as note.md
        texts["long_text"] = _text(a["long_text"], "text", limit=MAX_LONG)
    return texts


def _edit_texts(a) -> dict:
    """The new title, note and done-when of a ticket.edit, checked (an empty note or done-when clears it).
    ORCH-3417: like a new ticket's texts they go to `orch ticket edit` on stdin, never as arguments."""
    return {k: _text(a[k], k, empty=k != "title") for k in ("title", "note", "done_when") if k in a}


def new_ticket_input(op, a) -> str | None:
    """The JSON of a ticket's texts for stdin (ticket.new, ticket.paste, ticket.edit), or None for any other op
    (and for an edit that changes no text). inbox.forward: the added text itself (ORCH-6211)."""
    if op == "inbox.forward":
        return _inbox_context(a) or None
    if op == "ticket.edit":
        return json.dumps(_edit_texts(a), ensure_ascii=False) if _edit_texts(a) else None
    if op == "ticket.paste":
        a = _paste_args(a)
    elif op != "ticket.new":
        return None
    return json.dumps(_new_texts(a), ensure_ascii=False)


KEY_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")  # keystore.PROFILE_RE: the name of a key kept for a ticket


def _key_name(v) -> str:
    if not isinstance(v, str) or not KEY_NAME.fullmatch(v):
        raise BadRequest(
            "A key name has lower-case letters, digits and dashes (at most 32), such as shop-hook."
        )
    return v


def _ticket_key(a):
    """Remove on the ticket's Keys row (ORCH-3022): the key is no longer kept for this ticket (the core's lowering,
    `orch secret profile ticket-remove`); `keep: true` is its Undo, kept for the ticket again (a person only)."""
    _only(a, ("ticket", "name", "keep"))
    if a.get("keep") not in (None, True, False):
        raise BadRequest("keep is true or false.")
    action = "ticket-add" if a.get("keep") is True else "ticket-remove"
    return ["secret", "profile", action, _key_name(a.get("name")), _tid(a.get("ticket"))], [], []


def attachments(op, args) -> list[tuple[str, bytes]]:
    """The files a new ticket brings along: (name hint, bytes), checked before anything is created. The name is
    only a hint, orch picks the real one; type, content and size are checked again by orch itself."""
    if op not in ("ticket.new", "ticket.paste", "ticket.attach") or not isinstance(args, dict):
        return []
    out: list[tuple[str, bytes]] = []
    # ORCH-4312: a long text goes to `orch ticket new` on stdin with the other texts (checked for secrets there,
    # kept as note.md by the core), never as a file attached after the ticket is made
    files = args.get("files")
    if files is None:
        return out
    # No count limit: each file stays under ATTACH_MAX and the request under the server's body limit.
    if op not in ("ticket.new", "ticket.attach") or not isinstance(files, list):
        raise BadRequest("Those files could not be read.")
    for f in files:
        if not isinstance(f, dict) or set(f) - {"name", "text", "data"} or not isinstance(f.get("name"), str):
            raise BadRequest("That file could not be read. Add it again.")
        if len(f["name"]) > 240 or any(c in f["name"] for c in "\x00\t\r\n"):
            raise BadRequest("That file name is not allowed.")
        if isinstance(f.get("text"), str) and f.get("data") is None:
            try:
                raw = f["text"].encode("utf-8")
            except UnicodeEncodeError:
                raise BadRequest("That file could not be read. Add it again.") from None
        elif isinstance(f.get("data"), str) and f.get("text") is None:
            try:
                raw = base64.b64decode(f["data"], validate=True)
            except ValueError:
                raise BadRequest("That file could not be read. Add it again.") from None
        else:
            raise BadRequest("That file could not be read. Add it again.")
        stem, _, ext = f["name"].rpartition(".")
        ext = ext.lower()
        if ext in ATTACH_REFUSED:
            raise BadRequest(
                f"{f['name'][:60]}: this kind of file runs when opened (a program or an Office file with "
                "macros) and cannot be added. Save a document as docx, xlsx or pptx, or zip the file."
            )
        if not stem.strip("._ -") or not ATTACH_TYPE.fullmatch(ext):
            raise BadRequest(
                f"{f['name'][:60]}: the file needs a name with a type at the end, like report.html."
            )
        if len(raw) > ATTACH_MAX:
            raise BadRequest(f"{f['name'][:60]} is over 25 MB. Choose a smaller file.")
        out.append((f["name"], raw))
    return out


def _ticket_attach(a):
    """Files added to a ticket that already exists (a ticket page composer): one line in the history, the files go through
    `orch ticket attach` after it (see attachments / run_op)."""
    _only(a, ("ticket", "files", "feedback"))
    if not isinstance(a.get("files"), list) or not a["files"]:
        raise BadRequest("Choose a file to add.")
    if a.get("feedback") not in (None, True, False):
        raise BadRequest("feedback is true or false.")
    return ["log", _tid(a.get("ticket"))], [], ["Added files to the ticket"]


def _paste_args(a) -> dict:
    """ticket.paste as the ticket.new it makes: the first line is the title, the text the note."""
    _only(a, ("text", "parent"))
    text = _text(a.get("text"), limit=MAX_LONG)
    first = next(line.strip() for line in text.splitlines() if line.strip())
    auto = len(text) > LONG_TEXT or len([x for x in text.splitlines() if x.strip()]) > 1 or len(first) > 80
    args = {"title": first[:80], "parent": a.get("parent"), "title_auto": auto}
    if len(text) > LONG_TEXT:  # kept as note.md (see attachments); the Note stays short
        return {**args, "long_text": text}
    return {**args, "note": text}


def _ticket_paste(a):
    return _ticket_new(_paste_args(a))


def _page_wait(v) -> bool:
    """The waits a page may set: until a time (the board's Waiting lane, ORCH-152; `ref` says what it waits
    for, ORCH-235), until the person brings the ticket back ("Not now" by hand, ORCH-2431: external with a
    reason) and on one of its questions again (Bring back). The core checks the rest."""
    if not isinstance(v, dict) or not isinstance(v.get("ref", ""), str):
        return False
    if v.get("kind") == "time":
        return {"kind", "until"} <= set(v) <= {"kind", "until", "ref"} and isinstance(v["until"], str)
    if v.get("kind") == "external":
        return set(v) == {"kind", "ref"} and 0 < len(v["ref"].strip()) <= 200
    if v.get("kind") == "question":
        return set(v) == {"kind", "ref"} and re.fullmatch(r"q[0-9]{1,6}", v["ref"]) is not None
    return False


def _ticket_patch(a):
    _only(a, ("ticket", "data", "if_revision", "review_tip"))
    data = a.get("data")
    if not isinstance(data, dict) or not data or set(data) - set(PATCH_KEYS):
        raise BadRequest("Nothing to change, or a field that cannot be changed here.")
    for k, v in data.items():
        if k == "status" and v not in STATUSES:
            raise BadRequest("That is not a status.")
        if k == "due" and not (isinstance(v, str) and DAY.fullmatch(v)):
            raise BadRequest("The due day must look like 2026-11-30 or 2026-11-30 18:30.")
        # ORCH-152: the board's Waiting lane waits until a time; Superseded names the ticket that replaces it.
        # The core checks the rest (a real time, a ticket that exists, only with dropped).
        if k == "waiting_on" and v is not None and not _page_wait(v):
            raise BadRequest("A wait from the board is a time.")
        if k == "superseded_by" and v is not None and not (isinstance(v, str) and TICKET_REF.fullmatch(v)):
            raise BadRequest("That is not a ticket.")
        if k in ("waiting_on", "superseded_by"):
            continue
        if k not in ("status", "due"):
            _text(v, k, empty=k in ("owner", "note", "done_when"))
    rev = _rev(a.get("if_revision"), required=True)
    flags = [f"--if-revision={rev}"]
    # "Accept" sends the review tip the page showed; the core binds the Done to it. Anything that is not a
    # commit id is ignored (the Done is then judged as without one, never refused).
    tip = a.get("review_tip")
    if data.get("status") == "done" and isinstance(tip, str) and (tip == "none" or SHA.fullmatch(tip)):
        flags.append(f"--shown-tip={tip}")
    return (
        ["ticket", "patch", _tid(a.get("ticket"))],
        flags,
        [json.dumps(data, ensure_ascii=False)],
    )


def _ticket_changes(a):
    """Ask for changes on a ticket in Review: ONE call sets it Ready and queues the note as the person's input."""
    _only(a, ("ticket", "text"))
    return ["ticket", "changes"], [], [_tid(a.get("ticket")), _text(a.get("text"), "note")]


def _ticket_edit(a):
    _only(
        a,
        (
            "ticket",
            "title",
            "owner",
            "due",
            "note",
            "done_when",
            "parent",
            "release",
            "human_review",
            "priority",
            "kept_open",
            "pinned",
            "if_revision",
            "keep_key",
        ),
    )
    flags = []
    if "keep_key" in a:  # ORCH-4312: Keep it as a key and save on a ticket's text; the core finds the value
        if not _edit_texts(a):
            raise BadRequest("Keep it as a key goes with the text that holds the password or token.")
        flags.append(f"--keep-key={_key_name(a['keep_key'])}")
    if "kept_open" in a:  # ORCH-2581: Keep open / Stop keeping open in a ticket's menu on the Tickets page
        if not isinstance(a["kept_open"], bool):
            raise BadRequest("kept_open is true or false.")
        flags.append(f"--keep-open={'yes' if a['kept_open'] else 'no'}")
    if "pinned" in a:  # ORCH-6227: Pin / Unpin on the ticket and in Tickets > Pinned
        if not isinstance(a["pinned"], bool):
            raise BadRequest("pinned is true or false.")
        flags.append(f"--pinned={'yes' if a['pinned'] else 'no'}")
    if "human_review" in a:  # ORCH-424: the Human review needed switch on the ticket page
        if not isinstance(a["human_review"], bool):
            raise BadRequest("human_review is true or false.")
        flags.append(f"--human-review={'yes' if a['human_review'] else 'no'}")
    if "priority" in a:  # ORCH-813: the Priority select on the ticket page
        if a["priority"] not in ("high", "normal", "low"):
            raise BadRequest("The priority is high, normal or low.")
        flags.append(f"--priority={a['priority']}")
    if "parent" in a:  # ORCH-156: "Part of": put the ticket under an epic, or None to take it out
        flags.append(f"--parent={_tid(a['parent']) if a['parent'] else ''}")
    if "release" in a:  # ORCH-37: the Release switch on the ticket page (true marks it, false takes it off)
        if not isinstance(a["release"], bool):
            raise BadRequest("release is true or false.")
        flags.append(f"--release={'yes' if a['release'] else 'no'}")
    for k in ("owner", "due"):
        if k in a:
            v = _text(a[k], k, empty=True)
            if k == "due" and not DAY.fullmatch(v):
                raise BadRequest("The due day must look like 2026-11-30 or 2026-11-30 18:30.")
            flags.append(f"--{k}={v}")
    if _edit_texts(a):  # checked here, sent on stdin (new_ticket_input)
        flags.append("--texts-stdin")
    if not flags:
        raise BadRequest("Nothing to change.")
    rev = _rev(a.get("if_revision"))
    if rev is not None:
        flags.append(f"--if-revision={rev}")
    return ["ticket", "edit", _tid(a.get("ticket"))], flags, []


LANE = re.compile(r"[a-z][a-z_]{0,23}")


def _ticket_order(a):
    """ORCH-156: the person put the tickets of one board lane in order (drag inside the lane): the whole lane,
    first to last, so every card keeps its place."""
    _only(a, ("lane", "tickets"))
    lane = a.get("lane")
    if not isinstance(lane, str) or not LANE.fullmatch(lane):
        raise BadRequest("That is not a lane.")
    ids = a.get("tickets")
    if not isinstance(ids, list) or not ids or len(ids) > 500:
        raise BadRequest("Name the tickets of the lane, first to last.")
    return ["ticket", "order", lane], [], [_tid(t) for t in ids]


MODELS = ("haiku", "sonnet", "opus", "fable", "auto")


def _ticket_model(a):
    """A person picks the helper's model for this ticket (or lets orch pick again): `orch ticket model`."""
    _only(a, ("ticket", "model"))
    if a.get("model") not in MODELS:
        raise BadRequest("Pick Haiku, Sonnet, Opus, Fable or let orch pick.")
    return ["ticket", "model", _tid(a.get("ticket")), a["model"]], [], []


CHOICE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")


def _ticket_choices(a):
    """ORCH-6421: a person takes out or adds what orch chose for a new ticket, or puts a guess right:
    `orch ticket choices`."""
    if "was" in a:
        _only(a, ("ticket", "was", "to"))
        if not all(isinstance(a.get(k), str) and 0 < len(a[k].strip()) <= 400 for k in ("was", "to")):
            raise BadRequest("Write what is right instead.")
        return ["ticket", "choices", _tid(a.get("ticket"))], [f"--change={a['was']}", f"--to={a['to']}"], []
    if (
        "hold" in a
    ):  # ORCH-7021: Wait, or something is being changed: the computer does not start it meanwhile
        _only(a, ("ticket", "hold"))
        if a.get("hold") not in ("person", "edit", "off"):
            raise BadRequest("This cannot be done here.")
        return ["ticket", "choices", _tid(a.get("ticket"))], [f"--hold={a['hold']}"], []
    _only(a, ("ticket", "id", "out"))
    if not isinstance(a.get("id"), str) or not CHOICE_ID.fullmatch(a["id"]) or type(a.get("out")) is not bool:
        raise BadRequest("Pick one from the list.")
    flag = "--take-out" if a["out"] else "--add"
    return ["ticket", "choices", _tid(a.get("ticket"))], [f"{flag}={a['id']}"], []


def _check_add(a):
    """Add a task: `orch check add <ticket> --by ... -- <text>` (text up to 500 characters)."""
    _only(a, ("ticket", "text"))
    text = _text(a.get("text"), "task")
    if len(text) > MAX_TASK:
        raise BadRequest(f"The task is too long (at most {MAX_TASK} characters).")
    return ["check", "add", _tid(a.get("ticket"))], [], [text.strip()]


CID = re.compile(r"c[0-9]{1,4}")
TICKED_NOTE = "Ticked off in the dashboard"


def _check_set(a):
    """Tick a task on or off by hand: `orch check done <ticket> <task> --note ...` or `orch check reopen`.
    Proof for a person's tick is the fixed note above; only a task id of this ticket is accepted."""
    _only(a, ("ticket", "check", "done"))
    cid = a.get("check")
    if not (isinstance(cid, str) and CID.fullmatch(cid)):
        raise BadRequest("Choose a task.")
    if type(a.get("done")) is not bool:
        raise BadRequest("Say done or not done.")
    if a["done"]:
        return ["check", "done", _tid(a.get("ticket")), cid], [f"--note={TICKED_NOTE}"], []
    return ["check", "reopen", _tid(a.get("ticket")), cid], [], []


def _check_wont_do(a):
    _only(a, ("ticket", "check", "reason"))
    cid = a.get("check")
    if not (isinstance(cid, str) and CID.fullmatch(cid)):
        raise BadRequest("Choose a task.")
    reason = _text(a.get("reason", ""), "reason", empty=True, limit=200).strip()
    if "\n" in reason or "\r" in reason:
        raise BadRequest("The reason must be one line.")
    return ["check", "wont-do", _tid(a.get("ticket")), cid], [f"--reason={reason}"] if reason else [], []


def _check_edit(a):
    """Rename a step (used by an embedded add-on page): `orch check edit <ticket> <task> [flags] -- <text>`."""
    _only(a, ("ticket", "check", "text", "if_revision", "was"))
    cid = a.get("check")
    if not (isinstance(cid, str) and CID.fullmatch(cid)):
        raise BadRequest("Choose a task.")
    flags = []
    if (rev := _rev(a.get("if_revision"))) is not None:
        flags.append(f"--if-revision={rev}")
    if a.get("was") is not None:
        flags.append(f"--was={_text(a['was'], 'old text')}")
    return ["check", "edit", _tid(a.get("ticket")), cid], flags, [_text(a.get("text"))]


def _check_move(a):
    """Put a task after another (ticket page Move up / Move down): `orch check move <ticket> <task> --after <task>`."""
    _only(a, ("ticket", "check", "after"))
    cid, after = a.get("check"), a.get("after")
    if not all(isinstance(v, str) and CID.fullmatch(v) for v in (cid, after)):
        raise BadRequest("Choose a task.")
    return ["check", "move", _tid(a.get("ticket")), cid], [f"--after={after}"], []


def _check_remove(a):
    _only(a, ("ticket", "check"))
    cid = a.get("check")
    if not (isinstance(cid, str) and CID.fullmatch(cid)):
        raise BadRequest("Choose a task.")
    return ["check", "remove", _tid(a.get("ticket")), cid], [], []


def _check_reopen(a):
    """Open a step again (also a Won't do step): `orch check reopen <ticket> <task>`."""
    _only(a, ("ticket", "check"))
    cid = a.get("check")
    if not (isinstance(cid, str) and CID.fullmatch(cid)):
        raise BadRequest("Choose a task.")
    return ["check", "reopen", _tid(a.get("ticket")), cid], [], []


def _ref_add(a):
    _only(a, ("ticket", "target"))
    return ["ref", "add", _tid(a.get("ticket"))], [], [_text(a.get("target"), "reference")]


def _ref_rm(a):
    _only(a, ("ticket", "n"))
    n = a.get("n")
    if type(n) is not int or n < 1:
        raise BadRequest("Choose a link.")
    return ["ref", "rm", _tid(a.get("ticket")), str(n)], [], []


def _workflow_set(a):
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "workflow.agents_may_finish", "on" if a["on"] else "off"], [], []


def _reviewer_set(a):
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "workflow.reviewer", "on" if a["on"] else "off"], [], []


REVIEWER_KINDS = ("bug", "small_bug", "feature", "small_feature", "other")  # never draft (ORCH-645)
TICKET_KINDS = ("bug", "small_bug", "feature", "small_feature", "draft", "other")


def _reviewer_kinds(a):
    """Settings > Accept small finished work for me > kinds: `orch config set workflow.reviewer_kinds`
    (only a person; draft is refused by orch itself)."""
    _only(a, ("kinds",))
    kinds = a.get("kinds")
    if not isinstance(kinds, list) or any(k not in REVIEWER_KINDS for k in kinds):
        raise BadRequest("Pick kinds from: Bug, Small bug, New feature, Small feature, Other.")
    return ["config", "set", "workflow.reviewer_kinds", ",".join(dict.fromkeys(kinds)) or "none"], [], []


def _ticket_kind(a):
    """What kind of work a ticket is (ORCH-645): `orch ticket kind`."""
    _only(a, ("ticket", "kind"))
    if a.get("kind") not in TICKET_KINDS:
        raise BadRequest("Pick a kind: Bug, Small bug, New feature, Small feature, Draft or design, Other.")
    return ["ticket", "kind", _tid(a.get("ticket")), a["kind"]], [], []


def _auto_reviewer_set(a):
    """Review > Auto Reviewer (ORCH-425): `orch config set workflow.auto_reviewer` (only a person turns it on)."""
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "workflow.auto_reviewer", "on" if a["on"] else "off"], [], []


def _away_set(a):
    """Review > Away (ORCH-425): `orch config set workflow.away` (only a person turns it on)."""
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "workflow.away", "on" if a["on"] else "off"], [], []


# ---- the Manager (ORCH-4697): each click is one `orch manager ...`; the core says who may (the owner, a person)


def _manager_word(v) -> str:
    if not isinstance(v, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", v):
        raise BadRequest("Pick one of the choices shown.")
    return v


def _manager_on(a):
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["manager", "on" if a["on"] else "off"], [], []


def _manager_may(a):
    _only(a, ("task", "level"))
    return ["manager", "may", _manager_word(a.get("task")), _manager_word(a.get("level"))], [], []


def _manager_always(a):
    _only(a, ("line", "on"))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["manager", "always", _manager_word(a.get("line")), "on" if a["on"] else "off"], [], []


def _manager_limit(a):
    _only(a, ("dollars",))
    n = a.get("dollars")
    if type(n) is not int or not 0 <= n <= 500:
        raise BadRequest("Pick whole dollars from 0 to 500.")
    return ["manager", "limit", str(n)], [], []


def _manager_undo(a):
    _only(a, ("id",))
    if not isinstance(a.get("id"), str) or not re.fullmatch(r"m_[0-9a-f]{8}", a["id"]):
        raise BadRequest("There is nothing to undo there.")
    return ["manager", "undo", a["id"]], [], []


def _manager_check(a):
    _only(a, ("task",))
    return ["manager", "check", _manager_word(a.get("task"))], [], []


def _manager_text(a, name) -> str:
    v = a.get(name)
    if not isinstance(v, str) or not v.strip() or len(v) > 200:
        raise BadRequest("Write one sentence of at most 200 characters.")
    return v


def _manager_add(a):
    _only(a, ("what", "when", "may", "model"))
    when = a.get("when")
    if not isinstance(when, str) or not re.fullmatch(r"[a-z]+:[0-9:]{1,10}", when):
        raise BadRequest("Pick when it looks from the choices shown.")
    may, model = _manager_word(a.get("may")), _manager_word(a.get("model"))
    what = _manager_text(a, "what")
    # --what=… so that a sentence that starts with a dash is never read as an option
    return ["manager", "add", f"--what={what}", "--when", when, "--may", may, "--model", model], [], []


def _manager_remove(a):
    _only(a, ("task",))
    return ["manager", "remove", _manager_word(a.get("task"))], [], []


def _manager_setup(a):
    _only(a, ("kind", "picks"))
    picks = a.get("picks")
    if not isinstance(picks, list) or len(picks) > 20:
        raise BadRequest("Pick the tasks you want.")
    lines = []
    for p in picks:
        if not isinstance(p, dict) or type(p.get("n")) is not int or not 1 <= p["n"] <= 20:
            raise BadRequest("Pick the tasks you want.")
        lines.append(f"{p['n']}:{_manager_word(p.get('may'))}")
    return ["manager", "set-up", _manager_word(a.get("kind")), *lines], [], []


def _manager_alone(a):
    _only(a, ("task", "action", "on"))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    task, action = _manager_word(a.get("task")), _manager_word(a.get("action"))
    return ["manager", "alone", task, action, "on" if a["on"] else "off"], [], []


def _reviewer_mode_set(a):
    """Review > Nothing closes by itself (owner, 25 Nov 2026): `orch config set workflow.reviewer_mode propose|accept`;
    only a person turns accept back on (the CLI refuses an agent)."""
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "workflow.reviewer_mode", "propose" if a["on"] else "accept"], [], []


def _pause_resume(a):
    """Review > the paused line > Turn on (W-043): `orch resume`; a plain click, nothing typed."""
    _only(a, ())
    return ["resume"], [], []


def _review_undo(a):
    """Undo what the Reviewer, Auto Reviewer or Away mode did (ORCH-425): `orch review undo <ticket> [q3]`."""
    _only(a, ("ticket", "question"))
    q = a.get("question")
    if q is not None and (not isinstance(q, str) or not re.fullmatch(r"q[0-9]{1,4}", q)):
        raise BadRequest("Choose a question.")
    return ["review", "undo"], [], [_tid(a.get("ticket")), *([q] if q else [])]


def _release_merge_set(a):
    """Settings > Merge releases without my click: `orch config set workflow.release_merge` (only a person)."""
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "workflow.release_merge", "on" if a["on"] else "off"], [], []


def _prepare_set(a):
    """Settings > Limits > Prepare new tickets when I save: `orch config set workflow.prepare_on_save` (ORCH-741)."""
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "workflow.prepare_on_save", "on" if a["on"] else "off"], [], []


def _live_set(a):
    """Settings > Limits > Never more than: null = no limit, else 2 to 20; `orch config set workspace.live_max`."""
    _only(a, ("max",))
    if "max" not in a:
        raise BadRequest("Pick No limit or a number from 2 to 20.")
    v = a["max"]
    if v is None:
        return ["config", "set", "workspace.live_max", "none"], [], []
    if type(v) is not int or not 2 <= v <= 20:
        raise BadRequest("Pick No limit or a number from 2 to 20.")
    return ["config", "set", "workspace.live_max", str(v)], [], []


# ORCH-4150: the settings that were terminal-only, one op for all of them. Each key: what the page may send.
# The core decides who may change it (orch.settingrules, `--by` the signed-in person); this only checks shape.
SETTING_NUMBERS = {
    "workspace.auto_max": (1, 20),
    "workspace.background_max": (1, 64),
    "workspace.live_idle_minutes": (1, 10080),
    "workflow.prepare_daily_limit": (0, 500),
    "workflow.dispatcher_helpers": (1, 20),
    "workflow.budget_cap_percent": (50, 100),  # ORCH-4520: the Queue tab's Use of the weekly budget
    "github.merge_per_hour": (1, 200),
    "github.pr_per_hour": (1, 200),
    "github.comment_per_hour": (1, 200),
    "github.other_per_hour": (1, 200),
}
SETTING_CHOICES = {
    "workspace.ios_builds": ("ci", "here"),
    "workspace.helpers_priority": ("low", "normal"),
    "workflow.reviewer_answers": ("on", "off"),
    "workflow.reviewer_look": ("on", "off"),
    "workflow.decision_first": ("on", "off"),
    "workflow.dispatcher": ("on", "off"),
    "workflow.sort": ("suggest", "off"),
    "diag.report_tickets": ("on", "off"),
    # This workspace > What helpers did (ORCH-4795): the values of orch.config RETENTION_ALLOWED and the two switches
    "insights.keep_days": ("30", "90", "365"),
    "insights.max_mb": ("512", "1024", "2048", "4096"),
    "insights.share_counts": ("on", "off"),
    "insights.share_names": ("on", "off"),
    # Your helper > Model for each kind of work: "auto" = orch picks from the ticket's text
    **{f"notify.{k}": ("on", "off") for k in ("questions", "budget", "logins")},
    **{
        f"models.{k}": ("auto", "haiku", "sonnet", "opus", "fable")
        for k in ("small_bug", "bug", "small_feature", "feature", "draft", "other")
    },
}
_MACHINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}")  # as orch.config._PROTECTED_RE, any case
# Notifications > Quiet hours, as orch.config._QUIET: the page offers whole hours plus a time set at the terminal
_QUIET = re.compile(r"((?:[01]\d|2[0-3]):[0-5]\d)-((?:[01]\d|2[0-3]):[0-5]\d)")


def _setting_set(a):
    """Settings > Limits, Safety rules, Finishing and review (ORCH-4150): `orch config set <key> -- <value>`."""
    _only(a, ("key", "value"))
    key, v = a.get("key"), a.get("value")
    if not isinstance(key, str):
        raise BadRequest("This setting cannot be changed here.")
    if key in SETTING_NUMBERS:
        lo, hi = SETTING_NUMBERS[key]
        if type(v) is not int or not lo <= v <= hi:
            raise BadRequest(f"Pick a number from {lo} to {hi}.")
        v = str(v)
    elif key in SETTING_CHOICES:
        if v not in SETTING_CHOICES[key]:
            raise BadRequest("Pick one of the choices shown.")
    elif key == "notify.quiet":
        m = _QUIET.fullmatch(v) if isinstance(v, str) else None
        if v != "off" and (not m or m[1] == m[2]):
            raise BadRequest("Pick a start and an end, or Off.")
    elif key == "workspace.protected_machines":
        if (
            not isinstance(v, list)
            or len(v) > 20
            or not all(isinstance(m, str) and _MACHINE.fullmatch(m) for m in v)
        ):
            raise BadRequest("Write each machine as a name like shop.example.com, at most 20.")
        v = ",".join(dict.fromkeys(v))  # "" clears the list
    else:
        raise BadRequest("This setting cannot be changed here.")
    return ["config", "set", key], [], [v]


def _record_delete(a):
    """This workspace > What helpers did (ORCH-4795): delete what one ticket's helpers did, step by step; the ticket
    and the counts stay. `orch record delete-detail <ticket>`, a person's own decision."""
    _only(a, ("ticket",))
    return ["record", "delete-detail", _tid(a.get("ticket"))], [], []


ASK_WHEN_LINES, ASK_WHEN_LINE = 30, 200


def _ask_when_set(a, name="ask-when"):
    """What helpers may do > When helpers ask you (ORCH-4150): `orch config ask-when set -- <line>...`; What
    finished work must show (ORCH-4329) is saved the same way: `orch config proof-list set -- <line>...`."""
    _only(a, ("lines",))
    lines = a.get("lines")
    if (
        not isinstance(lines, list)
        or not 1 <= len(lines) <= ASK_WHEN_LINES
        or not all(isinstance(x, str) and 0 < len(x.strip()) <= ASK_WHEN_LINE for x in lines)
    ):
        raise BadRequest(f"Write 1 to {ASK_WHEN_LINES} lines, each under {ASK_WHEN_LINE} characters.")
    return ["config", name, "set"], [], [" ".join(x.split()) for x in lines]


def _ask_when_reset(a, name="ask-when"):
    """Back to orch's default list; the workspace's own list is kept as a copy."""
    _only(a, ())
    return ["config", name, "reset"], [], []


COPY_MODES = ("off", "together", "always")


def _copies_set(a):
    """Separate copies (settings): exactly one of mode | max | setup, each one `orch config set workflow.<key>`.
    The setup command is a command orch runs in a new copy: it travels after `--` as one value, and core
    refuses it from an agent (a person's click only)."""
    _only(a, ("mode", "max", "setup"))
    given = [k for k in ("mode", "max", "setup") if k in a]
    if len(given) != 1:
        raise BadRequest("Change one setting at a time.")
    key = given[0]
    v = a[key]
    if key == "mode":
        if v not in COPY_MODES:
            raise BadRequest("Pick Off, When helpers work together, or Every time.")
        return ["config", "set", "workflow.copies", v], [], []
    if key == "max":
        if type(v) is not int or not 1 <= v <= 20:
            raise BadRequest("Pick a number of copies from 1 to 20.")
        return ["config", "set", "workflow.copies_max", str(v)], [], []
    if not isinstance(v, str) or len(v) > 500 or any(c in v for c in "\r\n\x00"):
        raise BadRequest("Write the command on one line, at most 500 characters.")
    return ["config", "set", "workflow.copy_setup"], [], [v.strip() or "none"]


def _expect(a) -> list[str]:
    """The list's revision the page showed: a list changed meanwhile is refused by core."""
    v = a.get("revision")
    if v is None:  # nothing was ever cut off here: no file yet
        return []
    if type(v) is not int or v < 1:
        raise BadRequest("Reload the page and try again.")
    return ["--expect", str(v)]


_PHONE_ID = re.compile(r"ph_[A-Za-z0-9_-]{1,64}")


def _phone_id(a) -> str:
    v = a.get("phone")
    if not isinstance(v, str) or not _PHONE_ID.fullmatch(v):
        raise BadRequest("That phone is not in the list.")
    return v


def _people_cut(a):
    """Settings > People: this phone is let in no more (a lost phone)."""
    _only(a, ("phone", "revision"))
    return ["people", "cut", _phone_id(a)], _expect(a), []


def _people_let_in(a):
    _only(a, ("phone", "revision"))
    return ["people", "let-in", _phone_id(a)], _expect(a), []


def _diag_set(a):
    """Problem reports (settings): keep the debug log on or off, `orch config set diag.enabled`."""
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "diag.enabled", "on" if a["on"] else "off"], [], []


def _update_auto(a):
    """Settings > About & updates: update orch by itself at a quiet moment, `orch config set update.auto`."""
    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", "update.auto", "on" if a["on"] else "off"], [], []


def _typing_set(a):
    """Settings > Add-ons: may the person type into the helper's screen, a plain `orch config set` (core names the key)."""
    from orch.config import SESSION_TYPING_KEY

    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", SESSION_TYPING_KEY, "on" if a["on"] else "off"], [], []


def _terminal_typing_set(a):
    """Settings > Add-ons: may the person type into the plain terminal (a shell on this computer), its own switch
    apart from the helper's screen (owner, ORCH-261), a plain `orch config set` (core names the key)."""
    from orch.config import TERMINAL_TYPING_KEY

    _only(a, ("on",))
    if type(a.get("on")) is not bool:
        raise BadRequest("Say on or off.")
    return ["config", "set", TERMINAL_TYPING_KEY, "on" if a["on"] else "off"], [], []


def _diag_delete(what):
    def build(a):
        _only(a, ())
        return ["diag", "delete", what], [], []

    return build


def _copies_clean(a):
    """The Clean up now button (settings): `orch copy clean`, the same sweep every start runs."""
    _only(a, ())
    return ["copy", "clean", "--json"], [], []


TRIAGE_LANES = (
    "backlog",
    "todo",
    "working",
    "needs-you",
    "waiting",
    "check",
    "done",
    "wont-do",
    "superseded",
)


def _triage_start(a):
    """Tickets > Triage: `orch triage --start --no-run --lanes <picked>` opens one Triage ticket with the list of
    the picked lanes (core checks the lanes again). The page opens it at once and starts the helper there with
    run.start, as New ticket does (ORCH-1096: starting the helper inside this call kept the page waiting ~30 s)."""
    _only(a, ("lanes",))
    lanes = a.get("lanes")
    if not isinstance(lanes, list) or not lanes or any(x not in TRIAGE_LANES for x in lanes):
        raise BadRequest("Pick at least one lane.")
    picked = [x for x in TRIAGE_LANES if x in lanes]
    return ["triage", "--start", "--no-run", "--json", "--lanes", ",".join(picked)], [], []


def _triage_run(a):
    """Tickets > Triage > Triage now: `orch triage` tidies by fixed rules, no helper (ORCH-4983)."""
    _only(a, ())
    return ["triage", "--json"], [], []


def _triage_undo(a):
    """Undo in the same menu: the last triage's changes go back."""
    _only(a, ())
    return ["triage", "--undo", "--json"], [], []


def _copies_remove_orphaned(a):
    """Remove the copies of a project that is gone or moved (a person's click; changes are saved first when git
    can reach the project, else the copies stay). `ws8` is the 8-character folder name `copies_disk` lists."""
    _only(a, ("ws8",))
    v = a.get("ws8")
    if not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{8}", v):
        raise BadRequest("That is not a copies folder.")
    return ["copy", "remove-orphaned", v, "--json"], [], []


def _copies_ask_update(a):
    _only(a, ("ticket",))
    v = a.get("ticket")
    if not isinstance(v, str) or not TID.fullmatch(v):
        raise BadRequest("That is not a ticket.")
    return ["copy", "ask-update", v, "--json"], [], []


def _copies_approve(a):
    _only(a, ("ticket", "tip", "control_paths", "paths_hash"))
    tid, tip, count = a.get("ticket"), a.get("tip"), a.get("control_paths")
    if (
        not isinstance(tid, str)
        or not TID.fullmatch(tid)
        or not isinstance(tip, str)
        or not re.fullmatch(r"[0-9a-f]{40,64}", tip)
        or type(count) is not int
        or count < 0
        or not isinstance(a.get("paths_hash"), str)
        or not re.fullmatch(r"[0-9a-f]{8}", a["paths_hash"])
    ):
        raise BadRequest("Review the copy again before bringing it back.")
    # What the person saw travels with the click; the core compares it with the copy as it is now.
    shown = ["--approve-tip", tip, "--control-paths", str(count), "--paths-hash", a["paths_hash"]]
    return ["copy", "retry", tid, *shown, "--json"], [], []


def _copies_retry(a):
    """Try again (settings), for a copy kept because git was interrupted: `orch copy retry <ticket>` (core
    removes the stale lock file of that copy and cleans it; a person's click only)."""
    _only(a, ("ticket",))
    v = a.get("ticket")
    if not isinstance(v, str) or not TID.fullmatch(v):
        raise BadRequest("That is not a ticket.")
    return ["copy", "retry", v, "--json"], [], []


def _ticket_field(a):
    """One add-on field: `orch ticket set <id> <addon>.<field> -- <value>` (core types and checks it; empty clears).
    The add-on must be on here (checked in run_op)."""
    _only(a, ("ticket", "addon", "field", "value", "if_revision"))
    addon, field = a.get("addon"), a.get("field")
    if not (isinstance(addon, str) and ADDON.fullmatch(addon) and addon not in RESERVED):
        raise BadRequest("That is not an add-on.")
    if not (isinstance(field, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", field)):
        raise BadRequest("That is not a field.")
    rev = _rev(a.get("if_revision"))
    flags = [f"--if-revision={rev}"] if rev is not None else []
    return (
        ["ticket", "set", _tid(a.get("ticket")), f"{addon}.{field}"],
        flags,
        [_text(a.get("value"), "value", empty=True)],
    )


def _log(a):
    _only(a, ("ticket", "text"))
    return ["log", _tid(a.get("ticket"))], [], [_text(a.get("text"))]


def _chat_say(a):
    """The person writes in Chat (history by "you", via dashboard; the background host starts the helper).
    With `ticket`: in that ticket's chat on the Chats page (a chat line on the ticket, handed to its helper)."""
    _only(
        a,
        ("text", "new", "ticket", "files", "chat", "id", "mentions", "on", "model", "fresh", "work", "talk"),
    )
    if a.get("ticket") is not None:
        if (
            _flag(a.get("new"))
            or a.get("files")
            or a.get("chat")
            or a.get("id")
            or a.get("mentions")
            or a.get("on")
        ):
            raise BadRequest("A ticket chat has no new conversation and no files here.")
        # ORCH-7040: work = a finished or closed ticket starts again with these words (orch.again)
        # talk = it asks for nothing: the ticket stays as it is
        if _flag(a.get("work")) and _flag(a.get("talk")):
            raise BadRequest("Words start the work or they do not.")
        more = ["--work"] if _flag(a.get("work")) else ["--talk"] if _flag(a.get("talk")) else []
        return ["chat", "say"], ["--ticket", _tid(a.get("ticket")), *more], [_text(a.get("text"))]
    if a.get("work") is not None or a.get("talk") is not None:
        raise BadRequest("Only a ticket starts again.")
    # files: names already attached to the Chat ticket (ticket.attach first, as the ticket page does)
    files = a.get("files") or []
    if not isinstance(files, list) or len(files) > 10:
        raise BadRequest("A Chat message takes up to 10 files.")
    flags = ["--new"] if _flag(a.get("new")) else []
    if a.get("chat") is not None and not flags:  # ORCH-4585: write in this chat of the list
        flags.append("--chat=" + _mid(a.get("chat"), "chat"))
    if a.get("id") is not None:  # the page's own id: a send tried twice is kept once
        mid = a.get("id")
        if not isinstance(mid, str) or not re.fullmatch(r"m_[a-z0-9]{16}", mid):
            raise BadRequest("That is not a message id.")
        flags.append("--id=" + mid)
    for name in files:
        # one argv item, even for a name that starts with "-"
        flags.append("--file=" + _text(name, "file name", limit=255))
    # ORCH-4588: picks from the @ list; what a new chat works on and the model it answers on
    mentions = a.get("mentions") or []
    if not isinstance(mentions, list) or len(mentions) > 8:
        raise BadRequest("A Chat message takes up to 8 mentions.")
    for m in mentions:
        flags.append("--mention=" + _pick(m, MENTION_KINDS))
    on = a.get("on")
    if on is not None:
        if not isinstance(on, dict):
            raise BadRequest("That is not a ticket or a space.")
        flags.append("--on=" + _pick(on, ("ticket", "space")))
        if _flag(on.get("anyway")):
            flags.append("--anyway")
    if a.get("model") is not None:
        flags.append("--model=" + _chat_model_word(a.get("model")))
    if a.get("fresh") is not None:  # Start a fresh chat: from this chat, with a new helper session
        if "--new" not in flags:
            raise BadRequest("A fresh chat is a new chat.")
        flags.append("--fresh=" + _mid(a.get("fresh"), "chat"))
    return ["chat", "say"], flags, [_text(a.get("text"), empty=bool(files))]


def _chat_start(a, sub="start"):
    """Start the work again, on the line under a message in a finished or closed ticket's chat (ORCH-7040)."""
    _only(a, ("ticket", "id"))
    mid = a.get("id")
    if not isinstance(mid, str) or not re.fullmatch(r"m_[a-z0-9]{16}", mid):
        raise BadRequest("That is not a message id.")
    return ["chat", sub, _tid(a.get("ticket")), mid], [], []


def _chat_unstart(a):
    """Undo of exactly that start."""
    return _chat_start(a, "unstart")


MENTION_KINDS = ("ticket", "space", "workspace", "person", "helper")
_PICK_ID = re.compile(r"(t|s|ws|pr)_[a-z0-9]{4,32}")
CHAT_MODELS = ("auto", "fast", "best", "haiku", "sonnet", "opus")


def _pick(m, kinds) -> str:
    """kind:id of a pick from the @ list (core checks it again)."""
    if not isinstance(m, dict) or m.get("kind") not in kinds or not isinstance(m.get("id"), str):
        raise BadRequest("That is not something to mention.")
    if not _PICK_ID.fullmatch(m["id"]):
        raise BadRequest("That is not something to mention.")
    return m["kind"] + ":" + m["id"]


def _chat_model_word(v) -> str:
    if v not in CHAT_MODELS:
        raise BadRequest("Pick auto, fast, best, haiku, sonnet or opus.")
    return v


def _chat_on(a):
    """ORCH-4588: a chat works on a ticket or a space ({kind, id, anyway}), or on nothing (leave)."""
    _only(a, ("chat", "kind", "id", "anyway", "leave"))
    cid = _mid(a.get("chat"), "chat")
    if _flag(a.get("leave")):
        return ["chat", "on", cid], ["--leave"], []
    target = _pick({"kind": a.get("kind"), "id": a.get("id")}, ("ticket", "space"))
    ref = target.split(":", 1)[1] if a.get("kind") == "ticket" else target
    return ["chat", "on", cid], ["--anyway"] if _flag(a.get("anyway")) else [], [ref]


def _chat_model(a):
    _only(a, ("chat", "model"))
    return ["chat", "model", _mid(a.get("chat"), "chat")], [], [_chat_model_word(a.get("model"))]


TICKET_CHAT_READER = "dashboard"  # data.DASHBOARD_READER: one read mark for this computer's dashboard


def _chat_read(a):
    """The person opened a ticket chat on the Chats page: its unread count starts again from now. With
    `workspace` it is the conversation with that workspace (O-18: its messages are the ones that count)."""
    _only(a, ("ticket", "workspace"))
    ws = a.get("workspace")
    if ws is not None:
        if "ticket" in a or not isinstance(ws, str) or not re.fullmatch(r"ws_[a-z0-9]{10}", ws):
            raise BadRequest("That is not a workspace.")
        return ["chat", "read", ws], [], []
    return ["chat", "read", _tid(a.get("ticket"))], ["--reader", TICKET_CHAT_READER], []


def _mid(v, what="message") -> str:
    if not isinstance(v, str) or not re.fullmatch(r"m_[a-z0-9]{10,64}", v):
        raise BadRequest(f"That is not a {what} id.")
    return v


# ORCH-4590: a connection or key card in Chat. Delete and its Undo are ops (the person's grant, PERSON_GRANT_OPS);
# Show and Copy are the route /api/chat/key (chat_key below): the value is never in a click's kept answer.
CHAT_KEY_ID = re.compile(r"ck_[0-9a-f]{16}")


def _chat_key_id(v) -> str:
    if not isinstance(v, str) or not CHAT_KEY_ID.fullmatch(v):
        raise BadRequest("That is not a card.")
    return v


def _chat_key_delete(a):
    _only(a, ("id", "undo"))
    return ["chat", "kept", _chat_key_id(a.get("id")), "undo" if _flag(a.get("undo")) else "delete"], [], []


def chat_key(root: Path, orch_bin: str | None, args, session: bool) -> tuple[int, str, dict | None]:
    """Show or Copy on a card (POST /api/chat/key): `orch chat kept <id> show|copy --json` with the person's
    grant, the value read from its answer and handed only to this request (never logged, never kept as a click's
    answer, never in the state). The server checks first that it is the owner's own session, not an add-on page."""
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    _only(args, ("id", "how"))
    if not session:
        raise NeedsPerson(SIGNIN)
    cid, how = _chat_key_id(args.get("id")), args.get("how")
    if how not in ("show", "copy"):
        raise BadRequest("Show or copy.")
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    env, fds = _person_env(root, orch_bin, "chat.key.show", session)
    try:
        r = _run_with_fds(
            [*argv0(orch_bin), "chat", "kept", cid, how, "--by", actor(root), "--json"],
            fds,
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=30,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Please try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0 and isinstance(out, dict) and isinstance(out.get("value"), str):
        return 200, "", {"value": out["value"]}
    msg = out.get("error") if isinstance(out, dict) else None
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, str(msg)[:300], None


COPY_CODE = ("sync", "copy-code")


def copy_code(root: Path, orch_bin: str | None, args, session: bool) -> tuple[int, str, dict | None]:
    """ORCH-5201: the recovery code of the encrypted copy (POST /api/copy-code), for the owner's own session only.
    `orch sync act copy-code` as the person; like chat_key, the value goes to this request alone."""
    if args != {}:
        raise BadRequest("This takes no arguments.")
    if not session:
        raise NeedsPerson(SIGNIN)
    addon, verb = COPY_CODE
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if not _addon_is_on(root, orch_bin, addon):
        raise BadRequest("Backup is off here. Turn it on in Settings > Add-ons first.")
    try:
        r = _run(
            [*argv0(orch_bin), addon, "act", verb, "--by", actor(root), "--json", "--", addon],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=30,
            stdin=subprocess.DEVNULL,
            env=human_env(root, orch_bin),
        )
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Please try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0 and isinstance(out, dict) and isinstance(out.get("value"), str):
        return 200, "", {"value": out["value"]}
    msg = out.get("error") if isinstance(out, dict) else None
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, str(msg)[:300], None


# ORCH-4585: what the person does to a chat in the list (rename, pin, delete with Undo, read), to an answer
# (Good / Not good, Try again) and making a chat a ticket, a space or an epic (and Undo right after).
def _chat_name(a):
    _only(a, ("chat", "title"))
    return (
        ["chat", "name", _mid(a.get("chat"), "chat")],
        [],
        [_text(a.get("title"), "name", empty=True, limit=80)],
    )


def _chat_pin(a):
    _only(a, ("chat", "on"))
    return ["chat", "pin", _mid(a.get("chat"), "chat")], [] if _flag(a.get("on", True)) else ["--off"], []


def _chat_delete(a):
    _only(a, ("chat", "undo"))
    return ["chat", "delete", _mid(a.get("chat"), "chat")], ["--undo"] if _flag(a.get("undo")) else [], []


def _chat_seen(a):
    _only(a, ("chat",))
    return ["chat", "seen", _mid(a.get("chat"), "chat")], [], []


def _chat_rate(a):
    _only(a, ("id", "value"))
    if a.get("value") not in ("good", "bad", "none"):
        raise BadRequest("Say good, bad or none.")
    return ["chat", "rate", _mid(a.get("id")), a["value"]], [], []


def _chat_again(a):
    _only(a, ("id",))
    return ["chat", "again", _mid(a.get("id"))], [], []


def _chat_card(a):
    _only(a, ("chat",))
    return ["chat", "card", _mid(a.get("chat"), "chat")], [], []


def _chat_make(a):
    _only(a, ("chat", "kind", "title", "steps"))
    kind = a.get("kind", "ticket")
    if kind not in ("ticket", "space", "epic"):
        raise BadRequest("Make a ticket, a space or an epic.")
    flags = ["--kind", kind]
    if a.get("title") is not None:
        flags.append("--title=" + _text(a.get("title"), "title", limit=200))
    steps = a.get("steps") or []
    if not isinstance(steps, list) or len(steps) > 8:
        raise BadRequest("An epic takes up to 8 tickets.")
    for step in steps:
        flags.append("--step=" + _text(step, "ticket", limit=200))
    return ["chat", "make", _mid(a.get("chat"), "chat")], flags, []


def _chat_unmake(a):
    _only(a, ("chat",))
    return ["chat", "unmake", _mid(a.get("chat"), "chat")], [], []


def _chat_make_ticket(a):
    _only(a, ("id",))
    mid = a.get("id")
    if not isinstance(mid, str) or not re.fullmatch(r"m_[a-z0-9]{10,64}", mid):
        raise BadRequest("That is not a message id.")
    return ["chat", "make-ticket", mid], [], []


def _chat_move(a):
    """ORCH-3060: Move / Undo under an item in Chat and the answers of its "Where does this go?" card: to a
    ticket (id), "chat" (Keep in Chat) or "new" (a new ticket, `title` or the item's summary)."""
    _only(a, ("id", "to", "title"))
    mid, to = a.get("id"), a.get("to")
    if not isinstance(mid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", mid):
        raise BadRequest("That is not an item id.")
    where = to if to in ("chat", "new") else _tid(to)
    flags = []
    if a.get("title") is not None:
        if where != "new":
            raise BadRequest("A title goes with a new ticket.")
        flags = [f"--title={_text(a.get('title'), 'title', limit=200)}"]  # a title may start with "-"
    return ["chat", "move", mid, where], flags, []


# ORCH-4001: the Inbox. Items and groups are put, made into a ticket, deleted (bin, 7 days) and restored.
INBOX_REF = re.compile(r"(m_[a-z0-9]{16}|b_[a-z0-9]{6,32})")
INBOX_ITEMS_MAX = 100
INBOX_RULE_SOURCES = ("webhook", "workspace", "mail", "tool", "phone")  # inbox_space.RULE_SOURCES


def _inbox_items(a, groups: bool = True) -> list[str]:
    items = a.get("items")
    if not isinstance(items, list) or not items or len(items) > INBOX_ITEMS_MAX:
        raise BadRequest("Pick the items.")
    for x in items:
        if not isinstance(x, str) or not INBOX_REF.fullmatch(x) or (not groups and x.startswith("b_")):
            raise BadRequest("That is not an Inbox item.")
    return list(dict.fromkeys(items))


def _inbox_put(a):
    _only(a, ("items", "ticket"))
    return ["inbox", "put"], [], [*_inbox_items(a), _tid(a.get("ticket"))]


def _inbox_new(a):
    _only(a, ("items", "title"))
    flags = []
    if a.get("title") is not None:
        flags = [f"--title={_text(a.get('title'), 'title', empty=True, limit=200)}"]
    return ["inbox", "new"], flags, _inbox_items(a)


def _inbox_delete(a):
    _only(a, ("items",))
    return ["inbox", "delete"], [], _inbox_items(a)


def _inbox_restore(a):
    _only(a, ("items",))
    return ["inbox", "restore"], [], _inbox_items(a, groups=False)


def _inbox_back(a):
    """ORCH-4002: Undo of a put (the strip's Undo, the toast after Put on): back to waiting in the Inbox."""
    _only(a, ("items",))
    return ["inbox", "back"], [], _inbox_items(a)


def _inbox_sid(v) -> str:
    if not isinstance(v, str) or not SID.fullmatch(v):
        raise BadRequest("Pick a space.")
    return v


def _inbox_space(a):
    """ORCH-6223: give items to a space; `space` null takes them out of it."""
    _only(a, ("items", "space"))
    if a.get("space") is None:
        return ["inbox", "space"], ["--out"], _inbox_items(a)
    return ["inbox", "space"], [], [*_inbox_items(a), _inbox_sid(a["space"])]


def choose_now(root: Path, orch_bin: str, tid) -> threading.Thread | None:
    """ORCH-6421: title, tasks and choices of a new ticket (`orch ticket choices <id> --fill`), in the background:
    the ticket is there at once and never waits for it. Core keeps the limits and always writes an answer.
    ORCH-7021: `--start`: the same command then starts it in this person's name when their page did not (a locked
    phone, a closed tab)."""
    if not isinstance(tid, str) or not TID.fullmatch(tid):
        return None
    try:
        # both now: the thread does not know whose request it was
        env, who = human_env(root, orch_bin), actor(root)
    except Exception:  # noqa: BLE001  the ticket is saved; the page says no plan came back
        return None

    def work():
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            _run(
                [*argv0(orch_bin), "ticket", "choices", tid, "--fill", "--start", "--by", who, "--json"],
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2100,  # it stays while the person changes the ticket (choices.AWAY_MAX)
                check=False,
            )

    t = threading.Thread(target=work, daemon=True, name="ticket-choices")
    t.start()
    return t


_SORT_ONE = threading.Lock()  # core runs one pass at a time and a second one returns at once: here it waits
_SORT_NEXT = threading.Lock()  # held by the one that waits; it takes what every later click gave too


def sort_now(root: Path, orch_bin: str) -> threading.Thread | None:
    """ORCH-6223: the space looks at once at what a person just gave it (`orch chat sort --spaces`), also when no
    loop runs. In the background: the click's answer does not wait. Core keeps the limits."""
    from .relaypull import env_for

    if not _SORT_NEXT.acquire(blocking=False):
        return None
    try:
        env = env_for(root, orch_bin)
    except Exception:
        _SORT_NEXT.release()
        raise

    def work():
        with _SORT_ONE:
            _SORT_NEXT.release()
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                _run(
                    [*argv0(orch_bin), "chat", "sort", "--spaces", "--json"],
                    cwd=root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=300,
                    check=False,
                )

    t = threading.Thread(target=work, daemon=True, name="inbox-sort")
    t.start()
    return t


def _inbox_through(a):
    """ORCH-6223: Let it through."""
    _only(a, ("items",))
    return ["inbox", "through"], [], _inbox_items(a)


def _inbox_gatekeeper(a):
    _only(a, ("on",))
    if not isinstance(a.get("on"), bool):
        raise BadRequest("Say on or off.")
    return ["inbox", "gatekeeper"], [], ["on" if a["on"] else "off"]


def _inbox_level(a):
    _only(a, ("space", "level"))
    if a.get("level") not in ("suggest", "sort", "start"):
        raise BadRequest("Pick Suggest, Sort or Sort and start.")
    return ["inbox", "level"], [], [_inbox_sid(a.get("space")), a["level"]]


def _sender(v) -> str:
    if _text(v, "sender", limit=300).startswith("-"):  # it goes to orch as an option's value
        raise BadRequest("Pick the sender.")
    return v


def _inbox_rule(a):
    """ORCH-6223: Always for this sender (the sender of `item`); `space` null takes it back. `forget`
    [source, sender] drops a rule from the list in Settings, where its item may be long gone."""
    _only(a, ("item", "space", "forget", "address", "sender", "only_sender"))
    if a.get("forget") is not None:
        f = a["forget"]
        if set(a) != {"forget"} or not isinstance(f, list) or len(f) != 2 or f[0] not in INBOX_RULE_SOURCES:
            raise BadRequest("Pick the sender.")
        return ["inbox", "rules"], ["--forget", f[0], _sender(f[1])], []
    if a.get("address") is not None:
        # ORCH-7007: one own mail address (there only one `sender`) from the list in Settings
        if "item" in a or "only_sender" in a:
            raise BadRequest("Pick the address.")
        to = _sender(a["address"])
        who = ["--sender", _sender(a["sender"])] if a.get("sender") is not None else []
        if a.get("space") is None:
            return ["inbox", "rules"], ["--forget-address", to, *who], []
        return ["inbox", "rules"], ["--address", to, _inbox_sid(a["space"]), *who], []
    if "sender" in a or a.get("only_sender", False) not in (True, False):
        raise BadRequest("Pick the sender.")
    item = _inbox_items({"items": [a.get("item")]}, groups=False)[0]
    who = ["--only-sender"] if a.get("only_sender") else []
    if a.get("space") is None:
        return ["inbox", "rules"], ["--not-always", item, *who], []
    return ["inbox", "rules"], ["--always", item, _inbox_sid(a["space"]), *who], []


INBOX_WS = re.compile(r"ws_[a-z0-9]{10}")
INBOX_CONTEXT_MAX = 200_000  # a pasted mail


def _inbox_context(a) -> str:
    v = a.get("context")
    return "" if v is None else _text(v, "text", empty=True, limit=INBOX_CONTEXT_MAX)


def _inbox_forward(a):
    """ORCH-6211: the person sends items to other workspaces (the window, or Send on a proposal). The added
    text goes on stdin, never in the argv."""
    _only(a, ("items", "to", "note", "context", "delete"))
    to = a.get("to")
    if not isinstance(to, list) or not to or len(to) > 20:
        raise BadRequest("Pick a workspace.")
    if any(not isinstance(x, str) or not INBOX_WS.fullmatch(x) for x in to):
        raise BadRequest("That is not a workspace.")
    flags = [f"--to={x}" for x in dict.fromkeys(to)]
    if a.get("note") is not None:
        flags.append(f"--note={_text(a.get('note'), 'note', empty=True, limit=500)}")
    if _inbox_context(a):  # checked here, sent on stdin (new_ticket_input)
        flags.append("--context-stdin")
    if a.get("delete") is True:
        flags.append("--delete")
    return ["inbox", "forward"], flags, _inbox_items(a)


INBOX_SORT_SOURCES = ("phone", "computer", "mail", "webhook", "tool", "workspace")


def _inbox_sort(a):
    """ORCH-4002, Settings > Inbox: one row's switch and level (a row may stand for two sources: Other apps)."""
    _only(a, ("sources", "on", "sure"))
    src = a.get("sources")
    if not isinstance(src, list) or not 1 <= len(src) <= len(INBOX_SORT_SOURCES):
        raise BadRequest("Pick a source.")
    if any(x not in INBOX_SORT_SOURCES for x in src):
        raise BadRequest("That is not an Inbox source.")
    if not isinstance(a.get("on"), bool):
        raise BadRequest("Say on or off.")
    flags = []
    sure = a.get("sure")
    if sure is not None:
        if not isinstance(sure, int) or isinstance(sure, bool) or not 50 <= sure <= 100:
            raise BadRequest("Pick a level from 50 to 100.")
        flags = [f"--sure={sure}"]
    return ["inbox", "sort"], flags, [*dict.fromkeys(src), "on" if a["on"] else "off"]


def inbox_drop(root: Path, orch_bin: str | None, args, session: bool = False) -> tuple[int, str, dict | None]:
    """Drag and drop onto the Inbox page (ORCH-4001): words and files become one group, each file through
    `orch inbox drop --stdin` (kept as it is), the words in the first call. The person's own way in.
    ticket (ORCH-4281, the drop place on a ticket page): the whole group then goes on that ticket as ONE note with
    all its files (`orch inbox put <group> <ticket> --to-closed`), also on a closed (it stays closed) or working ticket."""
    import secrets

    if not isinstance(args, dict) or set(args) - {"text", "files", "ticket"}:
        raise BadRequest("That drop could not be read. Try again.")
    tid = _tid(args["ticket"]) if args.get("ticket") is not None else None
    text = args.get("text")
    text = _text(text, "text", empty=True) if text is not None else ""
    given = args.get("files") or []
    if not isinstance(given, list):
        raise BadRequest("Those files could not be read.")
    files, refused = [], []
    for f in given:  # ORCH-6543: one refused file never takes the good ones of the same drop with it
        try:
            files += attachments("ticket.attach", {"files": [f]})
        except BadRequest as e:
            refused.append(str(e))
    if not text.strip() and not files:
        raise BadRequest(refused[0] if refused else "Drop a file or write something.")
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if orch_bin == SELF and not session:
        raise NeedsPerson(SIGNIN)
    group = "b_" + secrets.token_hex(8)
    calls: list[tuple[list[str], bytes | None]] = []
    if text.strip():  # the words are their own item of the group: their own call, never lost with a file
        calls.append((["--text-stdin"], text.encode("utf-8")))  # on stdin, never in the argv (ORCH-4172 L1)
    for name, raw in files:
        calls.append(([f"--stdin={name}"], raw))
    out: dict = {"batch": group, "items": [], "failed": refused}
    for flags, raw in calls:
        r = None
        try:
            r = _run(
                [
                    *argv0(orch_bin),
                    "inbox",
                    "drop",
                    *flags,
                    f"--group={group}",
                    "--by",
                    actor(root),
                    "--json",
                ],
                check=False,
                cwd=root,
                capture_output=True,
                input=raw if raw is not None else b"",
                timeout=60,
                env=human_env(root, orch_bin),
            )
            got = json.loads(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else None
        except (subprocess.TimeoutExpired, OSError, ValueError):
            got = None
        if isinstance(got, dict) and isinstance(got.get("items"), list):
            out["items"] += got["items"]
        else:
            err = r.stderr.decode("utf-8", "replace") if r is not None and isinstance(r.stderr, bytes) else ""
            why = (err.strip().splitlines() or [""])[0]
            out["failed"].append(why.removeprefix("Refused: ")[:200] or "That file could not be dropped.")
    if not out["items"]:
        return 422, (out["failed"] or ["That did not work."])[0], None
    if tid:
        r = None
        try:
            r = _run(
                [*argv0(orch_bin), "inbox", "put", group, tid, "--to-closed", "--by", actor(root), "--json"],
                check=False,
                cwd=root,
                capture_output=True,
                timeout=60,
                env=human_env(root, orch_bin),
            )
            put = json.loads(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else None
        except (subprocess.TimeoutExpired, OSError, ValueError):
            put = None
        if not isinstance(put, dict):
            # the drop is kept in the Inbox (nothing lost); the page says so and links there
            out["put_failed"] = (
                "It is kept in the Inbox, but it could not be put on the ticket. Put it there from the Inbox."
            )
        else:
            out["put"] = put
    return 200, "", out


def _run_start(a):
    """Start a helper on the ticket: continue its last conversation, or fresh; the Start choice (ORCH-362) can
    name the tool (`--agent`, a name from `orch agents`); orch refuses a tool it does not know.
    prepare: Save without starting (ORCH-738) only prepares the ticket; it goes alone, with no other flag."""
    _only(a, ("ticket", "fresh", "take_over", "agent", "prepare", "priority"))
    if _flag(a.get("prepare")):
        if any(a.get(k) is not None for k in ("fresh", "take_over", "agent")):
            raise BadRequest("Prepare goes alone: no tool, fresh start or take-over with it.")
        return ["run", "start", _tid(a.get("ticket"))], ["--prepare"], []
    flags = (["--fresh"] if _flag(a.get("fresh")) else []) + (
        ["--take-over"] if _flag(a.get("take_over")) else []
    )
    agent = a.get("agent")
    if agent is not None:
        if not isinstance(agent, str) or not AGENT.fullmatch(agent):
            raise BadRequest("That is not a tool name.")
        flags += ["--agent", agent]
    prio = a.get("priority")  # ORCH-4520: the Queue tab's Put first in line, when every helper place is taken
    if prio is not None:
        if prio not in ("high", "normal", "low"):
            raise BadRequest("The priority is high, normal or low.")
        flags.append(f"--priority={prio}")
    return ["run", "start", _tid(a.get("ticket"))], flags, []


PR_ADDRESS = re.compile(r"https://github\.com/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/pull/[0-9]{1,9}")


def _wait_other(a):
    """A wait for a pull request or for something outside (`orch wait <id> --on pr:<url>|external:<words>`). The
    core refuses a pull request the ticket does not link or that is finished."""
    _only(a, ("ticket", "on", "also", "kind"))
    on, kind = a.get("on"), a["kind"]
    if kind == "pr":
        good = isinstance(on, str) and PR_ADDRESS.fullmatch(on)
    else:
        good = kind == "external" and _page_wait({"kind": kind, "ref": on})
    if not good:
        raise BadRequest("Pick what it waits for.")
    return (
        ["wait", _tid(a.get("ticket"))],
        [f"--on={kind}:{on}"] + (["--also"] if _flag(a.get("also")) else []),
        [],
    )


def _ticket_wait(a):
    """ORCH-4520, the Queue tab: start this ticket after another one (`orch wait <id> --on ticket:<ref> --event
    review|done`), or no longer wait (`--clear`: it is back in To do). The core refuses a loop, itself, a Dropped
    ticket and an event that already happened. workspace (its id) and also (keep the waits it has): Undo sets
    every wait again as it was (ORCH-4846). clear with on (and workspace) takes only that wait away; the ticket
    keeps the others (ORCH-5474: Change what it waits for). kind pr or external: on is the pull request's address
    or the words of the outside thing, so Undo of a move sets those again too (ORCH-5706)."""
    _only(a, ("ticket", "on", "event", "clear", "workspace", "also", "kind"))
    if a.get("kind") is not None:
        return _wait_other(a)
    tid = _tid(a.get("ticket"))
    on, ws = a.get("on"), a.get("workspace")
    clear = _flag(a.get("clear"))
    if clear and (a.get("event") is not None or a.get("also") is not None or (on is None and ws is not None)):
        raise BadRequest("Clear goes alone, or with the one ticket it no longer waits for.")
    if clear and on is None:
        return ["wait", tid], ["--clear"], []
    if not (isinstance(on, str) and TICKET_REF.fullmatch(on)):
        raise BadRequest("Pick the ticket it starts after.")
    if clear:
        flags = ["--clear", f"--on=ticket:{on}"]
    else:
        event = a.get("event", "review")
        if event not in START_WHEN_EVENTS:
            raise BadRequest("It starts when the other ticket is in Review or Done.")
        flags = [f"--on=ticket:{on}", f"--event={event}"]
    if ws is not None:
        if not (isinstance(ws, str) and WORKSPACE_ID.fullmatch(ws)):
            raise BadRequest("That is not a workspace.")
        flags.append(f"--workspace={ws}")
    if _flag(a.get("also")):
        flags.append("--also")
    return ["wait", tid], flags, []


def _session_reopen(a):
    """Reopen an earlier session of the ticket: the helper starts and continues that conversation (a person only;
    orch refuses while a helper works on the ticket, or when the conversation is not on this computer)."""
    _only(a, ("ticket", "session"))
    sid = a.get("session")
    if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", sid):
        raise BadRequest("That is not a session id.")
    return ["run", "start", _tid(a.get("ticket"))], ["--session", sid], []


SESSION_KINDS = ("empty", "chat", "terminal", "manager")  # core sessions.KINDS (ORCH-364)
SESSION_MODES = ("ask", "edits", "auto", "full")  # core sessionmode.MODES (ORCH-818)
NUMBERED_KINDS = ("empty", "terminal")  # several of each, numbered (core sessions.NUMBERED, ORCH-3976)


def _session_new(a):
    """The New menu of the live bar and the wall: a session without a ticket (empty helper, chat helper, plain
    terminal, Manager), through the core's one start path, on the tool and model picked (Runs on). A second New
    of the same kind goes to the one that is open."""
    _only(a, ("kind", "permissions", "model", "agent", "another", "session"))
    if a.get("kind") not in SESSION_KINDS:
        raise BadRequest("Choose an empty helper, a chat helper, a plain terminal or the Manager.")
    flags: list[str] = []
    target = [a["kind"]]
    another, sid = a.get("another"), a.get("session")
    if another is not None and not isinstance(another, bool):
        raise BadRequest("another is yes or no.")
    if another and sid is not None:
        raise BadRequest("Open another one or go to this one, not both.")
    if another:  # ORCH-3976: a new empty helper or plain terminal next to the open ones
        if a["kind"] not in NUMBERED_KINDS:
            raise BadRequest("There is only one of this session.")
        flags.append("--another")
    elif sid is not None:  # ORCH-3976: this one (its id), e.g. Plain terminal 2
        target = [_tid(sid)]
    model, agent = a.get("model"), a.get("agent")
    if (model is not None or agent is not None) and a["kind"] == "terminal":
        raise BadRequest("A plain terminal runs no helper: start it without a tool or model.")
    if model is not None:
        if model not in MODELS or model == "auto":  # ORCH-710, ORCH-1660: the Runs on row's model
            raise BadRequest("Pick Sonnet, Opus, Haiku or Fable.")
        flags += ["--model", model]
    if agent is not None:  # ORCH-1660: the Runs on row's tool, a name from `orch agents`
        if not isinstance(agent, str) or not AGENT.fullmatch(agent):
            raise BadRequest("That is not a tool name.")
        flags += ["--agent", agent]
    mode = a.get("permissions")
    if mode is not None:
        # ORCH-818: the Start choice's permission mode; the core refuses one the workspace does not allow, and a
        # raise without the signed-in person's grant (SESSION_GRANT_OPS)
        if mode not in SESSION_MODES or a["kind"] == "terminal":
            raise BadRequest("Choose a permission mode the helper knows.")
        flags += ["--permission-mode", mode]
    return ["session", "new", *target], flags, []


def _run_send(a):
    _only(a, ("ticket", "text"))
    return ["run", "send"], [], [_tid(a.get("ticket")), _text(a.get("text"), "message")]


def _run_continue(a):
    """Send in a stopped helper's chat (ORCH-3272): the message is queued and the helper goes on with its saved
    conversation, in one step (`orch run continue`); the client id makes a retry safe."""
    _only(a, ("ticket", "text", "id"))
    cid = a.get("id")
    if not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", cid):
        raise BadRequest("That is not a message id.")
    # --background (ORCH-3531): the answer comes once the message is queued; the helper starts right after
    return (
        ["run", "continue", _tid(a.get("ticket"))],
        ["--id", cid, "--background"],
        [_text(a.get("text"), "message")],
    )


def _run_local(a):
    """A line that starts with "!" in a stopped helper's chat (ORCH-3272): it runs on this computer as its own
    job (`orch run local`), only with the signed-in person's grant (PERSON_GRANT_OPS)."""
    _only(a, ("ticket", "text"))
    return ["run", "local", _tid(a.get("ticket"))], [], [_text(a.get("text"), "command", limit=1001)]


def _chat_term(a):
    """Run here on a command in a helper's chat message (ORCH-4307, draft A of ORCH-4303): `orch run here
    <ticket> -- <line>`. The core opens a terminal of its own with the line waiting for the person's Enter
    there (a one-time code, the workspace folder), as a card's Run in terminal (card.term). A person-grant op, the
    owner's own sign-in only."""
    _only(a, ("ticket", "text"))
    return ["run", "here", _tid(a.get("ticket"))], [], [_text(a.get("text"), "command", limit=1001)]


def _chat_term_stop(a):
    """Stop in a chat Run here terminal's header (ORCH-4307): Ctrl+C into that job's own window only."""
    _only(a, ("ticket", "job"))
    job = a.get("job")
    if not isinstance(job, str) or not re.fullmatch(r"j_[a-z0-9]{10}", job):
        raise BadRequest("That is not a command of this ticket.")
    return ["run", "here-stop", _tid(a.get("ticket")), job], [], []


def _run_local_stop(a):
    _only(a, ("ticket", "job"))
    job = a.get("job")
    if not isinstance(job, str) or not re.fullmatch(r"j_[a-z0-9]{10}", job):
        raise BadRequest("That is not a command of this ticket.")
    return ["run", "local-stop", _tid(a.get("ticket")), job], [], []


def _card_once(a):
    """Run once on a run card with a command orch did not check (ORCH-3274): `orch run once <ticket> <q>
    --digest D --confirmed --via dashboard`, only with the signed-in person's grant; it starts a job the chat
    shows, and the card is answered when it ends with exit 0."""
    _only(a, ("ticket", "key", "digest", "confirmed"))
    key = a.get("key")
    if not (isinstance(key, str) and REVIEW_KEY.fullmatch(key)) or key == "review":
        raise BadRequest("That is not a card.")
    if a.get("confirmed") is not True:
        raise BadRequest("Confirm the command first: it runs exactly as shown.")
    flags = ["--digest", _question_digest(a), "--via", "dashboard", "--confirmed"]
    return ["run", "once", _tid(a.get("ticket")), key], flags, []


def _run_allow(a):
    """Allow without asking next time (ORCH-3274), from a Run once command that ended with exit 0."""
    _only(a, ("ticket", "job", "shown"))
    job, shown = a.get("job"), a.get("shown")
    if not isinstance(job, str) or not re.fullmatch(r"j_[a-z0-9]{10}", job):
        raise BadRequest("That is not a command of this ticket.")
    if not isinstance(shown, str) or not shown.strip() or len(shown) > 4000:
        raise BadRequest("The command you allow is missing. Open it again.")
    return (
        ["run", "allow", _tid(a.get("ticket")), job],
        [f"--shown={shown}"],
        [],
    )  # the command may start with "-" (ORCH-3709)


def _run_allow_remove(a):
    """Remove in Settings, Allowed without asking (ORCH-3274)."""
    _only(a, ("entry",))
    entry = a.get("entry")
    if not isinstance(entry, str) or not re.fullmatch(r"a_[a-f0-9]{10}", entry):
        raise BadRequest("That is not a command on the list.")
    return ["run", "allow-remove", entry], [], []


def _run_take_back(a):
    _only(a, ("ticket", "id"))
    pid = a.get("id")
    if not isinstance(pid, str) or not re.fullmatch(r"p_[a-z0-9]{6,32}", pid):
        raise BadRequest("That is not a message id.")
    return ["run", "take-back", _tid(a.get("ticket")), pid], [], []


PULL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]{1,9}")


def _pull_merge(a):
    """Home: Merge on a pull request a helper left open. `orch ref merge` merges only the commit the row showed,
    with the person's own GitHub login, and only for a person."""
    _only(a, ("ticket", "url", "head"))
    url, head = a.get("url"), a.get("head")
    if not isinstance(url, str) or not PULL.fullmatch(url):
        raise BadRequest("That is not a pull request.")
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}", head):
        raise BadRequest("This pull request changed or can't be checked. Open it to merge it there.")
    return ["ref", "merge", _tid(a.get("ticket")), url], ["--head", head], []


def _run_stop(a):
    _only(a, ("ticket",))
    return ["run", "stop", _tid(a.get("ticket"))], [], []


def _run_interrupt(a):
    """Stop in the live layer (ORCH-817): only the current step stops; the session stays (`orch run interrupt`)."""
    _only(a, ("ticket",))
    return ["run", "interrupt", _tid(a.get("ticket"))], [], []


def _session_end(a):
    """End session in the live layer for a session without a ticket (ORCH-817): `orch session end <kind>`; a helper's
    conversation stays in History, the plain terminal closes. session: its id, which names one of several
    (ORCH-3976: Plain terminal 2)."""
    _only(a, ("kind", "session"))
    if a.get("kind") not in SESSION_KINDS:
        raise BadRequest("Choose an empty helper, a chat helper, a plain terminal or the Manager.")
    if a.get("session") is not None:
        return ["session", "end", _tid(a["session"])], [], []
    return ["session", "end", a["kind"]], [], []


def _session_bind(a):
    """Bind an open empty helper or plain terminal (its id) to a ticket by a click (ORCH-3976): `orch session bind
    <ticket> --session <id>`. The core refuses a ticket another helper works on, or a finished one."""
    _only(a, ("session", "ticket"))
    return ["session", "bind", _tid(a.get("ticket"))], ["--session", _tid(a.get("session"))], []


def _session_unbind(a):
    """End a session's binding to a ticket (ORCH-3976): `orch session unbind <id>`."""
    _only(a, ("session",))
    return ["session", "unbind", _tid(a.get("session"))], [], []


def _addon_start(a):
    """Start what runs in the background: the one add-on a button names (the others stay as they are, ORCH-5049), or
    every stopped one ("Start them"). The core refuses a name that is not on here."""
    _only(a, ("name",))
    name = a.get("name")
    if name is None:
        return ["start"], ["--no-open"], []
    if not (isinstance(name, str) and ADDON.fullmatch(name) and name not in RESERVED):
        raise BadRequest("That is not an add-on.")
    return ["start", name], ["--no-open"], []


# Never in an add-on target: C0/C1 controls, line separators, bidi overrides, isolates and marks, zero-width
# characters. They can disguise a path or an address in an error or a sign step's review.
HIDDEN_CHARS = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")


def _act_target(v) -> str:
    """What an add-on verb acts on: a ticket id, or one plain value the add-on checks itself (a sync address, a file
    of a ticket, `<ticket>:<add-on>:<code>`): one line, no control, bidi or zero-width character, never starting with "-".
    It always goes after `--`, so it can never be read as an option."""
    if isinstance(v, str) and TID.fullmatch(v):
        return v
    if (
        not isinstance(v, str)
        or not v.strip()
        or len(v) > 500
        or v.startswith("-")
        or v != v.strip()
        or HIDDEN_CHARS.search(v)
    ):
        raise BadRequest("That is not something this action can work on.")
    return _text(v, "target", limit=500)


def _addon_act(a):
    """ONE generic op for an add-on's own verbs: `orch <addon> act <verb> -- <target>`. The add-on name is checked
    against `orch addon list` in run_op (it must be on here); the dashboard code never names one. `review: true` only
    asks the add-on for {target, review} (nothing runs) and the page shows that review; the confirming click
    runs the verb as the person."""
    _only(a, ("addon", "verb", "target", "value", "sign", "review", "seen", "text"))
    addon, verb = a.get("addon"), a.get("verb")
    if not (isinstance(addon, str) and ADDON.fullmatch(addon) and addon not in RESERVED):
        raise BadRequest("That is not an add-on.")
    if not (isinstance(verb, str) and VERB.fullmatch(verb)):
        raise BadRequest("That action is not available.")
    if (addon, verb) == COPY_CODE:
        raise BadRequest("The recovery code is shown by its own button.")  # a click's answer is kept
    if "sign" in a and a["sign"] is not True:
        raise BadRequest("That could not be confirmed. Open it again.")
    if "review" in a and (a["review"] is not True or "sign" in a):
        raise BadRequest("That could not be opened for review. Open it again.")
    if "sign" in a and "seen" not in a:
        raise BadRequest("This changed or was not shown yet. Open it again, then confirm.")
    if "seen" in a and ("sign" not in a or not (a["seen"] is None or isinstance(a["seen"], str))):
        raise BadRequest("This changed or was not shown yet. Open it again, then confirm.")
    flags = []
    if "text" in a or verb == "save":
        # Save of an add-on page's editor (Skills, ORCH-840): the revision the page loaded as the value, the text
        # itself only on stdin (save_input), never in the argv, a log line, the audit or an answer.
        if verb != "save" or set(a) - {"addon", "verb", "target", "value", "text"}:
            raise BadRequest("Only Save sends a text.")
        save_input(a)
        if not (isinstance(a.get("value"), str) and REVISION.fullmatch(a["value"])):
            raise BadRequest("Open it again before you save.")
    if "value" in a:
        if verb == "save":
            value = a["value"]
        elif verb == "set":  # a setting's value: a whole number (sync: every 5, 15 or 60 minutes)
            if not (isinstance(a["value"], str) and re.fullmatch(r"[0-9]{1,4}", a["value"])):
                raise BadRequest("Set takes a whole number.")
            value = a["value"]
        elif verb == "allow-script":  # the key (hash) of the script entry the person was shown
            if not (isinstance(a["value"], str) and re.fullmatch(r"[0-9a-f]{64}", a["value"])):
                raise BadRequest("Look at the command again.")
            value = a["value"]
        elif verb == "limit":  # the role page's time limit (ORCH-827): minutes or none
            value = a["value"]
            if not (isinstance(value, str) and re.fullmatch(r"none|[0-9]{2,3}", value)):
                raise BadRequest("Choose a time limit from the list.")
        elif verb == "quick":  # the role page's Quick check first switch (ORCH-827)
            value = a["value"]
            if value not in ("on", "off"):
                raise BadRequest("Quick check is on or off.")
        elif verb in ("edit", "link"):  # one line of plain text, 1 to 200 characters (Lessons: edit a lesson;
            # link: the ticket keys an add-on's item goes to)
            value = _text(a["value"], "text").strip()
            if HIDDEN_CHARS.search(value):
                raise BadRequest("Use plain text on one line.")
            if len(value) > 200:
                raise BadRequest("Write at most 200 characters.")
        else:
            value = _text(a["value"], "time")
            if verb != "repeat" or len(value) > 200:
                raise BadRequest("Only repeat takes a time, at most 200 characters.")
        flags.append(f"--value={value}")
    return [addon, "act", verb], flags, [_act_target(a.get("target"))]


REVISION = re.compile(r"[0-9a-f]{64}")
SAVE_TEXT_MAX = 160 * 1024  # UTF-8 bytes on stdin; the add-on sets its own, smaller limit for the file itself


def save_input(a) -> str | None:
    """The text of an add-on Save for stdin (checked: a string, at most SAVE_TEXT_MAX UTF-8 bytes, no NUL and no
    lone surrogate), or None for any other click."""
    if not isinstance(a, dict) or a.get("verb") != "save":
        return None
    t = a.get("text")
    if not isinstance(t, str) or not t:
        raise BadRequest("There is nothing to save.")
    try:
        n = len(t.encode("utf-8"))
    except UnicodeEncodeError:
        raise BadRequest("That text holds a character that cannot be saved.") from None
    if n > SAVE_TEXT_MAX:
        raise BadRequest("That is too long to save here.")
    if "\x00" in t:
        raise BadRequest("That text holds a character that cannot be saved.")
    return t


PROOF_TARGET = re.compile(r"[a-z][a-z0-9-]{1,31}:[A-Za-z0-9_.:@/+=-]{1,400}")


REVIEW_KEYS = ("title", "body", "here", "there", "value")


def _review(v) -> dict | None:
    """The add-on's review of a signed click (what the person signs), as plain text lines only."""
    if not isinstance(v, dict):
        return None
    out = {k: v[k][:4000] for k in REVIEW_KEYS if isinstance(v.get(k), str) and v[k]}
    return out if out.get("title") else None


def addon_review_target(
    root: Path, orch_bin: str, argv: list[str], addon: str
) -> tuple[str | None, dict | None]:
    """Which proof a signed add-on click needs and what the person is shown: `orch <addon> act <verb> --proof-target
    ... -- <target>` answers {"target": "<addon>:..." | null, "review": {title, body, here, there, value}}, both from
    the same bytes, and changes nothing. Only a target under the add-on's own name is minted, and only for the core
    op `addon.act` (a proof that only that add-on's own CLI checks); anything else is refused before a proof
    exists."""
    i = argv.index("--") if "--" in argv else len(argv)
    try:
        r = _run(
            [*argv0(orch_bin), *argv[:i], "--proof-target", *argv[i:]],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=30,
            stdin=subprocess.DEVNULL,
            env=human_env(root, orch_bin),
        )
        out = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        raise BadRequest("That took too long. Please try again.") from None
    except (OSError, ValueError):
        out = None
    if not isinstance(out, dict) or r.returncode != 0 or "target" not in out:
        err = out.get("error") if isinstance(out, dict) else None
        raise BadRequest(str(err or "This can't be confirmed right now. Nothing was changed.")[:300])
    target, review = out["target"], _review(out.get("review"))
    if target is None:
        return None, review
    if not (isinstance(target, str) and PROOF_TARGET.fullmatch(target) and target.startswith(addon + ":")):
        raise BadRequest("This can't be confirmed right now. Nothing was changed; try again in a moment.")
    return target, review


def _agent_name(v) -> str:
    if not (isinstance(v, str) and AGENT.fullmatch(v)):
        raise BadRequest("That is not a helper name (lowercase letters, digits and -).")
    return v


def _config_agent(a):
    """Choose the default agent: `orch config set workspace.agent <name>`; orch refuses a name nobody knows."""
    _only(a, ("name",))
    return ["config", "set", "workspace.agent", _agent_name(a.get("name"))], [], []


def _config_permissions(a):
    """How much an agent may do without asking: `orch config set workspace.permissions <ask|auto|full>`."""
    _only(a, ("mode", "confirm"))
    mode = a.get("mode")
    if mode not in PERMISSIONS:
        raise BadRequest("Pick Ask, Auto or Full.")
    if mode == "full" and a.get("confirm") is not True:
        raise BadRequest(
            "Full needs a Yes first: the helper will never ask."
        )  # the page sends confirm only after its Yes/No dialog
    if a.get("confirm") not in (None, True, False):
        raise BadRequest("A yes/no value must be true or false.")
    return ["config", "set", "workspace.permissions", mode], [], []


def _workspace_set(a):
    """The workspace name or description (settings): `orch config set workspace.<field> <text>`; the text
    travels after `--` as one value. Empty clears it. A person's click only (signed)."""
    _only(a, ("field", "text"))
    field, v = a.get("field"), a.get("text", "")
    if field not in ("name", "description", "tags"):
        raise BadRequest("Pick the name, the description or the tags.")
    if field == "tags":  # "a,b": the core checks each tag
        if not isinstance(v, str) or not re.fullmatch(r"[a-z0-9,-]{0,103}", v.strip()):
            raise BadRequest("Use up to 4 tags: lowercase letters, digits and hyphens.")
        return ["config", "set", "workspace.tags"], [], [v.strip()]
    limit = 60 if field == "name" else 280
    if not isinstance(v, str) or len(v.strip()) > limit or any(c in v for c in "\r\n\x00"):
        raise BadRequest(f"Write one line of at most {limit} characters.")
    return ["config", "set", f"workspace.{field}"], [], [v.strip()]


def _workspace_propose(a):
    """Settings > Workspace profile > Suggest: `orch config propose --json` answers {name, description, tags,
    icon, from}. Read-only: nothing is saved until the person presses Save, so no --by."""
    _only(a, ())
    return ["config", "propose"], [], []


def _share_set(a):
    """Share with team: `orch share on|off` (AGENTS.md entry + merge=union; off removes both)."""
    _only(a, ("on",))
    if not isinstance(a.get("on"), bool):
        raise BadRequest("Say on or off.")
    return ["share", "on" if a["on"] else "off"], [], []


def _private_move(a):
    _only(a, ())
    return ["private", "move"], [], []


def _private_allow(a):
    """Allow ONE settings command, bound to what the person saw: the name and the key (hash) of the entry."""
    _only(a, ("name", "key"))
    if not (isinstance(a.get("name"), str) and re.fullmatch(r"[a-z][a-z0-9-]{0,31}", a["name"])):
        raise BadRequest("Pick the helper.")
    if not (isinstance(a.get("key"), str) and re.fullmatch(r"[0-9a-f]{64}", a["key"])):
        raise BadRequest("Look at the command again.")
    return ["private", "allow", a["name"], "--key", a["key"]], [], []


def _config_agent_test(a):
    """Try an agent: `orch agents test <name> --json` answers {name, ok, reason}. Changes nothing, so no --by."""
    _only(a, ("name",))
    return ["agents", "test", _agent_name(a.get("name"))], [], []


def _config_agent_add(a):
    """Add 'your own agent': `orch config agent add <name> --command=<one line>`. The command is ONE argv value
    (`--command=...`), so it can never be read as another option or run through a shell by the dashboard."""
    _only(a, ("name", "command", "prompt_via"))
    cmd = a.get("command")
    if not (
        isinstance(cmd, str)
        and 1 <= len(cmd) <= MAX_COMMAND
        and cmd.strip()
        and "\n" not in cmd
        and "\r" not in cmd
        and "\x00" not in cmd
    ):
        raise BadRequest(f"The command must be one line of at most {MAX_COMMAND} characters.")
    flags = [f"--command={cmd}"]
    via = a.get("prompt_via")
    if via is not None:
        if via not in ("arg", "stdin"):
            raise BadRequest("The task goes in as an argument or on stdin.")
        flags.append(f"--prompt-via={via}")
    return ["config", "agent", "add", _agent_name(a.get("name"))], flags, []


def _addon_set(a):
    """Turn an add-on on or off here: `orch addon add <name> --yes` / `orch addon remove <name>`. The name must be
    in `orch addon list` (checked in run_op); the dashboard cannot be turned off from itself."""
    _only(a, ("name", "on"))
    name = a.get("name")
    if not (isinstance(name, str) and ADDON.fullmatch(name) and name not in RESERVED):
        raise BadRequest("That is not an add-on.")
    if not isinstance(a.get("on"), bool):
        raise BadRequest("Say on or off.")
    return (["addon", "add", name], ["--yes"], []) if a["on"] else (["addon", "remove", name], [], [])


def _addon_dismiss(a):
    """Home's row about an add-on that became part of another one (ORCH-4795), Not now: it never comes back."""
    _only(a, ("name",))
    name = a.get("name")
    if not (isinstance(name, str) and ADDON.fullmatch(name)):
        raise BadRequest("That is not an add-on.")
    return ["addon", "dismiss", name], [], []


def _addon_uninstall(a):
    """Uninstall an add-on: `orch addon uninstall <name>` (the same CLI path as the terminal)."""
    _only(a, ("name",))
    name = a.get("name")
    if not (isinstance(name, str) and ADDON.fullmatch(name) and name not in RESERVED):
        raise BadRequest("That is not an add-on.")
    return (["addon", "uninstall", name], [], [])


MAX_ADD_NAMES = 32


def addon_add(root: Path, orch_bin: str | None, args) -> tuple[int, str, dict | None]:
    """Add several add-ons in one run (ORCH-1739): `addonjob.launch` starts `orch addon add <names> --yes --job`
    detached and returns the job at once (202); the page follows it with GET /api/addon-job. Every name must be in
    the catalogue (shipped and not installed yet, or installed and off). A live job, or an orch
    update, is refused by the core with one plain sentence (409). The caller checks the page session."""
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    _only(args, ("names",))
    names = args.get("names")
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= MAX_ADD_NAMES
        or not all(isinstance(n, str) and ADDON.fullmatch(n) and n not in RESERVED for n in names)
        or len(set(names)) != len(names)
    ):
        raise BadRequest("Pick the add-ons to add.")
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    rows = run_orch(orch_bin, ["addon", "list", "--catalog", "--json"], root)
    if not isinstance(rows, list):
        raise Unavailable("orch could not read the add-on list. Try again in a moment.")
    known = {r["name"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str)}
    for n in names:
        if n not in known:
            raise BadRequest("That add-on is not available here.")
        if known[n].get("active") is True:
            raise BadRequest(f"{_addon_title(known[n])} is already on.")
    try:
        from orch import addonjob
    except ImportError:
        raise Unavailable(
            "Adding several add-ons at once needs a newer orch. Update orch, or add them one at a time."
        ) from None
    env = human_env(root, orch_bin)
    forget_static()  # the add-on list changes while the job runs
    try:
        job = addonjob.launch(root, list(names), orch_bin, env)
    except addonjob.Refused as e:
        return 409, str(e)[:300], None
    except OSError:
        raise Unavailable("The add-ons could not be added. Please try again.") from None
    _audit(root, "addon.add", {"name": ",".join(names)})
    page_job = _job_for_page(job)
    if page_job is not None:
        page_job.setdefault("here", True)  # launched from this workspace
    return 202, "", page_job


ADDON_LINK_DO = (
    "read",
    "add",
    "look",
    "update",
    "back",
    "own_read",
    "own_on",
)  # own_*: made here (ORCH-4321)
# An add-on from a link is a program that runs as the owner on this computer (ORCH-4320): only the owner's own
# sign-in link at this computer may add, update or take it back; never another person's sign-in or a framed page.
ADDON_LINK_OWNER_ONLY = (
    "Only the owner of this computer can add an add-on from a link, here on its own dashboard."
)
# One made in this workspace is the owner's on any sign-in of their own, not the link alone (owner, ORCH-5304)
ADDON_OWN_DO = ("own_read", "own_on")
ADDON_OWN_OWNER_ONLY = "Only the owner can turn on an add-on made in this workspace."
ADDON_LINK_TIMEOUT = 600  # a fetch and a new Python environment with its packages
SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def addon_link_refusal(args, link: bool, owner: bool) -> str | None:
    """Why this sign-in may not do this `addon.link` click, or None. `link`: the sign-in link's session; `owner`:
    the owner on any sign-in of theirs. Anything but own_read / own_on is outside code: the sign-in link only."""
    if isinstance(args, dict) and args.get("do") in ADDON_OWN_DO:
        return None if link or owner else ADDON_OWN_OWNER_ONLY
    return None if link else ADDON_LINK_OWNER_ONLY


def addon_link(root: Path, orch_bin: str | None, args, session: bool) -> tuple[int, str, dict | None]:
    """An add-on from a git link (ORCH-4320), the person's clicks: `read` the card of a link (nothing is added),
    `add` exactly what the card showed (its commit, refused when the content differs), `look` for an update of
    an added one (its change card), `update` to what that card showed, `back` to the version before. One run of
    `orch addon ...`, waited for: it never reinstalls orch, so nothing restarts."""
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    _only(args, ("do", "link", "name", "commit", "expect"))
    if not session:
        raise NeedsPerson(SIGNIN)
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    do, name, link = args.get("do"), args.get("name"), args.get("link")
    if do not in ADDON_LINK_DO:
        raise BadRequest("That is not something orch can do with an add-on from a link.")
    expect = args.get("expect")
    if do in ("add", "update", "own_on") and not (isinstance(expect, str) and SHA_RE.fullmatch(expect)):
        raise BadRequest("Read the add-on's card first.")
    if do in ("add", "look", "update", "back", "own_read", "own_on") and not (
        isinstance(name, str) and ADDON.fullmatch(name)
    ):
        raise BadRequest("Pick an add-on.")
    try:
        from orch import addongit
    except ImportError:
        raise Unavailable("Adding an add-on from a link needs a newer orch. Update orch first.") from None
    # by its folder, never its name: a bare name can also mean one a teammate listed from a git link (ORCH-5304)
    own = f"./.orch/own-addons/{name}"
    if do in ADDON_OWN_DO:
        from orch import addonown

        if not addonown.is_own(root, name):
            raise BadRequest(f"There is no add-on {name} made in this workspace.")
    if do in ("read", "add"):
        if not isinstance(link, str) or not link.strip() or len(link) > 400:
            raise BadRequest("Paste a git link.")
        try:
            where = addongit.parse(link.strip())
        except addongit.Refused as e:
            raise BadRequest(str(e).removeprefix("Refused: ")) from None
        if do == "add":
            commit = args.get("commit")
            if not (isinstance(commit, str) and SHA_RE.fullmatch(commit)):
                raise BadRequest("Read the add-on's card first.")
            # exactly the version the card showed; the link's branch or tag stays the one updates follow
            spec = addongit.spec(where["link"], name, where["ref"])
            argv = ["addon", "add", spec, "--commit", commit, "--yes", "--expect", expect, "--json"]
        else:
            argv = ["addon", "add", link.strip(), "--preview", "--json"]
    elif do == "own_read":  # an add-on made in this workspace: its card (ORCH-4321)
        argv = ["addon", "add", own, "--preview", "--json"]
    elif do == "own_on":  # exactly what the card showed: refused when the folder changed since
        argv = ["addon", "add", own, "--yes", "--expect", expect, "--json"]
    elif do == "look":
        argv = ["addon", "update", name, "--preview", "--json"]
    elif do == "update":
        argv = ["addon", "update", name, "--yes", "--expect", expect, "--json"]
    else:
        argv = ["addon", "back", name, "--yes", "--json"]
    try:
        r = _run(
            [*argv0(orch_bin), *argv],
            cwd=root,
            env=human_env(root, orch_bin),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=ADDON_LINK_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Look at the add-on list before you try again.", None
    except OSError:
        raise Unavailable("orch could not be started. Try again.") from None
    try:
        data = json.loads(r.stdout or "null")
    except ValueError:
        data = None
    if r.returncode != 0 or not isinstance(data, dict) or "error" in data:
        said = data.get("error") if isinstance(data, dict) else None
        lines = [ln for ln in (r.stderr or "").splitlines() if ln.strip() and not ln.startswith("Next")]
        text = str(said or (lines[0] if lines else "That did not work. Nothing was changed."))
        return 409, text.removeprefix("Refused: ")[:600], None
    if do not in ("read", "look", "own_read"):
        forget_static()
        _audit(root, "addon.link", {"name": name or data.get("name", ""), "do": do})
    return 200, "", {"do": do, "card": data}


def addon_job(root: Path) -> dict | None:
    """GET /api/addon-job: the current add-on job of this machine (`addonjob.read`), None without one or without
    a core that knows jobs."""
    try:
        from orch import addonjob
    except ImportError:
        return None
    try:
        job = addonjob.read(root)
    except Exception:  # noqa: BLE001  an unreadable job file is no job, never an error page
        return None
    return _job_for_page(job)


# what the page needs of a job; never the folder of another workspace or a process id
_JOB_KEYS = ("v", "id", "started", "names", "state", "steps", "failed", "reason", "ended", "here")


def _job_for_page(job) -> dict | None:
    return {k: job[k] for k in _JOB_KEYS if k in job} if isinstance(job, dict) else None


def _addon_title(row: dict) -> str:
    d = row.get("dashboard") if isinstance(row.get("dashboard"), dict) else None
    lab = d.get("label") if d else None
    return lab[:40] if isinstance(lab, str) and lab.strip() else str(row.get("name", "")).capitalize()


def _logins_check(a):
    """Check again (Home, Settings > Helper): `orch logins --json` runs every check of the tool logins,
    connections and keys now and keeps the result the page then shows. It reads no secret."""
    _only(a, ())
    return ["logins"], [], []


def _link(a, extend=False):
    _only(a, ("id", "days") if extend else ("id",))
    fid = a.get("id")
    if not isinstance(fid, str) or not re.fullmatch(r"f_[a-z0-9]+", fid):
        raise BadRequest("That is not a shared file id.")
    if extend and (type(a.get("days")) is not int or not 1 <= a["days"] <= 90):
        raise BadRequest("Choose a whole number of days from 1 to 90.")
    return (
        ["publish", "extend" if extend else "delete", fid],
        (["--days", str(a["days"])] if extend else []),
        [],
    )


def _link_unpreview(a):
    """Take the chat preview of a shared file away; the link stays (ORCH-4629)."""
    return ["publish", "preview", *_link(a)[0][2:]], ["--off"], []


# A published app's name; never a leading "-": the CLI would read it as an option (ORCH-4981)
APP_NAME = re.compile(r"[a-z0-9][a-z0-9-]{1,39}")


def _pin(kind, on):
    """Pin or unpin a shared file (by id) or an app (by name) on the Publish page (ORCH-3484). Local only."""

    def build(a):
        key = "id" if kind == "link" else "name"
        _only(a, (key,))
        v = a.get(key)
        if not isinstance(v, str) or not re.fullmatch(r"f_[a-z0-9]+" if kind == "link" else APP_NAME, v):
            raise BadRequest(
                "That is not a shared file id." if kind == "link" else "That is not an app name."
            )
        return ["publish", "pin" if on else "unpin", v], [], []

    return build


def app_not_started(name: str) -> str:
    """Start or Restart ran, but the app did not come up (ORCH-5665): the sharing server answers status "failed"
    when the app does not pass its health check. The page says so as an error, never '<app> started.'"""
    return (
        f"{name} did not start and is not running now. Check its variables, then start {name} again."
        f" Its log shows when your helper deploys {name} again."
    )


def _app(verb):
    """Restart, stop or delete a published app by its name (the Publish page's app settings)."""

    def build(a):
        _only(a, ("name",))
        name = a.get("name")
        if not isinstance(name, str) or not APP_NAME.fullmatch(name):
            raise BadRequest("That is not an app name.")
        return ["publish", verb, name], [], []

    return build


def _app_set(a):
    """New settings for a published app (`orch publish settings <name>`): reach, link, how long, a new link."""
    _only(a, ("name", "reach", "auth", "days", "permanent", "new_token"))
    name = a.get("name")
    if not isinstance(name, str) or not APP_NAME.fullmatch(name):
        raise BadRequest("That is not an app name.")
    flags = []
    if "reach" in a:
        if a["reach"] not in ("public", "private"):
            raise BadRequest("Choose public or private.")
        flags.append("--" + a["reach"])
    if "auth" in a:
        if type(a["auth"]) is not bool:
            raise BadRequest("Say whether the app needs its private link.")
        flags.append("--auth" if a["auth"] else "--no-auth")
    if "days" in a and "permanent" in a:
        raise BadRequest("Choose a number of days or until you delete it, not both.")
    if "days" in a:
        if type(a["days"]) is not int or not 1 <= a["days"] <= 90:
            raise BadRequest("Choose a whole number of days from 1 to 90.")
        flags += ["--days", str(a["days"])]
    if a.get("permanent") is True:
        flags.append("--permanent")
    elif "permanent" in a:
        raise BadRequest("Until you delete it is a yes, or leave it out.")
    if a.get("new_token") is True:
        flags.append("--new-token")
    elif "new_token" in a:
        raise BadRequest("A new link is a yes, or leave it out.")
    if not flags:
        raise BadRequest("Nothing to change.")
    return ["publish", "settings", name], flags, []


# An app's own variable (ORCH-2590): the name only ever on the command line; a value goes on stdin (app_env_set)
APP_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
APP_ENV_VALUE_MAX = 8 * 1024  # the publish server's limit per value


def _app_name_of(a) -> str:
    name = a.get("name")
    if not isinstance(name, str) or not APP_NAME.fullmatch(name):
        raise BadRequest("That is not an app name.")
    return name


def _app_var_of(a) -> str:
    var = a.get("var")
    if not isinstance(var, str) or not APP_ENV_NAME.fullmatch(var):
        raise BadRequest("A variable name has 1 to 64 characters: A-Z, 0-9 and _, not starting with a digit.")
    return var


def app_env_not_started(out, name: str, var: str, removed: bool) -> str | None:
    """The variable is saved (or removed), but the app did not come back with it (ORCH-5610): the sharing server
    answers status "failed" when the restart does not pass its health check. The page then says so as an error,
    never "restarted and uses it now". None when the app is fine."""
    if not (isinstance(out, dict) and out.get("status") == "failed"):
        return None
    if removed:
        did = f"{var} is removed, but {name} did not start without it and is not running now. Add it again"
    else:
        did = f"{var} is saved, but {name} did not start with it and is not running now. Check the value"
    return f"{did}, then start {name} again. Its log shows when your helper deploys {name} again."


def _app_env_unset(a):
    """Remove one of an app's own variables (`orch publish env unset <app> NAME`); the app restarts without it."""
    _only(a, ("name", "var"))
    return ["publish", "env", "unset", _app_name_of(a), _app_var_of(a)], [], []


# An app's own domain (ORCH-3269): `orch publish domain <app> <domain>`, `--check`, `--remove`; the answer is the
# app with its `domain` (the DNS entries to make and its state), the page draws it from there.
DOMAIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}\.?")  # never a leading dash: no flag


def _app_domain(mode):
    def build(a):
        if mode == "set":
            _only(a, ("name", "domain"))
            domain = a.get("domain")
            if not isinstance(domain, str) or not DOMAIN_NAME.fullmatch(domain.strip()):
                raise BadRequest(
                    "Write the domain as a name like travel.example.com: letters, digits, dots and hyphens only, "
                    "no https:// and no path."
                )
            return ["publish", "domain", _app_name_of(a), domain.strip()], [], []
        _only(a, ("name",))
        return ["publish", "domain", _app_name_of(a)], ["--" + mode], []

    return build


# ---- Spaces (ORCH-4224): the Space page's clicks, each one `orch space ...` as the person ----------------------
SID = re.compile(r"s_[a-z0-9]{6,16}")
SPACE_ITEM = re.compile(r"(t_[a-z0-9]{6,16}|d[1-9][0-9]{0,5})")
SPACE_STAGES = ("now", "next", "later", "idea")


def _sid(v) -> str:
    if not isinstance(v, str) or not SID.fullmatch(v):
        raise BadRequest("That is not a space.")
    return v


def _space_item(v) -> str:
    if not isinstance(v, str) or not SPACE_ITEM.fullmatch(v):
        raise BadRequest("That is not a ticket or to-do of this space.")
    return v


def _space_stage(v) -> str:
    if v not in SPACE_STAGES:
        raise BadRequest("The stage is now, next, later or idea.")
    return v


def _space_fields(a, flags: list[str]) -> None:
    """--goal, --ends and --icon of space.new and space.edit (an empty one takes it away on edit)."""
    if a.get("goal") is not None:
        flags.append(f"--goal={_text(a['goal'], 'goal', empty=True, limit=300)}")
    if a.get("ends") is not None:
        if not isinstance(a["ends"], str) or not re.fullmatch(r"(\d{4}-\d\d-\d\d)?", a["ends"]):
            raise BadRequest("Pick the end date in the calendar.")
        flags.append(f"--ends={a['ends']}")
    if a.get("icon") is not None:
        flags.append(f"--icon={_text(a['icon'], 'icon', empty=True, limit=16)}")


def _space_new(a):
    _only(a, ("name", "goal", "ends", "icon"))
    flags: list[str] = []
    _space_fields({k: v for k, v in a.items() if v not in ("", None)}, flags)
    return ["space", "new"], flags, [_text(a.get("name"), "name", limit=80)]


def _space_edit(a):
    _only(a, ("space", "name", "goal", "ends", "icon"))
    flags: list[str] = []
    if a.get("name") is not None:
        flags.append(f"--name={_text(a['name'], 'name', limit=80)}")
    _space_fields(a, flags)
    if not flags:
        raise BadRequest("Nothing to change.")
    return ["space", "edit", _sid(a.get("space"))], flags, []


def _space_todo(a):
    """Add a to-do (text, stage, note) or change one (item: text, stage, note, files taken off). Files that come
    along go through space_todo (run_op), never here."""
    _only(a, ("space", "text", "stage", "item", "note", "remove"))
    flags: list[str] = []
    if a.get("item") is not None:
        item = _space_item(a["item"])
        if not item.startswith("d"):
            raise BadRequest("A ticket is changed on its own page.")
        flags.append(f"--item={item}")
    if a.get("stage") is not None:
        flags.append(f"--stage={_space_stage(a['stage'])}")
    if a.get("note") is not None:
        flags.append(f"--note={_text(a['note'], 'note', empty=True, limit=2000)}")
    remove = a.get("remove") or []
    if (
        not isinstance(remove, list)
        or len(remove) > 20
        or not all(isinstance(x, str) and 0 < len(x) <= 120 for x in remove)
    ):
        raise BadRequest("Those files could not be read.")
    flags += [f"--remove-file={x}" for x in remove]
    text = a.get("text")
    if text is None and a.get("item") is None:
        raise BadRequest("Please write the to-do.")
    return (
        ["space", "todo", _sid(a.get("space"))],
        flags,
        [_text(text, "to-do", limit=300)] if text is not None else [],
    )


def _space_done(a):
    _only(a, ("space", "item", "undo"))
    if a.get("undo") not in (None, True, False):
        raise BadRequest("undo is true or false.")
    return (
        ["space", "done", _sid(a.get("space")), _space_item(a.get("item"))],
        ["--undo"] if a.get("undo") else [],
        [],
    )


def _space_move(a):
    _only(a, ("space", "item", "stage", "before"))
    flags = []
    if a.get("stage") is not None:
        flags.append(f"--stage={_space_stage(a['stage'])}")
    if a.get("before") is not None:
        flags.append(f"--before={_space_item(a['before'])}")
    if not flags:
        raise BadRequest("Say where it goes.")
    return ["space", "move", _sid(a.get("space")), _space_item(a.get("item"))], flags, []


SPACE_RUN_MODELS = ("haiku", "sonnet", "opus", "fable")


def _space_run(a):
    """Run now (ORCH-4502): several to-dos or tickets of a space at once; an item may start after another one of
    the same call. One `orch space run`, so orch checks everything first and refuses the whole call on a bad item."""
    _only(a, ("space", "items", "model"))
    items = a.get("items")
    if not isinstance(items, list) or not items:
        raise BadRequest("Pick what to run.")
    if len(items) > 20:
        raise BadRequest("Run at most 20 at once.")
    names: list[str] = []
    flags: list[str] = []
    for row in items:
        if not isinstance(row, dict) or set(row) - {"item", "after"}:
            raise BadRequest("That is not something to run.")
        item = _space_item(row.get("item"))
        if item in names:
            raise BadRequest("The same one is in the list twice.")
        names.append(item)
        if row.get("after") is not None:
            other = _space_item(row["after"])
            if other == item:
                raise BadRequest("It cannot wait for itself.")
            flags.append(f"--after={item}={other}")
    for f in flags:
        if f.split("=", 2)[2] not in names:
            raise BadRequest("It can only wait for another one in the list.")
    if a.get("model") is not None:
        if a["model"] not in SPACE_RUN_MODELS:
            raise BadRequest("The model is haiku, sonnet, opus or fable.")
        flags.append(f"--model={a['model']}")
    return ["space", "run", _sid(a.get("space"))], flags, names


def _space_unrun(a):
    _only(a, ("space", "item"))
    return ["space", "unrun", _sid(a.get("space")), _space_item(a.get("item"))], [], []


def _space_remove(a):
    _only(a, ("space", "item"))
    return ["space", "remove", _sid(a.get("space")), _space_item(a.get("item"))], [], []


def _space_notes(a):
    _only(a, ("space", "text"))
    text = a.get("text")
    if not isinstance(text, str) or len(text) > 20000:
        raise BadRequest("Notes are text of at most 20000 characters.")
    return ["space", "notes", _sid(a.get("space"))], [], [text]


def _space_lead(a):
    """ORCH-4227: the Chat tab starts or stops the space's lead helper (`orch space lead start|stop`)."""
    _only(a, ("space", "cmd"))
    cmd = a.get("cmd")
    if cmd not in ("start", "stop"):
        raise BadRequest("The lead helper starts or stops.")
    return ["space", "lead", cmd, _sid(a.get("space"))], [], []


def _space_plain(cmd):
    def build(a):
        _only(a, ("space",))
        return ["space", cmd, _sid(a.get("space"))], [], []

    return build


def _upload_name(hint: str) -> str:
    """The name of an uploaded file as the person gave it: the last part of the hint, its letters kept (ORCH-5609:
    'Frühling März.pptx' stays that, as on a ticket). The stem is cut, never the type; orch picks the name it
    keeps (tickets.attach_name)."""
    from . import ticketfiles

    base = ticketfiles.real_name(hint.replace("\\", "/").rsplit("/", 1)[-1], 240)
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    stem = stem[:80].encode("utf-8")[:200].decode("utf-8", "ignore").rstrip(" .") or "file"
    return f"{stem}.{ext[:16]}" if dot else stem


def space_todo(root: Path, orch_bin: str | None, args, session: bool = False) -> tuple[int, str, dict | None]:
    """space.todo with pasted, dropped or picked files (the Space page's add line and task panel): each file is
    checked like a ticket's (type, size), written to a folder of its own for this click, handed to
    `orch space todo --file` (orch copies it into the space) and the folder is removed again."""
    import shutil

    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    rest = {k: v for k, v in args.items() if k != "files"}
    files = attachments("ticket.attach", {"files": args["files"]})
    if len(files) > 20:
        raise BadRequest("A to-do holds at most 20 files.")
    words, flags, tail = _space_todo(rest)
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if orch_bin == SELF and not session:
        raise NeedsPerson(SIGNIN)
    forget_static()
    tmp = Path(tempfile.mkdtemp(prefix="orch-space-"))
    try:
        paths = []
        for i, (hint, raw) in enumerate(files):
            d = tmp / str(i)
            d.mkdir()
            (d / _upload_name(hint)).write_bytes(raw)
            paths.append(f"--file={d / _upload_name(hint)}")
        # flags first, then the space and the text side by side (see OPTIONAL_TAIL: Python 3.11's argparse)
        marker = ["--"] if tail and tail[0].startswith("-") else []
        argv = [*words[:2], *flags, *paths, "--by", actor(root), "--json", *words[2:], *marker, *tail]
        argv_ok(argv)
        try:
            r = _run(
                [*argv0(orch_bin), *argv],
                check=False,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=60,
                env=human_env(root, orch_bin),
            )
        except subprocess.TimeoutExpired:
            return 504, "That took too long. Please try again.", None
        except OSError:
            raise Unavailable("The orch command could not be started.") from None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0:
        return 200, "", out if isinstance(out, dict) else None
    msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, msg[:500], None


APP_OPS = (
    "app.restart",
    "app.stop",
    "app.delete",
    "app.set",
    "app.env.unset",
    "app.domain.set",
    "app.domain.check",
    "app.domain.remove",
)

# op -> function(args) -> (words incl. ids, flags, free text after "--")
OPS = {
    "link.extend": lambda a: _link(a, True),
    "link.stop": _link,
    "link.unpreview": _link_unpreview,
    "link.pin": _pin("link", True),
    "link.unpin": _pin("link", False),
    "app.pin": _pin("app", True),
    "app.unpin": _pin("app", False),
    "app.restart": _app("restart"),
    "app.stop": _app("stop"),
    "app.delete": _app("delete"),
    "app.set": _app_set,
    "app.env.unset": _app_env_unset,
    "app.domain.set": _app_domain("set"),
    "app.domain.check": _app_domain("check"),
    "app.domain.remove": _app_domain("remove"),
    "answer": _answer,
    "question.discard": _discard,
    "answer.take_back": _allow_take_back,
    "review.answer": _review_answer,
    "card.run": _card_run,
    "card.term": _card_term,
    "card.undo": _card_undo,
    "card.said": _card_said,
    "card.stop": _card_stop,
    "ticket.new": _ticket_new,
    "ticket.paste": _ticket_paste,
    "ticket.attach": _ticket_attach,
    "ticket.patch": _ticket_patch,
    "ticket.changes": _ticket_changes,
    "ticket.edit": _ticket_edit,
    "ticket.order": _ticket_order,
    "ticket.model": _ticket_model,
    "ticket.kind": _ticket_kind,
    "ticket.choices": _ticket_choices,
    "log": _log,
    "chat.say": _chat_say,
    "chat.start": _chat_start,
    "chat.unstart": _chat_unstart,
    "chat.read": _chat_read,
    "chat.make_ticket": _chat_make_ticket,
    "chat.name": _chat_name,
    "chat.pin": _chat_pin,
    "chat.on": _chat_on,
    "chat.model": _chat_model,
    "chat.delete": _chat_delete,
    "chat.seen": _chat_seen,
    "chat.rate": _chat_rate,
    "chat.again": _chat_again,
    "chat.card": _chat_card,
    "chat.make": _chat_make,
    "chat.key.delete": _chat_key_delete,  # ORCH-4590: Delete from the key store, and its Undo
    "chat.unmake": _chat_unmake,
    "chat.move": _chat_move,
    "inbox.put": _inbox_put,
    "inbox.new": _inbox_new,
    "inbox.delete": _inbox_delete,
    "inbox.restore": _inbox_restore,
    "inbox.back": _inbox_back,
    "inbox.sort": _inbox_sort,
    "inbox.space": _inbox_space,
    "inbox.through": _inbox_through,
    "inbox.gatekeeper": _inbox_gatekeeper,
    "inbox.level": _inbox_level,
    "inbox.rule": _inbox_rule,
    "inbox.forward": _inbox_forward,
    "space.new": _space_new,
    "space.edit": _space_edit,
    "space.todo": _space_todo,
    "space.done": _space_done,
    "space.move": _space_move,
    "space.run": _space_run,
    "space.unrun": _space_unrun,
    "space.remove": _space_remove,
    "space.notes": _space_notes,
    "space.lead": _space_lead,
    "space.finish": _space_plain("finish"),
    "space.reopen": _space_plain("reopen"),
    "check.add": _check_add,
    "check.set": _check_set,
    "check.wont_do": _check_wont_do,
    "check.reopen": _check_reopen,
    "check.edit": _check_edit,
    "check.remove": _check_remove,
    "check.move": _check_move,
    "run.start": _run_start,
    "session.reopen": _session_reopen,
    "session.new": _session_new,
    "run.stop": _run_stop,
    "ticket.wait": _ticket_wait,
    "run.interrupt": _run_interrupt,
    "session.end": _session_end,
    "session.bind": _session_bind,
    "session.unbind": _session_unbind,
    "run.send": _run_send,
    "run.take_back": _run_take_back,
    "run.continue": _run_continue,
    "run.local": _run_local,
    "chat.term": _chat_term,
    "chat.term.stop": _chat_term_stop,
    "run.local.stop": _run_local_stop,
    "card.once": _card_once,
    "run.allow": _run_allow,
    "run.allow.remove": _run_allow_remove,
    "pull.merge": _pull_merge,
    "addon.start": _addon_start,
    "addon.act": _addon_act,
    "config.agent": _config_agent,
    "config.agent.add": _config_agent_add,
    "config.agent.test": _config_agent_test,
    "config.permissions": _config_permissions,
    "workspace.set": _workspace_set,
    "workspace.propose": _workspace_propose,
    "addon.set": _addon_set,
    "addon.uninstall": _addon_uninstall,
    "addon.dismiss": _addon_dismiss,
    "share.set": _share_set,
    "private.move": _private_move,
    "private.allow": _private_allow,
    **MOBILE_OPS,
    **LOOK_OPS,
    "ref.add": _ref_add,
    "ref.rm": _ref_rm,
    "ticket.key": _ticket_key,
    "workflow.set": _workflow_set,
    "reviewer.set": _reviewer_set,
    "reviewer.kinds": _reviewer_kinds,
    "release_merge.set": _release_merge_set,
    "prepare.set": _prepare_set,
    "people.cut": _people_cut,
    "people.let_in": _people_let_in,
    "auto_reviewer.set": _auto_reviewer_set,
    "reviewer_mode.set": _reviewer_mode_set,
    "away.set": _away_set,
    "manager.on": _manager_on,
    "manager.may": _manager_may,
    "manager.always": _manager_always,
    "manager.limit": _manager_limit,
    "manager.undo": _manager_undo,
    "manager.check": _manager_check,
    "manager.add": _manager_add,  # ORCH-4700
    "manager.remove": _manager_remove,
    "manager.setup": _manager_setup,
    "manager.alone": _manager_alone,
    "pause.resume": _pause_resume,
    "review.undo": _review_undo,
    "live.set": _live_set,
    "setting.set": _setting_set,
    "record.delete": _record_delete,
    "askwhen.set": _ask_when_set,
    "askwhen.reset": _ask_when_reset,
    "prooflist.set": lambda a: _ask_when_set(a, "proof-list"),
    "prooflist.reset": lambda a: _ask_when_reset(a, "proof-list"),
    "diag.set": _diag_set,
    "typing.set": _typing_set,
    "terminal-typing.set": _terminal_typing_set,
    "update.auto": _update_auto,
    "diag.delete_reports": _diag_delete("reports"),
    "copies.set": _copies_set,
    "copies.clean": _copies_clean,
    "triage.start": _triage_start,
    "triage.run": _triage_run,
    "triage.undo": _triage_undo,
    "copies.remove_orphaned": _copies_remove_orphaned,
    "copies.retry": _copies_retry,
    "copies.approve": _copies_approve,
    "copies.ask-update": _copies_ask_update,
    "ticket.field": _ticket_field,
    "logins.check": _logins_check,
}


def computer_user() -> str:
    """The computer's login name (what an action is recorded under when nobody picked a name in "You: ...")."""
    try:
        user = getpass.getuser()
    except (OSError, KeyError, ImportError):
        return ""
    from orch import personid

    # the terminal's spelling (personid.login_actor): the login jürg is human:jürg from both (ORCH-5509)
    return personid.login_actor(user).removeprefix("human:") if user else ""


def computer_user_before() -> str:
    """The login as the dashboard spelled it before ORCH-5509 (A-Z only: jürg was j_rg), "" when it is the same:
    lines already stored under it are still the person's own."""
    try:
        old = re.sub(r"[^A-Za-z0-9_.@ -]", "_", getpass.getuser())[:64]
    except (OSError, KeyError, ImportError):
        return ""
    return old if old != computer_user() else ""


# The profile a browser picked after a token login (ORCH-1035): set by the server for one request (each request
# runs in its own thread), so two browsers act as two people. None: the "You: ..." person of this computer.
# Settings, People (ORCH-1161) is the owner's alone, at this computer: only the sign-in link's session runs these
# ops, never a token-login browser or an add-on page's pass (ORCH-1486, review of #2269).
PEOPLE_OPS = "people."
PEOPLE_OWNER_ONLY = "Only the owner can do this. Ask the owner to do it in Settings, People."
# The plain terminal's typing switch (ORCH-1684): a shell with the owner's logins and keys, so the owner's alone too.
TERMINAL_OWNER_ONLY = "Only the owner can turn typing into the plain terminal on or off. Ask the owner to do it in Settings, People."
# A "!" line in a stopped helper's chat (ORCH-3272) is a free shell line with the owner's logins and keys, like the
# plain terminal: only the sign-in link's session (orch login) runs these ops, never a token-login browser or an
# add-on page's pass (security review ORCH-3279).
# ORCH-3274: Run once and the list of commands allowed without asking are the same kind of power
LOCAL_RUN_OPS = frozenset(
    {
        "run.local",
        "run.local.stop",
        "card.once",
        "card.term",
        "card.stop",
        "chat.term",
        "chat.term.stop",
        "run.allow",
        "run.allow.remove",
    }
)
LOCAL_RUN_OWNER_ONLY = (
    'Only the owner can run a "!" command, from their own sign-in (orch login). Ask the owner to run it.'
)
BROWSER_ENV = "ORCH_BROWSER_PERSON"  # orch.people.BROWSER_ENV: the core refuses list changes when it is set
REQUEST_PERSON: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "orch_request_person", default=None
)
# ORCH-4980 (owner, 22 Dec 2026): a person signed in under their own name works on tickets; everything that runs a
# command or changes helpers, add-ons, connections, publish, updates or settings is the owner's alone. One rule, no rights per
# action (R4.1): the list says what everyone may do, so an op nobody put here is the owner's.
EVERYONE_OPS = frozenset(
    {
        # tickets: their fields, tasks, files, references, questions and cards
        *("answer", "question.discard", "review.answer", "review.undo", "log"),
        *("ticket.new", "ticket.paste", "ticket.attach", "ticket.patch", "ticket.changes", "ticket.edit"),
        *("ticket.order", "ticket.model", "ticket.kind", "ticket.field", "ticket.wait", "triage.start"),
        "ticket.choices",
        "ticket.seen",
        *(
            "check.add",
            "check.set",
            "check.wont_do",
            "check.reopen",
            "check.edit",
            "check.remove",
            "check.move",
        ),
        *("ref.add", "ref.rm", "pull.merge", "copies.ask-update"),
        # a ticket's helper: start, stop and write to it
        *("run.start", "run.stop", "run.interrupt", "run.send", "run.take_back", "run.continue"),
        *("session.new", "session.reopen", "session.end", "session.bind", "session.unbind"),
        *("session.pin", "session.name"),
        # chat, also with phones and connected workspaces
        *(
            "chat.say",
            "chat.start",
            "chat.unstart",
            "chat.read",
            "chat.make_ticket",
            "chat.name",
            "chat.pin",
            "chat.on",
            "chat.model",
        ),
        *("chat.delete", "chat.seen", "chat.rate", "chat.again", "chat.card", "chat.make", "chat.unmake"),
        *("chat.move", "chat.send_ws", "chat.sync_ws"),
        *EVERYONE_MOBILE_OPS,
        # the Inbox and spaces
        *("inbox.drop", "inbox.put", "inbox.new", "inbox.delete", "inbox.restore", "inbox.back"),
        "inbox.space",  # the Gatekeeper, its Let it through, the levels and the rules stay the owner's
        *("space.new", "space.edit", "space.todo", "space.done", "space.move", "space.run", "space.unrun"),
        *("space.remove", "space.notes", "space.lead", "space.finish", "space.reopen"),
        # who this browser is: the server answers these for a person with their own sign-in
        "person.set",
    }
)
# The add-on buttons that are work on a ticket or only read; every other add-on button is the owner's.
EVERYONE_ACTS = frozenset(
    {
        *(("sync", "status"), ("services", "list"), ("pull-requests", "refresh")),
        *(("factory", "idea"), ("factory", "ask")),
    }
)
OWNER_ONLY = "Only the owner can run commands or change the setup, so ask the owner to do this."
TYPE_OWNER_ONLY = (
    "Only the owner can type into a helper's screen or allow what it asks there, so write to the helper in its chat "
    "or ask the owner."
)

BROWSE_OWNER_ONLY = (
    "Only the owner can use or take over a browser on this computer, so ask the owner to do this."
)


def _is_terminal(root: Path | None, args: dict) -> bool:
    """These session arguments name the plain terminal: by its kind, or by its id whatever kind is said."""
    sid = args.get("session")
    if args.get("kind") == "terminal" or root is None or not isinstance(sid, str):
        return args.get("kind") == "terminal"
    from orch import sessions

    try:
        return sessions.find(root, sid)[0] == "terminal"  # the core finds it the same way
    except Exception:  # noqa: BLE001 - no such session: the core refuses the op in its own words
        return False


# ORCH-5001: a card orch or an add-on made itself acts on the setup when it is answered (an update, an allow for
# another workspace, a rule to turn on, a release to production), so it is the owner's like the button that does the
# same. Such a card has a kind "<maker>:<what>", or one of orch's own programs asked it (anyone who is not a
# helper's tool). A helper's own question is work on a ticket. The list says which made cards everyone may answer;
# a kind nobody put here is the owner's.
EVERYONE_CARD_KINDS = frozenset({"wait:start-when"})  # when a ticket starts: a ticket's own field
CARD_OPS = frozenset({"answer", "review.answer", "question.discard"})
CARD_OWNER_ONLY = (
    "Only the owner can answer this card, because the answer changes the setup. Ask the owner to answer it."
)


def _owners_card(root: Path | None, op: str, a: dict) -> bool:
    """Is this answer for a card only the owner may answer? A ticket or card that cannot be read counts as the
    owner's (fail closed); arguments that name none are refused by the op itself, in its own words."""
    tid, qid = a.get("ticket"), a.get("key" if op == "review.answer" else "question")
    if not (isinstance(tid, str) and TID.fullmatch(tid) and isinstance(qid, str) and QID.fullmatch(qid)):
        return False  # no card named (or the ticket's own Check): nothing of the setup is answered
    if root is None:
        return True
    try:
        from orch import tickets

        q = next(x for x in tickets.load(root, tid).get("questions") or [] if x.get("id") == qid)
    except Exception:  # noqa: BLE001 - no such ticket or card, or a file that cannot be read
        return True
    kind = q.get("kind")
    if isinstance(kind, str) and kind in EVERYONE_CARD_KINDS:
        return False
    return (isinstance(kind, str) and ":" in kind) or not _helper_asked(root, q.get("asked_by"))


def _helper_asked(root: Path, by) -> bool:
    """Did a helper (an agent tool this workspace knows) or a person ask this card, or was the asker not kept?
    False for one of orch's own programs, whose cards act on the setup."""
    if not isinstance(by, str) or not by.startswith("agent:"):
        return True
    try:
        from orch import review

        return not review.program_asked(root, by)
    except Exception:  # noqa: BLE001 - cannot be told: the owner's (fail closed)
        return False


def everyone_may(op, args, root: Path | None = None) -> bool:
    """May a person who is not the owner do this (ORCH-4980)? Anything not listed: no."""
    a = args if isinstance(args, dict) else {}
    if op == "addon.act":
        addon, verb = a.get("addon"), a.get("verb")
        return isinstance(addon, str) and isinstance(verb, str) and (addon, verb) in EVERYONE_ACTS
    if not isinstance(op, str) or op not in EVERYONE_OPS:
        return False
    if op in CARD_OPS and _owners_card(root, op, a):
        return False
    return not (op.startswith("session.") and _is_terminal(root, a))  # a shell on this computer


def owner_only_why(op) -> str:
    """The sentence a person who is not the owner reads when everyone_may said no."""
    return CARD_OWNER_ONLY if op in CARD_OPS and op in EVERYONE_OPS else OWNER_ONLY


# ORCH-4350: this request is the workspace's owner on their own password or remote sign-in (tokenlogin.is_owner,
# from the session record on the server, never the request). Set by the server per request; the core's own walls
# (BROWSER_ENV) open only for the OWNER_SIGNIN_OPS (a "!" line, Run once, Run in terminal on a card and the plain terminal's typing switch
# that Run in terminal turns on first) and MANAGER_OPS, nothing else that is the owner's alone (people list, web apps).
# #7023: what the core takes from the owner only on the Manager page (managerrights.owner_only)
MANAGER_OPS = frozenset(
    {
        *("manager.may", "manager.always", "manager.limit", "manager.alone"),
        *("manager.add", "manager.remove", "manager.setup"),
    }
)
OWNER_SIGNIN_OPS = LOCAL_RUN_OPS | MANAGER_OPS | {"terminal-typing.set"}
# ORCH-4621: a hash of the session of this request's browser: an MCP sign-in is confirmed where it was started
REQUEST_SESSION: contextvars.ContextVar[str] = contextvars.ContextVar("orch_request_session", default="")
REQUEST_OWNER: contextvars.ContextVar[bool] = contextvars.ContextVar("orch_request_owner", default=False)


def actor(root: Path | None = None) -> str:
    """Who acts from this dashboard: the person this browser signed in as (a sign-in with its own person: its
    stable id, e.g. `human:pw.p_…`, ORCH-3473, tokenlogin.label_of), else the person picked in "You: ..."
    (people.py), else the computer's user."""
    browser = REQUEST_PERSON.get()
    if browser:
        return f"human:{browser}"
    if root is not None:
        me = people.current(root)
        if me:
            return f"human:{me}"
    return f"human:{computer_user() or 'dashboard'}"


def actor_name(root: Path | None = None) -> str:
    """The name of who acts from this dashboard, as a person reads it: actor() without `human:`, a sign-in id
    (orch.personid) as the person's current name (ORCH-3473)."""
    who = actor(root)
    try:
        from orch import personid

        name = personid.show(root, who)
    except ImportError:  # a stand-alone dashboard without orch next to it
        name = None
    return name or who.removeprefix("human:")


# Ops whose orch command ends in an optional text after its ids, with the number of command words before the ids
# (ORCH-3378): these put their flags before the ids, see build_argv.
OPTIONAL_TAIL = {"answer": 1, "check.edit": 2, "space.todo": 2, "run.local": 2, "chat.term": 2}


UNSENDABLE = "A text holds a character that cannot be used here. Remove it and try again."


def argv_ok(items) -> None:
    """Every argument a command gets: no NUL and plain UTF-8 (no lone surrogate). Else BadRequest, never a crash
    in subprocess that leaves the page with no answer (ORCH-3704)."""
    for v in items:
        if not isinstance(v, str):
            continue
        if "\x00" in v:
            raise BadRequest(UNSENDABLE)
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:
            raise BadRequest(UNSENDABLE) from None


def build_argv(op, args, root: Path | None = None) -> list[str]:
    """The argv after the orch command, for one op. Raises BadRequest for anything outside the table."""
    fn = OPS.get(op) if isinstance(op, str) else None
    if fn is None:
        raise BadRequest("That action is not available.")
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    try:
        words, flags, tail = fn(args)
    except UnicodeEncodeError:  # a lone surrogate in a text that is measured in UTF-8 bytes (ORCH-3704)
        raise BadRequest(UNSENDABLE) from None
    argv_ok([*words, *flags, *tail])
    if op in (
        "config.agent.test",
        "workspace.propose",
        "logins.check",
    ):  # read-only answers: nothing changes, so no --by
        return [*words, "--json"]
    if op in OPTIONAL_TAIL and tail:
        # The flags go first and the ids and the text come last, side by side (ORCH-3378): Python 3.11's argparse
        # fills an optional last argument (`orch answer <t> <q> [answer]`, `orch check edit <t> <c> [text]`) with
        # nothing as soon as a flag follows the ids, so a text after the flags was "unrecognized arguments", with or
        # without "--" (3.12+ accept both). The "--" marker sits between the ids and the text, only for a text that
        # starts with "-" (a plain answer goes without it, ORCH-3375).
        n = OPTIONAL_TAIL[op]
        cmd, ids = words[:n], words[n:]
        marker = ["--"] if tail[0].startswith("-") else []
        return [*cmd, *flags, "--by", actor(root), "--json", *ids, *marker, *tail]
    return [*words, *flags, "--by", actor(root), "--json", *(["--", *tail] if tail else [])]


def _addon_is_on(root: Path, orch_bin: str, name: str) -> bool:
    rows = run_orch(orch_bin, ["addon", "list", "--json"], root)
    return any(
        isinstance(r, dict) and r.get("name") == name and r.get("active") is True
        for r in (rows if isinstance(rows, list) else [])
    )


def _addon_row(root: Path, orch_bin: str, name: str) -> dict | None:
    rows = run_orch(orch_bin, ["addon", "list", "--catalog", "--json"], root)
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("name") == name:
            return r
    return None


def _agent_exists(root: Path, orch_bin: str, name: str) -> bool:
    """Fails closed: when the list cannot be read, the name counts as taken (core refuses an existing name too)."""
    rows = run_orch(orch_bin, ["agents", "--json"], root)
    if not isinstance(rows, list):
        return True
    return any(
        isinstance(r, dict) and r.get("name") == name for r in (rows if isinstance(rows, list) else [])
    )


# What a line of the actions log says of a change: which setting and what it is now. Never a free text (a
# description, a list of words). `value` only for setting.set, whose values are numbers, choices, times and machine
# names: anywhere else a value can be a password (an app's variable).
AUDIT_KEYS = frozenset(
    {"name", "command", "prompt_via", "on", "mode", "id", "days", "var"}
    | {"key", "max", "field", "kinds", "domain", "do"}
)


def _audit(root: Path, op: str, args: dict) -> None:
    """One line per settings change in .orch/run/dashboard/actions.log (local, gitignored): who, what, the exact command."""
    keep = {k: v for k, v in args.items() if k in AUDIT_KEYS or (k == "value" and op == "setting.set")}
    line = json.dumps(
        {
            "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "by": actor(root),
            "via": "dashboard",
            "op": op,
            **keep,
        },
        ensure_ascii=False,
    )
    try:
        # .orch/run/dashboard (0700), no symlink at any level, the file opened with O_NOFOLLOW (0600)
        with runfiles.open_append(runfiles.run_dir(root, "dashboard") / "actions.log") as f:
            f.write(line + "\n")
    except (OSError, RuntimeError):
        pass  # the change is done; a missing log must not turn it into an error


def _without_agent(environ) -> dict:
    """environ without the agent tools' variables, from orch's one list (orch.adapters.human_environ). When
    that list can not be read, the action is refused: it never runs with an agent's variables (fail closed)."""
    try:
        from orch.adapters import human_environ

        return human_environ(environ)
    except Exception as e:  # noqa: BLE001 - an old orch or a bad adapter file
        import sys
        import traceback

        print("orch could not check who is acting here:", file=sys.stderr)  # the full text: server side only
        traceback.print_exc(file=sys.stderr)
        fn = getattr(e, "filename", None)
        where = Path(fn).name if isinstance(fn, str) and fn else ""  # never a full path or file content
        why = e.__class__.__name__ + (f" in {where}" if where else "")
        raise Unavailable(
            f"orch could not check who is acting here ({why}). Fix that and try again."
        ) from None


def _attach_all(
    root: Path,
    orch_bin: str,
    tid: str,
    files: list[tuple[str, bytes]],
    feedback: bool = False,
    request: bool = False,
) -> dict:
    """Keep each file with the new ticket through `orch ticket attach` (orch picks the name and checks type,
    content and size). A file that is refused does not undo the ticket: it is listed as failed. `request`: the
    files of a new ticket, kept by name as what was asked (#1812)."""
    saved, failed = [], []
    for hint, raw in files:
        try:
            r = _run(
                [
                    *argv0(orch_bin),
                    "ticket",
                    "attach",
                    tid,
                    f"--name={hint}",
                    *(["--feedback"] if feedback else []),
                    *(["--request"] if request else []),
                    "--by",
                    actor(root),
                    "--json",
                ],
                check=False,
                cwd=root,
                capture_output=True,
                input=raw,
                timeout=60,
                env=human_env(root, orch_bin),
            )
            out = json.loads(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else None
        except (subprocess.TimeoutExpired, OSError, ValueError):
            out = None
        if isinstance(out, dict) and isinstance(out.get("name"), str):
            saved.append(out["name"])
        else:
            failed.append(_upload_name(hint)[:60])
    return {"saved": saved, "failed": failed}


def human_env(root: Path, orch_bin: str) -> dict:
    """Browser actions are the person's actions, even if an agent launched the server."""
    try:
        import orch.adapters  # noqa: F401
    except ImportError:
        raise Unavailable("The orch tool is not available here.") from None
    env = _without_agent(os.environ)
    from orch.pagesession import child_env

    env = {**env, "ORCH_ROOT": str(root), "ORCH_VIA": "dashboard"}
    env.pop(BROWSER_ENV, None)
    browser = REQUEST_PERSON.get()
    if browser:  # a token-login browser: another person, never the owner at this computer (ORCH-1486)
        env[BROWSER_ENV] = browser
    return child_env(env, orch_bin)


SHARE_PIECE = 3 * 1024 * 1024  # raw bytes of one piece of a picked file; the page sends a file piece by piece
# The most one upload to the sharing server may take (500 MB; the server gives 900 s per 100 MB).
SHARE_SECONDS = 4800
_UPLOAD = re.compile(r"[0-9a-f]{32}")


def _sweep_shares(parent: Path, older_than: float = SHARE_SECONDS + 60) -> None:
    """Remove copies a crashed share left behind (folders s-* inside the share folder, older than the
    longest upload to the sharing server: never one that is still being shared)."""
    now = time.time()
    for d in parent.glob("s-*"):
        try:
            if d.is_dir() and not runfiles.is_link(d) and now - d.stat().st_mtime > older_than:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def _share_name(name, windows: bool = os.name == "nt") -> str:
    """The picked file's own name, exactly as it is (ORCH-5075): `orch publish file` decides by the name what is
    a secrets file (.env, *.pem), and the person who opens the link sees it. A name this computer can't keep as
    it is gets refused, never changed: a changed name could slip past that rule."""
    if not isinstance(name, str) or not name.strip() or len(name) > 240:
        raise BadRequest("That file name is not allowed.")
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    if not base.strip() or base in (".", "..") or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", base):
        raise BadRequest("That file name is not allowed. Rename the file and share it again.")
    if len(base.encode("utf-8")) > 255:  # the most a Linux folder keeps
        raise BadRequest("That file name is too long. Give the file a shorter name and share it again.")
    if windows and (re.search(r'[<>:"|?*]', base) or base[-1] in ". "):
        raise BadRequest("Windows can't keep that file name. Rename the file and share it again.")
    return base


def _share_ready(root: Path, orch_bin: str | None, session: bool, connected: bool = True) -> None:
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if orch_bin == SELF and not session:
        raise NeedsPerson(SIGNIN)
    if connected and not publish_connected(root, orch_bin):
        raise BadRequest("Sharing is not set up here.")


def _share_parent(root: Path) -> Path:
    try:  # no link at any level, 0700; anything else fails closed in plain words
        parent = runfiles.run_dir(root, "share")
        _sweep_shares(parent)
        return parent
    except (RuntimeError, OSError):
        raise BadRequest("This folder can't be used to share a file right now.") from None


def _share_folder(parent: Path, upload) -> Path:
    if not isinstance(upload, str) or not _UPLOAD.fullmatch(upload):
        raise BadRequest("That file could not be read. Add it again.")
    folder = parent / f"s-{upload}"
    if runfiles.is_link(folder):
        raise BadRequest("This folder can't be used to share a file right now.")
    return folder


def share_piece(
    root: Path, orch_bin: str | None, args, session: bool = False
) -> tuple[int, str, dict | None]:
    """One piece of a file picked in the browser (ORCH-5077), kept in a private folder under .orch/run/share until
    `link.share` names the upload. `at` is where the piece starts; the first one also makes the folder and asks the
    sharing server how big a file may be, before the rest is sent. `drop`: the person closed the window."""
    if not isinstance(args, dict) or set(args) - {"upload", "at", "size", "data", "drop"}:
        raise BadRequest("That file could not be read. Add it again.")
    # the sharing server is asked once per file (its answer also says how big a file may be), not once per piece
    _share_ready(root, orch_bin, session, connected=args.get("at") == 0)
    parent = _share_parent(root)
    folder = _share_folder(parent, args.get("upload"))
    if args.get("drop") is True:
        shutil.rmtree(folder, ignore_errors=True)
        return 200, "", None
    at, size = args.get("at"), args.get("size")
    if type(at) is not int or type(size) is not int or at < 0 or size < 0:
        raise BadRequest("That file could not be read. Add it again.")
    if size == 0:
        raise BadRequest("That file is empty. Pick a file with something in it.")
    try:
        raw = base64.b64decode(args.get("data") or "", validate=True)
    except (ValueError, TypeError):
        raise BadRequest("That file could not be read. Add it again.") from None
    if not raw or len(raw) > SHARE_PIECE or at + len(raw) > size:
        raise BadRequest("That file could not be read. Add it again.")
    part = folder / "part"
    try:
        if at == 0 and not folder.exists():
            mb = publish_limit_mb(root)
            if mb and size > mb * 1024 * 1024:
                raise BadRequest(
                    f"That file is over {mb} MB, the most your sharing server takes. Share a smaller file."
                )
            if size > shutil.disk_usage(parent).free:
                raise BadRequest(
                    "This computer has too little free space for that file. Free some space and try again."
                )
            folder.mkdir(mode=0o700)
            os.chmod(folder, 0o700)
            (folder / "size").write_text(str(size), encoding="ascii")
            part.touch(mode=0o600)
            os.chmod(part, 0o600)
        if not folder.is_dir() or (folder / "size").read_text(encoding="ascii") != str(size):
            raise BadRequest("That upload stopped half way. Share the file again.")
        have = part.stat().st_size
        if have == at + len(raw):  # sent again after a lost answer: it is there already
            return 200, "", None
        if have != at:
            raise BadRequest("That upload stopped half way. Share the file again.")
        with open(part, "ab") as f:
            f.write(raw)
        os.utime(folder)  # still arriving: not a leftover for _sweep_shares
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)
        raise BadRequest("That file could not be saved here. Share it again.") from None
    return 200, "", None


def share_file(root: Path, orch_bin: str | None, args, session: bool = False) -> tuple[int, str, dict | None]:
    """Share a file the page sent piece by piece (share_piece): `orch publish file` on that private copy, removed
    right after. The link (which holds the key) never goes back to the page: the list shows the new row."""
    if not isinstance(args, dict) or set(args) - {"name", "upload", "days", "note"}:
        raise BadRequest("That file could not be read. Add it again.")
    _share_ready(root, orch_bin, session)
    folder = _share_folder(_share_parent(root), args.get("upload"))
    try:
        base = _share_name(args.get("name"))
        days = args.get("days", 7)
        if type(days) is not int or not 1 <= days <= 90:
            raise BadRequest("Choose a whole number of days from 1 to 90.")
        note = args.get("note") or ""
        if not isinstance(note, str) or len(note) > 280 or "\x00" in note:
            raise BadRequest("The note is too long. Keep it to 280 characters.")
        try:
            size = (folder / "part").stat().st_size
            whole = (folder / "size").read_text(encoding="ascii") == str(size)
        except OSError:
            whole = False
        if not whole:
            raise BadRequest("That upload stopped half way. Share the file again.")
        path = folder / "f" / base  # a folder of its own: the picked name may be any name
        try:
            path.parent.mkdir(mode=0o700)
            os.replace(folder / "part", path)
        except OSError:  # a name this folder can't hold
            raise BadRequest(
                "That file could not be saved here: give it a shorter name and try again."
            ) from None
        r = _run(
            [
                *(*argv0(orch_bin), "publish", "file", str(path), "--days", str(days)),
                *([f"--note={note}"] if note.strip() else []),
                "--json",
            ],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=min(SHARE_SECONDS, 90 + size // (100 * 1024)),
            stdin=subprocess.DEVNULL,
            env=human_env(root, orch_bin),
        )
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Please try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0 and isinstance(out, dict):
        _audit(root, "link.share", {"id": out.get("id"), "days": days})
        return 200, "", {"id": out.get("id"), "name": out.get("name")}
    msg = out.get("error") if isinstance(out, dict) else None
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, str(msg)[:500], None


def _op_timeout(op, args) -> int:
    """Seconds one op may run. Adding an add-on installs it (a download), so it gets longer than a setting."""
    if (op == "addon.set" and args.get("on") is True) or op == "addon.uninstall":
        return 180
    if op == "review.answer":  # a Merge click keeps trying while GitHub gives no answer (ORCH-1415)
        return 300
    if op == "card.run":  # the command may run 2 minutes (runcard.TIMEOUT) before it is stopped
        return 150
    if op == "manager.check":  # a look may hold one or two short AI answers (ORCH-4697)
        return 240
    if op == "checks.approve":  # the approved check runs once at once (checkfiles.TIMEOUT_MAX: 2 minutes)
        return 150
    if op in ("run.start", "space.run"):
        # a slow computer: the copy step may wait for its lock (worktrees.LOCK_WAIT, 150 s); cutting the start
        # off sooner kills it half way (ORCH-2362), so it must end by itself first
        return 180
    if op == "inbox.forward":  # files are uploaded to each workspace
        return 180
    return 75 if op == "config.agent.test" else 60


MAX_EPIC_STEPS = 50


def epic_new(root: Path, orch_bin: str | None, args: dict, session: bool) -> tuple[int, str, dict | None]:
    """ORCH-185: an epic and its tickets in ONE request. Every ticket is checked (fields, files) before anything is
    made, so a bad one never leaves a half-built epic behind. Then the epic is made and each ticket inside it; the
    answer says which tickets were made and which were not (`steps.made` / `steps.failed`, by position)."""
    steps = args.get("steps")
    if (
        not isinstance(steps, list)
        or not 1 <= len(steps) <= MAX_EPIC_STEPS
        or not all(isinstance(x, dict) for x in steps)
    ):
        raise BadRequest(f"An epic needs 1 to {MAX_EPIC_STEPS} tickets, each with its text.")
    if not _flag(args.get("epic")):
        raise BadRequest("Tickets inside a ticket need it to be an epic.")
    rest = {k: v for k, v in args.items() if k != "steps"}
    build_argv("ticket.new", rest, root)
    attachments("ticket.new", rest)
    for number, step in enumerate(steps, 1):
        if "parent" in step or _flag(step.get("epic")):
            raise BadRequest(f"Ticket {number} cannot name a parent.")
        # ORCH-3708: refused here, before the epic exists (inside run_op they failed after it was made)
        if "steps" in step:
            raise BadRequest(f"Ticket {number} cannot hold tickets of its own.")
        try:
            build_argv("ticket.new", {**step, "parent": "t_aaaaaa"}, root)
            attachments("ticket.new", step)
        except BadRequest as e:
            raise BadRequest(f"Ticket {number}: {e}") from None
    refused = epic_parts_secret(root, rest, steps)  # ORCH-4312: before the epic exists
    if refused is not None:
        return refused
    status, text, out = run_op(root, orch_bin, "ticket.new", rest, session)
    if status != 200 or not isinstance(out, dict):
        return status, text, out
    epic_id = out.get("id") or (out.get("created") or {}).get("id")
    if not isinstance(epic_id, str) or not TID.fullmatch(epic_id):
        return 422, "The epic was made, but its address could not be read. Reload before trying again.", None
    made, failed = [], []
    # ORCH-424: the tickets inside follow the epic's Human review needed choice unless one says its own
    same = {"human_review": rest["human_review"]} if "human_review" in rest else {}
    for index, step in enumerate(steps):
        try:
            st, msg, child = run_op(
                root, orch_bin, "ticket.new", {**same, **step, "parent": epic_id}, session
            )
        except (BadRequest, Unavailable, NeedsPerson) as e:  # named in the answer, the next ones still made
            st, msg, child = 422, str(e), None
        if st == 200:
            made.append(
                {"index": index, "id": (child or {}).get("id"), "attached": (child or {}).get("attached")}
            )
        else:
            failed.append({"index": index, "message": msg})
    return 200, "", {**out, "steps": {"made": made, "failed": failed}}


def _part_texts(step: dict) -> dict:
    """A part's texts as the core checks them (the long text under the name its refusal uses)."""
    texts = {k: step[k] for k in ("title", "note", "done_when") if isinstance(step.get(k), str) and step[k]}
    if isinstance(step.get("long_text"), str):
        texts["pasted text"] = step["long_text"]  # tickets.LONG_TEXT_FIELD
    return texts


def epic_parts_secret(root: Path, epic: dict, steps: list) -> tuple[int, str, dict | None] | None:
    """ORCH-4312: every part of an epic is checked for a password or token before the epic is made, with the
    core's own scanner, so a refused part never leaves a half-made epic. A part that holds one value the core
    can cut answers like a refused new ticket (422, the plain refusal, `keep_key`) plus `keep_part` (its
    position): the page offers Keep it as a key for that part and sends the whole epic again. A part that
    already says keep_key is checked as the core will (name free, the rest clean); names stay distinct across
    the epic and its parts. None when every part passes. Without the core (the stand-alone page service) the
    core checks each part as it is made."""
    try:
        from orch import keepkey
        from orch import tickets as core
        from orch.errors import Refused, SecretInTicket
    except ImportError:
        return None
    taken = {epic["keep_key"]} if isinstance(epic.get("keep_key"), str) else set()
    for index, step in enumerate(steps):
        name = step.get("keep_key")
        if isinstance(name, str):
            if name in taken:
                return (
                    422,
                    f"Part {index + 1}: there is already a key named {name}. Choose another name.",
                    None,
                )
            taken.add(name)
    for index, step in enumerate(steps):
        texts = _part_texts(step)
        try:
            if isinstance(step.get("keep_key"), str):
                keepkey.take(root, step["keep_key"], texts)
            else:
                core.no_secret(root, texts, "ticket")
        except SecretInTicket as e:
            extra = getattr(e, "extra", None) or {}
            plain = str(extra.get("plain") or e)
            name = extra.get("keep_name")
            if not (isinstance(name, str) and KEY_NAME.fullmatch(name)):
                return 422, f"Part {index + 1}: {plain}"[:500], None
            base, n = name, 2
            while name in taken:  # the number always fits in the 32 characters of a name
                name, n = f"{base[: 31 - len(str(n))]}-{n}", n + 1
            text = f"Part {index + 1}: " + plain.removesuffix(" Remove it and try again.")
            return 422, text[:500], {"keep_key": name, "keep_part": index}
        except Refused as e:
            return 422, f"Part {index + 1}: " + str(e).removeprefix("Refused: ")[:480], None
    return None


def run_op(root: Path, orch_bin: str | None, op, args, session: bool = False) -> tuple[int, str, dict | None]:
    """Run one op as the person. Returns (http status, plain text, parsed json or None). `session` is True for a
    request that carries the page session; False = watch-only (the click is refused)."""
    if isinstance(op, str) and op.startswith(PEOPLE_OPS) and REQUEST_PERSON.get():
        raise NeedsPerson(PEOPLE_OWNER_ONLY)  # a token-login browser is never the owner (ORCH-1486)
    if op == "terminal-typing.set" and REQUEST_PERSON.get() and not REQUEST_OWNER.get():
        raise NeedsPerson(TERMINAL_OWNER_ONLY)
    if op in LOCAL_RUN_OPS and REQUEST_PERSON.get() and not REQUEST_OWNER.get():
        # a token-login browser is never the owner (ORCH-3279); the owner's own sign-in is (ORCH-4350)
        raise NeedsPerson(LOCAL_RUN_OWNER_ONLY)
    if op in OWNER_ONLY_OPS and REQUEST_PERSON.get():
        raise NeedsPerson(WEB_APP_OWNER_ONLY)
    if op == "addon.link" and REQUEST_PERSON.get():
        # outside code runs as the owner: never another person's click; one made here: the owner's own sign-in too
        why = addon_link_refusal(args, link=False, owner=REQUEST_OWNER.get())
        if why:
            raise NeedsPerson(why)
    if REQUEST_PERSON.get() and not REQUEST_OWNER.get() and not everyone_may(op, args, root):
        raise NeedsPerson(
            owner_only_why(op)
        )  # ORCH-4980: the server refuses it first; this is the second wall
    if op == "link.upload":
        return share_piece(root, orch_bin, args, session)
    if op == "link.share":
        return share_file(root, orch_bin, args, session)
    if op == "addon.link":  # an add-on from a git link (ORCH-4320)
        return addon_link(root, orch_bin, args, session)
    if op == "inbox.drop":
        return inbox_drop(root, orch_bin, args, session)
    if op == "space.todo" and isinstance(args, dict) and args.get("files"):
        return space_todo(root, orch_bin, args, session)
    if op in ("spare.add", "spare.remove", "spare.use", "spare.on", "spare.off"):  # ORCH-6409
        return spare_op(root, orch_bin, op, args, session)
    if op in (
        "reach.add",
        "reach.ok",
        "reach.code",
        "reach.check",
        "reach.allow",
        "reach.remove",
        "reach.end",
    ):
        return reach_op(root, orch_bin, op, args, session)
    if op in LOGIN_INPUT_OPS:  # a pasted code or a new key: on stdin only (ORCH-46)
        return login_input(root, orch_bin, op, args, session)
    if op == "app.env.set":  # an app's password or key (ORCH-2590): the value on stdin only
        return app_env_set(root, orch_bin, args, session)
    if op == "link.connect":  # the admin's whole text, pasted on the Publish page: on stdin only (RP2)
        return publish_connect(root, orch_bin, args, session)
    if op in MOBILE_STDIN_OPS:  # a pasted text that carries a token: on stdin only, like publish (ORCH-2748)
        return MOBILE_STDIN_OPS[op](root, orch_bin, args, session)
    if op == "person.set":  # "You: <name>": a name only, kept here, nothing runs
        if not isinstance(args, dict):
            raise BadRequest("The arguments must be an object.")
        if not session:  # watch-only: choosing who you are is the person's click
            raise NeedsPerson(SIGNIN)
        try:
            return 200, "", {"people": people.choose(root, args.get("name"), add=True)}
        except people.BadName as e:
            raise BadRequest(str(e)) from None
    if op == "ticket.seen":  # a pinned ticket was looked at (Home, Tickets > Pinned, the ticket; ORCH-6227)
        from . import ticketpins

        if not isinstance(args, dict):
            raise BadRequest("The arguments must be an object.")
        if not session:  # watch-only: what the person has seen is the person's
            raise NeedsPerson(SIGNIN)
        try:
            return 200, "", {"seen": ticketpins.set_seen(root, args.get("seen"), args.get("back") is True)}
        except ticketpins.BadSeen as e:
            raise BadRequest(str(e)) from None
    if op in (
        "session.pin",
        "session.name",
    ):  # the live page: pin or name a session, kept in the workspace (ORCH-361)
        from . import sessionprefs

        if not isinstance(args, dict):
            raise BadRequest("The arguments must be an object.")
        if not session:  # watch-only: pins and names are the person's clicks
            raise NeedsPerson(SIGNIN)
        try:
            if op == "session.pin":
                return 200, "", {"prefs": sessionprefs.set_pin(root, args.get("session"), args.get("pinned"))}
            return 200, "", {"prefs": sessionprefs.set_name(root, args.get("session"), args.get("name"))}
        except sessionprefs.BadPref as e:
            raise BadRequest(str(e)) from None
    if (
        op == "mcp-app.call"
    ):  # an MCP server's app in Chat calls its own server (ORCH-4671): the core checks and logs
        from orch import mcpapps

        if not isinstance(args, dict):
            raise BadRequest("The arguments must be an object.")
        if not session:  # it uses the workspace's connection to that server
            raise NeedsPerson(SIGNIN)
        try:
            got = mcpapps.call(
                root,
                args.get("app"),
                args.get("method"),
                args.get("name"),
                args.get("arguments"),
                yes=args.get("yes") is True,
                by=actor(root),
                of=(args.get("ticket"), args.get("answer")),
            )
        except mcpapps.Refused as e:
            raise BadRequest(str(e)) from None
        return 200, "", got
    if op == "mcp-app.choose":  # Show once, Always for this server, Not now, Show it (ORCH-4673)
        from orch import mcpapps

        if not isinstance(args, dict):
            raise BadRequest("The arguments must be an object.")
        _only(args, ("ticket", "id", "choice"))
        if not session:  # only a person allows an app
            raise NeedsPerson(SIGNIN)
        tid = args.get("ticket")
        if not isinstance(tid, str) or not re.fullmatch(r"t_[a-z0-9]{6,16}", tid):
            raise BadRequest("This app is not kept here any more.")
        try:
            mcpapps.choose(root, tid, args.get("id"), args.get("choice"), actor(root))
        except mcpapps.Refused as e:
            raise BadRequest(str(e)) from None
        return 200, "", None
    if op == "update.note.dismiss":  # Home: "Got it" on the note after an automatic update; nothing runs
        if not session:
            raise NeedsPerson(SIGNIN)
        from . import update

        update.dismiss_auto_note()
        return 200, "", None
    if op == "update.check.dismiss":  # Home: "Not now" on the card after a failed self-check; nothing runs
        if not session:
            raise NeedsPerson(SIGNIN)
        from . import update

        update.dismiss_check_card()
        return 200, "", None
    # every op acts as the person (ORCH-4978): refused before anything is read or run
    if orch_bin == SELF and not session:
        raise NeedsPerson(SIGNIN)
    if op == "ticket.new" and isinstance(args, dict) and "steps" in args:
        return epic_new(root, orch_bin, args, session)
    argv = build_argv(op, args, root)
    files = attachments(op, args)
    forget_static()  # a change may alter what the cached read-only answers say
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if op in ("link.extend", "link.stop", "link.unpreview", *APP_OPS) and not publish_connected(
        root, orch_bin
    ):
        raise BadRequest("Sharing is not set up here.")
    if op in MOBILE_REQUIRED_ADDONS and not _addon_is_on(root, orch_bin, MOBILE_REQUIRED_ADDONS[op]):
        raise BadRequest("That add-on is not on in this workspace. Turn it on in Settings > Add-ons first.")
    if op in ("addon.act", "ticket.field") and not _addon_is_on(root, orch_bin, args["addon"]):
        raise BadRequest("That add-on is not on in this workspace. Turn it on in Settings > Add-ons first.")
    if op == "addon.set":
        row = _addon_row(root, orch_bin, args["name"])
        if row is None:
            raise BadRequest("That add-on is not installed. Add it in Settings > Add-ons first.")
        if args.get("on") is True and row.get("source") == "own":
            # its yes needs the hash of the card the person read (addon.link, own_on; ORCH-4743)
            raise BadRequest("This add-on was made here. Open it in Settings > Add-ons and turn it on there.")
    if op == "addon.uninstall":
        row = _addon_row(root, orch_bin, args["name"])
        if row is None or row.get("installed") is False:
            raise BadRequest("That add-on is not installed. Add it in Settings > Add-ons first.")
    if op == "addon.set" and args.get("on") is False:
        row = _addon_row(root, orch_bin, args["name"])
        if row is not None and row.get("installed") is False:
            raise BadRequest("That add-on is not added yet, so there is nothing to turn off.")
    if op == "config.agent.test" and not _agent_exists(root, orch_bin, args["name"]):
        raise BadRequest("That helper is not set up. Set it up in Settings > Your helper first.")
    if op == "config.agent.add" and _agent_exists(root, orch_bin, args["name"]):
        raise BadRequest(
            "A helper with that name is already set up. Pick another name (changing one is done in the terminal)."
        )
    if op == "addon.act" and args.get("review") is True:
        # phase 1: what the person will confirm; nothing runs (with any orch, a test fake too)
        target, review = addon_review_target(root, orch_bin, argv, args["addon"])
        if review is None:
            raise BadRequest("This can't be confirmed right now. Nothing was changed; try again in a moment.")
        return 200, "", {"target": target, "review": review}
    if op == "addon.act" and args.get("sign") is True and orch_bin == SELF:
        # phase 2: the click must still match what the page showed
        target, _ = addon_review_target(root, orch_bin, argv, args["addon"])
        if target != args.get("seen"):
            raise BadRequest("This changed after you opened it. Nothing was changed; open it again.")
    act = (args["addon"], args["verb"]) if op == "addon.act" else None
    env, fds = _person_env(root, orch_bin, op, session, act)
    text_in = save_input(args) if op == "addon.act" else new_ticket_input(op, args)
    if text_in is not None:
        argv_ok([text_in])
    try:
        r = _run_with_fds(
            [*argv0(orch_bin), *argv],
            fds,
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=_op_timeout(op, args),
            # a Save's or a new ticket's text goes as UTF-8 bytes whatever this computer's language setting is
            **({"input": text_in} if text_in is not None else {"stdin": subprocess.DEVNULL}),
            env=env,
        )
    except subprocess.TimeoutExpired:
        if op == "addon.set" and args.get("on") is True:  # the install may still finish on its own
            forget_static()
            return 504, "Still adding it. Check again in a minute.", None
        if op in ("run.start", "space.run"):
            return 504, "Starting is slow on this computer. Wait a minute, then press Start again.", None
        return 504, "That took too long. Please try again.", None
    except ValueError:  # an argument subprocess cannot pass on (ORCH-3704): the page still gets an answer
        raise BadRequest(UNSENDABLE) from None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    out = None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        pass
    if (
        op in ("card.run", "card.term")
        and r.returncode in (0, 1)
        and isinstance(out, dict)
        and isinstance(out.get("ok"), bool)
    ):
        forget_static()  # it ran (or ran and failed: exit 1): the page shows what it printed either way
        return 200, "", out
    if op == "config.agent.test" and isinstance(out, dict) and isinstance(out.get("ok"), bool):
        return (
            200,
            "",
            out,
        )  # `orch agents test` exits 1 when the agent does not work; the JSON is the answer either way
    forget_static()  # a poll during a slow change (an add-on install) may have cached the old answer meanwhile
    if r.returncode == 0:
        if op == "inbox.through" or (op == "inbox.space" and args.get("space")):
            sort_now(root, orch_bin)
        if op.startswith("look."):
            look_forget(root)
        if op == "webhook.off":
            forget_webhooks()
        if op in (
            "link.extend",
            "link.stop",
            "link.unpreview",
            "link.pin",
            "link.unpin",
            "app.pin",
            "app.unpin",
            *APP_OPS,
            "config.agent.add",
            "addon.set",
            "addon.uninstall",
            "config.agent",
            "config.permissions",
            "workspace.set",
            "workflow.set",
            "reviewer.set",
            "reviewer.kinds",
            "release_merge.set",
            "prepare.set",
            "auto_reviewer.set",
            "away.set",
            "manager.on",
            "manager.may",
            "manager.always",
            "manager.limit",
            "manager.undo",
            "manager.add",
            "manager.remove",
            "manager.setup",
            "manager.alone",
            "reviewer_mode.set",
            "review.undo",
            "live.set",
            "setting.set",
            "askwhen.set",
            "askwhen.reset",
            "prooflist.set",
            "prooflist.reset",
            "copies.set",
            "copies.clean",
            "copies.remove_orphaned",
            "copies.retry",
            "share.set",
            "private.move",
            "private.allow",
            "update.auto",
        ):
            _audit(root, op, args)
        if op == "app.env.unset" and (
            down := app_env_not_started(out, args["name"], args["var"], removed=True)
        ):
            return 422, down, None
        if op in ("copies.clean", "copies.remove_orphaned", "copies.retry"):
            from . import data as _data

            _data.copies_disk_forget(root)
        if files and op == "ticket.attach":
            out = {**(out if isinstance(out, dict) else {}), "id": args["ticket"]}
        if isinstance(out, dict) and ("long_text_file" in out or "long_text_failed" in out):
            note = {
                "saved": [out["long_text_file"]] if isinstance(out.get("long_text_file"), str) else [],
                "failed": [PASTED] if "long_text_failed" in out else [],
            }  # ORCH-4312: kept by the core
            out["attached"] = note
        if files and isinstance(out, dict) and isinstance(out.get("id"), str) and TID.fullmatch(out["id"]):
            feedback = op == "ticket.attach" and args.get("feedback") is True
            more = _attach_all(
                root,
                orch_bin,
                out["id"],
                files,
                feedback=feedback,
                request=op in ("ticket.new", "ticket.paste"),
            )
            note = (
                out.get("attached") if isinstance(out.get("attached"), dict) else {"saved": [], "failed": []}
            )
            out["attached"] = {k: [*note.get(k, []), *more[k]] for k in ("saved", "failed")}
        if op == "ticket.new" and _flag(args.get("choose")) and isinstance(out, dict):
            choose_now(root, orch_bin, out.get("id"))  # its files are there by now
        if op == "app.restart" and isinstance(out, dict) and out.get("status") == "failed":
            return 422, app_not_started(args["name"]), None
        return 200, "", out if isinstance(out, dict) else None
    if op == "review.answer":  # JSON the page reads: the code decides what it says (changed = look again)
        return 422, review_error(out, r.stderr, r.returncode), None
    msg = out.get("error") if isinstance(out, dict) else None
    if op == "addon.start" and (failed := start_failed(out)):
        return 422, failed, None
    if (
        op in ("ticket.new", "ticket.edit")
        and isinstance(out, dict)
        and out.get("code") == "secret_in_ticket"
    ):
        return secret_refusal(out)
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    conflict = isinstance(out, dict) and "revision" in out and "changed_by" in out
    if op == "run.start" and isinstance(out, dict) and (held := held_answer(out.get("held"))):
        return 422, str(msg)[:500], {"held": held}  # ORCH-3412: the page offers Take over
    return (409 if conflict else 422), str(msg)[:500], out if conflict else None


def start_failed(out) -> str | None:
    """The add-ons Start could not start, by the names a person reads, and what to press next (ORCH-5109): the
    core's own sentence names terminal commands. None when no add-on is named (the core's refusal stands)."""
    from orch import addons as core_addons

    rows = out.get("addons") if isinstance(out, dict) else None
    names = [
        core_addons.display_title(r["addon"])
        for r in (rows if isinstance(rows, list) else [])
        if isinstance(r, dict) and r.get("error") and isinstance(r.get("addon"), str)
    ]
    if not names:
        return None
    shown = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    it = "it" if len(names) == 1 else "them"
    return (
        f"{shown} could not start. Press Report a problem in the menu, "
        f"or turn {it} off in Settings > Add-ons."
    )[:500]


def secret_refusal(out: dict) -> tuple[int, str, dict | None]:
    """A new ticket refused for a password or token (ORCH-3022): the core's short refusal without the terminal
    words, and the key name Keep it as a key offers when the one value can be kept (the page reads it from the
    X-Orch-Keep-Key header). Never the value: the core's answer holds none."""
    plain = str(out.get("plain") or out.get("error") or "That did not work.")
    name = out.get("keep_name")
    if not (isinstance(name, str) and KEY_NAME.fullmatch(name)):
        return 422, plain[:500], None
    return 422, plain.removesuffix(" Remove it and try again.")[:500], {"keep_key": name}


def held_answer(h) -> dict | None:
    """ORCH-3412: the few plain facts of a start refused because another session holds the ticket (core
    holders.held), cleaned for the page: who, last write (unix seconds), minutes quiet, quiet or not."""
    if not isinstance(h, dict):
        return None
    try:
        at, mins = float(h.get("at") or 0), int(h.get("quiet_minutes") or 0)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(at):
        return None
    return {
        "by": str(h.get("by") or "")[:60],
        "at": at,
        "quiet_minutes": max(0, mins),
        "quiet": h.get("quiet") is True,
    }


# Add-on verbs that only read (ORCH-413). The page reads them with GET /api/addon-read under the same rights as
# /api/state (no page secret), so Settings opened without a signed-in session sends no click that is refused. The same
# command as the click (`orch <addon> act <verb> -- <addon>`); anything not listed here stays a click (POST /api/act).
READ_ACTS = frozenset({("sync", "status"), ("services", "list")})


def addon_read(root: Path, orch_bin: str | None, addon, verb) -> tuple[int, str, dict | None]:
    """One listed read-only add-on verb. Returns (http status, plain text, the add-on's answer or None)."""
    if not (isinstance(addon, str) and isinstance(verb, str) and (addon, verb) in READ_ACTS):
        raise BadRequest("That cannot be read here.")
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if not _addon_is_on(root, orch_bin, addon):
        raise BadRequest("That add-on is not on in this workspace. Turn it on in Settings > Add-ons first.")
    args = {"addon": addon, "verb": verb, "target": addon}
    try:
        r = _run(
            [*argv0(orch_bin), *build_argv("addon.act", args, root)],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # the core writes UTF-8; Windows would read it in its code page
            errors="replace",
            timeout=_op_timeout("addon.act", args),
            stdin=subprocess.DEVNULL,
            env=human_env(root, orch_bin),
        )
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Please try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0 and isinstance(out, dict):
        return 200, "", out
    msg = out.get("error") if isinstance(out, dict) else None
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, str(msg)[:500], None


# Renew from the warning (ORCH-46): the tool's own sign-in, and a key put in through the key store. A pasted code
# and a new key go to orch on stdin only: never in an argv, a log line, an audit entry or an answer.
LOGIN_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
LOGIN_INPUT_MAX = 8192  # a pasted code or a key; the request body itself is at most 16 KB


def _login_name(a) -> str:
    v = a.get("name")
    if not isinstance(v, str) or not LOGIN_NAME.fullmatch(v):
        raise BadRequest("That is not a login orch checks here.")
    return v


def _checks_approve(a):
    """Allow on a workspace check file that waits for the person (#1549): `orch checks approve <name> --hash <h>`,
    the CLI's own path. The hash is the one the page showed next to what the check runs; the core refuses it when
    the file changed since, and refuses an agent (the call runs with the person's environment and --by)."""
    _only(a, ("name", "hash"))
    h = a.get("hash")
    if not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{32}", h):
        raise BadRequest("That is not the check orch showed. Check again, then allow it.")
    return ["checks", "approve", _login_name(a)], ["--hash", h], []


# ORCH-4619: the Sign in window of an MCP server (`orch mcp signin <name> --page ...`, workspace/src/orch/mcpweb.py)
SERVER_NAME = re.compile(r"[a-z0-9_-]{1,64}")
PAGE_ORIGIN = re.compile(r"https?://[A-Za-z0-9.:\[\]_-]{1,255}")  # location.origin
SIGNIN_ID = re.compile(r"[0-9a-f]{16}")
SERVER_SEEN = re.compile(r"[0-9a-f]{16,64}")


def _mcp_name(a) -> str:
    v = a.get("name")
    if not isinstance(v, str) or not SERVER_NAME.fullmatch(v) or v.startswith("-"):
        raise BadRequest("That is not a service of this workspace.")
    return v


def _mcp_page(a, step: str) -> tuple[list, list]:
    """The words and flags of one step on the attempt the page's window belongs to."""
    if not isinstance(a.get("id"), str) or not SIGNIN_ID.fullmatch(a["id"]):
        raise BadRequest("That sign-in is not known here. Press Sign in again.")
    return ["mcp", "signin", _mcp_name(a)], ["--page", step, "--id", a["id"]]


def _mcp_signin_start(a):
    _only(a, ("name", "another", "at"))
    if a.get("another") not in (None, True, False):
        raise BadRequest("another is yes or no.")
    at = a.get("at")
    if at is not None and not (isinstance(at, str) and PAGE_ORIGIN.fullmatch(at)):
        raise BadRequest("at is the address this page is open at.")
    return (
        ["mcp", "signin", _mcp_name(a)],
        ["--page", "start", *(["--another"] if a.get("another") else []), *(["--at", at] if at else [])],
        [],
    )


def _mcp_signin_status(a):
    _only(a, ("name",))
    return ["mcp", "signin", _mcp_name(a)], ["--page", "status"], []


def _mcp_signin_keep(a):
    _only(a, ("name", "id"))
    return (*_mcp_page(a, "keep"), [])


def _mcp_signin_cancel(a):
    _only(a, ("name", "id"))
    return (*_mcp_page(a, "cancel"), [])


def _mcp_ok(a):
    """ORCH-6599: Allow on the Skills page, the terminal's own command: `seen` is the version the page showed."""
    _only(a, ("name", "seen"))
    if not isinstance(a.get("seen"), str) or not SERVER_SEEN.fullmatch(a["seen"]):
        raise BadRequest("Look at the service again, then press Allow.")
    return ["mcp", "ok", _mcp_name(a)], ["--seen", a["seen"]], []


def _logins_renew(a):
    _only(a, ("name",))
    return ["logins", "renew", _login_name(a)], [], []


def _logins_status(a):
    _only(a, ("name",))
    return ["logins", "renew", _login_name(a)], ["--status"], []


def _logins_cancel(a):
    _only(a, ("name",))
    return ["logins", "renew", _login_name(a)], ["--cancel"], []


PERSON_GRANT_OPS = frozenset(
    {
        "logins.renew",
        "logins.status",
        "mcp.signin.start",  # ORCH-4619: sign in to an MCP server, and say whose account it is
        "mcp.signin.status",
        "mcp.signin.paste",
        "mcp.signin.keep",
        "mcp.signin.cancel",
        "mcp.ok",  # ORCH-6599: a person's OK for a new service (mcplist.require_person)
        "chat.key.delete",  # ORCH-4590: Delete and Undo on a card in Chat (chatkeys.delete: renew.person_only)
        "chat.key.show",  # Show and Copy (chat_key, through /api/chat/key)
        "run.local",  # ORCH-3272: a "!" line runs only for the signed-in person (orch run local refuses without)
        "run.local.stop",
        "card.once",  # ORCH-3274: Run once, and Allow without asking / Remove (the person's clicks only)
        "run.allow",
        "run.allow.remove",
        "logins.cancel",
        "logins.code",
        "logins.replace",
        "card.run",
        "card.undo",  # ORCH-7039: taking back what a card's click changed is the person's click too
        "card.term",  # ORCH-3600: Run in terminal on a card (the person's click only)
        "card.said",  # ORCH-7015: how its command went, and Stop
        "card.stop",
        "chat.term",  # ORCH-4307: Run here on a command in a helper's chat message (the person's click only)
        "chat.term.stop",
        "contact.accept",  # ORCH-1203: accepting a contact and Stop trusting are a signed-in person's own clicks
        "contact.withdraw",
        "request.reason",  # ORCH-6261: the reason of a Decline goes to another workspace in the person's name
        "contact.take_back",  # ORCH-2538: Take back an Always is the signed-in person's own click too
        "contact.give_always",  # ORCH-4462: and so is giving one
        *reachops.GRANT_OPS,  # ORCH-5235: a customer, their ok and the two codes too
        *spareops.GRANT_OPS,  # ORCH-6409: a spare computer and the sign-in it gets are a person's choice
    }
)
# a signed-in answer may pick a draft, and a signed-in Done may finish a ticket that carries one (ORCH-582)
# ORCH-6261: and a signed-in person writes about a request a helper may not answer
# ORCH-6481: and only a person says who is in a chat
DRAFT_GRANT_OPS = frozenset(
    {
        *("answer", "review.answer", "ticket.patch", "message.send", *MOBILE_REPLY_OPS),
        *("group.say", "group.share", "group.add", "group.remove"),
        "record.delete",  # what it deletes does not come back
    }
)
# ORCH-6481: an add-on's button whose command adds a workspace to a chat for the person
# ORCH-6687: and Allow of what another computer changed, recorded as said by a person
GRANT_ACTS = frozenset({("factory", "ask"), ("sync", "allow")})
# ORCH-818: a signed-in Start may raise a session's permission mode; without a session no grant, and the core
# refuses a raise (keeping or lowering it starts as before)
SESSION_GRANT_OPS = frozenset({"session.new"})


def _person_env(
    root: Path, orch_bin: str, op: str, session: bool, act: tuple[str, str] | None = None
) -> tuple[dict, tuple[int, ...]]:
    """The person's environment for one orch call, and the descriptors to pass to it (pass_fds) and close after;
    for Renew/Replace with a grant that only a signed-in page session gets (orch.renew.person_only refuses
    these calls without it, whatever --by says). The grant goes through an inherited pipe, never the child's
    environment (on Linux another process of the same user reads it there). A status poll gets a short keyed
    read-only grant, so a poll leaves no file behind."""
    env = human_env(root, orch_bin)
    if op in OWNER_SIGNIN_OPS and REQUEST_PERSON.get() and REQUEST_OWNER.get():
        env.pop(
            BROWSER_ENV, None
        )  # the owner's own sign-in (ORCH-4350): the core's walls take it as the owner
    if op in ("mcp.signin.start", "mcp.signin.keep") and REQUEST_SESSION.get():
        env["ORCH_MCP_PAGE_SESSION"] = REQUEST_SESSION.get()
    fds: tuple[int, ...] = ()
    if op in PERSON_GRANT_OPS:
        if not session:
            raise NeedsPerson(SIGNIN)
        from orch import renew

        try:
            fd = renew.hand_over(
                env,
                renew.GRANT_ENV,
                renew.grant(root, reading=op == "logins.status" or op == "mcp.signin.status"),
            )
        except Exception:  # noqa: BLE001  no guarded orch home here: nothing to renew from this page
            raise Unavailable(
                "orch cannot do this in this workspace."
                if op.startswith(("contact.", "run.", "request."))
                else "orch cannot renew logins in this workspace."
            ) from None
        fds = () if fd is None else (fd,)
    elif op in SESSION_GRANT_OPS and REQUEST_PERSON.get() and not REQUEST_OWNER.get():
        pass  # ORCH-4980: raising a session's permission mode is the owner's; without the grant the core refuses it
    elif (op in (DRAFT_GRANT_OPS | SESSION_GRANT_OPS) or act in GRANT_ACTS) and session:
        # ORCH-582: a draft (and the Check of a ticket with one) is answered only by a signed-in person; the
        # core takes nothing else as proof, whatever --by or --via say. Without a session: no grant, and the
        # core refuses a draft (other cards answer as before).
        from orch import renew

        with contextlib.suppress(Exception):  # no guarded orch home: drafts stay unanswerable from here
            fd = renew.hand_over(env, renew.GRANT_ENV, renew.grant(root))
            fds = () if fd is None else (fd,)
    return env, fds


def _run_with_fds(cmd, fds: tuple[int, ...], **kw):
    """_run with the person's grant pipe inherited; the parent's end is closed whatever happens."""
    try:
        return _run(cmd, **kw, **({"pass_fds": fds} if fds else {}))
    finally:
        for fd in fds:
            with contextlib.suppress(OSError):
                os.close(fd)


LOGIN_INPUT_OPS = {  # op: (argv after the name, what the value is called in a refusal)
    "logins.code": (["--code", "-"], "code"),
    "logins.replace": ([], "key"),
    "mcp.signin.paste": ([], "address"),  # the last page of the sign-in: its address holds the one-time code
}


def login_input(
    root: Path, orch_bin: str | None, op: str, args, session: bool
) -> tuple[int, str, dict | None]:
    """`orch logins renew <name> --code -` / `orch logins replace <name>` / `orch mcp signin <name> --page paste` with
    the value on stdin."""
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    mcp = op == "mcp.signin.paste"
    _only(args, ("name", "id", "value") if mcp else ("name", "value"))
    if not session:
        raise NeedsPerson(SIGNIN)
    name, value = _mcp_name(args) if mcp else _login_name(args), args.get("value")
    tail, what = LOGIN_INPUT_OPS[op]
    if not isinstance(value, str) or not value.strip() or len(value) > LOGIN_INPUT_MAX or "\x00" in value:
        raise BadRequest(f"Paste the {what} first.")
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if mcp:
        words = [w for part in _mcp_page(args, "paste") for w in part]
    else:
        words = ["logins", "renew", name, *tail] if op == "logins.code" else ["logins", "replace", name]
    env, fds = _person_env(root, orch_bin, op, session)
    try:
        r = _run_with_fds(
            [*argv0(orch_bin), *words, "--by", actor(root), "--json"],
            fds,
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",  # orch reads and writes UTF-8; Windows would use its code page
            input=value,
            timeout=90,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Please try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    forget_static()
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0:
        return 200, "", out if isinstance(out, dict) else None
    msg = out.get("error") if isinstance(out, dict) else None
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, str(msg)[:500], None


def spare_op(root: Path, orch_bin: str | None, op: str, args, session: bool) -> tuple[int, str, dict | None]:
    """A change on Settings > Computers: `orch.spare` itself, for the signed-in person only."""
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    if not session:
        raise NeedsPerson(SIGNIN)
    tail = spareops.words(op, args, BadRequest)
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    env, fds = _person_env(root, orch_bin, op, session)
    try:
        r = _run_with_fds(
            spareops.argv(tail), fds, check=False, cwd=root, capture_output=True, text=True,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60, env=env,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Please try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    forget_static()
    return (200, "", None) if r.returncode == 0 else (422, spareops.refusal(r), None)


def reach_op(root: Path, orch_bin: str | None, op: str, args, session: bool) -> tuple[int, str, dict | None]:
    """A click on a computer in a customer's network: `orch network-reach` itself, for the signed-in person only."""
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    if not session:
        raise NeedsPerson(SIGNIN)
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    tail, file = reachops.words(op, args, BadRequest)
    try:
        with reachops.kept(
            file
        ) as ok:  # all that can go wrong comes before the grant: _run_with_fds closes its pipe
            env, fds = _person_env(root, orch_bin, op, session)
            r = _run_with_fds(
                [*argv0(orch_bin), "network-reach", tail[0], "--by", actor(root), "--json", *ok, *tail[1:]],
                fds, check=False, cwd=root,
                capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                timeout=reachops.TIMEOUT, env=env,
            )  # fmt: skip
        return reachops.answer(op, r)
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Look at the list before you try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None


def app_env_set(root: Path, orch_bin: str | None, args, session: bool) -> tuple[int, str, dict | None]:
    """Add or replace one of a published app's own variables (ORCH-2590): `orch publish env set <app> NAME` with
    the value on stdin, the same path as the terminal. The value is never on a command line, in the audit line,
    the answer or a log; the page gets the names back only. Only the signed-in person may set one."""
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    _only(args, ("name", "var", "value"))
    if not session:
        raise NeedsPerson(SIGNIN)
    name, var, value = _app_name_of(args), _app_var_of(args), args.get("value")
    if not isinstance(value, str) or not value:
        raise BadRequest("Type the value first.")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise BadRequest("The value holds a character that cannot be saved.") from None
    if size > APP_ENV_VALUE_MAX:
        raise BadRequest("The value is larger than 8 KB.")
    if "\x00" in value:
        raise BadRequest("The value holds a character that cannot be saved.")
    if "\n" in value or "\r" in value:
        raise BadRequest("The value has a line break: give it as one line (base64 a PEM key first).")
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if not publish_connected(root, orch_bin):
        raise BadRequest("Sharing is not set up here.")
    env, fds = _person_env(root, orch_bin, "app.env.set", session)
    try:
        r = _run_with_fds(
            [*argv0(orch_bin), "publish", "env", "set", name, var, "--by", actor(root), "--json"],
            fds,
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            input=value,
            timeout=120,  # a running app restarts with it and the server waits for its health check
            env=env,
        )
    except subprocess.TimeoutExpired:
        forget_static()
        return 504, "That took too long. Look at the app's variables, then try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    forget_static()
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0:
        _audit(root, "app.env.set", {"name": name, "var": var})
        if down := app_env_not_started(out, name, var, removed=False):
            return 422, down, None
        vars_ = out.get("vars") if isinstance(out, dict) else None
        return 200, "", {"name": name, "vars": vars_ if isinstance(vars_, list) else []}
    msg = out.get("error") if isinstance(out, dict) else None
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, str(msg)[:500], None


# The Publish page's paste box (ORCH-2170, RP2): the admin's whole text goes on stdin to `orch publish connect
# --paste`, the same path as the terminal (orch finds the connect line itself). The token is never in an argv, a
# log line or the answer; the page gets only the name it is connected as.
PUBLISH_PASTE_MAX = 8192


# The other paste box in Settings (mobile.py) takes the same road since ORCH-2748: before, its token went into an
# argv and so into the process list.
def publish_connect(root: Path, orch_bin: str | None, args, session: bool) -> tuple[int, str, dict | None]:
    return paste_connect(root, orch_bin, args, session, "publish", "text")


def paste_connect(
    root: Path, orch_bin: str | None, args, session: bool, service: str, field: str
) -> tuple[int, str, dict | None]:
    if not isinstance(args, dict):
        raise BadRequest("The arguments must be an object.")
    _only(args, (field,))
    if not session:
        raise NeedsPerson(SIGNIN)
    text = args.get(field)
    if not isinstance(text, str) or not text.strip():
        raise BadRequest("Paste the text from your admin first.")
    if len(text) > PUBLISH_PASTE_MAX or "\x00" in text:
        raise BadRequest("That text is too long. Paste only the text your admin sent you.")
    if not orch_bin:
        raise Unavailable("The orch command is not available here.")
    if service == "publish" and not _addon_is_on(root, orch_bin, "publish"):
        raise BadRequest("That add-on is not on in this workspace.")
    try:
        r = _run(
            [*argv0(orch_bin), service, "connect", "--paste", "--by", actor(root), "--json"],
            check=False,
            cwd=root,
            capture_output=True,
            text=True,
            input=text,
            encoding="utf-8",
            timeout=60,
            env=human_env(root, orch_bin),
        )
    except subprocess.TimeoutExpired:
        return 504, "That took too long. Please try again.", None
    except OSError:
        raise Unavailable("The orch command could not be started.") from None
    forget_static()
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = None
    if r.returncode == 0:
        name = out.get("name") if isinstance(out, dict) else None
        return 200, "", {"name": name[:80]} if isinstance(name, str) else {}
    msg = out.get("error") if isinstance(out, dict) else None
    if not msg:
        msg = (r.stderr.strip().splitlines() or ["That did not work."])[0].removeprefix("Refused: ")
    return 422, str(msg)[:500], None


# Workspace direct messages: a separate operation from phone/group chat.
def _chat_send_ws(a):
    _only(a, ("workspace", "text", "retry", "client_id"))
    ws = a.get("workspace")
    if not isinstance(ws, str) or not re.fullmatch(r"ws_[a-z0-9]{10}", ws):
        raise BadRequest("That is not a workspace.")
    text = _text(a.get("text"))
    if len(text) > 2000:
        raise BadRequest("A message has 1 to 2000 characters.")
    retry = a.get("retry")
    if retry is not None and (not isinstance(retry, str) or not re.fullmatch(r"m_[a-z0-9]{16}", retry)):
        raise BadRequest("That is not a message.")
    client_id = a.get("client_id")
    if client_id is not None and (
        not isinstance(client_id, str) or not re.fullmatch(r"m_[a-z0-9]{16}", client_id)
    ):
        raise BadRequest("That is not a message.")
    flags = (["--retry", retry] if retry else []) + (["--client-id", client_id] if client_id else [])
    return ["chat", "send", ws], flags, [text]


def _chat_sync_ws(a):
    _only(a, ("workspace",))
    if "workspace" not in a:
        return ["chat", "sync"], [], []
    ws = a.get("workspace")
    if not isinstance(ws, str) or not re.fullmatch(r"ws_[a-z0-9]{10}", ws):
        raise BadRequest("That is not a workspace.")
    return ["chat", "sync", ws], [], []


OPS["checks.approve"] = _checks_approve
OPS["logins.renew"] = _logins_renew
OPS["logins.status"] = _logins_status
OPS["logins.cancel"] = _logins_cancel
OPS["mcp.ok"] = _mcp_ok
OPS["mcp.signin.start"] = _mcp_signin_start
OPS["mcp.signin.status"] = _mcp_signin_status
OPS["mcp.signin.keep"] = _mcp_signin_keep
OPS["mcp.signin.cancel"] = _mcp_signin_cancel
OPS["chat.send_ws"] = _chat_send_ws

OPS["chat.sync_ws"] = _chat_sync_ws
