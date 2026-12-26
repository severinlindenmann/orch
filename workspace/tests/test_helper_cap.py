"""ORCH-2502: orch never overloads the computer it runs on with helpers it started by itself.

On 29 Nov an `orch resume` started 10 helpers within 6 minutes on a 12-core Mac (load 44), and each left
its MCP servers running. Every start no person made now passes one door (runs_live.auto_hold): at most
`workspace.auto_max` (default 2) at once, none while the computer is busy, one after the
other; the rest keep their place in the line. A helper's process tree ends with it."""

import os
import shlex
import signal
import subprocess
import sys
import time

import pytest

from orch import brake, config, procs, runs, runs_live, services, tickets
from orch.errors import Refused

pytestmark = pytest.mark.skipif(os.name == "nt", reason="starts real one-step helpers through a shell stub")
AUTO = runs_live.AUTOMATION_BY


@pytest.fixture
def sleeper(proj, monkeypatch, subprocess_home, child_trust):
    """A helper that just stays at work (one step, no tmux), a quiet computer; every run ends afterwards."""
    cmd = f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(120)' {{prompt}}"
    config.add_agent(proj, "sleeper", cmd, approve=True)
    config.set_key(proj, "workspace", "agent", "sleeper")
    config.set_auto_max(proj, "2")  # these tests count to 2 (the default is 3 since ORCH-4530)
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    monkeypatch.setattr(runs_live, "_load", lambda: (2.4, 12))
    yield proj
    for rec in runs_live.records(proj):
        _end(proj, rec["ticket"])


def _end(proj, tid):
    rec = runs.read(proj, tid)
    if rec:
        runs_live._close(proj, rec, interrupt=False)


def _due(proj, new_ticket, n):
    return [new_ticket(f"Due work {i}") for i in range(n)]


def _start_all(proj, tids, by=AUTO):
    """What a pass of automation does with due work: one start each. -> (started, waiting in line)."""
    started, waiting = [], []
    for tid in tids:
        try:
            runs.start(proj, tid, by, mode="oneshot")
            started.append(tid)
        except runs.Busy as e:
            assert e.extra.get("pending") is True and e.extra.get("held")
            waiting.append(tid)
    return started, waiting


def _alive(proj):
    return sorted(r["ticket"] for r in runs_live.auto_alive(proj))


def test_resume_with_20_due_tickets_starts_at_most_the_cap(sleeper, new_ticket, run, monkeypatch):
    proj = sleeper
    monkeypatch.setattr(runs_live, "AUTO_PACE_SECONDS", 0)  # the pace has its own test below
    tids = _due(proj, new_ticket, 20)
    brake.pause(proj, "human:tester")
    with pytest.raises(Refused, match="paused"):
        runs.start(proj, tids[0], AUTO, mode="oneshot")
    brake.resume(proj)
    started, waiting = _start_all(proj, tids)
    assert started == tids[:2] and waiting == tids[2:]  # the fixture: 2 at once
    assert _alive(proj) == sorted(tids[:2])
    assert [t for t, _ in runs_live.waiting_line(proj)] == tids[2:]  # nothing due is lost: it waits in line
    assert runs_live.start_waiting(proj) == [] and len(_alive(proj)) == 2  # the line starts none over the cap
    out = run("run", "status", tids[5])[1]  # the person reads why it waits
    assert "waits in line for a free helper place (number 4 of 18)" in out
    assert "2 helpers are working at once, the most orch starts by itself" in out
    assert "the most orch starts by itself" in runs_live.line_status(proj)["why"]
    # a second pass asks again for everything still due: still two, and one place each in the line
    assert _start_all(proj, tids[2:]) == ([], tids[2:])
    assert len(runs_live.waiting_line(proj)) == 18
    # a place gets free: exactly one more starts, the first in line
    _end(proj, tids[0])
    runs_live.start_waiting(proj)
    assert _alive(proj) == sorted([tids[1], tids[2]])
    # the person's own start is never held by orch's limit (R8.6)
    runs.start(proj, tids[19], "human:tester", mode="oneshot")
    assert runs.read(proj, tids[19])["by"] == "human:tester"
    assert len(_alive(proj)) == 3  # ORCH-4530: it counts, so orch makes room for it before the next


