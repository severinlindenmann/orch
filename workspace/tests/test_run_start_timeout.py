"""A run that never gets an agent: after ~60 s a person is told why (run line, Chat, history, log)."""

import json
import os
import shutil
from datetime import UTC, datetime, timedelta

import pytest

from orch import adapters, chat, runs, tickets

REAL_KILL_TREE = runs.kill_tree  # before the autouse fixture swaps it out


def _ago(seconds):
    return (datetime.now(UTC) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _edit(proj, tid, **fields):
    p = runs.record_path(proj, tid)
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec.update(fields)
    p.write_text(json.dumps(rec), encoding="utf-8")


def _start(proj, tid, **fields):
    """A start whose agent never comes: the claim exists, its wrapper is this (live) test process."""
    rec = runs.claim(proj, tid, "human:tester", "claude", pid=os.getpid())
    _edit(proj, tid, started_at=_ago(fields.pop("age", 90)), **fields)
    return rec


@pytest.fixture(autouse=True)
def _no_kill(monkeypatch):
    monkeypatch.setattr(runs, "kill_tree", lambda *a, **k: None)  # the wrapper is the test process itself
    monkeypatch.setattr(runs.shutil, "which", lambda b: "/usr/bin/" + b)  # the agent command exists
    # the 3x live rule on every OS; the Windows floor has its own test (test_run_start_progress)
    monkeypatch.setattr(runs, "LIVE_START_FLOOR_SECONDS", 0)
    monkeypatch.setattr(runs, "load_factor", lambda: 1.0)  # an idle computer unless a test says otherwise
    # no retry unless a test says otherwise: these tests are the start that stays failed
    monkeypatch.setattr(runs, "_retry_start", lambda *a, **k: False)


def test_no_agent_after_60s_ends_the_run_and_the_ticket_says_why(proj, new_ticket):
    tid = new_ticket()
    rec = _start(proj, tid)
    text = runs.check_start_timeout(proj, tid)
    assert text == "Couldn't start the helper: it did not start in time"
    assert runs.read(proj, tid) is None  # released: the ticket is free
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["ref"] == text  # the run line shows the reason
    assert any(text in h.get("text", "") for h in t["history"])  # logged in the history
    assert rec["run"]  # and nobody is "working" any more


def test_a_young_run_or_one_with_an_agent_is_left_alone(proj, new_ticket):
    tid = new_ticket()
    _start(proj, tid, age=10)
    assert runs.check_start_timeout(proj, tid) is None and runs.read(proj, tid)
    _edit(proj, tid, started_at=_ago(300), agent_pid=os.getpid())  # the agent process exists
    assert runs.check_start_timeout(proj, tid) is None and runs.read(proj, tid)


def test_live_run_still_starting_counts_as_no_agent(proj, new_ticket, monkeypatch):
    from orch import runs_live

    tid = new_ticket()
    _start(proj, tid, mode="live", age=200, live={"state": "starting", "since": _ago(100)})
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    assert runs.check_start_timeout(proj, tid) == "Couldn't start the helper: it did not start in time"
    tid2 = new_ticket("Two")
    _start(
        proj, tid2, mode="live", age=200, live={"state": "idle", "since": _ago(100)}
    )  # the tool reported in
    assert runs.check_start_timeout(proj, tid2) is None


def test_reason_is_the_real_cause_when_known(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    rec = _start(proj, tid, log=".orch/run/logs/x.log")
    log = proj / ".orch/run/logs/x.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("starting\nError: Not logged in. Run claude login\n")
    assert runs.start_failure_reason(proj, runs.read(proj, tid)) == "no login"
    monkeypatch.setattr(runs.shutil, "which", lambda b: None)  # the command is gone
    assert runs.start_failure_reason(proj, runs.read(proj, tid)) == "helper command not found"
    monkeypatch.setattr(runs.shutil, "which", lambda b: "/x/" + b)
    log.write_text("segfault in launcher\n")
    assert runs.start_failure_reason(proj, runs.read(proj, tid)) == runs.TIMED_OUT
    assert rec["run"]


def test_tmux_failure_is_named_for_a_live_run(proj, new_ticket, monkeypatch):
    from orch import runs_live

    tid = new_ticket()
    _start(proj, tid, mode="live", live={"state": "starting", "since": _ago(100)})
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: False)
    assert runs.start_failure_reason(proj, runs.read(proj, tid)) == "couldn't open the terminal session"


def test_chat_gets_a_message_instead_of_thinking_forever(proj, monkeypatch):
    gid = tickets.ensure_general(proj, "human:tester")
    _start(proj, gid)
    st = chat.status(proj)  # the dashboard polls this
    assert st["running"] is False
    texts = [m["text"] for m in st["messages"]]
    assert "Couldn't start the helper: it did not start in time" in texts
    last = st["messages"][-1]
    assert last["by"] != "you"  # from the workspace: the dashboard shows it instead of "is thinking"
    assert tickets.load(proj, gid)["status"] != "waiting"  # Chat is not parked as Waiting


def test_run_status_polling_triggers_it(proj, new_ticket, run):
    tid = new_ticket()
    _start(proj, tid)
    code, out, err = run("run", "status", tid, "--json")
    assert code == 0, err
    assert runs.read(proj, tid) is None
    assert tickets.load(proj, tid)["waiting_on"]["ref"].startswith("Couldn't start the helper")


def test_a_fake_agent_that_never_starts_end_to_end(proj, new_ticket, monkeypatch):
    """runs.start with an agent command that does not exist: the wrapper cannot launch it."""
    tid = new_ticket()
    monkeypatch.setenv("ORCH_RUN_START_TIMEOUT_SECONDS", "0")
    monkeypatch.setattr(
        adapters, "load", lambda name, root=None: {"label": "Fake", "detect": {"binary": "nope"}}
    )
    monkeypatch.setattr(runs.shutil, "which", lambda b: None)
    rec = runs.claim(proj, tid, "human:tester", "fake", pid=os.getpid())
    assert rec["run"]
    text = runs.check_start_timeout(proj, tid, at=datetime.now(UTC).timestamp() + 5)
    assert text == "Couldn't start the helper: helper command not found"


def test_no_raw_log_text_ever_reaches_the_reason_or_the_ticket(proj, new_ticket):
    """A log tail with a key: the reason is a fixed message; no key in history, status or what orch adds."""
    tid = new_ticket()
    key = "sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdef"
    _start(proj, tid, log=".orch/run/logs/k.log")
    log = proj / ".orch/run/logs/k.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    original = f"Not logged in. ANTHROPIC_API_KEY={key} https://user:{key}@evil.example/x\n"
    log.write_text(original)  # the agent's own output stays as it is
    text = runs.check_start_timeout(proj, tid)
    assert text == "Couldn't start the helper: no login"
    t = tickets.load(proj, tid)
    assert key not in json.dumps(t) and key not in text
    added = log.read_text()[len(original) :]  # what orch appended: the reason and a redacted detail
    assert key not in added and "the helper's last line was" in added and "[hidden]" in added


def test_orch_is_syncing_is_a_known_cause(proj, new_ticket, monkeypatch):
    from orch import syncgate

    tid = new_ticket()
    _start(proj, tid)
    monkeypatch.setattr(syncgate, "live_holder", lambda root: {"pid": 1})
    assert runs.start_failure_reason(proj, runs.read(proj, tid)) == "orch is syncing"


def test_live_runs_get_three_times_the_time_and_a_session_with_output_counts_as_alive(
    proj, new_ticket, monkeypatch
):
    from orch import runs_live

    tid = new_ticket()
    _start(proj, tid, mode="live", age=100, live={"state": "starting", "since": _ago(100)})
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    assert runs.check_start_timeout(proj, tid) is None  # 100 s < 180 s
    _edit(proj, tid, started_at=_ago(200))
    pane = type("P", (), {"returncode": 0, "stdout": "Welcome to the tool\n"})()
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: pane)
    assert runs.check_start_timeout(proj, tid) is None  # the session shows output: it is starting up
    assert runs.read(proj, tid)
    pane.stdout = "   \n"
    assert runs.check_start_timeout(proj, tid) is not None  # an empty pane after 200 s: no agent


