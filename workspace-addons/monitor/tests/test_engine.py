"""The loop with recorded samples: holds, try runs, stops inside the guard rails, notices, audit, documents."""

import json
import os
import signal
from pathlib import Path

import jsonschema
import pytest

from orch_monitor import act, api, cli, loop, owned, rules, store
from orch_monitor.sample import Disk, Proc, Sample

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts"
T0 = 2_000_000_000.0
UID = os.getuid() if hasattr(os, "getuid") else None


def P(pid, ppid, name, age=1000.0, rss=1024.0):
    return Proc(pid, ppid, UID, rss, 5.0, age, name, name)


def smp(t, mem_avail=8.0, free=100.0, procs=(), procs_ok=True, cpu=20.0, load=1.0, total=400.0):
    return Sample(
        t=t,
        cores=4,
        cpu_pct=cpu,
        load=(load, load, load),
        memory_total_gb=16.0,
        memory_available_gb=mem_avail,
        pressure_level="normal",
        swap_used_gb=0.0,
        disks=[Disk("main", "/", "Main disk", False, total, free)],
        procs=list(procs),
        procs_ok=procs_ok,
    )


@pytest.fixture
def env(ws, monkeypatch):
    return make_env(ws, monkeypatch)


def make_env(ws, monkeypatch):
    """The loop with its outside world faked (signals, notices, runs, the orch disk); test_leftovers_spikes too."""
    root, ticket = ws
    tid = ticket["id"]
    notices, signals, runs = [], [], []
    monkeypatch.setattr(act, "orch_call", lambda r, a, timeout=30: notices.append(a) or (0, "{}"))
    monkeypatch.setattr(act, "_send", lambda pid, force: signals.append((pid, force)) or True)
    monkeypatch.setattr(act, "_still_same", lambda pid, start: True)
    monkeypatch.setattr(owned, "live_runs", lambda r: list(runs))
    monkeypatch.setattr(loop.sample, "orch_disk", lambda r, ds: ds[0] if ds else None)
    mem = loop.Memory()
    mem.folders = {e: {"size_gb": 0.0, "count": 0, "can_go_gb": 0.0, "measured_at": T0} for e in loop.catalogue.ALL}
    mem.folders_at = T0 + 10**6  # no folder walk in these tests
    return {"root": root, "tid": tid, "notices": notices, "signals": signals, "runs": runs, "mem": mem}


def tick(env, t, **kw):
    return loop.tick(env["root"], env["mem"], now=t, smp=smp(t, **kw))


def test_memory_pressure_holds_new_helpers_and_lifts_by_itself(env, monkeypatch):
    root = env["root"]
    for i in range(7):
        doc = tick(env, T0 + i * 60, mem_avail=1.0)  # 93.8% pressure for 6 minutes
    assert doc["holding"] and doc["holding"][0]["rule"] == "b-memory-busy"
    monkeypatch.setattr("time.time", lambda: T0 + 6 * 60 + 1)
    assert cli.before_start(root)["go"] is False
    assert "Monitor:" in cli.before_start(root)["why"]
    rows = cli.needs_rows(root)
    assert rows[0]["kind"] == "monitor:hold" and "phone" not in rows[0] and rows[0]["tone"] == "bad"
    # ORCH-4802: plain words, the phrase once and no measure name
    assert rows[0]["title"] == "New helpers wait: memory is nearly full"
    assert rows[0]["text"] == "They start by themselves when it calms down."
    for title, metric, label, says in [
        ("Processor overloaded: new helpers wait", "load_per_core", "this computer", "this computer is busy"),
        ("Disk nearly full: new helpers wait", "free_gb", "/", "the disk is nearly full"),
    ]:
        why = act._words({"title": title, "when": {"metric": metric}}, {"label": label}, 1.6)
        assert cli._hold_words(why)[0] == says, why
    doc = tick(env, T0 + 7 * 60, mem_avail=4.0)  # 75%: under the clear level
    assert doc["holding"] == []
    monkeypatch.setattr("time.time", lambda: T0 + 7 * 60 + 1)
    assert cli.before_start(root) == {"go": True}


def _start(env, monkeypatch, t, per_core):
    monkeypatch.setattr("time.time", lambda: t + 1)
    return cli.before_start(env["root"], load_now=per_core)


def test_a_high_load_on_a_half_idle_processor_holds_no_start(env, monkeypatch):
    """ORCH-4861: many short programs pushed the load over 1.0 per core while half the processor was idle."""
    for i in range(8):
        t = T0 + i * 60
        doc = tick(env, t, load=8.0, cpu=45.0)  # 4 cores: 2.0 per core
    assert doc["holding"] == []
    assert _start(env, monkeypatch, t, 2.0) == {"go": True}


def test_a_high_load_on_a_busy_processor_holds_until_the_processor_is_free(env, monkeypatch):
    for i in range(5):
        doc = tick(env, T0 + i * 60, load=8.0, cpu=95.0)
    assert doc["holding"] == []  # not five minutes yet
    doc = tick(env, T0 + 5 * 60, load=8.0, cpu=95.0)
    assert [h["rule"] for h in doc["holding"]] == ["b-load-busy"]
    assert _start(env, monkeypatch, T0 + 5 * 60, 2.0)["go"] is False
    doc = tick(env, T0 + 6 * 60, load=8.0, cpu=60.0)  # under 70, not yet under the clear level 50
    assert [h["rule"] for h in doc["holding"]] == ["b-load-busy"]
    doc = tick(env, T0 + 7 * 60, load=8.0, cpu=40.0)  # the load average still lags behind
    assert doc["holding"] == []
    assert _start(env, monkeypatch, T0 + 7 * 60, 2.0) == {"go": True}


def test_no_loop_never_blocks_a_start(env):
    assert cli.before_start(env["root"]) == {"go": True}


