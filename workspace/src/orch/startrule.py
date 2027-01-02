"""ORCH-6253: the one rule for when a helper starts on something that came in.

Whatever arrives (a phone text, a mail, a form, a webhook, a workspace's request, an answer, a due repeat),
its path asks `ask(<kind>, ticket, ...)` here before it starts a helper, and gets a yes, or a no with its
reason. RULES says per kind what is looked at, in that order; the path only brings the facts it knows. A new
way in gets a line here first (tests/test_startrule.py finds a start that asks nothing).

This is the question "may this start one". What holds for every start, whoever asked, stays in runs.start
under it and is asked again there: a helper run of another workspace, the person's right, the brake and the
daily cap, a closed ticket, a session outside orch, the helper limit and the line (runs_live.may_start).

The kinds do not all look at the same things. Those differences are how orch behaved before there was one
rule; they are kept on purpose and shown by the table, so that a later step can settle them one by one.

Pure: it reads no file and starts nothing. A fact may be a function, called only when its turn comes. A fact
a kind needs and the path did not bring, or that could not be found out (None), is a no.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

OPEN = ("open", "ready", "active", "waiting", "review")

# the facts, by the code of the no they give
CLOSED = "closed"  # the ticket is Done or Won't do
NEVER = "never"  # this kind starts no helper
SENDER = "sender"  # who sent it, gave it or said it may start work here
AUTO = "auto"  # orch starts helpers by itself here (workflow.dispatcher)
STATUS = "status"  # the ticket is where this kind may start one (OPEN unless the path says otherwise)
SWITCH = "switch"  # the ticket's automation is not switched off here
TAKES = "takes"  # a helper on it gets this as input: yes at once, no new start
IDLE = "idle"  # certainly no helper on it (not known: no)
FREE = "free"  # no helper known to be on it (not known: yes)
CLEAN = "clean"  # the Gatekeeper found all of it clean, or it is the person's own
DAY = "day"  # today's limit of the space is not used up
LINE = "line"  # nothing holds the ticket back and there is room (dispatcher.why_not and its target)

# the questions orch asks for another workspace: the person's answer starts the helper at once (ORCH-6913).
# The last one (groupquestions.py) starts none, its answer goes out
ORCH_ASKED = ("relay:request", "relay:allow", "relay:loop", "relay:question")

ONLY_NOTE = "a guess or a helper only adds the note"


@dataclass(frozen=True)
class Rule:
    what: str
    looks: tuple[str, ...] = ()
    never: str = ""


RULES: dict[str, Rule] = {
    # the Inbox (inbox_drop.put, inbox_place.put)
    "put": Rule("an item a person puts on a ticket", (SENDER, AUTO, TAKES, LINE)),
    "share": Rule("an item whose sender named the ticket", (SENDER, AUTO, TAKES, LINE)),
    # ORCH-6254: a share from the phone onto a ticket is that person's words, as a text is
    "phone_share": Rule("a phone's share onto the ticket the person picked", (SENDER,)),
    "guess": Rule("an item orch guessed the ticket of", never=ONLY_NOTE),
    "agent": Rule("an item a helper puts on a ticket", never=ONLY_NOTE),
    "point": Rule("a point from a call", never="a point from a call only adds the note"),
    "outside": Rule(
        "a mail, a website form, a tool's or a workspace's file from the Inbox",
        never="from outside: a helper starts only when you press Start",
    ),
    # a space set to Sort and start (inbox_start)
    "space": Rule("an item a space put on a ticket", (SENDER, CLEAN, AUTO, TAKES, LINE, DAY)),
    "lead": Rule("an item a space is not sure about, for its lead", (SENDER, CLEAN, AUTO, TAKES, LINE, DAY)),
    # the phone
    "phone_ticket": Rule("a ticket a phone text made", (STATUS, SENDER)),
    "phone_text": Rule("a text from the phone on a ticket or in Chat", (IDLE,)),
    "waiting_text": Rule("a person's words that wait on a ticket or in Chat", (SENDER,)),
    "queued": Rule("waiting words no helper read", (SWITCH, STATUS)),
    "in_line": Rule("a start that waited in line for a place", (SENDER,)),
    # ORCH-7021: a ticket made on New ticket whose page did not start it (a locked phone, a closed tab)
    "made": Rule("a new ticket whose page is gone", (STATUS, SENDER, IDLE)),
    # other workspaces
    "peer_request": Rule("a new request of a workspace", (SENDER,)),
    "peer_text": Rule("a workspace's text on a ticket", (SWITCH,)),
    "peer_moved": Rule("a workspace's message a person moved to a waiting ticket", (SENDER,)),
    "peer_task": Rule("a task a workspace handed over", (SENDER,)),
    "peer_looped": Rule(
        "a workspace's message passed on by itself more than twice",
        never="it went back and forth between the workspaces more than twice by itself",
    ),
    "peer_thanks": Rule("a workspace's thank-you", never="a thank-you needs no helper"),
    "peer_closing": Rule(
        "a workspace's last word on a finished ticket",
        never="it asks for nothing and the ticket is finished",
    ),
    # webhooks
    "webhook": Rule("a webhook call for a ticket", (STATUS, SWITCH)),
    "webhook_released": Rule("a held webhook call a person released", (IDLE,)),
    # answers
    "answer": Rule("a person's answer to a helper", (SENDER,)),
    "relay_answer": Rule("an answer that came by relay", (SENDER, IDLE)),
    "try_again": Rule("a person's Try again or Fix now", (STATUS,)),
    # automation
    "wait_over": Rule("a time wait that is over", (STATUS,)),
    "woken": Rule("a wait on a ticket or a pull request that is over", ()),
    "repeat": Rule("a repeat that is due", (STATUS, SWITCH)),
    "retry": Rule("a failed start that is tried again", (STATUS, SWITCH, FREE)),
    "hold_over": Rule("a start an add-on held", (STATUS, SWITCH, FREE)),
    "pause_over": Rule("a start the pause stopped", (STATUS, SWITCH)),
    "report": Rule("a new problem report", (STATUS, SWITCH)),
    # orch's own picks
    "dispatcher": Rule("a ticket the dispatcher picks", (LINE,)),
    "manager": Rule("a ticket the Manager wants started", (SENDER, LINE)),
    # under all of them, whoever asked (runs.start)
    "start": Rule("any start of a helper", (SENDER,)),
}


@dataclass(frozen=True)
class Answer:
    """May a helper start? True or False in an `if`; `code` names the fact that said no, `why` the plain
    reason. A yes with code TAKES: a helper is on the ticket already and gets this as input."""

    yes: bool
    code: str = ""
    why: str = ""

    def __bool__(self) -> bool:
        return self.yes


WHY = {
    CLOSED: "the ticket is closed",
    SENDER: "the sender may not start work here",
    AUTO: "orch starts no helper by itself (turn it on: orch config set workflow.dispatcher on)",
    STATUS: "the ticket is not where a helper starts by itself",
    SWITCH: "the ticket's automation is switched off here",
    IDLE: "a helper is on it, or that could not be found out",
    FREE: "a helper is on it",
    LINE: "something holds it",
    CLEAN: "the Gatekeeper did not find it clean",
    DAY: "today's limit of the space is used up",
}


def _value(fact: Any) -> Any:
    return fact() if callable(fact) else fact


def _said(got: Any) -> tuple[bool, str]:
    """A fact as (holds, reason): True/False, (bool, reason) or None (not brought, or not known: no)."""
    if isinstance(got, tuple):
        return bool(got[0]), str(got[1] or "")
    return bool(got), ""


def ask(
    kind: str,
    ticket: dict | None,
    *,
    sender: Any = None,
    auto: Any = None,
    status: Any = None,
    switch: Any = None,
    running: bool | None | Callable[[], bool | None] = None,
    line: str | None | Callable[[], str | None] = "not looked at",
    clean: Any = None,
    day: Any = None,
    closed: bool = False,
) -> Answer:
    """May a helper start on `ticket` for something of this kind that came in? See RULES.
    sender, auto, status, switch, clean, day: a bool, (bool, reason) or a function giving one. No status:
    it is OPEN.
    running: a helper is on the ticket (None: not known). line: the reason that holds it, None for none.
    closed: what arrived was only noted on a closed ticket."""
    rule = RULES[kind]
    if closed:
        return Answer(False, CLOSED, WHY[CLOSED])
    if rule.never:
        return Answer(False, NEVER, rule.never)
    for look in rule.looks:
        why = ""
        if look == SENDER:
            ok, why = _said(_value(sender))
        elif look == AUTO:
            ok, why = _said(_value(auto))
        elif look == STATUS:
            ok, why = ((ticket or {}).get("status") in OPEN, "") if status is None else _said(_value(status))
        elif look == SWITCH:
            ok, why = _said(_value(switch))
        elif look == CLEAN:
            ok, why = _said(_value(clean))
        elif look == DAY:
            ok, why = _said(_value(day))
        elif look == TAKES:
            if _value(running) is True:
                return Answer(True, TAKES)
            continue
        elif look == IDLE:
            ok = _value(running) is False
        elif look == FREE:
            ok = _value(running) is not True
        else:
            held = _value(line)
            ok, why = held is None, held or ""
        if not ok:
            return Answer(False, look, why or WHY[look])
    return Answer(True)
