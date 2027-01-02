"""The kinds of Review card in four families (owner's pick R3 B, 25 Nov 2026), and the order the Review
list shows them in (R2 A: what holds up work first, then by what the person does).

orch picks the kind from what a card carries; a helper never names it (R5 A). The names are plain words
that fit any work (taxes, a campaign, a trip, code): a person in marketing reads the list a developer reads.

Families and kinds (`card_kind` on every `orch review list` item, additive):

- answer (you decide): question, choice
- look (you judge a result): result (a finished ticket), ideas (ideas to sort), before_after, pictures,
  document, changed_words, numbers, test_results
- click (only you may press it): put_live, run_it
- help (the work needs you in person): try_yourself, stuck

Lanes (the list's groups, in this order): holds_up (every answer and every stuck card: work waits on it now),
click ("Put it live"), help ("Try it yourself", with Run it),
look, and proposed (in Reviewer mode "propose": what the Reviewer checked and proposes).
"""

from __future__ import annotations

import re

from orch.errors import Refused

FAMILIES = {
    "answer": "Decide",
    "look": "Look at the result",
    "click": "Only you can press it",
    "help": "Needs you in person",
}
KINDS = {  # kind -> (family, the name on the card)
    "question": ("answer", "Question"),
    "choice": ("answer", "Choice"),
    "before_after": ("look", "Before and after"),
    "pictures": ("look", "Pictures"),
    "document": ("look", "Document"),
    "result": ("look", "Result"),  # a finished ticket to check (owner, ORCH-4896)
    "ideas": ("look", "Ideas"),  # an ideas question to sort (owner, ORCH-4896)
    "changed_words": ("look", "Changed words"),
    "numbers": ("look", "Numbers"),
    "test_results": ("look", "Test results"),
    "put_live": ("click", "Put it live"),
    "run_it": ("click", "Run it"),
    "try_yourself": ("help", "Try it yourself"),
    "stuck": ("help", "Blocked"),  # owner, ORCH-2626
}
# lane -> the group's heading, in the order the list shows them (the approved draft r2-a, ORCH-2316)
LANES = {
    "holds_up": "Holds up work now",
    "click": "Put it live",
    "help": "Try it yourself",
    "look": FAMILIES["look"],
    "proposed": "Checked by the Reviewer",
}
LANE_ORDER = tuple(LANES)
_PICTURE_FILES = ("img", "page")
# What only a person's hands can try (`orch ask --try STEP`, ORCH-7039): the steps, and these two answers
TRY_OK, TRY_NO = "It works", "It does not work"
_STUCK_QUESTION_KINDS = ("automation:failure",)


def _of_preview(pv) -> str | None:
    """The kind a card's preview shows, or None when it shows nothing a person looks at."""
    if not isinstance(pv, dict):
        return None
    t = pv.get("type")
    if t == "compare":  # old and new wording is Changed words; a picture on either side is Before and after
        sides = [pv.get(k) for k in ("before", "after")]
        pics = any(isinstance(x, dict) and x.get("type") in _PICTURE_FILES for x in sides)
        return "before_after" if pics else "changed_words"
    if t in ("img", "page"):
        return "pictures"
    if t == "table":
        return "numbers"
    if t == "options":
        opts = pv.get("options") or []
        pics = pv.get("before") or any(isinstance(o, dict) and o.get("preview") for o in opts)
        return "choice" if pics else "question"
    if t == "doc":
        if pv.get("chart"):
            return "numbers"
        if pv.get("diff"):
            return "changed_words"
        if pv.get("status") or pv.get("flow"):
            return "test_results"
        return "document"
    return None


def _of_files(files) -> str | None:
    kinds = [f.get("type") for f in files or [] if isinstance(f, dict)]
    if any(k in _PICTURE_FILES for k in kinds):
        return "pictures"
    return "document" if kinds else None