def test_the_ticket_waits_a_hold_set_are_lifted_when_the_hold_clears(env, monkeypatch):
    """ORCH-4047: a start held by Monitor left 38 tickets Waiting for 36 h after the hold was gone."""
    from orch import startask, tickets

    root, tid = env["root"], env["tid"]
    other = tickets.create(root, "Their own wait", "human:t")["id"]
    tickets.wait(root, other, None, "external:the customer", "human:t")
    for i in range(7):
        tick(env, T0 + i * 60, mem_avail=1.0)
    monkeypatch.setattr("time.time", lambda: T0 + 6 * 60 + 1)
    w = cli.before_start(root)
    startask.hold(root, tid, startask.Wait(loop.ADDON, w["why"], None))  # what the core does on the wait
    assert tickets.load(root, tid)["status"] == "waiting"
    tick(env, T0 + 7 * 60 + 1, mem_avail=1.0)  # still holding: the wait stays
    assert tickets.load(root, tid)["status"] == "waiting"
    assert store.state(root).get("lift_waits") is True
    doc = tick(env, T0 + 8 * 60, mem_avail=4.0)  # the hold clears
    assert doc["holding"] == []
    t = tickets.load(root, tid)
    assert t["status"] == "open" and t["waiting_on"] is None
    assert t["history"][-1]["text"] == "No longer waiting: Monitor: the computer is fine again"
    assert tickets.load(root, other)["waiting_on"]["ref"] == "the customer"  # not Monitor's
    assert "lift_waits" not in store.state(root)
    log = (store.base(root) / "actions.jsonl").read_text(encoding="utf-8").splitlines()
    lifted = [json.loads(x) for x in log if '"lifted"' in x]
    assert lifted[-1]["tickets"] == [t.get("key") or tid] and "no longer wait" in lifted[-1]["text"]


def test_a_failed_lift_is_tried_again_on_the_next_look(env, monkeypatch):
    from orch import startask

    st = {"holds": {"x": {}}}
    assert loop.lift_waits(env["root"], st) == [] and st["lift_waits"] is True
    st["holds"] = {}

    def broken(*a, **k):
        raise OSError("busy")

    monkeypatch.setattr(startask, "held", broken)
    assert loop.lift_waits(env["root"], st) == [] and st["lift_waits"] is True


def test_pause_never_lifts_a_disk_hold(env, monkeypatch):
    monkeypatch.setattr(act, "paused", lambda r: True)
    doc = tick(env, T0, free=5.0)
    doc = tick(env, T0 + 61, free=5.0)
    assert [h["rule"] for h in doc["holding"]] == ["b-disk-reserve"]


def test_a_rule_file_or_override_with_a_wrong_type_never_stops_the_tick(env):
    """ORCH-3989: limits as a number or metric as a list raised a plain Python error in every tick."""
    root = env["root"]
    good = {"title": "x", "watch": {"computer": "this"}, "then": {"do": "tell"}}
    for rid, extra in (
        ("r_badlim01", {"when": {"metric": "cpu_pct", "over": 90}, "limits": 5}),
        ("r_badmet01", {"when": {"metric": ["count"], "over": 2}}),
    ):
        (store.rules_dir(root) / f"{rid}.json").write_text(json.dumps({**good, "id": rid, **extra}))
    (store.base(root) / "builtin.json").write_text(
        json.dumps({"b-disk-reserve": {"limits": 5}, "b-disk-low": {"when": {"metric": ["free_gb"]}}})
    )
    tick(env, T0, free=5.0)
    doc = tick(env, T0 + 61, free=5.0)  # the built-ins still run: the disk reserve holds new helpers
    assert [h["rule"] for h in doc["holding"]] == ["b-disk-reserve"]
    problems = store.state(root)["problems"]
    assert any(p.startswith("r_badlim01.json: limits is an object") for p in problems)
    assert any(p.startswith("r_badmet01.json: A computer rule measures one of") for p in problems)
    assert any(p.startswith("builtin.json (b-disk-reserve)") for p in problems)
    assert any(p.startswith("builtin.json (b-disk-low)") for p in problems)
    assert (store.base(root) / "now.json").is_file()


def _sim_rule(root, tid, state="trying", **kw):
    r = rules.validate(
        {
            "id": "r_sim00001",
            "title": "No more than 1 Simulator",
            "watch": {"programs": "Simulator"},
            "when": {"metric": "count", "over": 1, "for": "0s"},
            "then": {"do": "stop", "pick": "oldest", "keep": 1},
            "tell": "starter",
            "ticket": tid,
            "made_by": "agent:claude",
            **kw,
        }
    )
    r["state"] = state
    if state == "on":
        r["allowed_by"] = "human:test"
        r["allowed_hash"] = rules.content_hash(r)
    store.save_rule(root, r)
    return r


def _sims(env):
    env["runs"][:] = [{"ticket": env["tid"], "run": "r1", "roots": [10]}]
    return [
        P(10, 1, "claude"),
        P(11, 10, "Simulator", age=900),
        P(12, 10, "Simulator", age=300),
        P(30, 1, "Simulator", age=5000),
    ]


def test_an_unread_program_list_keeps_launch_records_episodes_and_alerts(env):
    """ps failed or took too long (an empty list): the programs did not end, so nothing about them is dropped."""
    procs = _sims(env)
    _sim_rule(env["root"], env["tid"])
    tick(env, T0, procs=procs)
    before = store.state(env["root"])
    assert before["owned"] and any(k.startswith("r_sim00001|") for k in before["episodes"])
    env["runs"][:] = []  # the helper finished: its programs keep their ticket only through the launch records
    tick(env, T0 + 60, procs=(), procs_ok=False)
    after = store.state(env["root"])
    assert set(after["owned"]) == set(before["owned"])
    assert set(after["episodes"]) == set(before["episodes"])
    assert after.get("alerts", {}) == before.get("alerts", {})
    tick(env, T0 + 120, procs=())  # a list that WAS read and holds none of them: now they are gone
    gone = store.state(env["root"])
    assert gone["owned"] == {} and not any(k.startswith("r_sim00001|") for k in gone["episodes"])


