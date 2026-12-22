"""Which lessons say the same thing, and which ones fit a ticket (ORCH-4728). Words only: no AI call.

A word that few lessons hold counts more than one that many hold. Both rules rather say "no": a lesson merged by
mistake is lost to helpers, and a lesson that does not fit only costs them reading."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

SAME = 0.5  # share of the words two lessons have in common (tried on 1,368 real lessons: every pair looked at agreed)
SAME_WORDS = 4  # and at least this many words, so two short lessons merge only when they are equal
FITS = 1.1  # a lesson below this shares only common words with the ticket
FITS_WORDS = 2
SHORT = 200  # a list shorter than this counts as this long: ten lessons on one topic still fit that topic
COMMON = 200  # a word in more lessons than this finds no candidates (it still counts in the comparison)

_WORD = re.compile(r"[^\W_][\w./-]{2,}")
_STOP = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "not",
        "that",
        "when",
        "this",
        "are",
        "use",
        "its",
        "then",
        "than",
        "only",
        "never",
        "but",
        "was",
        "has",
        "have",
        "from",
        "into",
        "out",
        "can",
        "will",
        "all",
        "any",
        "each",
        "one",
        "two",
        "after",
        "before",
        "you",
        "your",
        "they",
        "them",
        "there",
        "also",
        "just",
        "must",
        "does",
        "did",
        "see",
        "der",
        "die",
        "das",
        "und",
        "für",
        "mit",
        "nicht",
        "wenn",
        "dass",
        "ein",
        "eine",
        "ist",
        "sind",
        "den",
        "dem",
        "des",
        "auf",
        "aus",
        "bei",
        "von",
        "nur",
        "auch",
    ]
)
_NOT = re.compile(r"\b(?:not|no|never|cannot|without|nicht|keine?[mnrs]?|nie|ohne)\b|n['’]t\b", re.IGNORECASE)
_OPPOSITE = (
    ("before", "after"),
    ("always", "never"),
    ("on", "off"),
    ("enable", "disable"),
    ("allow", "refuse"),
    ("add", "remove"),
    ("start", "stop"),
    ("vor", "nach"),
    ("ein", "aus"),
)


def words(text: str) -> set[str]:
    return {w.strip("./-") for w in _WORD.findall(text.lower())} - _STOP - {""}


def _contradict(a: str, b: str, wa: set[str], wb: set[str]) -> bool:
    """One says not, or the opposite word, or each names a number the other does not: never the same lesson."""
    if bool(_NOT.search(a)) != bool(_NOT.search(b)):
        return True
    la, lb = set(re.findall(r"\w+", a.lower())), set(re.findall(r"\w+", b.lower()))
    for x, y in _OPPOSITE:
        if (x in la - lb and y in lb - la) or (y in la - lb and x in lb - la):
            return True
    na, nb = ({w for w in s if any(c.isdigit() for c in w)} for s in (wa, wb))
    return bool(na - nb) and bool(nb - na)


class Index:
    """The lessons' words, read once. `rows`: dicts with `text`, newest first."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.words = [words(r["text"]) for r in rows]
        self.where: dict[str, list[int]] = defaultdict(list)
        for i, ws in enumerate(self.words):
            for w in ws:
                self.where[w].append(i)

    def weight(self, w: str, but: int = 0) -> float:
        """1 for a word one lesson holds, near 0 for a word every lesson holds. `but`: lessons not counted."""
        n = max(SHORT, len(self.rows))
        return math.log(1 + n / max(1, len(self.where.get(w, ())) - but)) / math.log(1 + n)

    def _sum(self, ws: set[str], but: int = 0) -> float:
        return sum(self.weight(w, but) for w in ws)

    def twins(self, text: str, skip: int | None = None) -> list[int]:
        """The lessons that say nearly the same as `text` (their places in rows), the closest first."""
        mine = words(text)
        seen: Counter[int] = Counter()
        for w in mine:
            at = self.where.get(w, ())
            if len(at) <= COMMON:
                seen.update(at)
        out = []
        for i in seen:
            if i == skip:
                continue
            other = self.words[i]
            both = mine & other
            if len(both) < SAME_WORDS:
                continue
            # but=1: in a short list two equal lessons would make their own words look common
            share = self._sum(both, 1) / (self._sum(mine | other, 1) or 1)
            if share >= SAME and not _contradict(text, self.rows[i]["text"], mine, other):
                out.append((-share, i))
        return [i for _, i in sorted(out)]

    def fitting(self, text: str) -> list[int]:
        """Every lesson that fits the ticket's words, the best first."""
        asked = words(text)
        out = []
        for i in {i for w in asked for i in self.where.get(w, ())}:
            both = asked & self.words[i]
            if len(both) < FITS_WORDS:
                continue
            score = self._sum(both) / math.sqrt(self._sum(self.words[i]) or 1)
            if score >= FITS:
                out.append((-score, i))
        return [i for _, i in sorted(out)]