def test_another_machines_claim_is_not_ours_to_judge(proj, new_ticket):
    tid = new_ticket()
    _start(proj, tid, host="some-other-machine")
    assert runs.check_start_timeout(proj, tid) is None and runs.read(proj, tid)
    _edit(proj, tid, host=None)  # no host recorded either: skipped
    assert runs.check_start_timeout(proj, tid) is None


def test_a_run_that_gets_its_agent_while_we_decide_is_left_alone(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _start(proj, tid)
    real = runs.start_failure_reason

    def late(root, rec):  # the agent comes up between the first look and the locked decision
        _edit(proj, tid, agent_pid=os.getpid())
        return real(root, rec)

    monkeypatch.setattr(runs, "start_failure_reason", late)
    assert runs.check_start_timeout(proj, tid) is None
    assert runs.read(proj, tid) and tickets.load(proj, tid)["status"] == "active"


def test_the_wrapper_is_only_killed_after_the_release_and_only_with_a_recorded_start(
    proj, new_ticket, monkeypatch
):
    tid = new_ticket()
    seen = []
    monkeypatch.setattr(runs, "kill_tree", lambda pid, *a, **k: seen.append((pid, runs.read(proj, tid))))
    _start(proj, tid)
    assert runs.check_start_timeout(proj, tid)
    assert len(seen) == 1 and seen[0][1] is None  # the claim was already gone when it was killed
    tid2 = new_ticket("Two")
    _start(proj, tid2, pid_started=None)  # no start time recorded: never killed (the pid may be reused)
    assert runs.check_start_timeout(proj, tid2)
    assert len(seen) == 1


def test_live_leftover_session_is_killed_by_exact_name(proj, new_ticket, monkeypatch):
    from orch import runs_live

    tid = new_ticket()
    _start(proj, tid, mode="live", age=200, live={"state": "starting", "since": _ago(100)})
    calls = []
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(
        runs_live,
        "tmux",
        lambda root, *a, **k: calls.append(a) or type("P", (), {"returncode": 0, "stdout": ""})(),
    )
    assert runs.check_start_timeout(proj, tid)
    kill = next(c for c in calls if c[0] == "kill-session")
    assert kill == ("kill-session", "-t", f"={tid}:")  # exact match, not a prefix


def test_a_static_screen_stops_counting_as_alive_after_60s(proj, new_ticket, monkeypatch):
    """An error with an open shell must still time out: only a screen that CHANGED within 60 s is alive."""
    from orch import runs_live

    tid = new_ticket()
    _start(proj, tid, mode="live", age=200, live={"state": "starting", "since": _ago(100)})
    pane = type("P", (), {"returncode": 0, "stdout": "error: could not start\n$ "})()
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: pane)
    now = datetime.now(UTC).timestamp()
    assert runs.check_start_timeout(proj, tid, at=now) is None  # first sight of this screen: a change
    assert runs.check_start_timeout(proj, tid, at=now + 30) is None  # unchanged, but only 30 s
    pane.stdout = "error: could not start\n$ ls\n"  # something moved: the clock starts again
    assert runs.check_start_timeout(proj, tid, at=now + 70) is None
    text = runs.check_start_timeout(proj, tid, at=now + 140)  # 70 s of the same screen
    assert text == "Couldn't start the helper: it did not start in time"
    assert runs.read(proj, tid) is None


