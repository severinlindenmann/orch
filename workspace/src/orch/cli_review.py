"""`orch review`: the Review stack from a terminal. A helper puts a card in with `orch ask
--draft/--choose/...` (ask_card below) and waits for the answer (`wait`); a person answers
(`answer`) as the person chosen in orch. No subcommand starts the page."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from orch import (
    arrived,
    attention,
    cardkinds,
    dashshots,
    ghmerge,
    history,
    macheld,
    nextstep,
    ownerpick,
    refusals,
    review,
    review_server,
    runs_live,
    safefile,
    spaces,
    tickets,
)
from orch.errors import Refused

SUBS = (
    "list",
    "answer",
    "wait",
    "link",
    "tend",
    "tend-releases",
    "accepted",
    "verdict",
    "security",
    "undo",
    "challenge",
)
CARD_KINDS = ("draft", "link", "plan", "choose", "run", "tries")
SUGGEST_VERDICTS = ("ok", "no")
LINKS_MAX = 5  # what a card without options can suggest: approve or don't do
KEY_RE = re.compile(r"review|q[0-9]+")


class ReviewError(Refused):
    """A refusal with a contract error code (`{"error", "code"}`, exit 2)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.extra = {"code": code}


def add_parsers(sub, common) -> None:
    r = sub.add_parser(
        "review", parents=[common], help="the page where you answer what waits for you (list, answer, link)"
    )
    r.add_argument(
        "--port", type=int, default=review_server.DEFAULT_PORT, help="the page's port (default 8432)"
    )
    r.add_argument("--until", metavar="HH:MM", help="stop the page at this time of day (default 23:59)")
    r.add_argument("--no-open", action="store_true", help="do not open the browser")
    s = r.add_subparsers(dest="sub", metavar="<command>")
    x = s.add_parser("list", parents=[common], help="what waits for an answer (or --answered)")
    x.add_argument("--answered", action="store_true", help="the answers already given, newest first")
    x.add_argument(
        "--group",
        choices=("quick", "short", "time"),
        help="only Quick look, Short decision or Take your time",
    )
    x.add_argument(
        "--week",
        action="store_true",
        help="this week's undos, work sent back after an accept and missed deadlines",
    )
    x.add_argument(
        "--space",
        metavar="SPACE",
        help="only the cards of this Space (its name or id); 'all' for every card. Without it the list "
        "shows the cards outside Spaces and one line per Space that waits "
        "(--json: every card, with its space)",
    )

    x = s.add_parser("answer", parents=[common], help="answer one card")
    x.add_argument("ticket")
    x.add_argument("key", help="the question (q3) or 'review' for a ticket in Review")
    x.add_argument("--verdict", required=True, choices=review.VERDICTS, help="ok, no or talk (with a note)")
    x.add_argument("--picked", metavar="ID")
    x.add_argument("--note", metavar="JSON", help="changes, words, pins (JSON, at most 8 KB)")
    x.add_argument("--digest", metavar="D", help="the card as it was shown")
    x.add_argument("--change", action="store_true", help="answer a question again that has an answer")
    x.add_argument("--via", default="cli", metavar="WORD")

    x = s.add_parser("run", parents=[common], help="run a run card's command (the signed-in person's click)")
    x.add_argument("ticket")
    x.add_argument("key", help="the question (q3)")
    x.add_argument("--digest", metavar="D", required=True, help="the card as it was shown")
    x.add_argument("--confirmed", action="store_true", help="the person confirmed a command not orch's")
    x.add_argument("--undo", action="store_true", help="take back a setting this card's click changed")
    x.add_argument("--via", default="cli", metavar="WORD", help="where the click comes from")
    x.add_argument(
        "--terminal",
        action="store_true",
        help="open the command in the page's terminal, waiting for Enter (a command orch did not check)",
    )

    # ORCH-3600: what the terminal window Run in terminal opened runs (its one-time code is in ORCH_CARDRUN)
    x = s.add_parser("termrun", parents=[common], help=argparse.SUPPRESS)
    x.add_argument("ticket")
    x.add_argument("key")

    # ORCH-7015: the person says how a card's command went, or stops it (the page's click only)
    x = s.add_parser("ran", parents=[common], help=argparse.SUPPRESS)
    x.add_argument("ticket")
    x.add_argument("key")
    x.add_argument("--digest")
    x.add_argument("--via")
    g = x.add_mutually_exclusive_group(required=True)
    g.add_argument("--worked", action="store_true")
    g.add_argument("--failed", action="store_true")
    g.add_argument("--stop", action="store_true")

    # ORCH-865: what the terminal window Run it now opened runs (its one-time code is in ORCH_SIGNIN)
    x = s.add_parser("signin", parents=[common], help=argparse.SUPPRESS)
    x.add_argument("ticket")
    x.add_argument("key")

    x = s.add_parser("wait", parents=[common], help="wait until a card is answered")
    x.add_argument("ticket")
    x.add_argument("question", nargs="?", help="the question (default: the latest card)")
    x.add_argument("--timeout", type=int, default=600, metavar="SECONDS")
    s.add_parser("link", parents=[common], help="the address of the review page")
    x = s.add_parser(
        "tend", parents=[common], help="the Reviewer's pass: accept small finished work for the owner"
    )
    x.add_argument("--dry-run", action="store_true", help="only say what it would do")
    x = s.add_parser(
        "tend-releases",
        parents=[common],
        help="merge green release cards for the owner when Settings allow it (workflow.release_merge)",
    )
    x.add_argument("--dry-run", action="store_true", help="only say what it would do")
    x = s.add_parser(
        "verdict",
        parents=[common],
        help="the Reviewer's second look decides one ticket (accept, back, leave)",
    )
    x.add_argument("ticket")
    x.add_argument("word", choices=("accept", "back", "leave"), help="accept, back or leave")
    x.add_argument("why", help="one line why")
    x.add_argument(
        "--point", action="append", default=[], metavar="TEXT", help="one point and what you saw (repeat)"
    )
    x = s.add_parser(
        "security",
        parents=[common],
        help="the security review of one pull request records its verdict (ok or problems), or the pull "
        "request that fixes its finding (fixed-by)",
    )
    x.add_argument("pr", type=int, help="the pull request number")
    x.add_argument(
        "word",
        choices=("ok", "problems", "fixed-by"),
        help="ok: nothing High or Medium left; else problems; fixed-by <M>: pull request M fixes the finding",
    )
    x.add_argument(
        "why", help="one line: the worst finding, or what was checked; for fixed-by the fix's number"
    )
    x.add_argument(
        "--sha", metavar="COMMIT", help="the commit you reviewed (from the brief); needed for ok and problems"
    )
    x = s.add_parser(
        "undo", parents=[common], help="undo what the Reviewer, Auto Reviewer or Away mode did on a ticket"
    )
    x.add_argument("ticket")
    x.add_argument("question", nargs="?", help="an answer to undo (q3); without it the accept or send-back")
    x = s.add_parser(
        "challenge",
        parents=[common],
        help="the evidence challenger checks one finished ticket now (each part of Done when: seen, not seen "
        "or contradicted)",
    )
    x.add_argument("ticket")
    x.add_argument(
        "--dry-run", action="store_true", help="only print the points; nothing is written on the ticket"
    )
    x.add_argument("--show-prompt", action="store_true", help="print what would be sent and send nothing")
    x = s.add_parser("accepted", parents=[common], help="what the Reviewer accepted for you")
    x.add_argument(
        "--since", default="today", metavar="WHEN", help="today (default), yesterday or YYYY-MM-DD"
    )
    x.add_argument("--phone", action="store_true", help=argparse.SUPPRESS)  # relay add-on, see its skill


def _ticket(root: Path, args) -> dict:
    try:
        return tickets.load(root, tickets.resolve_cli(root, args.ticket, json_output=args.json))
    except Refused as e:
        raise ReviewError("not_found", str(e)) from None


