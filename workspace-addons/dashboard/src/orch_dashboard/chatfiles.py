"""The files a helper touched, for the Chat's Files and links (ORCH-4589, the owner's pick: draft E, round 6).

The Chat lists the files the helper read, changed or made in its session (orch.session_steps knows each path) and
opens one big. A file of a ticket's own folder goes through the dashboard's file pass (/api/file); this module
serves the rest: a file of the workspace that the session of THAT ticket read or wrote, and the change of one of
its edit steps ("See change"). Read only.

The rule, every part must hold (one plain 404 for every refusal, so it says nothing about which files exist):
- the path is one a Read, Write or Edit step of the ticket's session in use named, exactly;
- it lies inside the workspace, with no link on the way (the file nor any folder above it up to the workspace);
- no part of it is hidden (starts with a dot: .orch, .git, .env, .ssh ...) and its name does not look like a key,
  a secret or a sign-in (`allowed`): the same rule decides whether a step's change is offered at all;
- its kind is on the list (plain text and code, or a picture, sound, video or PDF; no SVG);
- it is a plain file of at most MAX_TEXT (text) or MAX_MEDIA (the rest) bytes; text must read as UTF-8.
Text and every change are scrubbed by the same hider as the Chat's steps before they leave (secrets hidden on the
whole text first, then cut at a line end).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

MAX_TEXT = 512 * 1024
MAX_MEDIA = 25 * 1024 * 1024
CHANGE_LINES = 400  # lines of a change shown ("Cut here" after them)

TEXT = {
    ".md": "md",
    ".markdown": "md",
    ".txt": "text",
    ".log": "text",
    ".csv": "table",
    ".tsv": "table",
    ".json": "code",
    ".yaml": "code",
    ".yml": "code",
    ".toml": "code",
    ".html": "page",
    ".htm": "page",
    ".css": "code",
    ".js": "code",
    ".mjs": "code",
    ".cjs": "code",
    ".ts": "code",
    ".tsx": "code",
    ".jsx": "code",
    ".py": "code",
    ".rs": "code",
    ".go": "code",
    ".swift": "code",
    ".kt": "code",
    ".java": "code",
    ".rb": "code",
    ".sh": "code",
    ".sql": "code",
    ".xml": "code",
    ".c": "code",
    ".h": "code",
    ".cpp": "code",
    ".php": "code",
}
MEDIA = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}
_BARE = {
    "makefile",
    "dockerfile",
    "readme",
    "license",
    "procfile",
}  # names without a kind that are plain text
_DENY_EXT = (".pem", ".key", ".p12", ".p8", ".pfx", ".keystore", ".jks", ".tfstate", ".kdbx", ".gpg", ".asc")
_DENY_WORDS = (
    "secret",
    "credential",
    "password",
    "passwd",
    "token",
    "private",
    "kubeconfig",
    "id_rsa",
    "id_ed25519",
)
_TOOLS = ("Read", "NotebookRead", "Write", "Edit", "MultiEdit", "NotebookEdit")


def allowed(path: str) -> bool:
    """A file whose name and folders may be shown with its content: nothing hidden, nothing that looks like a key."""
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p]
    if not parts:
        return False
    for p in parts:
        low = p.lower()
        if low.startswith(".") or low in ("node_modules",):
            return False
        if any(w in low for w in _DENY_WORDS):
            return False
    low = parts[-1].lower()
    return not low.endswith(_DENY_EXT)


def kind(path: str) -> str | None:
    """'md', 'text', 'code', 'table', 'page' (text kinds), 'media' or None (not shown)."""
    name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    ext = os.path.splitext(name)[1]
    if ext in TEXT:
        return TEXT[ext]
    if ext in MEDIA:
        return "media"
    return "text" if not ext and name in _BARE else None


def shown(root: Path, path: str) -> dict:
    """How the Chat names a path the helper used: {path: relative to the workspace | the file name, outside?,
    key: a short hash of the whole path (two files of the same name stay two)}."""
    p = str(path or "")
    key = hashlib.blake2b(p.encode("utf-8", "replace"), digest_size=6).hexdigest()
    try:
        rel = Path(os.path.normpath(p)).relative_to(Path(os.path.normpath(str(root))))
        return {"path": rel.as_posix(), "key": key}
    except ValueError:
        return {"path": p.replace("\\", "/").rsplit("/", 1)[-1], "outside": True, "key": key}


def _items(root: Path, tid: str) -> list[dict]:
    from orch import session_steps

    from orch_dashboard import sessiontalk

    got = sessiontalk._read(root, tid)
    if got is None:
        return []
    cur, _ = got
    return session_steps.read(cur[0], cur[1], root=root)["items"]


def _inside(root: Path, rel: str) -> Path | None:
    """The file `rel` of the workspace when it is a plain file there with no link on the way, else None."""
    if not rel or "\x00" in rel or "\\" in rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    base = Path(os.path.realpath(root))
    f = base / rel
    p = f
    while p != base:
        if p.is_symlink():
            return None
        p = p.parent
        if base not in [p, *p.parents]:
            return None
    try:
        if not f.is_file() or not Path(os.path.realpath(f)).is_relative_to(base):
            return None
    except OSError:
        return None
    return f


NOT_FOUND = (404, b'{"found": false}', "application/json", {})


PDF_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; object-src 'self'"  # as /api/file
MEDIA_CSP = "default-src 'none'; img-src 'self'; media-src 'self'; sandbox"
PAGE_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'"


def file(root: Path, tid: str, rel: str, hide, raw: bool = False) -> tuple[int, bytes, str, dict]:
    """(code, body, content type, headers) of one workspace file the ticket's session touched (see the rule above).
    raw: a web page as itself (text/html, scrubbed), for a frame that runs no script and loads nothing (PAGE_CSP)."""
    if not isinstance(rel, str) or not 0 < len(rel) <= 1024 or not allowed(rel) or kind(rel) is None:
        return NOT_FOUND
    try:
        items = _items(root, tid)
    except Exception:  # noqa: BLE001 - an unreadable session touched nothing
        return NOT_FOUND
    want = os.path.normpath(os.path.join(os.path.realpath(root), rel))
    plain = os.path.normpath(os.path.join(str(root), rel))
    touched = any(
        it["t"] == "step"
        and it.get("tool") in _TOOLS
        and os.path.normpath(str(it.get("path") or "")) in (want, plain)
        for it in items
    )
    f = _inside(root, rel) if touched else None
    if f is None:
        return NOT_FOUND
    k = kind(rel)
    limit = MAX_MEDIA if k == "media" else MAX_TEXT
    try:
        fd = os.open(f, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:  # a hard link may point anywhere
                return NOT_FOUND
            body = fh.read(limit + 1)
    except OSError:
        return NOT_FOUND
    if k == "media":
        if len(body) > limit:
            return NOT_FOUND
        return 200, body, MEDIA[os.path.splitext(rel.lower())[1]], {}
    cut = len(body) > limit
    try:
        text = body[:limit].decode("utf-8", errors="ignore" if cut else "strict")
    except UnicodeDecodeError:
        return NOT_FOUND
    text = hide(text)
    if cut:
        text = text[: text.rfind("\n")] if "\n" in text else ""
    if raw:
        if k != "page":
            return NOT_FOUND
        return 200, text.encode(), "text/html; charset=utf-8", {}
    data = {"found": True, "name": rel.rsplit("/", 1)[-1], "kind": k, "text": text, "cut": cut}
    return 200, json.dumps(data).encode(), "application/json", {}


def change(root: Path, tid: str, step: str, hide) -> tuple[int, bytes, str, dict]:
    """(code, body, content type, headers) of what one edit step of the ticket's session changed, scrubbed."""
    if not isinstance(step, str) or not 0 < len(step) <= 64:
        return NOT_FOUND
    try:
        items = _items(root, tid)
    except Exception:  # noqa: BLE001 - as file
        return NOT_FOUND
    s = next((it for it in items if it["t"] == "step" and it.get("id") == step), None)
    where = shown(root, str(s.get("path") or "")) if s is not None else {}
    # the same rule as a file: inside the workspace, every part of its path allowed
    if s is None or not s.get("change") or where.get("outside") or not allowed(where.get("path", "")):
        return NOT_FOUND
    lines = hide(str(s["change"])).split("\n")
    cut = len(lines) > CHANGE_LINES
    data = {
        "found": True,
        "name": shown(root, str(s.get("path") or ""))["path"],
        "text": "\n".join(lines[:CHANGE_LINES]),
        "cut": cut,
    }
    return 200, json.dumps(data).encode(), "application/json", {}
