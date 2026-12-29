"""orch ask --because (ORCH-1643, Focus draft D): the helper's one-line reason for the answer it suggests.
The dashboard highlights a suggested answer only when it has one. It goes with --recommend, is part of what
the person is shown (the question's digest), and a question without it keeps its old digest."""

import re
import shlex

import pytest

from orch import runcard, tickets


def _ask(run, tid, *extra):
    return run(
        "ask",
        tid,
        "Keep the old file name?",
        "--option",
        "Keep",
        "--option",
        "Rename",
        *extra,
        "--by",
        "agent:helper",
    )


def test_because_is_kept_with_the_suggestion_and_in_the_digest(proj, run, new_ticket):
    tid = new_ticket("Files")
    code, out, err = _ask(
        run, tid, "--recommend", "Keep", "--because", "  links people  shared keep working. "
    )
    assert code == 0, out + err
    q = tickets.load(proj, tid)["questions"][0]
    assert q["recommended"] == "Keep"
    assert q["because"] == "links people shared keep working."
    plain = {k: v for k, v in q.items() if k != "because"}
    assert tickets.question_digest(q) != tickets.question_digest(plain)


def test_a_question_without_because_has_no_field_and_keeps_its_digest(proj, run, new_ticket):
    tid = new_ticket("Files")
    assert _ask(run, tid, "--recommend", "Keep")[0] == 0
    q = tickets.load(proj, tid)["questions"][0]
    assert "because" not in q


def test_ask_stores_who_asked_outside_the_digest(proj, run, new_ticket):
    """ORCH-2023: the question names its asker (Home said the workspace's chosen agent); old digests stay."""
    tid = new_ticket("Files")
    assert _ask(run, tid, "--recommend", "Keep")[0] == 0
    q = tickets.load(proj, tid)["questions"][0]
    assert q["asked_by"] == "agent:helper"
    plain = {k: v for k, v in q.items() if k != "asked_by"}
    assert tickets.question_digest(q) == tickets.question_digest(plain)


def test_because_needs_a_suggestion_and_stays_one_short_line(proj, run, new_ticket):
    tid = new_ticket("Files")
    code, out, err = _ask(run, tid, "--because", "a reason")
    assert code == 2 and "--recommend" in out + err
    code, out, err = _ask(run, tid, "--recommend", "Keep", "--because", "x" * 201)
    assert code == 2 and "at most 200" in out + err
    assert tickets.load(proj, tid)["questions"] == []


def _ask_text(run, tid, text):
    code, out, err = run(
        *("ask", tid, text, "--option", "Yes", "--option", "No", "--recommend", "Yes"),
        *("--by", "agent:helper"),
    )
    assert code == 0, out + err
    return out


def test_a_plain_question_with_a_command_a_card_takes_hints_at_the_run_card(proj, run, new_ticket):
    """ORCH-1773: a command in the question text gets a hint that names --run, and that card is made."""
    tid = new_ticket("Files")
    out = _ask_text(run, tid, "Small work: will you run `orch config set workflow.reviewer on`, please?")
    hint = next(x for x in out.splitlines() if x.startswith("Hint: "))
    card, back = re.findall(r"orch ask .*?(?= \(then|\)\.$)", hint)
    assert "--run 'orch config set workflow.reviewer on'" in card
    for line in (card.replace("<question>", "Turn it on?"), back.replace("<reason>", "Now a card")):
        code, out, err = run(*shlex.split(line)[1:], "--by", "agent:helper")
        assert code == 0, (line, out, err)
    assert "Hint:" not in _ask(run, tid, "--recommend", "Keep")[1]


def test_any_other_command_is_for_the_helper_or_a_card_with_the_terminal(proj, run, new_ticket):
    """ORCH-4855: only the person may run it: a run card takes it since ORCH-4903, never a plain question."""
    tid = new_ticket("Files")
    command = "orch review security 1 fixed-by 2"
    out = _ask_text(run, tid, f"Only you can: will you run {command}?")
    hint = next(x for x in out.splitlines() if x.startswith("Hint: "))
    back, card = (
        re.search(r"orch ask .*? --take-back q\d+", hint).group(),
        re.search(r"orch ask [^:]*--run \S+", hint),
    )
    card = card.group().replace("<question>", "Will you run it?").replace("<command>", command)
    for line in (card, back.replace("<reason>", "Now a card")):
        code, out, err = run(*shlex.split(line)[1:], "--by", "agent:helper")
        assert code == 0, (line, out, err)
    assert "Hint:" not in _ask_text(run, tid, "Should orch then open the page by itself?")


@pytest.mark.parametrize(
    ("text", "command"),
    [
        ("orch config set workflow.reviewer off.", "orch config set workflow.reviewer off"),
        ('orch config set workflow.reviewer on" now?', "orch config set workflow.reviewer on"),
        ("orch logins status and tell me", "orch logins status"),
        ("orch config set workflow.reviewer maybe", None),
        ("orch review security 1 fixed-by 2", None),
    ],
)
def test_the_command_a_card_takes_is_found_in_a_sentence(proj, text, command):
    assert runcard.command_in(proj, text) == command


def test_an_option_has_one_limit_and_the_refusal_says_what_to_do(proj, run, new_ticket):
    """ORCH-4882: `orch ask` holds the one limit of an option; every page then takes what was asked."""
    tid = new_ticket("Deposit")
    code, out, err = run("ask", tid, "How?", "--option", "x" * 2001, "--option", "No", "--by", "agent:helper")
    assert code == 2 and "at most 2000 characters. Shorten it" in out + err
    assert tickets.load(proj, tid)["questions"] == []
    assert run("ask", tid, "How?", "--option", "x" * 2000, "--option", "No", "--by", "agent:helper")[0] == 0


def test_on_a_card_because_is_the_cards_why(proj, run, new_ticket):
    """ORCH-6331: helpers were refused again and again for writing a card's reason as --because."""
    tid = new_ticket("Files")
    (proj / "plan.md").write_text("The plan\n", encoding="utf-8")
    card = (
        "ask",
        tid,
        "Shall I build this?",
        "--plan",
        "The plan",
        "--file",
        "plan.md",
        "--then",
        "I build it",
    )
    code, out, err = run(*card, "--because", "it is small", "--why", "it is quick", "--by", "agent:helper")
    assert code == 2 and "one reason" in out + err
    assert tickets.load(proj, tid)["questions"] == []
    code, out, err = run(*card, "--because", "it is small", "--by", "agent:helper")
    assert code == 0, out + err
    q = tickets.load(proj, tid)["questions"][0]
    assert q["card"]["why"] == "it is small"
    assert "because" not in q