def _guard(fn, *a, **kw):
    """Plain Refused from the core becomes code `refused`."""
    try:
        return fn(*a, **kw)
    except ReviewError:
        raise
    except Refused as e:
        if getattr(e, "extra", None):
            raise
        err = ReviewError("refused", str(e))
        err.hint = e.hint  # the command that works goes along (ORCH-4719)
        raise err from None


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def _when(at) -> str:
    return review._when(at)


# ------------------------------------------------------------------ cards for `orch ask`


TEXT_MAX = 64 * 1024  # a text or glance card shows at most this much of its file


def _card_path(root: Path, tid: str | None, src: str) -> str:
    """One spelling for a card's file, whatever the helper typed (ORCH-2364): forward slashes, and the
    ticket's own file as artifacts/<name>. That is what `orch ticket artifacts` and `artifacts-dir` print
    (.orch/tickets/<this ticket>/artifacts/<name>, also with backslashes, ORCH-1777), the same file by its
    full path on this computer, and a bare name that is in the artifacts folder and not in the workspace
    folder. Any other path comes back as typed, for the reader to accept or refuse."""
    path = src.strip().replace("\\", "/")
    if os.path.isabs(src.strip()):
        base = os.path.realpath(root).replace("\\", "/").rstrip("/") + "/"
        folder, name = os.path.split(os.path.abspath(src.strip()))  # the folder's links, never the file's
        full = os.path.join(os.path.realpath(folder), name).replace("\\", "/")
        fold = (lambda x: x.lower()) if os.name == "nt" else (lambda x: x)
        if not fold(full).startswith(fold(base)):
            return path  # outside the workspace: refused by the reader, with the form that works
        path = full[len(base) :]
    while path.startswith("./"):
        path = path[2:]
    own = f".orch/tickets/{tid}/artifacts/" if tid else None
    if own and path.startswith(own) and len(path) > len(own):
        return "artifacts/" + path[len(own) :]
    if tid and path and "/" not in path and not (Path(root) / path).exists():
        if (tickets.artifacts_path(root, tid) / path).is_file():
            return "artifacts/" + path
    return path


def _read_small(root: Path, tid: str | None, src: str, where: str = "file") -> bytes:
    """A text or card file for a card, at most 64 KB: artifacts/<name> is the ticket's own file (as images
    and pages are), anything else a file in the workspace (`_card_path` reads the other spellings of the
    ticket's own file as artifacts/<name>); any other .orch or .git path is refused. Each refusal names its
    cause and the next step."""
    path = _card_path(root, tid, src)
    shown = src[:120]
    parts = safefile._parts(path)
    if parts is None:
        raise Refused(
            f"{where}: '{shown}' is not a plain path inside the workspace; "
            "give it like docs/x.md or artifacts/<name>."
        )
    inside = next(
        (p.rstrip(". ").lower() for p in parts if p.rstrip(". ").lower() in (".orch", ".git")), None
    )
    if inside:
        raise Refused(
            f"{where}: '{shown}' is inside a {inside} folder a card does not read; "
            "give a file of this ticket as artifacts/<name>."
        )
    try:
        if parts[0] == "artifacts" and len(parts) > 1:
            if tid is None:
                raise Refused(f"{where}: artifacts/<name> needs a ticket; give the ticket id to `orch ask`.")
            checked = f".orch/tickets/{tid}/{path}"
            data = safefile.read_ticket_file(root, tid, "artifacts", "/".join(parts[1:]), TEXT_MAX)
        else:
            checked = path
            data = safefile.open_file_ref(root, path, TEXT_MAX)
    except safefile.TooLarge:
        raise Refused(
            f"{where}: '{shown}' is over the {TEXT_MAX // 1024} KB limit for a text card; "
            "shorten it or show it as a page (.html)."
        ) from None
    if data is None:
        raise Refused(
            f"{where}: '{shown}' was not found (checked {checked}); "
            f"put the file there or check the name with `orch ticket artifacts-dir {tid or '<ticket>'}`."
        )
    macheld.refuse_if_held(root, data, where)  # mac.md §2.1: a card's words go to the phone and to sync
    return data


def _from_own_copy(root: Path, tid: str | None, src: str) -> str | None:
    """A file in THIS ticket's own working copy (ORCH-3547): a helper there writes its draft into the copy,
    also into the copy's own .orch/tickets/<tid>/artifacts/ (a relative artifacts path resolves there). Copy
    it into the real ticket's artifacts and return artifacts/<name>: the card shows it, the ticket keeps it.
    None for anything else (a workspace file, another copy, a link, an .orch or .git path other than this
    ticket's artifacts): the normal rules and their refusals apply."""
    if not tid or not src.strip():
        return None
    given = Path(os.path.abspath(os.path.expanduser(src.strip())))
    if not os.path.isabs(src.strip()) and Path.cwd().resolve() == Path(root).resolve():
        return None  # a relative path at the workspace root: a workspace file, read as before
    own = tickets.own_copy(root, tid)
    if own is None:
        return None
    rel = None
    for b in (Path(os.path.abspath(own)), own):
        with contextlib.suppress(ValueError):
            rel = given.relative_to(b)
            break
    if rel is None or not rel.parts or ".." in rel.parts:
        return None
    parts = list(rel.parts)
    head = [".orch", "tickets", tid, "artifacts"]
    try:
        if parts[:4] == head and len(parts) > 4:
            name = parts[4:]
            data = safefile._read_parts(own, head, name, tickets.MAX_PROOF_BYTES)
        else:
            name = parts[-1:]
            data = safefile.open_file_ref(own, "/".join(parts), tickets.MAX_PROOF_BYTES)
    except safefile.TooLarge:
        return None
    if data is None or safefile._parts("/".join(name)) is None:
        return None
    mirror = parts[:4] == head  # the copy's own artifacts folder mirrors the ticket's: a newer draft replaces
    cur = tickets.artifacts_dir(root, tid)
    for part in name[:-1]:
        cur = cur / part
        if cur.is_symlink() or (cur.exists() and not cur.is_dir()):
            return None
        cur.mkdir(exist_ok=True)
    dest = cur / name[-1]
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        return None
    if not mirror and dest.exists() and dest.read_bytes() != data:
        raise Refused(
            f"file: the ticket already has another artifacts/{'/'.join(name)}; give your file another name."
        )
    fd, tmp = tempfile.mkstemp(dir=cur, prefix=".card-")  # a new file swapped in: never writes through a link
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        return None
    return "artifacts/" + "/".join(name)


_FENCE = "```"  # a code block starts and ends at a line that begins with this (fileviewer.js renderMd)


def _md_paras(parts: list[str], limit: int = 2000) -> list[str]:
    """ORCH-5493: the parts of a Markdown file as a card keeps them. The card shows them joined again by an
    empty line, as Markdown, so a part keeps the spaces its first line starts with (a part of a code block
    after an empty line is still indented Python or YAML): only empty lines and the spaces at its end go.
    A part cut at the limit inside a code block gets the block's closing line, so what follows on the card
    is not shown as code; when the file's block goes on in the next part, that part opens it again."""
    out, inside, shown = [], False, False  # in a code block where this part starts: in the file, on the card
    for part in parts:
        part = re.sub(r"\A(?:[ \t]*\n)+", "", part).rstrip()
        if inside and not shown and part.startswith(_FENCE):
            part, inside = part.partition("\n")[2], False  # the closing line of a block closed at a cut
        kept = (_FENCE + "\n" if inside and not shown else "") + part
        inside = _in_code(part, inside)
        if len(kept) > limit:
            kept = kept[: limit - len(_FENCE) - 1].rstrip()
            if _in_code(kept, shown):
                kept += "\n" + _FENCE
        shown = _in_code(kept, shown)
        if kept:
            out.append(kept)
    return out


def _in_code(text: str, inside: bool) -> bool:
    for line in text.split("\n"):
        inside ^= line.startswith(_FENCE)
    return inside


