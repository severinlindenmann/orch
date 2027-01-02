"""ORCH-3774: while the helper tool is signed out, Save ticket and an answer start no run that can only fail.

The ticket says once, plainly, that it waits for the sign-in, with one state word (Backlog for a saved ticket,
Waiting for an answered one), and goes on by itself once the sign-in works.
"""

import json
import os
import stat
from pathlib import Path

import pytest

from orch import adapters, config, health, renew, runs, runs_live, setupcheck, tickets


def _logins(proj, state, helper="claude"):
    row = {"name": helper, "label": "Claude", "kind": "login", "state": state, "helper": helper}
    health.save(proj, [row])


@pytest.fixture
def chosen(monkeypatch):
    monkeypatch.setattr(adapters, "chosen", lambda root: "claude")


@pytest.fixture
def starts(monkeypatch):
    calls: list[tuple] = []

    def fake_start(root, tid, by, **kw):
        if kw.get("prepare") and not kw.get("_prepare"):
            return runs.start_prepare(root, tid, by, agent=kw.get("agent"))
        calls.append((tid, by, bool(kw.get("_prepare"))))
        return {"ticket": tid, "run": "r_1", "agent": "claude", "log": "x", "mode": "oneshot"}

    monkeypatch.setattr(runs, "start", fake_start)
    monkeypatch.setattr(runs_live, "_full", lambda root: 0)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)
    return calls


def _texts(proj, tid):
    return [h["text"] for h in tickets.load(proj, tid)["history"]]


# ------------------------------------------------------------------------------------- signed out or not


@pytest.mark.parametrize(
    "state, out", [("renew", True), ("works", False), ("soon", False), ("unreachable", False)]
)
def test_signed_out_reads_only_a_failed_login_of_the_chosen_helper(proj, chosen, state, out):
    _logins(proj, state)
    got = health.signed_out(proj)
    assert bool(got) is out
    if out:
        assert got["line"] == "Waits for the sign-in: Claude is not signed in yet"


def test_another_helpers_failed_login_or_no_check_does_not_count(proj, chosen):
    assert health.signed_out(proj) is None  # never checked: starts as before
    _logins(proj, "renew", helper="codex")
    assert health.signed_out(proj) is None


# ------------------------------------------------------------------------------------------------- Save


def test_save_while_signed_out_starts_no_prepare_and_says_it_waits_once(proj, chosen, starts, new_ticket):
    _logins(proj, "renew")
    tid = new_ticket("Draft the January newsletter")
    r = runs.start(proj, tid, "human:t", prepare=True)
    assert r["skipped"].startswith("Waits for the sign-in") and starts == []
    t = tickets.load(proj, tid)
    assert t["status"] == "open" and t["prepare"]["state"] == "waiting" and t["prepare"]["signin"] is True
    runs.start(proj, tid, "human:t", prepare=True)  # a second Save says nothing new
    assert sum("Waits for the sign-in" in x for x in _texts(proj, tid)) == 1
    assert not any(x.startswith(tickets.NOT_PREPARED) for x in _texts(proj, tid))


def test_save_while_signed_in_prepares_as_before(proj, chosen, starts, new_ticket):
    _logins(proj, "works")
    tid = new_ticket("Draft the January newsletter")
    assert "skipped" not in runs.start(proj, tid, "human:t", prepare=True)
    assert starts == [(tid, "human:t", True)]


# ----------------------------------------------------------------------------------------------- answers


def test_an_answer_while_signed_out_starts_nothing_and_the_ticket_waits(proj, chosen, starts, new_ticket):
    _logins(proj, "renew")
    tid = new_ticket("Draft the January newsletter")
    tickets.set_status(proj, tid, "ready", "human:t")
    assert runs_live._start_for_answer(proj, tid, "human:t") is None
    assert starts == []  # no "You started the helper" for a run that can only fail
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting"  # one word: Waiting on the page, in the list and in the CLI
    assert t["waiting_on"]["signin"] is True and "start" not in t["waiting_on"]  # nothing failed to start
    assert t["waiting_on"]["ref"] == "Waits for the sign-in: Claude is not signed in yet"
    runs_live._start_for_answer(proj, tid, "human:t")  # a second answer: still said once
    assert sum("Waits for the sign-in" in x for x in _texts(proj, tid)) == 1


