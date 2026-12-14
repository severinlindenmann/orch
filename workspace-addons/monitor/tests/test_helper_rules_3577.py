"""ORCH-3577, Monitor step 2: rules helpers set up act inside the guard rails and report (owner pick C).

A helper's rule for its own run acts at once and writes what it did on the ticket; a wider rule only does a try run,
then one card asks the person and only the person's own yes turns it on."""

import json

import pytest

from orch_monitor import act, cli, owned, rules, store, trycard

from .test_engine import T0, P, make_env, tick


@pytest.fixture
def env(ws, monkeypatch):
    e = make_env(ws, monkeypatch)
    monkeypatch.setenv("ORCH_RUN", "r_test")
    monkeypatch.setenv("ORCH_TICKET", e["tid"])
    monkeypatch.setenv("ORCH_ROOT", str(e["root"]))
    return e


def add(capsys, *extra):
    argv = ["rule", "add", "--watch", "programs:Simulator", "--when", "count>2 for 10m", "--then", "stop",
            "--pick", "oldest", "--keep", "2", "--json", *extra]  # fmt: skip
    assert cli.main(argv) == 0
    return json.loads(capsys.readouterr().out)


def sims(env, other="t_other1"):
    """Three Simulators of this ticket's run, two of another ticket's run, one of the person's own."""
    env["runs"][:] = [
        {"ticket": env["tid"], "run": "r1", "roots": [10]},
        {"ticket": other, "run": "r2", "roots": [20]},
    ]
    return [
        P(10, 1, "claude"),
        P(11, 10, "Simulator", age=3000),
        P(12, 10, "Simulator", age=2000),
        P(13, 10, "Simulator", age=1000),
        P(20, 1, "claude"),
        P(21, 20, "Simulator", age=9000),
        P(22, 20, "Simulator", age=8000),
        P(30, 1, "Simulator", age=99000),
    ]


def ten_minutes(env, procs, start=T0):
    for i in range(12):  # "for 10m": one look a minute, 11 minutes
        tick(env, start + i * 60, procs=procs)


def test_the_example_rule_stops_the_oldest_of_my_run_and_tells_the_ticket(env, capsys):
    """'More than 2 Simulators for 10 min: stop the oldest of my run' — added by the helper, on at once."""
    r = add(capsys)
    assert r["state"] == "on"
    ten_minutes(env, sims(env))
    stops = [pid for pid, force in env["signals"] if not force]
    assert stops == [11]  # the oldest of this run; not the other run's (older), not the person's (oldest)
    told = [a for a in env["notices"] if a[0] == "log" and a[1] == env["tid"]]
    assert told and "Monitor stopped 1 program(s) this ticket's helper started (Simulator" in told[-1][2]
    done = [a for a in store.actions(env["root"], rule=r["id"]) if a.get("stopped")]
    assert done and done[-1]["allowed_by"].startswith("own run: agent:")


def test_a_helper_rule_holds_to_the_guard_rails(env, capsys, monkeypatch):
    """Never system programs, orch itself, the helper itself or another user's; pause stops it."""
    r = add(capsys)
    procs = sims(env)
    monkeypatch.setattr(act, "paused", lambda root: True)
    ten_minutes(env, procs)
    assert env["signals"] == []
    assert any(a.get("skipped") == "orch pause is on" for a in store.actions(env["root"], rule=r["id"]))
    for p in (P(1, 0, "launchd"), P(40, 1, "orch"), P(41, 1, "WindowServer")):
        assert owned.protected(p, set())
    assert owned.protected(P(10, 1, "claude"), {10}).startswith("the helper itself")


def test_a_wider_rule_never_reaches_the_persons_open_apps(env):
    app = P(50, 1, "Simulator")
    app.args = "/Applications/Xcode.app/Contents/Developer/Applications/Simulator.app/Contents/MacOS/Simulator"
    tool = P(51, 1, "Simulator")
    tool.args = "/usr/local/bin/Simulator --headless"
    win = P(52, 1, "Simulator.exe")
    win.args = r"C:\Program Files\Sim\Simulator.exe"
    assert owned.open_app(app) and owned.open_app(win) and not owned.open_app(tool)
    r = rules.validate(
        {
            "id": "r_wide0001",
            "title": "Any Simulator",
            "watch": {"programs": "Simulator"},
            "when": {"metric": "count", "over": 0, "for": "0s"},
            "then": {"do": "stop"},
            "wide": True,
            "made_by": "human:test",
        }
    )
    r["state"], r["allowed_by"], r["allowed_hash"] = "on", "human:test", rules.content_hash(r)
    store.save_rule(env["root"], r)
    tick(env, T0, procs=[app, tool, win])
    assert [pid for pid, _ in env["signals"]] == [51]  # only the plain program; never the open apps