def _on_rule(root, rid, title, watch, when):
    r = rules.validate(
        {"id": rid, "title": title, "watch": watch, "when": when, "then": {"do": "tell"}, "tell": "home",
         "made_by": "human:test"}
    )  # fmt: skip
    r["state"], r["allowed_by"] = "on", "human:test"
    r["allowed_hash"] = rules.content_hash(r)
    store.save_rule(root, r)


def _has_alert(doc, rid):
    return any(a["rule"] == rid for a in doc["alerts"])


def test_an_unread_program_list_clears_no_alert_of_a_rule_on_anyones_programs(env):
    """A rule on programs anyone started always has one target, so an unread list looked like "none run": clear
    (ORCH-5489)."""
    watch = {"programs": "Simulator", "started_by": "anyone"}
    _on_rule(env["root"], "r_any00001", "A Simulator runs", watch, {"metric": "count", "over": 0, "for": "0s"})
    assert _has_alert(tick(env, T0, procs=[P(12, 1, "Simulator")]), "r_any00001")
    assert _has_alert(tick(env, T0 + 10, procs=(), procs_ok=False), "r_any00001")
    assert not _has_alert(tick(env, T0 + 20, procs=()), "r_any00001")  # read, and it is gone


def test_an_unread_program_list_never_says_a_service_is_down(env, monkeypatch):
    """A service known by its program (no port): an unread list is unknown, not down (ORCH-5489)."""
    svc = {"name": "guard", "process": "guard-program"}
    monkeypatch.setattr(loop.config, "read", lambda root: ({"every_s": 10, "services": [svc]}, []))
    when = {"metric": "down", "over": 0, "for": "0s"}
    _on_rule(env["root"], "r_svc00001", "The guard is down", {"service": "guard"}, when)
    assert not _has_alert(tick(env, T0, procs=[P(12, 1, "guard-program")]), "r_svc00001")
    assert not _has_alert(tick(env, T0 + 10, procs=(), procs_ok=False), "r_svc00001")
    assert _has_alert(tick(env, T0 + 20, procs=()), "r_svc00001")  # read, and it does not run


def test_a_pressed_stop_with_an_unread_program_list_keeps_the_suggestion(env, monkeypatch, capsys):
    pid = _open_suggestion(env)
    monkeypatch.setattr(cli, "is_person", lambda who: True)
    monkeypatch.setattr("time.time", lambda: T0 + 602)
    monkeypatch.setattr("orch_monitor.sample.take", lambda *a, **k: smp(T0 + 602, procs_ok=False))
    rc = cli.main(["act", "stop", "--by", "human:test", "--json", "--", pid])
    got = capsys.readouterr()
    assert rc == 2 and "could not be read" in got.out + got.err
    assert pid in store.state(env["root"])["proposals"] and env["signals"] == []


def test_try_run_records_and_stops_nothing(env):
    procs = _sims(env)
    _sim_rule(env["root"], env["tid"])
    tick(env, T0, procs=procs)
    assert env["signals"] == []
    tries = [a for a in store.actions(env["root"]) if a.get("try")]
    assert tries and tries[0]["count"] == 1 and tries[0]["names"] == ["Simulator"]
    assert api.rules_doc(env["root"])["rules"][-1]["tries"] == 1


def test_on_rule_stops_the_oldest_own_program_politely_and_tells_the_ticket(env):
    procs = _sims(env)
    _sim_rule(env["root"], env["tid"], state="on")
    tick(env, T0, procs=procs)
    assert env["signals"] == [(11, False)]  # oldest of the run, polite; pid 30 (the person's) untouched
    assert any(a[0] == "log" and a[1] == env["tid"] and "Monitor stopped 1 program" in a[2] for a in env["notices"])
    st = store.state(env["root"])
    assert next(iter(st["pending_stops"].values()))["pid"] == 11
    # 20 s later it still runs: forced, after the same start check
    procs2 = [p for p in procs]
    for p in procs2:
        p.age_s += 25
    tick(env, T0 + 25, procs=procs2)
    assert (11, True) in env["signals"]


def test_a_changed_rule_goes_back_to_trying(env):
    procs = _sims(env)
    r = _sim_rule(env["root"], env["tid"], state="on")
    r["then"]["keep"] = 0  # edited by hand after the yes
    store.save_rule(env["root"], r)
    tick(env, T0, procs=procs)
    assert env["signals"] == []
    assert store.find_rule(env["root"], r["id"])["state"] == "trying"


def test_pause_stops_every_stop(env, monkeypatch):
    procs = _sims(env)
    _sim_rule(env["root"], env["tid"], state="on")
    monkeypatch.setattr(act, "paused", lambda r: True)
    tick(env, T0, procs=procs)
    assert env["signals"] == []
    assert any(a.get("skipped") == "orch pause is on" for a in store.actions(env["root"]))


def test_three_actions_an_hour_then_the_rule_goes_back_to_trying(env):
    root = env["root"]
    _sim_rule(root, env["tid"], state="on")
    t = T0
    pid = 100
    for episode in range(6):
        env["runs"][:] = [{"ticket": env["tid"], "run": "r1", "roots": [10]}]
        procs = [P(10, 1, "claude"), P(pid, 10, "Simulator", age=50), P(pid + 1, 10, "Simulator", age=40)]
        tick(env, t, procs=procs)  # fires and acts (or hits the limit)
        tick(env, t + 1, procs=[P(10, 1, "claude")])  # programs gone: the episode ends
        t += 120
        pid += 10
    stops = [s for s in env["signals"] if not s[1]]
    assert len(stops) == 3  # at most 3 an hour
    assert store.find_rule(root, "r_sim00001")["state"] == "trying"  # limit hit in two episodes in a row