def test_an_answer_while_signed_in_starts_the_helper(proj, chosen, starts, new_ticket):
    _logins(proj, "works")
    tid = new_ticket("Draft the January newsletter")
    runs_live._start_for_answer(proj, tid, "human:t")
    assert starts == [(tid, "human:t", False)]


def test_a_dated_wait_keeps_its_own_reason(proj, new_ticket):
    tid = new_ticket("Wait for Monday")
    tickets.apply_op(
        proj, tid,
        lambda t: t.update(status="waiting", waiting_on={"kind": "time", "until": "2030-01-01T00:00:00Z"}),
        by=tickets.SYSTEM,
    )  # fmt: skip
    assert tickets.wait_for_signin(proj, tid, "Waits for the sign-in: X", "orch") is False
    assert tickets.load(proj, tid)["waiting_on"]["kind"] == "time"


# ------------------------------------------------------------------------------------- after the sign-in


def test_sign_in_lets_both_kinds_of_waiting_ticket_go_on(proj, chosen, starts, new_ticket):
    _logins(proj, "renew")
    saved, answered = new_ticket("Saved"), new_ticket("Answered")
    runs.start(proj, saved, "human:t", prepare=True)
    tickets.set_status(proj, answered, "ready", "human:t")
    runs_live._start_for_answer(proj, answered, "human:t")
    assert starts == []
    _logins(proj, "works")
    went = renew.go_on(proj, "claude")
    assert (saved, runs_live.AUTOMATION_BY, True) in starts  # prepared now
    assert (answered, runs_live.AUTOMATION_BY, False) in starts and len(went) == 1


def test_every_check_with_the_sign_in_working_lets_waiting_tickets_go_on(
    proj, chosen, new_ticket, monkeypatch
):
    rows = [{"name": "claude", "label": "Claude", "kind": "login", "state": "works", "helper": "claude"}]
    monkeypatch.setattr(health, "overview", lambda root, now=None, **kw: rows)
    went = []
    monkeypatch.setattr(renew, "go_on", lambda root, helper: went.append(helper) or [])
    health.check(proj)
    assert went == []  # nothing waits: no go-on
    tid = new_ticket("Answered")
    tickets.set_status(proj, tid, "ready", "human:t")
    tickets.wait_for_signin(proj, tid, "Waits for the sign-in: Claude is not signed in yet", "orch")
    health.check(proj, go_on=False)  # renew.after says itself which tickets went on
    assert went == []
    health.check(proj)
    health.check(proj)  # still waiting (a go-on that failed): tried again, not only at the change
    assert went == ["claude", "claude"]
    rows[0]["state"] = "renew"
    health.check(proj)  # signed out: nothing goes on
    assert went == ["claude", "claude"]


def test_an_answer_on_a_review_ticket_waits_for_the_sign_in_too(proj, chosen, starts, new_ticket):
    _logins(proj, "renew")
    tid = new_ticket("In review")
    tickets.apply_op(proj, tid, lambda t: t.update(status="review"), by=tickets.SYSTEM)
    runs_live._start_for_answer(proj, tid, "human:t")
    assert starts == [] and tickets.load(proj, tid)["status"] == "waiting"
    assert renew.waits_for_signin(tickets.load(proj, tid))


# ------------------------------------------------------------------------- orch run start (ORCH-4887)


@pytest.fixture
def claims(monkeypatch):
    """Records a start that got as far as claiming the ticket; nothing is spawned."""
    calls: list[str] = []

    def stop(root, tid, by, name, mode, **kw):
        calls.append(tid)
        raise runs.Refused("reached the claim")

    monkeypatch.setattr(runs, "claim_routed", stop)
    monkeypatch.setattr(runs_live, "available", lambda a: False)
    monkeypatch.setattr(runs_live, "tmux_missing", lambda root: None)
    monkeypatch.setattr(runs_live, "_full", lambda root: 0)
    monkeypatch.setattr(adapters, "check_start_folder", lambda name, root: None)
    return calls


