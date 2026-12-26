"""Bugs found by reading, second round (ORCH-5035 was the first). Each test failed before its fix."""

import json

from test_flow import core, run_proposal, waiting_stop

from orch_factory.store import Store


def test_a_long_answer_in_the_persons_own_words_does_not_block_the_order(ws, run):
    """The question card takes the person's own words, far longer than the 80 characters a journal line holds.
    Such an answer made every `orch factory next` of that order refuse ('answer: 100 characters, at most 80'),
    for good: an answer can not be changed."""
    order, q = waiting_stop(ws, run)
    words = "Make the button blue first, then show me again. " * 3
    core(ws, "answer", order, q, words.strip(), "--by", "human:anna")
    step = run("next", order)
    assert step["order"] == order and "error" not in step
    row = next(r for r in Store(ws).journal_read() if r["type"] == "consumed" and r["q"] == q)
    assert words.startswith(row["answer"]) and len(row["answer"]) == 80
    assert run("next", order) == step  # consumed once, as every answer


def test_a_proposal_whose_task_needs_a_role_the_crew_does_not_have_is_refused(ws, run):
    """A change may not use a crew role the proposal does not have, but the proposal itself could: it was asked,
    the person pressed Start, and only then `crew add` refused the task, with the run unable to go on."""
    order = run("idea", "Booking page")["order"]
    p = json.loads(run_proposal())
    assert {t["role"] for t in p["tasks"]} <= {c["role"] for c in p["crew"]}
    p["tasks"][0]["role"] = "nobody"
    out = run("propose", order, "--file", "-", data=json.dumps(p).encode(), code=2)
    assert out["code"] == "invalid" and "crew" in out["error"]