def test_a_clean_rule_tells_its_helpers_ticket(env, capsys, monkeypatch):
    from orch_monitor import catalogue

    assert cli.main(["rule", "add", "--watch", "folders:pytest-temp", "--when", "count>0", "--then", "clean",
                     "--json"]) == 0  # fmt: skip
    r = json.loads(capsys.readouterr().out)
    assert r["state"] == "on"  # a clean a helper may run itself: its own run's kind of throwaway folders
    monkeypatch.setattr(catalogue, "find", lambda *a, **k: ["x"])
    monkeypatch.setattr(catalogue, "clean", lambda e, things, root: [{"ok": True, "freed_gb": 0.5}])
    env["mem"].folders["pytest-temp"] = {"size_gb": 0.5, "count": 1, "can_go_gb": 0.5, "measured_at": T0}
    monkeypatch.setattr(act, "_what_clean", lambda e, c: {"entry": e, "count": 1, "gb": 0.5, "paths": []})
    tick(env, T0)
    told = [a for a in env["notices"] if a[0] == "log" and a[1] == env["tid"]]
    assert told and "Monitor removed 1" in told[-1][2] and r["title"] in told[-1][2]


# ---------------------------------------------------------------- wider rules: try run, one card, a person's yes


def _answer(root, tid, qid, option, by):
    from orch import tickets

    tickets.answer(root, tid, qid, option, by, "dashboard", person=by.startswith("human:"))


def _questions(root, tid):
    from orch import tickets

    return [q for q in tickets.load(root, tid).get("questions") or [] if q.get("kind") == trycard.KIND]


def _three_try_runs(env, procs):
    t = T0
    for _ in range(3):  # three episodes: each fires once as a try run
        ten_minutes(env, procs, t)
        tick(env, t + 800, procs=[P(10, 1, "claude"), P(20, 1, "claude")])  # the programs end: the episode too
        t += 1000
    return t


def test_a_wider_rule_tries_then_asks_once_and_only_the_persons_yes_turns_it_on(env, capsys):
    root, tid = env["root"], env["tid"]
    r = add(capsys, "--any-ticket")
    assert r["state"] == "trying"
    procs = sims(env)
    ten_minutes(env, procs)
    assert env["signals"] == [] and _questions(root, tid) == []  # one try run: no card yet
    t = _three_try_runs(env, procs)
    qs = _questions(root, tid)
    assert len(qs) == 1 and qs[0]["options"] == ["Turn on", "Keep trying", "Later"]
    assert qs[0]["action"]["rule"] == r["id"] if isinstance(qs[0]["action"], dict) else r["id"] in qs[0]["action"]
    tick(env, t, procs=procs)
    assert len(_questions(root, tid)) == 1  # one card, never a second while it waits
    # a helper answering for the person changes nothing
    _answer(root, tid, qs[0]["id"], "Turn on", "agent:claude")
    tick(env, t + 60, procs=procs)
    assert store.find_rule(root, r["id"])["state"] == "trying"
    assert any("only the person turns on a wider rule" in a[2] for a in env["notices"] if a[0] == "log")


def test_the_persons_yes_on_the_card_turns_the_rule_on(env, capsys):
    root, tid = env["root"], env["tid"]
    r = add(capsys, "--any-ticket")
    procs = sims(env)
    t = _three_try_runs(env, procs)
    q = _questions(root, tid)[0]
    _answer(root, tid, q["id"], "Turn on", "human:severin")
    tick(env, t, procs=[P(10, 1, "claude"), P(20, 1, "claude")])
    on = store.find_rule(root, r["id"])
    assert on["state"] == "on" and on["allowed_by"].startswith("human:severin")
    assert any("is on (turned on by the person on the card)" in a[2] for a in env["notices"] if a[0] == "log")
    ten_minutes(env, sims(env), t + 100)
    # now on: each run's group is counted on its own; this run has 3 (over 2), so its oldest goes
    assert [pid for pid, force in env["signals"] if not force] == [11]
    assert 30 not in [pid for pid, _ in env["signals"]]  # still never the person's own


def test_later_keeps_the_try_run_and_a_changed_rule_asks_again(env, capsys):
    root, tid = env["root"], env["tid"]
    r = add(capsys, "--any-ticket")
    procs = sims(env)
    t = _three_try_runs(env, procs)
    q = _questions(root, tid)[0]
    _answer(root, tid, q["id"], "Later", "human:severin")
    t = _three_try_runs(env, procs) + t
    assert store.find_rule(root, r["id"])["state"] == "trying" and len(_questions(root, tid)) == 1
    changed = {**store.find_rule(root, r["id"]), "then": {**r["then"], "keep": 3}}
    store.save_rule(root, changed)
    _three_try_runs(env, procs)
    assert len(_questions(root, tid)) == 2  # a changed rule is a new rule for the card