def test_run_start_while_signed_out_starts_nothing_and_names_the_sign_in(
    proj, chosen, claims, new_ticket, run
):
    _logins(proj, "renew")
    tid = new_ticket("Draft the January newsletter")
    key = runs_live.ref(proj, tid)
    before = tickets.load(proj, tid)
    code, out, err = run("run", "start", tid)
    assert code != 0 and claims == [] and runs.read(proj, tid) is None
    assert "Waits for the sign-in: Claude is not signed in yet" in err
    assert f"Next: run claude auth login, then orch run start {key}" in err and "Next:" not in out
    after = tickets.load(proj, tid)
    assert after["status"] == before["status"] == "open" and after["history"] == before["history"]


@pytest.mark.parametrize("state", ["works", "unreachable", None])
def test_run_start_goes_on_unless_the_login_failed(proj, chosen, claims, new_ticket, run, state):
    if state:
        _logins(proj, state)
    tid = new_ticket("Draft the January newsletter")
    _, _, err = run("run", "start", tid)
    assert claims == [tid] and "Waits for the sign-in" not in err


def test_run_start_on_another_tool_that_is_signed_in_goes_on(proj, chosen, claims, new_ticket, run):
    _logins(proj, "renew")
    tid = new_ticket("Draft the January newsletter")
    run("run", "start", tid, "--agent", "codex")
    assert claims == [tid]


def test_run_start_right_after_the_sign_in_is_not_held_by_the_old_check(
    proj, chosen, claims, new_ticket, run, monkeypatch
):
    _logins(proj, "renew")
    tid = new_ticket("Draft the January newsletter")
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    monkeypatch.setattr(health, "soon", lambda root, **kw: False)
    asked = []

    def check(root, **kw):
        asked.append(kw)
        _logins(root, "works")

    monkeypatch.setattr(health, "check", check)
    run("run", "start", tid)
    assert asked == [{"only": "claude", "go_on": False}] and claims == [tid]


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
@pytest.mark.parametrize("signed_in", [False, True])
def test_the_first_run_start_right_after_init_asks_the_login(
    proj, claims, new_ticket, run, monkeypatch, tmp_path, signed_in
):
    """ORCH-5285: nothing is saved about the login after orch init, and the first start ran into a 401."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    stub = bindir / "claude"
    answer = json.dumps({"loggedIn": signed_in})
    stub.write_text(
        f"#!/bin/sh\nif [ \"$1\" = auth ]; then echo '{answer}'; exit 0; fi\necho 'claude 2.0.0'\n"
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), "/usr/bin", "/bin"]))
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    monkeypatch.setattr(health, "soon", lambda root, **kw: False)
    # the setup check at the end of init asks the login too (ORCH-4729); here it could not
    monkeypatch.setattr(setupcheck, "init_lines", lambda root, **kw: [])
    code, out, err = run("init", "--yes")
    assert code == 0 and config.agent_name(proj) == "claude", (out, err)
    assert ("not signed in yet" in out) is not signed_in and health.last(proj) is None
    tid = new_ticket("Write the offer")
    code, _, err = run("run", "start", tid)
    if signed_in:
        assert claims == [tid] and "Waits for the sign-in" not in err
        return
    assert code == 2 and claims == [] and runs.read(proj, tid) is None
    assert "Waits for the sign-in: " in err
    assert "No helper started. Next: run claude auth login, then orch run start" in err


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_doctor_sees_the_sign_in_state_after_init(proj, run, monkeypatch, tmp_path):
    """After init said "not signed in yet" doctor said "Nothing wrong"; and once it named the sign-in, it
    still did after the person signed in and ran orch doctor again, as its own Next line asks."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    stub, mark = bindir / "claude", tmp_path / "signed-in"
    stub.write_text(
        '#!/bin/sh\nif [ "$1" = auth ]; then\n'
        f'  if [ -e "{mark}" ]; then echo \'{{"loggedIn": true}}\'; exit 0; fi\n'
        "  echo '{\"loggedIn\": false}'\n"
        "  exit 0\nfi\necho 'claude 2.0.0'\n"
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), "/usr/bin", "/bin"]))
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    monkeypatch.setattr(health, "soon", lambda root, **kw: False)
    assert run("init", "--yes")[0] == 0 and config.agent_name(proj) == "claude"
    assert "Claude is not signed in yet" in run("doctor")[1]
    mark.touch()
    assert "Claude is not signed in" not in run("doctor")[1]
    asked = []
    monkeypatch.setattr(health, "check", lambda root, **kw: asked.append(kw))
    run("doctor")
    assert asked == []  # a login saved as working is not asked again


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_doctor_sees_a_signed_out_tool_outside_the_path(proj, run, monkeypatch):
    """ORCH-6851: init finds a helper tool in ~/.local/bin also when the PATH does not have that folder, and
    said "not signed in yet"; doctor looked only in the PATH and said nothing, "This workspace is ready"."""
    bindir = Path.home() / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    (bindir / "codex-part").write_text("#!/bin/sh\nexit 1\n")  # as node beside codex: needs the folder too
    (bindir / "codex").write_text(
        '#!/bin/sh\nif [ "$1" = login ]; then codex-part; [ $? = 1 ] && exit 1; exit 0; fi\n'
        "echo codex-cli 0.163.0\n"
    )
    for f in bindir.iterdir():
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    monkeypatch.setattr(health, "soon", lambda root, **kw: False)
    code, out, err = run("init", "--yes")
    assert code == 0 and "Codex (not signed in yet: " in out, (out, err)
    assert "Codex is not signed in yet" in run("doctor")[1]
    out = run("doctor", "workspace")[1]
    assert "Codex is not signed in. Automatic work waits." in out and "This workspace is ready" not in out
    assert "Codex" in run("logins")[1]