def test_a_stop_acts_once_then_waits_before_the_next_one(env):
    """ORCH-3810: pick oldest took one program per 10 s look (3 in 30 s, limit used up). Now one stop, a post-check,
    and the next stop only after the gap."""
    root = env["root"]
    env["runs"][:] = [{"ticket": env["tid"], "run": "r1", "roots": [10]}]
    procs = [P(10, 1, "claude")] + [P(11 + i, 10, "Simulator", age=900 - i * 100) for i in range(4)]
    _sim_rule(root, env["tid"], state="on")
    for i in range(12):  # two minutes of looks, every 10 s
        live = [p for p in procs if p.pid not in {s[0] for s in env["signals"]}]
        tick(env, T0 + i * 10, procs=live)
    polite = [s for s in env["signals"] if not s[1]]
    assert polite == [(11, False)]  # one program, not one per look
    assert [a["do"] for a in store.actions(root) if a.get("do") == "post-check"] == ["post-check"]
    live = [p for p in procs if p.pid not in {s[0] for s in env["signals"]}]
    tick(env, T0 + act.ACT_GAP_S + 1, procs=live)  # still too many after the gap: the next one
    assert [s for s in env["signals"] if not s[1]] == [(11, False), (12, False)]
    assert store.find_rule(root, "r_sim00001")["state"] == "on"  # never pushed back to trying by itself


def _clean_rule(root, state="on"):
    r = rules.validate(
        {
            "id": "r_npm00001",
            "title": "Tidy the npm cache",
            "watch": {"folders": "npm-cache"},
            "when": {"metric": "size_gb", "over": 3, "for": "0s"},
            "then": {"do": "clean", "entry": "npm-cache"},
            "made_by": "agent:claude",
        }
    )
    r["state"] = state
    if state == "on":
        r["allowed_by"] = "human:test"
        r["allowed_hash"] = rules.content_hash(r)
    store.save_rule(root, r)
    return r


@pytest.fixture
def fake_clean(env, monkeypatch):
    calls = {"find": 0, "dirs": 0, "clean": 0}
    cat = loop.catalogue

    def find(entry, root=None, now=None, cwds=None):
        calls["find"] += 1
        return [cat.Candidate(entry, 5 * cat.GB, 0.0, None)]

    def clean(entry, cands, root):
        calls["clean"] += 1
        return [{"path": entry, "ok": True, "freed_gb": 0.5}]  # the cache stays above the limit

    def dirs():
        calls["dirs"] += 1
        return []

    monkeypatch.setattr(cat, "find", find)
    monkeypatch.setattr(cat, "clean", clean)
    monkeypatch.setattr(cat, "process_dirs", dirs)
    env["mem"].folders["npm-cache"]["size_gb"] = 5.0
    return calls


def test_a_clean_that_leaves_the_cache_big_runs_once_not_on_every_look(env, fake_clean):
    _clean_rule(env["root"])
    for i in range(12):
        tick(env, T0 + i * 10)
    assert fake_clean["clean"] == 1  # was 3 in 30 s
    assert fake_clean["find"] == 1 and fake_clean["dirs"] == 1  # no lsof on every look
    tick(env, T0 + act.ACT_GAP_S + 5)
    assert fake_clean["clean"] == 2


def test_a_cache_too_big_to_walk_still_fires_its_rule(env, fake_clean, monkeypatch):
    """The whole way: folders on the disk, Monitor's own measure, the built-in 'over 5 GB for 1 hour' (ORCH-5342)."""
    cat = loop.catalogue
    base = Path(os.environ["HOME"]) / ".cache" / "uv" / "archive-v0"  # the guard's private home
    for i in range(300):
        d = base / f"p{i}" / "lib"
        d.mkdir(parents=True)
        (d / "a.bin").write_bytes(b"x" * 50)
    monkeypatch.setattr(cat, "GB", 1000)  # the cache is 15 "GB"
    monkeypatch.setattr(cat, "SIZE_MAX_ENTRIES", 60)  # one look sees a small part: under 5
    monkeypatch.setattr(cat, "_walked", {})
    monkeypatch.setattr(cat, "_tool", lambda e: "/bin/uv" if e == "uv-cache" else None)
    env["mem"].folders_at = 0.0
    for i in range(6):
        tick(env, T0 + i * loop.FOLDERS_EVERY_S)
        env["mem"].folders_at = min(env["mem"].folders_at, T0 + i * loop.FOLDERS_EVERY_S)
    assert env["mem"].folders["uv-cache"]["size_gb"] > 5
    log = [json.loads(x) for x in (store.base(env["root"]) / "actions.jsonl").read_text().splitlines()]
    fired = [x for x in log if x.get("rule") == "b-uv-cache"]
    assert fired and all(x["try"] for x in fired)  # it fired; a try run only says what it would do


def test_a_try_run_clean_looks_for_candidates_only_when_it_fires(env, fake_clean):
    _clean_rule(env["root"], state="trying")
    for i in range(12):
        tick(env, T0 + i * 10)
    assert fake_clean == {"find": 1, "dirs": 1, "clean": 0}


def test_the_folders_in_use_are_asked_once_per_look_for_all_clean_rules(env, fake_clean):
    _clean_rule(env["root"])
    r2 = _clean_rule(env["root"])
    r2.update(id="r_npm00002")
    r2["allowed_hash"] = rules.content_hash(r2)
    store.save_rule(env["root"], r2)
    tick(env, T0)
    assert fake_clean["find"] == 2 and fake_clean["dirs"] == 1