def test_the_log_detail_is_the_agents_last_line_not_orchs_own(proj, new_ticket):
    tid = new_ticket()
    _start(proj, tid, log=".orch/run/logs/d.log")
    log = proj / ".orch/run/logs/d.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("starting\nthe agent said this last\n")
    assert runs.check_start_timeout(proj, tid)
    lines = log.read_text().splitlines()
    assert lines[-2:] == [
        "Couldn't start the helper: it did not start in time",
        "orch: the helper's last line was: the agent said this last",
    ]


@pytest.mark.skipif(not shutil.which("tmux"), reason="tmux is not installed")
def test_target_is_an_exact_name_for_capture_pane_and_kill_session(proj):
    """runs_live.target() is `=name:`: it finds that session and no other with the same prefix."""
    from orch import runs_live

    tid = "t_exact1"
    try:
        r = runs_live.tmux(proj, "new-session", "-d", "-s", tid, "-c", str(proj), "echo hello-pane; sleep 60")
        assert r.returncode == 0, r.stderr
        assert runs_live.target(tid) == "=t_exact1:"
        import time

        for _ in range(20):
            pane = runs_live.tmux(proj, "capture-pane", "-p", "-t", runs_live.target(tid))
            if "hello-pane" in pane.stdout:
                break
            time.sleep(0.2)
        assert pane.returncode == 0 and "hello-pane" in pane.stdout
        short = runs_live.tmux(proj, "capture-pane", "-p", "-t", runs_live.target("t_exact"))  # a prefix
        assert short.returncode != 0  # does not match t_exact1
        assert runs_live.tmux(proj, "kill-session", "-t", runs_live.target("t_exact")).returncode != 0
        assert runs_live.tmux(proj, "kill-session", "-t", runs_live.target(tid)).returncode == 0
    finally:
        runs_live.tmux(proj, "kill-server")


