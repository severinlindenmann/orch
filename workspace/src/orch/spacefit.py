"""ORCH-4500: the space a new ticket clearly fits, found by a program (no AI call).

`orch ticket new --space auto` (the New ticket page's "Automatic") puts the ticket in the one open space whose
words match the ticket's words clearly better than every other space; when no space is clearly ahead nothing
happens (the owner: no proposal, no question). A word counts more when it is rare in the workspace and when it
stands in the space's name or goal (3x) or notes and to-dos (2x) rather than in its tickets' titles (1x). The
sum is damped by the size of the space's words, so a big space does not win only by being big. One shared word
is enough only when it is in the space's name or goal (ORCH-4837): "Order the cake" does not belong in a space
because one of its to-dos says "Order the food"."""

from __future__ import annotations

import math
import re
from pathlib import Path

from orch import spaces, tickets

AUTO = "auto"
MIN_SCORE = 3.0  # one rare word of the space's name or goal is enough
# shared words needed when none is in the name or goal: a rare word's weight grows with the workspace
MIN_WORDS = 2
LEAD = 2.0  # the best space must score at least twice the second one
WEIGHTS = {"name": 3.0, "goal": 3.0, "notes": 2.0, "todos": 2.0, "titles": 1.0}
_WORD = re.compile(r"[^\W_]{3,}", re.UNICODE)
_STOP = frozenset(
    """the and for with from that this into onto over under about after before when what which while have has
    had not but are was were will would should could can our your their its new old all any some more most
    one two out off get got make made need needs please also just than then them they you she him her his
    der die das und oder mit von für auf aus bei ein eine einer eines dem den des ist sind war nicht noch
    auch nur wie was wer wenn dann zum zur im am""".split()
)


def words(text) -> set[str]:
    return {w for w in _WORD.findall(str(text or "").lower()) if w not in _STOP and not w.isdigit()}


def _space_fields(sp: dict, members: list[dict]) -> dict[str, set[str]]:
    return {
        "name": words(sp.get("name")),
        "goal": words(sp.get("goal")),
        "notes": words(sp.get("notes")),
        "todos": words(" ".join(str(d.get("text") or "") for d in sp.get("todos") or [])),
        "titles": words(" ".join(str(t.get("title") or "") for t in members)),
    }


def fitting(root: Path, text: str) -> dict | None:
    """The open space `text` clearly fits: {"id", "name", "score", "second"}, or None."""
    want = words(text)
    if not want:
        return None
    open_spaces = spaces.list_all(root, include_finished=False)
    if not open_spaces:
        return None
    all_t = [t for t in tickets.list_all(root) if t.get("status") not in tickets.CLOSED]
    by_space: dict[str, list[dict]] = {}
    for t in all_t:
        if t.get("space"):
            by_space.setdefault(t["space"], []).append(t)
    docs = [words(t.get("title")) for t in all_t]
    fields = {sp["id"]: _space_fields(sp, by_space.get(sp["id"], [])) for sp in open_spaces}
    docs += [set().union(*f.values()) for f in fields.values()]
    n = len(docs)

    def idf(w: str) -> float:
        df = sum(1 for d in docs if w in d)
        return math.log((n + 1) / (df + 1)) + 1.0

    scored = []
    for sp in open_spaces:
        f = fields[sp["id"]]
        vocab = set().union(*f.values())
        shared = want & vocab
        if len(shared) < MIN_WORDS and not shared & (f["name"] | f["goal"]):
            scored.append((0.0, sp))
            continue
        raw = sum(idf(w) * max(WEIGHTS[k] for k, ws in f.items() if w in ws) for w in shared)
        scored.append((raw / math.sqrt(max(1.0, len(vocab) / 30.0)), sp))
    scored.sort(key=lambda x: -x[0])
    best, sp = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    if best < MIN_SCORE or best < LEAD * second:
        return None
    return {"id": sp["id"], "name": sp["name"], "score": round(best, 2), "second": round(second, 2)}