def test_a_long_clean_keeps_every_hold_on(env, fake_clean, monkeypatch):
    """ORCH-3810: a cache prune ran up to 10 minutes inside the look; checked_at went stale and before-start lifted
    every hold, also the full-disk one. While an action runs, Monitor says it is alive."""
    import time as _time

    root = env["root"]
    t = _time.time() - 1000  # the last finished look is long ago when the clean is half way
    env["mem"].folders["npm-cache"]["size_gb"] = 0.0
    tick(env, t, free=5.0)
    tick(env, t + 61, free=5.0)  # the disk is nearly full: new helpers wait
    seen = []

    def slow_clean(entry, cands, root_):
        seen.append(cli.before_start(root))  # half way through a long prune
        return [{"path": entry, "ok": True, "freed_gb": 0.5}]

    monkeypatch.setattr(loop.catalogue, "clean", slow_clean)
    _clean_rule(root)
    env["mem"].folders["npm-cache"]["size_gb"] = 5.0
    tick(env, t + 71, free=5.0)
    assert seen and seen[0]["go"] is False and "Monitor:" in seen[0]["why"]
    assert store.busy_at(root) == 0.0  # gone once the action ended
    assert cli.before_start(root) == {"go": True}  # and a loop that really stopped still never blocks


def test_never_a_program_without_a_launch_record_unless_wide(env):
    env["runs"][:] = []
    procs = [P(30, 1, "Simulator", age=5000), P(31, 1, "Simulator", age=100)]
    _sim_rule(env["root"], env["tid"], state="on")
    tick(env, T0, procs=procs)
    assert env["signals"] == []


def test_suggest_makes_a_card_and_a_person_presses_it(env, monkeypatch):
    root, tid = env["root"], env["tid"]
    store.set_builtin(root, "b-leftover-programs", {"then": {"do": "suggest"}})  # it stops by itself by default
    env["runs"][:] = []
    sim = P(12, 1, "Simulator", age=2000)
    st = store.state(root)
    st["owned"] = {
        "12:x": {
            "pid": 12,
            "start": round(T0 - 2000),
            "ticket": tid,
            "run": "r0",
            "name": "Simulator",
            "run_ended": T0 - 1000,
        }
    }
    store.save_state(root, st)
    tick(env, T0, procs=[sim])
    doc = tick(env, T0 + 601, procs=[P(12, 1, "Simulator", age=2601)])
    alert = next(a for a in doc["alerts"] if a["rule"] == "b-leftover-programs")
    assert alert["verb"] == "stop" and alert["ticket"] == tid
    row = next(r for r in cli.needs_rows(root) if r["kind"] == "monitor:suggest")
    assert row["actions"][0] == {"label": "Stop them", "verb": "stop", "target": alert["proposal"]}
    assert any("Suggestion: orch monitor stop" in a[2] for a in env["notices"] if a[0] == "log")
    # the person presses it
    from orch_monitor import sample as smod

    monkeypatch.setattr(smod, "take", lambda *a, **k: smp(T0 + 602, procs=[P(12, 1, "Simulator", age=2602)]))
    monkeypatch.setattr(cli, "is_person", lambda who: True)
    monkeypatch.setattr("time.time", lambda: T0 + 602)
    rc = cli.main(["act", "stop", "--by", "human:test", "--json", "--", alert["proposal"]])
    assert rc == 0 and env["signals"] == [(12, False)]
    assert alert["proposal"] not in store.state(root)["proposals"]


def _open_suggestion(env):
    """A leftover Simulator program of a finished run: the built-in rule makes a stop suggestion (card + proposal)."""
    root, tid = env["root"], env["tid"]
    store.set_builtin(root, "b-leftover-programs", {"then": {"do": "suggest"}})  # it stops by itself by default
    env["runs"][:] = []
    st = store.state(root)
    st["owned"] = {
        "12:x": {
            "pid": 12,
            "start": round(T0 - 2000),
            "ticket": tid,
            "run": "r0",
            "name": "Simulator",
            "run_ended": T0 - 1000,
        }
    }
    store.save_state(root, st)
    tick(env, T0, procs=[P(12, 1, "Simulator", age=2000)])
    doc = tick(env, T0 + 601, procs=[P(12, 1, "Simulator", age=2601)])
    alert = next(a for a in doc["alerts"] if a["rule"] == "b-leftover-programs")
    return alert["proposal"]


def test_a_suggestion_drops_when_its_rule_stops_firing(env):
    pid = _open_suggestion(env)
    assert pid in store.state(env["root"])["proposals"]
    doc = tick(env, T0 + 700, procs=[])  # the program ended: the rule clears
    assert not any(a["rule"] == "b-leftover-programs" for a in doc["alerts"])
    assert store.state(env["root"])["proposals"] == {}
    assert any(a.get("proposal") == pid and a["do"] == "dropped" for a in store.actions(env["root"]))


def test_a_suggestion_older_than_24_hours_is_dropped_and_not_runnable(env):
    root = env["root"]
    pid = _open_suggestion(env)
    st = store.state(root)
    st["proposals"][pid]["made"] = T0 - act.PROPOSAL_TTL_S - 60  # made a day and a minute before the later look
    store.save_state(root, st)
    late = T0 + 700
    with pytest.raises(LookupError, match="older than 24 hours"):
        act.run_proposal(root, pid, "human:test", st, [P(12, 1, "Simulator")], set(), late)
    assert env["signals"] == []
    doc = tick(env, late, procs=[P(12, 1, "Simulator", age=2700)])  # the rule still fires, the button is gone
    assert store.state(root)["proposals"] == {}
    alert = next(a for a in doc["alerts"] if a["rule"] == "b-leftover-programs")
    assert "proposal" not in alert and "verb" not in alert