# ---------------------------------------------------------------- ORCH-3658: hand claims, load, one retry


def test_a_claim_made_by_hand_is_never_judged_as_a_failed_start(proj, new_ticket, run):
    """The sprint runner takes a ticket with `orch run claim` (no process of orch's): 35 false
    'Couldn't start the helper' lines and four tickets stuck in Waiting while the work went on."""
    tid = new_ticket()
    code, _out, err = run("run", "claim", tid, "--json")
    assert code == 0, err
    rec = runs.read(proj, tid)
    assert rec["hand"] is True and rec["pid"] is None
    _edit(proj, tid, started_at=_ago(600))
    assert runs.check_start_timeout(proj, tid) is None
    assert runs.read(proj, tid)  # the claim stays
    assert tickets.load(proj, tid)["status"] == "active"


def test_a_slow_start_on_a_busy_computer_gets_more_time(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _start(proj, tid, age=90)  # 90 s without an agent: over 60 s on an idle computer
    monkeypatch.setattr(runs, "load_now", lambda: (24.0, 12))  # load 24 on 12 cores: twice the time
    monkeypatch.setattr(runs, "load_factor", _real_load_factor)
    assert runs.check_start_timeout(proj, tid) is None and runs.read(proj, tid)  # 90 s < 120 s
    _edit(proj, tid, started_at=_ago(130))
    assert runs.check_start_timeout(proj, tid) == "Couldn't start the helper: it did not start in time"


def test_the_load_factor_is_one_when_idle_and_capped_when_very_busy(monkeypatch):
    monkeypatch.setattr(runs, "load_now", lambda: (3.0, 12))
    assert _real_load_factor() == 1.0
    monkeypatch.setattr(runs, "load_now", lambda: (90.0, 12))
    assert _real_load_factor() == runs.LOAD_FACTOR_MAX
    monkeypatch.setattr(runs, "load_now", lambda: (None, 4))  # Windows: no load average
    assert _real_load_factor() == 1.0


def test_a_start_that_only_ran_out_of_time_is_started_once_more(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    old = _start(proj, tid)
    started = []

    def fake_start(root, t, by, **kw):  # the second start goes (its wrapper is this test process)
        started.append(kw)
        rec = runs.claim(root, t, by, kw.get("agent") or "claude", pid=os.getpid(), retry_of=kw["_retry_of"])
        return {"run": rec["run"]}

    monkeypatch.setattr(runs, "start", fake_start)
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)
    assert runs.check_start_timeout(proj, tid) is None  # nothing failed for the person yet
    text = "Couldn't start the helper: it did not start in time"
    assert len(started) == 1 and started[0]["agent"] == "claude" and started[0]["_retry_of"] == old["run"]
    rec = runs.read(proj, tid)
    assert rec and rec["run"] != old["run"] and rec["retry_of"] == old["run"]
    t = tickets.load(proj, tid)
    assert t["status"] == "active"  # not parked in Waiting: the retry is going
    assert any("starting it once more" in h.get("text", "") for h in t["history"])
    # the retry also runs out of time: now the ticket waits with the reason, no third start
    _edit(proj, tid, started_at=_ago(90))
    assert runs.check_start_timeout(proj, tid) == text
    assert len(started) == 1 and runs.read(proj, tid) is None
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["ref"] == text


def test_a_known_cause_is_not_retried(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _start(proj, tid)
    monkeypatch.setattr(runs.shutil, "which", lambda b: None)  # the command is gone: a retry cannot help
    monkeypatch.setattr(runs, "start", lambda *a, **k: pytest.fail("no retry for a known cause"))
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)
    assert runs.check_start_timeout(proj, tid) == "Couldn't start the helper: helper command not found"
    assert tickets.load(proj, tid)["status"] == "waiting"


def test_a_refused_retry_leaves_the_ticket_waiting_with_the_reason(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _start(proj, tid)

    def refused(*a, **k):
        raise runs.Refused("every helper slot is taken")

    monkeypatch.setattr(runs, "start", refused)
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)
    text = runs.check_start_timeout(proj, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["ref"] == text


def test_the_start_state_says_wrapper_load_and_timing(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _start(proj, tid, age=83)
    monkeypatch.setattr(runs, "load_now", lambda: (24.0, 12))
    st = runs.start_state(runs.read(proj, tid))
    assert st["wrapper"] == "alive" and st["agent_pid"] is False and st["mode"] == "oneshot"
    assert 82 <= st["waited_s"] <= 90 and st["load1"] == 24.0 and st["cores"] == 12
    assert st["limit_s"] == 60.0  # the test's load_factor is 1
    _edit(proj, tid, pid=None)
    assert runs.start_state(runs.read(proj, tid))["wrapper"] == "none"


_real_load_factor = runs.load_factor
_real_retry_start = runs._retry_start


def test_a_ticket_someone_took_meanwhile_is_not_put_in_waiting(proj, new_ticket, monkeypatch):
    """The retry is refused because a session claimed the ticket in the gap: the ticket stays theirs."""
    tid = new_ticket()
    _start(proj, tid)

    def taken(root, t, by, **kw):
        runs.claim(root, t, "agent:sprint", "claude", hand=True)
        raise runs.Refused("busy")

    monkeypatch.setattr(runs, "start", taken)
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)
    assert runs.check_start_timeout(proj, tid) is None
    assert runs.read(proj, tid)["hand"] is True
    assert tickets.load(proj, tid)["status"] == "active"


def test_kill_tree_on_windows_without_taskkill_says_it_did_not_stop(monkeypatch, capsys):
    """ORCH-3979: no taskkill.exe in the system folder: kill_tree only prints, and tells its caller so."""
    from orch import safegit

    calls = []
    monkeypatch.setattr(safegit, "taskkill_exe", lambda: None)
    monkeypatch.setattr(runs.subprocess, "run", lambda *a, **k: calls.append(a))
    with monkeypatch.context() as m:
        m.setattr(runs.os, "name", "nt")
        assert REAL_KILL_TREE(12345) is False
    assert calls == [] and "was not stopped" in capsys.readouterr().err


def test_a_stop_that_cannot_kill_on_windows_is_not_reported_as_stopped(proj, new_ticket, run, monkeypatch):
    """ORCH-3979: the caller of a kill that could not even try (Windows without taskkill) keeps the claim and
    says so; it never says "Stopped"."""
    from orch import runs_live

    tid = new_ticket()
    runs.claim(proj, tid, "human:tester", "claude", pid=os.getpid())  # the helper is a live process
    monkeypatch.setattr(runs, "kill_tree", lambda *a, **k: False)
    code, out, err = run("run", "stop", tid, "--by", "human:tester")
    assert code != 0 and "Stopped" not in out and runs_live.NOT_STOPPED in err
    assert runs.read(proj, tid) is not None  # the claim stays: the helper still runs


def test_the_retry_starts_with_the_first_starts_credit_model_allow_and_fresh(proj, new_ticket, monkeypatch):
    """ORCH-3992: the retry kept only the tool and the mode; a start on an API credit ran again on the
    subscription, a fresh start resumed, a chosen model and --allow were gone."""
    tid = new_ticket()
    opts = {"mode": "oneshot", "fresh": True, "allow": ["Bash(git *)"], "model": "opus", "priority": "urgent"}
    _start(proj, tid)
    credit = {"account": "OpenAI credit", "key": "openai-key", "why": "review"}
    _edit(proj, tid, start_opts=opts, credit=credit)
    started = []

    def fake_start(root, t, by, **kw):
        started.append(kw)
        rec = runs.claim(root, t, by, "claude", pid=os.getpid(), retry_of=kw["_retry_of"])
        return {"run": rec["run"]}

    monkeypatch.setattr(runs, "start", fake_start)
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)
    assert runs.check_start_timeout(proj, tid) is None
    kw = started[0]
    assert (kw["credit"], kw["model"], kw["allow"], kw["fresh"], kw["priority"]) == (
        credit, "opus", ["Bash(git *)"], True, "urgent"
    )  # fmt: skip


def test_a_start_keeps_its_choices_on_the_run_record(proj, new_ticket, monkeypatch):
    """ORCH-3992: what the retry reads is written by the start itself (live and one step at a time)."""
    from orch import runs_live

    tid = new_ticket()
    seen = []

    class Stop(Exception):
        pass

    def claim_routed(root, t, by, name, mode, **kw):
        seen.append((mode, kw.get("start_opts"), kw.get("retry_of")))
        raise Stop

    monkeypatch.setattr(runs, "claim_routed", claim_routed)
    monkeypatch.setattr(runs_live, "available", lambda a: False)  # one step at a time
    with pytest.raises(Stop):
        runs.start(proj, tid, "human:tester", fresh=True, allow=["Bash(git *)"], model="opus", mode="oneshot",
                   _retry_of="r_first")  # fmt: skip
    mode, opts, retry_of = seen[0]
    assert mode == "oneshot" and retry_of == "r_first"
    assert opts["fresh"] is True and opts["model"] == "opus" and opts["allow"]


def _full_house(monkeypatch, n=2):
    from orch import runs_live

    monkeypatch.setattr(runs_live, "_full", lambda root: n)  # every helper place is taken
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)


