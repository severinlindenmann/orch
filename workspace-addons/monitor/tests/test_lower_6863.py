"""ORCH-6863: Monitor gives a heavy program less processor instead of stopping it, and gives it back."""

import json
import subprocess
import sys

import jsonschema
import pytest
from orch import normalprio

from orch_monitor import act, cli, loop, lower, owned, page, rules, store
from orch_monitor.sample import Proc

from .test_engine import CONTRACTS, T0, UID, make_env, smp


def N(pid, ppid, cpu, name="node", age=1000.0):
    return Proc(pid, ppid, UID, 100.0, cpu, age, name, name)


def aged(procs, t):
    """The same programs at time t (they started once, before T0)."""
    return [Proc(p.pid, p.ppid, p.uid, p.rss_mb, p.cpu, p.age_s + (t - T0), p.name, p.args) for p in procs]


def tick(env, t, procs, load=1.0):
    env["now"] = smp(t, procs=aged(procs, t))
    env["now"].load = (load, load, load)
    return loop.tick(env["root"], env["mem"], now=t, smp=env["now"])


@pytest.fixture
def env(ws, monkeypatch):
    e = make_env(ws, monkeypatch)
    monkeypatch.setenv("ORCH_RUN", "r_test")
    monkeypatch.setenv("ORCH_TICKET", e["tid"])
    monkeypatch.setenv("ORCH_ROOT", str(e["root"]))
    e["low"] = set()

    def set_(pid, low):
        (e["low"].add if low else e["low"].discard)(pid)
        return True

    monkeypatch.setattr(lower, "cannot", lambda: None)
    monkeypatch.setattr(lower, "_low", lambda pids: {p: p in e["low"] for p in pids})
    monkeypatch.setattr(lower, "_set", set_)
    monkeypatch.setattr(owned, "still_same", lambda pid, start: True)
    monkeypatch.setattr(loop.sample, "take", lambda *a: e["now"])  # a command looks at the same moment
    e["runs"][:] = [{"ticket": e["tid"], "run": "r1", "roots": [10]}]
    return e


HELPER = N(10, 1, 1.0, "claude")
JOB = [HELPER, N(11, 10, 900.0), N(12, 11, 300.0, "worker")]


def add(capsys, *extra, then="lower"):
    argv = ["rule", "add", "--watch", "programs:node", "--when", "cpu_pct>600 for 1m", "--then", then, "--json", *extra]
    assert cli.main(argv) == 0
    return json.loads(capsys.readouterr().out)


def said(env):
    return [a[2] for a in env["notices"] if a[0] == "log" and "slowed down" in a[2]]


def heavy(env, procs=JOB, start=T0, looks=3):
    for i in range(looks):
        tick(env, start + i * 60, procs=procs)


def test_a_heavy_job_and_what_it_started_are_slowed_down_and_told_once(env, capsys):
    r = add(capsys)
    assert r["state"] == "on" and r["watch"]["ticket"] == env["tid"]  # its own run only, at once
    tick(env, T0, procs=JOB)
    assert env["low"] == set()  # not before the minute is over
    heavy(env, start=T0 + 60, looks=4)
    assert env["low"] == {11, 12} and env["signals"] == []  # never the helper itself, nothing stopped
    assert len(said(env)) == 1


def test_a_lower_number_never_gives_the_speed_back(env, capsys):
    add(capsys)
    heavy(env)
    heavy(env, [HELPER, N(11, 10, 90.0), N(12, 11, 30.0, "worker")], T0 + 300)
    assert env["low"] == {11, 12}


def test_a_job_started_again_and_again_is_slowed_each_time(env, capsys):
    """The case of 31 Dec: more goes than the three an hour a stop rule may have."""
    add(capsys)
    for n in range(6):
        heavy(env, [HELPER, N(100 + n, 10, 900.0, age=10.0 - n * 300)], T0 + n * 300)
        assert 100 + n in env["low"], n


