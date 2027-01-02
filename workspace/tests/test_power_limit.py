"""ORCH-2407: orch limits its own power. One budget of background tasks per workspace, no background start
on a busy computer, and no background process that starts another one (release 52's endless `orch needs`,
ORCH-2372, filled a computer until it had to be restarted)."""

import ast
import itertools
import json
import os
import re
import threading
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

import pytest

from orch import cli, datalimits, doctorpass, health, ownpasses, procs, services, setupcheck, stuck, worktrees
from orch import needs as needs_mod

SRC = Path(procs.__file__).resolve().parent
FAKE_PIDS = 1_000_000_000  # above every real process id on any system


@pytest.fixture
def ws(proj, run, monkeypatch):
    """A workspace where every background start is allowed to happen (the test fakes Popen itself)."""
    assert run("init")[0] == 0
    for k in ("ORCH_NO_NEEDS_REFRESH", "ORCH_NO_PULL_LOOK", "ORCH_NO_HEALTH_CHECK", "ORCH_NO_DETACHED_CLEAN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv(procs.BG_DEPTH, raising=False)
    return proj


def _slots(root) -> str:
    """The task slots of a workspace as they are right now, for a failure message."""
    try:
        d = Path(root) / ".orch/run/bg"
        return ",".join(f"{s.name}={s.read_text()}" for s in sorted(d.glob("[0-9]*.slot")))
    except (OSError, TypeError):
        return "?"


class _Fakes:
    """Fake child processes: Popen is replaced, and a pid is alive until its fake child ends."""

    def __init__(self, monkeypatch, pull_seconds=0.05, job_seconds=0.2, together=0):
        # together=N: no asked add-on answers before N of them run at once (or 5 s passed), so "side by side"
        # is told from a queue by the count alone and not by how fast a busy machine starts threads
        self.all_in = threading.Event()
        self.alive: set[int] = set()
        self.kinds: dict[int, bool] = {}
        self.started: list[list[str]] = []
        self.envs: list[dict] = []
        self.most = {True: 0, False: 0}  # the most alive at once: detached tasks (True), asked add-ons
        self.who: dict[int, str] = {}  # per child: what started it (shown when a limit is passed)
        self.peak: dict[bool, list[str]] = {True: [], False: []}  # the children alive at that most
        self.lock = threading.Lock()
        ids = itertools.count(FAKE_PIDS)
        real_alive = services.pid_alive
        fakes = self

        class Child:
            returncode = 0

            def __init__(self, argv, **kw):
                self.pid = next(ids)
                # a detached task of the budget; an asked add-on and the refresh of one share the other pool
                self.detached = kw.get("stdout") != procs.subprocess.PIPE and "--refresh-addon" not in argv
                self.waited_for = kw.get("stdout") == procs.subprocess.PIPE
                self.ended = threading.Event()
                env = kw.get("env") or {}
                stack = traceback.extract_stack(limit=7)[:-1]
                who = (
                    f"{' '.join(map(str, argv[-3:]))} root={env.get('ORCH_ROOT')} cwd={kw.get('cwd')} "
                    f"thread={threading.current_thread().name} "
                    f"from={' < '.join(f'{f.name}:{f.lineno}' for f in reversed(stack))}"
                    f" slots={_slots(env.get('ORCH_ROOT')) if self.detached else ''}"
                )
                with fakes.lock:
                    fakes.started.append(list(argv))
                    fakes.envs.append(dict(env))
                    fakes.alive.add(self.pid)
                    fakes.kinds[self.pid] = self.detached
                    fakes.who[self.pid] = who
                    same = [p for p in fakes.alive if fakes.kinds[p] == self.detached]
                    if len(same) > fakes.most[self.detached]:
                        fakes.most[self.detached] = len(same)
                        fakes.peak[self.detached] = [fakes.who[p] for p in sorted(same)]
                    if not self.detached and together and len(same) >= together:
                        fakes.all_in.set()
                if not self.waited_for:  # nobody waits for it: it ends by itself
                    t = threading.Timer(job_seconds, self._end)
                    t.daemon = True  # never keeps the test run open
                    t.start()

            def _end(self):
                with fakes.lock:
                    fakes.alive.discard(self.pid)
                self.ended.set()

            def communicate(self, timeout=None):
                if together:
                    fakes.all_in.wait(5)
                time.sleep(pull_seconds)
                self._end()
                return "[]", ""

            def poll(self):
                return None if self.pid in fakes.alive else 0

            def kill(self):
                self._end()

            def wait(self, timeout=None):
                self.ended.wait(timeout)
                return 0

        monkeypatch.setattr(procs.subprocess, "Popen", Child)
        monkeypatch.setattr(needs_mod, "_kill_tree", lambda p: p.kill())
        # a fake pid is alive until its fake child ends; every real one (this test process, which holds a
        # slot between taking it and starting the child) is asked for real. Linux pids go up to 4 million.
        monkeypatch.setattr(
            services, "pid_alive", lambda pid: pid in self.alive if pid >= FAKE_PIDS else real_alive(pid)
        )


# ---- 1. the budget -----------------------------------------------------------------------------------


def test_a_start_over_the_budget_is_skipped_and_a_dead_slot_is_taken_over(ws, monkeypatch):
    f = _Fakes(monkeypatch, job_seconds=3600)
    argv = procs.orch_python_argv("needs", "--look-at-pulls")
    assert [procs.background_start(ws, argv) for _ in range(6)] == [True] * 4 + [False] * 2
    assert len(f.started) == 4 and procs.bg_count(ws) == 4
    f.alive.discard(min(f.alive))  # one of them ends: its slot is free again
    assert procs.bg_count(ws) == 3
    assert procs.background_start(ws, argv) is True and procs.background_start(ws, argv) is False
    assert procs.bg_count(ws) == 4


def test_the_budget_is_a_setting(ws, run, monkeypatch):
    f = _Fakes(monkeypatch, job_seconds=3600)
    assert run("config", "set", "workspace.background_max", "2")[0] == 0
    assert run("config", "get", "workspace.background_max")[1].strip() == "2"
    assert [procs.background_start(ws, ["x"]) for _ in range(4)] == [True, True, False, False]
    assert len(f.started) == 2
    for bad in ("0", "-1", "65", "many"):
        assert run("config", "set", "workspace.background_max", bad)[0] != 0
    assert procs.bg_limits(ws)[0] == 2


def test_a_start_a_person_asked_for_is_counted_but_never_skipped(ws, monkeypatch):
    f = _Fakes(monkeypatch, job_seconds=3600)
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    assert all(procs.background_start(ws, ["x"]) for _ in range(4))
    monkeypatch.setattr(procs, "_load_per_core", lambda: 50.0)
    assert procs.background_start(ws, ["x"]) is False
    assert procs.background_start(ws, ["x"], person=True) is True
    assert len(f.started) == 5 and procs.bg_count(ws) == 5


def test_a_start_that_fails_gives_its_slot_back(ws, monkeypatch):
    def boom(*a, **k):
        raise OSError("no such program")

    monkeypatch.setattr(procs.subprocess, "Popen", boom)
    with pytest.raises(OSError):
        procs.background_start(ws, ["x"])
    assert procs.bg_count(ws) == 0 and not list((ws / ".orch/run/bg").glob("*.slot"))


def test_an_old_slot_whose_pid_now_belongs_to_another_program_is_free(ws, monkeypatch):
    slot = procs.bg_claim(ws)
    assert slot is not None and procs.bg_count(ws) == 1  # this test process holds it
    # The slot must look written before this process started. A long run keeps one test worker for many
    # minutes (45 on the Windows VM), so "BG_OLD ago" alone can be after the worker's start.
    started = procs.pid_started(os.getpid())
    assert started, "this platform reports no process start time"
    born = datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    old = min(time.time() - procs.BG_OLD - 60, born - procs.APPROX_SECONDS - 60)
    os.utime(slot, (old, old))
    assert procs.bg_count(ws) == 0  # this process started after the slot was written: not the holder
    monkeypatch.setattr(procs, "pid_started", lambda pid: None)
    assert procs.bg_count(ws) == 1  # start time unknown: held (never over the limit)


def test_a_slot_is_never_seen_half_written(ws, monkeypatch):
    """Develop was red with "5 background tasks at once, the budget is 4": handing a slot to the started
    child rewrote the file in place, and a start that was part-way through reading it got the first bytes
    of the starter's pid and the rest of the child's ("2453" + "000206"): a process that does not exist,
    so the slot looked free. The new holder is written beside the slot and put in its place in one step."""
    slot = procs.bg_claim(ws)
    assert slot is not None
    me, child = str(os.getpid()), FAKE_PIDS + 206
    assert slot.read_text(encoding="ascii") == me
    seen = []
    real = procs.replace

    def watch(src, dst):
        seen.append((Path(dst).read_text(encoding="ascii"), Path(src).read_text(encoding="ascii")))
        real(src, dst)

    monkeypatch.setattr(procs, "replace", watch)
    reader = None if os.name == "nt" else open(slot, encoding="ascii")  # noqa: SIM115  (Windows: no replace
    try:  # while a reader holds the file open, which procs.replace waits out)
        start = reader.read(1) if reader else ""
        procs.bg_bind(slot, child)
        if reader:
            assert start + reader.read() == me  # the reader that had begun reads the old holder to its end
    finally:
        if reader:
            reader.close()
    assert seen == [(me, str(child))]  # whole old text in place until the whole new text takes its place
    assert procs._slot_pid(slot) == child
    assert [p.name for p in slot.parent.iterdir() if p.name != "lock"] == [
        slot.name
    ]  # nothing left beside it
    monkeypatch.setattr(procs, "replace", real)
    monkeypatch.setattr(services, "pid_alive", lambda pid: True)  # the child runs
    again = procs.bg_claim(ws)  # a claim puts its holder in place the same way
    assert again is not None and again != slot and again.read_text(encoding="ascii") == me


# Every caller polls the slot file locks every 10-50 ms, so the work grows much faster than their number: 200
# need 7 times the processor time of 60. In 3 of 41 full runs on the 4-core Windows runner 200 callers took
# 110-178 s instead of 5 s, and the tests beside them stood still as long: one went over its own budget
# (ORCH-6701; 42-194 s before, ORCH-4600). The point is the bound on children at once: 60 callers still ask
# many times over it. The larger budget stays: that Windows never stalls with 60 is likely, not proven.
CALLERS = 60 if os.name == "nt" else 200


@pytest.mark.budget(270)
def test_200_needs_calls_at_once_stay_under_the_budget(ws, monkeypatch):
    """CALLERS times `orch needs` at once, each asking one add-on in line, starting the refresh of a late one
    and the look at pull requests: never more background tasks than the budget, and never more add-ons asked
    at once than their pool, however many callers there are."""
    f = _Fakes(monkeypatch)
    # each caller may wait the whole pull time for its add-on, not only the 0.6 s of an add-on with a saved
    # answer: on a busy 4-core Windows runner the 200 callers took every slot only after their 0.6 s, so
    # none asked "hello" and the bound below saw 0 asks (develop a405101d, ORCH-2963). Same limits as before.
    monkeypatch.setattr(needs_mod, "FAST_BUDGET", needs_mod.PULL_TIMEOUT)
    manifests = {n: {"name": n, "run": f"orch_{n}", "needs": True} for n in ("hello", "late")}
    monkeypatch.setattr(needs_mod.addons, "active_manifests", lambda root: manifests)
    monkeypatch.setattr(needs_mod.addons, "orch_bin", lambda: "orch")
    monkeypatch.setattr(needs_mod, "core_rows", lambda root: [])
    needs_mod._write_cache(ws, "late", [])
    needs_mod._write_cache(ws, "hello", [])
    needs_mod._set_late(ws, "late", True)
    go = threading.Barrier(CALLERS)
    errors = []

    def call():
        try:
            go.wait()
            needs_mod.needs(ws)
            stuck._spawn_look(ws)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=call) for _ in range(CALLERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors and not any(t.is_alive() for t in threads)
    cap = procs.bg_limits(ws)[0]
    assert cap == procs.BG_MAX_DEFAULT == 4
    tasks, asks = f.most[True], f.most[False]
    assert 1 <= tasks <= cap, f"{tasks} background tasks at once, the budget is {cap}:\n" + "\n".join(
        f.peak[True]
    )
    assert 1 <= asks <= procs.ask_pool(ws) <= cap * procs.BG_ASK_TIMES, (
        f"{asks} add-ons asked at once, {procs.ask_pool(ws)} may be"
    )
    assert tasks + asks <= 36  # two add-ons per caller: never the 400 processes of release 52
    assert len(f.started) < 2 * CALLERS
    assert any("--look-at-pulls" in a for a in f.started) and any("needs" in a for a in f.started)


def test_the_asked_add_ons_never_outnumber_the_cores(ws, monkeypatch):
    """ORCH-2929, a 2-core company laptop: `orch needs` started 7-9 Python children at once and each took
    3-4 s instead of one. The pool of asked add-ons is as large as the cores (at least 2), never larger than
    background_max times BG_ASK_TIMES; needs still answers for every add-on."""
    cores = {"n": 2}
    monkeypatch.setattr(procs, "_cores", lambda: cores["n"])
    assert procs.ask_pool(ws) == 2
    cores["n"] = 1
    assert procs.ask_pool(ws) == 2  # never fewer than two
    cores["n"] = 64
    assert procs.ask_pool(ws) == procs.BG_MAX_DEFAULT * procs.BG_ASK_TIMES  # the power cap still bounds it
    cores["n"] = 2
    # the seven add-ons wait for one of the two slots for at most PULL_TIMEOUT (2 s) from the same start: on
    # the busy Windows VM (develop 410ed327, ORCH-4562) the last ones gave up and only 2 of 7 were asked. The
    # pool bound is the point here, not the 2 s, so they may wait longer; a fast machine still takes ~0.4 s.
    monkeypatch.setattr(needs_mod, "PULL_TIMEOUT", 20)
    f = _Fakes(monkeypatch, pull_seconds=0.1)
    names = [f"a{i}" for i in range(7)]
    manifests = {n: {"name": n, "run": f"orch_{n}", "needs": True} for n in names}
    monkeypatch.setattr(needs_mod.addons, "active_manifests", lambda root: manifests)
    monkeypatch.setattr(needs_mod.addons, "orch_bin", lambda: "orch")
    monkeypatch.setattr(needs_mod, "core_rows", lambda root: [])
    needs_mod.needs(ws)  # first call: no saved answers, each add-on is waited for (in turns of two)
    assert f.most[False] <= 2, "\n".join(f.peak[False])
    assert sorted(a[-3] for a in f.started) == sorted(f"orch_{n}" for n in names)  # every add-on was asked
    assert all(needs_mod._read_cache(ws, n) == [] for n in names)  # and answered in time


# ---- 2. back off on a busy computer -------------------------------------------------------------------


def test_background_work_waits_while_the_computer_is_busy(ws, monkeypatch):
    f = _Fakes(monkeypatch)
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    load = {"now": 9.0}
    monkeypatch.setattr(procs, "_load_per_core", lambda: load["now"])
    assert procs.bg_busy(ws) is True
    stuck._spawn_look(ws)
    worktrees._spawn_clean(ws, "--trash")
    assert health.soon(ws, force=True) is False
    assert _doctorpass_soon(ws) is False
    assert setupcheck.soon(ws) is False
    assert procs.background_start(ws, ["x"]) is False
    assert f.started == []
    load["now"] = 0.4  # the load is gone: the next command starts the work
    assert procs.bg_busy(ws) is False
    stuck._spawn_look(ws)
    assert len(f.started) == 1 and "--look-at-pulls" in f.started[0]


def test_the_refresh_of_needs_is_light_and_not_held_back_by_the_load(ws, monkeypatch):
    """Seen in the Focus page smoke on a busy machine: with the refresh held back, a late add-on's rows went
    out of date and the page drew itself again and again. The refresh is what `orch needs` would otherwise
    wait for itself, so only its pool bounds it."""
    f = _Fakes(monkeypatch, job_seconds=3600)
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    assert all(procs.background_start(ws, ["x"]) for _ in range(4))  # the task budget is used up as well
    monkeypatch.setattr(procs, "_load_per_core", lambda: 9.0)
    needs_mod._write_cache(ws, "hello", [])
    assert needs_mod._spawn_refresh(ws, "hello") is True
    assert f.started[-1][-2:] == ["--refresh-addon", "hello"] and f.envs[-1][procs.BG_DEPTH] == "1"
    assert procs.bg_count(ws) == 4 and procs.bg_count(ws, "ask") == 1  # in the pool of the asked add-ons
    pool = procs.ask_pool(ws)
    assert (
        sum(needs_mod._spawn_refresh(ws, f"a{i}") for i in range(pool + 5)) == pool - 1
    )  # bounded all the same
    assert not needs_mod._refresh_mark(ws, f"a{pool + 4}").exists()  # a skipped one leaves no mark behind


def test_the_load_limit_is_a_setting_and_a_system_without_load_is_never_busy(ws, run, monkeypatch):
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    monkeypatch.setattr(procs, "_load_per_core", lambda: 2.0)
    assert procs.bg_limits(ws) == (4, 1.5) and procs.bg_busy(ws) is True
    assert run("config", "set", "workspace.background_load", "3")[0] == 0
    assert run("config", "get", "workspace.background_load")[1].strip() == "3.0"
    assert procs.bg_busy(ws) is False
    assert run("config", "set", "workspace.background_load", "0")[0] != 0
    monkeypatch.setattr(procs, "_load_per_core", lambda: None)  # Windows: no load average
    assert procs.bg_busy(ws) is False
    monkeypatch.setattr(procs, "_load_per_core", lambda: 99.0)
    monkeypatch.setenv("ORCH_NO_LOAD_HOLD", "1")  # the test runners' switch
    assert procs.bg_busy(ws) is False


def test_a_broken_settings_file_gives_the_safe_defaults(ws):
    (ws / ".orch" / "config.toml").write_text("[workspace\nbackground_max = 900\n", encoding="utf-8")
    assert procs.bg_limits(ws) == (procs.BG_MAX_DEFAULT, procs.BG_LOAD_DEFAULT)
    (ws / ".orch" / "config.toml").write_text(
        '[workspace]\nbackground_max = 900\nbackground_load = "high"\n', encoding="utf-8"
    )
    assert procs.bg_limits(ws) == (procs.BG_MAX_DEFAULT, procs.BG_LOAD_DEFAULT)


# ---- 3. no background process starts another one ------------------------------------------------------

# Every place in the core that starts an orch process and does not wait for it. A start of orch's own
# background work goes through procs.background_start (the budget, the load check, the depth marker). The
# others are started by a person's action or carry a ticket's work, with their own one-at-a-time rule: named
# here with the reason. A NEW detached start fails this test until it uses background_start or is named.
THROUGH_THE_BUDGET = {
    ("needs.py", "_spawn_refresh"): ["needs", "--refresh-addon"],
    ("stuck.py", "_spawn_look"): ["needs", "--look-at-pulls"],
    ("health.py", "soon"): ["logins", "--json"],
    ("doctorpass.py", "soon"): ["doctor", "pass", "--json"],
    ("setupcheck.py", "soon"): ["doctor", "workspace", "--json"],
    ("datalimits.py", "soon"): ["doctor", "data", "--clean", "--due", "--json"],
    ("ownpasses.py", "_start"): ["run", "own-passes", "--run", "watcher"],
    ("worktrees.py", "_spawn_clean"): ["copy", "clean"],
    ("renew.py", "start"): ["logins", "renew"],
    ("mcpweb.py", "start"): ["mcp", "signin", "docs", "--page", "work"],
    ("wordsend.py", "start"): [],  # a module of its own, no orch command (ORCH-7021)
}
OWN_RULE = {
    (
        "runs_start.py",
        "start",
    ): "a helper's run on a ticket: the run lock, the brake's cap per ticket, live_max",
    ("runs_live.py", "resume_soon"): "one start after a person's answer; it starts a run (above)",
    ("addons.py", "_restart_later"): "one restart of the services after a person's add-on command",
    ("pagesession.py", "start_detached"): "a page session a person opened",
    ("readworker.py", "__init__"): "a worker this process owns, reads and stops (not detached)",
    (
        "spare_auto.py",
        "offer",
    ): "one ticket to a spare computer, offered only by a dispatcher pass, the next at "
    "the earliest STARTING_S later; it works elsewhere (a busy computer here is the reason for it), a ticket "
    "goes once, and it never runs a dispatcher pass",
    ("seccall.py", "spawn"): "a worker this process owns and waits for (not detached)",
    ("walkcall.py", "spawn"): "one release walk script per walk of a release, started once by the release "
    "keeper (its call goes waiting -> started, never back), one at a time, stopped after WALK_TIMEOUT; it "
    "never starts the keeper or another walk",
    ("winfinish.py", "start"): "Windows: one finishing step after a person's install or update",
    ("runcontinue.py", "_spawn_start"): "one start of a stopped helper after a person's Send (human: "
    "callers only); a marker per ticket stops a second one, and it starts the run through runs.start",
    ("localrun.py", "_spawn_watcher"): 'one watcher per "!" command a signed-in person sends, at most '
    "JOBS_AT_ONCE per ticket; the watcher runs the shell line and never starts orch",
    ("challenger.py", "start"): "one evidence check per move to Review, only when the person turned it on; a "
    "lock per ticket allows one call per LOCK_S, and the call writes its points and never starts orch",
}


def _orch_starts() -> dict[tuple[str, str], set[str]]:
    """(file, function) -> the start calls it makes, for every function that builds an orch command line
    (procs.orch_python_argv, orch_cmd, or `-m orch…`) and starts a process."""
    found = {}
    for f in sorted(SRC.rglob("*.py")):
        if "tests" in f.parts:
            continue
        for fn in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            calls, orch_argv = set(), False
            for n in ast.walk(fn):
                if isinstance(n, ast.Call):
                    calls.add(n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", ""))
                elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                    orch_argv = orch_argv or bool(re.fullmatch(r"orch(\.\w+)?", n.value))
            orch_argv = orch_argv or bool(calls & {"orch_python_argv", "orch_cmd"})
            starts = calls & {"Popen", "_popen", "background_start"}
            if orch_argv and starts:
                found[(f.name, fn.name)] = starts
    return found


def test_every_detached_orch_start_is_known_and_orchs_own_go_through_the_budget():
    found = _orch_starts()
    unknown = set(found) - set(THROUGH_THE_BUDGET) - set(OWN_RULE)
    assert not unknown, (
        f"New detached orch start(s) {sorted(unknown)}: start it with procs.background_start (budget, load "
        "check, ORCH_BG_DEPTH), or name it in OWN_RULE with the rule that stops it from starting itself."
    )
    for site in THROUGH_THE_BUDGET:
        assert found.get(site) == {"background_start"}, f"{site} must start only through background_start"
    gone = (set(THROUGH_THE_BUDGET) | set(OWN_RULE)) - set(found)
    assert not gone, f"No longer a detached start, take it off the list: {sorted(gone)}"
    # no other way to the depth marker's door: only procs.py itself calls Popen for a budgeted start
    for (file, fn), why in OWN_RULE.items():
        assert why and "background_start" not in found[(file, fn)]


def _spawners(ws, monkeypatch):
    return {
        ("needs.py", "_spawn_refresh"): lambda: needs_mod._spawn_refresh(ws, "hello"),
        ("stuck.py", "_spawn_look"): lambda: stuck._spawn_look(ws),
        ("health.py", "soon"): lambda: health.soon(ws, force=True),
        ("doctorpass.py", "soon"): lambda: _doctorpass_soon(ws),
        ("setupcheck.py", "soon"): lambda: setupcheck.soon(ws),
        ("datalimits.py", "soon"): lambda: datalimits.soon(ws),
        ("ownpasses.py", "_start"): lambda: ownpasses._start(ws, "watcher"),
        ("worktrees.py", "_spawn_clean"): lambda: worktrees._spawn_clean(ws, "--trash"),
        ("renew.py", "start"): lambda: _renew_start(ws, monkeypatch),
        ("mcpweb.py", "start"): lambda: _mcp_signin_start(ws, monkeypatch),
        ("wordsend.py", "start"): lambda: _wordsend_start(ws, monkeypatch),
    }


def _wordsend_start(ws, monkeypatch):
    from orch import addons, wordsend

    with monkeypatch.context() as m:
        m.setattr(addons, "active", lambda root: {"relay": {}})
        m.setattr(wordsend, "phone_of", lambda root, mid: "ph_aaaaaaaaaa")  # a phone wrote the message
        return wordsend.start(ws, "t_abc123", "m_aaaaaaaaaaaaaaaa")


def _doctorpass_soon(ws):
    doctorpass.save_setup(ws, {"every_min": 15})
    return doctorpass.soon(ws)


def _renew_start(ws, monkeypatch):
    from orch import adapters, renew
    from orch.errors import Refused

    monkeypatch.setattr(adapters.shutil, "which", lambda name: f"/opt/tools/{name}")  # the tool is installed
    monkeypatch.setattr(renew, "_real_tool_in_test", lambda found: False)
    monkeypatch.setattr(
        renew, "person_only", lambda root, by=None, reading=False: None
    )  # a person pressed it
    try:
        renew.start(ws, "claude")
    except Refused:
        return False
    return True


def _mcp_signin_start(ws, monkeypatch):
    from orch import mcpsignin, mcpweb, renew
    from orch.errors import Refused

    on_the_list = {"name": "docs", "server": {"url": "https://mcp.example.com"}}
    monkeypatch.setattr(mcpsignin, "target", lambda root, name: on_the_list)
    monkeypatch.setattr(renew, "person_only", lambda *a, **k: None)  # a person pressed it
    monkeypatch.setattr(mcpweb, "LINK_WAIT", 0)  # no worker runs here, so no link comes
    try:
        mcpweb.start(ws, "docs")
    except Refused:
        return False
    return True


def test_each_budgeted_start_really_starts_its_command_with_the_depth_marker(ws, monkeypatch):
    f = _Fakes(monkeypatch)
    monkeypatch.setattr(procs, "BG_MAX_DEFAULT", 16)
    spawners = _spawners(ws, monkeypatch)
    assert set(spawners) == set(THROUGH_THE_BUDGET)
    for site, start in spawners.items():
        before = len(f.started)
        start()
        assert len(f.started) == before + 1, f"{site} did not start"
        argv, env = f.started[-1], f.envs[-1]
        want = THROUGH_THE_BUDGET[site]
        at = next(i for i, a in enumerate(argv) if re.fullmatch(r"orch(\.\w+)?", a)) + 1
        assert argv[: at - 1] == procs.orch_python_argv()[:-1] and argv[at : at + len(want)] == want
        assert env[procs.BG_DEPTH] == "1" and env["ORCH_ROOT"] == str(ws)


@pytest.mark.parametrize("depth", ["1", "2", "nonsense"])
def test_a_background_process_never_starts_another_one(ws, monkeypatch, depth):
    """The walk: inside a background process (the marker is set) not one of orch's detached starts starts
    anything, so no command can start itself again, whatever calls what."""
    f = _Fakes(monkeypatch)
    monkeypatch.setenv(procs.BG_DEPTH, depth)
    for site, start in _spawners(ws, monkeypatch).items():
        assert not start(), site
        assert f.started == [], f"{site} started {f.started} from inside a background process"
    assert procs.background_start(ws, ["x"], person=True) is False and f.started == []


def test_the_background_commands_themselves_start_nothing(ws, run, monkeypatch):
    """Each background command, run as it runs detached (marker set): no orch process is started by it."""
    f = _Fakes(monkeypatch)
    monkeypatch.setenv(procs.BG_DEPTH, "1")
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    for argv in (
        ["needs", "--refresh-addon", "hello"],
        ["needs", "--look-at-pulls"],
        ["copy", "clean", "--trash"],
        ["doctor", "data", "--clean", "--due", "--json"],
    ):
        cli.main(argv)
        assert f.started == [], f"orch {' '.join(argv)} started {f.started}"


def test_an_addon_asked_for_its_needs_is_one_level_deeper_and_the_deepest_asks_nobody(ws, monkeypatch):
    f = _Fakes(monkeypatch)
    monkeypatch.setattr(needs_mod.addons, "orch_bin", lambda: "orch")
    # the fake child answers in 0.05 s; a busy Windows runner still took over PULL_TIMEOUT (2 s) for the
    # thread, the slot and the answer, and _pull said None (ORCH-3900). The depth, not the speed, is tested.
    monkeypatch.setattr(needs_mod, "PULL_TIMEOUT", 30)
    m = {"name": "hello", "run": "orch_hello", "needs": True}
    assert needs_mod._pull(ws, "hello", m) == []
    assert f.envs[-1][procs.BG_DEPTH] == "1"
    assert procs.bg_count(ws, "ask") == 0 and procs.bg_count(ws) == 0  # its slot is given back
    monkeypatch.setenv(procs.BG_DEPTH, "1")  # the background refresh asks its add-on, in its own slot
    assert needs_mod._pull(ws, "hello", m) == []
    assert f.envs[-1][procs.BG_DEPTH] == "2" and len(f.started) == 2
    monkeypatch.setenv(procs.BG_DEPTH, "2")  # that add-on's own orch commands ask nobody
    assert needs_mod._pull(ws, "hello", m) is None and len(f.started) == 2


# ---- 4. orch doctor names the limits ------------------------------------------------------------------


def test_doctor_names_the_limits_and_the_count(ws, run, monkeypatch):
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    monkeypatch.setattr(procs, "_load_per_core", lambda: 0.3)
    helpers = (  # ORCH-2502: the helpers orch starts by itself, their limit and the count
        " It starts no more helpers by itself while 3 work, yours counted too (none works now); "
        "change it with: orch config set workspace.auto_max <1-20>."
    )
    assert procs.power_words(ws) == (
        "orch runs at most 4 background tasks at once in this workspace (none runs now). "
        "It waits while the load per processor core is over 1.5 (now 0.3, under it)." + helpers
    )
    assert procs.bg_claim(ws) is not None  # one background task runs (this test process holds its slot)
    monkeypatch.setattr(procs, "_load_per_core", lambda: 2.26)
    assert "(1 runs now)" in procs.power_words(ws)
    assert "(now 2.3, over it: background work waits)" in procs.power_words(ws)
    monkeypatch.setattr(procs, "_load_per_core", lambda: None)
    assert procs.power_words(ws).endswith("This system reports no load, so only that limit counts." + helpers)
    code, out, _ = run("doctor", "--json")
    row = next(r for r in json.loads(out)["checks"] if r["name"] == "background work")
    assert row["ok"] is True and row["fact"] == procs.power_words(ws)
    assert "orch runs at most 4 background tasks at once" in run("doctor")[1]


# ---- what the first version got wrong (the Focus page smoke went red) -----------------------------------


def test_one_needs_asks_all_its_addons_side_by_side_even_with_the_task_budget_used_up(ws, monkeypatch):
    """Seven add-ons answer needs. One `orch needs` asks them all at once and none waits behind orch's
    background tasks, even when those hold their whole budget (a computer with enough cores: a small one
    asks as many at once as it has cores, test_the_asked_add_ons_never_outnumber_the_cores)."""
    monkeypatch.setattr(procs, "_cores", lambda: 8)
    # ORCH-3075: each add-on answers only once all seven run, so a busy machine that starts the seventh
    # thread late still shows seven at once; a needs that queues them shows fewer and fails here
    f = _Fakes(monkeypatch, pull_seconds=0.05, job_seconds=3600, together=7)
    assert all(procs.background_start(ws, ["x"]) for _ in range(4)) and procs.bg_count(ws) == 4
    names = [f"a{i}" for i in range(7)]
    manifests = {n: {"name": n, "run": f"orch_{n}", "needs": True} for n in names}
    monkeypatch.setattr(needs_mod.addons, "active_manifests", lambda root: manifests)
    monkeypatch.setattr(needs_mod.addons, "orch_bin", lambda: "orch")
    monkeypatch.setattr(needs_mod, "core_rows", lambda root: [])
    assert needs_mod.needs(ws) == []
    assert f.most[False] == 7, "\n".join(f.peak[False])  # side by side: all seven at once, none queued
    assert len(f.started) == 4 + 7
    assert not any(needs_mod._late_mark(ws, n).exists() for n in names)


def test_an_ended_task_frees_its_slot_at_once_in_a_long_running_starter(ws, monkeypatch):
    """A page's service starts background tasks and lives on: an ended task must not keep its slot."""
    f = _Fakes(monkeypatch, job_seconds=0.05)
    for _ in range(3):  # three rounds of the whole budget, one after the other
        assert all(procs.background_start(ws, ["x"]) for _ in range(4))
        end = time.monotonic() + 5
        while list((ws / ".orch/run/bg").glob("*.slot")) and time.monotonic() < end:
            time.sleep(0.02)
        assert not list((ws / ".orch/run/bg").glob("*.slot"))  # given back by the reaper, not only found dead
    assert len(f.started) == 12


def test_a_start_a_person_asked_for_takes_no_task_slot(ws, monkeypatch):
    f = _Fakes(monkeypatch, job_seconds=3600)
    assert procs.background_start(ws, ["x"], person=True) is True  # a sign-in that waits for its code
    assert [procs.background_start(ws, ["x"]) for _ in range(5)] == [True] * 4 + [False]
    assert procs.bg_count(ws) == 5 and len(f.started) == 5


def test_a_late_release_never_frees_a_slot_another_start_took_meanwhile(ws):
    """Seen on Windows (5 tasks with a budget of 4): a task ended, its slot was taken by the next start, and
    only then the first task's release came. It must leave the slot alone."""
    slot = procs.bg_claim(ws)  # the next start holds it (this process, until its child is bound)
    procs.bg_release(slot, 654_321)  # the release for the task that held it before
    assert slot.exists() and procs.bg_count(ws) == 1
    procs.bg_bind(slot, 654_322)
    procs.bg_release(slot)  # "my start never happened": not true any more, the child has it
    assert slot.exists()
    procs.bg_release(slot, 654_322)
    assert not slot.exists()


def test_a_slot_whose_start_time_cannot_be_read_is_held_while_its_process_lives_and_free_after(
    ws, monkeypatch
):
    """ORCH-3979, pinned: no `ps`, or OpenProcess denied, so the start time of an old slot's pid cannot be
    read. A live pid keeps the slot (never over the limit), however old the slot; the slot is free as soon as
    that process is gone, so the pool is never stuck for good."""
    from orch import services

    slot = procs.bg_claim(ws)
    assert slot is not None
    day_ago = time.time() - 86400
    os.utime(slot, (day_ago, day_ago))
    monkeypatch.setattr(procs, "pid_started", lambda pid: None)
    assert procs._slot_held(slot) is True and procs.bg_count(ws) == 1
    monkeypatch.setattr(services, "pid_alive", lambda pid: False)  # the holder ended
    assert procs._slot_held(slot) is False and procs.bg_count(ws) == 0
    assert procs.bg_claim(ws) is not None  # the place is taken again