def _line_start(proj, tid):
    return next(i["start"] for i in runs.undelivered(proj, tid) if i.get("via") == "slots")


def _retry_waits_in_line(proj, tid, old):
    """ORCH-5512: what a person sees while the one retry waits for a free helper place."""
    from orch import runs_live

    assert runs.read(proj, tid) is None  # the first start is ended
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and not t.get("waiting_on")  # like every start in line: not Waiting
    assert not any("Couldn't start" in h.get("text", "") for h in t["history"])
    assert any("waits in line and starts once more" in h.get("text", "") for h in t["history"])
    assert tid in [x for x, _ in runs_live.waiting_line(proj)]
    assert _line_start(proj, tid)["retry_of"] == old["run"]  # the place in line knows it is the retry


def test_a_retry_that_waits_in_line_is_not_a_failed_start_and_stays_the_only_retry(
    proj, new_ticket, monkeypatch
):
    """ORCH-5512, one step at a time: the retry found every helper place taken, so it stood in line, and
    the person was told 'Couldn't start' while the same start began by itself later, without its mark."""
    from orch import runs_live

    tid = new_ticket()
    old = _start(proj, tid, mode="oneshot")
    _full_house(monkeypatch)
    assert runs.check_start_timeout(proj, tid) is None  # nothing failed for the person
    _retry_waits_in_line(proj, tid, old)
    assert _line_start(proj, tid)["mode"] == "oneshot"
    # a place is free: the start from the line carries the mark
    started = []

    def fake_start(root, t, by, **kw):
        started.append(kw)
        rec = runs.claim(
            root, t, by, kw.get("agent") or "claude", pid=os.getpid(), retry_of=kw.get("_retry_of")
        )
        return {"run": rec["run"]}

    monkeypatch.setattr(runs, "start", fake_start)
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    assert runs_live.start_waiting(proj) == [tid]
    assert len(started) == 1 and started[0]["_retry_of"] == old["run"] and started[0]["mode"] == "oneshot"
    assert runs.read(proj, tid)["retry_of"] == old["run"]
    # it runs out of time too: now the reason, and no third start
    _edit(proj, tid, started_at=_ago(90))
    text = "Couldn't start the helper: it did not start in time"
    assert runs.check_start_timeout(proj, tid) == text
    assert len(started) == 1 and runs.read(proj, tid) is None
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["ref"] == text