def test_the_cap_is_a_setting_and_doctor_names_it_with_the_count(sleeper, new_ticket, run, monkeypatch):
    proj = sleeper
    monkeypatch.setattr(runs_live, "AUTO_PACE_SECONDS", 0)
    assert config.AUTO_MAX_DEFAULT == 3 and config.auto_max(proj) == 2  # the fixture's number
    code, out, _ = run("config", "set", "workspace.auto_max", "3")
    assert code == 0 and "While 3 helpers work here, yours counted too" in out
    assert run("config", "get", "workspace.auto_max")[1].strip() == "3"
    assert run("config", "set", "workspace.auto_max", "0")[0] != 0  # never "no limit"
    assert run("config", "set", "workspace.auto_max", "21")[0] != 0
    assert run("config", "set", "workspace.auto_max", "20", "--by", "agent:helper")[0] == 2  # only a person
    assert run("config", "set", "workspace.auto_max", "20", "--by", "human:owner")[0] == 0
    assert config.auto_max(proj) == 20
    config.set_auto_max(proj, "3")
    tids = _due(proj, new_ticket, 5)
    started, waiting = _start_all(proj, tids)
    assert len(started) == 3 and len(waiting) == 2
    words = procs.power_words(proj)
    assert "It starts no more helpers by itself while 3 work, yours counted too (3 work now)" in words
    assert "orch config set workspace.auto_max" in words
    code, out, _ = run("doctor")  # `orch doctor` names the cap and the current count
    assert "It starts no more helpers by itself while 3 work, yours counted too (3 work now)" in out


def test_under_high_load_no_helper_starts_and_all_start_later(sleeper, new_ticket, monkeypatch):
    proj = sleeper
    monkeypatch.setattr(runs_live, "AUTO_PACE_SECONDS", 0)
    monkeypatch.setattr(runs_live, "_load", lambda: (44.0, 12))  # 29 Nov
    tids = _due(proj, new_ticket, 20)
    started, waiting = _start_all(proj, tids)
    assert started == [] and waiting == tids and _alive(proj) == []
    with pytest.raises(runs.Busy, match="the computer is busy .load 44.0 on 12 cores"):
        runs.start(proj, tids[0], AUTO, mode="oneshot")
    assert runs_live.start_waiting(proj) == [] and _alive(proj) == []  # the line waits as well
    assert "none starts now: the computer is busy (load 44.0 on 12 cores)" in procs.power_words(proj)
    runs.start(proj, tids[5], "human:tester", mode="oneshot")  # a person's own start is theirs to make
    _end(proj, tids[5])
    monkeypatch.setattr(runs_live, "_load", lambda: (4.8, 12))  # the computer is quiet again
    runs_live.start_waiting(proj)
    assert _alive(proj) == sorted(tids[:2])


def test_one_rule_for_a_busy_computer(proj, monkeypatch):
    """ORCH-4929: the same 1-minute load for every start orch makes by itself, whoever asks."""
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    monkeypatch.setattr(runs_live, "_load", lambda: (15.0, 12))
    assert runs_live.busy_words(own=True) is None  # 1.25 per core is still fine
    monkeypatch.setattr(runs_live, "_load", lambda: (15.1, 12))
    assert runs_live.busy_words(own=True) == "the computer is busy (load 15.1 on 12 cores)"
    assert runs_live.busy_words(own=False) is None  # a person's start goes
    config.set_background_load(proj, "9")  # about background tasks only
    assert runs_live.busy_words(own=True)
    monkeypatch.setenv("ORCH_NO_LOAD_HOLD", "1")
    assert runs_live.busy_words(own=True) is None
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD")
    monkeypatch.setattr(runs_live, "_load", lambda: None)  # Windows reports no load: only the cap counts
    assert runs_live.busy_words(own=True) is None