def _file_preview(root: Path, src: str, where: str, tid: str | None = None) -> dict:
    src = _from_own_copy(root, tid, src) or src
    ext = Path(src).suffix.lower()
    kind = review.FILE_TYPES.get(ext)
    if kind in ("img", "page"):
        path = _card_path(root, tid, src)
        if os.path.isabs(path) or re.match(r"[A-Za-z]:/", path):
            # ORCH-3399: a full path outside the workspace; a card shows only files the workspace holds
            raise Refused(
                f"{where}: '{src.strip()[:200]}' is outside this workspace, and a card shows only files"
                f" in it. Copy it into the ticket's files (orch ticket artifacts-dir {tid or '<ticket>'})"
                " and give artifacts/<name>."
            )
        return {"type": kind, "src": path}
    if ext in (".md", ".txt"):
        data = _read_small(root, tid, src, where)
        # a file saved on Windows (CRLF) reads like any other: its line ends are no control characters
        text = data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
        parts = [p for p in re.split(r"\n\s*\n", text) if p.strip()][:50]
        return {
            "type": "doc",
            "heading": re.split(r"[\\/]", src.strip())[-1],
            "paras": _md_paras(parts) if ext == ".md" else [p.strip()[:2000] for p in parts],
        }
    if ext == ".json":  # a glance card (ORCH-329): headline, progress, chips, flow, chart, diff, details
        data = _read_small(root, tid, src, where)
        try:
            pv = json.loads(data.decode("utf-8"))
        except ValueError:
            pv = None
        if not isinstance(pv, dict):
            raise Refused(f"{where}: '{src}' is not a JSON object; a card file holds one {{...}} object.")
        return {"type": "doc", **pv}
    raise Refused(f"{where}: show an image, a page (.html), a text file (.md, .txt) or a card (.json).")


# one line that ends in a file type a card shows; a name may hold spaces ("Offer Q4.md", ORCH-5511), and it
# only counts when that file is there (path_title_preview)
_PATH_TITLE = re.compile(r"[^\r\n]+\.(?:png|jpe?g|webp|gif|svg|html?|md|txt|json)", re.I)


def path_title_preview(root: Path, tid: str | None, title, text_only: bool = False) -> dict | None:
    """ORCH-3545: a helper that gave a file's path as the card's name (`--draft <path>` without --file) left
    the person a card with only a path on it and nothing to open. When the name is one path of a file a card
    shows and that file is there, this is its preview (as --file would give); else None. `text_only`: only a
    plain text file (.md, .txt), whose words go into the card as paragraphs: no copy of the file is needed
    to show it, and a .json card file is left out, as it could name its own preview type and file, which only
    `orch ask` checks (review.prepare_card)."""
    if not isinstance(title, str) or not _PATH_TITLE.fullmatch(title.strip()):
        return None
    if text_only and Path(title.strip()).suffix.lower() not in (".md", ".txt"):
        return None
    try:
        pv = _file_preview(root, title.strip(), "file", tid)
    except Refused:
        return None
    if text_only and (pv.get("type") != "doc" or set(pv) - {"type", "heading", "paras"}):
        return None
    if pv.get("type") in ("img", "page"):
        path = pv["src"]
        if path.startswith("artifacts/"):
            found = tid is not None and (tickets.artifacts_path(root, tid) / path[10:]).is_file()
        else:
            found = (Path(root) / path).is_file()
        if not found:
            return None
    return pv


def plain_title(text, title: str) -> str:
    """The card's name in place of a file path: the question's first line, else the file's own name."""
    first = str(text or "").strip().splitlines()[0].strip() if str(text or "").strip() else ""
    return first[:200] or re.split(r"[\\/]", title.strip())[-1][:200]


def _spaced_path(root: Path, tail: str, tid: str | None) -> bool:
    """Is this text with a space in it a file's path, not words of a title that end in a file name? Yes for a
    full path (a workspace in "OneDrive - Firma" has a space in every one) and for a file that is there."""
    if os.path.isabs(tail) or re.match(r"[A-Za-z]:[\\/]", tail):
        return True
    if tid and tail.startswith("artifacts/") and (tickets.artifacts_path(root, tid) / tail[10:]).is_file():
        return True
    return (Path(root) / tail).is_file()


def _option(root: Path, spec: str, tid: str | None = None) -> dict:
    ident, eq, rest = spec.partition("=")
    if not eq or not ident.strip() or not rest.strip():
        raise Refused(f'An option is "ID=Title" or "ID=Title:file", got "{spec[:40]}".')
    title, _, tail = rest.rpartition(":")
    drive = re.fullmatch(r"(.*):([A-Za-z])", title)
    if drive and tail[:1] in ("\\", "/"):  # a Windows full path, C:\x\a.png: the colon after C is the path's
        title, tail = drive.group(1), f"{drive.group(2)}:{tail}"
    # a web address in the title, no file: "Link https://example.com/a.md", also with a port (:8080/a.md)
    link = tail.startswith("//") or ("://" in title and re.match(r"\d+/", tail) is not None)
    is_file = Path(tail).suffix.lower() in review.FILE_TYPES
    if title and not link and is_file and (" " not in tail.strip() or _spaced_path(root, tail.strip(), tid)):
        out = {
            "id": ident.strip(),
            "title": title.strip(),
            "preview": _file_preview(root, tail.strip(), "option", tid),
        }
    else:
        out = {"id": ident.strip(), "title": rest.strip()}
    return out


def _describe(specs: list[str], ids: list[str]) -> dict[str, str]:
    """--describe "A=text": a description under one option."""
    out: dict[str, str] = {}
    for spec in specs:
        ident, eq, text = spec.partition("=")
        ident, text = ident.strip(), " ".join(text.split())
        if not eq or ident not in ids or not text:
            raise Refused(f'--describe is "ID=Text" with one of the option ids, got "{spec[:40]}".')
        if len(text) > 500:
            raise Refused("An option description is at most 500 characters.")
        out[ident] = text
    return out


def links_of(specs: list[str]) -> list[dict] | None:
    """--ref "Label=https://...": links shown beside the card (a mockup, a reference). At most 5."""
    if not specs:
        return None
    if len(specs) > LINKS_MAX:
        raise Refused(f"A card takes at most {LINKS_MAX} --ref links.")
    out = []
    for spec in specs:
        label, eq, url = spec.partition("=")
        label, url = " ".join(label.split()), url.strip()
        if not eq or not label or len(label) > 60 or not review.is_plain_url(url):
            raise Refused(f'--ref is "Label=https://address" (label up to 60 characters), got "{spec[:40]}".')
        out.append({"label": label, "url": url})
    return out


def build_run_card(root: Path, args) -> tuple[dict, list[str], str | None, str]:
    """`orch ask TICKET TEXT --run "<command>" [--changes L] [--undo L] [--login] [--option "Leave it off"]`
    (ORCH-848): the person runs the command with one click. The question text is the card's title."""
    from orch import runcard

    for flag in ("after", "file", "before", "open", "ci_shots", "ok"):
        if getattr(args, flag, None):
            raise Refused("A run card shows its command; it takes no files, address or --ok.")
    if getattr(args, "merge", False) or getattr(args, "describe", None):
        raise Refused("A run card takes no --merge or --describe.")
    spec = runcard.parse(root, args.run, getattr(args, "changes", None), getattr(args, "undo", None),
                         login=bool(getattr(args, "login", False)))  # fmt: skip
    if len(args.option) > 1:
        raise Refused('A run card has one other answer besides I ran it: --option "Leave it off for now".')
    given = " ".join((args.option[0] if args.option else "Not now").split()).casefold()
    no_label = next((x for x in runcard.NO_LABELS if x.casefold() == given), None)
    if no_label is None:
        raise Refused("The other answer is one of: " + ", ".join(runcard.NO_LABELS) + ".")
    if args.suggest is not None and args.suggest not in SUGGEST_VERDICTS:
        raise Refused("On this card --suggest is ok (run it) or no (the other answer).")
    title = args.text.strip().splitlines()[0][:200] if args.text.strip() else "Run this command"
    card = {"kind": "run", "title": title, "then": args.then or "The helper goes on once it ran.",
            "ok_label": runcard.OK_LABEL, "no_label": no_label, "run": spec}  # fmt: skip
    if args.why:
        card["why"] = args.why
    return card, [no_label], args.suggest, title