# ------------------------------------------------------------------- orch run start --wait-signin (ORCH-4755)


def test_a_start_that_waits_for_the_sign_in_starts_nothing_and_goes_on_after_it(
    proj, chosen, starts, new_ticket, run
):
    _logins(proj, "renew")
    tid = new_ticket("Opening hours page")
    code, out, err = run("run", "start", tid, "--wait-signin", "--json", "--by", "human:t")
    assert code == 0, err
    got = json.loads(out)
    assert got["started"] is False and got["signin"] is True and starts == []
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and renew.waits_for_signin(t)
    _logins(proj, "works")
    renew.go_on(proj, "claude")
    assert [c[0] for c in starts] == [tid]


def test_a_signed_in_start_with_wait_signin_starts_as_before(proj, chosen, monkeypatch, new_ticket, run):
    _logins(proj, "works")
    tid = new_ticket("Opening hours page")
    seen = []

    def fake(root, t, by, **kw):
        seen.append(t)
        r = {"ticket": t, "run": "r_1", "agent": "claude", "log": "x", "mode": "oneshot"}
        return {**r, "notes": [], "resumed": False}

    monkeypatch.setattr(runs, "start", fake)
    code, _, err = run("run", "start", tid, "--wait-signin", "--json", "--by", "human:t")
    assert code == 0 and seen == [tid], err
    assert tickets.load(proj, tid)["status"] == "open"


# ------------------------------------------------------------------- without the Start work right (ORCH-4926)


@pytest.fixture
def no_start(proj):
    """A people list from before ORCH-6954: Max, who starts nothing any more, and Lea, the owner."""
    from orch import people

    at = {"rights": ["write"], "added_at": "2026-12-01T00:00:00Z", "removed_at": None}
    rows = [
        {"id": "pr_leaaaaaaaa", "name": "Lea", "owner": True, **at},
        {"id": "pr_maxaaaaaaa", "name": "Max", "owner": False, **at},
    ]
    doc = {"schema": people.SCHEMA, "revision": 3, "people": rows, "devices": [], "log": []}
    people.path(proj).parent.mkdir(parents=True, exist_ok=True)
    people.path(proj).write_text(json.dumps(doc), encoding="utf-8")
    return {"max": "human:pr_maxaaaaaaa", "lea": "human:pr_leaaaaaaaa"}


