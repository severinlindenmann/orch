"""testflight_asc.py waits until Apple is done with a build before adding it to the TestFlight group (ORCH-3624).

Release 78 got 404 NOT_FOUND adding a build that the list already showed as VALID. These tests drive the script's
waiting logic with a fake App Store Connect and a fake clock: no network, no key, no sleep.
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("testflight_asc", ROOT / "mobile" / "scripts" / "testflight_asc.py")
asc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(asc)

BID, GID = "b-1", "g-1"
NOT_FOUND = {"err": 404, "body": "There is no resource of type 'builds'"}


class FakeASC:
    """Answers per endpoint from a script of replies; the last reply repeats."""

    def __init__(self, states=("VALID",), beta=("IN_BETA_TESTING",), adds=({},), group=True, loc=True):
        self.replies = {
            "builds": [{"data": [{"id": BID, "attributes": {"processingState": s}}]} for s in states],
            "beta": [b if isinstance(b, dict) else {"data": {"attributes": {"internalBuildState": b}}} for b in beta],
            "add": list(adds),
        }
        self.group, self.loc = group, loc
        self.log = []
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def _next(self, k):
        q = self.replies[k]
        return q.pop(0) if len(q) > 1 else q[0]

    def __call__(self, m, p, b=None):
        self.log.append((m, p.split("?")[0]))
        if p.startswith("/v1/builds?"):
            return self._next("builds")
        if p.endswith("/buildBetaDetail"):
            return self._next("beta")
        if p.startswith("/v1/betaGroups?"):
            return {"data": [{"id": GID}]} if self.group else {"data": []}
        if p == f"/v1/betaGroups/{GID}/relationships/builds":
            assert b == {"data": [{"type": "builds", "id": BID}]}
            return self._next("add")
        if p.endswith("/betaBuildLocalizations") and m == "GET":
            return {"data": [{"id": "l-1"}]} if self.loc else {"data": []}
        if "betaBuildLocalizations" in p:
            return {}
        raise AssertionError((m, p))

    def go(self, wait=1800):
        return asc.run(self, "261209.215814", "notes", app="A", group="Owner", wait=wait,
                       clock=self.clock, sleep=self.sleep, poll=20)

    def adds(self):
        return sum(1 for m, p in self.log if m == "POST" and p.endswith("/relationships/builds"))


def test_release_78_case_a_404_after_valid_is_retried_until_the_add_works():
    f = FakeASC(adds=(NOT_FOUND, NOT_FOUND, {}))
    assert f.go() == BID
    assert f.adds() == 3
    assert ("PATCH", "/v1/betaBuildLocalizations/l-1") in f.log  # What to test is set after the add


def test_it_waits_for_valid_and_for_the_beta_detail_before_adding():
    f = FakeASC(states=("PROCESSING", "PROCESSING", "VALID"), beta=(NOT_FOUND, "PROCESSING", "READY_FOR_BETA_TESTING"))
    f.go()
    first_add = next(i for i, (m, p) in enumerate(f.log) if m == "POST")
    assert [p for m, p in f.log[:first_add]].count("/v1/builds") == 3
    assert [p for m, p in f.log[:first_add]].count(f"/v1/builds/{BID}/buildBetaDetail") == 3
    assert f.adds() == 1


def test_a_409_and_network_blips_are_retried_too():
    f = FakeASC(adds=({"err": 409, "body": "conflict"}, {"err": "timed out"}, {"err": 503}, {}))
    f.go()
    assert f.adds() == 4


def test_the_wait_ends_with_a_clear_error_at_the_deadline():
    f = FakeASC(adds=(NOT_FOUND,))
    with pytest.raises(asc.Fail, match=r"still fails after the wait \(404\).*rerun"):
        f.go(wait=600)
    assert f.now <= 600 + 20
    assert f.adds() == 600 // 20 + 1


def test_processing_that_never_ends_times_out_with_the_state():
    f = FakeASC(states=("PROCESSING",))
    with pytest.raises(asc.Fail, match="still PROCESSING after the wait"):
        f.go(wait=100)
    assert ("POST", f"/v1/betaGroups/{GID}/relationships/builds") not in f.log


def test_one_deadline_for_all_steps():
    f = FakeASC(states=("PROCESSING",) * 4 + ("VALID",), adds=(NOT_FOUND,))
    with pytest.raises(asc.Fail):
        f.go(wait=200)
    assert f.now <= 220  # the group step did not get a fresh 200 s of its own


@pytest.mark.parametrize("state", ["FAILED", "INVALID"])
def test_a_failed_build_stops_at_once(state):
    f = FakeASC(states=(state,))
    with pytest.raises(asc.Fail, match=state):
        f.go()
    assert f.now == 0


def test_missing_export_compliance_stops_at_once():
    f = FakeASC(beta=("MISSING_EXPORT_COMPLIANCE",))
    with pytest.raises(asc.Fail, match="MISSING_EXPORT_COMPLIANCE"):
        f.go()
    assert f.adds() == 0


def test_other_client_errors_and_auth_are_not_retried():
    f = FakeASC(adds=({"err": 422, "body": "bad"},))
    with pytest.raises(asc.Fail, match="422"):
        f.go()
    assert f.adds() == 1
    f = FakeASC(adds=({"err": 401, "body": "no"},))
    with pytest.raises(asc.Fail, match="refused the key"):
        f.go()


def test_missing_group_names_the_fix():
    with pytest.raises(asc.Fail, match="ASC_BETA_GROUP"):
        FakeASC(group=False).go()


def test_what_to_test_is_created_when_the_build_has_no_localization():
    f = FakeASC(loc=False)
    f.go()
    assert ("POST", "/v1/betaBuildLocalizations") in f.log


def test_the_module_imports_without_pyjwt_or_a_key():
    # the network part (pyjwt, the .p8) is only touched by main(); CI's brand job has neither
    assert callable(asc.run) and asc.WAIT == 1800
