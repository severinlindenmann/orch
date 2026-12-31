"""What happened to the lessons: one line per event in .orch/addons/lessons/log.jsonl, only ever added to
(ORCH-4728). Counts come from here, so a lesson's own file changes only when its text does, and two helpers at once
never overwrite each other's count. A line that cannot be read is skipped; a line that cannot be written is no loss.

Kinds (`k`): fit (a ticket's start text: the ids that fitted), again (a lesson was learned once more), asked (a ticket
was asked for a lesson), sent (went to the people who build orch), refusal (a repeated refusal was reported), unsent (its report is saved here, sending it failed)."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

FILE = "log.jsonl"
ROTATE_BYTES = 2_000_000  # then one older file is kept beside it


def path(root: Path) -> Path:
    return root / ".orch" / "addons" / "lessons" / FILE


def write(root: Path, kind: str, at: str, **data) -> None:
    line = (json.dumps({"k": kind, "at": at, **data}, ensure_ascii=False) + "\n").encode("utf-8")
    p = path(root)
    with contextlib.suppress(OSError):
        if p.is_symlink() or p.parent.is_symlink():
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):  # not there yet, or Windows while a reader has it open: next time
            if p.stat().st_size > ROTATE_BYTES:
                os.replace(p, p.with_name(FILE + ".1"))
        flags = (
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        )
        fd = os.open(p, flags, 0o600)
        try:
            os.write(fd, line)  # one write: lines of two helpers never mix
        finally:
            os.close(fd)


def read(root: Path) -> list[dict]:
    out = []
    p = path(root)
    for f in (p.with_name(FILE + ".1"), p):
        try:
            lines = [] if f.is_symlink() else f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            with contextlib.suppress(ValueError):
                row = json.loads(line)
                if isinstance(row, dict) and isinstance(row.get("k"), str) and isinstance(row.get("at"), str):
                    out.append(row)
    return out


def exists(root: Path) -> bool:
    p = path(root)
    return p.is_file() or p.with_name(FILE + ".1").is_file()
