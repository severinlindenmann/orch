"""What a new ticket can be offered (ORCH-6421): the `[[offer]]` entries of the add-ons that are on here,
the workspace's own skills and five ways of working. Contract: contracts/addon-manifest.md, section
"Offers for a new ticket".

An offer is data, read from the manifest; no add-on code runs. An add-on that is off is never listed or named
(R1.1), and the core knows no offer of an add-on by name (R1.2).
"""

from __future__ import annotations

import re
from pathlib import Path

ID_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")
MAX = 6  # of one add-on
SKILLS_MAX = 20  # a workspace can have a hundred: the call stays small
KEYS = frozenset("id name say when not_when examples words tell yes holds".split())
NEEDED = ("id", "name", "say", "when", "examples", "tell")
LIMITS = {"name": 40, "say": 120, "when": 200, "not_when": 200, "tell": 300, "yes": 120}

# Ways of working: the core's own, always there
WAYS: tuple[dict, ...] = (
    {
        "id": "way.talk",
        "name": "Talk it through first",
        "say": "Your helper asks you a few questions in the ticket's chat before it begins.",
        "when": "The person wants to talk, think it over, be asked questions or be interviewed first.",
        "not_when": "They only ask for a result, or a detail is missing. A question to somebody else.",
        "words": [
            "talk it through",
            "ask me questions",
            "interview me",
            "let's discuss",
            "frag mich",
            "lass uns besprechen",
        ],
        "tell": (
            "Before the work, talk it through with the person on this ticket: one short question at a time "
            "(orch ask), at most five. Then say what you will do and begin."
        ),
    },
    {
        "id": "way.versions",
        "name": "Pick from several versions",
        "say": "You get a few different ones and pick.",
        "when": "The person asks for versions, drafts or ideas to pick from, or a look is to be designed.",
        "not_when": "A bug, a question, or work with one right result.",
        "words": ["several versions", "variants", "a few drafts", "mehrere varianten", "mehrere entwürfe"],
        "tell": "Make several versions and let the person pick with a card (orch ask --choose).",
    },
    {
        "id": "way.table",
        "name": "Compare in a table",
        "say": "Puts the choices side by side.",
        "when": "Several things of one kind are to be compared or found: places, offers, tools, prices.",
        "not_when": "There is only one thing, or nothing to compare.",
        "words": ["compare", "comparison", "vergleiche", "vergleich"],
        "tell": "Show the comparison as one table, side by side.",
    },
    {
        "id": "way.second-look",
        "name": "A second helper checks it",
        "say": "Another helper looks for mistakes before you see it.",
        "when": "The person asks for a check, a challenge or a second opinion.",
        "not_when": "The person did not ask for one.",
        "words": ["second opinion", "double-check", "challenge it", "zweite meinung", "gegenprüfen"],
        "tell": "Have a second helper look for mistakes before you finish, and say what it found.",
    },
    {
        "id": "way.languages",
        "name": "More languages",
        "say": "Also writes it in other languages.",
        "when": "The person names more than one language or asks for a translation.",
        "not_when": "Only one language is meant, also when the person writes in that language.",
        "words": ["translate", "multi language", "übersetze", "mehrsprachig"],
        "tell": "Write it in every language the person named.",
    },
)


def _text_ok(v, limit: int) -> bool:
    return (
        isinstance(v, str)
        and 0 < len(v.strip())
        and len(v) <= limit
        and v.isprintable()
        and not set("<>") & set(v)
    )


def _command_ok(v) -> bool:
    return (
        isinstance(v, str)
        and re.fullmatch(r"[a-z][a-z0-9-]{0,30}( [a-z][a-z0-9-]{0,30}){0,2}", v) is not None
    )


def problem(rows) -> str | None:
    """What is wrong with a manifest's `[[offer]]` entries in one line, or None."""
    if not isinstance(rows, list) or len(rows) > MAX:
        return f"a manifest has at most {MAX} [[offer]] entries"
    seen = set()
    for r in rows:
        if not isinstance(r, dict) or set(r) - KEYS or any(k not in r for k in NEEDED):
            return "an [[offer]] needs id, name, say, when, examples and tell"
        if not isinstance(r["id"], str) or not ID_RE.fullmatch(r["id"]) or r["id"] in seen:
            return "an [[offer]] id is one short word, each only once"
        seen.add(r["id"])
        for k, n in LIMITS.items():
            if k in r and not _text_ok(r[k], n):
                return f"[[offer]] {r['id']}: {k} is one plain line of at most {n} characters"
        ex, words, holds = r["examples"], r.get("words", []), r.get("holds", [])
        if not isinstance(ex, list) or len(ex) != 2 or not all(_text_ok(x, 160) for x in ex):
            return f"[[offer]] {r['id']}: examples are two requests as a person writes them"
        if not isinstance(words, list) or len(words) > 24 or not all(_text_ok(x, 40) for x in words):
            return f"[[offer]] {r['id']}: words are at most 24 short texts"
        if not isinstance(holds, list) or len(holds) > 12 or not all(map(_command_ok, holds)):
            return f'[[offer]] {r["id"]}: holds are at most 12 commands after orch <name>, such as "send"'
        if holds and "yes" not in r:
            return f"[[offer]] {r['id']}: holds needs yes, the line that says what waits for the person"
    return None


def of_addons(root: Path) -> list[dict]:
    from orch import addons

    out = []
    for name, m in sorted(addons.active_manifests(root).items()):
        for r in m.get("offer") or []:
            out.append({**r, "id": f"{name}.{r['id']}", "from": name})
    return out


def of_skills(root: Path, text: str = "") -> list[dict]:
    """The workspace's own skills. An add-on's skill is spoken for by its offers, orch's own are how helpers
    work. With more than SKILLS_MAX, those that share a word with the request come first."""
    from orch import skillmeta

    out = []
    for s in skillmeta.list_skills(root):
        desc = " ".join(str((s.get("header") or {}).get("description") or "").split())
        if s.get("source") != "workspace" or not desc or not ID_RE.fullmatch(s["name"][:32]):
            continue
        out.append(
            {
                "id": f"skill.{s['name']}",
                "from": "skill",
                "name": re.sub(r"[-_]+", " ", s["name"]).strip().capitalize()[:40],
                "say": f"Uses this workspace's skill {s['name']}."[:120],
                "when": re.sub(r"[<>]", "", desc)[:200],
                "tell": f"Use the skill {s['name']}.",
            }
        )
    want = {w for w in re.findall(r"\w{4,}", text.casefold())}
    out.sort(key=lambda o: -len(want & set(re.findall(r"\w{4,}", (o["name"] + " " + o["when"]).casefold()))))
    return out[:SKILLS_MAX]


def available(root: Path, text: str = "") -> list[dict]:
    """Everything this workspace can offer a new ticket now: add-ons that are on, ways of working, skills."""
    return [*of_addons(root), *({**w, "from": "way"} for w in WAYS), *of_skills(root, text)]
