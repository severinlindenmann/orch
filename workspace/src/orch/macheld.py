"""What came from This Mac stays on the workspace (message-standard.md §13.1, ORCH-4452).

Personal's This Mac part writes every file it got from the person's Mac (a screenshot, a file, text it read)
onto the helper's ticket and notes the SHA-256 of its bytes here. Every file orch sends through the relay
passes `relay.scan_blob`, which asks `refuse_if_held`: a file with the same bytes (also a copy of it under
another name, such as a proof file) is refused, so it never reaches the phone, a chat, a feed item or another
workspace. The phone lists the file as on the computer only. A problem report checks each of its files the
same way (relay_problems.scan). Known limit: text a helper quotes from such a file in its conversation is not
held; it leaves only in a problem report the person sends with its content.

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


def _load(root: Path) -> dict:
    try:
        d = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str) and len(k) == 64} if isinstance(d, dict) else {}


def add(root: Path, data: bytes, name: str = "") -> str:
    """Note `data` as from This Mac; returns its SHA-256 hex."""
    h = hashlib.sha256(bytes(data)).hexdigest()
    p = _path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    from orch import procs

    with procs.file_lock(p.parent / ".mac-held.lock", wait=60):  # two answers at once must not lose a hash
        d = _load(root)
        d[h] = {"at": int(time.time()), "name": str(name)[:120]}
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=p.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return h


def held(root: Path | None, data: bytes) -> bool:
    if root is None:
        return False
    d = _load(Path(root))
    return bool(d) and hashlib.sha256(bytes(data)).hexdigest() in d


def refuse_if_held(root: Path | None, data: bytes) -> None:
    if held(root, data):
        e = Refused(KEPT_TEXT)
        e.mac_held = True
        raise e