def test_due_work_starts_one_after_the_other(sleeper, new_ticket, monkeypatch):
    """After a resume the work that became due starts gradually: the second helper not before the first had
    AUTO_PACE_SECONDS to show its load, although a place is free."""
    proj = sleeper
    config.set_auto_max(proj, "5")
    tids = _due(proj, new_ticket, 4)
    started, waiting = _start_all(proj, tids)
    assert started == tids[:1] and waiting == tids[1:]
    with pytest.raises(runs.Busy, match="another helper that orch started by itself is just starting"):
        runs.start(proj, tids[1], AUTO, mode="oneshot")
    assert runs_live.start_waiting(proj) == [] and _alive(proj) == [tids[0]]
    # The first one started a while ago now. Under the record's lock, as every writer of orch is: the helper's
    # own process writes the same record while it starts (runs.set_process_fields), and on a slow computer
    # its write put the old start time back, so the pace still held the second one (ORCH-2695).
    with runs.locked(proj, tids[0]):
        rec = runs.read(proj, tids[0])
        rec["started_at"] = runs._iso(time.time() - runs_live.AUTO_PACE_SECONDS - 1)
        runs._write(proj, rec)
    # the pace is over: the next one, and only one (a failure names what still holds it)
    assert runs_live.start_waiting(proj) == tids[1:2], runs_live.line_hold(proj, tids[1])
    assert _alive(proj) == sorted(tids[:2])


def test_a_one_step_helper_that_ends_starts_the_line(sleeper, new_ticket, monkeypatch):
    """ORCH-2541: a wake-up due in the same minute as a repeat waits in line behind the repeat's start (the
    pace). When that one-step helper ends, its end starts the line, as a live session's end does: with no
    helper watcher (the Windows VM's scheduler smoke) the wake-up waited for good."""
    proj = sleeper
    monkeypatch.setenv("ORCH_NO_LOAD_HOLD", "1")  # the wrapper is its own process: no load hold there either
    cmd = f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(1)' {{prompt}}"
    config.add_agent(proj, "quick", cmd, approve=True)
    config.set_key(proj, "workspace", "agent", "quick")
    repeat, wake = new_ticket("Repeat"), new_ticket("Wake-up")
    started, waiting = _start_all(proj, [repeat, wake])
    assert started == [repeat] and waiting == [wake]  # held by the pace only: places are free
    logs = proj / ".orch" / "run" / "logs"
    end = time.monotonic() + 60
    while time.monotonic() < end and not list(logs.glob(f"{wake}-*.log")):
        time.sleep(0.2)
    assert list(logs.glob(f"{wake}-*.log")), "the repeat's helper ended and the wake-up never started"
    assert runs_live.waiting_line(proj) == []


def test_more_input_for_a_helper_at_work_and_the_chat_are_not_held(sleeper, new_ticket, monkeypatch):
    proj = sleeper
    monkeypatch.setattr(runs_live, "AUTO_PACE_SECONDS", 0)
    config.set_auto_max(proj, "1")
    a, b = new_ticket("a"), new_ticket("b")
    runs.start(proj, a, AUTO, mode="oneshot")
    with pytest.raises(runs.Busy) as e:  # its own ticket: the text is queued for the helper, not put in line
        runs.start(proj, a, AUTO, mode="oneshot", text="more for you")
    assert "held" not in e.value.extra and runs_live.waiting_line(proj) == []
    assert runs_live.auto_hold(proj, a, AUTO) is None  # never held by itself
    assert "1 helper is working at once, the most orch starts by itself" in runs_live.auto_hold(proj, b, AUTO)
    assert runs_live.auto_hold(proj, b, "human:tester") is None


def _chat_ticket(proj, new_ticket):
    tid = new_ticket("General")
    t = tickets.load(proj, tid)
    t["general"] = True
    tickets.save(proj, t)
    assert tickets.is_general(proj, tid)
    return tid


class _Claimed(Exception):
    """The start got past every wait and claims its run."""