def is_try(card) -> bool:
    """The card `orch ask --try` builds: steps to do by hand, answered It works or It does not work."""
    pv = card.get("preview") if isinstance(card, dict) else None
    return (
        isinstance(pv, dict)
        and card.get("kind") == "draft"
        and card.get("ok_label") == TRY_OK
        and pv.get("type") == "doc"
        and bool(pv.get("steps"))
    )


def kind_of(card, *, question_kind: str | None = None, merge: bool = False, ideas: bool = False) -> str:
    """The card's kind (one of KINDS). card: the stored or shown card; question_kind: the question's own kind
    (`orch ask --kind`); merge: the question carries a merge (a release only the person may make); ideas: it
    is a list of ideas to sort (`orch ask --idea`)."""
    card = card if isinstance(card, dict) else {}
    k = card.get("kind")
    if k == "stuck" or question_kind in _STUCK_QUESTION_KINDS:
        return "stuck"
    if k == "link" or merge:
        return "put_live"
    if ideas:
        return "ideas"
    if is_try(card):
        return "try_yourself"
    if k == "run":
        run = card.get("run") if isinstance(card.get("run"), dict) else {}
        return "run_it" if run.get("class") == "orch" else "try_yourself"
    if k == "choice":
        return (
            _of_preview(card.get("preview"))
            if (card.get("preview") or {}).get("type") == "options"
            else "choice"
        )
    if k == "check":
        got = _of_files(card.get("files"))
        if got:  # a finished ticket with a file is a Result, never a Document (ORCH-4896)
            return got if got == "pictures" else "result"
        pv = card.get("preview") if isinstance(card.get("preview"), dict) else {}
        return "test_results" if pv.get("chips") or pv.get("status") else "result"
    got = _of_preview(card.get("preview")) or _of_files(card.get("files"))
    if got:
        return got
    return "question" if k == "draft" and not card.get("preview") else "document"


def look(
    card,
    *,
    question_kind: str | None = None,
    merge: bool = False,
    proposed: bool = False,
    ideas: bool = False,
) -> dict:
    """{family, kind, name, lane}: what every surface shows and groups by."""
    kind = kind_of(card, question_kind=question_kind, merge=merge, ideas=ideas)
    family, name = KINDS[kind]
    # one command only you may run sits with the other things you do yourself (r3-a: "steps to try, a sign-in,
    # one command"), so the "Put it live" group holds only releases
    lane = (
        "proposed"
        if proposed
        else "holds_up"
        if family == "answer" or kind == "stuck"
        else "help"
        if kind == "run_it"
        else family
    )
    return {"family": family, "kind": kind, "name": name, "lane": lane}


def lane_rank(item: dict) -> int:
    """Where an `orch review list` item sorts (its lane's place); without a card_kind it goes first."""
    lane = (item.get("card_kind") or {}).get("lane") if isinstance(item, dict) else None
    return LANE_ORDER.index(lane) if lane in LANES else 0


# ---------------------------------------------------------------- what orch refuses to put on Review (R5 A)

QUESTION_WORDS_MAX = 40
_STATE_ONLY = re.compile(
    r"\b(?:is|are|was|has been|have been) (?:now |still |all )?"
    r"(?:paused|offline|stopped|down|done|finished|complete|ready|running|on hold)\b"
    r"|\bfor your information\b|\bfyi\b|\bno action (?:is )?needed\b|\bnothing to (?:do|decide)\b"
    r"|\bjust so you know\b|\bjust letting you know\b",
    re.I,
)