TRY_STEPS_MAX = 6


def build_try_card(args) -> tuple[dict, list[str], str | None, str]:
    """`orch ask TICKET "Please try the card reader once." --try STEP --try STEP` (ORCH-7039): what only a
    person's hands can try, as a short list they tick, answered It works or It does not work (and why)."""
    for flag, v in (("--option", args.option), ("--file", args.file), ("--before", args.before),
                    ("--after", args.after), ("--open", args.open), ("--ok", args.ok),
                    ("--suggest", args.suggest), ("--merge", getattr(args, "merge", False))):  # fmt: skip
        if v:
            raise Refused(
                f"{flag} does not go with --try: its answers are {cardkinds.TRY_OK} and {cardkinds.TRY_NO}."
            )
    steps = [" ".join(s.split()) for s in args.tries]
    if not all(steps) or len(steps) > TRY_STEPS_MAX or any(len(s) > 200 for s in steps):
        raise Refused(f"--try is one short step, at most {TRY_STEPS_MAX} of them (200 characters each).")
    title = " ".join(args.text.split())[:200]
    card = {"kind": "draft", "title": title, "then": args.then or "The helper goes on.",
            "ok_label": cardkinds.TRY_OK, "preview": {"type": "doc", "steps": steps}}  # fmt: skip
    for k, v in (("why", args.why), ("need", args.need)):
        if v:
            card[k] = v
    return card, [], None, title


def build_card(root: Path, args, tid: str | None = None) -> tuple[dict, list[str], str | None, str]:
    if getattr(args, "tries", None) is not None:
        return build_try_card(args)
    if getattr(args, "run", None) is not None:
        return build_run_card(root, args)
    kind, title = next((k, getattr(args, k)) for k in CARD_KINDS if getattr(args, k, None) is not None)
    kind = "choice" if kind == "choose" else kind
    if (
        kind in ("draft", "plan", "link")
        and not (args.file or args.before or args.after or getattr(args, "merge", False))
        and path_title_preview(root, tid, title) is not None
    ):  # ORCH-3545: `--draft <path>`: the file goes on the card, the question becomes its name
        args.file, title = title.strip(), plain_title(getattr(args, "text", ""), title)
    card: dict = {"kind": kind, "title": title, "then": args.then}
    for k, v in (("why", args.why), ("need", args.need), ("ok_label", args.ok), ("open", args.open)):
        if v:
            card[k] = v
    options: list[str] = []
    if kind == "choice":
        opts = [_option(root, o, tid) for o in args.option]
        if len(opts) < 2:
            raise Refused('A choice needs at least two --option "ID=Title[:file]".')
        if args.after:
            raise Refused("A choice shows its options; add how it is today with --before FILE.")
        about = _describe(getattr(args, "describe", None) or [], [o["id"] for o in opts])
        for o in opts:
            if o["id"] in about:
                o["text"] = about[o["id"]]
        card["preview"] = {"type": "options", "options": opts}
        if args.before:  # how it is today, beside the options (the person compares, then picks one)
            card["preview"]["before"] = _file_preview(root, args.before, "before", tid)
        if (
            args.file
        ):  # ORCH-4241: a file about the whole question (a plan): once above the options, never in A
            card["preview"]["file"] = _file_preview(root, args.file, "file", tid)
        options = [o["id"] for o in opts]
    elif args.option:
        raise Refused(
            "A card takes --option only with --choose.",
            hint='orch ask <ticket> "<question>" --choose "<title>" --option "A=<first answer>" '
            '--option "B=<second answer>" --suggest A --then "<what you do after the answer>"',
        )
    elif getattr(args, "describe", None):
        raise Refused("--describe goes with the options of --choose.")
    elif bool(args.before) != bool(args.after):
        raise Refused("--before and --after go together.")
    elif args.before and args.file:
        raise Refused("Use --before/--after or --file, not both.")
    elif args.before:
        card["preview"] = {
            "type": "compare",
            "before": _file_preview(root, args.before, "before", tid),
            "after": _file_preview(root, args.after, "after", tid),
        }
    elif args.file:
        card["preview"] = _file_preview(root, args.file, "file", tid)
    elif kind == "link":
        if not args.open:
            raise Refused("A link card needs --open URL (or --file).")
        card["preview"] = {"type": "doc", "heading": "Link", "paras": [args.open]}
    if getattr(args, "merge", False):
        if kind != "link" or not ghmerge.is_pr_url(args.open):
            raise Refused(
                "--merge goes with --link and --open <GitHub pull request address>, "
                "e.g. --open https://github.com/owner/repo/pull/12."
            )
        head = args.merge_head = ghmerge.head_of(args.open)  # the click merges exactly this commit
        # what the person decides on, read for the pinned commit; never a helper's own file in its place
        wf = args.merge_workflow = ghmerge.workflow_check(args.open, head)  # ORCH-305: CI workflow files
        card["preview"] = merge_preview(root, args.open, head, ghmerge.summary(args.open, head), wf)
        card["ok_label"] = "Merge"  # the button says what the click does (review.merge_url checks it)
        card.setdefault(
            "why",
            MERGE_WHY[bool(wf)] + (ghmerge.RELEASE_WHY if getattr(args, "release", False) else ""),
        )
        say_review(card, args.open, head, wf)
    if args.suggest is not None and kind == "choice" and args.suggest not in options:
        raise Refused("--suggest must be one of the --option ids.")
    if args.suggest is not None and kind != "choice" and args.suggest not in SUGGEST_VERDICTS:
        raise Refused("On this card --suggest is ok (approve) or no (don't do).")
    return card, options, args.suggest, title


def _pr_tickets(root: Path, repo_url: str) -> dict[int, list[str]]:
    """{pull request number: [ticket keys]} for this repository's pull requests the tickets link (shown after
    GitHub's own title, never in its place)."""
    out: dict[int, list[str]] = {}
    for t in tickets.list_all(root):
        name = t.get("key") if isinstance(t.get("key"), str) else ""
        for r in t.get("refs") or []:
            url = r.get("url") if isinstance(r, dict) else None
            if isinstance(url, str) and url.startswith(repo_url + "/pull/") and name:
                tail = url[len(repo_url) + 6 :]
                if tail.isdigit():
                    keys = out.setdefault(int(tail), [])
                    if name not in keys:
                        keys.append(name)
    return out


def _with_workflow(pv: dict, wf: dict | None) -> dict:
    """ORCH-305: a pull request that changes a CI workflow says the check of those lines first (the reason
    the owner is asked) and lists the workflow files before any other row."""
    if not wf:
        return pv
    pv["paras"] = [ghmerge.workflow_words(wf), *(pv.get("paras") or [])]
    # ORCH-429: the label a script check gives, and the changed lines themselves with the risky ones marked
    if wf.get("safe"):
        pv["chips"] = [{"text": "Safe to merge", "tone": "ok"}]
    elif any(x.get("risk") for x in wf.get("lines") or []):
        pv["chips"] = [{"text": "Look at the red lines", "tone": "bad"}]
    if wf.get("lines"):
        pv["diff"] = wf["lines"]
        if wf.get("lines_more"):
            n = wf["lines_more"]
            pv["paras"].append(
                f"And {n} more changed line{'' if n == 1 else 's'}: Workflow changes shows all."
            )
    rows = [{"title": f"{f['name']} (+{f['add']} −{f['del']})"[:200]} for f in wf["files"][:5]]
    if len(wf["files"]) > 5:
        rows.append({"title": f"and {len(wf['files']) - 5} more workflow files"})
    pv["rows"] = rows + (pv.get("rows") or [])
    return pv


# why a Merge card is asked, by "it changes a CI workflow" (ORCH-305)
MERGE_WHY = {
    False: "Your click merges it on GitHub with your own GitHub login.",
    True: ghmerge.CI_WHY,
}
WORKFLOW_LINK = "Workflow changes"