def test_the_speed_comes_back_when_the_rule_is_off_or_gone(env, capsys):
    r = add(capsys)
    heavy(env)
    assert cli.main(["rule", "off", r["id"]]) == 0
    tick(env, T0 + 400, procs=JOB)
    assert env["low"] == set() and store.state(env["root"])["lowered"] == {}
    capsys.readouterr()
    r2 = add(capsys)
    heavy(env, start=T0 + 500)
    assert env["low"] == {11, 12}
    store.remove_rule(env["root"], r2["id"])
    tick(env, T0 + 900, procs=JOB)
    assert env["low"] == set()


def test_full_speed_by_hand_holds_against_the_rule(env, capsys):
    add(capsys)
    heavy(env)
    assert cli.main(["raise", env["tid"]]) == 0
    assert "2 program(s) run at full speed again" in capsys.readouterr().out
    heavy(env, start=T0 + 300)
    assert env["low"] == set()


def test_a_helper_gives_speed_back_only_to_its_own_run(env, capsys):
    assert cli.main(["raise", "all"]) == 2
    assert "own run" in capsys.readouterr().err


def test_programs_that_were_low_before_are_left_alone(env, capsys):
    env["low"].add(12)  # another tool lowered it
    r = add(capsys)
    heavy(env)
    assert {x["pid"] for x in store.state(env["root"])["lowered"].values()} == {11}
    assert cli.main(["rule", "off", r["id"]]) == 0
    tick(env, T0 + 400, procs=JOB)
    assert 11 not in env["low"]


def test_the_list_is_saved_before_the_first_change(env, capsys, monkeypatch):
    add(capsys)
    seen = []
    monkeypatch.setattr(lower, "_set", lambda pid, low: seen.append(len(store.state(env["root"])["lowered"])) or True)
    heavy(env)
    assert seen and seen[0] == 2


def test_when_monitor_stops_nothing_stays_low(env, capsys, monkeypatch):
    add(capsys)
    heavy(env)
    monkeypatch.setattr(loop, "_forever", lambda *a: None)
    loop.run_forever(env["root"])
    assert env["low"] == set() and store.state(env["root"])["lowered"] == {}


def test_new_code_keeps_what_is_low(env, capsys, monkeypatch):
    add(capsys)
    heavy(env)

    def updated(*a):
        raise loop.Updated

    monkeypatch.setattr(loop, "_forever", updated)
    with pytest.raises(loop.Updated):
        loop.run_forever(env["root"])
    assert env["low"] == {11, 12}


def test_orch_pause_and_a_try_run_change_nothing(env, capsys, monkeypatch):
    r = add(capsys, "--any-ticket")
    assert r["state"] == "trying"  # reaches other runs: a person turns it on
    heavy(env)
    assert env["low"] == set()
    add(capsys)
    monkeypatch.setattr(act, "paused", lambda root: True)
    heavy(env, start=T0 + 600)
    assert env["low"] == set()


def test_a_full_computer_offers_to_slow_the_busiest_ticket(env, capsys, monkeypatch):
    for i in range(7):
        doc = tick(env, T0 + i * 60, JOB, load=9.0)
    a = next(a for a in doc["alerts"] if a["rule"] == "b-load-lower")
    assert a["verb"] == "lower" and a["ticket"] == env["tid"] and a["text"] == "node, worker use 12 cores."
    assert env["low"] == set()  # nothing before the click
    monkeypatch.setattr("time.time", lambda: T0 + 361)
    row = next(r for r in cli.needs_rows(env["root"]) if r["title"].startswith("Processor overloaded: slow"))
    assert row["actions"][0]["label"] == "Slow down"
    assert cli.main(["lower", a["proposal"]]) == 0
    assert env["low"] == {11, 12}
    doc = tick(env, T0 + 420, JOB)
    assert env["low"] == {11, 12}  # the load went down because of it: still slowed
    jsonschema.validate(doc, json.loads((CONTRACTS / "addons/monitor/status.schema.json").read_text()))
    assert doc["lowered"][0]["count"] == 2
    rows = page.build(page.from_api(doc))["views"]
    assert "Full speed again" in json.dumps(rows)


