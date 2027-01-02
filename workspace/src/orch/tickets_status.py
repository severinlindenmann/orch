"""A ticket's status and what it waits for: finishing, Review and its answers, helper stopped, due and stuck,
waits and sub-tickets (ORCH-4927, moved out of tickets.py).

Callers keep saying tickets.<name>: tickets.py imports every name of this module. What another file of the
tickets owns, and what tests replace on tickets, is asked here as `tickets.<name>`. `tickets` is imported at
the bottom: tickets.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import config, history, ownerpick
from orch.errors import Refused


def reads_a_pull(ticket: dict) -> bool:
    """A review ticket orch made itself (a security review, the Reviewer's second look): the pull request it
    links is the one it reads, never its own work."""
    from orch import lookreview, secreview  # both import this module

    return str(ticket.get("title") or "").startswith((secreview.TITLE.split("#")[0], lookreview.TITLE))


def unmerged_pulls(ticket: dict) -> list[str]:
    """ORCH-5893: the ticket's linked pull requests still to be merged, as orch last saw them: its
    work has not arrived, so it is not Done yet. None for a review orch made itself (reads_a_pull): that merge
    waits for the review. One GitHub does not find is nothing to wait for."""
    if reads_a_pull(ticket):
        return []
    out: list[str] = []
    for r in ticket.get("refs") or []:
        if not isinstance(r, dict) or r.get("kind") != "github-pr":
            continue
        m = tickets.PR_WAIT_URL.match(str(r.get("url") or "").strip())
        if m and r.get("status") not in (*tickets.PR_FINAL, "not found") and m.group(0) not in out:
            out.append(m.group(0))
    return out


def unmerged_text(urls: list[str]) -> str:
    """ "pull request #12 is not merged yet", or how many."""
    if len(urls) == 1:
        return f"pull request #{urls[0].rsplit('/', 1)[-1]} is not merged yet"
    return f"{len(urls)} pull requests are not merged yet"


PULL_WAIT_MESSAGE = (
    "Not merged yet, so not Done: the ticket waits for the pull request and a helper finishes it after the "
    "merge. Nothing more to do now."
)


def _waits_on_open_pulls(root: Path, ticket: dict, by: str) -> bool:
    """ORCH-6147: a helper finished a ticket whose pull request is still open. It is not Done (ORCH-5893), so
    orch sets the wait itself (True): a refusal that only named `orch wait` came after instructions that say
    to queue the pull request and finish. Refused as before when nothing here can wake that wait."""
    pulls = unmerged_pulls(ticket)
    if not pulls:
        return False
    try:
        tickets._check_pr_wait(root, ticket, pulls[0])
    except Refused:
        pass
    else:
        wait_for = {"kind": "pr", "ref": pulls[0]}
        if ticket.get("waiting_on") != wait_for:  # asked again while it waits: no second line
            ticket.pop("waits", None)
            ticket["waiting_on"] = wait_for
            history.created("waits", wait_for)  # ORCH-5175: set on this computer
            number = pulls[0].rsplit("/", 1)[-1]
            tickets.add_history(ticket, by, f"{by} sent it on; it waits for pull request #{number}")
        return True
    key = ticket.get("key") or ticket.get("id") or "<ticket>"
    # ORCH-6229: nothing can wake a pull request wait here, so never advise one: orch would refuse it
    later = f"orch wait {key} --until <time>"
    merged = f"orch ref set {key} {pulls[0]} --status merged"
    raise Refused(
        f"Not done: {unmerged_text(pulls)}, and nothing here tracks that. Wait for a time: {later}. "
        f"Merged or closed already: {merged}",
        hint=f"{later}\nMerged or closed already: {merged}",
    )


def _check_not_too_early(root: Path, ticket: dict) -> None:
    """An agent never finishes a ticket while its own question is open or a person's new input has not
    reached it yet: that work is not done (round 8 Nov: "never close a ticket too early")."""
    open_ = tickets.open_questions(ticket)
    if open_:
        raise Refused(
            f"Not done: {', '.join(open_)} is not answered yet. Wait for the answer.",
            hint="orch ticket status <ticket> waiting\n"
            f'The question no longer matters: orch ask <ticket> --take-back {open_[0]} "<why>"',
        )
    from orch import runs  # runs imports tickets

    tid = ticket["id"]
    if runs.unread_for_finish(root, tid):
        ref, rec = ticket.get("key") or tid, runs.read(root, tid)
        if rec and os.environ.get("ORCH_RUN") == rec.get("run"):
            raise Refused(
                f"Not done: new input for {ref} has not reached you yet; read it with: orch run input {ref}"
            )
        raise Refused(
            f"Not done: new input for {ref} has not been read yet; you can read it with: "
            f"orch run input {ref} and then go on."
        )


GENERAL_REFUSAL = "The Chat is not a ticket: it is never finished, dropped or reopened."
MANAGER_REFUSAL = "The Manager is not a ticket: it is never finished, dropped or reopened."
SESSION_REFUSAL = "A session without a ticket is not a ticket: it is never finished, dropped or reopened."


def hidden_kind(ticket: dict) -> str | None:
    """'general' (Chat), 'manager', or a session without a ticket ('empty' helper, 'terminal'; ORCH-364) for
    the hidden tickets that hold a conversation, never a piece of work: no status moves, never Working. None
    for every other ticket."""
    if ticket.get("general") is True:
        return "general"
    if ticket.get("manager") is True:
        return "manager"
    if ticket.get("session") in tickets.HIDDEN_SESSIONS:
        return str(ticket["session"])
    return None


def is_hidden(ticket) -> bool:
    """A hidden ticket (Chat, Manager, a session without a ticket): never in the ticket list."""
    return isinstance(ticket, dict) and hidden_kind(ticket) is not None


def _hidden_refusal(ticket: dict) -> str:
    kind = hidden_kind(ticket)
    return (
        MANAGER_REFUSAL
        if kind == "manager"
        else SESSION_REFUSAL
        if kind in tickets.HIDDEN_SESSIONS
        else GENERAL_REFUSAL
    )


GENERAL_REFUSED = (
    "open",
    "review",
    "done",
    "dropped",
    "active",
)  # finish, reopen, Working; waiting and ready stay


DRAFT_TO_CHECK = "a ticket with a draft, mockup or design waits for the owner's review"


PREPARE_NO_STATUS = (
    "This ticket is being prepared: Prepare never changes its status. It stays in Backlog until a person "
    "starts it."
)


def _preparing_agent(root: Path, tid: str, by: str, person: bool = False) -> bool:
    """A helper (not a person) acts on a ticket a prepare-only run works on now (ORCH-741)."""
    if person or not (tickets.agent_tool() or by.startswith("agent:")):
        return False
    from orch import prepare

    return prepare.running_prepare(root, tid)


def finish_status(
    root: Path, ticket: dict, status: str, by: str, person: bool = False, no_picture: str | None = None
) -> tuple[str, str]:
    """_finish_target, then ORCH-4328: an agent's visual work moves to Review only with a picture of the
    result (never the person's own picture or a before picture)."""
    old = ticket.get("status")
    target, actor = _finish_target(root, ticket, status, by, person)
    if target in ("review", "done") and actor.startswith("agent:") and old not in ("review", "done"):
        _check_result_pictures(root, ticket, actor, no_picture)
        _check_proof(root, ticket, actor)
    elif no_picture is not None:
        _clean_no_picture(no_picture)
    return target, actor


def _clean_no_picture(reason: str) -> str:
    from orch import pictures

    if reason not in pictures.NO_PICTURE:
        raise Refused("--no-picture is one of: " + ", ".join(pictures.NO_PICTURE) + ".")
    return reason


def _check_result_pictures(root: Path, ticket: dict, by: str, no_picture: str | None) -> None:
    """ORCH-4328 (owner picked plan A on ORCH-3588): refused (exit 2) when the work is visual and no task or
    card shows the result; `--no-picture ci-only|not-visible-yet` lets it through with that reason in red on
    Review. Pictures on no task are named only in that refusal (ORCH-4726): once a task shows the result, the
    others are on the Files tab and need no warning."""
    from orch import pictures

    if no_picture is not None:
        _clean_no_picture(no_picture)
    res = pictures.check(root, ticket)
    key = ticket.get("key") or ticket["id"]
    if res["visual"] and not res["results"]:
        if not no_picture:
            raise Refused(pictures.refusal(res, key))
        kind = kind_label(ticket)
        same = sum(
            1
            for t in tickets.list_all(root)
            if t.get("id") != ticket["id"] and isinstance(t.get("no_picture"), dict) and kind_label(t) == kind
        )
        ticket["no_picture"] = {"reason": no_picture, "by": by[:100], "at": tickets.now()}
        count = f" ({same + 1} {kind} tickets without one so far)" if same else ""
        tickets.add_history(ticket, by, f"{NO_PICTURE_LINE}{pictures.NO_PICTURE[no_picture]}{count}")
        return
    if res["results"]:
        ticket.pop("no_picture", None)


def _check_proof(root: Path, ticket: dict, by: str) -> None:
    """ORCH-4329 stage 1: the must-proofs of the kind of work. Missing ones send the work back at once
    (exit 2, one round on the counter the reviewers share); out of rounds it goes on with the points marked.
    The points land on the ticket for its Review card either way."""
    from orch import proofcheck, reviewer

    if proofcheck.by_program(root, ticket, by):
        ticket.pop("proof_check", None)  # never an older check's points on the card
        return
    res = proofcheck.check(root, ticket)
    tid = ticket["id"]
    done = reviewer.rounds(root, tid)
    if res["missing"] and not reviewer.out_of_rounds(done):
        n = reviewer.add_round(root, tid)  # its own file: kept although the move is refused
        raise Refused(proofcheck.refusal(res, ticket.get("key") or tid, n), hint=proofcheck.hint(res, ticket))
    ticket["proof_check"] = proofcheck.record(ticket, res, tickets.now(), done if res["missing"] else 0)
    text = res["line"]
    if res["missing"]:
        said = reviewer.sent_back_text(done)
        text += f" {said[:1].upper()}{said[1:]}: it is yours now."
    tickets.add_history(ticket, by, text[: proofcheck.LINE_MAX])


NO_PICTURE_LINE = "No picture of the result: "


def kind_label(ticket: dict) -> str:
    k = tickets.kind(ticket)
    return tickets.KINDS[k] if k else "unsorted"


def _waits_on_open_kids(root: Path, ticket: dict, by: str) -> bool:
    """ORCH-4302: a helper finished a ticket whose sub-tickets are still open: it stays in sight and waits for
    them (True); the last sub-ticket sends it on (kids_finished)."""
    kids = kids_count(root, ticket["id"])
    if not kids["open"]:
        return False
    if not waits_for_kids(ticket):  # asked again while it waits: no second line
        ticket["waiting_on"] = {"kind": "tickets", "ref": ticket["id"]}
        tickets.add_history(ticket, by, f"{by} sent it on; {KIDS_WAIT.format(**kids)}")
    return True


def _finish_target(root: Path, ticket: dict, status: str, by: str, person: bool = False) -> tuple[str, str]:
    """person: a signed-in person (the dashboard's one-time grant); only then does a ticket that carries a
    draft become Done (ORCH-582). An agent's Done goes to Review instead, also with agents may finish on."""
    if status != ticket.get("status") and _preparing_agent(root, ticket["id"], by, person):
        raise Refused(PREPARE_NO_STATUS)  # every status write of set_status and patch passes here
    if hidden_kind(ticket) and status in GENERAL_REFUSED:  # the ONE status guard (agent, person, wrapper)
        raise Refused(_hidden_refusal(ticket))
    if tickets.agent_tool():  # an agent in the environment counts as an agent whatever --by says
        by = "agent:" + str(tickets.agent_tool())
    finishing = status in ("done", "review") and by.startswith("agent:") and ticket["status"] != status
    if finishing and ticket["status"] not in CLOSED and permanent(ticket):  # ORCH-7035
        _check_not_too_early(root, ticket)
        if status == "done":
            tickets._check_can_finish(ticket, root)
        return _rest(ticket, by, f"{by} finished its work"), by
    if status == "done" and ticket["status"] != "done" and ownerpick.carries_draft(ticket):
        if by.startswith("agent:"):
            _check_not_too_early(root, ticket)
            tickets._check_can_finish(ticket, root)
            if _waits_on_open_kids(root, ticket, by):  # ORCH-4615: a draft epic waits like any other
                return "waiting", by
            line = f"{by} finished the work and sent it to Review: {DRAFT_TO_CHECK}"
            tickets.add_history(ticket, by, line, moved=(ticket["status"], "review"))
            return "review", by
        ownerpick.refuse_ticket(ticket, person)
    if status in ("done", "review") and by.startswith("agent:") and ticket["status"] != status:
        _check_not_too_early(root, ticket)
        if status == "done":
            tickets._check_can_finish(ticket, root)
        if _waits_on_open_kids(root, ticket, by):
            return "waiting", by
    if status == "waiting" and by.startswith("agent:") and not hidden_kind(ticket):
        _check_waits_on_something(root, ticket)
    if status == "done" and by.startswith("agent:"):
        tickets._check_can_finish(ticket, root)
        if not config.agents_may_finish(root):
            line = f"{by} finished the work and sent it to Review"
            tickets.add_history(ticket, by, line, moved=(ticket["status"], "review"))
            return "review", by
        if ticket["status"] != "done":
            if _waits_on_open_pulls(root, ticket, by):  # ORCH-5893: only here it would really be Done
                return "waiting", by
    return status, by


WAITING_NO_REASON = (
    "Waiting needs something to wait on, or the person sees Waiting with no reason. "
    "Blocked or need an answer: "
    'orch ask {key} "<what blocks you and what you need>" --option "<answer>" --option "<other answer>" '
    '--recommend "<answer>". Waiting for a time: orch wait {key} --until {time}.'
)


PROMISED = (
    "Only if your person promised to send you something: "
    'orch ask {key} "Please send what you promised here" --option "I sent it" --option "I cannot send it" '
    '--recommend "I sent it" (it stays on their Home, and their answer starts you again; '
    "name the thing in the question)."
)


def _promise_hint(root: Path, ticket: dict) -> str:
    """#6572: the newest answer is a person's and can be a promise ("I will send you a photo"). The wait for
    it is a question: Home and the ticket then say that it waits for the person. "" without such an answer."""
    shown = history.shown_ticket(root, ticket)  # a person only where this computer can prove it
    said = [q for q in shown.get("questions") or [] if isinstance(q, dict) and q.get("answered_at")]
    last = max(said, key=lambda q: str(q["answered_at"]), default={})
    if not str(last.get("answered_by") or "").startswith("human:"):
        return ""
    return PROMISED.format(key=ticket.get("key") or ticket.get("id") or "<id>")


def _check_waits_on_something(root: Path, ticket: dict) -> None:
    """ORCH-602: an agent moves its ticket to Waiting only with a question, a time or a thing to wait on.
    A helper blocked by its tool's sandbox set Waiting with only a summary line (ORCH-548, ORCH-549, 18 Nov):
    the ticket sat in Waiting with no card and no reason shown. A person may still set Waiting by hand."""
    if ticket.get("waiting_on") or tickets.open_questions(ticket):
        return
    from orch import watch  # it imports tickets

    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%dT09:00")
    # the reason first: a helper acts on what it reads first, and problem reports keep only the start
    said = (
        WAITING_NO_REASON.format(key=ticket.get("key") or ticket.get("id") or "<id>", time=tomorrow),
        watch.waiting_hint(root, ticket),
        _promise_hint(root, ticket),
    )
    raise Refused(" ".join(part.strip() for part in said if part))


AGENT_FINISH_TEXT = "finished by the helper (helpers may finish is on)"


def _note_agent_finish(ticket: dict, actor: str) -> None:
    """The ticket is becoming Done: when an agent does it (only with `agents_may_finish`, decided in
    finish_status), the history says why it could."""
    if actor.startswith("agent:"):
        tickets.add_history(ticket, actor, AGENT_FINISH_TEXT)


def note_history(root: Path, tid: str, by: str, text: str, via: str | None = None) -> None:
    """One history line, nothing else changes (e.g. a phone answer that was too late)."""
    tickets.apply_op(root, tid, lambda ticket: tickets.add_history(ticket, by, text, via), by=by)


def accept_review(
    root: Path, tid: str, by: str, via: str = "phone", *, person: bool = False, open_kids: int = 0
) -> dict:
    """A person accepts a ticket in Review: Review -> Done, like the dashboard's Accept. Refused for an agent
    (an agent in the environment, or any `by` that is not human:) and when the ticket is not in Review, so a
    second accept is refused. The relay's phone path calls it for an answer to the current review question
    (relay._apply_review_answer). person: a signed-in person or a paired phone; a ticket that carries a draft
    is accepted only then, checked under the ticket's lock (ORCH-582). open_kids: how many open sub-tickets
    the person was shown on the button they pressed; another number than now is refused (ORCH-4615)."""
    if not by.startswith("human:") or tickets.agent_tool():
        raise Refused("Only a person can accept.")

    def op(ticket):
        if hidden_kind(ticket):
            raise Refused(_hidden_refusal(ticket))
        if ticket["status"] != "review":
            raise Refused(
                "This ticket is not waiting for your review. See what is: orch ticket list --status review"
            )
        ownerpick.refuse_ticket(ticket, person)
        kids = kids_count(root, ticket["id"])
        if kids["open"] != open_kids:
            raise Refused(
                f"{kids_open_text(kids)}. Look at the card again, then answer."
                if kids["open"]
                else "Its sub-tickets are finished now. Look at the card again, then answer."
            )
        ticket["status"] = "done"
        ticket["waiting_on"] = None
        tickets.add_history(ticket, by, "Status review -> done", via)
        if kids["open"]:
            tickets.add_history(ticket, by, f"Closed with {kids_open_text(kids)}; they stay open", via)

    return tickets.apply_op(root, tid, op, by=by)[0]  # apply_op takes the copy away (worktrees.on_closed)


REVIEWER = "agent:reviewer"  # the Reviewer role (reviewer.py): acts for the owner, never as a person
REVIEWER_VIA = "reviewer"
ACCEPTED_LINE = "Accepted for you by the Reviewer: "
SENT_BACK_LINE = "Sent back by the Reviewer: "
AUTO_SENT_BACK_LINE = "Sent back by the Auto Reviewer: "  # autoreview.py writes it; runs: seen input
CHANGES_LINE = "Asked for changes: "  # how a person's change request reads in History (runs: seen input)


def accepted_by_reviewer(root: Path, ticket: dict) -> bool:
    """Done, and the line that made it Done is the Reviewer's (the owner may still send it back)."""
    if ticket.get("status") != "done":
        return False
    for h in reversed(history.lines(root, ticket)):
        if isinstance(h, dict) and re.fullmatch(r"Status \w+ -> done", str(h.get("text", ""))):
            return h.get("by") == REVIEWER
    return False


def accept_for_owner(
    root: Path, tid: str, reasons: str, auto: str | None = None, if_revision: int | None = None
) -> dict:
    """The Reviewer accepts a ticket in Review for the owner (Review -> Done), only while the owner turned it
    on (`workflow.reviewer`), every task is done with evidence and no question waits. The history says who did
    it and why: a role acting for the owner, not a second approver (R4.1). The owner can send it back.
    auto: the Auto Reviewer's point-by-point line (ORCH-425): then its switch or Away mode must be on, the
    ticket
    must still be the revision it looked at, and ownerpick.refuse_auto runs inside the write."""
    from orch import autoreview

    if auto is not None and not autoreview.active(root):
        raise Refused("The Auto Reviewer is off here. Turn it on on the Review page.")
    if auto is None and not config.reviewer_on(root):
        raise Refused("The Reviewer is off here. Turn it on: orch config set workflow.reviewer on")
    why = _one_line(reasons)

    def op(ticket):
        if hidden_kind(ticket):
            raise Refused(_hidden_refusal(ticket))
        if ticket["status"] != "review":
            raise Refused("This ticket is not in Review any more. Look at it again to see where it is now.")
        ownerpick.refuse_ticket(
            ticket, person=False
        )  # ORCH-582: a draft is the owner's, never the Reviewer's
        if auto is not None:
            ownerpick.refuse_auto(ticket, root)  # Human review needed on: never the Auto Reviewer's
        tickets._check_can_finish(ticket, root)
        if permanent(ticket):  # ORCH-7035
            raise Refused("A permanent ticket is not closed as finished work.")
        if tickets.open_questions(ticket):
            raise Refused("A question on this ticket still waits for an answer.")
        kids = kids_count(root, ticket["id"])
        if kids["open"]:  # ORCH-4615: only a person closes a ticket over its open sub-tickets
            raise Refused(f"{kids_open_text(kids)}: only a person closes it before they are finished.")
        ticket["status"] = "done"
        ticket["waiting_on"] = None
        if auto is not None:
            tickets.add_history(ticket, REVIEWER, auto, REVIEWER_VIA)
        tickets.add_history(ticket, REVIEWER, "Status review -> done", REVIEWER_VIA)
        line = autoreview.AUTO_ACCEPTED_LINE if auto is not None else ACCEPTED_LINE
        tickets.add_history(ticket, REVIEWER, line + why, REVIEWER_VIA)

    return tickets.apply_op(root, tid, op, by=REVIEWER, if_revision=if_revision)[0]


def _undo_person(by: str) -> None:
    if not by.startswith("human:") or tickets.agent_tool():
        raise Refused("Only a person can undo what the Reviewer did.")


def undo_reviewer_accept(root: Path, tid: str, by: str) -> dict:
    """ORCH-425: a person undoes the Reviewer's accept: Done -> Review, with Human review needed on, so
    neither
    the Auto Reviewer nor Away mode accepts it again (the plain Reviewer looks at it again only when it
    changes).
    Refused when the ticket is no longer Done by the Reviewer's line (a person decided since)."""
    from orch import autoreview

    _undo_person(by)

    def op(ticket):
        if not accepted_by_reviewer(root, ticket):
            raise Refused("This ticket is not Done by the Reviewer any more, so there is nothing to undo.")
        ticket["status"] = "review"
        ticket.pop("human_review", None)
        tickets.add_history(ticket, by, "Status done -> review")
        tickets.add_history(ticket, by, autoreview.UNDONE_LINE + "the Reviewer's accept; back in Review "
                    "for you, with “I review the result” on.")  # fmt: skip

    return tickets.apply_op(root, tid, op, by=by)[0]


def undo_reviewer_send_back(root: Path, tid: str, cid: str, by: str) -> dict:
    """ORCH-425: a person undoes the Reviewer's send-back before a helper took it: the Reviewer's task goes
    (the
    history keeps it), the ticket is in Review again with Human review needed on. The caller took the queued
    note away (autoreview._undo_send_back)."""
    from orch import autoreview

    _undo_person(by)

    def op(ticket):
        item = next((c for c in ticket["checklist"] if c.get("id") == cid), None)
        was = ticket["status"]
        if item is None or item.get("done") or was not in ("ready", "open"):
            raise Refused("A helper already took what the Reviewer asked, so it cannot be undone.")
        ticket["checklist"] = [c for c in ticket["checklist"] if c.get("id") != cid]
        ticket["status"] = "review"
        ticket.pop("human_review", None)
        tickets.add_history(ticket, by, f"Status {was} -> review")
        what = _one_line(item.get("text"), 120)
        tickets.add_history(ticket, by, autoreview.UNDONE_LINE + f"the Reviewer's send-back ({what}); "
                    "back in Review for you, with “I review the result” on.")  # fmt: skip

    return tickets.apply_op(root, tid, op, by=by)[0]


def _one_line(text: str, limit: int = 300) -> str:
    return " ".join(str(text or "").split())[:limit]


def ask_for_changes(
    root: Path,
    tid: str,
    text: str,
    by: str,
    *,
    via: str | None = None,
    phone: str | None = None,
    pid: str | None = None,
    guard=None,
    if_revision: int | None = None,
    line: str | None = None,
    extra: str | None = None,
) -> dict:
    """A person sends a Review ticket back with a note, in ONE step: the note becomes a task, the ticket is
    Ready (Working only when a run claims it) and the note is queued as the person's own input, so the
    automation host starts exactly one run for it (a person's pending input is what starts runs; #287).
    A ticket the Reviewer accepted for the person (Done) can be sent back the same way.
    The Reviewer itself (by REVIEWER) sends a Review ticket back once when work is missing (reviewer.py).
    The Auto Reviewer (ORCH-425) passes `guard` (ownerpick.refuse_auto, run inside the write), the revision it
    looked at, its own history `line` and its point-by-point line (`extra`)."""
    role = by == REVIEWER
    if (guard or if_revision is not None or line or extra) and not role:
        raise Refused("Only the Reviewer sends back this way.")
    if not role and (not by.startswith("human:") or tickets.agent_tool()):
        raise Refused("Only a person can ask for changes.")
    note = (text or "").strip()
    if not note:
        raise Refused("Say what should change.")
    if len(note) > 2000:
        raise Refused("A note for changes is at most 2000 characters.")
    from orch import phone_results

    short = phone_results.cut_hidden(root, note, 200)

    def may_send_back(ticket) -> bool:
        return ticket["status"] == "review" or (not role and accepted_by_reviewer(root, ticket))

    def op(ticket):
        if not may_send_back(ticket):
            raise Refused("This ticket is not waiting for your review.")
        if guard is not None:
            guard(ticket)
        item = {"id": tickets._next_step_id(root, ticket), "text": note, "done": False, "evidence": []}
        if not role:
            item["origin"] = "change_request"  # structured: the dashboard shows "You asked: <note>"
        ticket["checklist"].append(item)
        ticket["status"] = "ready"  # any wait the ticket has is not this review's: left as it is
        if extra:
            tickets.add_history(ticket, by, extra, REVIEWER_VIA)
        said = line or (SENT_BACK_LINE if role else CHANGES_LINE)
        tickets.add_history(ticket, by, said + short, REVIEWER_VIA if role else via)

    from orch import runs  # runs imports tickets

    if not may_send_back(tickets.load(root, tid)):
        raise Refused("This ticket is not waiting for your review.")
    # Queue the note first, then commit the ticket: a failure of either leaves nothing half done.
    item = runs.pending_add(
        root,
        tid,
        by,
        "event" if role else "message",
        note,
        REVIEWER_VIA if role else via or tickets.env_via(),
        pid,
        phone=phone,
    )
    try:
        return tickets.apply_op(root, tid, op, by=tickets.SYSTEM, if_revision=if_revision)[0]
    except BaseException:
        runs.pending_discard(root, tid, item["id"])
        raise


def mark_working(root: Path, tid: str, by: str, agent_label: str) -> None:
    def op(ticket):
        if hidden_kind(ticket):
            return tickets.NO_WRITE
        was_started = ticket.get("started") is True
        ticket["started"] = True
        w = ticket.get("waiting_on") or {}
        if ticket["status"] not in ("open", "ready", "review") and not (
            ticket["status"] == "waiting"
            and (w.get("start") is True or w.get("signin") is True or isinstance(w.get("hold"), str))
        ):  # a start that was waiting for a sign-in (wait_for_start, wait_for_signin) or held by an add-on
            # (startask.hold, ORCH-4047) is Working again
            return tickets.NO_WRITE if was_started else None
        ticket["status"] = "active"
        ticket["waiting_on"] = None
        tickets.add_history(ticket, by, f"{agent_label} started")

    try:
        tickets.apply_op(root, tid, op, by=tickets.SYSTEM)
    except (Refused, FileNotFoundError):
        if tickets.ticket_path(root, tid).exists():
            raise


def start_refused(
    root: Path, tid: str, by: str, before: dict, agent_label: str, why: str, still_running
) -> None:
    """orch refused a start after mark_working: the ticket goes back to where it was (ORCH-6783). `before`:
    the ticket as read before the claim. still_running() is asked under the ticket lock: a run that started
    meanwhile wins."""

    def op(ticket):
        if hidden_kind(ticket) or still_running():
            return tickets.NO_WRITE
        moved = ticket["status"] == "active" and before["status"] != "active"
        if not moved and ticket.get("started") == before.get("started"):
            return tickets.NO_WRITE
        if moved:
            ticket["status"], ticket["waiting_on"] = before["status"], before.get("waiting_on")
        if "started" in before:
            ticket["started"] = before["started"]
        else:
            ticket.pop("started", None)
        tickets.add_history(ticket, by, f"{agent_label} did not start: {' '.join(why.split())[:200]}")

    tickets.apply_op(root, tid, op, by=by)


STOPPED_TEXT = "The helper stopped before the work was finished. Continue goes on where it left off."
# ORCH-235: a ticket moved to Working by hand that no helper ever started is To do again,
# without claiming one ran
NOT_STARTED_TEXT = "No helper started on it, so it is back in To do. Press Start to begin."


def agent_stopped(
    root: Path, tid: str, by: str, still_running=None, say: bool = True, text: str | None = None
) -> bool:
    """No agent works on the ticket any more: a Working ticket is Ready again (Working is shown only while
    an agent runs). still_running() is asked under the ticket lock, so a run that started meanwhile wins.
    Returns True when the ticket was moved."""

    def op(ticket):
        if hidden_kind(ticket):
            return tickets.NO_WRITE
        if ticket["status"] != "active" or (still_running is not None and still_running()):
            return tickets.NO_WRITE
        left = waits_of(ticket)
        if left:  # ORCH-4656: one of several waits woke it; the run ended, it waits on the others again
            ticket["status"], ticket["waiting_on"] = "waiting", wait_head(left)
            tickets.add_history(ticket, by, "Waiting again " + "; ".join(wait_words(w, root) for w in left))
            return True
        if ticket.get("checklist") and children_wait(root, ticket):
            # ORCH-4615: its own steps are done and only its sub-tickets are open: it waits for them. As Ready
            # the dispatcher started a helper on it again and again with nothing to do.
            ticket["status"], ticket["waiting_on"] = "waiting", {"kind": "tickets", "ref": ticket["id"]}
            kids = kids_count(root, ticket["id"])
            tickets.add_history(ticket, by, f"The helper stopped; {KIDS_WAIT.format(**kids)}")
            return True
        if permanent(ticket) and isinstance(ticket.get("rests_on"), dict):
            ticket["status"] = _rest(ticket, by, "The helper stopped")
            return True
        ticket["status"] = "ready"
        ticket["waiting_on"] = None
        if say:
            tickets.add_history(ticket, by, text or STOPPED_TEXT)
        return True

    try:
        return tickets.apply_op(root, tid, op, by=tickets.SYSTEM)[1] is True
    except (Refused, FileNotFoundError):
        if tickets.ticket_path(root, tid).exists():
            raise
        return False


def wait_for_start(root: Path, tid: str, reason: str, by: str) -> None:
    """The agent is not up (it needs a sign-in, or failed to start): the ticket is Waiting with that reason,
    never Working. Only a Working ticket is moved."""

    def op(ticket):
        if ticket["status"] != "active":
            return tickets.NO_WRITE
        ticket["status"] = "waiting"
        ref = (reason.strip() or "The helper did not start")[:200]
        ticket["waiting_on"] = {"kind": "external", "ref": ref, "start": True}
        history.created("waits", ticket["waiting_on"])  # ORCH-5298: set on this computer (renew.go_on asks)
        if by.startswith("agent:") and by[6:].strip():  # ORCH-4159: the page names the helper that ran
            ticket["waiting_on"]["agent"] = by[6:].strip()[:60]
        tickets.add_history(ticket, by, "Waiting: the helper is not up")

    try:
        tickets.apply_op(root, tid, op, by=tickets.SYSTEM)
    except (Refused, FileNotFoundError):
        if tickets.ticket_path(root, tid).exists():
            raise


def wait_for_signin(root: Path, tid: str, line: str, by: str) -> bool:
    """ORCH-3774: a start that did not happen because the helper tool is signed out (an answer that would
    start it): the ticket is Waiting with one plain line, the same word on its page, the list and the CLI,
    and goes on by itself once the sign-in works (renew.go_on). Done and Working tickets are left alone.
    Returns True when it was moved."""

    def op(ticket):
        if hidden_kind(ticket) or ticket["status"] not in ("open", "ready", "review", "waiting"):
            return tickets.NO_WRITE
        w = ticket.get("waiting_on") or {}
        if ticket["status"] == "waiting" and not (w.get("start") is True or w.get("kind") == "question"):
            return (
                tickets.NO_WRITE
            )  # a dated or outside wait keeps its own reason; one for the sign-in is said once
        ticket["status"] = "waiting"  # never "start": nothing failed to start, nothing was started
        ticket["waiting_on"] = {"kind": "external", "ref": line[:200], "signin": True}
        history.created("waits", ticket["waiting_on"])  # ORCH-5298: set on this computer (renew.go_on asks)
        tickets.add_history(ticket, by, f"No helper started: {line}")
        return True

    try:
        return tickets.apply_op(root, tid, op, by=tickets.SYSTEM)[1] is True
    except (Refused, FileNotFoundError):
        if tickets.ticket_path(root, tid).exists():
            raise
        return False


def resume_after_start_wait(root: Path, tid: str, by: str) -> None:
    """The agent is up now: a ticket that wait_for_start put in Waiting is Working again."""

    def op(ticket):
        w = ticket.get("waiting_on") or {}
        if ticket["status"] != "waiting" or (w.get("start") is not True and w.get("signin") is not True):
            return tickets.NO_WRITE
        ticket["status"] = "active"
        ticket["waiting_on"] = None
        tickets.add_history(ticket, by, "The helper is up")

    try:
        tickets.apply_op(root, tid, op, by=tickets.SYSTEM)
    except (Refused, FileNotFoundError):
        if tickets.ticket_path(root, tid).exists():
            raise


RECHECK_TEXT = "Please run the checks again and record them with orch check record."  # as the dashboard's
RECHECK_HINT = "Run the checks again and record them with orch check record."  # next step, never a refusal


def recheck_hint(root: Path, tid: str, status: str, by: str) -> str | None:
    """An agent sends a ticket to Review while a step's proof is changed or failed: the move goes through, and
    the command prints this as its next step. Never a block, never a loop."""
    if status != "review" or not (tickets.agent_tool() or by.startswith("agent:")):
        return None
    t = tickets.load(root, tid)
    if t.get("status") == "review" or hidden_kind(t):
        return None
    if not {"changed", "failed"} & set(tickets.proof_state(t, root)["per_item"].values()):
        return None
    return RECHECK_HINT


def superseded_value(root: Path, tid: str, other) -> str | None:
    """The ticket that replaces `tid` (Superseded: Won't do because another ticket does the work). Its id,
    from an id or a key; None clears. Refused for the ticket itself or a ticket that does not exist."""
    if other is None or other == "":
        return None
    if not isinstance(other, str):
        raise Refused("superseded_by is a ticket id or key, or null.")
    oid = tickets.resolve(root, other.strip())
    if (
        not isinstance(oid, str)
        or not tickets.ID_RE.fullmatch(oid)
        or not tickets.ticket_path(root, oid).is_file()
    ):
        raise Refused(f"Ticket {other} doesn't exist. Run `orch ticket list` to see your tickets.")
    if oid == tid:
        raise Refused("A ticket cannot replace itself.")
    return oid


def _keep_superseded(ticket: dict, status: str, other: str | None, given: bool) -> None:
    """superseded_by lives only on a dropped ticket: any other status clears it."""
    if status != "dropped":
        ticket.pop("superseded_by", None)
    elif given:
        if other:
            ticket["superseded_by"] = other
        else:
            ticket.pop("superseded_by", None)


def set_status(
    root: Path,
    tid: str,
    status: str,
    by: str,
    superseded_by: str | None = None,
    *,
    person: bool = False,
    no_picture: str | None = None,
) -> dict:
    status = tickets.status_name(status)
    if status not in tickets.STATUSES:
        raise Refused(
            f"Status must be one of: {', '.join(tickets.STATUSES)}. Pick one of them and try again."
        )
    if superseded_by is not None and status != "dropped":
        raise Refused("--superseded-by goes with the status dropped (Won't do).")
    other = superseded_value(root, tid, superseded_by) if superseded_by is not None else None
    from orch import copyfiles

    copyfiles.gather(root, tid)  # ORCH-4726: files made in a working copy show on the ticket

    def op(ticket):
        target, actor = finish_status(root, ticket, status, by, person, no_picture)
        _keep_superseded(ticket, target, other, superseded_by is not None)
        if other and target == "dropped":
            tickets.add_history(ticket, actor, f"Superseded by {other}")
        if target in ("open", "ready") and not actor.startswith("agent:"):
            ticket.pop("started", None)
        if target in ("open", "ready"):  # ORCH-4656: moved out of waiting by hand: no wait comes back
            ticket.pop("waits", None)
        elif target == "active" and ticket["status"] == "waiting" and waits_of(ticket):
            ticket[AFTER_RUN] = True  # woken (the time pass: --clear --until, then active): the rest stay
        if target != "waiting":
            ticket["waiting_on"] = None
        elif isinstance(ticket.get("waiting_on"), dict):
            ticket["waiting_on"].pop("start", None)  # a person's choice: no hook turns it back
        old = ticket["status"]
        ticket["status"] = target
        history.created("status", ticket)  # ORCH-5298: set on this computer (history.status_here)
        if old != target and target == status:
            tickets.add_history(ticket, actor, f"Status {old} -> {target}")
        if target == "done" and old != "done":
            _note_agent_finish(ticket, actor)
        if target != old and target in ("review", "done", "dropped"):
            moved["tell"] = _asked_from_outside(ticket)
        if target in ("review", "done") and old not in ("review", "done"):
            moved["finished"] = True
            if actor.startswith("agent:") and isinstance(ticket.get("proof_check"), dict):
                moved["challenge"] = True  # ORCH-4329: checked by the program, so the challenger looks too
        tickets.note_results(root, ticket, tickets._result_by(by))

    moved: dict = {}
    t = tickets.apply_op(root, tid, op, by=by)[0]  # apply_op takes the copy away of a done/closed ticket
    if moved.get(
        "tell"
    ):  # ORCH-6418: the automation's pass sends the result back now, not up to a minute later
        from orch import runs

        with contextlib.suppress(OSError):
            runs.wake_path(root).parent.mkdir(parents=True, exist_ok=True)
            runs.wake_path(root).touch()
    if moved.get("finished"):
        tickets.space_report(root, t, "finished")
    if moved.get("challenge"):
        from orch import challenger

        with contextlib.suppress(Exception):  # its own process; a start problem never holds the move
            challenger.start(root, t["id"])
    return t


def _asked_from_outside(ticket: dict) -> bool:
    """Another workspace handed this ticket over or asked for it, so it hears how it ended
    (relay.sync_peer_results decides what is told)."""
    r = (ticket.get("ext") or {}).get("relay")
    if not isinstance(r, dict):
        return False
    asks = r.get("asks") if isinstance(r.get("asks"), list) else []
    return bool(r.get("message")) and str(r.get("from") or "").startswith("ws_") or bool(asks)


DUE_MSG = "due must be a date like 2026-11-10 or a time like 18:30."
_DUE_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?|(\d{1,2}:\d{2})")


def clean_due(text: str, today: str | None = None) -> str:
    """One spelling in the `due` field: `YYYY-MM-DD` (a day) or `YYYY-MM-DDTHH:MM` (local wall time, no
    zone). Input also takes `YYYY-MM-DD HH:MM` and `HH:MM` (= today, local). Anything else is refused."""
    m = _DUE_TIME.fullmatch(text.strip())
    if not m:
        raise Refused(DUE_MSG)
    day, hm, only = m.groups()
    if only:
        day, hm = today or datetime.now().strftime("%Y-%m-%d"), only
    try:
        datetime.strptime(day, "%Y-%m-%d")
        if hm:
            datetime.strptime(hm, "%H:%M")
    except ValueError:
        raise Refused(DUE_MSG) from None
    return f"{day}T{int(hm[:-3]):02d}:{hm[-2:]}" if hm else day


def _when_words(at: datetime, now: datetime) -> str:
    """A local time in plain words: "18:30" (today), "Mon 18:30" (within a week), "1 Dec 2026, 18:30".
    Same wording as the dashboard helper `whenWords` (web/helpers.js)."""
    gap = (at.date() - now.date()).days
    hm = at.strftime("%H:%M")
    if gap == 0:
        return hm
    if abs(gap) < 7:
        return f"{at.strftime('%a')} {hm}"
    return f"{at.day} {at.strftime('%b %Y')}, {hm}"


def due_label(due: str | None, status: str = "open", now: datetime | None = None) -> str | None:
    """The plain words for a due WITH a time: "Due 18:30" (today), "Due Mon 16 Nov, 18:30" (another day),
    "Late since 18:30" (past, ticket still active). None for no due or a date-only due (callers keep their day
    wording). Same wording as the dashboard helper `dueWords` (web/helpers.js)."""
    if not due or "T" not in str(due):
        return None
    try:
        at = datetime.strptime(str(due), "%Y-%m-%dT%H:%M")
    except ValueError:
        return None
    now = now or datetime.now()
    late = at < now and status not in ("done", "dropped")
    words = _when_words(at, now)
    if 0 < abs((at.date() - now.date()).days) < 7:  # ORCH-240: which Monday? the day of the month too
        words = f"{at.strftime('%a')} {at.day} {at.strftime('%b')}, {at.strftime('%H:%M')}"
    return f"{'Late since' if late else 'Due'} {words}"


QUIET_HOURS = 6  # a working ticket with no history line for this long is "quiet" (fixed, no setting: R4.4)


def quiet_since(ticket: dict, now: datetime | None = None) -> str | None:
    """G2: the UTC time (`YYYY-MM-DDTHH:MM:SSZ`) of the newest history line (else updated/created time) when
    the ticket is Working (status active) and that is more than QUIET_HOURS ago; otherwise None. Read-only,
    computed from the history: nothing is stored. The one place the dashboard and the CLI both ask."""
    if ticket.get("status") != "active":
        return None
    stamps = [
        h.get("at")
        for h in ticket.get("history") or []
        if isinstance(h, dict) and isinstance(h.get("at"), str)
    ] or [v for v in (ticket.get("updated_at"), ticket.get("created_at")) if isinstance(v, str)]
    newest = None
    for text in stamps:
        try:
            at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if newest is None or at > newest[0]:
            newest = (at, text)
    if newest is None:
        return None
    if (now or datetime.now(UTC)) - newest[0] <= timedelta(hours=QUIET_HOURS):
        return None
    return newest[0].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


STUCK_HOURS = (
    24  # a question unanswered or a Working ticket without news this long counts as stuck (fixed: R4.4)
)


def overdue(ticket: dict, now: datetime | None = None) -> bool:
    """Past its due date (local time like the due itself): a date-only due from the next day on, a due with a
    time from that minute on; never for a finished or dropped ticket."""
    due = ticket.get("due")
    if not isinstance(due, str) or not due or ticket.get("status") in ("done", "dropped"):
        return False
    now = now or datetime.now()
    try:
        if "T" in due:
            return datetime.strptime(due, "%Y-%m-%dT%H:%M") < now.replace(tzinfo=None)
        return datetime.strptime(due, "%Y-%m-%d").date() < now.date()
    except ValueError:
        return False


def _utc(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def stuck_why(ticket: dict, now: datetime | None = None) -> str | None:
    """ORCH-189, the one Stuck rule beside a stuck helper (which only the run knows): "question" when a
    question has waited more than STUCK_HOURS, "quiet" when a Working ticket had no news that long, "overdue"
    past its due date; None otherwise and for finished, dropped or in-Review tickets. Read-only, nothing is
    stored."""
    status = ticket.get("status")
    if status in ("done", "dropped", "review"):
        return None
    if now is None:
        utc_now, local = datetime.now(UTC), None
    elif now.tzinfo is None:  # a plain time is taken as UTC here and as local time for the due date
        utc_now, local = now.replace(tzinfo=UTC), now
    else:
        utc_now, local = now.astimezone(UTC), now.astimezone().replace(tzinfo=None)
    limit = timedelta(hours=STUCK_HOURS)
    for q in ticket.get("questions") or []:
        if not isinstance(q, dict) or q.get("answer") is not None or q.get("taken_back"):
            continue
        sent = _utc(q.get("asked_at") or q.get("sent_at") or q.get("at"))
        if sent is not None and utc_now - sent > limit:
            return "question"
    since = quiet_since(ticket, utc_now)
    if since and utc_now - (_utc(since) or utc_now) > limit:
        return "quiet"
    if overdue(ticket, local):
        return "overdue"
    return None


def quiet_label(since: str | None, now: datetime | None = None) -> str | None:
    """The words "Quiet since 09:20" (local time; "Mon 09:20" on another day). None when not quiet.
    Same words as the dashboard helper `quietWords`."""
    if not since:
        return None
    try:
        at = datetime.fromisoformat(since.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return None
    return f"Quiet since {_when_words(at, now or datetime.now())}"


PAST_WAIT_GRACE = 300  # seconds: "until now" from a script, and clocks a little apart


def waiting_value(kind: str, ref: str | None = None, until: str | None = None) -> dict:
    if kind not in tickets.WAIT_KINDS:
        raise Refused(f"A wait kind is one of: {', '.join(tickets.WAIT_KINDS)}.")
    if kind == "time":
        if not isinstance(until, str) or not until.strip():  # a patch can carry any JSON value (ORCH-5011)
            raise Refused("Waiting for a time needs until, e.g. 2026-11-05T08:00:00+01:00.")
        w = {"kind": "time", "until": tickets.parse_time(until)}
        if ref is not None:  # ORCH-235: what it waits for, as a person wrote it (optional)
            if not isinstance(ref, str) or len(ref.strip()) > 200:
                raise Refused("The reason of a wait has at most 200 characters.")
            if ref.strip():
                w["ref"] = ref.strip()
        return w
    if not isinstance(ref, str) or not ref.strip() or len(ref.strip()) > 200:
        raise Refused(f"Waiting on {kind} needs a ref (1 to 200 characters).")
    if kind == "pr":
        m = tickets.PR_WAIT_URL.match(ref.strip())
        if not m or ref.strip()[m.end() : m.end() + 1] not in ("", "/", "?", "#"):  # never .../pull/9oops
            raise Refused(
                "Waiting on a pull request needs its address: pr:https://github.com/<owner>/<repo>/pull/<n>"
            )
        return {"kind": "pr", "ref": m.group(0)}
    return {"kind": kind, "ref": ref.strip()}


def _no_secret_in_wait(root: Path, w: dict | None) -> None:
    """R5.2: what a wait names is ticket text, whatever its kind: the outside thing and the reason of a time
    are free words, and a patch takes any words as a ticket or a question too."""
    if isinstance(w, dict) and isinstance(w.get("ref"), str):
        tickets.no_secret(root, {"reason": w["ref"]}, "wait")


def pr_ref(ticket: dict, url: str) -> dict | None:
    """The ticket's web reference to this pull request."""
    for r in ticket.get("refs") or []:
        u = r.get("url") if isinstance(r, dict) else None
        if (
            isinstance(u, str)
            and (m := tickets.PR_WAIT_URL.match(u.strip()))
            and m.group(0).lower() == url.lower()
        ):
            return r
    return None


def _check_pr_wait(root: Path, ticket: dict, url: str) -> dict | None:
    """Refuse a wait that no active reference provider can wake, or that is finished already. Returns the
    link the wait has to add when the ticket has none (ORCH-6111), else None."""
    from orch import addons, refs

    key = ticket.get("key") or ticket["id"]
    readers = {n: m for n, m in addons.active_manifests(root).items() if m.get("background")}
    if not any(
        refs.kind_for(url, [k]) == k["kind"] and set(tickets.PR_FINAL).issubset(k["statuses"])
        for k in refs.kinds_of(readers)
    ):
        raise Refused(
            "Nothing here tracks whether this pull request is merged or closed. Wait for a time instead "
            "(--until)."
        )
    r = pr_ref(ticket, url)
    if r is None:
        # a second link would queue it on a merge-when-green ticket and hold this one back from Done
        for t in tickets.list_all(root):
            if t["id"] != ticket["id"] and t["status"] != "dropped" and pr_ref(t, url):
                other = t.get("key") or t["id"]
                raise Refused(
                    f"{other} already links {url}. Wait for that ticket: orch wait {key} --on ticket:{other}"
                )
        return refs.detect(root, ticket["id"], url, kinds=refs.kinds_of(readers))
    if (r.get("status") or "") in tickets.PR_FINAL:
        raise Refused(f"{url} is {r['status']} already: nothing to wait for, go on with {key}.")


def wait(
    root: Path,
    tid: str,
    until: str | None,
    on: str | None,
    by: str,
    clear: bool = False,
    event: str | None = None,
    workspace: str | None = None,
    also: bool = False,
    agent: str | None = None,
) -> dict:
    """Generic waiting: the core records waiting_on and never promises that something wakes the ticket.
    event (ORCH-4060): for a wait on a ticket, review (the default) or done; see orch/startwhen.py.
    workspace (ORCH-4062): the ticket is one of that connected workspace; it is asked by relay (orch/watch.py)
    to tell this workspace when the event happens.
    also (ORCH-4656): keep the waits the ticket has and add this one (`waits`); without it the new wait
    replaces them. clear with --until/--on removes only that wait; the ticket keeps waiting on the others.
    agent (ORCH-4850): the helper tool the person picked for the start this wait ends in."""
    if event is not None and not (isinstance(on, str) and on.startswith("ticket:")):
        raise Refused("--event goes with --on ticket:<key>.")
    if workspace is not None and not (isinstance(on, str) and on.startswith("ticket:")):
        raise Refused("--workspace goes with --on ticket:<key>.")
    if also and clear:
        raise Refused("--also adds a wait; --clear takes waits away. Use one of them.")
    if clear and (until or on):
        return _clear_one(root, tid, until, on, workspace, by)
    if clear:
        from orch import runs  # runs imports tickets

        # ORCH-4047: a cleared wait hands the ticket back to the dispatcher (To do); Working only while a
        # helper still runs on it, else it showed Working with no run and nothing ever started it
        back = "active" if runs.snapshot(root, tickets.load(root, tid)["id"]).held else "ready"

        def op(ticket):
            from orch import parked

            ticket.pop("waits", None)  # ORCH-4656: --clear clears every wait
            w, still = ticket.get("waiting_on"), tickets.open_questions(ticket)
            if (
                still
                and ticket["status"] == "waiting"
                and isinstance(w, dict)
                and w.get("kind") in parked.KINDS
            ):
                # ORCH-2431: brought back from parking with a question still open: it waits on that again
                ticket["waiting_on"] = {"kind": "question", "ref": still[0]}
                tickets.add_history(ticket, by, "Wait cleared")
                return
            ticket["waiting_on"] = None
            if ticket["status"] == "waiting":
                ticket["status"] = back
            tickets.add_history(ticket, by, "Wait cleared")

        return tickets.apply_op(root, tid, op, by=by)[0]
    w, note, link = _new_wait(root, tid, until, on, event, workspace)
    _no_secret_in_wait(root, w)
    if agent:
        w["agent"] = agent

    if _preparing_agent(root, tid, by):
        raise Refused(PREPARE_NO_STATUS)

    replaced: dict = {}
    kept: dict = {}

    def op2(ticket):
        from orch import parked

        replaced.clear()  # apply_op may run it again on a newer revision
        kept.clear()
        history.created("waits", w)  # ORCH-5175: this wait is set on this computer (history.wait_here)
        if link is not None and pr_ref(ticket, w["ref"]) is None:  # the same write as the wait
            ref = {**link, "at": tickets.now(), "by": by}
            ticket["refs"].append(ref)
            history.created("refs", ref)
            tickets.add_history(ticket, by, f"Added link {link['url']}")
        old = waits_of(ticket)
        cur = ticket.get("waiting_on")
        if isinstance(cur, dict) and plain_wait(cur) and cur not in old:
            old = [*old, cur]
        # ORCH-6250: a helper's wait never parks an open question (only the person does): the ticket goes on
        # waiting on the question and keeps the wait beside it, as wait-then-ask does (ORCH-5473)
        still = tickets.open_questions(ticket)
        asked = None
        if still and tickets.agent_actor(by) and w["kind"] in parked.KINDS and ticket["status"] != "open":
            on_q = isinstance(cur, dict) and cur.get("kind") == "question" and cur.get("ref") in still
            asked = cur if on_q else {"kind": "question", "ref": still[0]}
            kept["question"] = asked["ref"]
        if also:
            # set rules: one time wait at most (a new time replaces the old one), one entry per thing
            gone = [x for x in old if x.get("kind") == "time" and w["kind"] == "time" and x != w]
            keep = [x for x in old if x not in gone and _wait_id(x) != _wait_id(w)]
            ws = [*keep, w]
            ticket["waits"] = ws
            ticket["waiting_on"] = asked or wait_head(ws)
            ticket["status"] = "waiting"
            line = note + (f", and {'; '.join(wait_words(x, root) for x in keep)}" if keep else "")
            if gone:
                replaced["words"] = "; ".join(wait_words(x, root) for x in gone)
                line += f" (it replaced the wait {replaced['words']}: a ticket keeps one time)"
            tickets.add_history(ticket, by, line)
            return
        ticket.pop("waits", None)
        if asked:
            ticket["waits"] = [w]
        ticket["waiting_on"] = asked or w
        ticket["status"] = "waiting"
        gone = [x for x in old if _wait_id(x) != _wait_id(w)]
        if gone:
            # ORCH-4626: the waits it replaces are said, never dropped in silence (--also keeps them)
            replaced["words"] = "; ".join(wait_words(x, root) for x in gone)
            tickets.add_history(ticket, by, f"{note} (it replaced the wait {replaced['words']})")
        else:
            tickets.add_history(ticket, by, note)

    tickets.load(root, tid)
    out = tickets.apply_op(root, tid, op2, by=by)[0]
    if link is not None:
        out = {**out, "added_link": link["url"]}
    if replaced:
        out = {**out, "replaced_wait": replaced["words"]}
    if kept:
        out = {**out, "kept_question": kept["question"]}
    if w.get("workspace"):  # after the wait is kept: the watch goes (or waits in the outbox)
        from orch import watch

        line = watch.send_watch(root, tid, w)
        if line:
            out = {
                **tickets.load(root, tid),
                "watch_note": line,
                **({"kept_question": kept["question"]} if kept else {}),
            }
    return out


def _new_wait(
    root: Path, tid: str, until: str | None, on: str | None, event: str | None, workspace: str | None
) -> tuple[dict, str, dict | None]:
    """The wait `orch wait` asks for, checked, its history line and the link it has to add."""
    if bool(until) == bool(on):
        raise Refused("Use exactly one of --until <time> or --on <kind>:<ref>.")
    if until:
        w = waiting_value("time", until=until)
        from .net import when as _local_when

        # ORCH-4802: a wait that is over already is a mistyped date. Only `orch wait` asks: a stored one
        # stays editable
        oldest = datetime.now(UTC) - timedelta(seconds=PAST_WAIT_GRACE)
        if w["until"] < oldest.strftime("%Y-%m-%dT%H:%M:%SZ"):
            here = datetime.now().astimezone()
            raise Refused(
                f"{_local_when(w['until'])} is in the past (now: {here:%a %d %b %Y %H:%M}). "
                "Give a time that is still to come."
            )
        return w, f"Waiting until {_local_when(w['until'])}", None
    kind, sep, ref = on.partition(":")
    if not sep or kind not in tickets.WAIT_KINDS or kind == "time":
        raise Refused("--on needs <kind>:<ref>, kind ticket, pr, question or external. For a time: --until.")
    w = waiting_value(kind, ref)
    link = tickets._check_pr_wait(root, tickets.load(root, tid), w["ref"]) if kind == "pr" else None
    note = f"Waiting on {kind} {w['ref']}"
    if kind == "ticket" and workspace is not None:  # ORCH-4062: a ticket of another workspace
        from orch import startwhen, watch

        w = watch.value(root, w["ref"], workspace, event or startwhen.DEFAULT)
        note = watch.note(root, w)
    elif kind == "ticket":  # ORCH-4060: an event, and no wait that can never fire right
        from orch import startwhen

        startwhen.check(root, tickets.load(root, tid)["id"], w["ref"], event or startwhen.DEFAULT)
        w = startwhen.value(w["ref"], event or startwhen.DEFAULT)
        note = startwhen.note(w, root)
    return w, note, link


def _clear_one(
    root: Path, tid: str, until: str | None, on: str | None, workspace: str | None, by: str
) -> dict:
    """ORCH-4656: `orch wait <id> --clear --until <t>|--on <kind:ref>`: only that wait goes (a time wait by
    its kind: there is one at most); the ticket keeps waiting on the others, or is cleared when none left."""
    if until and on:
        raise Refused("Use one of --until or --on with --clear.")
    if until:

        def match(x):
            return x.get("kind") == "time"
    else:
        kind, sep, ref = (on or "").partition(":")
        if not sep or kind not in tickets.WAIT_KINDS or kind in ("time", "question"):
            raise Refused("--on needs <kind>:<ref>, kind ticket, pr or external. For a time: --until.")
        ref = waiting_value(kind, ref)["ref"]
        if workspace is not None:  # named as a person names it: the wait keeps the workspace's id
            from orch import relay

            with contextlib.suppress(Refused):  # an id as it is, also when it left the relay's list
                workspace = relay.resolve(root, workspace)

        def match(x):
            return (
                x.get("kind") == kind
                and str(x.get("ref") or "").casefold() == ref.casefold()
                and (workspace is None or x.get("workspace") == workspace)
            )

    t = tickets.load(root, tid)
    ws = waits_of(t)
    if not any(match(x) for x in ws):
        raise Refused(
            f"{t.get('key') or t['id']} does not wait on that. It waits "
            + ("; ".join(wait_words(x, root) for x in ws) if ws else "on nothing")
            + "."
        )

    def held(ticket) -> bool:
        """ORCH-5120: it waits on something `orch wait` did not set (an open question, its sub-tickets, a
        held start): that wait stays when the last plain wait goes."""
        cur = ticket.get("waiting_on")
        return ticket.get("status") == "waiting" and isinstance(cur, dict) and not plain_wait(cur)

    if all(match(x) for x in ws) and not held(t):
        return wait(root, tid, None, None, by, clear=True)

    def op(ticket):
        left = [x for x in waits_of(ticket) if not match(x)]
        gone = [x for x in waits_of(ticket) if match(x)]
        if not gone:
            return tickets.NO_WRITE
        cur = ticket.get("waiting_on")
        if not left and not held(ticket):
            raise Refused("The ticket changed meanwhile. Run it again.")  # the full clear is another write
        ticket["waits"] = left  # an empty list goes in the write (settle_waits)
        if left and ticket["status"] == "waiting" and (not isinstance(cur, dict) or plain_wait(cur)):
            ticket["waiting_on"] = wait_head(left)
        tickets.add_history(
            ticket,
            by,
            f"Wait {'; '.join(wait_words(x, root) for x in gone)} removed; it still waits "
            + "; ".join(wait_words(x, root) for x in (left or [cur])),
        )

    return tickets.apply_op(root, tid, op, by=by)[0]


def _wait_id(w: dict) -> tuple:
    """What a wait waits for (kind and time or ref), without when it was set."""
    return (w.get("kind"), w.get("until") if w.get("kind") == "time" else w.get("ref"), w.get("workspace"))


def plain_wait(w) -> bool:
    """A wait a person or helper set with `orch wait` (a time, a ticket, a pull request, something outside);
    not a question, an epic's sub-tickets or a start that core holds (sign-in, a failed start, an add-on).
    An add-on's hold until a time is one: its time wakes the ticket as any other (ORCH-6729)."""
    return (
        isinstance(w, dict)
        and w.get("kind") in ("time", "ticket", "pr", "external")
        and w.get("start") is not True
        and w.get("signin") is not True
        and (w.get("kind") == "time" or not isinstance(w.get("hold"), str))
    )


def waits_of(ticket: dict) -> list[dict]:
    """ORCH-4656: every wait the ticket keeps. Several (`orch wait --also`) are in `waits`; there they stay
    while a run that one of them woke works (status not Waiting), and count again once it ends. One wait is
    only `waiting_on`, as before (every older reader and writer keeps working)."""
    ws = ticket.get("waits")
    if isinstance(ws, list) and ws:
        return [w for w in ws if plain_wait(w)]
    w = ticket.get("waiting_on")
    return [w] if ticket.get("status") == "waiting" and plain_wait(w) else []


def active_waits(ticket: dict) -> list[dict]:
    """The waits that can wake the ticket now: it is Waiting on them, not on a question or a held start."""
    if ticket.get("status") != "waiting" or not plain_wait(ticket.get("waiting_on")):
        return []
    return waits_of(ticket)


def wait_head(ws: list[dict]) -> dict:
    """The one wait shown as `waiting_on`: the time, else the newest."""
    return next((w for w in ws if w.get("kind") == "time"), ws[-1])


AFTER_RUN = "waits_after_run"  # set by a wake that kept the other waits: they count again after the run


def settle_waits(ticket: dict) -> None:
    """In the one write path (ORCH-4656): `waiting_on` follows `waits`. Review, Done and Dropped clear them;
    a writer that only knows `waiting_on` (an older orch, a sync, a park) and set another wait replaced them
    all, as a ticket with one wait always did. A list of one stays: the wait left after one fired."""
    if "waits" not in ticket:
        return
    ws = ticket.get("waits")
    ws = [w for w in ws if plain_wait(w)] if isinstance(ws, list) else []
    cur, status = ticket.get("waiting_on"), ticket.get("status")
    if (
        not ws
        or status in ("review", *CLOSED)
        or (plain_wait(cur) and cur not in ws)
        or (status != "waiting" and ticket.get(AFTER_RUN) is not True)
    ):  # the last: not Waiting, and no wake of one of them kept the rest (an older orch cleared the wait)
        ticket.pop("waits", None)
        ticket.pop(AFTER_RUN, None)
        return
    if status == "waiting":
        ticket.pop(AFTER_RUN, None)
    if ticket.get("status") == "waiting" and (cur is None or plain_wait(cur)):
        ticket["waiting_on"] = wait_head(ws)
    ticket["waits"] = ws


def wait_words(w: dict, root: Path | None = None) -> str:
    """A wait in plain words: 'until Wed 23 Dec 08:55' or 'on external wh_ab12'. root: the workspace, so a
    ticket of it is named by its key, not its internal id (ORCH-5106)."""
    if w.get("kind") == "time":
        from .net import when as _local_when

        try:
            return f"until {_local_when(w.get('until'))}"
        except Exception:  # noqa: BLE001 - a stored time that does not parse is shown as it is
            return f"until {w.get('until')}"
    ref = w.get("ref") or ""
    if root is not None and w.get("kind") == "ticket" and not w.get("workspace"):
        with contextlib.suppress(Refused, ValueError, OSError):
            ref = tickets.load(root, ref).get("key") or ref
    elif root is not None and w.get("kind") == "ticket":  # ORCH-5820: whose ticket it is
        from orch import watch

        ref = watch.other_words(root, w)
    return f"on {w.get('kind')} {ref}".strip()


def clear_wait_if(root: Path, tid: str, expected: dict, by: str, line: str = "Wait cleared") -> bool:
    """Compare-and-clear under the ticket lock (ORCH-4060): clear the wait only while the ticket still
    waits on exactly `expected`. True for the one call that cleared it, so a start that follows happens
    once, however many passes or clicks race for it. Like `wait --clear` (ORCH-4047) the ticket is back in
    To do unless a helper still runs on it. ORCH-4656: with several waits only `expected` goes; the others
    stay on the ticket and count again when the run it woke ends."""
    from orch import runs  # runs imports tickets

    back = "active" if runs.snapshot(root, tickets.load(root, tid)["id"]).held else "ready"

    def op(ticket):
        if ticket.get("status") != "waiting" or expected not in active_waits(ticket):
            return tickets.NO_WRITE
        left = [x for x in waits_of(ticket) if x != expected]
        if left:
            ticket["waits"], ticket[AFTER_RUN] = left, True
        else:
            ticket.pop("waits", None)
        ticket["waiting_on"] = None
        ticket["status"] = back
        still = "; ".join(wait_words(x, root) for x in left)
        tickets.add_history(ticket, by, line + (f" (it still waits {still})" if left else ""))
        return True

    return tickets.apply_op(root, tid, op, by=by)[1] is True


wake_wait = clear_wait_if  # the one compare-and-remove every waker uses (ORCH-4656)


# ---------------------------------------------------------------- sub-tickets


CLOSED = ("done", "dropped")


def children_of(all_: list[dict], tid: str) -> list[dict]:
    return [t for t in all_ if t.get("parent") == tid]


def children_counts(all_: list[dict], tid: str) -> dict:
    kids = children_of(all_, tid)
    closed = sum(1 for k in kids if k.get("status") in CLOSED)
    return {"total": len(kids), "closed": closed, "open": len(kids) - closed}


def open_children(root: Path, tid: str) -> list[dict]:
    """The open sub-tickets of one ticket, by creation time: their rows of the ticket index (id, key, title,
    status ...), as kids_count counts them. Never a read of every ticket file (ORCH-4889: each Review card
    over open sub-tickets read all 10,000 files: the Review cards took 37 s to build instead of under 1)."""
    from orch import ticketindex

    try:
        kids = ticketindex.children(root, tid)
    except (OSError, ValueError):
        kids = children_of(tickets.list_all(root), tid)
    return [k for k in kids if k.get("status") not in CLOSED]


KIDS_WAIT = (
    "it waits for its sub-tickets ({closed} of {total} done) and moves to Review by itself when the last one "
    "is finished"
)
KIDS_DONE = "All its sub-tickets are finished: moved to Review"
KIDS_MESSAGE = (
    "Waiting, not Review: its sub-tickets are still open. It moves to Review by itself when the last one is "
    "finished; your run can end now."
)


def kids_count(root: Path, tid: str) -> dict:
    from orch import ticketindex

    try:
        kids = ticketindex.children(root, tid)
        return ticketindex.children_counts(kids).get(tid) or ticketindex.no_children()
    except (OSError, ValueError):
        return ticketindex.no_children()


def kids_open_text(kids: dict) -> str:
    """ "5 of 6 sub-tickets still open" (the card, a refusal and the history say it in the same words)."""
    return f"{kids['open']} of {kids['total']} sub-ticket{'' if kids['total'] == 1 else 's'} still open"


def waits_for_kids(t: dict | None) -> bool:
    w = (t or {}).get("waiting_on")
    return (t or {}).get("status") == "waiting" and isinstance(w, dict) and w.get("kind") == "tickets"


# ORCH-7035: a permanent ticket (kept open, or its repeat runs a script or makes sub-tickets) is never
# finished work. A repeat whose helper writes a report each run is not one: the report comes to Review.
RESTS = "it is a permanent ticket, so it does not go to Review"
RESTS_MESSAGE = "Not sent to Review: this ticket is permanent. Your run can end now."


def permanent(ticket: dict) -> bool:
    from orch import addons

    return tickets.kept_open(ticket) or addons.scheduled_by_addon(ticket, elsewhere=True)


def _outside(status, waiting_on) -> bool:
    """A wait on something outside orch, as a role is parked by hand; never one of a start that failed."""
    w = waiting_on if isinstance(waiting_on, dict) else {}
    return (
        status == "waiting"
        and w.get("kind") == "external"
        and not any(k in w for k in ("start", "signin", "hold"))
    )


def note_rest(ticket: dict, status, waiting_on, by: str) -> None:
    """Called on every ticket write with what stood before: remember the outside wait a permanent ticket
    leaves, so it goes back there after a helper's short job. A person who moves it to To do ends that."""
    now = ticket.get("status")
    if by.startswith("human:") and now in ("open", "ready") and status != now:
        ticket.pop("rests_on", None)
    elif status in ("open", "ready") and status != now:
        ticket.pop("rests_on", None)  # it rested in To do: an older wait is over
    elif _outside(status, waiting_on) and not _outside(now, ticket.get("waiting_on")) and permanent(ticket):
        ticket["rests_on"] = waiting_on


def _rest(ticket: dict, by: str, why: str) -> str:
    """Put a permanent ticket back where it was: its outside wait, else To do. Returns the status."""
    if ticket.get("status") in ("open", "ready"):
        return ticket["status"]  # it already rests
    status, waiting_on = "ready", None
    if _outside(ticket.get("status"), ticket.get("waiting_on")):
        status, waiting_on = "waiting", ticket["waiting_on"]
    elif isinstance(ticket.get("rests_on"), dict):
        status, waiting_on = "waiting", ticket["rests_on"]
    if (status, waiting_on) != (ticket.get("status"), ticket.get("waiting_on")):
        ticket["waiting_on"] = waiting_on
        tickets.add_history(ticket, by, f"{why}; {RESTS}")
    return status


def kids_finished(root: Path, parent: str) -> dict | None:
    """ORCH-4302: a sub-ticket was just finished. When its parent waits for its sub-tickets and none is open
    any more, the parent moves to Review (a person accepts it there). Never raises; the parent or None."""
    try:
        if not waits_for_kids(tickets.load(root, parent)) or kids_count(root, parent)["open"]:
            return None

        def op(ticket):
            if not waits_for_kids(ticket) or kids_count(root, parent)["open"]:
                return  # counted again under the lock: a sub-ticket made or reopened meanwhile
            if permanent(ticket):
                ticket["waiting_on"] = None
                ticket["status"] = _rest(ticket, tickets.SYSTEM, "All its sub-tickets are finished")
                return
            ticket["status"], ticket["waiting_on"] = "review", None
            tickets.add_history(ticket, tickets.SYSTEM, KIDS_DONE)

        return tickets.apply_op(root, parent, op, by=tickets.SYSTEM)[0]
    except Exception:  # noqa: BLE001 - a sub-ticket's own change never fails on its parent
        return None


def children_wait(root: Path, t: dict) -> dict | None:
    """ORCH-4302: an open ticket whose own steps are finished and whose sub-tickets are still open (an epic
    whose work goes on in them) waits for them: {"kind": "tickets", "what": "its sub-tickets (3 of 12 done)"},
    else None. Its helper is then Waiting, never Blocked or reminded. Counted from the ticket index."""
    if t.get("status") in (*CLOSED, "review") or not t.get("id") or permanent(t):
        return None
    if any(not c.get("done") and not c.get("wont_do") for c in t.get("checklist") or []):
        return None
    c = kids_count(root, t["id"])
    if c["open"] <= 0:
        return None
    return {
        "kind": "tickets",
        "what": f"its sub-tickets ({c['closed']} of {c['total']} done)",
        "ref": t["id"],
    }


from orch import tickets  # noqa: E402  (see the module text above)