def say_review(card: dict, url: str, head: str, wf: dict | None) -> None:
    """ORCH-6405: where GitHub may want the person's review, the card's box says first that the click gives
    it (the box, never `why`, which a helper may write itself). Without the words no review is added."""
    if ghmerge.card_says_review(card):
        return  # the CI workflow reason says it already
    if wf is not None or ghmerge.review_wanted(url, head):
        pv = card["preview"]
        pv["paras"] = [ghmerge.APPROVE_WORDS, *(pv.get("paras") or [])]


def merge_links(links: list[dict] | None, url: str, wf: dict | None) -> list[dict] | None:
    """The card's links, with the diff itself when the pull request changes a CI workflow (ORCH-305)."""
    if not wf or len(links or []) >= LINKS_MAX:
        return links
    return [*(links or []), {"label": WORKFLOW_LINK, "url": url + "/files"}]


def merge_preview(root: Path, url: str, head: str, info: dict | None, wf: dict | None = None) -> dict:
    """A merge card's box (ORCH-183, owner 17 Nov, after a design challenge): the checks as a status line,
    "What goes out · N changes" with one row per pull request (GitHub's title first, its ticket key and
    number beside it), the commits that are no pull request merge, and the exact version as a small footer.
    The address itself is the card's Open link, not its content. Without GitHub's answer only the version.
    `wf` (ghmerge.workflow_check): the CI workflow check goes first (_with_workflow)."""
    foot = f"Exact version: {head[:7]}"
    if not info:
        return _with_workflow({"type": "doc", "heading": "Pull request", "foot": foot}, wf)
    when = datetime.now().strftime("%H:%M")
    tone, words = info["checks"]
    names = _pr_tickets(root, url.rsplit("/pull/", 1)[0])
    rows = []
    for i in info["items"]:
        row = {"title": i["title"] or "Pull request", "n": i["pr"]}
        keys = names.get(i["pr"], [])
        if keys:
            row["key"] = " ".join(keys[:2])[:20]
        rows.append(row)
    if info.get("more"):
        rows.append({"title": f"and {info['more']} more"})
    if rows and info.get("other"):
        n = info["other"]
        rows.append({"title": f"and {n} other commit{'' if n == 1 else 's'}"})
    paras = []
    if tone == "working":
        paras.append("Safer to wait: choose Later and this card stays.")
    elif tone == "failed":
        paras.append("Merging now would put work live that failed a check.")
    if tone != "done":
        paras.append(f"Checked at {when}; it may have changed. Open shows the latest.")
    n = len(info["items"]) + info.get("more", 0)
    pv: dict = {
        "type": "doc",
        "heading": (
            f"What goes out · {n} change{'' if n == 1 else 's'}" if n else info.get("title") or "Pull request"
        )[:200],
        "status": {"tone": tone, "text": f"{words} · checked {when}"},
        "foot": foot,
    }
    if paras:
        pv["paras"] = paras
    if rows:
        pv["rows"] = rows
    return _with_workflow(pv, wf)


def has_card_flags(args) -> bool:
    return any(getattr(args, k, None) is not None for k in CARD_KINDS)


def ask_card(args, root: Path, tid: str, by: str, *, from_ticket: str | None = None) -> tuple[dict, dict]:
    """`orch ask TICKET TEXT --draft|--link|--plan|--choose TITLE ...`: the question with a card on it.
    from_ticket (ORCH-2509, ORCH-5659): the ticket of the helper run that asks, as for a plain question."""
    if not args.then and getattr(args, "run", None) is None and getattr(args, "tries", None) is None:
        raise Refused(
            "A card needs --then: what happens after the answer.",
            hint=refusals.again(add=("--then", "<what you do after the answer>")),
        )
    if getattr(args, "ci_shots", None):  # ORCH-312: the pictures CI took, never the helper's own
        if args.file or args.before or args.after or getattr(args, "choose", None) is not None:
            raise Refused(
                "--ci-shots shows the pictures by itself: leave out --file, --before, --after and --choose."
            )
        if getattr(args, "merge", False):
            raise Refused("--ci-shots goes on its own card, not on a Merge card.")
        args.file = _guard(dashshots.card_file, root, tid, args.ci_shots)
        if not args.open:
            args.open = args.ci_shots
    card, options, suggest, _title = _guard(build_card, root, args, tid)
    links = _guard(links_of, getattr(args, "ref", None) or [])
    links = merge_links(links, args.open, getattr(args, "merge_workflow", None))
    card, shown = _guard(review.prepare_card, root, tid, card)
    action = None
    if getattr(args, "merge", False):
        act = {"merge": args.open, "head": args.merge_head}
        if getattr(args, "release", False):
            act["release"] = True  # review.tend_releases may merge it for the owner (workflow.release_merge)
        action = json.dumps(act)
    return _guard(
        tickets.ask,
        root,
        tid,
        args.text,
        options,
        suggest or args.recommend,
        by,
        action=action,
        check=getattr(args, "check", None),  # ORCH-5881: a card belongs to a step like a plain question
        card=card,
        shown=shown,
        group=getattr(args, "group", None),
        links=links,
        if_wait=getattr(args, "if_wait", None),
        facts=getattr(args, "fact", None),
        due=getattr(args, "due", None),
        said=getattr(args, "said", None),
        from_ticket=from_ticket,
    )


# ------------------------------------------------------------------ list


def _answered_tickets(root: Path, limit: int | None, out: list[dict]):
    """The tickets to look in (as stored; the caller shows them), newest change first. With a limit and the
    ticket index (ORCH-521) the walk
    stops once `limit` answers are found and the next ticket changed before the oldest of them: an answer
    changes its ticket, so no older ticket holds a newer answer (ORCH-522: every ticket was read, 1 s at
    10,000)."""
    rows = None
    if limit is not None:
        try:
            from orch import ticketindex

            rows = ticketindex.rows(root)  # hidden tickets left out, as list_all
        except Exception:  # noqa: BLE001 - no index: every ticket
            rows = None
    if rows is None:
        yield from tickets.list_all(root)
        return
    # an index that counts answers names the tickets that hold one and when the newest was given
    by = "answered_at" if rows and all("answered_at" in r for r in rows) else "updated_at"
    if by == "answered_at":
        rows = [r for r in rows if r.get("answers")]
    for r in sorted(rows, key=lambda r: str(r.get(by) or ""), reverse=True):
        if len(out) >= limit:
            oldest = sorted((e["at"] or "" for e in out), reverse=True)[limit - 1]
            if str(r.get(by) or "") < oldest:
                return
        try:
            t = tickets.load(root, r["id"])
        except Exception:  # noqa: BLE001 - a ticket that cannot be read is left out (as list_all skips it)
            continue
        yield t


def _answered(root: Path, limit: int | None = None, only: str | None = None) -> list[dict]:
    """Every answered card question, newest first; with `limit` only the newest `limit`, with `only` those of
    that ticket."""
    from orch import runcard

    out: list[dict] = []
    for stored in _answered_tickets(root, limit, out) if only is None else [tickets.load(root, only)]:
        t = history.shown_json(root, stored)
        if t.get("general") is True or not isinstance(t.get("id"), str):
            continue
        for q in t.get("questions") or []:
            if q.get("answer") is None or not isinstance(q.get("decision"), dict):
                continue
            out.append(
                {
                    "id": f"core:q:{t['id']}:{q['id']}",
                    "ticket": t["id"],
                    "ticket_key": t.get("key"),
                    "ticket_title": t.get("title") or "",
                    "text": q.get("text") or "",
                    "key": q["id"],
                    "by": q.get("answered_by"),
                    "via": q.get("via"),
                    **({"device": q["device"]} if q.get("device") else {}),
                    "at": q.get("at"),
                    "card": q.get("card") or {},
                    "shown": q.get("shown"),
                    "decision": q["decision"],
                    # ORCH-7038: what the chat needs to open an answered question again (Change): the card as
                    # it was asked and its digest; only when review.change would take a new answer
                    **({"change": True} if review.can_change(root, q) else {}),
                    **({"undo": words} if (words := runcard.undo_words(root, q)) else {}),
                    **{k: q[k] for k in ("options", "recommended", "idea_words") if q.get(k)},
                    "digest": tickets.question_digest(q),
                    "card_kind": cardkinds.look(
                        review._card_of(q),
                        question_kind=q.get("kind") if isinstance(q.get("kind"), str) else None,
                        merge=isinstance(q.get("action"), dict) and "merge" in q["action"],
                        ideas=isinstance(q.get("ideas"), list),
                    ),
                    **({"ideas": q["ideas"]} if isinstance(q.get("ideas"), list) else {}),
                }
            )
    out.sort(key=lambda e: (e["at"] or "", e["id"]), reverse=True)
    return out if limit is None else out[:limit]