def test_a_pressed_suggestion_keeps_the_same_limits_and_records_as_a_rule_action(env):
    root = env["root"]
    pid = _open_suggestion(env)
    st = store.state(root)
    table = [P(12, 1, "Simulator", age=2700)]
    res = act.run_proposal(root, pid, "human:test", st, table, set(), T0 + 700)
    assert res["stopped"] == 1 and env["signals"] == [(12, False)]
    assert st["rules"]["b-leftover-programs"]["actions"] == [T0 + 700]  # counts toward the rule's actions an hour
    assert st["machine_stops"] == [T0 + 700]  # and the computer's stops an hour
    assert next(iter(st["pending_stops"].values()))["pid"] == 12  # the force follows after the grace time
    log = store.actions(root)
    assert any(a.get("intent") and a["do"] == "stop" for a in log)  # intent first, then the result
    assert any(a.get("proposal") == pid and a.get("stopped") == 1 for a in log)
    assert any(a[0] == "log" and "as human:test asked" in a[2] for a in env["notices"])


def test_a_pressed_suggestion_is_refused_at_the_rule_limit_and_at_the_machine_limit(env):
    root = env["root"]
    pid = _open_suggestion(env)
    table = [P(12, 1, "Simulator", age=2700)]
    st = store.state(root)
    st["rules"]["b-leftover-programs"] = {"actions": [T0 + 600, T0 + 650, T0 + 690]}
    with pytest.raises(RuntimeError, match="as often as it may"):
        act.run_proposal(root, pid, "human:test", st, table, set(), T0 + 700)
    st["rules"]["b-leftover-programs"] = {}
    st["machine_stops"] = [T0 + 600 + i for i in range(act.MACHINE_STOPS_PER_HOUR)]
    with pytest.raises(RuntimeError, match="as often as it may"):
        act.run_proposal(root, pid, "human:test", st, table, set(), T0 + 700)
    assert env["signals"] == [] and pid in st["proposals"]  # nothing was stopped, the suggestion stays open


def test_a_helper_may_not_press_someone_elses_suggestion(env, monkeypatch, capsys):
    root = env["root"]
    st = store.state(root)
    st["proposals"]["s_00000001"] = {
        "verb": "stop",
        "rule": "b-leftover-programs",
        "target": "x",
        "members": [{"pid": 12, "start": 1, "name": "S", "ticket": "t_other1"}],
    }
    store.save_state(root, st)
    monkeypatch.setenv("ORCH_RUN", "r9")
    monkeypatch.setenv("ORCH_TICKET", env["tid"])
    assert cli.main(["stop", "s_00000001", "--json"]) == 2
    assert "Only a person" in json.loads(capsys.readouterr().out)["error"]


def test_documents_match_their_contracts(env):
    procs = _sims(env)
    for i in range(3):
        doc = tick(env, T0 + i * 60, procs=procs, mem_avail=1.0)
    jsonschema.validate(doc, json.loads((CONTRACTS / "addons/monitor/status.schema.json").read_text()))
    jsonschema.validate(cli.needs_rows(env["root"]), json.loads((CONTRACTS / "needs.schema.json").read_text()))
    view = cli.view_doc(env["root"])
    jsonschema.validate(view, json.loads((CONTRACTS / "addon-view.schema.json").read_text()))
    assert doc["helpers"][0]["ticket"] == env["tid"] and doc["helpers"][0]["count"] == 2


def test_audit_hides_secrets_and_is_capped(env, monkeypatch):
    root = env["root"]
    store.audit(root, {"rule": "r_x", "do": "stop", "names": ["tool --token=ghp_" + "a" * 36]})
    text = (store.base(root) / "actions.jsonl").read_text()
    assert "ghp_" + "a" * 36 not in text
    monkeypatch.setattr(store, "AUDIT_MAX", 200)
    for _ in range(10):
        store.audit(root, {"rule": "r_x", "do": "tell", "pad": "x" * 50})
    assert (store.base(root) / "actions.jsonl").stat().st_size < 1000
    assert (store.base(root) / "actions.1.jsonl").exists()


def test_sample_tiers_stay_capped(env, monkeypatch):
    monkeypatch.setattr(store, "MINUTES_KEEP", 10)
    last = {}
    for i in range(40):
        store.add_sample(env["root"], {"t": T0 + i * 60, "cpu": 1}, last)
    n = len((store.base(env["root"]) / "minutes.jsonl").read_text().splitlines())
    assert n <= 12


def test_helper_rule_ends_with_its_ticket(env, monkeypatch):
    root, tid = env["root"], env["tid"]
    _sim_rule(root, tid)
    tick(env, T0)
    assert store.find_rule(root, "r_sim00001") is not None
    from orch import tickets

    real = tickets.load
    monkeypatch.setattr(tickets, "load", lambda r, t: {**real(r, t), "status": "done"} if t == tid else real(r, t))
    tick(env, T0 + 10)
    assert store.find_rule(root, "r_sim00001") is None
    assert any(a.get("do") == "ended" for a in store.actions(root))


def test_signal_helper_is_polite_first(monkeypatch):
    sent = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: sent.append((pid, sig)))
    if os.name != "nt":
        act._signal(4242, False)
        act._signal(4242, True)
        assert sent == [(4242, signal.SIGTERM), (4242, signal.SIGKILL)]


def test_the_loop_writes_state_only_when_something_changed(env, monkeypatch):
    writes = []
    real = store.save_state
    monkeypatch.setattr(store, "save_state", lambda r, s: writes.append(1) or real(r, s))
    for i in range(6):  # calm numbers that move a little every 10 s
        tick(env, T0 + i * 10, mem_avail=8.0 + (i % 2) * 0.1)
    assert len(writes) <= 3  # the first look, a minute value, at most one heartbeat


# ---------------------------------------------------------------- ORCH-3825


