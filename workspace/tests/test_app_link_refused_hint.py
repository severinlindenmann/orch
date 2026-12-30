"""ORCH-6708: outside the chat this workspace's own private app link is still refused (R5.2), and the refusal
says where it goes instead."""

import json

import pytest

from orch import tickets, tickets_steps
from orch.errors import Refused

PUB = "https://publish.example.org"
OWN = "apv_" + "Zq3" * 7 + "x"
FOREIGN = "apv_" + "Hh7" * 7 + "y"
LINK = f"{PUB}/a/family-tree/?token={OWN}"


def _own_app(proj):
    sec = proj / ".orch/secrets"
    (sec / "apps").mkdir(parents=True, exist_ok=True)
    (sec / "apps/view-tokens.json").write_text(json.dumps({"family-tree": OWN}), "utf-8")
    (sec / "publish.json").write_text(json.dumps({"url": PUB}), "utf-8")


def _refusal(fn) -> str:
    with pytest.raises(Refused) as e:
        fn()
    assert OWN not in str(e.value)
    return str(e.value)


def test_a_refused_reference_and_evidence_name_the_way_through(proj, new_ticket):
    _own_app(proj)
    tid = new_ticket("Family tree")
    for text in (
        _refusal(lambda: tickets_steps.ref_add(proj, tid, LINK, "agent:claude")),
        _refusal(lambda: tickets_steps.refuse_secret_in_evidence(proj, [{"type": "url", "ref": LINK}])),
    ):
        assert "orch chat reply --ticket" in text and "without ?token=" in text


def test_a_refused_ticket_note_names_the_way_through_not_a_key(proj, new_ticket):
    _own_app(proj)
    tid = new_ticket("Family tree")
    text = _refusal(lambda: tickets.edit(proj, tid, None, "agent:claude", {"note": LINK}))
    assert "orch chat reply --ticket" in text and "orch secret add" not in text


def test_another_secret_gets_no_app_link_advice(proj, new_ticket):
    _own_app(proj)
    tid = new_ticket("Family tree")
    foreign = f"{PUB}/a/crm/?token={FOREIGN}"
    assert "orch chat reply" not in _refusal(
        lambda: tickets_steps.ref_add(proj, tid, foreign, "agent:claude")
    )