def _week(args, root: Path) -> None:
    w = attention.week(root)
    _out(
        args,
        w,
        f"Last 7 days: {w['undos']} taken back, {w['sent_back_later']} sent back after an accept, "
        f"{w['missed_deadlines']} missed deadline{'' if w['missed_deadlines'] == 1 else 's'}.\n"
        "Next: if these grow, answer Quick look cards one at a time: orch review list --group quick",
    )


def _set_name(card: dict) -> str:
    return " ".join(str(card.get("group") or "").split())


def _list(args, root: Path) -> None:
    if getattr(args, "week", False):
        return _week(args, root)
    if args.answered:
        rows = _answered(root)
        lines = [
            f"  {e['ticket_key'] or e['ticket']}  {e['key']}  {e['decision'].get('summary', '')}"
            f"  ({re.sub(r'^(human|agent):', '', e['by'] or 'someone')}, {e['via']}, {_when(e['at'])})"
            for e in rows
        ]
        _out(args, rows, "\n".join(["Answered (newest first)", *lines]) if rows else "Nothing answered yet.")
        return
    cards = review.stack(root)
    group = getattr(args, "group", None)
    if group:  # ORCH-2184: the same groups the Review page's tiles show
        cards = [c for c in cards if (c.get("attention") or {}).get("group") == group]
    # ORCH-4412: a Space's questions wait in that Space's Review; the plain list is the main Review
    want = getattr(args, "space", None)
    in_spaces: dict[str, int] = {}
    needs_you = None if group or args.json else _needs_you(root)  # counted once for both parts below
    if want and want != "all":
        sid = spaces.resolve(root, want)["id"]
        cards = [c for c in cards if c.get("space") == sid]
    elif not want and not args.json:  # --json stays every card (the dashboard sorts them by their space)
        cards = [c for c in cards if not c.get("space")]
        if not group:  # each Space's number as its Review tab says it, what has no card too
            in_spaces = dict(needs_you.get("spaces") or {})
    n = len(cards)
    # ORCH-5058: the set a helper named (orch ask --group), said beside its cards when two or more of it wait
    sets = Counter(_set_name(c).lower() for c in cards)
    lines, lane = [], None
    for c in cards:  # grouped as on the Review page (ORCH-5059): Work waits, Look at the result, Can wait
        ck, waits = c.get("card_kind") or {}, c.get("waits") or {}
        if waits.get("group") != lane:
            lane = waits.get("group")
            lines.append(waits.get("name") or cardkinds.LANES.get(ck.get("lane"), ""))
        name = ck.get("name") or c["kind"]
        of = _set_name(c)
        holds = f"  ({waits['holds']})" if waits.get("holds") else ""
        same = (
            sum((x.get("joint") or {}).get("key") == c["joint"]["key"] for x in cards) if "joint" in c else 0
        )
        joint = f"  (1 of {same} with the same words)" if same > 1 else ""  # ORCH-5197: one card on the page
        lines.append(
            f"  {c['ticket_key'] or c['ticket']}  {c['key']}  [{name}]  {c['card'].get('title', '')}"
            + (f"  (set: {of})" if of and sets[of.lower()] > 1 else "")
            + (f"  ({arrived.SHORT})" if c.get("arrived") else "")
            + f"{holds}{joint}"
        )
    where = f" in {attention.GROUPS[group]}" if group else ""
    # ORCH-3569: the Review page lists everything the one needs-you number counts; what has no card (a
    # helper that could not start, work that stopped) is its "Also waiting for you" part, so the list says
    # it too. Text only: --json stays the dashboard's read of the cards (reads.review_cards, no count
    # pass); `orch counts --json` has the number's items
    also = [] if group or args.json else _also_waiting(root, cards, needs_you.get("items") or [], want)
    n += len(also)
    if also:
        lines.append("Also waiting for you")
        lines += [f"  {a['ticket_key'] or a['ticket']}  {a['text']}  {a['ticket_title']}" for a in also]
    text = (
        "\n".join([f"{n} thing{'' if n == 1 else 's'} wait{'s' if n == 1 else ''} on you{where}.", *lines])
        if n
        else f"Nothing waits for you{where}."
    )
    if in_spaces:
        text += "\nIn Spaces\n" + "\n".join(_space_lines(root, in_spaces))
    _out(args, {"workspace": root.name, "cards": cards}, text)


ALSO_WORDS = {
    "start": "Helper could not start.",
    "stopped": "Work stopped.",
    "result": "A result to review.",
    "question": "Waits for your answer.",
}


def _needs_you(root: Path) -> dict:
    """The needs-you number with its items and what waits in each Space's own Review (counts.now: the same
    count as the Review badge); {} unreadable: the cards alone, never a failed list."""
    from orch import counts

    try:
        return counts.now(root)["needs_you"]
    except Exception:  # noqa: BLE001 - as above
        return {}


def _space_lines(root: Path, per: dict[str, int]) -> list[str]:
    """One line per Space that waits: "  World Trip 2027 · 3 waiting (orch review list --space <id>)"."""
    out = []
    for sid, k in per.items():
        try:
            name = spaces.load(root, sid).get("name") or sid
        except Exception:  # noqa: BLE001 - a damaged space file: its id
            name = sid
        out.append(f"  {name} · {k} waiting (orch review list --space {sid})")
    return out


def _also_waiting(root: Path, cards: list[dict], items: list[dict], space: str | None = None) -> list[dict]:
    """The items of the needs-you number (_needs_you) whose ticket has no card:
    [{ticket, ticket_key, ticket_title, what, text}], what = start, stopped, result or question.
    space (ORCH-4412): None = the items outside Spaces, 'all' = every item, else only that Space's."""
    from orch import counts

    if space != "all":
        sid = spaces.resolve(root, space)["id"] if space else None
        items = [i for i in items if i.get("space") == sid]
    carded = {c.get("ticket") for c in cards}
    out, seen = [], set()
    for i in items:
        tid = i.get("ticket")
        if not isinstance(tid, str) or tid in carded or tid in seen:
            continue
        what = (
            "start"
            if i.get("start")
            else "stopped"
            if counts.work_stopped(i)
            else "question"
            if i.get("question")
            else "result"
        )
        seen.add(tid)
        try:
            t = tickets.load(root, tid)
        except Exception:  # noqa: BLE001 - gone meanwhile
            continue
        out.append(
            {
                "ticket": tid,
                "ticket_key": t.get("key"),
                "ticket_title": t.get("title", tid),
                "what": what,
                "text": ALSO_WORDS[what],
            }
        )
    return out


# ------------------------------------------------------------------ answer


