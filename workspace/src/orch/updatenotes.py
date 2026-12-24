"""Update notes (ORCH-4446): changes a person should check before they update, because something they set up
may work differently, each with the command that keeps the old way.

`update_notes.json` holds them, newest first: {"id", "ticket", "text"}. A pull request that changes how the
dashboard listens (address, port, the meaning of listen, listen_all or listen_url), or what another setting
means, adds one. They lead "What changed" before an update and are printed after it. The list of merged
titles cannot do this: it shows five of many.

Which ones are new is a comparison of ids: the newest release's file against this install's own, so it also
works over many releases at once."""

from __future__ import annotations

import base64
import json
from pathlib import Path

FILE = Path(__file__).with_name("update_notes.json")
IN_REPO = "workspace/src/orch/update_notes.json"
HEADING = "Check after this update:"
MAX_CHARS = 400
MAX_NOTES = 10


def _rows(text: str | bytes) -> list[dict]:
    from orch.services import _printable

    try:
        data = json.loads(text)
    except ValueError:
        return []
    return [
        {"id": r["id"], "text": _printable(r["text"], MAX_CHARS)}
        for r in (data if isinstance(data, list) else [])
        if isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("text"), str)
    ]


def shipped() -> list[dict]:
    """The notes of the orch that runs now."""
    try:
        return _rows(FILE.read_text(encoding="utf-8"))
    except OSError:
        return []


def ids() -> list[str]:
    return [r["id"] for r in shipped()]


def _new(rows: list[dict], known) -> list[str]:
    have = set(known) if isinstance(known, list) and all(isinstance(k, str) for k in known) else set()
    return [r["text"] for r in rows if r["id"] not in have][:MAX_NOTES]


def arrived(before) -> list[str]:
    """After an update: the notes the orch before it did not have. An orch from before this file recorded
    none: all of them are new to it."""
    return _new(shipped(), before)


def coming(sha: str) -> list[str]:
    """Before an update: the notes at commit `sha` of the install source this orch does not have. Best effort:
    no answer gives none (they are printed after the update)."""
    try:
        return _new(_at(sha), ids())
    except Exception:  # noqa: BLE001 - no network, rate limit, odd answer
        return []


def _at(sha: str) -> list[dict]:
    from orch import addons, ghlook, safegit

    source = addons.repo()
    folder = addons.file_repo(source) or (Path(source) if addons._is_local(source) else None)
    if folder is not None:
        args = ["show", f"{sha}:{IN_REPO}"]
        rc, out, _ = safegit.run(args, folder, 10, read_only=True, filters=True, root=folder)
        return _rows(out) if rc == 0 else []
    api = addons._github_api()
    if not api:
        return []
    key = f"notes:{source}:{sha}"
    kept = ghlook.fixed_get(key)  # the file at a commit never changes
    if isinstance(kept, str):
        return _rows(kept)
    data = ghlook.api_json(f"{api}/contents/{IN_REPO}?ref={sha}")
    text = base64.b64decode(data["content"]).decode("utf-8")
    ghlook.fixed_put(key, text)
    return _rows(text)
