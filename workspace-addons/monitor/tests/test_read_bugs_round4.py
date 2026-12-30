"""Bugs found by reading (fourth round, ORCH-5134): each test fails on develop without its fix."""

import json
import time

import pytest

from orch_monitor import act, api, cli, loop, remote, store

from .test_engine import T0, P, make_env, smp, tick
from .test_remote import here, there


@pytest.fixture
def env(ws, monkeypatch):
    e = make_env(ws, monkeypatch)
    monkeypatch.setenv("ORCH_RUN", "")
    monkeypatch.setenv("ORCH_ROOT", str(e["root"]))
    return e


def _rule(env, **kw):
    r = {
        "schema": "orch.monitor.rule/1",
        "id": "r_1234567890",
        "title": "Many browsers",
        "watch": {"programs": "chrome", "started_by": "anyone"},
        "when": {"metric": "count", "over": 1, "for": "0s"},
        "then": {"do": "suggest"},
        "state": "on",
        "made_by": "human:anna",
        **kw,
    }
    from orch_monitor import rules

    r = rules.validate({**r, "id": rules.new_id()})
    store.save_rule(env["root"], r)
    return r


OURS = {"programs": "chrome", "started_by": "orch"}


def _hold(now):
    return {"b-load-busy|computer:this": {"rule": "b-load-busy", "why": "Processor busy", "since": now, "seen": now}}


def test_status_says_no_hold_once_the_loop_has_stopped(env, monkeypatch):
    """before-start lets helpers start when the loop has not looked in a while; the page still said they wait."""
    root, now = env["root"], time.time()
    monkeypatch.setattr(api.store, "now_doc", lambda r: None)
    monkeypatch.setattr("orch_monitor.sample.take", lambda *a, **k: smp(now))
    store.save_state(root, {**store.state(root), "holds": _hold(now - 5), "checked_at": now - 5})
    assert api.status(root)["holding"]  # it looked a moment ago: the hold counts
    store.save_state(root, {**store.state(root), "holds": _hold(now - 3600), "checked_at": now - 3600})
    assert cli.before_start(root, restart=lambda *a: None) == {"go": True}
    doc = api.status(root)
    assert doc["holding"] == [] and "New helpers wait" not in doc["sentence"]
    with store.busy(root):  # a long clean: the loop is alive and its hold stays
        assert api.status(root)["holding"]


def test_removing_a_rule_takes_its_open_card_back(env, monkeypatch, capsys):
    monkeypatch.setattr(cli, "is_person", lambda who: True)
    r = _rule(env, watch=OURS, then={"do": "stop"}, state="trying", ticket=env["tid"])
    st = store.state(env["root"])
    st["rules"][r["id"]] = {"card": {"q": "q7", "ticket": env["tid"], "state": "asked"}}
    store.save_state(env["root"], st)
    assert cli.main(["rule", "remove", r["id"]]) == 0
    asks = [a for a in env["notices"] if a[0] == "ask"]
    assert len(asks) == 1 and asks[0][1] == env["tid"] and asks[0][asks[0].index("--take-back") + 1] == "q7"


def test_removing_a_rule_with_an_answered_card_asks_nothing_back(env, monkeypatch, capsys):
    monkeypatch.setattr(cli, "is_person", lambda who: True)
    r = _rule(env, watch=OURS, then={"do": "stop"}, state="trying", ticket=env["tid"])
    st = store.state(env["root"])
    st["rules"][r["id"]] = {"card": {"q": "q7", "ticket": env["tid"], "state": "later"}}
    store.save_state(env["root"], st)
    assert cli.main(["rule", "remove", r["id"]]) == 0
    assert not [a for a in env["notices"] if a[0] == "ask"]


def test_a_rule_not_allowed_wide_offers_no_stop_for_programs_no_helper_started(env):
    """'Stop them' stopped the person's own programs, although only a rule a person allowed wide may do that."""
    r = _rule(env)
    doc = tick(env, T0, procs=[P(50, 1, "chrome"), P(51, 1, "chrome")])
    alert = next(a for a in doc["alerts"] if a["rule"] == r["id"])
    assert "proposal" not in alert


def test_an_open_suggestion_never_stops_a_program_without_a_launch_record(env):
    r = _rule(env)
    st = store.state(env["root"])
    procs = [P(50, 1, "chrome")]
    from orch_monitor import owned

    m = {"pid": 50, "start": owned.started_at(procs[0], T0), "name": "chrome", "memory_gb": 1.0, "ticket": None}
    st["proposals"]["s_1"] = {"verb": "stop", "rule": r["id"], "target": "x", "members": [m], "made": T0}
    with pytest.raises(PermissionError, match="orch monitor rule wide"):
        act.run_proposal(env["root"], "s_1", "human:anna", st, procs, set(), T0)
    assert env["signals"] == []
    store.save_rule(env["root"], {**r, "wide": True})
    assert act.run_proposal(env["root"], "s_1", "human:anna", st, procs, set(), T0)["stopped"] == 1


def _why_dropped(env, rid):
    return [a["why"] for a in store.actions(env["root"], rule=rid) if a.get("do") == "dropped"]