def _answer(args, root: Path) -> None:
    t = _ticket(root, args)
    tid, key = t["id"], args.key
    if not KEY_RE.fullmatch(key):
        raise ReviewError(
            "not_found", f"'{key[:20]}' is not a question of {tickets.called(t)}. Use q3 or review."
        )
    if args.note is not None and len(args.note.encode("utf-8")) > review.MAX_NOTE_BYTES:
        raise ReviewError("too_large", "A note is at most 8 KB.")
    if key == "review":
        q = None
        if (
            t.get("status") != "review"
        ):  # decided elsewhere (the Reviewer, the phone, another tab): say who and when
            raise ReviewError("decided", review.not_in_review(root, t))
        current = review.check_digest(t, root)
    else:
        q = next((x for x in t.get("questions") or [] if x.get("id") == key), None)
        if q is None:
            raise ReviewError("not_found", f"{tickets.called(t)} has no question {key}.")
        _guard(tickets.refuse_if_taken_back, q)  # said first, before anything is asked of the person
        current = tickets.question_digest(q)
    given = args.digest
    if given is not None and not re.fullmatch(r"[0-9a-f]{64}", given):
        raise ReviewError("changed", "This card changed or can't be checked. Look at it again.")
    if given is not None and given != current:
        raise ReviewError("changed", f"{key} changed after it was shown. Look at it again, then answer.")
    who = tickets.acting_by(args)
    if not who.startswith("human:"):
        raise ReviewError("needs_person", review_server.AGENT_REFUSED)
    if args.change and (q is None or q.get("answer") is None):
        raise ReviewError("changed", f"{key} has no answer to change. Look at it again, then answer.")
    replaced = ((q or {}).get("decision") or {}).get("replaced_by")  # review.change refuses that
    if args.change and not replaced and not review.can_change(root, q):  # the page's rule, kept here too
        by_program = review.program_asked(root, q.get("asked_by"))
        raise ReviewError("decided", review.PROGRAM_ASKED if by_program else review.NOT_CHANGEABLE)
    if q is not None and q.get("answer") is not None and given is not None and not args.change:
        # ORCH-921: a card the page showed open, answered meanwhile in the terminal, on the phone or in
        # another tab. Its digest still matches (it is what was shown, not whether it was answered): say
        # who answered and when, and change nothing. Changing an answer on purpose works without --digest, or
        # with --change (ORCH-7038: Change on the answered line in the chat).
        raise ReviewError("decided", review.answered_elsewhere(root, t, q, who))
    digest = given or current
    # ORCH-582: a draft, or the Check of a ticket that carries one, needs the signed-in dashboard's one-time
    # person grant (a paired phone answers through the relay); never a script or a helper's shell
    granted = ownerpick.person_granted(root, who)  # always used up, so no child inherits it
    needs = ownerpick.is_draft_card(q) if q is not None else ownerpick.carries_draft(t)
    person = needs and granted
    if (q or {}).get("kind") == "sandbox:allow":  # ORCH-4383: a name in --by or --via is no proof
        person = granted or ownerpick.person_here(root, who, take=False)
    fn = review.change if q is not None and q.get("answer") is not None else review.decide
    entry = _guard(
        fn,
        root,
        tid,
        key,
        args.verdict,
        args.picked,
        args.note,
        by=who,
        via=args.via,
        digest=digest,
        person=person,
    )
    import contextlib

    with contextlib.suppress(Refused):  # saved; a busy run only delays it reaching the agent
        runs_live.pass_answer(root, tid, entry, who, wait=False)
    after = (entry.get("decision") or {}).get("next")  # a Merge the merge queue carries out (ORCH-6770)
    _out(args, entry, f"Answered {entry['id']}: {entry.get('answer')}" + (f"\n{after}" if after else ""))


def _run(args, root: Path) -> None:
    """`orch review run TICKET q3 --digest D [--confirmed] [--via WORD]` (ORCH-848): runs the card's
    command for the signed-in person (the page's one-time grant) and answers it on success."""
    from orch import runcard

    t = _ticket(root, args)
    if not KEY_RE.fullmatch(args.key) or args.key == "review":
        raise ReviewError("not_found", f"'{args.key[:20]}' is not a question of {t['id']}.")
    if not re.fullmatch(r"[0-9a-f]{64}", args.digest or ""):
        raise ReviewError("changed", runcard.CHANGED)
    who = tickets.current_actor(args.by)
    granted = ownerpick.person_granted(root, who)  # always used up, so no child inherits it
    via = args.via if re.fullmatch(r"[a-z][a-z0-9-]{0,19}", args.via or "") else "cli"
    if via == "phone":  # a phone runs it through the relay (relay._apply_run), never this command
        raise ReviewError("needs_person", runcard.PERSON_REFUSAL)
    if args.undo:
        res = _guard(runcard.undo_run, root, t["id"], args.key, args.digest, by=who, person=granted, via=via)
        if res["ok"]:
            with contextlib.suppress(Refused, OSError, StopIteration):  # the helper hears it is taken back
                q = next(x for x in tickets.load(root, t["id"])["questions"] if x["id"] == args.key)
                runs_live.pass_answer(root, t["id"], q, who, wait=False)
        _out(args, res, res["said"] if res["ok"] else res["error"])
        if not res["ok"]:
            args._exit = 1
        return
    res = _guard(runcard.run, root, t["id"], args.key, args.digest, by=who, person=granted, via=via,
                 confirmed=args.confirmed, terminal=args.terminal)  # fmt: skip
    if res["answered"]:
        with contextlib.suppress(Refused, KeyError):
            q = next(x for x in tickets.load(root, t["id"])["questions"] if x["id"] == args.key)
            # ORCH-5659: the stored question itself; it names the ticket whose helper asked (from_ticket)
            runs_live.pass_answer(root, t["id"], q, who, wait=False)
    words = res.get("error") or res["output"][-300:]
    _out(args, res, ("Ran it: " if res["ok"] else "It did not work: ") + words)
    if not res["ok"]:
        args._exit = 1  # it ran and failed: the card stays open (2 = refused, nothing ran)


def _signin(args, root: Path) -> None:
    """`orch review signin TICKET q3` (ORCH-865), only in the terminal window a sign-in card's Run it now
    opened: starts the sign-in program on this terminal and answers the card once it worked."""
    from orch import runcard

    t = _ticket(root, args)
    if not KEY_RE.fullmatch(args.key) or args.key == "review":
        raise ReviewError("not_found", f"'{args.key[:20]}' is not a question of {t['id']}.")
    nonce = os.environ.pop("ORCH_SIGNIN", None)  # the program it starts never sees it

    rc = runcard.signin(root, t["id"], args.key, nonce, say=lambda s: print(s, flush=True))
    args._exit = rc


def _termrun(args, root: Path) -> None:
    """`orch review termrun TICKET q3` (ORCH-3600), only in the terminal window a card's Run in terminal
    opened: shows the command, waits for Enter, runs it here and answers the card when it ends with exit
    0."""
    from orch import runcard

    t = _ticket(root, args)
    if not KEY_RE.fullmatch(args.key) or args.key == "review":
        raise ReviewError("not_found", f"'{args.key[:20]}' is not a question of {t['id']}.")
    nonce = os.environ.pop(runcard.CARDRUN_ENV, None)  # the command it runs never sees it

    args._exit = runcard.termrun(root, t["id"], args.key, nonce, say=lambda s: print(s, flush=True))


def _ran(args, root: Path) -> None:
    """`orch review ran TICKET q3 --digest D --worked|--failed|--stop` (ORCH-7015): the signed-in person says
    how a run card's command went, or stops it (Cancel before Enter). The page's one-time grant, as `run`."""
    from orch import runcard

    t = _ticket(root, args)
    if not KEY_RE.fullmatch(args.key) or args.key == "review":
        raise ReviewError("not_found", f"'{args.key[:20]}' is not a question of {t['id']}.")
    who = tickets.current_actor(args.by)
    granted = ownerpick.person_granted(root, who)
    if args.stop:
        res = _guard(runcard.stop_run, root, t["id"], args.key, by=who, person=granted)
        return _out(args, res, "Stopped." if res["stopped"] else "Nothing was running.")
    if not re.fullmatch(r"[0-9a-f]{64}", args.digest or ""):
        raise ReviewError("changed", runcard.CHANGED)
    via = args.via if re.fullmatch(r"[a-z][a-z0-9-]{0,19}", args.via or "") else "cli"
    res = _guard(runcard.said, root, t["id"], args.key, args.digest, by=who, person=granted,
                 worked=args.worked, via=via)  # fmt: skip
    if res["answered"]:
        with contextlib.suppress(Refused, KeyError, StopIteration):
            q = next(x for x in tickets.load(root, t["id"])["questions"] if x["id"] == args.key)
            runs_live.pass_answer(root, t["id"], q, who, wait=False)
    _out(args, res, "Saved: it worked." if args.worked else "Saved: it did not work. The card stays open.")