def refuse_bad_question(text: str, options: list[str], card: bool) -> None:
    """The refusals of `orch ask` (owner's pick R5 A, 25 Nov 2026), each with the next step: a question
    longer than one short sentence, and a report of a state with nothing to answer. The third, a helper's
    question without answers to pick, is ASK_NEEDS_ANSWERS below. A card brings its own answers, so only
    the length applies to it."""
    words = len((text or "").split())
    if words > QUESTION_WORDS_MAX:
        raise Refused(
            f"A question is one short sentence (at most {QUESTION_WORDS_MAX} words; this one has {words}). "
            "Put the steps or details in a step note or a file on a card, and ask in one sentence.",
            hint=""
            if card
            else 'orch ask <ticket> "<one short question>" --option "<answer>" --option "<other answer>" '
            '--recommend "<answer>" --fact "<a detail that decides it>"',
        )
    if card:
        return
    if not options and "?" not in (text or "") and _STATE_ONLY.search(text or ""):
        raise Refused(
            "This reports a state; there is nothing to answer, so it is not a question. "
            'Write it in the ticket summary: orch ticket summary <id> "<what happened>".'
        )


# ORCH-2177 (AGENTS R2.4: every question carries options and a recommended answer): a helper's plain
# question without answers to pick is refused, after every other check of the question (tickets.ask). The
# person can still answer in their own words on the card. A person's own question without answers gets
# a hint instead (ASK_HINT): the one caller in orch that cannot give options yet is an add-on's
# question to another workspace, asked by a person's click and answered in free words.
ASK_NEEDS_ANSWERS = (
    "A question needs answers to pick, so one tap answers it (the person can still write their own): "
    'orch ask <id> "<question>" --option "<answer>" --option "<other answer>" --recommend "<answer>".'
)
ASK_HINT = (
    "Hint: a question with 2 to 4 --option and a --recommend is answered in one tap"
    " on the dashboard and the phone."
)

# ORCH-3548 (seen on ORCH-3520, 3521): options explained in a file and asked as a plain question. The person
# sees only the question's text, not the file: a card shows the options beside the answers.
# ORCH-3599: German too ("in der angehängten Datei", "im Anhang"), and an answer that names a file of its own
# ("A: entwurf/plakat-optionen.md"), not only a path under artifacts/.
_IN_A_FILE = re.compile(r"\b(attached|in the|see the) (file|document)\b|\bartifacts/", re.I)
_IN_A_FILE_DE = re.compile(
    r"\b(angehängten|beigefügten|beiliegenden|in der|im|siehe( die| das)?) (Datei|Dokument)\b|\bim Anhang\b",
    re.I,
)
_FILE_NAMED = re.compile(
    r"(?<![\w@/.:])[\w.-]+(/[\w.-]+)*\.(md|txt|pdf|html?|png|jpe?g|webp|gif|docx|pptx|xlsx)\b", re.I
)
_OPTIONS_WORD = re.compile(r"\b(options?|optionen|varianten?|vorschläge?|entwürfe?)\b", re.I)
FILE_OPTIONS_HINT = (
    "Hint: the options sit in a file, and a plain question shows only its text. Put them on a card the "
    'person sees: orch ask <id> "<question>" --choose "<title>" --option "A=<name>:artifacts/<file>" '
    '--option "B=<name>:artifacts/<file>" --suggest A --then "<what you do after the pick>" '
    '(or --plan "<title>" --file artifacts/<file> for one plan), then take this question back.'
)


def options_in_file(text: str, options: list[str]) -> bool:
    """A plain question whose answers point at a file, or whose text speaks of options in a file
    (FILE_OPTIONS_HINT). A question about a file itself ("fix the typo in the file?") is not one."""
    if any(_IN_A_FILE.search(o or "") for o in options):
        return True
    # German words or an answer naming a file of its own count only where the question or an answer speaks of
    # options ("Optionen A und B", "entwurf/plakat-optionen.md"): "docs/a.md or docs/b.md?" are the choices
    if not _OPTIONS_WORD.search(" ".join([text or "", *(o or "" for o in options)])):
        return False
    if any(_IN_A_FILE_DE.search(o or "") or _FILE_NAMED.search(o or "") for o in options):
        return True
    return bool(
        (_IN_A_FILE.search(text or "") or _IN_A_FILE_DE.search(text or ""))
        and _OPTIONS_WORD.search(text or "")
    )
