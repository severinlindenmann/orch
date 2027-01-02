"""A ticket's questions: ask, answer, take back, discard, and the answers orch or the Reviewer gives
(ORCH-4927, moved out of tickets.py).

Callers keep saying tickets.<name>: tickets.py imports every name of this module. What another file of the
tickets owns, and what tests replace on tickets, is asked here as `tickets.<name>`. `tickets` is imported at
the bottom: tickets.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from orch import config, history, ownerpick, startnote
from orch.errors import Refused


def asked_elsewhere(q) -> bool:
    """ORCH-6913: this question was put to another workspace (`asked_of`), so it does not wait for the
    person here: not under Needs you, not in Review, not on the phones. They can still answer it on its
    ticket."""
    return isinstance(q, dict) and isinstance(q.get("asked_of"), dict)


def open_questions(ticket: dict) -> list[str]:
    """Plain questions nobody answered yet (an add-on's own questions are its business). Ideas left for later
    (ORCH-2186, `left_from`) wait for the person without holding up the ticket."""
    return [
        q["id"]
        for q in ticket.get("questions") or []
        if q.get("answer") is None and q.get("kind") in (None, "plain") and not q.get("left_from")
    ]


ANSWERED_LINE = "Answered for you by the Reviewer: "


def answer_for_owner(root: Path, tid: str, qid: str, digest: str, why: str, away: bool = False) -> dict:
    """The Reviewer answers a small, routine question for the owner with the helper's recommended option,
    only while the owner turned it on (`workflow.reviewer_answers`) and only for a plain question (no card, no
    merge, not an add-on's) that is still exactly the one the Reviewer looked at (`digest`). The history says
    who did it and why: a role acting for the owner (R4.1); the owner corrects it with a message on the
    ticket.
    away: Away mode (ORCH-425) answers a plain question or a choice or plan card at once; its own rules
    (autoreview.away_answerable, with ownerpick.refuse_auto) run again inside the write."""
    from orch import autoreview

    if away and not config.away_on(root):
        raise Refused("Away mode is off here. Turn it on on the Review page.")
    if not away and not config.reviewer_answers_on(root):
        raise Refused("The Reviewer does not answer questions here. Turn it on: orch config set "
                      "workflow.reviewer_answers on")  # fmt: skip
    line = tickets._one_line(why)

    def op(ticket):
        if ticket.get("general") is True:
            raise Refused(tickets.GENERAL_REFUSAL)
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {tickets.called(ticket)} has no question {qid}. "
                f"See its questions with: orch ticket show {tickets.called(ticket)}"
            )
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered.")
        if question_digest(q) != digest:
            raise Refused(f"{qid} changed after the Reviewer looked at it. Read it again, then answer.")
        ownerpick.refuse_card(q, person=False)  # ORCH-582: said first, in its own words
        if away:
            autoreview._away_recheck(ticket, q, root)  # noqa: SLF001 - the same rules on the fresh ticket
        elif q.get("card") is not None or q.get("action") is not None or q.get("kind") not in (None, "plain"):
            raise Refused(f"{qid} waits for the owner.")
        if q.get(autoreview.OWNER_ONLY):
            raise Refused(f"{qid} waits for the owner: only a person answers it.")
        if "said" in q:  # ORCH-2183: the quote is checked again on the fresh ticket
            from orch import cardcontext

            if cardcontext.stale(root, ticket, q) is not None:
                raise Refused(f"{qid} waits for the owner: the words it quotes changed since.")
        rec = q.get("recommended")
        if not rec or rec not in q["options"]:
            raise Refused(f"{qid} has no suggested answer.")
        answer = rec
        # Away mode, a choice card: the same decision a person's pick records
        if isinstance(q.get("card"), dict):
            from orch import review

            d = review._decision(q, review._card_of(q), "ok", rec, None)  # noqa: SLF001
            q["decision"], answer = d, review._plain_answer(q, d)  # noqa: SLF001
        q["answer"], q["answered_by"], q["via"] = answer, tickets.REVIEWER, tickets.REVIEWER_VIA
        q["answered_at"] = tickets.now()
        if "decision" in q:  # ORCH-5120: a decision has its time (`at`), as `answer` records a person's pick:
            q["at"] = q["answered_at"]  # `orch review list --answered` shows and sorts by it
        _release_wait(root, tid, ticket, qid)
        tickets.add_history(ticket, tickets.REVIEWER, f"Answered {qid}: {answer}", tickets.REVIEWER_VIA)
        said = autoreview.AUTO_ANSWERED_LINE if away else ANSWERED_LINE
        tickets.add_history(
            ticket, tickets.REVIEWER, said + f"{qid} = {answer} ({line})", tickets.REVIEWER_VIA
        )
        history.created("answers", q)
        return q

    return tickets.apply_op(root, tid, op, by=tickets.REVIEWER)[0]


def _reviewer_answer_stored(q: dict) -> bool:
    """Writer guard (ORCH-425): the stored question still holds an answer the Reviewer gave (raw bytes
    compared inside the locked write; nothing is shown)."""
    return (
        q.get("answered_by") == tickets.REVIEWER
        and q.get("answer") is not None
        and q.get("taken_back") is None
    )


def undo_reviewer_answer(root: Path, tid: str, qid: str, by: str) -> dict:
    """ORCH-425: a person undoes an answer the Reviewer or Away mode gave: the question is open again and
    marked
    as the owner's (never answered for them again). What the helper already did with the old answer stays: the
    caller tells the helper."""
    from orch import autoreview

    tickets._undo_person(by)

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {tickets.called(ticket)} has no question {qid}. "
                f"Look at the ticket again to see its questions."
            )
        if not _reviewer_answer_stored(q):
            raise Refused(f"{qid} was not answered by the Reviewer, so there is nothing to undo.")
        old = q["answer"]
        for k in ("answered_at", "decision"):
            q.pop(k, None)
        q["answer"] = q["answered_by"] = q["via"] = None
        q[autoreview.OWNER_ONLY] = True
        what = tickets._one_line(old, 80)
        tickets.add_history(ticket, by, autoreview.UNDONE_LINE + f"the Reviewer's answer on {qid} ({what}); "
                    "it waits for you again.")  # fmt: skip
        return q

    return tickets.apply_op(root, tid, op, by=by)[0]


# ORCH-4904 (owner, 22 Dec: B): orch does not ask a question of its own whose suggested answer the person
# gives nearly every time. It takes that answer itself, keeps ONE line about it (questions[].itself) and
# offers the other answer as the way back; the line is listed under Answered on Review.
ITSELF_VIA = "orch"
ITSELF_LINE = "Done by itself: "


def did_itself(
    root: Path,
    tid: str,
    line: str,
    taken: str,
    back: str,
    by: str,
    *,
    kind: str | None = None,
    action: dict | None = None,
    facts: list[str] | None = None,
    stays: bool = False,
) -> dict:
    """orch (or an add-on, `by` agent:<name>) did the suggested thing without asking: a question that is
    answered from the start, so nothing waits and nothing is sent. line: what happened, in one line;
    taken/back: the answer orch took and the one that takes it back, which only a person gives
    (take_back_itself). stays: the line is listed until itself_over, not only on its own day."""
    if not by.startswith("agent:"):
        raise Refused("Only orch itself writes a line about what it did.")
    line = " ".join(line.split())
    facts = [f for f in (" ".join(str(x or "").split()) for x in facts or []) if f]
    if not line or len(line) > 300 or len(facts) > FACTS_MAX or any(len(f) > BECAUSE_MAX for f in facts):
        raise Refused("Say what was done in one line of at most 300 characters.")
    tickets.no_secret(root, {"text": line, "facts": facts}, "question")
    entry: dict = {"text": line, "options": [taken, back], "recommended": taken, "answer": taken}
    if kind is not None:
        entry["kind"] = kind
    if action is not None:
        entry["action"] = action
    if facts:
        entry["facts"] = facts
    entry.update(asked_at=tickets.now(), asked_by=by, itself={"stays": True} if stays else {})
    return record_answered(root, tid, entry, by, ITSELF_VIA)


def itself_open(q) -> bool:
    """A line about what orch did by itself (did_itself) whose way back still works."""
    return (
        isinstance(q, dict)
        and isinstance(q.get("itself"), dict)
        and not q["itself"].get("over")
        and str(q.get("answered_by") or "").startswith("agent:")
    )


def take_back_itself(root: Path, tid: str, qid: str, by: str) -> dict:
    """The person's click on the way back (Release anyway, Undo): their answer replaces the one orch took, on
    the same question and with the same proof as any answer; the part of orch that asked acts on it."""
    tickets._undo_person(by)

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {tickets.called(ticket)} has no question {qid}. "
                f"See it with: orch ticket show {tickets.called(ticket)}"
            )
        if not itself_open(q):
            why = (q.get("itself") or {}).get("why") if isinstance(q.get("itself"), dict) else None
            why = why or (f"the answer is {q['answer']}" if q.get("answer") else None)
            raise Refused(f"{qid} cannot be changed any more" + (f": {why}." if why else "."))
        if not startnote.answer_here(root, ticket["id"], q):
            raise Refused(startnote.CHANGED)
        startnote.question_here(root, ticket["id"], q)
        q["answer"], q["answered_by"], q["via"] = q["options"][1], by, tickets.env_via()
        q["answered_at"] = q["at"] = tickets.now()
        q["person"] = True
        tickets.add_history(ticket, by, f"Answered {qid}: {q['answer']}", q["via"])
        history.created("answers", q)
        return q

    return tickets.apply_op(root, tid, op, by=by, person_click=True)[1]


def itself_over(root: Path, tid: str, qid: str, why: str, by: str) -> None:
    """The way back of a line makes no sense any more (the problem is fixed, the rule changed since): the
    line says why and loses its button. A line that is gone, answered by the person or over stays as it is."""

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if not itself_open(q):
            return tickets.NO_WRITE
        q["itself"] = {**q["itself"], "over": tickets.now(), "why": tickets._one_line(why, 120)}
        return q

    tickets.apply_op(root, tid, op, by=by, closed_ok=lambda t: True, keep_revision=True)


RELEASE_KEEPER = "agent:release-keeper"  # merges a green release for the owner (review.tend_releases)
RELEASE_VIA = "release-keeper"
RELEASE_MERGED_LINE = "Merged for you (Settings: merge releases without my click): "


def merged_for_owner(root: Path, tid: str, qid: str, url: str, head: str, line: str, decision: dict) -> dict:
    """A release Merge card that review.tend_releases merged on GitHub for the owner: record it as answered
    (Merge) by the release keeper, only while the owner turned it on (`workflow.release_merge`) and only for a
    card made with `orch ask ... --merge --release` on exactly this pull request and commit. The history says
    who did it and why; the owner's own Merge click stays the default (R4.1: a role acting for the owner)."""
    if not config.release_merge_on(root):
        raise Refused("Releases merge only on your click here. Turn it on in Settings.")

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {tickets.called(ticket)} has no question {qid}. "
                f"See its questions with: orch ticket show {tickets.called(ticket)}"
            )
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered.")
        act = q.get("action")
        if not (isinstance(act, dict) and act.get("release") is True and act.get("merge") == url
                and act.get("head") == head):  # fmt: skip
            raise Refused(f"{qid} is not this release's Merge card.")
        q["answer"], q["answered_by"], q["via"] = "Merge", RELEASE_KEEPER, RELEASE_VIA
        q["answered_at"] = q["at"] = tickets.now()
        q["decision"] = dict(decision)
        _release_wait(root, tid, ticket, qid)
        tickets.add_history(
            ticket, RELEASE_KEEPER, RELEASE_MERGED_LINE + tickets._one_line(line), RELEASE_VIA
        )
        history.created("answers", q)
        return q

    return tickets.apply_op(root, tid, op, by=RELEASE_KEEPER)[0]


_SECRET_FOLDER_RE = re.compile(r"\.orch[/\\]+secrets|\borch secrets\b|\bsecrets folder\b", re.I)
_SECRET_WORD = (
    r"(?:passwords?|passcodes?|passphrases?|passwort|passw\u00f6rter|kennwort|zugangsdaten|api[\s_-]?keys?"
    r"|(?:access|auth|bearer|login|api)[\s_-]?tokens?|tokens?|secrets?|private[\s_-]?keys?"
    r"|api[\s_-]?schl\u00fcssel|schl\u00fcssel|credentials?|login details)"
    r"(?![\s-]*(?:reset|protected|rotat|expir|set up))"
)
_GAP = r"(?:(?!rotat|expir|reset|protect|whether|set up)[^.?!\n]){0,40}?"
_HAND_OVER = (
    r"(?:give|send|paste|provide|enter|share|tell|upload|supply|attach|what's"
    r"|gib|schick\w*|sende\w*|teile\w*|nenne\w*|eingeben)"
)
_SECRET_ASK_RE = re.compile(r"\b" + _HAND_OVER + r"\b" + _GAP + r"\b" + _SECRET_WORD + r"\b", re.I)
_PAT_ASK_RE = re.compile(r"\b" + _HAND_OVER + r"\b" + _GAP + r"\bPAT\b", re.I)
_INVISIBLE_RE = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")
_MACHINE_VALUE_RE = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
_MACHINE_KEYS = {"op", "run", "peer", "key", "id", "tid", "ticket"}
_REQUEST_RES = (
    re.compile(r"\bneed\s+(?:your|you to give|you to send)\b[^.?!\n]{0,20}?\b" + _SECRET_WORD + r"\b", re.I),
    re.compile(r"\byour\s+" + _SECRET_WORD + r"\s+please\b", re.I),
    re.compile(r"\breply\s+with\s+(?:your\s+|the\s+)?" + _SECRET_WORD + r"\b", re.I),
    re.compile(r"\bwhich\s+" + _SECRET_WORD + r"\s+(?:should|do)\s+i\s+use\b", re.I),
    re.compile(r"\bbrauche\s+(?:dein|deinen|ihr|ihren)\w*\s+" + _SECRET_WORD + r"\b", re.I),
)


def labels(value, key: str = "") -> list[str]:
    """Every text of an add-on action (keys too), except the machine-only fields."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if str(k).lower() in _MACHINE_KEYS and isinstance(v, str) and _MACHINE_VALUE_RE.fullmatch(v):
                continue  # a machine-only token; natural language and nested data are still scanned
            out += [str(k), *labels(v, str(k))]
        return out
    if isinstance(value, list):
        return [x for v in value for x in labels(v, key)]
    return []


def asks_for_secret(text: str) -> bool:
    """Light guard for `orch ask` (defence in depth; the skill text is the real control): the secrets
    folder, or asking a person to hand over a credential."""
    text = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text)).replace("\u2019", "'")
    return bool(
        _SECRET_FOLDER_RE.search(text)
        or _SECRET_ASK_RE.search(text)
        or _PAT_ASK_RE.search(text)
        or any(r.search(text) for r in _REQUEST_RES)
    )


def ask(
    root: Path,
    tid: str,
    text: str,
    options: list[str],
    recommended: str | None,
    by: str,
    kind: str | None = None,
    action: str | None = None,
    check: str | list[str] | None = None,
    card: dict | None = None,
    shown: dict | None = None,
    group: str | None = None,
    links: list[dict] | None = None,
    add_workspace: str | None = None,
    because: str | None = None,
    if_wait: str | None = None,
    facts: list[str] | None = None,
    said: str | None = None,
    due: str | None = None,
    ideas: list[str] | None = None,
    needs_answers: str | None = None,
    from_ticket: str | None = None,
    start_when: dict | None = None,
    idea_words: list[list[str]] | None = None,
    triage: list[dict] | None = None,
    manager: dict | None = None,
    offer: str | None = None,
    reuse_answer: bool = False,
    previewed: bool = False,
    asked_of: dict | None = None,
    instead_of: tuple[str, str, str] | None = None,
    request: dict | None = None,
    owner_only: bool = False,
) -> tuple[dict, dict]:
    """idea_words, triage (ORCH-4983): only from triagerules (its one card): each idea's own answers in
    place of Keep, Later and No, the last one changes nothing; a caller's --action can never carry them.
    manager (ORCH-4695): only from managerrights (the Manager asks before it does something); the ticket
    stays where it is while the question waits, and a caller's --action can never carry it.
    offer (ORCH-6421): only from choices.ask_yes, which words what happens on Yes; a caller's --action can
    never carry it, so a yes to other words never opens what an offer holds back.
    reuse_answer (ORCH-4722, only the CLI for a helper's plain question): the same question the person
    answered a short while ago is not asked again; the answered question is returned (standing_answer).
    previewed (ORCH-4792, only the CLI for --preview and --scope): the phone shows more than the question
    holds. It is asked anew each time (an open one of the same helper makes room) and marked, so its answer
    never stands for a later question.
    asked_of (ORCH-6913, only the CLI's --for-workspace): {ws, name} of the workspace a person put it to.
    owner_only (ORCH-5363): only a person answers it, never the Reviewer, Away mode or a helper; written with
    the question itself, so there is no moment without it.
    instead_of (ORCH-4722, only mergecards.renew): (question id, its digest, why): that open question is taken
    back in the same write, so the person always has exactly one of the two; refused when it changed, or
    when it was not asked on this computer (history.asked_here): the new one would count as asked here.
    check: the step the question belongs to; several only for the one won't-do question about all of them.
    start_when (ORCH-4060): only from startwhen.ask (the watcher's own question); a caller's --action
    can never carry it, so a person's Drop it too never drops a ticket under other words.
    from_ticket (ORCH-2509): the ticket of the helper run that asks, when that is another ticket (a
    sub-ticket's helper asking on its parent, or the other way round); the answer goes to that helper.
    needs_answers (ORCH-2177): the refusal for a question that has no options and no ideas, said after
    every other check of the question (a secret, a credential) and before anything is written. Only the
    CLI gives it, for a helper's plain question.
    ideas (ORCH-2186, Focused review E): IDEAS_MIN to IDEAS_MAX one-line ideas the person sorts one by one
    (Keep, Later or No) on Review; the question then has no --option. What is left for later comes back as a
    smaller card (`left_from`) that never holds up the ticket.
    due (ORCH-2184, Focused review C): when the answer is needed, any time `orch wait --until` takes;
    stored as UTC (`due`), shown as "Next deadline" on Review and counted when it passes unanswered
    (attention.week).
    said (ORCH-2183, Focused review B): a stable reference to a person's own words (a chat message id,
    history:<at>, rules:<n>); orch copies the words, author and day from that record (orch/cardcontext.py) and
    refuses a reference that is not a person's words. No reference, no quote.
    if_wait / facts (ORCH-2182, the decision-first card): "If you wait:" (what happens while nobody
    answers) and up to FACTS_MAX "What matters" lines. One line each; an empty one is left out, never guessed.
    because: the helper's one-line reason for the recommended answer (ORCH-1643, draft D: "The helper
    suggests ...: <because>"); only with recommended. The dashboard highlights a suggested answer only
    when it has one.
    card/shown: a Review stack card (orch/review.py validates and copies it before it gets here).
    request (ORCH-6261): the words of a request card (relay.py, relayask.py), never from a caller's flags.
    group: a short name for cards that belong together (one set on Review); only with a card.
    add_workspace: only from chat_groups.ask_to_add (the Add / Not now card it words itself); a caller's own
    --action can never carry it, so a person's Add never adds a workspace under other words."""
    if not text.strip():
        raise Refused("A question needs text. Write it: orch ask <ticket> '<question>'")
    if group is not None:
        group = " ".join(group.split())
        if card is None or not group or len(group) > GROUP_MAX or any(ord(ch) < 32 for ch in group):
            raise Refused(f"A group is a short name (at most {GROUP_MAX} characters) on a card.")
    if links is not None and card is None:
        raise Refused("Links go with a card.")
    # an option is stored as the answer compares it (tickets.answer strips what the person gave): no space
    # around it. Empty and twin options are refused by _guard_question (ORCH-4802).
    options = [o.strip() if isinstance(o, str) else o for o in options]
    if isinstance(recommended, str) and options:
        recommended = recommended.strip()
    if any(len(o) > OPTION_MAX for o in options):
        raise Refused(
            f"An option is at most {OPTION_MAX} characters. "
            "Shorten it and put the details in the question or on the ticket."
        )
    # a run card's one option is its other answer; its suggestion is a verdict (ok = run it, no = the other
    # answer), as on every card without a choice (ORCH-5067: `orch ask --run ... --suggest ok` was refused)
    run_verdict = isinstance(card, dict) and card.get("kind") == "run" and recommended in ("ok", "no")
    if recommended is not None and options and recommended not in options and not run_verdict:
        raise Refused(
            "The suggested answer must be one of the options. "
            "Pick one of the options you gave, or leave it out."
        )
    if because is not None:
        because = " ".join(because.split())
        if not because or recommended is None:
            raise Refused(
                "--because goes with --recommend: the reason for the answer you suggest, in one line."
            )
        if len(because) > BECAUSE_MAX:
            raise Refused(f"--because is one line of at most {BECAUSE_MAX} characters.")
    if_wait = " ".join((if_wait or "").split()) or None
    if if_wait and len(if_wait) > BECAUSE_MAX:
        raise Refused(f"--if-wait is one line of at most {BECAUSE_MAX} characters.")
    facts = [f for f in (" ".join(str(x or "").split()) for x in facts or []) if f] or None
    if facts and len(facts) > FACTS_MAX:
        raise Refused(f"Give at most {FACTS_MAX} --fact lines: the few that decide it.")
    if facts and any(len(f) > BECAUSE_MAX for f in facts):
        raise Refused(f"A --fact is one line of at most {BECAUSE_MAX} characters.")
    if kind is not None and not tickets.KIND_RE.fullmatch(kind):
        raise Refused("A question kind is plain or <add-on>:<name>, lowercase.")
    ideas = clean_ideas(ideas, options, recommended, card, own_words=bool(idea_words)) if ideas else None
    if idea_words and (len(idea_words) != len(ideas or []) or any(not 2 <= len(w) <= 3 for w in idea_words)):
        raise Refused("Every line needs its own 2 or 3 answers.")
    act = None
    if action is not None:
        try:
            act = json.loads(action)
        except ValueError:
            act = None
        if not isinstance(act, dict):
            raise Refused("--action must be a JSON object.")
        if "add_workspace" in act:
            raise Refused("Asking to add a workspace: orch relay group ask-add <ticket> <workspace>.")
        if "start_when" in act:
            raise Refused("Only the helper watcher asks about a ticket that waits on another ticket.")
        if "triage" in act:
            raise Refused("Only triage makes its card: orch triage.")
        if "manager" in act:
            raise Refused("Only the Manager itself makes its questions.")
        if "offer" in act:
            raise Refused('Ask for that yes with: orch ticket choices <ticket> --ask <id> "<what is ready>"')
        if "merge" in act and card is None:  # a merge is only ever the --merge link card's
            raise Refused(
                "A merge goes with a link card: orch ask --link TITLE --open <pull request> --merge."
            )

    if add_workspace is not None:
        act = {**(act or {}), "add_workspace": add_workspace}
    expect_wait = None
    if start_when is not None:
        start_when = dict(start_when)
        expect_wait = start_when.pop("expect", None)
        act = {**(act or {}), "start_when": start_when}
    if triage is not None:
        act = {**(act or {}), "triage": triage}
    if manager is not None:
        act = {**(act or {}), "manager": manager}
    if offer is not None:
        act = {**(act or {}), "offer": offer}
    cids = list(dict.fromkeys([check] if isinstance(check, str) else check or []))
    tickets._guard_question(root, text, options, recommended, cids or None)
    # ORCH-4718 (owner, 22 Dec): a question and its answer are saved with no password check
    for part in (
        text,
        *options,
        *([recommended] if recommended else []),
        *([because] if because else []),
        *([if_wait] if if_wait else []),
        *(facts or []),
        *(ideas or []),
        *labels(act),
    ):
        if asks_for_secret(part):
            with contextlib.suppress(Exception):  # the attempt stays visible in the history
                tickets.apply_op(
                    root,
                    tid,
                    lambda t: tickets.add_history(t, by, "A question was refused: it asked for a secret."),
                    by=by,
                )
            raise Refused(
                "A question must never ask for a password, token, API key or other credential, "
                "and never mention the secrets folder. Ask whether access is set up instead "
                "(for example: Is access to the service set up for this workspace?), "
                "and say in the ticket summary what is missing."
            )

    if needs_answers and not options and not ideas:
        raise Refused(needs_answers)

    preparing = tickets._preparing_agent(root, tid, by)  # ORCH-741: asked during Prepare

    said_ref = (said or "").strip() or None
    due_at = tickets.parse_time(due) if due and due.strip() else None

    same: list[dict] = []

    def op(ticket):
        if instead_of is not None:
            qid, digest, why = instead_of
            old = next((x for x in ticket["questions"] if x["id"] == qid), None)
            if old is None or old["answer"] is not None or question_digest(old) != digest:
                raise Refused(QUESTION_CHANGED.format(qid=qid))
            if not history.asked_here(root, ticket, old):
                raise Refused(QUESTION_CHANGED.format(qid=qid))
            settle_taken_back(ticket, old, why, by, None)
        for old in ticket["questions"]:  # the same open question is not asked twice
            if (
                old["answer"] is None
                and not (previewed or old.get("previewed"))  # another preview, or none (ORCH-4792)
                and old["text"] == text.strip()
                and old["options"] == list(options)
                and old.get("ideas") == ideas
                and (old.get("owner_only") or not owner_only)
            ):
                if card is not None and (old.get("card"), old.get("shown")) != (card, shown):
                    continue  # ORCH-5011: the same words on a changed draft: a new card, never the old one
                same.append(old)
                new = (recommended, because or None)
                was = (old.get("recommended"), old.get("because"))
                plain = card is None and "card" not in old
                if plain and was != new and (old.get("kind"), old.get("action")) == (kind, act):
                    # asked again with another suggestion: the open question shows the new one, not the
                    # old one for good. Its digest changes, so an answer from a page that showed the old
                    # suggestion is asked to look again, and the Reviewer's wait for a routine answer
                    # starts again (asked_at): the person gets the same time to see the new suggestion.
                    old["recommended"] = recommended
                    old.pop("because", None)
                    if because:
                        old["because"] = because
                    old["asked_at"] = tickets.now()
                    tickets.add_history(
                        ticket,
                        by,
                        f"Asked {old['id']} again, suggestion: {was[0] or 'none'} -> {recommended or 'none'}",
                    )
                    return old
                return tickets.NO_WRITE  # no new revision: no Conflict for a person's open editor (ORCH-3725)
        for cid in cids:
            tickets._item(ticket, cid)
        plain = kind in (None, "plain") and act is None and card is None and not ideas
        shown_facts = facts
        if plain and cids and not facts and tickets._wont_do_canon(cids).fullmatch(text.strip()):
            shown_facts = _step_names(ticket, cids)
        if plain and reuse_answer and not previewed:
            new = {
                "text": text,
                "options": options,
                "because": because,
                "if_wait": if_wait,
                "facts": shown_facts,
            }
            new |= {"said": said_ref, "check": cids[0] if cids else None, "checks": cids}
            if (old := standing_answer(root, ticket, new)) is not None:
                same.append(old)
                return tickets.NO_WRITE
        # the same question with other answers takes the place of the open one
        if plain and tickets.agent_actor(by):
            for old in ticket["questions"]:
                own = (
                    old.get("asked_by") == by and tickets.checks_of(old) == cids and not old.get("owner_only")
                )
                own = own and (old.get("from_ticket") or ticket["id"]) == (from_ticket or ticket["id"])
                if own and old["answer"] is None and plain_question(old) and _same_words(old["text"], text):
                    settle_taken_back(ticket, old, ASKED_AGAIN, by, None)
        if start_when is not None and expect_wait not in tickets.active_waits(ticket):
            # ORCH-5120: any of its waits (`orch wait --also`), not only the one shown as waiting_on
            raise Refused("The ticket no longer waits on that ticket: nothing to ask.")  # ORCH-4060, locked
        quoted = None
        if said_ref:  # copied from the record itself, on the locked ticket (ORCH-2183)
            from orch import cardcontext

            quoted = cardcontext.quote(root, ticket, said_ref)
        q = {
            "id": tickets._next_id(ticket["questions"], "q"),
            "text": text.strip(),
            "options": list(options),
            "recommended": recommended,
            "answer": None,
            "answered_by": None,
            "via": None,
            "asked_at": tickets.now(),  # the Reviewer's routine answers wait from here (reviewer.routine)
            "asked_by": by,  # ORCH-2023: who asked (the dashboard names it); older questions have none
        }
        if kind is not None:
            q["kind"] = kind
        if act is not None:
            q["action"] = act
        if cids:
            q["check"] = cids[0]
            if len(cids) > 1:  # RULE A (ORCH-4722)
                q["checks"] = cids
        if because:  # RULE A: only when given (old digests stay the same); part of what the person is shown
            q["because"] = because
        if if_wait:  # RULE A, as because (ORCH-2182)
            q["if_wait"] = if_wait
        if request:  # ORCH-6261: what a request card shows; only core gives it, the digest covers it
            q["request"] = dict(request)
        if shown_facts:
            q["facts"] = shown_facts
        if quoted:  # RULE A, as because (ORCH-2183)
            q["said"] = quoted
        if asked_of:  # RULE A (ORCH-6913): another workspace answers it, so it is not on the person's list
            q["asked_of"] = {"ws": str(asked_of["ws"]), "name": str(asked_of["name"])[:100]}
        if owner_only:  # RULE A
            q["owner_only"] = True
        if previewed:  # RULE A (ORCH-4792)
            q["previewed"] = True
        if due_at:  # RULE A (ORCH-2184)
            q["due"] = due_at
        if from_ticket and from_ticket != ticket["id"]:  # RULE A (ORCH-2509): the asking helper's ticket
            q["from_ticket"] = from_ticket
        if ideas:  # RULE A (ORCH-2186)
            q["ideas"] = ideas
        if idea_words:  # RULE A (ORCH-4983)
            q["idea_words"] = [list(w) for w in idea_words]
        if card is not None:  # RULE A: only a card question carries these (old digests stay the same)
            q["card"] = card
            q["shown"] = shown
            if group:
                q["group"] = group
            if links:  # part of what the person is shown: in the digest (question_digest)
                q["links"] = [dict(x) for x in links]
        ticket["questions"].append(q)
        history.created("asked", q)  # ORCH-5298: asked on this computer (history.asked_here)
        if preparing and ticket["status"] == "open":  # Prepare's one question: the ticket stays in Backlog
            tickets.add_history(ticket, by, f"Asked {q['id']}")
            return q
        if manager is not None:  # ORCH-4695: about the ticket, not a stop of its work
            tickets.add_history(ticket, by, f"Asked {q['id']}")
            return q
        kept = tickets.waits_of(ticket)
        if kept and "waits" not in ticket:  # ORCH-5473: the one wait it had stays next to the question
            ticket["waits"] = kept
        ticket["status"] = "waiting"
        ticket["waiting_on"] = {"kind": "question", "ref": q["id"]}
        tickets.add_history(ticket, by, f"Asked {q['id']}, waiting")
        return q

    t, q = tickets.apply_op(root, tid, op, by=by)
    if not same:
        space_report(root, t, "asked", q.get("id") if isinstance(q, dict) else None)
    return t, (same[0] if same else q)


ASKED_AGAIN = "Asked again with other answers."
STEP_FINISHED = "The step it was about is finished."
ANSWER_STANDS = 12 * 3600  # seconds an answer counts for the same question again; later it is a new case


def _same_words(a, b) -> bool:
    """Two questions in the same words: capitals, spaces and the mark at the end do not count."""

    def words(x) -> str:
        return " ".join(str(x or "").split()).rstrip("?!. ").casefold()

    return words(a) == words(b)


def _step_names(ticket: dict, cids: list[str]) -> list[str]:
    """What the steps of a won't-do question are ("c2: Print it on paper"), as its facts, so nobody has to
    look up a number (ORCH-4722). At most FACTS_MAX lines; more steps share the last one."""
    rows = [f"{c}: " + " ".join(str(tickets._item(ticket, c).get("text") or "").split()) for c in cids]
    if len(rows) > FACTS_MAX:
        rows = [*rows[: FACTS_MAX - 1], "; ".join(rows[FACTS_MAX - 1 :])]
    return [r if len(r) <= BECAUSE_MAX else r[: BECAUSE_MAX - 1].rstrip() + "\u2026" for r in rows]


def plain_question(q: dict) -> bool:
    """A helper's plain question: no card, no add-on's own kind, nothing that happens on its answer."""
    return q.get("kind") in (None, "plain") and not any(q.get(k) for k in ("action", "card", "ideas"))


_HOW_OFTEN = {"hourly", "daily", "weekly", "monthly", "yearly"}
_HOW_OFTEN |= {"stündlich", "täglich", "wöchentlich", "monatlich", "jährlich"}
_YES_NO = {"allow", "yes", "no", "always", "never", "erlauben", "ja", "nein", "immer", "nie"}
# "Only this time", "Einmal", "Nur diesmal" (ORCH-5070); "Not this time" is a plain no
_ONE_TIME = re.compile(
    r"\b(?:once|one time|einmal\w*|(?<!not )this time|(?<!nicht )(?:diesmal|dieses mal))\b"
)


def _permission_question(options) -> bool:
    """A question with a one-time answer (relay.allow_choice: Once, Allow once, Allow this task; or a helper's
    own "Yes, just once", "Only this time", "Einmal"), whatever the other answers are: each time is its own.
    Only a plain how-often question (Once, Daily, Weekly) is none."""
    from orch import relay

    words = [re.findall(r"\w+", str(o).casefold()) for o in options or []]
    once = any(_ONE_TIME.search(" ".join(w)) for w in words)
    once = once or any(relay.allow_choice(o) == "once" for o in options or [])
    said = set().union(*words)
    return once and not (said & _HOW_OFTEN and not said & _YES_NO)


def standing_answer(root: Path, ticket: dict, asked: dict) -> dict | None:
    """ORCH-4722: the question on this ticket that was the same as `asked` (text, options, steps, because,
    if_wait, facts, said) and was answered with one of its options less than ANSWER_STANDS ago, else None.
    Only the newest one in the same words counts, and only when the person saw all of it as it is asked now:
    a yes never covers new facts. Words of the person's own ("ask me later") are no such answer, nor is one a
    helper gave itself, and a ticket on a schedule asks for each run anew (yesterday's yes is not today's).
    A permission counts for the one time it was given, and a question whose phone card showed a preview does
    not count: what the preview was is not known here (ORCH-4792)."""
    from orch import addons

    def seen(q: dict) -> tuple:
        opts = frozenset(str(o).strip().casefold() for o in q.get("options") or [])
        return (opts, tickets.checks_of(q), *(q.get(k) or None for k in ("because", "if_wait", "facts")))

    if not asked.get("options") or asked.get("said") or addons.scheduled_by_addon(ticket):
        return None
    if _permission_question(asked["options"]):
        return None
    # who answered, as proven: a synced or forged name is no person
    raw, ticket = ticket, history.shown_ticket(root, ticket)
    rows = [q for q in ticket.get("questions") or [] if _same_words(q.get("text"), asked["text"])]
    q = next((q for q in reversed(rows) if q.get("answer") is not None and not q.get("taken_back")), None)
    if q is None or not plain_question(q) or q.get("said") or seen(q) != seen(asked):
        return None
    if q.get("previewed") or not history.answer_stands_here(root, raw, q):
        return None
    if not (str(q.get("answered_by") or "").startswith("human:") or q.get("answered_by") == tickets.REVIEWER):
        return None
    d = q.get("decision")
    said = d.get("picked") if isinstance(d, dict) and d.get("action") == "use" else q["answer"]
    if not isinstance(said, str) or said.strip().casefold() not in seen(asked)[0]:
        return None
    if tickets._asked_kind(q) and tickets._YES.fullmatch(said.strip()):
        return None  # that yes changed the kind once (_kind_yes); asked again, it changed back since
    try:
        age = (_parse_utc(tickets.now()) - _parse_utc(q.get("answered_at"))).total_seconds()
    except (TypeError, ValueError):
        return None
    return q if 0 <= age < tickets.ANSWER_STANDS else None  # a date in the future proves nothing (ORCH-5070)


def _parse_utc(at: str) -> datetime:
    return datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ")


def _drop_step_questions(root: Path, ticket: dict, by: str) -> None:
    """Inside an apply_op (ORCH-4722): an open plain question tied to steps that are all finished or won't be
    done is outdated, so it is taken back by itself and leaves the person's list (the phones drop it on the
    next look, relay.sync_closed)."""

    def closed(cid: str) -> bool:
        try:
            item = tickets._item(ticket, cid)  # also a step named by its plain number (`--check 2`)
        except Refused:
            return False
        return bool(item.get("done") or item.get("wont_do"))

    for q in ticket.get("questions") or []:
        cids = tickets.checks_of(q)
        if q.get("answer") is None and plain_question(q) and cids and all(closed(c) for c in cids):
            settle_taken_back(ticket, q, STEP_FINISHED, by, None)
            _release_wait(root, ticket["id"], ticket, q["id"])


def space_report(root: Path, ticket, event: str, qid: str | None = None) -> None:
    """A ticket of a space asked or finished: one report line in the space lead's chat (ORCH-4225). Best
    effort and after the ticket's own write: a report never fails the change it reports."""
    if not isinstance(ticket, dict) or not ticket.get("space") or tickets.is_hidden(ticket):
        return
    with contextlib.suppress(Exception):
        from orch import spacelead

        spacelead.report(root, ticket, event, qid=qid)


GROUP_MAX = 80
BECAUSE_MAX = 200
# One option of a question (ORCH-4882). A plain option is picked by its whole text, so this is also the
# longest answer the ticket page and a phone send; every page takes what `orch ask` took, no rule of its own.
OPTION_MAX = 2000
FACTS_MAX = 4
IDEAS_MIN, IDEAS_MAX = 2, 12  # ORCH-2186: a list to sort, short enough to sort in one sitting


def clean_ideas(ideas, options, recommended, card, own_words: bool = False) -> list[str]:
    """The ideas of `orch ask --idea` (ORCH-2186): one line each, no repeats, IDEAS_MIN to IDEAS_MAX of them,
    never with --option, --recommend or a card (each idea gets its own Keep, Later or No)."""
    if options or recommended or card is not None:
        raise Refused(
            "--idea goes with a plain question only (no --option, --recommend or card): "
            "each idea gets Keep, Later or No."
        )
    out = [i for i in (" ".join(str(x or "").split()) for x in ideas) if i]
    if not (1 if own_words else IDEAS_MIN) <= len(out) <= IDEAS_MAX:
        raise Refused(f"Give {IDEAS_MIN} to {IDEAS_MAX} --idea lines, one idea each.")
    if any(len(i) > BECAUSE_MAX for i in out):
        raise Refused(f"An --idea is one line of at most {BECAUSE_MAX} characters.")
    if len({i.casefold() for i in out}) != len(out):
        raise Refused("Each --idea once: two of them say the same.")
    return out


IDEAS_LEFT_COPY = ("text", "facts", "if_wait", "due", "said", "asked_by")


def _ideas_left(ticket: dict, q: dict, decision: dict | None, by: str) -> str | None:
    """ORCH-2186: the ideas the person left for later (or did not sort) come back as a smaller card on the
    same ticket: the same question with only those ideas, marked `left_from`, so it never holds up the ticket
    (the helper works on what was kept). Returns its id, or None when nothing is left."""
    left = (decision or {}).get("ideas", {}).get("later") if isinstance(q.get("ideas"), list) else None
    if not left:
        return None
    n = {
        "id": tickets._next_id(ticket["questions"], "q"),
        **{k: q[k] for k in IDEAS_LEFT_COPY if q.get(k) is not None},
        "options": [],
        "recommended": None,
        "answer": None,
        "answered_by": None,
        "via": None,
        "asked_at": tickets.now(),
        "ideas": list(left),
        "left_from": q["id"],
    }
    ticket["questions"].append(n)
    k = len(left)
    tickets.add_history(ticket, by, f"{k} idea{'' if k == 1 else 's'} left for later")
    return n["id"]


QUESTION_UNENCODABLE = "unencodable"  # never equal to a sha256 hex: an answer expecting it is always refused


def question_digest(q) -> str:
    """sha256 of what a person is shown of a question (id, text, options, kind, action, recommended).
    A question that cannot be encoded gives QUESTION_UNENCODABLE, which no answer is accepted against."""
    if not isinstance(q, dict):
        return QUESTION_UNENCODABLE
    shown = {k: q.get(k) for k in ("id", "text", "options", "kind", "action", "recommended")}
    for k in (
        "card",
        "shown",
        "links",
        "because",
        "if_wait",
        "facts",
        "said",
        "due",
        "ideas",
        "idea_words",
        "checks",
        "request",
    ):  # RULE A: only when present, so a question without them keeps its digest
        if q.get(k) is not None:
            shown[k] = q[k]
    try:
        canon = json.dumps(shown, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()
    except (TypeError, ValueError, UnicodeError):
        return QUESTION_UNENCODABLE


def _release_wait(root: Path, tid: str, ticket: dict, qid: str) -> None:
    """A question is settled (answered or taken back): a ticket that waited on it stops waiting."""
    from orch import runs  # runs imports tickets

    w = ticket.get("waiting_on")
    if w and w.get("kind") == "question" and w.get("ref") == qid:
        still = open_questions(ticket)
        if still:  # more questions wait: the ticket keeps waiting, on the oldest of them
            ticket["waiting_on"] = {"kind": "question", "ref": still[0]}
        else:
            ticket["waiting_on"] = None
            if ticket["status"] == "waiting":  # Working only while an agent runs; else Ready to go on
                chat = (
                    tickets.hidden_kind(ticket) is not None
                )  # the Chat and Manager tickets are never Working
                ticket["status"] = "ready" if chat or not runs.snapshot(root, tid).held else "active"
                _keep_waits_after_question(ticket, qid, root)


def _keep_waits_after_question(ticket: dict, qid: str, root: Path) -> None:
    """ORCH-5473: the settled question woke the ticket like any one of its waits (wake_wait): the other
    waits stay, said in the history, and count again when the run ends. A start-when question was about
    its own wait on the other ticket: that one ends with the answer, as it always did."""
    q = next((x for x in ticket.get("questions") or [] if x.get("id") == qid), None)
    act = q.get("action") if isinstance(q, dict) and isinstance(q.get("action"), dict) else {}
    sw = act.get("start_when") if isinstance(act.get("start_when"), dict) else None
    left = [
        w
        for w in tickets.waits_of(ticket)
        if not (sw and w.get("kind") == "ticket" and str(w.get("ref") or "") == str(sw.get("ref") or ""))
    ]
    if not left:
        ticket.pop("waits", None)
        return
    ticket["waits"], ticket[tickets.AFTER_RUN] = left, True
    still = "; ".join(tickets.wait_words(w, root) for w in left)
    tickets.add_history(ticket, tickets.SYSTEM, f"{qid} is settled; it still waits {still}")


def _start_when_again(ticket: dict, q: dict) -> str | None:
    """ORCH-5397: the question about a dropped or unknown ticket (orch/startwhen.py) answered with words that
    are none of its answers. Nothing may happen then: the ticket was freed for any answer, went to To do and
    orch started it by itself, against words like "No, leave it for now". The same question is asked again
    in the same write, so the ticket never stops waiting and keeps its other waits. Returns the line for the
    ticket, or None when this is not that case (the answer then frees the ticket as before)."""
    from orch import startwhen

    act, w = q.get("action"), ticket.get("waiting_on")
    if (
        q.get("kind") != startwhen.QUESTION_KIND
        or not isinstance(act, dict)
        or "start_when" not in act
        or q["answer"] in q["options"]
        or ticket.get("status") != "waiting"
        or not isinstance(w, dict)
        or (w.get("kind"), w.get("ref")) != ("question", q["id"])
    ):
        return None
    n = {
        "id": tickets._next_id(ticket["questions"], "q"),
        **{k: q[k] for k in ("text", "options", "recommended", "kind", "action", "asked_by") if k in q},
        "answer": None,
        "answered_by": None,
        "via": None,
        "asked_at": tickets.now(),
    }
    ticket["questions"].append(n)
    history.created("asked", n)  # asked on this computer, as the first one (ORCH-5298)
    ticket["waiting_on"] = {"kind": "question", "ref": n["id"]}
    return startwhen.nothing_started(ticket, n)


PICKED_UP = "Picked up the answer to "


def new_answers(root: Path, ticket: dict) -> list[dict]:
    """R2.6: answers an agent has not picked up yet. An answer is new until a `PICKED_UP` line names it or an
    agent other than the one who answered writes to the ticket after it (the agent then went on with it)."""
    ticket = history.shown_ticket(root, ticket)
    hist = [h for h in history.lines(root, ticket) if isinstance(h, dict)]
    out = []
    for q in ticket.get("questions") or []:
        at = q.get("answered_at") if isinstance(q, dict) else None
        if q.get("answer") is None or not isinstance(at, str) or taken_back_text(q) is not None:
            continue
        if any(
            h.get("text") == PICKED_UP + str(q.get("id"))
            or (
                str(h.get("by") or "").startswith("agent:")
                and h.get("by") != q.get("answered_by")
                and str(h.get("at") or "") > at
            )
            for h in hist
        ):
            continue
        out.append(q)
    return out


def _stale_question_wait(ticket: dict) -> str | None:
    """The question id a `waiting_on` still points at although it is answered or gone, else None."""
    w = ticket.get("waiting_on")
    if not isinstance(w, dict) or w.get("kind") != "question":
        return None
    q = next((x for x in ticket.get("questions") or [] if x.get("id") == w.get("ref")), None)
    return str(w.get("ref")) if q is None or q.get("answer") is not None else None


def needs_pick_up(root: Path, ticket: dict, by: str, mark: bool = True) -> bool:
    """Cheap in-memory test: would pick_up_answers write anything? (a read path calls it before any lock)"""
    if ticket.get("status") in tickets.CLOSED:
        return False
    if _stale_question_wait(ticket) is not None:
        return True
    return mark and str(by).startswith("agent:") and bool(new_answers(root, ticket))


def pick_up_answers(root: Path, tid: str, by: str, mark: bool = True) -> dict:
    """R2.6: an agent picks up the new answers (one PICKED_UP line each; mark=False: none), and a `waiting_on`
    that still points at an answered question clears (or moves to the oldest open one) as an answer would."""

    def op(ticket):
        if ticket.get("status") in tickets.CLOSED:
            return tickets.NO_WRITE
        changed = False
        if (stale := _stale_question_wait(ticket)) is not None:
            _release_wait(root, tid, ticket, stale)
            changed = True
        if mark and str(by).startswith("agent:"):
            for q in new_answers(root, ticket):
                tickets.add_history(ticket, by, PICKED_UP + str(q["id"]))
                changed = True
        return None if changed else tickets.NO_WRITE

    return tickets.apply_op(root, tid, op, by=by)[0]


TAKEN_BACK = "Taken back: "
MAX_TAKE_BACK_REASON = 300


def taken_back_text(q: dict) -> str | None:
    """ "Taken back: <reason>" for a taken-back question, else None. The one place that word is built."""
    tb = q.get("taken_back") if isinstance(q, dict) else None
    if not isinstance(tb, dict):
        return None
    return TAKEN_BACK + " ".join(str(tb.get("reason") or "").split())


def refuse_if_taken_back(q: dict) -> None:
    """The one check every answer path makes (CLI, dashboard, phone, card): taken back stays closed."""
    if (text := taken_back_text(q)) is not None:
        raise Refused(f"This question was taken back: {text[len(TAKEN_BACK) :]}")


def _refuse_owner_only(q: dict, person: bool) -> None:
    """ORCH-5363: a question marked owner_only is settled by a person's own click or terminal only."""
    if q.get("owner_only") and not person:
        raise Refused(f"{q['id']} waits for the owner: only a person answers it.")


def settle_taken_back(ticket: dict, q: dict, reason: str, by: str, via: str | None) -> None:
    """The one place a question becomes taken back (the caller releases the wait or sets a new one)."""
    q["taken_back"] = {"at": tickets.now(), "by": by, "reason": reason}
    q["answer"], q["answered_by"], q["via"] = TAKEN_BACK + reason, by, via or tickets.env_via()
    tickets.add_history(ticket, by, TAKEN_BACK + reason)


def take_back(
    root: Path,
    tid: str,
    qid: str,
    reason: str,
    by: str,
    via: str | None = None,
    expected_question_digest: str | None = None,
) -> tuple[dict, dict, bool]:
    """A helper takes back its own question that no longer matters. The question stays in the ticket, settled
    (`taken_back` {at, by, reason}; `answer` is "Taken back: <reason>", so every reader that lists open
    questions drops it), one history line, and a `waiting_on` that pointed at it clears.
    Returns (ticket, question, changed). changed is False when the same reason was given before (a no-op).
    The phone message that removes the card hooks in here (G3b): it needs only tid and q["id"].
    expected_question_digest: the question as the person was shown it (a phone's Discard, ORCH-3336); checked
    under the ticket lock, the same as `answer`, so an edit in between is never settled unseen."""
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise Refused('A reason is needed: orch ask <ticket> --take-back q3 "why it no longer matters".')
    if len(reason) > MAX_TAKE_BACK_REASON:
        raise Refused(f"Keep the reason to one short line (at most {MAX_TAKE_BACK_REASON} characters).")

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {tickets.called(ticket)} has no question {qid}. See the open ones: orch needs."
            )
        if (old := q.get("taken_back")) is not None:
            if isinstance(old, dict) and old.get("reason") == reason:
                return tickets.NO_WRITE
            refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered, so it cannot be taken back.")
        cli = (via or tickets.env_via()) == "cli"
        _refuse_owner_only(q, by.startswith("human:") and not (cli and tickets.agent_tool()))
        if expected_question_digest is not None and (
            expected_question_digest == QUESTION_UNENCODABLE or question_digest(q) != expected_question_digest
        ):
            raise Refused(QUESTION_CHANGED.format(qid=qid))
        settle_taken_back(ticket, q, reason, by, via)
        _release_wait(root, tid, ticket, qid)
        return q

    def own(ticket) -> bool:  # ORCH-4727: who asked may settle its own open question on a closed ticket too
        return any(
            q.get("id") == qid and q.get("asked_by") == by and q.get("answer") is None
            for q in ticket.get("questions") or []
        )

    t, q = tickets.apply_op(root, tid, op, by=by, closed_ok=own)
    if q is None:  # NO_WRITE: the same reason again
        q = next(x for x in t["questions"] if x["id"] == qid)
        return t, q, False
    return t, q, True


def end_manager_question(root: Path, tid: str, qid: str, reason: str, by: str) -> bool:
    """ORCH-4695: the Manager's own open question ends by itself (managerrights.settle), and no other one can
    end here. False when it is answered or settled already."""

    def ours(q) -> bool:
        act = q.get("action") if isinstance(q, dict) else None
        return isinstance(act, dict) and "manager" in act and q.get("id") == qid and q.get("answer") is None

    def op(ticket):
        q = next((x for x in ticket["questions"] if ours(x)), None)
        if q is None:
            return tickets.NO_WRITE
        settle_taken_back(ticket, q, reason, by, None)
        return True

    closed_ok = lambda ticket: any(ours(q) for q in ticket.get("questions") or [])  # noqa: E731
    return tickets.apply_op(root, tid, op, by=by, closed_ok=closed_ok)[1] is True


def reopen_question(root: Path, tid: str, qid: str, by: str, line: str) -> bool:
    """ORCH-3470: Undo of the person's discard that came with a Chat move off the ticket made for an item: the
    question is open again, unanswered, and the ticket waits on it. Returns False when there was nothing to
    undo (not settled that way, or gone)."""

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None or q.get("taken_back") is None and q.get("answer") is not None:
            return tickets.NO_WRITE  # gone, or answered by a person: nothing to undo
        q.pop("taken_back", None)
        ticket.get("ext", {}).get("relay", {}).pop("moved_off", None)
        q["answer"], q["answered_by"], q["via"] = None, None, None
        ticket["status"] = "waiting"
        ticket["waiting_on"] = {"kind": "question", "ref": qid}
        tickets.add_history(ticket, by, line)
        return q

    _, q = tickets.apply_op(root, tid, op, by=by)
    return q is not None


DISCARDED = "Discarded by the person"
QUESTION_CHANGED = "{qid} changed after it was shown. Look at the question again, then answer."


def discard(
    root: Path,
    tid: str,
    qid: str,
    by: str,
    via: str | None = None,
    expected_question_digest: str | None = None,
) -> tuple[dict, dict, bool]:
    """ORCH-3069: the person settles an open question that no longer matters (answered another way, the work
    was done elsewhere) without the helper doing anything. The same settle as a helper's take-back: the
    question stays in the ticket as "Taken back: Discarded by the person", a wait on it clears, and the ticket
    can move on. Only a person discards; a helper takes back its own question. `via`: where it came from (the
    phone, ORCH-3336), else ORCH_VIA or cli. Returns (ticket, question, changed)."""
    if not str(by).startswith("human:"):
        raise Refused(
            "Only the person discards a question. A helper takes back its own: "
            'orch ask <ticket> --take-back q3 "why it no longer matters".'
        )
    return take_back(root, tid, qid, DISCARDED, by, via, expected_question_digest)


IN_CONVERSATION = "Answered in the conversation: "
IN_CONVERSATION_VIA = "conversation"


def answered_in_conversation(root: Path, tid: str, qid: str, words: str, by: str) -> dict:
    """The person answered the helper in its own window instead of on the open card (owner, ORCH-267): the
    helper writes their words on the card and it closes. It is shown as theirs only through the helper: the
    answer reads "Answered in the conversation: <words>", answered_by stays the helper, via is "conversation".
    A card that does something on its answer (merge, start a run, release) is refused: the person answers that
    one on the card. Returns the question."""
    words = " ".join(str(words or "").split())
    if not words:
        raise Refused(
            'Write down what the person said: orch ask <ticket> --in-conversation q3 "<their words>".'
        )
    if len(words) > MAX_TAKE_BACK_REASON:
        raise Refused(f"Keep it to one short line (at most {MAX_TAKE_BACK_REASON} characters).")

    if str(by).startswith("human:"):
        raise Refused(
            "Only the helper writes down an answer from the conversation; a person answers on the card."
        )

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {tickets.called(ticket)} has no question {qid}. See the open ones: orch needs."
            )
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(
                f"{qid} is already answered. "
                f"See the ticket for the answer: orch ticket show {tickets.called(ticket)}"
            )
        if q.get("action") or q.get("kind") not in (None, "plain"):
            raise Refused(f"{qid} does something when it is answered: the person answers it on the card.")
        _refuse_owner_only(q, False)
        ownerpick.refuse_card(q, False)  # ORCH-5011: a draft is the person's own pick, as in `answer`
        if isinstance(q.get("card"), dict) and q["card"].get("kind") == "run":
            from orch import runcard

            raise Refused(runcard.OK_REFUSAL)  # only the run itself answers a run card (ORCH-848)
        at = tickets.now()
        q["in_conversation"] = {"at": at, "by": by}
        q["answer"], q["answered_by"], q["via"], q["answered_at"] = (
            IN_CONVERSATION + words,
            by,
            IN_CONVERSATION_VIA,
            at,
        )
        _release_wait(root, tid, ticket, qid)
        tickets.add_history(ticket, by, f"{qid} answered in the conversation: {words}")
        return q

    return tickets.apply_op(root, tid, op, by=by)[1]


_DEVICE: contextvars.ContextVar[str | None] = contextvars.ContextVar("orch_answer_device", default=None)


@contextlib.contextmanager
def answered_on(device: str | None):
    """The name of the phone the answers written inside came from (ORCH-4722): kept on the question as
    `device`, so the ticket says whose phone it was. Set only by the relay client, from its phone list."""
    token = _DEVICE.set(device or None)
    try:
        yield
    finally:
        _DEVICE.reset(token)


def answer_words(q: dict) -> str:
    """A question's answer as a helper reads it (ORCH-6503): with a pick or a yes the person's typed
    words are stored apart (decision.words) and can overrule it, so they are said with it, on one line.
    Words that already are the answer (a change, their own words) are not said twice; a key of a known make
    typed in them is not repeated."""
    answer, d = q.get("answer"), q.get("decision")
    d = d if isinstance(d, dict) else {}
    undone = d["ran"].get("undone") if isinstance(d.get("ran"), dict) else None
    if isinstance(undone, dict):  # ORCH-7039: the person took back what their click ran
        return f"{answer}, then taken back: {undone.get('words') or 'undone'}"
    words = d.get("words")
    text = words.get("text") if isinstance(words, dict) else None
    said = " ".join(text.split()) if isinstance(text, str) else ""
    # whole matches only: "no" is inside "Deploy now" and must still be said
    shown = {" ".join(str(x).split()).rstrip(".") for x in (answer, *(d.get("changes") or []))}
    if not said or said.rstrip(".") in shown:
        return str(answer)
    from orch import secretscan

    for _, rx in secretscan.PATTERNS:
        said = rx.sub(lambda m: "[key]" if secretscan._random_piece(m[0]) else m[0], said)  # noqa: SLF001
    return f"{answer} (in their words: {said})"


def answered_device(q: dict) -> str | None:
    """The phone's name to show beside who answered, None when there is none."""
    d = q.get("device")
    return d if isinstance(d, str) and d else None


def _device_of(by: str, via: str) -> str | None:
    """The phone's name for this answer; None when `by` is that name already (nothing to add)."""
    d = _DEVICE.get() if via == "phone" else None

    def bare(x: str) -> str:
        return re.sub(r"[^\w]+|_+", " ", x).strip().casefold()

    return d if d and bare(d) != bare(by.partition(":")[2]) else None


def answer(
    root: Path,
    tid: str,
    qid: str,
    text: str,
    by: str,
    via: str,
    *,
    expected_question_digest: str | None = None,
    decision: dict | None = None,
    person: bool = False,
    ran: bool = False,
) -> tuple[dict, dict]:
    """ran: only orch.runcard.run sets it, after it ran a run card's command for the person (ORCH-848); a
    run card's "I ran it" (or any yes) is refused without it, from every other caller.
    decision: the Review stack's structured answer (orch/review.py); `answer` is then its plain summary.
    person: a signed-in person on the dashboard (a one-time person grant) or a paired phone; only then is a
    draft card answered (ORCH-582, orch/ownerpick.py), whatever `by` and `via` say.
    expected_question_digest: question_digest of the question as the person was shown it; the answer is
    refused when the question is no longer that one, or could not be encoded. None: not checked (a caller that
    kept no digest, e.g. a relay record from before digests)."""
    if not tickets.VIA_RE.fullmatch(via):
        raise Refused("via must be a short word (a-z, 0-9, -), e.g. cli or dashboard.")
    if not text.strip():
        raise Refused("An answer needs text. Write it: orch answer <ticket> <question> '<answer>'")
    text = text.strip()

    person_click = by.startswith("human:") and (via != "cli" or not tickets.agent_tool())
    kept = None  # ORCH-5203: the name of the key a person pasted into this answer, kept for the ticket
    if person_click and decision is None:
        from orch import keepkey

        found = keepkey.in_answer(root, text)
        if found and _new_to_question(root, tid, qid, found[1]):
            if keepkey.keep_answer(root, found[0], found[1], tid, by):
                kept, text = found[0], found[2]  # the ticket, its history and the helper see the name only

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            raise Refused(
                f"Ticket {tickets.called(ticket)} has no question {qid}. "
                f"See its questions with: orch ticket show {tickets.called(ticket)}"
            )
        refuse_if_taken_back(q)
        if q["answer"] is not None:
            raise Refused(f"{qid} is already answered.")
        if isinstance(q.get("card"), dict) and not str(by).startswith("human:"):
            raise Refused(
                "This card waits for the owner; only they answer it. Wait for it with: orch review wait <id>"
            )
        _refuse_owner_only(q, person_click)
        if q.get("kind") == "sandbox:allow":  # ORCH-4383: it opens something for a helper
            from orch import sandbox_allow

            sandbox_allow.check_answer(root, tid, q, text, by, person)  # `via` is a word, never a proof
        ownerpick.refuse_card(q, person and str(by).startswith("human:"))
        if not ran and _claims_ran(q, text, decision):
            from orch import runcard

            raise Refused(runcard.OK_REFUSAL)
        if decision is None and isinstance(q.get("action"), dict) and "merge" in q["action"]:
            raise Refused(f"{qid} merges a pull request: answer it on the card (Merge or Not now).")
        if decision is None and isinstance(q.get("card"), dict) and q["card"].get("kind") == "link":
            # ORCH-7039: written words never put something live, only the card's own button
            raise Refused(f"{qid} puts something live: answer it with the buttons on its card.")
        if isinstance(q.get("action"), dict) and "add_workspace" in q["action"] and not person_click:
            raise Refused(f"{qid} adds a workspace to the chat: only the person answers it (Add or Not now).")
        if isinstance(q.get("action"), dict) and "triage" in q["action"] and not person_click:
            raise Refused(f"{qid} is the person's own pick for each ticket: only the person answers it.")
        if isinstance(q.get("action"), dict) and "manager" in q["action"] and not person_click:
            raise Refused(f"{qid} lets the Manager do something: only the person answers it.")
        if expected_question_digest is not None and (
            expected_question_digest == QUESTION_UNENCODABLE or question_digest(q) != expected_question_digest
        ):
            raise Refused(QUESTION_CHANGED.format(qid=qid))
        startnote.question_here(root, ticket["id"], q)  # ORCH-6680: as orch asked it
        ans = text
        for opt in q["options"]:  # an option matches case-insensitively: store its spelling; else free text
            if isinstance(opt, str) and opt.strip().casefold() == ans.casefold():
                ans = opt  # also an option stored with a space around it (asked before ask() stripped them)
                break
        if q.get("kind") == "update:request" and ans not in q["options"]:
            # orch acts on this answer by itself: other words would be read as a no (ORCH-5608)
            raise Refused(f"{qid} takes one of its answers only. Answer with: {' / '.join(q['options'])}")
        q["answer"], q["answered_by"], q["via"] = ans, by, via
        q["answered_at"] = (
            tickets.now()
        )  # when, whatever `via` says (a page shows "Answered on your phone 12:34")
        q.pop("device", None)
        if device := _device_of(by, via):
            q["device"] = device
        if person_click:  # a person's own click or terminal, not a helper writing human:<name> (usage:rule)
            q["person"] = True
        else:
            q.pop("person", None)
        if decision is not None:
            q["decision"], q["at"] = dict(decision), tickets.now()
        again = _start_when_again(ticket, q)
        if again is None:
            _release_wait(root, tid, ticket, qid)
        tickets.add_history(ticket, by, f"Answered {qid}: {ans}", via)
        if again is not None:
            tickets.add_history(ticket, "orch", again)
        if kept:
            tickets.add_history(
                ticket,
                by,
                f"Kept {kept} as a key for this ticket: the answer says [key {kept}] where it was. "
                f"The helper uses it with: orch secret env {kept} -- <command>",
            )
        _ideas_left(ticket, q, decision, by)
        history.created("answers", q)  # the answer point: this question, as answered, is core's own
        # A click on the dashboard or a phone is a person even when that server was started from a helper's
        # session (its environment then shows an agent tool, which only says who runs the CLI). #1354.
        if person_click and tickets.wont_do_yes(q, ans):
            for cid in tickets.checks_of(q):
                try:
                    item = tickets._item(ticket, cid)
                except Refused:
                    continue  # ORCH-5120: the step was removed meanwhile: the answer is kept, nothing to mark
                if not item.get("done") and not item.get("wont_do"):
                    tickets._mark_wont_do(ticket, item["id"], by, f"Answered yes to {qid}")
            _drop_step_questions(root, ticket, by)
        if person_click and (to := tickets._kind_yes(root, ticket, q, ans)):
            tickets._put_kind(ticket, to, by, said_yes=True)
        return q

    adding = person_click and _asks_to_add(root, tid, qid)
    if adding:
        from orch import (
            chat_groups,
        )  # saved before the answer: a crash after it still adds (on the next sync)

        chat_groups.note_add(root, tid, qid, by)
    try:
        res = tickets.apply_op(root, tid, op, by=by, person_click=person_click)
    except BaseException:
        if adding:
            chat_groups.add_done(root, tid, qid)
        if kept and not _answer_names(root, tid, qid, kept):  # written already: the key stays
            keepkey.drop_answer(root, kept, tickets.resolve(root, tid))
        raise
    q = res[1] if isinstance(res, tuple) else res
    if str(by).startswith("human:") and isinstance(q, dict):
        from orch import ticketchats  # answering is reading (ORCH-3018): read up to the question, everywhere

        ticketchats.mark_acted(root, tid, at=q.get("asked_at") or q.get("at"))
    if isinstance(q, dict) and isinstance(q.get("action"), dict) and "add_workspace" in q["action"]:
        from orch import chat_groups  # the person's Add on an ask-to-add card adds the workspace

        chat_groups.add_from_answer(root, tid, q, by)
        chat_groups.add_done(root, tid, qid)
    if (
        isinstance(q, dict)
        and isinstance(q.get("action"), dict)
        and "start_when" in q["action"]
        and q.get("kind") == "wait:start-when"
    ):
        from orch import startwhen  # ORCH-4060: Start anyway, Drop it too, Remove the wait

        startwhen.after_answer(root, tid, q, by)
    if isinstance(q, dict) and isinstance(q.get("action"), dict) and "triage" in q["action"]:
        from orch import triagerules  # ORCH-4983: the person's pick for each line of triage's card

        triagerules.after_answer(root, tid, q, by)
    if isinstance(q, dict) and isinstance(q.get("action"), dict) and "manager" in q["action"]:
        from orch import managerrights  # ORCH-4695: on a yes the facts are checked again, then it is done

        managerrights.after_answer(root, tid, q, by)
        if isinstance(res, tuple):
            res = (tickets.load(root, tid), q)
    if isinstance(q, dict) and q.get("kind") == "sandbox:allow":
        from orch import sandbox_allow

        sandbox_allow.after_answer(root, tickets.resolve(root, tid), q, by)
    return res


def _new_to_question(root: Path, tid: str, qid: str, value: str) -> bool:
    """Is `qid` there, still without an answer, and without `value` in its own text or options? Asked before
    a pasted key is kept for it (ORCH-5203): a key the question shows is on the ticket already."""
    try:
        t = tickets.load(root, tickets.resolve(root, tid))
    except (Refused, OSError, ValueError):
        return False
    q = next((x for x in t.get("questions", []) if x.get("id") == qid), None)
    if not isinstance(q, dict) or q.get("answer") is not None:
        return False
    return value not in json.dumps(q, ensure_ascii=False)


def _answer_names(root: Path, tid: str, qid: str, name: str) -> bool:
    """Does the saved answer of `qid` say [key <name>]? Unreadable counts as yes: a key is never lost."""
    try:
        t = tickets.load(root, tickets.resolve(root, tid))
    except (Refused, OSError, ValueError):
        return True
    q = next((x for x in t.get("questions", []) if x.get("id") == qid), None)
    return f"[key {name}]" in str((q or {}).get("answer") or "")


def _asks_to_add(root: Path, tid: str, qid: str) -> bool:
    try:
        t = tickets.load(root, tid)
    except (Refused, OSError, ValueError):
        return False
    q = next((x for x in t.get("questions", []) if x.get("id") == qid), None)
    return isinstance(q, dict) and isinstance(q.get("action"), dict) and "add_workspace" in q["action"]


def _claims_ran(q: dict, text: str, decision: dict | None) -> bool:
    """A run card (ORCH-848) answered yes in any form other than the run itself: "I ran it", an approve or
    use decision, or anything that is not one of its other answers (no_label, its options)."""
    card = q.get("card")
    if not (isinstance(card, dict) and card.get("kind") == "run"):
        return False
    if isinstance(decision, dict):
        said = " ".join(str(decision.get("summary") or text).split()).casefold()
        return decision.get("action") in ("approve", "use", "use_with_changes") or "ran it" in said

    def norm(v: str) -> str:
        return " ".join(v.split()).casefold()

    from orch import runcard

    said = norm(text)
    no = card.get("no_label")
    # the one other answer: orch's own words (runcard.NO_LABELS), never the question's options or free text
    return not (isinstance(no, str) and no in runcard.NO_LABELS and said == norm(no))


def mark_question_sent(root: Path, tid: str, qid: str, by: str = "orch", missing: int | None = None) -> None:
    """Record when a question went to the person's phones (questions[].sent_at, once): one quiet write under
    the ticket lock; a question that is gone or already marked changes nothing. `missing` (a card): how many
    of its pictures did not go to the phones (questions[].phone_missing, left out at 0; a card sent again
    updates it)."""

    def op(ticket):
        q = next((x for x in ticket["questions"] if x["id"] == qid), None)
        if q is None:
            return tickets.NO_WRITE
        n = missing if isinstance(missing, int) and not isinstance(missing, bool) and missing > 0 else 0
        if q.get("sent_at") and q.get("phone_missing", 0) == n:
            return tickets.NO_WRITE
        q.setdefault("sent_at", tickets.now())
        if n:
            q["phone_missing"] = n
        else:
            q.pop("phone_missing", None)
        return q

    tickets.apply_op(root, tid, op, by=by)


def record_answered(
    root: Path, tid: str, entry: dict, by: str, via: str, *, replaces: str | None = None, person: bool = False
) -> dict:
    """Append one already-answered questions[] entry (a Review stack decision that was not an open question:
    a Test results card, or a changed answer). Nothing is overwritten: with `replaces` the old entry only gets
    decision.replaced_by. One apply_op, one history line "Answered <qid>: <summary>"."""
    if not tickets.VIA_RE.fullmatch(via):
        raise Refused("via must be a short word (a-z, 0-9, -), e.g. cli or dashboard.")
    if not isinstance(entry.get("answer"), str) or not entry["answer"].strip():
        raise Refused("An answer needs text. Write it: orch answer <ticket> <question> '<answer>'")
    if isinstance(entry.get("card"), dict) and not str(by).startswith("human:"):
        raise Refused(
            "This card waits for the owner; only they answer it. Wait for it with: orch review wait <id>"
        )
    ownerpick.refuse_card(entry, person and str(by).startswith("human:"))
    person_click = str(by).startswith("human:") and (via != "cli" or not tickets.agent_tool())  # as answer()

    def op(ticket):
        old = None
        if replaces is not None:
            old = next((x for x in ticket["questions"] if x["id"] == replaces), None)
            if old is None or old.get("answer") is None:
                raise Refused(f"Ticket {tid} has no answered question {replaces}.")
            if (old.get("decision") or {}).get("replaced_by"):
                raise Refused(f"{replaces} was already replaced by a newer answer.")
        q = {
            "answer": None,
            "answered_by": None,
            "via": None,  # fixed key order, like ask()
            **{k: v for k, v in entry.items() if k not in ("id", "answered_by", "via", "at")},
        }
        q = {"id": tickets._next_id(ticket["questions"], "q"), **q}
        q["answer"], q["answered_by"], q["via"], q["at"] = entry["answer"], by, via, tickets.now()
        q["answered_at"] = q["at"]
        if replaces is not None:
            q["decision"] = {**(q.get("decision") or {}), "replaces": replaces, "replaced_by": None}
            old["decision"] = {**(old.get("decision") or {}), "replaced_by": q["id"]}
        ticket["questions"].append(q)
        tickets.add_history(ticket, by, f"Answered {q['id']}: {q['answer']}", via)
        history.created("answers", q)
        if old is not None and person_click:
            tickets._follow_changed_answer(ticket, old, q, by)
        return q

    return tickets.apply_op(root, tid, op, by=by, person_click=person_click)[1]


from orch import tickets  # noqa: E402  (see the module text above)