# ------------------------------------------------------------------ show, wait, link


def _wait(args, root: Path) -> None:
    t = _ticket(root, args)
    tid = t["id"]
    qs = t.get("questions") or []
    if args.question:
        q0 = next((x for x in qs if x.get("id") == args.question), None)
    else:
        q0 = next((x for x in reversed(qs) if isinstance(x.get("card"), dict)), None)
    if q0 is None:
        raise ReviewError("not_found", f"{t.get('key') or tid} has no such card to wait for.")
    end = time.monotonic() + max(args.timeout, 0)
    while True:
        shown = history.shown_ticket(root, tickets.load(root, tid))
        q = next(x for x in shown["questions"] if x["id"] == q0["id"])
        if q.get("answer") is not None:
            q = review.applies_now(shown, q)  # the person changed it since: the answer that counts now
            break
        if time.monotonic() >= end:
            raise ReviewError("busy", f"No answer yet on {q0['id']}. Try again later.")
        time.sleep(1)
    who = re.sub(r"^human:", "", q.get("answered_by") or "someone")
    _out(args, q, f"{tickets.answer_words(q)} ({who}, {q.get('via')}, {_when(q.get('at'))})")


def _link(args, root: Path) -> None:
    now = review_server.running(root)
    if now:
        data = {"running": True, "url": now["url"], "until": now["until"], "tunnel": now["tunnel"]}
        text = (
            f"The review page runs: {now['url']}   until {now['until']}\n"
            f"On a server? From your laptop: {now['tunnel']}"
        )
        _out(args, data, text)
        return
    data = {"running": False, "url": None, "until": None, "tunnel": None}
    _out(args, data, "No review page runs. Start it in your terminal: orch review")


def _tend(args, root: Path) -> None:
    from orch import ownpasses, reviewer

    with ownpasses.one(root, "reviewer", 30.0):  # orch's own pass waits its turn (ORCH-5761)
        res = reviewer.run(root, dry_run=args.dry_run)
    _out(args, res, reviewer.text(res, args.dry_run))


def _tend_releases(args, root: Path) -> None:
    res = review.tend_releases(root, dry_run=args.dry_run)
    _out(args, res, review.tend_releases_text(res, args.dry_run))


def _accepted(args, root: Path) -> None:
    from orch import chat, relay, reviewer

    rows = reviewer.accepted(root, reviewer.since_time(args.since))
    picks = ownerpick.waiting_rows(root)  # ORCH-582: drafts waiting for the owner, shown on their own
    word = "today" if args.since == "today" else "since " + args.since  # issue 1920: yesterday AND today
    text = reviewer.accepted_text(rows, word, picks)
    data: dict = {"since": args.since, "accepted": rows, "waiting_pick": picks}
    if args.phone:
        # ORCH-2539: the phones get orch's own digest: the count that needs the person first, the rest grouped
        waiting = reviewer.waiting_questions(root)
        summary, details = reviewer.digest(rows, word, picks, waiting)
        data.update(sent=False, summary=summary, details=details, waiting_questions=waiting)
        text = summary + ("\n\nDetails\n" + details if details else "")
        if rows or picks or waiting:  # nothing accepted and nothing waiting for the person: no message
            try:
                m = relay.send_text(root, "phones", f"{summary}\n\n{details}".strip(), general=True)
                data["sent"] = True
                with contextlib.suppress(Exception):  # the dashboard Chat shows the summary first
                    chat._set_summary(root, m["id"], summary)
            except Refused as e:
                data["not_sent"] = str(e)
        text += "\n" + (
            "Sent to your phones."
            if data["sent"]
            else "Not sent to your phones"
            + (f": {data['not_sent']}" if "not_sent" in data else " (nothing to send).")
        )
    _out(args, data, text)


def _undo(args, root: Path) -> None:
    from orch import autoreview

    who = tickets.acting_by(args)
    if not who.startswith("human:"):
        raise Refused("Only a person can undo what the Reviewer did.")
    tid = _ticket(root, args)["id"]
    q = args.question
    if q is not None and not re.fullmatch(r"q[0-9]{1,4}", q):
        raise Refused("Give the question like q3.")
    res = autoreview.undo(root, tid, who, q)
    if res["undone"] == "itself":  # ORCH-4904: the part of orch that did it acts at its next look
        return _out(args, res, f"{res['key']}: {res['question']} is now: {res['answer']}.")
    said = {
        "accept": "back in Review for you, with “I review the result” on",
        "back": "back in Review for you, with “I review the result” on; the helper's new task is gone",
        "answer": f"{q} waits for your answer again; the helper was told",
    }[res["undone"]]
    _out(args, res, f"{res['key']}: undone: {said}.")


def _verdict(args, root: Path) -> None:
    from orch import lookreview

    tid = _ticket(root, args)["id"]
    res = _guard(lookreview.verdict, root, tid, args.word, args.why, args.point)
    _out(args, res, f"{res['key']}: {lookreview.VERDICT_TEXT[res['verdict']]}: {res['why']}")


def _security(args, root: Path) -> None:
    from orch import secreview

    by = tickets.current_actor(args.by)
    if args.word == "fixed-by":
        fix = str(args.why or "").strip().lstrip("#")
        if not fix.isdigit():
            raise ReviewError(
                "refused", "Give the number of the pull request that fixes it, e.g. fixed-by 1566."
            )
        res = _guard(secreview.link_fix, root, args.pr, int(fix), by)
        _out(
            args,
            res,
            f"Pull request #{res['pr']}: its finding is fixed by #{res['fixed_by']}. The release waits until "
            f"#{res['fixed_by']} is merged with a security OK.",
        )
        return
    res = _guard(secreview.verdict, root, args.pr, args.word, args.why, by, args.sha or "")
    words = "OK: the release may include it" if res["verdict"] == "ok" else "problems: releases wait"
    _out(args, res, f"Pull request #{res['pr']}: security review {words}. {res['line']}")


def _challenge(args, root: Path) -> None:
    """A person's replay: it spends the person's credit (helpers are refused, like the call setting)."""
    from orch import challenger, worktrees

    if tickets.agent_tool() or worktrees._agent_ticket(root) is not None:
        raise ReviewError(
            "refused", "Only a person runs the evidence challenger by hand: it spends their credit."
        )
    t = _ticket(root, args)
    if args.show_prompt:
        b = challenger.bundle(root, t)
        shown = {k: b[k] for k in ("model", "parts", "cut", "pictures", "prs", "missing")}
        note = f"\n(model {b['model']}, {len(b['pictures'])} pictures; nothing was sent)"
        _out(args, shown | {"prompt": b["text"]}, b["text"] + note)
        return
    if not args.dry_run and t.get("status") != "review":  # before the call: it costs money
        raise ReviewError(
            "refused",
            f"{t.get('key') or t['id']} is not in Review, so its points could not be written on it. Nothing "
            "was sent or paid. To only see the points, run it with --dry-run (that call is paid too).",
        )
    res = challenger.challenge(root, t)
    note = ""
    if not args.dry_run:
        try:
            challenger.record(root, t["id"], res)
            note = " (written on the ticket)"
        except Refused as ex:  # paid already: the person still sees the points
            note = f" (not written on the ticket: {ex})"
    _out(args, res, res["line"] + note)


def dispatch(args, root: Path) -> bool:
    if args.cmd != "review":
        return False
    if args.sub is None:
        rc = review_server.serve(args)
        if rc:
            raise SystemExit(rc)
        return True
    {
        "list": _list,
        "answer": _answer,
        "run": _run,
        "signin": _signin,
        "termrun": _termrun,
        "ran": _ran,
        "wait": _wait,
        "link": _link,
        "tend": _tend,
        "tend-releases": _tend_releases,
        "accepted": _accepted,
        "verdict": _verdict,
        "undo": _undo,
        "security": _security,
        "challenge": _challenge,
    }[args.sub](args, root)
    return True