@pytest.mark.parametrize("change", [{"pick": "oldest"}, {"keep": 1}])
def test_lower_takes_every_match(change):
    with pytest.raises(rules.RuleError):
        rules.validate({"id": "r_abcdef12", "title": "x", "watch": {"programs": "node"},
                        "when": {"metric": "cpu_pct", "over": 600}, "then": {"do": "lower", **change}})  # fmt: skip


def test_other_systems_refuse_in_plain_words(env, capsys, monkeypatch):
    monkeypatch.setattr(lower, "cannot", lambda: lower.CANNOT)
    argv = ["rule", "add", "--watch", "programs:node", "--when", "cpu_pct>600", "--then", "lower"]
    assert cli.main(argv) == 2
    assert "only on a Mac" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform != "darwin", reason="the macOS background band")
def test_a_real_program_goes_low_and_back():
    p = subprocess.Popen(["/bin/sleep", "30"])
    try:
        assert lower._low([p.pid]) == {p.pid: False}
        assert lower._set(p.pid, True) and lower._low([p.pid]) == {p.pid: True}
        assert lower._set(p.pid, False) and lower._low([p.pid]) == {p.pid: False}
    finally:
        p.kill()
        p.wait()
    assert lower._low([p.pid]) == {}


def as_person(monkeypatch, *argv):
    """The same command outside the helper's run (inside it, --by human:... counts as the helper)."""
    with monkeypatch.context() as m:
        for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
            m.delenv(k, raising=False)
        return cli.main([*argv, "--by", "human:me"])


def test_a_helper_does_not_take_back_what_a_person_ordered(env, capsys, monkeypatch):
    r = add(capsys, "--any-ticket")  # reaches other runs: the person turns it on
    assert as_person(monkeypatch, "rule", "on", r["id"]) == 0
    heavy(env)
    assert env["low"] == {11, 12}
    capsys.readouterr()
    assert cli.main(["raise", env["tid"]]) == 2
    assert "The person's rule or click" in capsys.readouterr().err and env["low"] == {11, 12}
    assert as_person(monkeypatch, "raise", env["tid"]) == 0
    assert env["low"] == set()


def test_a_helpers_full_speed_does_not_hold_against_the_persons_rule(env, capsys, monkeypatch):
    add(capsys)
    heavy(env)
    assert cli.main(["raise", env["tid"]]) == 0 and env["low"] == set()
    capsys.readouterr()
    r = add(capsys, "--any-ticket")
    assert as_person(monkeypatch, "rule", "on", r["id"]) == 0
    heavy(env, start=T0 + 300)
    assert env["low"] == {11, 12}


def test_a_worker_whose_parent_ended_gets_its_speed_back(env, capsys):
    r = add(capsys)
    heavy(env)
    worker = N(13, 11, 300.0, "worker", age=-200.0)  # started after the job was slowed: born low
    env["low"].add(13)
    tick(env, T0 + 240, procs=[*JOB, worker])
    orphan = N(13, 1, 300.0, "worker", age=-200.0)
    tick(env, T0 + 300, procs=[HELPER, orphan])
    assert {x["pid"] for x in store.state(env["root"])["lowered"].values()} == {13}
    assert cli.main(["rule", "off", r["id"]]) == 0
    tick(env, T0 + 360, procs=[HELPER, orphan])
    assert 13 not in env["low"]


def test_a_failed_undo_is_tried_again(env, capsys, monkeypatch):
    r = add(capsys)
    heavy(env)
    assert cli.main(["rule", "off", r["id"]]) == 0
    with monkeypatch.context() as m:
        m.setattr(lower, "_set", lambda pid, low: False)
        tick(env, T0 + 300, procs=JOB)
    assert len(store.state(env["root"])["lowered"]) == 2
    tick(env, T0 + 360, procs=JOB)
    assert env["low"] == set()