@pytest.mark.parametrize("way", ["answer", "answer to prepare", "--wait-signin", "--prepare"])
def test_a_person_without_start_work_starts_nothing_also_not_after_the_sign_in(
    proj, chosen, monkeypatch, new_ticket, run, no_start, way
):
    """The ticket waited for the sign-in before the right was asked, and orch itself then started it."""
    monkeypatch.setattr(runs_live, "_full", lambda root: 0)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="agent:tend": None)
    _logins(proj, "renew")
    prepare = "prepare" in way

    def go(by):
        tid = new_ticket("Opening hours page")
        if way.startswith("answer"):
            runs_live._start_for_answer(proj, tid, by, prepare=prepare)
            return tid, 0, ""
        code, _, err = run("run", "start", tid, way, "--by", by)
        return tid, code, err

    tid, code, err = go(no_start["max"])
    if way == "--wait-signin":
        assert code != 0 and "Max (removed) may not start work here" in err
    t = tickets.load(proj, tid)
    assert t["status"] == "open" and not renew.waits_for_signin(t)
    assert (t.get("prepare") or {}).get("signin") is not True
    if way == "answer":
        assert any("Max (removed) may not start work here" in x for x in _texts(proj, tid))
    allowed, _, _ = go(no_start["lea"])  # who may start: it waits for the sign-in, as before

    began = []

    def fake(root, t, by, **kw):
        began.append(t)
        return {"ticket": t, "run": "r_1", "agent": "claude", "log": "x", "mode": "oneshot"}

    monkeypatch.setattr(runs, "start", fake)
    _logins(proj, "works")
    renew.go_on(proj, "claude")
    assert began == [allowed]


@pytest.fixture
def signed_out_after_init(proj, run, monkeypatch, tmp_path):
    """Right after orch init with a signed-out Claude: nothing is saved about its login yet."""
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    stub = bindir / "claude"
    stub.write_text(
        '#!/bin/sh\nif [ "$1" = auth ]; then echo \'{"loggedIn": false}\'; exit 0; fi\n'
        "echo 'claude 2.0.0'\n"
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", os.pathsep.join([str(bindir), "/usr/bin", "/bin"]))
    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK")
    monkeypatch.setattr(health, "soon", lambda root, **kw: False)
    monkeypatch.setattr(setupcheck, "init_lines", lambda root, **kw: [])
    code, out, err = run("init", "--yes")
    assert code == 0 and config.agent_name(proj) == "claude" and health.last(proj) is None, (out, err)


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_the_first_start_that_waits_right_after_init_asks_the_login_and_waits(
    proj, claims, new_ticket, run, monkeypatch, signed_out_after_init
):
    """ORCH-5416: nothing is saved about the login after orch init; the first start that promised to wait
    was refused (exit 2) and the ticket stayed in Backlog, so nothing started after the sign-in."""
    tid = new_ticket("Write the offer")
    code, out, err = run("run", "start", tid, "--wait-signin", "--json", "--by", "human:t")
    assert code == 0, err
    got = json.loads(out)
    assert got["started"] is False and got["signin"] is True
    assert got["line"] == "Waits for the sign-in: Claude is not signed in yet"
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and renew.waits_for_signin(t)
    assert claims == [] and runs.read(proj, tid) is None
    started = []
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: started.append(t) or {"ticket": t})
    _logins(proj, "works")
    renew.go_on(proj, "claude")
    assert started == [tid]


@pytest.mark.skipif(os.name == "nt", reason="shell script stubs")
def test_the_first_start_right_after_init_waits_for_nobody_without_start_work(
    proj, claims, new_ticket, run, signed_out_after_init, no_start
):
    """ORCH-5416 with ORCH-4926: also when the start itself finds the helper signed out."""
    tid = new_ticket("Write the offer")
    code, _, err = run("run", "start", tid, "--wait-signin", "--by", no_start["max"])
    assert code != 0 and "Max (removed) may not start work here" in err
    t = tickets.load(proj, tid)
    assert t["status"] == "open" and not renew.waits_for_signin(t) and claims == []
    assert run("run", "start", tid, "--wait-signin", "--by", no_start["lea"])[0] == 0
    assert renew.waits_for_signin(tickets.load(proj, tid)) and claims == []
