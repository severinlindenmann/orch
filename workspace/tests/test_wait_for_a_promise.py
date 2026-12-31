"""#6572: a person answers a helper's question with a promise ("I will send you a photo"). The refusal of
Waiting offered only a question about a blocker or a clock time, so the ticket stayed Working with nothing
running and nothing on Home. It now names the question that waits for what was promised."""

from __future__ import annotations

import re
import shlex

import pytest

from orch import needs, tickets
from orch.errors import Refused


def _refusal(proj, tid):
    with pytest.raises(Refused) as e:
        tickets.set_status(proj, tid, "waiting", "agent:helper")
    return str(e.value)


def _answered(proj, by="human:me", answer="I will send you a photo"):
    tid = tickets.create(proj, "Leaflet", "human:me")["id"]
    tickets.set_status(proj, tid, "active", "human:me")
    tickets.ask(proj, tid, "Which picture goes on top?", ["A", "B"], "A", "agent:helper")
    tickets.answer(proj, tid, "q1", answer, by, "dashboard")
    tickets.set_status(proj, tid, "active", "human:me")
    return tid


def test_after_a_persons_answer_the_refusal_names_the_question_that_waits_for_it(proj, run):
    tid = _answered(proj)
    said = _refusal(proj, tid)
    named = re.search(r"Only if your person promised to send you something: (orch ask .*?) \(it stays", said)
    assert named, said
    assert said.startswith("Waiting needs something to wait on")  # the reason first, the advice after it
    code, _, err = run(*shlex.split(named.group(1))[1:], "--by", "agent:helper")
    assert code == 0, err
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["kind"] == "question"
    assert any(r.get("ticket") == tid for r in needs.needs(proj)), "Home shows it"


def test_without_a_persons_answer_nothing_about_a_promise(proj):
    tid = tickets.create(proj, "Leaflet", "human:me")["id"]
    assert "promised" not in _refusal(proj, tid)