def test_a_stop_that_stopped_nothing_tells_no_ticket_and_uses_no_stop(env, monkeypatch):
    procs = _sims(env)
    _sim_rule(env["root"], env["tid"], state="on")
    monkeypatch.setattr(act, "_send", lambda pid, force: env["signals"].append((pid, force)) or False)
    tick(env, T0, procs=procs)
    assert env["signals"]  # it tried
    assert not any(a[0] == "log" and "Monitor stopped" in a[2] for a in env["notices"])
    st = store.state(env["root"])
    assert st.get("machine_stops", []) == []
    assert st["rules"]["r_sim00001"].get("actions", []) == []


def test_an_unreadable_pause_counts_as_paused(env, monkeypatch):
    from orch import brake

    def broken(root):
        raise OSError("the pause file cannot be read")

    monkeypatch.setattr(brake, "paused", broken)
    assert act.paused(env["root"]) is True  # fail closed (R8.6)
    monkeypatch.setattr(brake, "paused", lambda root: None)
    assert act.paused(env["root"]) is False


def test_a_full_disk_for_the_log_never_aborts_the_tick(env):
    procs = _sims(env)
    _sim_rule(env["root"], env["tid"], state="on")
    (store.base(env["root"]) / "actions.jsonl").mkdir(parents=True)  # every append fails with an OSError
    tick(env, T0, procs=procs)
    assert env["signals"] == [(11, False)]
    assert store.state(env["root"])["pending_stops"]  # what the tick did is saved all the same


def test_status_keeps_the_loops_look_for_the_configured_interval(env, monkeypatch):
    root = env["root"]
    cfg = root / ".orch" / "config.toml"
    cfg.write_text(cfg.read_text() + "\n[monitor]\nevery_s = 300\n")
    doc = tick(env, T0)
    doc["generated_at"] = api.iso(__import__("time").time() - 60)
    store.save_now(root, doc)
    monkeypatch.setattr(api, "snapshot", lambda r: pytest.fail("a slow loop's look is still fresh"))
    assert api.status(root)["generated_at"] == doc["generated_at"]


def test_cli_presses_and_the_tick_never_overwrite_each_other(env, monkeypatch):
    import argparse
    import contextlib

    root = env["root"]
    tick(env, T0)
    real = store.state_lock
    taken = []

    @contextlib.contextmanager
    def quick(r, wait=10.0):
        taken.append(wait)
        with real(r, 0.2) as got:
            yield got

    monkeypatch.setattr(store, "state_lock", quick)
    tick(env, T0 + 1)
    assert taken  # the tick reads and saves state.json under the lock
    st = store.state(root)
    st.setdefault("alerts", {})["k1"] = {"why": "x"}
    store.save_state(root, st)
    ns = argparse.Namespace(verb="seen", target=["k1"], by="human:test", json=True)
    with real(root, 1.0) as got:  # the loop holds it: the press waits, then says so instead of overwriting
        assert got
        with pytest.raises(cli.Refused, match="Try again"):
            cli.cmd_act(ns, root)
    assert "k1" in store.state(root)["alerts"]
    cli.cmd_act(ns, root)
    assert "k1" not in store.state(root)["alerts"]


# ---------------------------------------------------------------- ORCH-3808: one bad rule file never stops a look


@pytest.mark.parametrize(
    "bad",
    [
        {"when": {"metric": ["x"], "over": 1}},
        {"limits": 5},
        {"when": {"metric": "count", "over": 1, "for": float("inf")}},
    ],
)
def test_a_bad_rule_file_is_listed_and_the_disk_hold_stays(env, bad):
    root = env["root"]
    rule = {
        "id": "r_aaaaaa",
        "title": "Sims",
        "watch": {"programs": "Simulator"},
        "when": {"metric": "count", "over": 1},
        "then": {"do": "tell"},
        **bad,
    }
    (store.rules_dir(root) / "r_aaaaaa.json").write_text(json.dumps(rule))
    (store.rules_dir(root) / "r_bbbbbb.json").write_text("[" * 100_000 + "]" * 100_000)  # too deep to read
    (store.base(root) / "builtin.json").write_text(json.dumps({"b-disk-reserve": {"limits": 5}}))
    tick(env, T0, free=5.0)
    doc = tick(env, T0 + 61, free=5.0)
    assert [h["rule"] for h in doc["holding"]] == ["b-disk-reserve"]
    good, bad_files = store.all_rules(root)
    files = [b["file"] for b in bad_files]
    assert "r_aaaaaa.json" in files and "r_bbbbbb.json" in files
    assert "builtin.json (b-disk-reserve)" in files  # a bad built-in change is listed too; the default is used
    assert any(r["id"] == "b-disk-reserve" for r in good)


def test_the_same_failed_look_is_logged_once_and_the_log_is_capped(env, tmp_path):
    root = env["root"]
    from orch import runfiles

    from orch_monitor import service

    log = service._dir(root) / "monitor.log"

    with runfiles.open_append(log) as out:
        errors = loop.ErrorLog(root, out, limit=4000)
        for i in range(500):  # a bit over an hour of failed looks, every 10 s
            try:
                raise TypeError("unhashable type: 'list'")
            except TypeError:
                errors.failed(now=i * 10.0)
        text = log.read_text()
        assert text.count("a look failed") == 1 and text.count("the same error again") == 1
        for i in range(200):  # many different errors: the log is cut, one older copy kept
            try:
                raise ValueError(f"error {i}")
            except ValueError:
                errors.failed(now=10_000.0 + i)
        assert "a look failed" in log.read_text()  # after a cut the whole traceback is written again
    assert log.stat().st_size <= 4000 + 2000
    assert (log.with_name("monitor.log.1")).stat().st_size > 4000


def test_a_full_disk_still_cuts_the_log(env, monkeypatch):
    import shutil

    from orch import runfiles

    from orch_monitor import service

    log = service._dir(env["root"]) / "monitor.log"

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copyfile", full)
    with runfiles.open_append(log) as out:
        out.write("x" * 5000)
        assert loop.ErrorLog(env["root"], out, limit=4000).cap() is True
    assert log.stat().st_size == 0