def test_an_unread_program_list_forgets_nothing(env, capsys):
    add(capsys)
    heavy(env)
    x = smp(T0 + 300, procs=[], procs_ok=False)
    loop.tick(env["root"], env["mem"], now=T0 + 300, smp=x)
    assert len(store.state(env["root"])["lowered"]) == 2


def test_full_speed_by_hand_also_holds_for_what_the_job_starts_later(env, capsys):
    add(capsys)
    heavy(env)
    assert cli.main(["raise", env["tid"]]) == 0
    heavy(env, [*JOB, N(14, 11, 200.0, "worker", age=-250.0)], T0 + 300)
    assert env["low"] == set()


def test_a_person_takes_over_what_a_helper_ordered(env, capsys, monkeypatch):
    add(capsys)
    heavy(env)
    capsys.readouterr()
    r = add(capsys, "--any-ticket")
    assert as_person(monkeypatch, "rule", "on", r["id"]) == 0
    heavy(env, start=T0 + 300)
    assert cli.main(["raise", env["tid"]]) == 2
    for sub in ("off", "remove"):  # nor by ending the person's rule
        assert cli.main(["rule", sub, r["id"]]) == 2
    assert env["low"] == {11, 12}


def test_a_rule_the_person_turned_on_is_theirs_before_it_acts(env, capsys, monkeypatch):
    r = add(capsys)
    assert as_person(monkeypatch, "rule", "on", r["id"]) == 0
    for sub in ("on", "off", "remove"):
        assert cli.main(["rule", sub, r["id"]]) == 2
    assert "on the person's yes" in capsys.readouterr().err
    heavy(env)
    assert cli.main(["raise", env["tid"]]) == 2 and env["low"] == {11, 12}


def _order(env, st, rule, by, members, procs, t, **kw):
    return lower.apply(env["root"], st, rule, members, procs, set(), t, by, **kw)


def test_a_persons_rule_ends_the_click_of_a_helper(env):
    st = store.state(env["root"])
    job = [{"pid": 11, "start": T0 - 1000.0, "ticket": env["tid"]}]
    assert _order(env, st, "r_a", "agent:x", job, JOB, T0, click=True)
    _order(env, st, "r_b", "human:me", job, JOB, T0)
    assert {(r["rule"], r["by"], bool(r["click"])) for r in st["lowered"].values()} == {("r_b", "human:me", False)}
    lower.tend(env["root"], st, [], smp(T0, procs=JOB))  # the person's rule is gone
    assert st["lowered"] == {} and env["low"] == set()


def test_a_later_child_is_the_persons_when_one_of_its_parents_is(env):
    mid, worker = N(12, 11, 1.0, "mid"), N(13, 12, 1.0, "worker", age=-100.0)
    row = {"name": "x", "ticket": env["tid"], "at": T0}
    for first, second in ((11, 12), (12, 11)):
        env["low"].update({11, 12, 13})
        st = {"lowered": {
            f"{first}:0": {**row, "pid": first, "start": T0 - 1000.0, "rule": "r_a", "by": "own run: x"},
            f"{second}:0": {**row, "pid": second, "start": T0 - 1000.0, "rule": "r_b", "by": "human:me"},
        }}  # fmt: skip
        t = T0 + 200
        lower.adopt(st, smp(t, procs=aged([N(11, 10, 1.0), mid, worker], t)))
        assert [r["by"] for r in st["lowered"].values() if r["pid"] == 13] == ["human:me"]


def test_orch_takes_the_add_on_with_its_documentation_page():
    """orch leaves out an add-on whose docs file breaks a limit, without a word (six lines did, 31 Dec)."""
    from pathlib import Path

    from orch import addons

    assert addons.parse_manifest(Path(lower.__file__).with_name("orch-addon.toml"))["name"] == "monitor"


