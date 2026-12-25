"""Same-worded questions of one ticket as one card (ORCH-5059, owner picked A on 23 Dec; ORCH-5197).

A program's rule, no AI call. `tag` puts `joint` on the stack items (`orch review list`) that may be
answered together; the Review page draws them as one card with a row each and one answer for all. Every
question stays its own question with its own digest, and is answered through the normal answer path.

Questions join only when all of this holds:

- same ticket, and each is a plain question with answers to pick;
- the same answers in the same order, the same suggested answer, asked by the same one, for the same task,
  with the same deadline;
- the same words. The one thing that may differ is which pull request, issue or ticket they are about: a
  pull request or issue named with # and its number ("issue 50 vouchers" is an amount) or its GitHub
  address, or a ticket key of this workspace. It is one per question. Any other number (an amount, a step,
  a version, a date) is a different question;
- the reason and the "If you wait" line are the same in the same way. Facts may differ: the row shows them.

Never joined, because one look does not cover several of them:

- drafts, pictures, before and after, documents, plans, numbers, ideas: each is looked at for itself;
- merge and put-live cards: each puts one exact version live;
- run cards, also the ones that log in: each runs its own command on this computer;
- results to look at and work that stopped: each has its own evidence or its own buttons;
- an add-on's own question (a Factory start, a Usage rule, a request from another workspace, a failed
  automation) and "won't do": the answer acts by itself, once per question;
- a question with quoted words, links or anything else the row would not show. A field this list does not know
  keeps a question alone, so a new kind of card never joins by accident.
"""

from __future__ import annotations

import hashlib
import json
import re

# the only fields a joining question may have; the ones in _SAME are equal on every one of them
_KNOWN = frozenset(
    "id text options recommended answer answered_by via asked_at asked_by sent_at person facts because "
    "if_wait check due kind".split()
)
_SAME = ("options", "recommended", "asked_by", "check", "due")
_WORDS = ("text", "because", "if_wait")
_NOUNS = {"pull": "pull request", "issue": "GitHub issue", "ticket": "ticket"}
_REF = re.compile(
    r"https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/(?P<way>pull|issues)/(?P<url>\d+)(?![\w/#?-])"
    r"|\b(?P<noun>pull request|PR|issue) ?#(?P<num>\d+)\b(?![.,]\d)"
    r"|(?<![\w-])(?P<key>[A-Z][A-Z0-9]*-\d+)(?![\w-])",
    re.I,
)
_WONT_DO = re.compile(r"\bwon['’]t do\b", re.I)
_WEIGHT = ("quick", "short", "time")  # attention groups, the lightest first


def _refs(text: str, prefix: str) -> tuple[list[str], list[tuple[str, str]]]:
    """The words around the things named in a text, and those things as (kind, name)."""
    parts, refs, at = [], [], 0
    for m in _REF.finditer(text):
        if m["key"]:
            if m["key"].rsplit("-", 1)[0] != prefix:
                continue  # SHA-256, COVID-19: words, never a ticket
            ref = ("ticket", m["key"])
        else:
            pull = (m["way"] or m["noun"]).lower() in ("pull", "pull request", "pr")
            number = m["url"] or m["num"]
            where = f" of {m['repo']}" if m["repo"] else ""
            ref = (
                "pull" if pull else "issue",
                f"{'Pull request' if pull else 'GitHub issue'} #{number}{where}",
            )
        parts.append(text[at : m.start()])
        refs.append(ref)
        at = m.end()
    return [*parts, text[at:]], refs


def _may_join(q: dict) -> bool:
    opts = q.get("options")
    return (
        {k for k, v in q.items() if v is not None} <= _KNOWN
        and q.get("kind") in (None, "plain")
        and isinstance(opts, list)
        and len(opts) > 1
        and all(isinstance(o, str) for o in opts)
        and not _WONT_DO.search(str(q.get("text") or ""))
    )


def _read(q: dict, prefix: str) -> tuple[str, dict]:
    """(what must be equal, the words read into parts) of one question."""
    words = {w: _refs(" ".join(str(q.get(w) or "").split()), prefix) for w in _WORDS}
    same = [q.get(k) for k in _SAME] + [[p, [r[0] for r in refs]] for p, refs in words.values()]
    return json.dumps(same, sort_keys=True, default=str), words


def _parts(read: list[dict]) -> list[dict] | None:
    """Per question {name, noun, words}, or None when more than one thing differs. `words` are the
    pieces around the one thing that differs (a thing every question names stays in the words)."""
    rows = []
    for w in read:
        mine, out = set(), {}
        for name, (parts, refs) in w.items():
            pieces = [parts[0]]
            for i, ref in enumerate(refs):
                if all(x[name][1][i] == ref for x in read):
                    pieces[-1] += _said(ref) + parts[i + 1]
                else:
                    mine.add(ref)
                    pieces.append(parts[i + 1])
            out[name] = pieces
        if len(mine) > 1:
            return None
        ref = next(iter(mine), None)
        rows.append({"name": ref[1] if ref else "", "noun": _NOUNS[ref[0]] if ref else "", "words": out})
    return rows


def _said(ref: tuple[str, str]) -> str:
    return ref[1][0].lower() + ref[1][1:] if ref[0] == "pull" else ref[1]


def tag(items: list[dict], tickets: dict) -> list[dict]:
    """Puts `joint` {key, name, noun, words} on the stack items that are one question asked several times,
    and gives them one attention group (the one that needs most time). `tickets` maps a ticket id to the
    ticket. The items, their order and their digests stay. Returns the same list."""
    groups: dict[tuple, list] = {}
    for it in items:
        t = tickets.get(it.get("ticket")) or {}
        if (it.get("card_kind") or {}).get("kind") != "question" or it.get("said"):
            continue
        q = next(
            (q for q in t.get("questions") or [] if isinstance(q, dict) and q.get("id") == it.get("key")),
            None,
        )
        if q is None or not _may_join(q):
            continue
        same, words = _read(q, str(t.get("key") or "").rsplit("-", 1)[0])
        groups.setdefault((it["ticket"], (it.get("waits") or {}).get("group"), same), []).append((it, words))
    for (ticket, _, same), found in groups.items():
        rows = _parts([w for _, w in found]) if len(found) > 1 else None
        if rows is None:
            continue
        key = ticket + ":" + hashlib.sha256(same.encode()).hexdigest()[:12]
        heavy = max(
            (it["attention"] for it, _ in found if it.get("attention")),
            key=lambda a: _WEIGHT.index(a["group"]),
            default=None,
        )
        for (it, _), row in zip(found, rows, strict=True):
            it["joint"] = {"key": key, **row}
            if heavy:
                it["attention"] = dict(heavy)
    return items