@pytest.mark.parametrize("by", [AUTO, "human:tester"])
def test_the_chat_starts_live_when_every_place_is_taken(proj, new_ticket, monkeypatch, by):
    """ORCH-4785: on 22 Dec a chat message stood in line behind 21 tickets. The live start of the Chat waits
    for no place, no busy computer and no other start; another ticket still does."""

    def claim(*a, **kw):
        raise _Claimed

    monkeypatch.setattr(runs, "claim_routed", claim)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: False)
    monkeypatch.setattr(runs_live, "_full", lambda root: 10)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: "the computer is very busy")
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, tid, by: "3 helpers are working at once")
    chat, other = _chat_ticket(proj, new_ticket), new_ticket("Other work")
    kw = {"fresh": False, "take_over": False, "busy_text": None}
    with pytest.raises(_Claimed):
        runs_live.start_live(proj, chat, by, "claude", **kw)
    assert runs_live.waiting_line(proj) == []
    monkeypatch.setattr(runs_live, "_full", lambda root: None)  # places free, but the computer is busy
    with pytest.raises(_Claimed):
        runs_live.start_live(proj, chat, by, "claude", **kw)
    with pytest.raises(runs.Busy, match="waits in line"):
        runs_live.start_live(proj, other, by, "claude", **kw)
    assert [t for t, _ in runs_live.waiting_line(proj)] == [other]


@pytest.mark.parametrize("quick", [False, True])
def test_a_chat_already_in_line_starts_first_and_needs_no_place(proj, new_ticket, monkeypatch, quick):
    """ORCH-4785: a Chat an older orch left in the line gets out of it on the next look, the rest waits on."""
    high, chat = new_ticket("Important work"), _chat_ticket(proj, new_ticket)
    runs_live._queue_for_slot(proj, high, AUTO, "work", "high")
    runs_live._queue_for_slot(proj, chat, AUTO, "a message", start={"mode": "live"})
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid))
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "auto_hold", lambda root, tid, by: "3 helpers are working at once")
    monkeypatch.setattr(runs_live, "_full", lambda root: 10)
    assert runs_live.start_waiting(proj, quick=quick) == [chat] == started


def test_a_paused_workspace_starts_no_chat_by_itself(proj, new_ticket, monkeypatch):
    """ORCH-4785: passing the line is not passing the person's pause, neither at once nor from the line."""
    monkeypatch.setattr(runs, "claim_routed", lambda *a, **kw: pytest.fail("a paused workspace started one"))
    chat = _chat_ticket(proj, new_ticket)
    runs_live._queue_for_slot(proj, chat, AUTO, "a message", start={"mode": "live"})
    brake.pause(proj, "human:tester")
    with pytest.raises(Refused, match="paused"):
        runs.start(proj, chat, AUTO)
    assert runs_live.start_waiting(proj) == []
    assert [t for t, _ in runs_live.waiting_line(proj)] == [chat]


def test_an_add_on_that_says_wait_does_not_hold_the_chat(sleeper, new_ticket, monkeypatch):
    """ORCH-4785: Usage or Monitor answer "wait": the Chat starts anyway, another automatic start is held."""
    from orch import startask

    def wait(*a, **kw):
        raise startask.Wait("usage", "every account is full", None)

    monkeypatch.setattr(startask, "ask", wait)
    chat, other = _chat_ticket(sleeper, new_ticket), new_ticket("Other work")
    r = runs.start(sleeper, chat, AUTO, mode="oneshot")
    assert any("Started anyway" in n for n in r["notes"])
    with pytest.raises(Refused, match="waits in line"):
        runs.start(sleeper, other, AUTO, mode="oneshot")


# ---------------------------------------------------------------- a helper's process tree ends with it


def _tree_script(tmp_path, own_group: bool):
    """A stand-in for the tool: starts an "MCP server" child, which starts a "browser" in a process group of
    its own (as a browser server does), writes their pids, then ends (0) or waits to be stopped."""
    pids = tmp_path / "pids.txt"
    # the browser writes its own pid once it is in its own group: a pid written by its parent at once let the
    # test stop the tree while the browser was still starting, and a setsid() in between left it running
    # (macOS CI runners, ORCH-2713)
    mine = f"open({str(pids)!r},'a').write(f'{{os.getpid()}}\\n');"
    browser = (
        f"import os,time; os.setsid(); {mine} time.sleep(300)"
        if own_group
        else f"import os,time; {mine} time.sleep(300)"
    )
    server = (
        f"import subprocess,sys,time;b=subprocess.Popen([sys.executable,'-c',{browser!r}]);time.sleep(300)"
    )
    tool = (
        "import os,subprocess,sys,time;"
        f"s=subprocess.Popen([sys.executable,'-c',{server!r}]);"
        f"open({str(pids)!r},'a').write(f'{{s.pid}}\\n');"
        "time.sleep(float(sys.argv[1]))"
    )
    return tool, pids