@pytest.mark.parametrize(("how", "why"), [("off", "the rule was turned off"), ("remove", "the rule was removed")])
def test_a_rule_turned_off_does_not_log_that_its_programs_ended(env, how, why):
    env["runs"][:] = [{"ticket": env["tid"], "run": "r1", "roots": [10]}]
    r = _rule(env, watch=OURS)
    procs = [P(10, 1, "claude"), P(11, 10, "chrome"), P(12, 10, "chrome")]
    doc = tick(env, T0, procs=procs)
    assert any(a["rule"] == r["id"] and a.get("proposal") for a in doc["alerts"])
    if how == "off":
        act.set_state(env["root"], r, "off")
    else:
        store.remove_rule(env["root"], r["id"])
    tick(env, T0 + 10, procs=procs)
    assert _why_dropped(env, r["id"]) == [why]


def test_a_dry_run_looks_at_services_and_other_computers_too(env, monkeypatch, capsys):
    root, now = env["root"], time.time()
    monkeypatch.setattr("orch_monitor.sample.take", lambda *a, **k: smp(now))
    monkeypatch.setattr(loop, "measure_folders", lambda *a, **k: {})
    monkeypatch.setattr(
        "orch_monitor.config.read", lambda r: ({"every_s": 10, "services": [{"name": "shop", "process": "shopd"}]}, [])
    )
    remote.add(root, {"name": "relay", "reach": "ssh:relay"})
    remote.save_looks(root, {"relay": {"name": "relay", "at": now - 20, "state": "up", "sample": there(now, free=5.0)}})
    svc = _rule(env, watch={"service": "shop"}, when={"metric": "down", "over": 0, "for": "0s"}, then={"do": "tell"})
    assert cli.main(["dry-run", "--json"]) == 0
    hits = {(x["rule"], x["target"]) for x in json.loads(capsys.readouterr().out)["dry_run"] if x["hit"]}
    assert (svc["id"], "service:shop") in hits
    assert ("b-others-disk", "disk:relay/main") in hits


def test_a_restarted_loop_keeps_the_alerts_of_other_computers(env):
    """The new loop knew no computer's numbers on its first look: every alert of another computer went away and
    was logged as ended, then came back minutes later as a new one."""
    root, now = env["root"], time.time()
    remote.add(root, {"name": "relay", "reach": "ssh:relay"})
    remote.save_looks(root, {"relay": {"name": "relay", "at": now - 20, "state": "up", "sample": there(now, free=5.0)}})
    key = "b-others-disk|disk:relay/main"
    st = store.state(root)
    st["episodes"] = {key: {"since": now - 900, "firing": True, "fired_at": now - 600}}
    st["alerts"] = {key: {"rule": "b-others-disk", "title": "Disk", "target": "disk:relay/main", "label": "relay",
                          "do": "tell", "value": 2.5, "since": now - 600}}  # fmt: skip
    store.save_state(root, st)
    mem = env["mem"]
    mem.board = remote.Board(probe_fn=lambda c, t: time.sleep(0.2) or {"name": c["name"], "at": t, "state": "up"})
    loop.recall_looks(root, mem, now)
    loop.tick(root, mem, now=now, smp=here(now))
    mem.board.close()
    assert key in store.state(root)["alerts"]


def test_a_restarted_loop_does_not_trust_an_old_look(env):
    root, now = env["root"], time.time()
    remote.save_looks(root, {"relay": {"name": "relay", "at": now - 3600, "state": "up", "sample": there(now)}})
    loop.recall_looks(root, env["mem"], now)
    assert env["mem"].board.looks == {}


def test_the_background_loop_recalls_the_looks_when_it_starts(env, monkeypatch):
    seen = []
    monkeypatch.setattr(loop, "recall_looks", lambda root, mem, now: seen.append(root))
    loop.run_forever(env["root"], stop=lambda: True)
    assert seen == [env["root"]]


def test_a_rule_on_a_folder_monitor_does_not_know_is_refused(env, capsys):
    """`--watch folders:test-home` (a typo) was saved and never fired."""
    argv = ["rule", "add", "--watch", "folders:test-home", "--when", "count>0", "--then", "tell"]
    assert cli.main(argv) != 0
    got = capsys.readouterr()
    assert "test-homes" in got.out + got.err
    assert store.own_rules(env["root"])[0] == []


def test_what_happened_names_a_rule_that_was_removed(env, monkeypatch):
    """ORCH-6729: it said "r_841ef553."."""
    from orch_monitor import charts

    monkeypatch.setattr(cli, "is_person", lambda who: True)
    root, r = env["root"], _rule(env)
    store.audit(root, {"rule": r["id"], "do": "tell"})
    store.audit(root, {"rule": "r_gone000000", "do": "tell"})  # a removal whose line is gone
    assert cli.main(["rule", "remove", r["id"]]) == 0
    texts = [i["title"] for i in charts.actions_list(store.actions(root), {})["items"]]
    assert texts == ["A rule that was removed.", "Many browsers."]
