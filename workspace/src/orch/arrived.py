"""ORCH-5833: which waiting cards came with files from another computer. A card a person's click acts on (a
command to run, a merge, a workspace to add) then says so on Review, on its ticket and in `orch review
list`: it was not asked on this computer. Whoever brings ticket files from elsewhere calls note() before
it writes them.

The record is this computer's own (`.orch/run/arrived.json`, never copied anywhere): {"<ticket>:<question
digest>": "<question>"}. It is never part of the ticket or of a digest, so an answer is bound to what it
always was. A card changed here later has another digest and is no longer marked. No record means no mark,
nothing else changes."""

from __future__ import annotations

import contextlib
from pathlib import Path

from orch import statefile

KEEP = 1000  # cards, the newest
WORDS = "This card came from another computer. It was not asked on this one."
SHORT = "came from another computer"


def path(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "arrived.json"


def _acts(q: object) -> bool:
    """An open question whose answer does something by itself."""
    if not isinstance(q, dict) or q.get("answer") is not None:
        return False
    card = q.get("card")
    return bool(isinstance(q.get("action"), dict) and q["action"]) or (
        isinstance(card, dict) and card.get("kind") == "run"
    )


def _cards(tid: str, doc: object) -> dict[str, str]:
    from orch.tickets import question_digest

    qs = doc.get("questions") if isinstance(doc, dict) else None
    return {
        f"{tid}:{question_digest(q)}": str(q.get("id"))
        for q in (qs if isinstance(qs, list) else [])
        if _acts(q)
    }


def note(root: Path, tid: str, before: object, after: object) -> None:
    """`after` is about to replace `before` (None: no such ticket here yet) and was not made here."""
    old = _cards(tid, before)
    new = {k: v for k, v in _cards(tid, after).items() if k not in old}
    if not new:
        return
    p = path(root)
    with contextlib.suppress(OSError):  # a record that cannot be written never stops the files
        p.parent.mkdir(parents=True, exist_ok=True)
        rows = {k: v for k, v in statefile.read_json(p).items() if k not in new} | new
        statefile.write_json(p, dict(list(rows.items())[-KEEP:]))


def words(root: Path, tid: str, q: object, known: dict | None = None) -> str | None:
    """The sentence for this card, or None. known: the record when the caller already read it (read())."""
    if not _acts(q):
        return None
    from orch.tickets import question_digest

    known = read(root) if known is None else known
    return WORDS if f"{tid}:{question_digest(q)}" in known else None


def read(root: Path) -> dict:
    return statefile.read_json(path(root))