def _pids(path, n=2, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = path.read_text().split() if path.exists() else []
        if len(got) >= n:
            return [int(x) for x in got]
        time.sleep(0.05)
    raise AssertionError(f"the stand-in never wrote its {n} pids: {path}")


def _gone(pids, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not any(services.pid_alive(p) for p in pids):
            return True
        time.sleep(0.05)
    return False


def _reap(pids):
    for p in pids:
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass


def test_no_mcp_server_outlives_a_helper_that_ends_by_itself(proj, tmp_path):
    """A one-step helper whose tool ends without closing its MCP servers: orch ends what is left in the tool's
    process group, and the browser such a server started in a group of its own."""
    tool, pidfile = _tree_script(tmp_path, own_group=True)
    log = proj / ".orch" / "run" / "logs" / "t.log"
    rc, _ = runs._run_turn([sys.executable, "-c", tool, "1.5"], proj, None, log, dict(os.environ))
    pids = _pids(pidfile)
    try:
        assert rc == 0 and _gone(pids), f"left running after the helper ended: {pids}"
    finally:
        _reap(pids)


def test_stopping_a_helper_ends_its_mcp_servers_and_their_browsers(tmp_path):
    """`orch run stop`, a time limit, an idle session that is closed: the whole tree goes, also the part that
    left the process group (before: only the group, so every browser stayed)."""
    tool, pidfile = _tree_script(tmp_path, own_group=True)
    proc = subprocess.Popen([sys.executable, "-c", tool, "300"], start_new_session=True)
    pids = _pids(pidfile)
    try:
        runs.kill_tree(proc.pid)
        proc.wait(10)
        assert _gone(pids), f"left running after the stop: {pids}"
    finally:
        _reap([proc.pid, *pids])


def test_cleaning_up_never_touches_what_this_process_started(tmp_path):
    """A live run's pane shares its group with the wrapper: what the wrapper runs itself is no leftover."""
    mine = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # same group as this test
    try:
        ended = runs.end_leftovers(os.getpgrp(), grace=0.2) if os.getpgrp() == os.getpid() else []
        assert mine.pid not in ended and mine.poll() is None
        table = runs._ps_table()
        assert table and mine.pid in runs._below([os.getpid()], table)
    finally:
        mine.kill()
        mine.wait()


def _deaf():
    """A real process that ignores SIGTERM (only SIGKILL ends it); ready once it says so."""
    code = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ok', flush=True); "
        "time.sleep(60)"
    )
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ok"
    return p


def _reused_after_first_look(monkeypatch, pid):
    """pid_started says the process started at one time when first read, and at another after: the number
    was given to an unrelated process during the grace."""
    seen = []

    def started(p):
        if p != pid:
            return procs.pid_started(p)
        seen.append(p)
        return "2026-12-11T08:00:00Z" if len(seen) == 1 else "2026-12-11T09:30:00Z"

    monkeypatch.setattr(runs, "pid_started", started)


def test_a_pid_reused_during_the_grace_is_not_killed(monkeypatch):
    """ORCH-3979: the tree kill (_end_pids: the processes a run started, read from the process table) waits
    up to its grace, then SIGKILLs what is left. A pid whose start time changed meanwhile is another process
    now: it survives. (kill_tree's own pid is the caller's child or checked by start time before the call.)"""
    p = _deaf()
    try:
        _reused_after_first_look(monkeypatch, p.pid)
        runs._end_pids([p.pid], 0.3)
        with pytest.raises(subprocess.TimeoutExpired):  # still alive a second later: not ours any more
            p.wait(1)
    finally:
        p.kill()
        p.wait(5)


def test_a_process_that_ignores_sigterm_is_still_killed_after_the_grace():
    p = _deaf()
    try:
        runs._end_pids([p.pid], 0.3)
        assert p.wait(5) == -signal.SIGKILL
    finally:
        if p.poll() is None:
            p.kill()
