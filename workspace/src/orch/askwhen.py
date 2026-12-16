"""When helpers ask you (ORCH-4150): the list helpers read before they ask a person, `.orch/ask-when.md`.

The orch skill tells helpers to read this file when it exists; its list then replaces the default one.
Settings shows it and lets a person edit it line by line: one bullet ("- ") per rule. Any other text in the
file (a heading, a paragraph a person wrote) is kept as it is; the bullets are replaced in place. The file is
written only when the list changed. "Back to orch's default list" keeps a copy of the person's list
(`ask-when.md.bak`) and removes the file, so helpers read the default list again. Only a person changes it
(a helper may propose a line as a card).
"""

from __future__ import annotations

import os
import re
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
_BULLET = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")


def path(root: Path) -> Path:
    return root / ".orch" / FILE


def _read_text(root: Path) -> str | None:
    p = path(root)
    try:
        if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_BYTES:
            return None
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def read(root: Path) -> dict:
    """{"lines": [...], "own": True when the workspace has its own list, "other": True when the file holds
    text besides the list (kept on save)}. Without a file: orch's default list."""
    text = _read_text(root)
    if text is None:
        return {"lines": list(DEFAULT), "own": False, "other": False}
    lines, other = [], False
    for ln in text.splitlines():
        m = _BULLET.match(ln)
        if m:
            lines.append(m.group(1))
        elif ln.strip():
            other = True
    return {"lines": lines, "own": True, "other": other}


def clean(lines: list[str]) -> list[str]:
    """One plain line per rule: no line breaks or bullets of its own, no empty or repeated lines."""
    out: list[str] = []
    for ln in lines:
        t = " ".join(str(ln).split()).lstrip("-* ").strip()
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


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def save(root: Path, lines: list[str]) -> bool:
    """Write the list; the file's other text stays where it was. False when nothing changed (no write)."""
    new = clean(lines)
    now = read(root)
    if now["lines"] == new and (now["own"] or new == list(DEFAULT)):
        return False
    text = _read_text(root)
    if path(root).exists() and text is None:
        raise Refused(f"orch cannot read .orch/{FILE}; fix or remove it first.")
    bullets = [f"- {ln}" for ln in new]
    if text is None:
        body = ["# When helpers ask you", "", "Helpers ask a person before a step that is:", "", *bullets]
    else:
        body, placed = [], False
        for ln in text.splitlines():
            if _BULLET.match(ln):
                if not placed:
                    body.extend(bullets)
                    placed = True
                continue
            body.append(ln)
        if not placed:
            body.extend(["", *bullets] if body and body[-1].strip() else bullets)
    _write(path(root), "\n".join(body).rstrip("\n") + "\n")
    return True


def reset(root: Path) -> bool:
    """Back to orch's default list: the workspace's list is kept as ask-when.md.bak.
    False when there was none."""
    p = path(root)
    if not p.exists() or p.is_symlink():
        return False
    text = _read_text(root)
    if text is not None:
        _write(p.with_name(BACKUP), text)
    p.unlink()
    return True
