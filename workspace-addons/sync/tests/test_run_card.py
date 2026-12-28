"""#5779: a ticket with a Run card (`orch ask --run`) travels like any other ticket: open, answered and failed."""

import json
from pathlib import Path

import pytest
from orch import review, runcard
from test_step import NOW, save, success, ticket
from test_two_machines import load, machines  # noqa: F401 - a fixture


def _question(root, state):
    card = {
        "kind": "run",
        "title": "Turn it on",
        "run": runcard.parse(root, "orch config set workflow.reviewer_look on"),
    }
    q = {"id": "q1", "text": "Turn it on?", "options": [], "recommended": None, "card": card}
    q |= {"answer": None, "answered_by": None, "via": None}
    if state == "answered":
        q |= {"answer": "I ran it", "answered_by": "human:sam", "via": "web", "at": NOW}
        q["decision"] = {"action": "approve", "summary": "I ran it"}
    return q


@pytest.mark.parametrize("state", ["open", "answered", "failed"])
def test_a_ticket_with_a_run_card_reaches_the_other_computer(machines, state):  # noqa: F811
    a, b, _ = machines
    doc = dict(ticket(), questions=[_question(a, state)])
    if state == "failed":
        row = {
            "at": NOW,
            "by": "human:sam",
            "exit": 1,
            "secs": 0.2,
            "ok": False,
            "output": "No.",
            "reason": None,
        }
        doc["run_attempts"] = {"q1": row}
    save(a, value=doc)
    assert success(a)["skipped"] == []
    success(b)
    assert load(b) == doc


def test_the_ticket_contract_knows_every_card_kind():
    """A kind the core can ask with and the contract does not list keeps its tickets out of sync."""
    contract = Path(__file__).resolve().parents[3] / "contracts" / "ticket.schema.json"
    card = json.loads(contract.read_text(encoding="utf-8"))["$defs"]["question"]["properties"]["card"]
    assert set(card["properties"]["kind"]["enum"]) == set(review.KINDS)