def test_the_page_says_it_in_plain_words():
    from orch_monitor import charts, words

    w, when = {"programs": "node"}, {"metric": "cpu_pct", "over": 600, "for": "1m"}
    say = lambda watch, when, then: words.rule_sentence({"watch": watch, "when": when, "then": then})
    first = "When node programs use over 600 % of a processor core for 1 minute, Monitor "
    assert say(w, when, {"do": "lower"}) == first + "slows them down."
    assert say(w, when, {"do": "suggest", "offer": "lower"}) == first + "suggests slowing them down."
    assert say(w, when, {"do": "suggest"}) == first + "suggests stopping them."
    b = next(r for r in rules.BUILTIN if r["id"] == "b-load-lower")
    assert words.rule_sentence(b).endswith("Monitor suggests slowing the busiest helper programs down.")
    titles = {"r_a": "Films"}
    a = {"rule": "r_a", "do": "lower", "names": ["node"], "target": "programs:r_a"}
    assert charts.action_line(a, titles) == "Films: Slowed down: node."
    assert (
        charts.action_line({"rule": "r_a", "do": "raise", "names": ["node"]}, titles)
        == "Films: Full speed again: node."
    )


def test_an_open_offer_stands_on_top_of_the_page_until_it_is_taken():
    from orch_monitor import words

    comp = {"id": "this", "cpu": {"busy": 99}, "memory": {"pressure": "low"}, "disks": [], "up": True}
    g = {"computer": "this", "ticket": "PIL-6", "can_lower": "s_1"}
    s = words.sentence({"groups": [g]}, comp)
    assert s["say"] == "The programs of PIL-6 use a lot of the processor."
    assert [(a["label"], a["verb"], a["target"]) for a in s["actions"]] == [("Slow down", "lower", "s_1")]
    assert words.sentence({"groups": [{**g, "slowed": "t_1"}]}, comp)["actions"] == []
    held = words.sentence({"groups": [g], "hold": {"on": True, "why": "processor"}}, comp)  # really overloaded
    assert held["say"] == "New helpers wait to start: the processor is overloaded."
    assert held["more"].startswith("The programs of PIL-6 use a lot of it.") and held["actions"][0]["verb"] == "lower"
    short = words.sentence({"groups": [g], "hold": {"on": True, "why": "memory"}}, comp)
    assert short["actions"] == []  # slowing down frees no memory


def test_a_wider_rule_puts_its_card_and_a_rule_elsewhere_offers_nothing_here(env, capsys):
    from orch_monitor import trycard, words

    r = add(capsys, "--any-ticket")
    assert trycard.wider(r)
    card = words.plan_card({**r, "do": "lower"}, {"would": ["node"]})
    assert "slowed down" in card["body"] and "times an hour" not in card["then"]
    with pytest.raises(rules.RuleError, match="only programs on this computer"):
        rules.validate({"id": "r_abcdef12", "title": "x", "computer": "others", "watch": {"computer": "this"},
                        "when": {"metric": "load_per_core", "over": 1}, "then": {"do": "suggest", "offer": "lower"}})  # fmt: skip


def test_the_next_ticket_is_offered_when_the_first_is_slowed(env):
    st = {"lowered": {"11:0": {"pid": 11}, "12:0": {"pid": 12}}}
    from orch_monitor import targets

    env["runs"].append({"ticket": "t_other1", "run": "r2", "roots": [20]})
    tick(env, T0, [*JOB, N(20, 1, 1.0, "claude"), N(21, 20, 200.0, "cargo")])
    ctx = targets.Ctx(sample=env["now"], now=T0, owned=store.state(env["root"])["owned"], helper_pids={10, 20})
    assert targets.busiest(ctx, {})["ticket"] == env["tid"]
    assert targets.busiest(ctx, st)["names"] == ["cargo"]


def test_the_band_is_read_from_the_base_priority(monkeypatch):
    """ORCH-6975: a busy program's current priority sinks into the band's numbers; the base one does not."""
    base = {1: 4, 2: 20, 3: 31}
    monkeypatch.setattr(normalprio, "priority", base.get)
    assert lower._low([1, 2, 3, 9]) == {1: True, 2: False, 3: False}  # 9 has ended: left out
