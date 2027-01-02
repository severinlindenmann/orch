"""ORCH-1162: a cut phone comes off this workspace's list on the relay (DELETE /v1/phones/<ph_id>), so it no
longer receives what goes to `phones`; a relay that can't be reached is tried again on the next refresh. And
the helpers that work on a ticket a cut phone made are stopped."""

import pytest
from test_relay_client import connect

from orch import people, relay, runs, runs_live, tickets
from orch.errors import Refused

LEA, MAX, NEW = "ph_lea0000001", "ph_max0000001", "ph_new0000001"


def _phone(pid, name):
    return {"id": pid, "name": name, "online": True, "last_seen": None}


@pytest.fixture
def team(proj, run, rel):
    phones = [_phone(LEA, "Lea phone"), _phone(MAX, "Max phone"), _phone(NEW, "Pixel")]
    rel.snapshot["workspaces"]["phones"] = phones
    connect(run, rel)


def _paired(rel):
    return [p["id"] for p in rel.snapshot["workspaces"]["phones"]]


def test_drop_phone_takes_this_workspace_off_and_404_counts_as_off(proj, run, rel, team):
    assert relay.drop_phone(proj, LEA) == "off"
    assert rel.dropped == [LEA] and LEA not in _paired(rel)
    assert relay.drop_phone(proj, LEA) == "absent"  # the relay's own 404: already off
    with pytest.raises(Refused):
        relay.drop_phone(proj, "ph_../../x")


def test_an_old_relay_without_the_call_is_never_taken_for_off(proj, run, rel, team):
    rel.routes = [r for r in rel.routes if "v1/phones" not in str(r)]  # a relay before ORCH-1162: plain 404
    with pytest.raises(Refused, match="needs an update"):
        relay.drop_phone(proj, LEA)
    code, out, _ = run("people", "cut", LEA)
    assert code == 0 and "may still see new questions" in out and "sees nothing more" not in out


def test_a_phone_an_old_snapshot_misses_is_still_dropped_when_cut(proj, run, rel, team):
    rel.snapshot["workspaces"]["phones"].append(
        _phone("ph_late000001", "Late phone")
    )  # ticked after the refresh
    run("relay", "refresh")
    rel.snapshot["workspaces"]["phones"][-1]["name"] = "Renamed"
    code, out, _ = run("people", "cut", "ph_late000001")
    assert code == 0 and rel.dropped == ["ph_late000001"] and "sees nothing more" in out


def test_drop_never_raises_on_a_broken_snapshot(proj, run, rel, team):
    people.cut(proj, LEA)
    snap = proj / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    snap.write_text("{not json", encoding="utf-8")
    assert people.drop_cut_phones(proj) == []


def test_letting_a_cut_phone_in_again_says_to_tick_it_on_the_relay(proj, run, rel, team):
    run("people", "cut", LEA)
    run("relay", "refresh")  # the relay took it off: the snapshot no longer lists it
    code, out, _ = run("people", "let-in", LEA)
    assert code == 0 and "relay admin page" in out


def test_cut_drops_only_that_phone_on_the_relay(proj, run, rel, team):
    code, out, _ = run("people", "cut", LEA)
    assert code == 0, out
    assert rel.dropped == [LEA]
    assert "sees nothing more" in out
    assert _paired(rel) == [MAX, NEW]


def test_a_paired_phone_can_be_removed(proj, run, rel, team):
    """ORCH-6537: Settings, Relay shows Remove on every paired phone; one that belongs to nobody yet answered
    "That phone is not in the list" and stayed."""
    code, out, _ = run("people", "cut", NEW)
    assert code == 0 and rel.dropped == [NEW] and "sees nothing more" in out
    assert _paired(rel) == [LEA, MAX]
    gone = next(p for p in people.view(proj)["phones"] if p["id"] == NEW)
    assert gone["cut"] and gone["name"] == "Pixel"
    with pytest.raises(people.PhoneRefused):
        people.who_sent(proj, NEW, "text")
    with pytest.raises(Refused, match="not in the list"):
        people.cut(proj, "ph_nobody00001")  # neither paired nor known: as before


def test_relay_unreachable_is_tried_again_on_refresh(proj, run, rel, team, monkeypatch):
    real = relay.drop_phone
    monkeypatch.setattr(relay, "drop_phone", lambda root, ph: (_ for _ in ()).throw(Refused("offline")))
    code, out, _ = run("people", "cut", LEA)
    assert code == 0, out  # the cut itself holds
    assert "until the relay is reached again" in out
    assert people.load(proj)["devices"][0]["cut_at"]  # the cut is in the list either way
    monkeypatch.setattr(relay, "drop_phone", real)
    run("relay", "refresh")
    assert rel.dropped == [LEA]


def test_no_cut_phone_drops_nothing(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [_phone(LEA, "Lea phone")]
    connect(run, rel)
    assert people.drop_cut_phones(proj) == []
    people.cut(proj, LEA)
    people.let_in(proj, LEA)
    assert people.drop_cut_phones(proj) == []
    assert rel.dropped == []


def _running(proj, tid, by):
    rec = runs._new_record(tid, by, "claude", "live", tickets.load(proj, tid), None, proj)
    runs._write(proj, rec)
    return rec


def _from_phone(proj, phone):
    ext = {"relay": {"origin": "phone", "from": phone}}
    return tickets.create(proj, "From a phone", "human:sev", ext=ext)["id"]


def test_helpers_of_a_cut_phones_ticket_stop(proj, run, rel, team, monkeypatch):
    by_sev = tickets.create(proj, "Owner's work", "human:sev")["id"]
    from_max, from_lea = _from_phone(proj, MAX), _from_phone(proj, LEA)
    _running(proj, by_sev, "human:sev")
    _running(proj, from_max, runs_live.AUTOMATION_BY)
    _running(proj, from_lea, runs_live.AUTOMATION_BY)
    monkeypatch.setattr(runs, "state", lambda rec, at=None: "alive")
    stopped = []
    monkeypatch.setattr(runs_live, "stop", lambda root, tid, hold=False: stopped.append(tid) or True)

    assert runs_live.stop_not_allowed(proj, [LEA, MAX]) == []  # both may still start: nothing stops
    people.cut(proj, MAX)
    assert runs_live.stop_not_allowed(proj, [MAX]) == [from_max]  # only what this cut concerns
    assert stopped == [from_max]


def test_stop_never_raises_on_an_unreadable_run_folder(proj, monkeypatch):
    monkeypatch.setattr(runs_live, "records", lambda root: (_ for _ in ()).throw(OSError("gone")))
    assert runs_live.stop_not_allowed(proj, [LEA]) == []


def test_stop_never_stops_the_run_it_runs_inside(proj, run, rel, team, monkeypatch):
    tid = _from_phone(proj, LEA)
    _running(proj, tid, runs_live.AUTOMATION_BY)
    monkeypatch.setattr(runs, "state", lambda rec, at=None: "alive")
    monkeypatch.setattr(runs_live, "stop", lambda root, t, hold=False: True)
    people.cut(proj, LEA)
    monkeypatch.setenv("ORCH_TICKET", tid)
    assert runs_live.stop_not_allowed(proj, [LEA]) == []


@pytest.mark.parametrize(
    ("tids", "said"), [(["t_a"], "1 running helper."), (["t_a", "t_b"], "2 running helpers.")]
)
def test_cli_cut_reports_stopped_helpers(proj, run, rel, team, monkeypatch, tids, said):
    monkeypatch.setattr(runs_live, "stop_not_allowed", lambda root, phones: tids)
    code, out, _ = run("people", "cut", MAX)
    assert code == 0 and "Stopped " + said in out
