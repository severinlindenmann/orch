"""When helpers ask you (ORCH-4150): the list helpers read before they ask a person, `.orch/ask-when.md`.

The orch skill tells helpers to read this file when it exists; its list then replaces the default one.
Settings shows it and lets a person edit it line by line: one bullet ("- ") per rule. Any other text in the
file (a heading, a paragraph a person wrote) is kept as it is; the bullets are replaced in place. The file is
written only when the list changed. "Back to orch's default list" keeps a copy of the person's list
(`ask-when.md.bak`) and removes the file, so helpers read the default list again. Only a person changes it
(a helper may propose a line as a card).
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import time
from pathlib import Path

from orch.errors import Refused

FILE = "ask-when.md"
BACKUP = "ask-when.md.bak"
# orch's default list (the orch skill, "When to ask"), in the words the page shows
DEFAULT = (
    "Something that cannot be undone",
    "Something that costs money",
    "Anything that touches production",
    "Deleting real data",
    "Anything people outside this workspace can see",
)
MAX_LINES = 30
MAX_LINE = 200
MAX_BYTES = 64 * 1024
# a top-level bullet (no indent): the list is the file's FIRST block of these, outside a code fence; any other
# bullet (a second list, a sub-bullet, a bullet in a fence) is the person's other text and is never touched
_BULLET = re.compile(r"^[-*]\s+(.*\S)\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _block(lines: list[str]) -> tuple[int, int] | None:
    """[start, end) of the first block of top-level bullets outside a code fence, or None."""
    fence = False
    for i, ln in enumerate(lines):
        if _FENCE.match(ln):
            fence = not fence
            continue
        if not fence and _BULLET.match(ln):
            j = i
            while j < len(lines) and _BULLET.match(lines[j]):
                j += 1
            return i, j
    return None


def path(root: Path) -> Path:
    return root / ".orch" / FILE


def _load(root: Path, name: str = FILE) -> tuple[str | None, str]:
    """(text, why it cannot be read). (None, "") only when there is no file: a file that is there but cannot
    be read is never the same as no file, for helpers read it themselves (ORCH-5451)."""
    p = root / ".orch" / name
    try:
        if p.is_symlink():
            return None, "it is a link; put a plain text file there"
        if not p.exists():
            return None, ""
        if not p.is_file():
            return None, "it is not a file; remove it"
        if p.stat().st_size > MAX_BYTES:
            return None, f"it is over {MAX_BYTES // 1024} KB; make it shorter"
        # utf-8-sig: Notepad's byte order mark is not part of the first rule (ORCH-5150)
        return p.read_text(encoding="utf-8-sig"), ""
    except UnicodeDecodeError:
        return None, "it is not saved as UTF-8 text; save it again as UTF-8"
    except OSError:
        return None, "it cannot be opened; check who may read it"


def read(root: Path) -> dict:
    """{"lines": [...], "own": True when the workspace has its own list, "other": True when the file holds
    text besides the list (kept on save)}. Without a file: orch's default list. A file that is there but
    cannot be read: own, no lines, "unreadable" says why and what to do, "by_hand" that reset cannot help."""
    text, why = _load(root)
    if why:
        p = path(root)  # a link, a folder or a closed file: reset cannot do it either, only a person by hand
        by_hand = p.is_symlink() or not p.is_file() or not os.access(p, os.R_OK)
        return {"lines": [], "own": True, "other": True, "unreadable": why, "by_hand": by_hand}
    if text is None:
        return {"lines": list(DEFAULT), "own": False, "other": False}
    all_lines = text.splitlines()
    span = _block(all_lines)
    if span is None:
        return {"lines": [], "own": True, "other": any(ln.strip() for ln in all_lines)}
    a, b = span
    lines = [_BULLET.match(ln).group(1) for ln in all_lines[a:b]]  # type: ignore[union-attr]
    other = any(ln.strip() for ln in all_lines[:a] + all_lines[b:])
    return {"lines": lines, "own": True, "other": other}


def clean(lines: list[str]) -> list[str]:
    """One plain line per rule: no line breaks or bullets of its own, no empty or repeated lines."""
    out: list[str] = []
    for ln in lines:
        t = re.sub(r"^[-*]\s+", "", " ".join(str(ln).split())).strip()  # one bullet marker, never "**bold**"
        if not t:
            continue
        if len(t) > MAX_LINE:
            raise Refused(f"Keep each line under {MAX_LINE} characters.")
        if t not in out:
            out.append(t)
    if not out:
        raise Refused("Keep at least one line, or go back to orch's default list.")
    if len(out) > MAX_LINES:
        raise Refused(f"Use at most {MAX_LINES} lines.")
    return out


def _write(p: Path, data: str | bytes) -> None:
    """A fresh temp file in the same folder (random name, created exclusively), then renamed over the target.
    A link at the target or at .orch is refused, so the write never lands outside the workspace's .orch."""
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.parent.is_symlink() or p.is_symlink():
        raise Refused(f"orch does not write .orch/{p.name} through a link.")
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def save(root: Path, lines: list[str]) -> bool:
    """Write the list; the file's other text stays where it was. False when nothing changed (no write)."""
    from orch import linkkeys

    new = [linkkeys.for_file(root, ln) for ln in clean(lines)]  # the page shows links whole (ORCH-6867)
    now = read(root)
    if now["lines"] == new and (now["own"] or new == list(DEFAULT)):
        return False
    text, why = _load(root)
    if why:
        raise Refused(f"orch cannot read .orch/{FILE}: {why}. Nothing was saved.")
    bullets = [f"- {ln}" for ln in new]
    if text is None:
        body = ["# When helpers ask you", "", "Helpers ask a person before a step that is:", "", *bullets]
    else:
        old = text.splitlines()
        span = _block(old)
        if span is None:
            body = [*old, *([""] if old and old[-1].strip() else []), *bullets]
        else:
            body = [*old[: span[0]], *bullets, *old[span[1] :]]
    _write(path(root), "\n".join(body).rstrip("\n") + "\n")
    return True


def reset(root: Path) -> bool:
    """Back to orch's default list: the workspace's list is kept as ask-when.md.bak.
    False when there was none."""
    p = path(root)
    if not p.exists():
        return False
    if p.is_symlink() or not p.is_file():
        raise Refused(f"orch does not change .orch/{FILE} when it is a link or a folder; remove it by hand.")
    raw = p.read_bytes()  # the person's file as it is, also when it is too big or not text
    bak = p.with_name(BACKUP)
    if bak.exists():  # an earlier copy stays: this one gets the time in its name
        bak = p.with_name(f"ask-when-{time.strftime('%Y%m%d-%H%M%S')}.md.bak")
    _write(bak, raw)
    p.unlink()
    return True