def test_a_yes_for_a_rule_that_changed_since_the_card_is_not_applied(env, capsys):
    root, tid = env["root"], env["tid"]
    r = add(capsys, "--any-ticket")
    t = _three_try_runs(env, sims(env))
    q = _questions(root, tid)[0]
    store.save_rule(root, {**store.find_rule(root, r["id"]), "then": {**r["then"], "keep": 0}})
    _answer(root, tid, q["id"], "Turn on", "human:severin")
    tick(env, t, procs=[P(10, 1, "claude")])
    assert store.find_rule(root, r["id"])["state"] == "trying"
    assert any("it changed since the card" in a[2] for a in env["notices"] if a[0] == "log")


def test_review_findings_open_apps_ends_and_a_persons_off(env, capsys, monkeypatch):
    """Outside review: quoted and spaced app paths, an app's helper programs; an own-run rule that never ends is a
    wider rule; a person's off holds against the helper."""
    for args in (
        '"/Applications/Foo - Beta.app/Contents/MacOS/Foo" -x',
        '"C:\\Program Files\\X\\x.exe" /a',
        "/Applications/Google Chrome.app/Contents/Frameworks/G.framework/Helpers/Chrome Helper.app/Contents/MacOS/H",
    ):
        p = P(60, 1, "x")
        p.args = args
        assert owned.open_app(p), args
    never = add(capsys, "--ends", "never")
    assert never["state"] == "trying"
    r = add(capsys)
    monkeypatch.setattr(cli, "helper_run", lambda: False)
    monkeypatch.delenv("ORCH_RUN")
    assert cli.main(["rule", "off", r["id"], "--json"]) == 0
    assert store.find_rule(env["root"], r["id"])["off_by"].startswith("human:")
    monkeypatch.setattr(cli, "helper_run", lambda: True)
    capsys.readouterr()
    assert cli.main(["rule", "on", r["id"], "--json"]) == 2
    assert "Only they turn it on again" in json.loads(capsys.readouterr().out)["error"]


def test_a_broken_card_never_stops_the_look(env, capsys, monkeypatch):
    add(capsys, "--any-ticket")

    def boom(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(trycard, "settle", boom)
    doc = tick(env, T0, procs=sims(env))
    assert doc is not None


def test_second_review_helper_on_needs_the_own_run_test_and_a_braked_rule_waits_for_the_person(env, capsys):
    root = env["root"]
    never = add(capsys, "--ends", "never")
    assert cli.main(["rule", "on", never["id"], "--json"]) == 2  # trying, and not an own-run rule: the person's
    capsys.readouterr()
    r = add(capsys)
    store.save_rule(root, {**store.find_rule(root, r["id"]), "state": "trying", "braked": True})
    assert cli.main(["rule", "on", r["id"], "--json"]) == 2
    assert "acted too often" in json.loads(capsys.readouterr().out)["error"]


def test_a_changed_rule_counts_its_try_runs_again():
    rule = rules.validate(
        {
            "id": "r_cnt00001",
            "title": "x",
            "watch": {"programs": "Simulator"},
            "when": {"metric": "count", "over": 1},
            "then": {"do": "stop"},
            "made_by": "agent:claude",
            "ticket": "t_abcdef",
        }
    )
    rs: dict = {}
    for i in range(3):
        trycard.count_try(rs, rule, T0 + i)
    assert rs["tries"] == 3 and trycard.due(rule, rs, T0 + 5)
    changed = rules.validate({**rule, "then": {"do": "stop", "keep": 1}})
    trycard.count_try(rs, changed, T0 + 10)
    assert rs["tries"] == 1 and rs["first_try"] == T0 + 10 and not trycard.due(changed, rs, T0 + 11)


def test_security_review_a_persons_off_holds_against_remove_and_add_again(env, capsys, monkeypatch):
    root = env["root"]
    r = add(capsys)
    monkeypatch.setattr(cli, "helper_run", lambda: False)
    monkeypatch.delenv("ORCH_RUN")
    assert cli.main(["rule", "off", r["id"], "--json"]) == 0
    monkeypatch.setattr(cli, "helper_run", lambda: True)
    capsys.readouterr()
    assert cli.main(["rule", "remove", r["id"], "--json"]) == 2  # the helper can not drop the person's off
    capsys.readouterr()
    again = add(capsys)
    assert again["state"] == "trying"  # a new rule of the same ticket waits for the person too
    assert cli.main(["rule", "on", again["id"], "--json"]) == 2
    assert store.find_rule(root, r["id"])["state"] == "off"
