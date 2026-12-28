"""A ticket's files: proof files, the artifacts folder and what a person or a helper attaches (ORCH-4927,
moved out of tickets.py).

Callers keep saying tickets.<name>: tickets.py imports every name of this module. What another file of the
tickets owns, and what tests replace on tickets, is asked here as `tickets.<name>`. `tickets` is imported at
the bottom: tickets.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shlex
import stat
import time
import unicodedata
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path

from orch.errors import Refused
from orch.text import clean_untrusted

# ---------------------------------------------------------------- proof files


def _name_chars(name: str) -> str:
    """R1.6 (ORCH-2455): letters and digits of any script stay (Frühling, Crème, 東京; NFC, so a decomposed
    macOS name keeps one ü), with combining marks for scripts that need them; `.`, `_`, ` ` and `-` stay;
    every other character (path and shell characters, look-alike slashes, symbols) becomes `_`."""
    return "".join(
        ch
        if ch in "._ -" or unicodedata.category(ch)[0] in "LN" or unicodedata.category(ch) in ("Mn", "Mc")
        else "_"
        for ch in unicodedata.normalize("NFC", name)
    )


def _proof_name(name: str) -> str:
    n = _name_chars(name).strip(" .") or "file"
    if n.split(".")[0].lower() in tickets._WIN_RESERVED:
        n = "_" + n
    return n[:120]


def size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    if n >= 1024:
        return f"{round(n / 1024)} KB"
    return f"{n} B"


def _too_big(name: str) -> str:
    return f"{name} is too big. An evidence file can be at most 25 MB. Use --url or --note."


def attach_file(
    root: Path,
    tid: str,
    path: str,
    title: str | None,
    role: str | None,
    summary: str | None = None,
    *,
    by: str,
) -> dict:
    """Copy a workspace file into the ticket's evidence/ folder (syncgate -> ticket lock held for the copy).
    An agent actor is refused on a closed ticket before anything is written (#542)."""
    tickets.ticket_path(root, tid)
    with tickets.locked(root, tid):
        tickets._refuse_closed_agent(root, tid, by)
        return _attach_file(root, tid, path, title, role, summary)


def _plain_place(p: Path) -> bool:
    """A file the attach hint may name: an ordinary one. Never one in or behind a hidden folder (.ssh, .git,
    another workspace's .orch, the orch home), as written and with links followed."""
    from orch import addons

    real = Path(os.path.realpath(p))
    if not real.is_file() or any(x.startswith(".") for q in (p, real) for x in q.parts):
        return False
    return not any(real.is_relative_to(h) for h in addons.home_candidates(include_real=True))


def own_copy(root: Path, tid: str) -> Path | None:
    """The resolved folder of THIS ticket's own working copy (worktrees.path_for), or None when there is none
    (no copy, not made by orch, a link). Never another ticket's or workspace's copy."""
    from orch import addons, worktrees

    try:
        want = worktrees.path_for(addons.workspace_id(root) or "", tid, addons.home(root))
        if want.is_symlink() or not want.is_dir() or not worktrees.is_orch_copy(want):
            return None
        return Path(os.path.realpath(want))
    except (Refused, OSError, RuntimeError, ValueError):
        return None


def _proof_source(root: Path, tid: str, path: str) -> Path:
    """The file a `--file` names, as a full path. ORCH-6123: when nothing is there from the current folder,
    the spellings a card takes work too: artifacts/<name> is this ticket's own file, and .orch/tickets/...
    counts from the workspace folder (a helper often stands in a repository below it)."""
    given = Path(os.path.expanduser(path))
    if not given.is_absolute() and not os.path.exists(given):
        other = None
        if given.parts[:1] == ("artifacts",):
            other = artifacts_path(root, tid).joinpath(*given.parts[1:])
        elif given.parts[:2] == (".orch", "tickets"):
            other = Path(root) / given
        if other is not None and os.path.exists(other):
            given = other
    return Path(os.path.abspath(given))


def _attach_file(
    root: Path, tid: str, path: str, title: str | None, role: str | None, summary: str | None = None
) -> dict:
    """Copy a workspace file into .orch/tickets/<tid>/evidence/ and return the evidence entry for it.
    Only regular files inside the workspace, no link followed anywhere on the way, at most 25 MB."""
    tickets.load(root, tid)
    if role is not None and role not in tickets.ROLES:
        raise Refused(f"An evidence role is one of: {', '.join(tickets.ROLES)}.")
    if title is not None and not 1 <= len(title.strip()) <= 120:
        raise Refused("An evidence title needs 1 to 120 characters.")
    tickets.refuse_secret_in_evidence(
        root,
        [{"type": "file", "ref": os.path.basename(path), "title": title or "", "summary": summary or ""}],
    )
    if summary:  # checked before anything is copied
        summary = tickets.parse_evidence(json.dumps({"type": "file", "ref": "x", "summary": summary}))[
            "summary"
        ]
    base = Path(os.path.realpath(root))
    given = _proof_source(root, tid, path)
    rel = None
    src_base = base
    for b in (Path(os.path.abspath(root)), base):
        try:
            rel = given.relative_to(b)
            break
        except ValueError:
            continue
    if rel is None:  # a helper works in this ticket's own copy: files from THAT copy (only) count too
        own = tickets.own_copy(root, tid)
        if own is not None:
            for b in (Path(os.path.abspath(own)), own):
                try:
                    rel, src_base = given.relative_to(b), own
                    break
                except ValueError:
                    continue
    outside = "evidence files must be inside this workspace or this ticket's own working copy."
    inside = Refused(outside)
    if rel is None and _plain_place(given):  # ORCH-4719: the copy that works
        name = shlex.quote(given.name)
        raise Refused(
            outside,
            hint=f"orch ticket attach <ticket> --name {name} < {shlex.quote(str(given))}\n"
            "Then give the path it prints with --file.",
        )
    if rel is None:  # ORCH-6532: no command reads it from there, but the way on is always named
        raise Refused(
            outside,
            hint="A file you made for this ticket goes in the folder `orch ticket artifacts-dir <ticket>` "
            "prints.\nThen give that path with --file.",
        )
    if ".." in rel.parts:
        raise inside
    cur = src_base
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise Refused("evidence files cannot be refs. Give the real file.")
    low = tuple(x.lower() for x in rel.parts)
    if low[:2] == (".orch", "secrets") or ".git" in low:
        raise inside
    if not cur.exists():
        raise Refused(f"{path} doesn't exist. Check the path and try again.")
    if not cur.is_file():
        raise Refused(f"{path} is not a file. Give the path of one file.")
    cur_src = cur
    size = cur_src.stat().st_size
    if size > tickets.MAX_PROOF_BYTES:
        raise Refused(
            f"{cur_src.name} is {size_text(size)}. "
            "An evidence file can be at most 25 MB. Use --url or --note."
        )
    dest_dir = base / ".orch" / "tickets" / tid / "evidence"
    cur = base
    for part in (".orch", "tickets", tid, "evidence"):
        cur = cur / part
        if cur.is_symlink():
            raise Refused("The evidence folder of this ticket is a link. orch will not copy into it.")
        if cur.exists() and not cur.is_dir():
            raise Refused("The evidence folder of this ticket is blocked by a file. Move that file away.")
        if not cur.exists():
            cur.mkdir()
    real_dir = Path(os.path.realpath(dest_dir))
    if real_dir != dest_dir or not str(real_dir).startswith(str(base / ".orch" / "tickets") + os.sep):
        raise Refused("The evidence folder of this ticket is not inside this workspace.")
    try:
        src_fd = os.open(cur_src, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise Refused("evidence files cannot be refs. Give the real file.") from None
    with os.fdopen(src_fd, "rb") as src:
        if os.fstat(src.fileno()).st_size > tickets.MAX_PROOF_BYTES:
            raise Refused(_too_big(cur_src.name))
        # bounded: a file that grows while we copy is refused too
        data = src.read(tickets.MAX_PROOF_BYTES + 1)
    if len(data) > tickets.MAX_PROOF_BYTES:
        raise Refused(_too_big(cur_src.name))
    from orch import secretscan

    try:
        secretscan.refuse_if_secret(  # R5.2 (#942); the file's name: value shapes, code (ORCH-2511)
            data, "evidence file", root, verb="saved", strict=True, name=cur_src.name
        )
    except Refused as e:  # every place at once, not one per try (ORCH-4719)
        e.hint = f"orch secret scan {shlex.quote(str(cur_src))} --json"
        raise
    name = _proof_name(cur_src.name)
    dest, n = dest_dir / name, 1
    while True:
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
            break
        except FileExistsError:
            # ORCH-3940: the same file proved on another step is the copy already there (one file on the
            # ticket, not "name-2" beside it); a different file of that name gets the next free name
            if _same_bytes(dest, data):
                fd = None
                break
            n += 1
            stem, dot, ext = name.rpartition(".")
            dest = dest_dir / (f"{stem}-{n}.{ext}" if dot and stem else f"{name}-{n}")
    if fd is not None:
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(data)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(dest)
            raise
    ev = {
        "type": "file",
        "ref": dest.relative_to(base).as_posix(),
        "text": size_text(size),
        "source": rel.as_posix(),
    }
    if title:
        ev["title"] = title.strip()
    if role:
        ev["role"] = role
    if summary:
        ev["summary"] = summary
    return ev


def proof_present(root: Path, ev: dict) -> bool:
    """False for a copied proof file that is not on this computer (evidence/ is not in git)."""
    ref = str(ev.get("ref", ""))
    if ev.get("type") != "file" or not ref.startswith(".orch/tickets/") or "/evidence/" not in ref:
        return True
    return (root / ref).is_file()


def _same_bytes(path: Path, data: bytes) -> bool:
    """True when `path` is a plain file (no link followed) holding exactly `data`. A pipe or device is never
    opened (opening a pipe would wait for ever)."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return False
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return False
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode) or os.fstat(f.fileno()).st_size != len(data):
            return False
        return f.read(len(data) + 1) == data


def proof_source(root: Path, tid: str, ev: dict) -> bytes | None:
    """The file a copied proof was made from (`source`), as it is on disk now: read from this ticket's own
    working copy when it has the file, else from the workspace. None when there is no such file or source."""
    from orch import safefile

    src = ev.get("source") if ev.get("type") == "file" else None
    if not isinstance(src, str) or not src or "\x00" in src:
        return None
    own = tickets.own_copy(root, tid)
    for base in (own, root) if own is not None else (root,):
        try:
            data = safefile.open_file_ref(base, src, tickets.MAX_PROOF_BYTES)
        except (OSError, ValueError, safefile.TooLarge):
            continue
        if data is not None:
            return data
    return None


_CHANGED_CACHE: dict = {}  # (copy path, source text, tid) -> (stat key, changed)


def _stat_key(p: Path):
    try:
        st = os.stat(p, follow_symlinks=False)
    except (OSError, ValueError):
        return None
    # identity and ctime too: a file swapped in with the same size and copied mtime is still a different file
    return st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino, st.st_ctime_ns


def proof_changed(root: Path, tid: str, ev: dict) -> bool:
    """True when the file a copied proof was made from is still there but differs from the copy (ORCH-1874):
    the copy is what the step proved, the file on disk is what the person gets now. Files are read again only
    when one of them changed on disk (a page is polled)."""
    from orch import safefile

    ref, src = str(ev.get("ref", "")), ev.get("source")
    head = f".orch/tickets/{tid}/evidence/"
    if ev.get("type") != "file" or not ref.startswith(head) or not isinstance(src, str) or not src:
        return False
    own = tickets.own_copy(root, tid)
    stats = (_stat_key(root / ref), own, *(_stat_key(b / src) for b in ((own, root) if own else (root,))))
    key = (str(root), ref, src)
    hit = _CHANGED_CACHE.get(key)
    if hit is not None and hit[0] == stats:
        return hit[1]
    changed = False
    try:
        copy = safefile._read_parts(
            root, [".orch", "tickets", tid, "evidence"], ref[len(head) :].split("/"), tickets.MAX_PROOF_BYTES
        )
    except (OSError, ValueError, safefile.TooLarge):
        copy = None
    if copy is not None:
        now = proof_source(root, tid, ev)
        changed = now is not None and now != copy
    if len(_CHANGED_CACHE) > 512:
        _CHANGED_CACHE.clear()
    _CHANGED_CACHE[key] = (stats, changed)
    return changed


# ---------------------------------------------------------------- artifacts


def artifacts_path(root: Path, tid: str) -> Path:
    """.orch/tickets/<id>/artifacts/ : where the files a ticket produces go (next to evidence/)."""
    tickets.load(root, tid)
    return tickets.tickets_dir(root) / tid / "artifacts"


def files_dir(root: Path, tid: str) -> Path:
    """.orch/tickets/<id>/files/ : files people send to the ticket (from the phone), created. A link anywhere
    on the way is refused. Only the creation is guarded; to WRITE a file there use files_dir_locked."""
    tickets.ticket_path(root, tid)
    with tickets.locked(root, tid):
        return _files_dir_raw(root, tid)


@contextlib.contextmanager
def files_dir_locked(root: Path, tid: str):
    """The files folder for one write: the syncgate check and the ticket lock held for the whole `with`."""
    tickets.ticket_path(root, tid)
    with tickets.locked(root, tid):
        yield _files_dir_raw(root, tid)


def _files_dir_raw(root: Path, tid: str) -> Path:
    tickets.load(root, tid)
    cur = root / ".orch"
    for part in ("tickets", tid, "files"):
        cur = cur / part
        if cur.is_symlink():
            raise Refused("The files folder of this ticket is a link. orch will not use it.")
        if cur.exists() and not cur.is_dir():
            raise Refused("The files folder of this ticket is blocked by a file. Move that file away.")
        if not cur.exists():
            cur.mkdir()
    return cur


def artifacts_dir(root: Path, tid: str) -> Path:
    """The ticket's artifacts folder, created (guarded by syncgate). A link anywhere on the way is
    refused. Agents write files there with plain file I/O: not gated (a merge skips a changed path)."""
    tickets.ticket_path(root, tid)
    with tickets.locked(root, tid):
        return artifacts_dir_raw(root, tid)


def artifacts_dir_raw(root: Path, tid: str, sub: tuple = ()) -> Path:
    d = artifacts_path(root, tid).joinpath(*sub)
    cur = root / ".orch"
    for part in ("tickets", tid, "artifacts", *sub):
        cur = cur / part
        if cur.is_symlink():
            raise Refused("The artifacts folder of this ticket is a link. orch will not use it.")
        if cur.exists() and not cur.is_dir():
            raise Refused("The artifacts folder of this ticket is blocked by a file. Move that file away.")
        if not cur.exists():
            cur.mkdir()
    return d


# What a person may attach to a ticket from the dashboard or the phone: text, pictures and voice recordings.
# Never a page or a program that runs: html, xml, svg and scripts are not accepted.
# (The dashboard's actions.py mirrors these limits to refuse early; orch here is the one that decides.)
ATTACH_TEXT = frozenset({"txt", "md", "csv", "tsv", "json", "log", "yml", "yaml", "toml", "ini"})
ATTACH_IMAGES = {
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "gif": (b"GIF87a", b"GIF89a"),
    "webp": (b"RIFF",),
}
# A voice note recorded in the browser (ORCH-422): Chrome and Edge record webm, Firefox ogg,
# Safari mp4 (kept as m4a).
# Each is checked by its first bytes like a picture; nothing in it runs.
ATTACH_AUDIO = {
    "webm": (b"\x1a\x45\xdf\xa3",),
    "ogg": (b"OggS",),
    "m4a": (),  # an mp4 box: "ftyp" at byte 4 (checked below)
    "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    "wav": (b"RIFF",),
}
# A document (ORCH-2437, ORCH-2742): a PDF, a presentation, a document, a spreadsheet, made by a helper or
# brought by the person (New ticket, a ticket's Add file). `orch ticket attach` keeps the original as it is;
# the helper reads it from the ticket's artifacts/ folder. Nothing in it runs here: orch never opens it, the
# dashboard only lists it and hands it out as a download. Each is checked by its first bytes. Only `orch
# ticket attach` takes these (`originals=True`); what a phone or another workspace sends stays text, pictures
# and voice.
# The old binary Office files (doc, xls, ppt) and macro files (docm, pptm, ...) are not taken: they carry
# macros; save them as docx, xlsx or pptx.
ATTACH_ORIGINALS = {
    "pdf": (b"%PDF-",),
    "pptx": (b"PK\x03\x04",),
    "docx": (b"PK\x03\x04",),
    "xlsx": (b"PK\x03\x04",),
    "odt": (b"PK\x03\x04",),
    "ods": (b"PK\x03\x04",),
    "odp": (b"PK\x03\x04",),
    "rtf": (b"{\\rtf",),
}
# ORCH-3941: a file `orch ticket attach` keeps (`any_type=True`: a helper's own result, or the person's file
# from the dashboard, which attaches through that command) may be any other type too: a web page, code, a
# notebook, an SVG, a zip, a data export. It is kept byte for byte; orch never opens or runs it, and the
# dashboard shows it in its file viewer (a web page only in a sandboxed frame, every file under a sandbox
# CSP) or hands it out as a download. The Inbox does the same for what a person puts on a ticket and for the
# person's own drops (ORCH-4692, inbox_place.any_type). Files that run when a person opens them
# (double-click) stay out: programs, installers, scripts Windows runs by itself, shortcuts, Office files with
# macros. A disk image (iso, img, vhd) may be attached: opening it only shows its files (ORCH-6495). What is
# put on a ticket from outside with no person's click keeps the short lists above (a workspace's request may
# also bring a zip and text that is not UTF-8: relay._attach_request_file, ORCH-4967).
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
ATTACH_MAX = 25 * 1024 * 1024  # one attached file: the one limit (dashboard and Focus use it too)
LONG_TEXT = 1500  # a text longer than this is kept as a file (note.md); the Note stays short
PASTED_NAME = "note.md"
LONG_TEXT_MAX = 500_000  # characters of a long text a new ticket keeps as note.md (ORCH-4312)
# its name in a refusal, as the page's chip says: "in its pasted text on line 34"
LONG_TEXT_FIELD = "pasted text"


def attach_name(hint, originals: bool = False, any_type: bool = False) -> str:
    """The file name the SERVER keeps: the base name of the hint only, safe characters, an allowed type.
    A name from a browser or a phone is a hint, never a path. `originals`: a file a helper made (a
    presentation, a document, a spreadsheet, a PDF) is allowed too. `any_type` (`orch ticket attach`,
    the Inbox): any type but one that runs when opened (ATTACH_REFUSED, ORCH-3941)."""
    base = re.split(r"[\\/]", clean_untrusted(str(hint), 1000))[-1].strip().strip(". ")
    base = _name_chars(base)
    base = re.sub(r"\.{2,}", ".", base)
    stem, dot, ext = base.rpartition(".")
    ext = ext.lower()
    stem = stem.strip()[:80].strip(". ")
    allowed = ext in ATTACH_TEXT or ext in ATTACH_IMAGES or ext in ATTACH_AUDIO
    if originals and ext in ATTACH_ORIGINALS:
        allowed = True
    if any_type:  # ORCH-3941: any type but one that runs when opened (ATTACH_REFUSED)
        allowed = bool(re.fullmatch(r"[a-z0-9_-]{1,16}", ext)) and ext not in ATTACH_REFUSED
    if not dot or not stem.strip("._ -") or not allowed:
        if any_type and dot and ext in ATTACH_REFUSED:
            raise Refused(
                "That kind of file cannot be attached: it runs when someone opens it (a program, an "
                "installer, a shortcut or an Office file with macros). Save a document as docx, xlsx or "
                "pptx, or zip the file."
            )
        if any_type:
            raise Refused("That file needs a name with a type at the end, like report.html or data.csv.")
        if originals:
            raise Refused(
                "That kind of file cannot be attached here. Text files, pictures, voice recordings, PDF "
                "and Office documents (Word, Excel, PowerPoint, OpenDocument, RTF) can."
            )
        raise Refused("That kind of file cannot be attached. Text files, pictures and voice recordings can.")
    if stem.split(".")[0].lower() in tickets._WIN_RESERVED:
        stem = "_" + stem
    return stem + "." + ext


def check_attach(name: str, data) -> str:
    ext = name.rsplit(".", 1)[-1]
    if not isinstance(data, bytes) or not data:
        raise Refused("That file is empty. Pick a file with something in it.")
    if len(data) > tickets.ATTACH_MAX:
        raise Refused(
            f"That file is too big: a file is at most {tickets.ATTACH_MAX // (1024 * 1024)} MB. "
            "Pick a smaller one."
        )
    if ext in ATTACH_ORIGINALS:  # only reached when attach_name allowed it; kept byte for byte
        if not data.startswith(ATTACH_ORIGINALS[ext]):
            raise Refused("That file is not what its name says.")
    elif ext in ATTACH_IMAGES:
        if not data.startswith(ATTACH_IMAGES[ext]) or (ext == "webp" and data[8:12] != b"WEBP"):
            raise Refused("That picture is not what its name says.")
    elif ext in ATTACH_AUDIO:
        ok = (
            data[4:8] == b"ftyp"
            if ext == "m4a"
            else data.startswith(ATTACH_AUDIO[ext]) and (ext != "wav" or data[8:12] == b"WAVE")
        )
        if not ok:
            raise Refused("That recording is not what its name says.")
    elif ext in ATTACH_TEXT:
        if b"\x00" in data:
            raise Refused("That file is not plain text. Save it as plain text and add it again.")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise Refused(
                "That file is not plain text (UTF-8). Save it as plain text and add it again."
            ) from None
    return ext


def attach_check(hint, data, originals: bool = False, any_type: bool = False) -> str:
    """Would `attach` keep this file? The name it gets, or Refused with the reason. Nothing is written."""
    name = attach_name(hint, originals, any_type)
    check_attach(name, data)
    return name


def _open_artifacts_fd(root: Path, tid: str, sub: tuple = ()) -> int:
    """A handle on .orch/tickets/<id>/artifacts (created), every folder opened from the workspace root with
    O_NOFOLLOW|O_DIRECTORY: a folder swapped for a link meanwhile is refused, never followed."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in (".orch", "tickets", tid, "artifacts", *sub):
            try:
                nxt = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                os.mkdir(part, dir_fd=fd)
                nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except OSError:
        os.close(fd)
        raise Refused(
            "The artifacts folder of this ticket is a link or blocked by a file. orch will not use it."
        ) from None


# A person's feedback files (screenshots, files, voice notes sent with an answer on Review) go in this
# sub-folder of the artifacts: the Files tab lists them, but a Check card shows only the helper's own result
# files, so adding feedback never makes the card being answered look changed (ORCH-420 follow-up).
FEEDBACK_DIR = "feedback"


REQUEST_FILES_MAX = 100


def _add_request_file(ticket: dict, name: str) -> None:
    """#1812: the file came with the request (the files sent with a new ticket), kept by name."""
    req = ticket.get("request") if isinstance(ticket.get("request"), dict) else {}
    old = req.get("files") if isinstance(req.get("files"), list) else []
    files = [f for f in old if isinstance(f, str)]
    if name not in files and len(files) < REQUEST_FILES_MAX:
        files.append(name)
    ticket["request"] = {**req, "files": files}


def attach(
    root: Path,
    tid: str,
    hint,
    data: bytes,
    by: str,
    *,
    exact: str | None = None,
    folder: str | None = None,
    request: bool = False,
    originals: bool = False,
    any_type: bool = False,
    outside: bool = False,
    line_by: str | None = None,
) -> dict:
    """The file is written under syncgate -> ticket lock; the history line (its own lock) comes after.
    Keep `data` as a file in .orch/tickets/<id>/artifacts/ (name picked by attach_name; a clash gets
    ' (2)', ' (3)' ...; created with O_EXCL, no link followed on the file or any folder). Text must be UTF-8
    without NUL bytes, a picture must start with its type's first bytes. One history line says what was
    attached. `exact` (an allowed file name made by orch itself): that name or nothing, an existing file
    means it was done before (returned with existed=True, nothing written). `request`: the file came with the
    request (a new ticket's files): its name is kept in the ticket's `request.files`. `outside`: the file came
    from outside: it never gets the name of an agent's guide (adapters.outside_name). `line_by`: who the
    history line names when it is not who writes it (the workspace that sent the file)."""
    if folder not in (None, FEEDBACK_DIR):
        raise Refused("That folder is not allowed.")
    tickets.ticket_path(root, tid)
    with tickets.locked(root, tid):
        tickets._refuse_closed_agent(root, tid, by)  # before the file is written
        sub = (folder,) if folder else ()
        res = _attach_write(root, tid, hint, data, exact, sub, originals, any_type, outside)
    text = f"Attached {res['name']}"
    # done before: only the history line may be missing (an earlier call was refused as busy after the file
    # was written); add it if it is not there
    there = lambda t: res.get("existed") and any(h.get("text") == text for h in t.get("history", []))  # noqa: E731

    def op(t):
        line = not there(t)
        kept = request and res["name"] in ((t.get("request") or {}).get("files") or [])
        if not line and (not request or kept):
            return tickets.NO_WRITE
        if line:
            tickets.add_history(t, line_by or by, text)
        if request:
            _add_request_file(t, res["name"])

    tickets.apply_op(root, tid, op, by=by)
    return res


def _result_by(by: str) -> str:
    """Who added a file nobody attached: the agent whose write found it, else orch itself (never a person)."""
    return by if str(by).startswith("agent:") else tickets.SYSTEM


RESULT_LINE = "Added file "
RESULT_LINES_MAX = 50  # one sweep writes at most this many lines; the rest come on the next one


def note_results(root: Path, ticket: dict, by: str) -> None:
    """#1812: one history line per file that landed in the ticket's results folder (artifacts/) by plain file
    I/O since the last look, with the file's time at that look: a later rewrite never moves it. Files a person
    attached (an "Attached <name>" line) and feedback files are theirs already. Called inside a write
    (status, check done, summary), so a helper's files are on the history when its work is shown."""
    d = tickets.tickets_dir(root) / ticket["id"] / "artifacts"
    try:
        if d.is_symlink() or not d.is_dir():
            return
        found = []
        for f in d.rglob("*"):
            rel = f.relative_to(d)
            if f.is_symlink() or not f.is_file() or any(p.startswith(".") for p in rel.parts):
                continue
            if rel.parts[0] == FEEDBACK_DIR and len(rel.parts) > 1:
                continue
            found.append((f.stat().st_mtime, rel.as_posix()))
    except OSError:
        return
    seen = set()
    for h in ticket.get("history", []):
        text = str(h.get("text", ""))
        for head in ("Attached ", RESULT_LINE):
            if text.startswith(head):
                seen.add(text[len(head) :])
    t_now = tickets.now()
    for mtime, name in sorted(x for x in found if x[1] not in seen)[:RESULT_LINES_MAX]:
        at = datetime.fromtimestamp(mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        at = max(min(at, t_now), str(ticket.get("created_at") or at))
        tickets.add_history(ticket, by, RESULT_LINE + name, at=at)


def _attach_write(
    root: Path,
    tid: str,
    hint,
    data: bytes,
    exact: str | None,
    sub: tuple = (),
    originals: bool = False,
    any_type: bool = False,
    outside: bool = False,
) -> dict:
    tickets.load(root, tid)  # the id has the shape of a ticket id and the ticket exists
    name = attach_name(exact or hint, originals, any_type)
    if outside:
        from orch import adapters

        name = adapters.outside_name(name)
    if exact and name != exact:
        raise Refused("That file name is not allowed.")
    ext = check_attach(name, data)
    stem = name[: -len(ext) - 1]
    wflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    if hasattr(os, "O_DIRECTORY") and os.open in os.supports_dir_fd:
        dfd = _open_artifacts_fd(root, tid, sub)
        opener = lambda n: os.open(n, wflags, 0o644, dir_fd=dfd)  # noqa: E731
        remove = lambda n: os.unlink(n, dir_fd=dfd)  # noqa: E731
        linker = lambda a, b: os.link(a, b, src_dir_fd=dfd, dst_dir_fd=dfd, **_nofollow_link())  # noqa: E731
        lstat = lambda n: os.stat(n, dir_fd=dfd, follow_symlinks=False)  # noqa: E731
        names = lambda: os.listdir(dfd)  # noqa: E731
        close = lambda: os.close(dfd)  # noqa: E731
    else:  # Windows: no handles on folders; the folders are checked one by one
        d0 = artifacts_dir_raw(root, tid, sub)
        opener = lambda n: os.open(d0 / n, wflags, 0o644)  # noqa: E731
        remove = lambda n: (d0 / n).unlink()  # noqa: E731
        linker = lambda a, b: os.link(d0 / a, d0 / b, **_nofollow_link())  # noqa: E731
        lstat = lambda n: os.lstat(d0 / n)  # noqa: E731
        names = lambda: os.listdir(d0)  # noqa: E731
        close = lambda: None  # noqa: E731
    tmp = f".{secrets.token_hex(6)}.part"  # written whole under a hidden name, then linked to its final name
    try:
        _sweep_parts(names, lstat, remove)
        fd = opener(tmp)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                written = os.fstat(f.fileno())
        except BaseException:
            with contextlib.suppress(OSError):
                remove(tmp)
            raise
        try:
            for n in range(1, 100):
                final = name if n == 1 else f"{stem} ({n}).{ext}"
                if exact and n > 1:
                    break
                try:
                    _publish(linker, opener, remove, lstat, tmp, final, data, written)
                except FileExistsError:
                    if exact:
                        return {
                            "name": "/".join((*sub, final)),
                            "size": len(data),
                            "path": _art_rel(tid, "/".join((*sub, final))),
                            "existed": True,
                        }
                    continue
                break
            else:
                raise Refused("Too many files with that name on this ticket.")
        finally:
            with contextlib.suppress(OSError):
                remove(tmp)
    finally:
        close()
    shown = "/".join((*sub, final))
    return {"name": shown, "size": len(data), "path": _art_rel(tid, shown)}


_WORK_FIELDS = ("checklist", "questions", "summary", "outcome", "plan", "found", "refs")


def names_file(ticket: dict, name: str) -> bool:
    """ORCH-5453: does the ticket's work name this file of its artifacts folder: a task or its evidence, a
    card (question), the summary, the outcome, the plan, what was found, a link? Anywhere else (its note, its
    description) only the path artifacts/<name> counts: a request that says "read a.txt" does not use the
    copy. History lines say what happened, not what is in use."""
    plain = lambda s: unicodedata.normalize("NFC", s).casefold()  # noqa: E731
    end = re.escape(plain(name)) + r"(?![\w-]|\.\w)"
    named, by_path = re.compile(r"(?<![\w-])" + end), re.compile(r"artifacts/" + end)

    def hit(value, rx) -> bool:
        if isinstance(value, dict):
            return any(hit(v, rx) for v in value.values())
        if isinstance(value, list):
            return any(hit(v, rx) for v in value)
        return isinstance(value, str) and any(
            rx.search(plain(s)) for s in (value, urllib.parse.unquote(value))
        )

    return any(hit(v, named if k in _WORK_FIELDS else by_path) for k, v in ticket.items() if k != "history")


def remove_attached(root: Path, ticket: dict, name: str, same: list[bytes]) -> bool:
    """ORCH-5453: take a file `attach` kept off the ticket again (Undo of a drop). Called inside a write
    (apply_op), so nothing can start to use it meanwhile. True when it is gone; False when it stays: the
    ticket's work names it, or it is no longer the file that was attached (`same`: its bytes)."""
    from orch import safefile

    tid = ticket["id"]
    if "/" in name or "\\" in name or names_file(ticket, name):
        return False
    folder = artifacts_path(root, tid)
    if not os.path.lexists(folder / name):
        return True
    try:
        if safefile.read_ticket_file(root, tid, "artifacts", name, tickets.ATTACH_MAX) not in same:
            return False
        if hasattr(os, "O_DIRECTORY") and os.unlink in os.supports_dir_fd:
            dfd = _open_artifacts_fd(root, tid)
            try:
                os.unlink(name, dir_fd=dfd)
            finally:
                os.close(dfd)
        else:  # Windows: no handles on folders; the folders are checked one by one
            (artifacts_dir_raw(root, tid) / name).unlink()
    except (OSError, Refused, safefile.TooLarge):
        return False
    return True


def _nofollow_link() -> dict:
    # Windows CPython has no linkat: follow_symlinks=False raises NotImplementedError there. The identity
    # check after linking (device + inode) covers a swapped file either way.
    return {"follow_symlinks": False} if os.link in os.supports_follow_symlinks else {}


def _publish(linker, opener, remove, lstat, tmp: str, final: str, data: bytes, written) -> None:
    """Give the finished temp file its final name without replacing anything: a hard link (then the file is
    checked to be the very one we wrote). A file system that cannot link (FAT, some network drives) gets an
    O_EXCL create of the final name and a copy instead. FileExistsError means the name is taken."""
    try:
        linker(tmp, final)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError):
        fd = opener(final)  # O_EXCL | O_NOFOLLOW; FileExistsError is the same "taken"
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
        except BaseException:
            with contextlib.suppress(OSError):
                remove(final)
            raise
        return
    st = lstat(final)
    if (st.st_dev, st.st_ino) != (written.st_dev, written.st_ino) or not stat.S_ISREG(st.st_mode):
        with contextlib.suppress(OSError):
            remove(final)
        raise Refused("The file was replaced while it was saved. Not kept; add it again.")


def _sweep_parts(names, lstat, remove) -> None:
    """Leftovers of a killed attach (hidden .part files older than an hour) are removed."""
    with contextlib.suppress(OSError):
        for n in names():
            if n.startswith(".") and n.endswith(".part") and time.time() - lstat(n).st_mtime > 3600:
                with contextlib.suppress(OSError):
                    remove(n)


def _art_rel(tid: str, name: str) -> str:
    return f".orch/tickets/{tid}/artifacts/{name}"


FOUND_FILE = "found.json"


def _is_found_copy(root: Path, tid: str, f: Path) -> bool:
    """The found.json Prepare wrote to pipe into `orch ticket found` (ORCH-3488): once the ticket has its
    What I found part, the ticket page shows it as a card, so the raw file is a hand-over copy, not a result.
    Only a file in the What I found shape counts (an object of sources and facts, nothing else)."""
    cap = 256 * 1024
    try:
        with f.open("rb") as fh:
            raw = fh.read(cap + 1)
        if len(raw) > cap:
            return False
        saved = tickets.load(root, tid).get("found")
        if not isinstance(saved, dict):
            return False
        # only the very copy that was saved: a file that says anything else is a file like any other
        mine = {k: v for k, v in saved.items() if k in ("sources", "facts")}
        return tickets.clean_found(json.loads(raw.decode("utf-8"))) == mine
    except (OSError, ValueError, Refused):
        return False


def already_in_results(root: Path, tid: str, hint, data: bytes) -> dict | None:
    """ORCH-3940: the file to attach is already in this ticket's artifacts folder (same name, same bytes),
    e.g. a helper attaching the page it wrote there. Every file there shows on the ticket by itself, whatever
    its type: nothing to attach. The entry of artifacts_list, else None."""
    base = re.split(r"[\\/]", str(hint))[-1].strip()
    if not base or not isinstance(data, bytes):
        return None
    for f in tickets.artifacts_list(root, tid):
        if f["name"] == base and f["size"] == len(data) and _same_bytes(root / f["path"], data):
            return f
    return None


def artifacts_list(root: Path, tid: str) -> list[dict]:
    """The files in the ticket's artifacts folder (sub-folders included): name, size, mtime, path. Prepare's
    hand-over found.json is left out once the What I found part is on the ticket (ORCH-3488)."""
    d = artifacts_path(root, tid)
    out = []
    if d.is_dir() and not d.is_symlink():
        for f in sorted(d.rglob("*")):
            if f.is_symlink() or not f.is_file() or any(p.startswith(".") for p in f.relative_to(d).parts):
                continue
            if f.parent == d and f.name == FOUND_FILE and _is_found_copy(root, tid, f):
                continue
            st = f.stat()
            out.append(
                {
                    "name": f.relative_to(d).as_posix(),
                    "size": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "path": f.relative_to(root).as_posix(),
                }
            )
    return out


def other_files(root: Path, tid: str) -> list[dict]:
    """The ticket's files outside its files folder: proof of its tasks (evidence/) and what a phone sent
    (files/). name, size, path, from ("proof" or "phone")."""
    out = []
    for folder, frm in (("evidence", "proof"), ("files", "phone")):
        d = tickets.tickets_dir(root) / tid / folder
        if d.is_symlink() or not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.name.startswith(".") or f.is_symlink() or not f.is_file():
                continue
            path = f.relative_to(root).as_posix()
            out.append({"name": f.name, "size": f.stat().st_size, "path": path, "from": frm})
    return out


from orch import tickets  # noqa: E402  (see the module text above)
