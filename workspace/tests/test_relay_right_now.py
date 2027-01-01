"""ORCH-6982: work of a person the relay signed in (`human:relay.rp_...`) is checked against their right on
the relay at the moment it takes effect, not the one they had when they queued it."""

import pytest
from test_phone_relay_person import _old_file
from test_relay_client import connect

from orch import net, people, signin_relay

ANNA, BEN = "rp_anna000000000001", "rp_ben00000000000001"
OWNER, MEMBER = "human:relay." + ANNA, "human:relay." + BEN


@pytest.fixture
def two(proj, run, rel):
    signin_relay.reset_memory()
    rel.people.update({ANNA: "owner", BEN: "member"})
    connect(run, rel)
    yield rel
    signin_relay.reset_memory()


def _later():
    signin_relay.reset_memory()  # as a minute later: the relay is asked again


@pytest.mark.parametrize("list_on", [False, True])
def test_a_removed_persons_queued_start_and_rule_no_longer_pass(proj, two, new_ticket, list_on):
    if list_on:
        _old_file(proj, {})  # a people list from before ORCH-6954
    tid = new_ticket()
    assert people.person_may(proj, MEMBER, "start")
    assert people.start_allowed(proj, tid, MEMBER) == (True, None)
    two.people[BEN] = None
    _later()
    assert not people.person_may(proj, MEMBER, "start")
    ok, why = people.start_allowed(proj, tid, MEMBER)
    assert not ok and "may not start work here" in why


def test_only_an_owner_has_what_needs_decide_and_start(proj, two):
    assert people.person_may(proj, OWNER, "decide", "start")
    assert not people.person_may(proj, MEMBER, "decide", "start")
    assert people.person_may(proj, MEMBER, "decide")
    two.people[ANNA] = "member"  # downgraded
    _later()
    assert not people.person_may(proj, OWNER, "decide", "start")


def test_an_unreachable_relay_keeps_its_last_answer_for_a_day(proj, two, monkeypatch):
    assert people.person_may(proj, MEMBER, "start")
    two.check_down = True
    _later()
    assert people.person_may(proj, MEMBER, "start")
    assert not people.person_may(proj, OWNER, "start")  # never asked about: no
    then = signin_relay._now() + signin_relay.OFFLINE_MAX
    monkeypatch.setattr(signin_relay, "_now", lambda: then)
    _later()
    assert not people.person_may(proj, MEMBER, "start")


def test_a_refused_workspace_token_counts_no_old_answer(proj, two, monkeypatch):
    assert people.person_may(proj, MEMBER, "start")
    assert people.person_may(proj, OWNER, "start")

    def refused(*_a, **_k):
        err = net.Refused("no")
        err.status = 401
        raise err

    monkeypatch.setattr(net, "call_json", refused)
    _later()
    assert not people.person_may(proj, MEMBER, "start")
    monkeypatch.undo()
    two.check_down = True  # an outage after the refusal: the answers from before it stay gone, everybody's
    _later()
    assert not people.person_may(proj, MEMBER, "start")
    assert not people.person_may(proj, OWNER, "start")


def test_an_answer_about_another_workspace_counts_nothing(proj, two, monkeypatch):
    assert people.person_may(proj, MEMBER, "start")
    two.check_down = True
    real = signin_relay._connected
    monkeypatch.setattr(signin_relay, "_connected", lambda r: {**real(r), "workspace": "ws_other000001"})
    _later()
    assert not people.person_may(proj, MEMBER, "start")


@pytest.mark.parametrize("by", ["human:relay.", "human:relay.nonsense", MEMBER])
def test_without_a_relay_a_relay_person_may_nothing(proj, by):
    signin_relay.reset_memory()
    assert not people.person_may(proj, by, "start")


def test_others_are_as_before(proj):
    assert people.person_may(proj, "human:lume", "decide", "start")
    assert people.person_may(proj, "human:pw.p_1a2b3c4d5e6f", "start")
