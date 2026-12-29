"""What came from This Mac stays on the workspace (mac.md §2.1, ORCH-4452).

Personal's This Mac part writes every file it got from the person's Mac (a screenshot, a file, text it read)
onto the helper's ticket and notes the SHA-256 of its bytes here. Every file orch sends through the relay
passes `relay.scan_blob`, which asks `refuse_if_held`: a file with the same bytes (also a copy of it under
another name, such as a proof file) is refused, so it never reaches the phone, a chat, a feed item or another
workspace. The phone lists the file as on the computer only. A problem report checks each of its files the
same way (relay_problems.scan). `orch publish` (a file, each file of a folder or an app), the sync add-on and
`orch services share` ask too: a held file is never shared by link and never pushed to the sync remote.

A command that copies the WORDS of a file into a ticket, a card or Chat asks before it uses them: those words
go to the phone and the sync remote as part of the ticket, where no check can know them again. Every such
place is in the table of mac.md §2.1; a new one asks here on the bytes as they are on disk, before anything is
cut, decoded or changed.

Known limits (mac.md §2.1): the hold is by exact bytes, so a changed copy (another format, a crop, a zip, text
copied into a new file) is not held; and text a helper quotes from such a file in its conversation is not
held, it leaves only in a problem report the person sends with its content.

Only hashes are kept (`.orch/local/mac-held.json`, never synced). None is ever dropped: a dropped hash would
make that file sendable again (64 bytes a file).
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from orch.errors import Refused

KEPT_TEXT = (
    "This file came from your Mac, so orch keeps it on the workspace and never sends it through the relay. "
    "Open it on the dashboard."
)


def _path(root: Path) -> Path:
    return root / ".orch" / "local" / "mac-held.json"


UNREADABLE_TEXT = (
    "orch cannot read its list of files from your Mac (.orch/local/mac-held.json), so it sends no file until "
    "the list is readable again."
)


# an empty file says nothing: with its hash on the list every empty file here (an __init__.py) would be held
EMPTY = hashlib.sha256(b"").hexdigest()


class _Unreadable(Exception):
    pass


def _load(root: Path) -> dict:
    """The held hashes. A missing list is empty; a list that is there but cannot be read raises _Unreadable,
    so every check fails closed (security review ORCH-4659 L3) instead of letting every held file out."""
    p = _path(root)
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise _Unreadable() from None
    try:
        d = json.loads(raw)
    except ValueError:
        raise _Unreadable() from None
    if not isinstance(d, dict):
        raise _Unreadable()
    return {k: v for k, v in d.items() if isinstance(k, str) and len(k) == 64 and k != EMPTY}


def add(root: Path, data: bytes, name: str = "", whose: str = "") -> str:
    """Note `data` as from This Mac, or as from `whose` (a customer); returns its SHA-256 hex."""
    h = hashlib.sha256(bytes(data)).hexdigest()
    p = _path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    from orch import procs

    with procs.file_lock(p.parent / ".mac-held.lock", wait=60):  # two answers at once must not lose a hash
        try:
            d = _load(root)
        except _Unreadable:  # never write over the old hashes: they would be sendable again
            raise Refused(UNREADABLE_TEXT) from None
        d[h] = {"at": int(time.time()), "name": str(name)[:120]}
        if whose:
            d[h]["whose"] = str(whose)[:60]
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=p.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return h


def hashes(root: Path) -> frozenset[str] | None:
    """The held SHA-256 hex digests, or None while the list cannot be read (then hold everything). For a
    caller that checks many files at once (sync): one read of the list, and no file read when it is empty."""
    try:
        return frozenset(_load(Path(root)))
    except _Unreadable:
        return None


def _kept_text(entry: object) -> str:
    whose = entry.get("whose") if isinstance(entry, dict) else None
    return KEPT_TEXT.replace("your Mac", str(whose)) if whose else KEPT_TEXT


def whose(root: Path, data: bytes) -> str:
    """Where this held file came from, for a sentence: "your Mac", or the customer's name (ORCH-6609)."""
    try:
        entry = _load(Path(root)).get(digest(data))
    except _Unreadable:
        entry = None
    return str(entry.get("whose") or "your Mac") if isinstance(entry, dict) else "your Mac"


def digest(data: bytes) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()


def held(root: Path | None, data: bytes) -> bool:
    """True for a file from This Mac, and for every file while the list cannot be read (fail closed)."""
    if root is None:
        return False
    try:
        d = _load(Path(root))
    except _Unreadable:
        return True
    return bool(d) and hashlib.sha256(bytes(data)).hexdigest() in d


def file_held(root: Path | None, path: Path) -> bool:
    """held() for a file on disk that is read only in part, or by another program: hashed piece by piece, and
    not read at all while nothing came from the Mac. A file that cannot be read counts as held."""
    if root is None:
        return False
    got = hashes(Path(root))
    if not got:
        return got is None
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while piece := f.read(1024 * 1024):
                h.update(piece)
    except OSError:
        return True
    return h.hexdigest() in got


def refuse_if_held(root: Path | None, data: bytes, name: str = "") -> None:
    if root is None:
        return
    try:
        d = _load(Path(root))
    except _Unreadable:
        e = Refused(UNREADABLE_TEXT)
        e.mac_held = True
        raise e from None
    if d and (entry := d.get(hashlib.sha256(bytes(data)).hexdigest())) is not None:
        e = Refused(f"{name}: {_kept_text(entry)}" if name else _kept_text(entry))
        e.mac_held = True
        raise e


def refuse_any(root: Path | None, named: list[tuple[str, bytes]]) -> None:
    """refuse_if_held for many files (a shared folder) with one read of the list."""
    if root is None or not named:
        return
    got = hashes(Path(root))
    if got is None:
        e = Refused(UNREADABLE_TEXT)
        e.mac_held = True
        raise e
    for name, data in named:
        if got and digest(data) in got:
            e = Refused(f"{name}: {KEPT_TEXT}")
            e.mac_held = True
            raise e