def test_a_live_retry_that_waits_in_line_is_not_a_failed_start(proj, new_ticket, monkeypatch):
    """ORCH-5512, a live start: runs_live.start_live puts it in line and raises the same Busy."""
    from orch import runs_live

    tid = new_ticket()
    old = _start(proj, tid, mode="live", age=200, live={"state": "starting", "since": _ago(100)})
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: None)
    monkeypatch.setattr(runs_live, "available", lambda a: True)
    _full_house(monkeypatch)
    assert runs.check_start_timeout(proj, tid) is None
    _retry_waits_in_line(proj, tid, old)
    assert _line_start(proj, tid)["mode"] == "live"
    seen = []
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: seen.append(kw) or {})
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    assert runs_live.start_waiting(proj) == [tid]
    assert seen[0]["_retry_of"] == old["run"] and seen[0]["mode"] == "live"


def test_a_retry_held_as_a_start_no_person_made_waits_in_line_too(proj, new_ticket, monkeypatch):
    """ORCH-5512: the hold for starts no person made (runs_live.auto_place) raises Busy after queueing."""
    from orch import runs_live

    tid = new_ticket()
    rec = runs.claim(proj, tid, runs_live.AUTOMATION_BY, "claude", pid=os.getpid())
    _edit(proj, tid, started_at=_ago(90), mode="oneshot")
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, t, by: "this computer is busy")
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)
    assert runs.check_start_timeout(proj, tid) is None
    _retry_waits_in_line(proj, tid, rec)


def test_a_busy_retry_that_is_not_in_line_still_says_why(proj, new_ticket, monkeypatch):
    """ORCH-5512: only a retry that really stands in line is no failure; any other refusal says the reason."""
    tid = new_ticket()
    _start(proj, tid)

    def busy(*a, **k):
        raise runs.Busy("somebody already works on it", {"pending": True})

    monkeypatch.setattr(runs, "start", busy)
    monkeypatch.setattr(runs, "_retry_start", _real_retry_start)
    text = runs.check_start_timeout(proj, tid)
    assert text == "Couldn't start the helper: it did not start in time"
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["ref"] == text
