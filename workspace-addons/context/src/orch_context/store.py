"""Context items on disk: one Markdown file each in .orch/addons/context/, the item's files in a folder beside it.

Contract: contracts/addons/context/README.md (orch.context/1). Plain files, readable and fixable by hand; a file
that cannot be read is skipped and counted, never rewritten or deleted."""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from . import item as fmt

LOCK = ".lock"
LOCK_STALE = 30  # seconds after which a lock left by a crashed write is broken
MAX_FILES = 20
FILE_MAX = 25 * 1024 * 1024
MAX_TICKETS = 50
MAX_PROPOSED = 20
CHOICES = ("open", "new_ticket", "add_to_ticket", "keep")
KINDS = {
    "mail": "Mail",
    "note": "Note",
    "text": "Pasted text",
    "file": "File",
    "call": "Call",
    "chat": "Chat",
}

_ID = re.compile(r"cx_[a-z0-9]{10}")
_TICKET = re.compile(r"t_[a-z0-9]{6,16}")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_KIND = re.compile(r"[a-z][a-z_]{1,31}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_BAD_NAME = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')


class Refused(Exception):
    """Plain words for the person; the CLI prints them and exits 2."""


def context_dir(root: Path) -> Path:
    return root / ".orch" / "addons" / "context"


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def stored_actor(who) -> bool:
    """Who stored an item: the core's rule for who did something, or orch itself (an item that came over the relay)."""
    from orch import personid

    return who == "orch" or personid.valid_actor(who)


def valid_id(cid) -> bool:
    return isinstance(cid, str) and bool(_ID.fullmatch(cid))


def kind_label(kind: str) -> str:
    """What a person reads for a kind; a kind this version does not know is "Item" (contract: never refused)."""
    return KINDS.get(kind, "Item")


OWN_KINDS = ("note", "text", "file")


def from_outside(header: dict) -> bool:
    """Someone else's words. Own is only what a person here put in as a note, a text or a file, with no sender
    and no source; a mail, a call, a chat, a kind not known here and what a helper or orch stored are not."""
    return not (
        header.get("kind") in OWN_KINDS
        and str(header.get("added_by") or "").startswith("human:")
        and not header.get("from")
        and not header.get("source")
    )


def one_line(value, what: str, limit: int) -> str:
    """A header text value: trimmed, one line, 1..limit characters."""
    value = (value or "").strip() if isinstance(value, str) else ""
    if not value:
        raise Refused(f"Give the item a {what}.")
    if _CONTROL.search(value):
        raise Refused(f"The {what} is one line, with no line breaks. Shorten it and try again.")
    if len(value) > limit:
        raise Refused(f"The {what} is at most {limit} characters (this one has {len(value)}). Shorten it.")
    return value


def utc_time(value: str, what: str) -> str:
    """RFC 3339 -> UTC with Z, as the header keeps it."""
    t = (value or "").strip()
    try:
        dt = datetime.fromisoformat(t[:-1] + "+00:00" if t.endswith(("Z", "z")) else t)
    except ValueError:
        raise Refused(f"'{value}' is not a time for {what}. Use e.g. 2026-12-10T15:42:00Z") from None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- reading


def _check(it: fmt.Item, stem: str) -> None:
    """What the contract requires of a stored item; raises Unreadable."""
    h = it.header
    for k in ("id", "kind", "title", "added_at", "added_by", "choice"):
        if not isinstance(h.get(k), str) or not h[k]:
            raise fmt.Unreadable("missing_" + k)
    if h["id"] != stem or not _ID.fullmatch(h["id"]):
        raise fmt.Unreadable("bad_id")
    if not _KIND.fullmatch(h["kind"]) or h["choice"] not in CHOICES:
        raise fmt.Unreadable("bad_value")
    if not _TIME.fullmatch(h["added_at"]) or not stored_actor(h["added_by"]):
        raise fmt.Unreadable("bad_value")
    if _CONTROL.search(h["title"]) or len(h["title"]) > 200:
        raise fmt.Unreadable("bad_title")
    for k in fmt.LISTS:
        if not all(_TICKET.fullmatch(t) for t in h.get(k) or []):
            raise fmt.Unreadable("bad_list")


def read(path: Path) -> fmt.Item | None:
    """One item, or None when the file cannot be read (it is then counted, never touched)."""
    if path.is_symlink() or not path.is_file():
        return None
    try:
        it = fmt.parse(path.read_bytes().decode("utf-8"))
        _check(it, path.stem)
    except (OSError, UnicodeDecodeError, fmt.Unreadable):
        return None
    return it


def load(root: Path) -> dict:
    """{"items": [Item], newest first (by sent_at or added_at), "unreadable": n}."""
    d = context_dir(root)
    items, unreadable = [], 0
    if d.is_dir() and not d.is_symlink():
        try:
            names = sorted(os.listdir(d))
        except OSError:
            names = []
        for name in names:
            if name.startswith(".") or not (name.startswith("cx_") and name.endswith(".md")):
                continue
            it = read(d / name)
            if it is None:
                unreadable += 1
            else:
                items.append(it)
    items.sort(key=lambda i: (shown_time(i), i.header["added_at"], i.header["id"]), reverse=True)
    return {"items": items, "unreadable": unreadable}


def shown_time(it: fmt.Item) -> str:
    sent = it.header.get("sent_at")
    return sent if isinstance(sent, str) and _TIME.fullmatch(sent) else it.header["added_at"]


def get(root: Path, cid: str) -> fmt.Item:
    it = read(context_dir(root) / f"{cid}.md") if valid_id(cid) else None
    if it is None:
        raise Refused(f"No context item {cid}. See them: orch context list")
    return it


def files_of(root: Path, cid: str) -> list[dict]:
    """The item's own files: name and size, in name order."""
    d = context_dir(root) / cid
    if not d.is_dir() or d.is_symlink():
        return []
    out = []
    for p in sorted(d.iterdir()):
        if p.is_file() and not p.is_symlink() and not p.name.startswith("."):
            out.append({"name": p.name, "size": p.stat().st_size, "path": str(p)})
    return out


def public(root: Path, it: fmt.Item) -> dict:
    """The item header as `orch context list/show --json` returns it (item.schema.json), lists always present."""
    h = dict(it.header)
    for k in fmt.LISTS:
        h[k] = list(h.get(k) or [])
    return h


# ---------- writing


def _guard_dir(root: Path) -> Path:
    d = context_dir(root)
    for p in (root / ".orch", root / ".orch" / "addons", d):
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            raise Refused(
                f"{p} is a link or not a folder; orch will not write there. Make it a plain folder."
            )
    d.mkdir(parents=True, exist_ok=True)
    return d


def _atomic_write(path: Path, data: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def locked(root: Path, wait: float = 10.0):
    """One write at a time (O_EXCL file, any OS), so two adds of the same mail store it once."""
    lock = _guard_dir(root) / LOCK
    end = time.monotonic() + wait
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):  # PermissionError: Windows, lock being deleted right now
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > LOCK_STALE:
                    lock.unlink()
                    continue
            if time.monotonic() > end:
                raise Refused(
                    "Another context item is being saved right now. Try again in a moment."
                ) from None
            time.sleep(0.02)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            lock.unlink()


def save(root: Path, it: fmt.Item) -> None:
    _atomic_write(_guard_dir(root) / f"{it.header['id']}.md", fmt.write(it))


def new_id(root: Path) -> str:
    d = context_dir(root)
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    for _ in range(200):
        cid = "cx_" + "".join(secrets.choice(alphabet) for _ in range(10))
        if not (d / f"{cid}.md").exists() and not (d / cid).exists():
            return cid
    raise Refused("Could not find a free item id. Try again.")


def file_name(name: str, taken: set[str]) -> str:
    """A file's own name, kept as sent except characters no OS allows; a taken name gets " (2)", " (3)"."""
    name = _BAD_NAME.sub("_", name).strip().strip(".") or "file"
    stem, dot, ext = name.rpartition(".")
    if not stem:
        stem, dot, ext = name, "", ""
    out, n = name, 2
    while out.lower() in taken:
        out = f"{stem} ({n}){dot}{ext}"
        n += 1
    taken.add(out.lower())
    return out


def check_files(paths: list[Path]) -> list[Path]:
    if len(paths) > MAX_FILES:
        raise Refused(f"An item holds at most {MAX_FILES} files ({len(paths)} given). Add fewer files.")
    for p in paths:
        if not p.is_file():
            raise Refused(f"No file {p}. Check the path and try again.")
        if p.stat().st_size > FILE_MAX:
            raise Refused(f"{p.name} is over 25 MB. Add a smaller file or a link to it in the text.")
    return paths


def find_source(items: list[fmt.Item], source: str | None, source_id: str | None) -> fmt.Item | None:
    if not source or not source_id:
        return None
    for it in items:
        if it.header.get("source") == source and it.header.get("source_id") == source_id:
            return it
    return None


def add(root: Path, header: dict, text: str, files: list[Path]) -> tuple[fmt.Item, bool]:
    """Store a new item (header already checked by the caller). Same source + source_id -> the stored one."""
    if len(text.encode("utf-8")) > fmt.TEXT_MAX:
        raise Refused("The text is over 256 KB. Add it as a file instead (--file).")
    check_files(files)
    with locked(root):
        same = find_source(load(root)["items"], header.get("source"), header.get("source_id"))
        if same is not None:
            return same, False
        cid = new_id(root)
        it = fmt.Item({"id": cid, **header}, {}, text)
        if files:
            d = _guard_dir(root) / cid
            d.mkdir()
            taken: set[str] = set()
            for p in files:
                shutil.copyfile(p, d / file_name(p.name, taken))
        save(root, it)
        return it, True


def update(root: Path, cid: str, change) -> fmt.Item:
    """Read, change (a function on the Item), write: under the lock, so two clicks never lose one."""
    with locked(root):
        it = get(root, cid)
        change(it)
        save(root, it)
        return it


def link(it: fmt.Item, tids: list[str]) -> list[str]:
    """Add ticket ids to `tickets` (and take them out of `proposed`); returns the ids that are new."""
    have = list(it.header.get("tickets") or [])
    new = [t for t in dict.fromkeys(tids) if t not in have]
    if len(have) + len(new) > MAX_TICKETS:
        raise Refused(f"An item links at most {MAX_TICKETS} tickets. Remove a link first.")
    it.header["tickets"] = have + new
    it.header["proposed"] = [t for t in it.header.get("proposed") or [] if t not in tids]
    return new


def unlink(it: fmt.Item, tids: list[str]) -> list[str]:
    have = list(it.header.get("tickets") or [])
    gone = [t for t in have if t in tids]
    it.header["tickets"] = [t for t in have if t not in tids]
    it.header["proposed"] = [t for t in it.header.get("proposed") or [] if t not in tids]
    return gone


def propose(it: fmt.Item, tids: list[str]) -> list[str]:
    have, linked = list(it.header.get("proposed") or []), it.header.get("tickets") or []
    new = [t for t in dict.fromkeys(tids) if t not in have and t not in linked]
    if len(have) + len(new) > MAX_PROPOSED:
        raise Refused(
            f"An item holds at most {MAX_PROPOSED} proposed tickets. A person decides on them first."
        )
    it.header["proposed"] = have + new
    return new


def decide(it: fmt.Item, choice: str, by: str) -> None:
    it.header["choice"], it.header["choice_by"], it.header["choice_at"] = choice, by, now()


def words_match(it: fmt.Item, words: list[str]) -> bool:
    """Every word is somewhere in the title, sender, source, kind or text (case does not matter)."""
    h = it.header
    hay = (
        " ".join(str(h.get(k) or "") for k in ("title", "from", "source", "kind", "via_name")) + " " + it.text
    )
    hay = hay.casefold()
    return all(w.casefold() in hay for w in words)
