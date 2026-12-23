"""The text limits a helper meets, named next to their command (ORCH-3557).

Helpers learned these limits only by hitting their refusals (124 refusals in 7 days, ORCH-3543). ONE table,
keyed by the command path like `helptext.EXAMPLES`: every line is built from the constant the refusal itself
checks, shows under "Limits:" in that command's `--help`, and stands word for word in the shipped orch skill
(SKILL.md or one of its topics/ pages) next to the command (tests/test_limits.py keeps all three in step and
probes each limit at its edge).
"""

from __future__ import annotations

import textwrap

from orch import cardkinds, msgsummary, tickets

LIMITS: dict[str, tuple[str, ...]] = {
    "ask": (
        f"The question is one short sentence of at most {cardkinds.QUESTION_WORDS_MAX} words; the rest goes"
        " in --fact, --because or a card.",
        "A question has answers to pick: two or more --option, and --recommend one of them.",
        "A card (--draft, --link, --plan or --choose) needs --then; it takes --option only with --choose, and"
        ' --choose needs at least two --option "ID=Title[:file]".',
        "--before and --after go together (with --choose: --before alone).",
    ),
    "ticket summary": (
        "At most 200 characters, one or two plain sentences; details go in a step note or a file.",
    ),
    "ticket found": (
        f"At most {tickets.FOUND_MAX_SOURCES} sources and {tickets.FOUND_MAX_FACTS} facts. Characters at"
        f" most: name {tickets.FOUND_NAME_MAX}, link {tickets.FOUND_LINK_MAX},"
        f" lines {tickets.FOUND_LINES_MAX}, could_not_open {tickets.FOUND_WHY_MAX},"
        f" each fact {tickets.FOUND_FACT_MAX}.",
    ),
    "check done": (
        f"--summary is one line of 1 to {tickets.EVIDENCE_SUMMARY_MAX} printable characters; details go in"
        " --note.",
    ),
    "check record": (
        "--output is a plain file in this workspace or this ticket's working copy; not under .orch (so not"
        " the ticket's files folder), not in a folder or with a name starting with a dot, not named like a"
        " key, secret or token, and not a link.",
    ),
    "chat reply": (
        f"A helper's text longer than {msgsummary.MAX} characters needs --summary: one or two lines of at"
        f" most {msgsummary.MAX} characters, no table or code.",
    ),
}


# Help only: the relay is off until a person turns it on, so the orch skill never names it (R1.1).
HELP_ONLY: dict[str, tuple[str, ...]] = {"relay send": LIMITS["chat reply"]}


def block(path: str) -> str | None:
    """The "Limits:" part of a command's --help, or None when the command has no listed limit."""
    lines = LIMITS.get(path) or HELP_ONLY.get(path)
    if not lines:
        return None
    wrap = {"width": 78, "initial_indent": "  - ", "subsequent_indent": "    ", "break_long_words": False}
    return "Limits:\n" + "\n".join(textwrap.fill(line, break_on_hyphens=False, **wrap) for line in lines)