def test_a_full_disk_never_ends_the_loop(env, monkeypatch):
    """A look fails and its lines cannot be written to the log either (the same full disk): the loop ended there
    and stayed ended after there was space again."""
    looks = []

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    def look(*a, **k):
        looks.append(1)
        full()

    monkeypatch.setattr(loop, "tick", look)
    monkeypatch.setattr(loop.ErrorLog, "failed", full)
    monkeypatch.setattr(loop, "leash", lambda root: None)  # its wait counts real seconds
    monkeypatch.setattr(loop.time, "sleep", lambda s: None)
    loop.run_forever(env["root"], stop=lambda: len(looks) >= 3)
    assert len(looks) == 3


def test_a_worse_rule_speaks_once_more_not_on_every_tick(env):
    """ORCH-3809: b-disk-low fires at 19 GB free; at 14 GB it speaks once more, then stays quiet while it stays."""
    root = env["root"]
    t = T0
    for _ in range(8):  # 19 GB free for longer than the rule's 5 minutes: it fires
        tick(env, t, free=19.0)
        t += 60
    for _ in range(30):  # 14 GB free, a look every 10 s for 5 minutes
        tick(env, t, free=14.0)
        t += 10
    spoke = [a for a in store.actions(root, rule="b-disk-low") if a.get("do") == "suggest"]
    assert len(spoke) == 2  # the fire, then one "worse"; never one per look
    tick(env, t, free=8.0)  # clearly worse than when it last spoke: once more
    tick(env, t + 10, free=8.0)
    spoke = [a for a in store.actions(root, rule="b-disk-low") if a.get("do") == "suggest"]
    assert len(spoke) == 3


def test_a_suggest_keeps_one_proposal_per_alert_and_drops_it_on_clear(env):
    """ORCH-3809: a newer proposal replaces the alert's old one, and the rule clearing takes it away."""
    from orch_monitor import judge

    root, tid = env["root"], env["tid"]
    rule = rules.validate(
        {
            "id": "r_sugg0001",
            "title": "Too many sims",
            "watch": {"programs": "Sim"},
            "when": {"metric": "count", "over": 1, "for": "0s", "clear": 1},
            "then": {"do": "suggest"},
            "tell": "starter",
            "ticket": tid,
            "made_by": "agent:claude",
        }
    )
    members = [{"pid": 11, "start": T0 - 900, "name": "Sim", "memory_gb": 1.0, "ticket": tid}]
    target = {"key": "Sim", "label": "Sim", "ticket": tid, "members": members, "values": {}}
    st = {"rules": {}, "proposals": {}, "alerts": {}, "holds": {}, "pending_stops": {}}
    ep, said = None, []
    for i, n in enumerate([2, 2, 10, 10, 10, 10, 1]):
        target["values"] = {"count": n}
        event, ep = judge.step(rule, n, ep, T0 + i * 10)
        said += act.handle(root, rule, target, event, ep, st, None, T0 + i * 10)
        if n == 10:
            alert = st["alerts"]["r_sugg0001|Sim"]
            assert list(st["proposals"]) == [alert["proposal"]]  # one proposal, the alert's newest
    assert [r["do"] for r in said] == ["suggest", "suggest", "clear"]  # fire, worse once, clear
    assert sum(1 for a in env["notices"] if a[0] == "log") == 2
    assert st["alerts"] == {} and st["proposals"] == {}  # cleared: the button goes with the alert


def _disk_hold(env, monkeypatch, *free):
    """The loop with the orch disk at these GB free, one look a minute. 38 GB disk: 9.9 free is not 'nearly full'
    by size alone, only the built-in reserve rule (under 10 GB) holds new helpers."""
    for i, gb_free in enumerate(free):
        doc = tick(env, T0 + i * 60, free=gb_free, total=38.0)
    monkeypatch.setattr("time.time", lambda: T0 + (len(free) - 1) * 60 + 1)
    return doc


@pytest.mark.parametrize("free", [(9.9, 9.9, 9.9), (9.9, 9.9, 9.9, 11.0)])  # 11: not cleared yet (clears at 12)
def test_the_disk_tile_is_not_fine_while_the_disk_rule_holds_new_helpers(env, monkeypatch, free):
    from orch_monitor import page

    doc = _disk_hold(env, monkeypatch, *free)
    assert [h["rule"] for h in doc["holding"]] == ["b-disk-reserve"]
    model = page.from_api(doc)
    built = page.build(model)
    view = built["views"]["this"]
    assert "disk is nearly full" in view["sentence"]["say"]
    tile = next(n for n in view["numbers"] if n["label"] == "Disk")
    assert (tile["tone"], tile["state"]) == ("full", "Nearly full")
    assert next(f for f in view["details"] if f["label"] == "Main disk")["tone"] == "full"
    assert next(b for b in page.overview(model)[0]["bars"] if b["label"] == "Disk")["tone"] == "full"


def test_no_line_of_a_disk_hold_names_the_inner_number(env, monkeypatch):
    doc = _disk_hold(env, monkeypatch, 9.9, 9.9, 9.9)
    root = env["root"]
    lines = [
        doc["holding"][0]["why"],
        cli.before_start(root)["why"],
        cli.needs_rows(root)[0]["text"],
        *(a["text"] for a in doc["alerts"]),
        *(" ".join(map(str, n)) for n in env["notices"]),
    ]
    assert all("free_gb" not in x for x in lines), lines
    assert cli.before_start(root)["why"] == "Monitor: Disk nearly full: new helpers wait: Main disk 9.9 GB free"
    assert "Main disk: 9.9 GB free" in [a["text"] for a in doc["alerts"]]
