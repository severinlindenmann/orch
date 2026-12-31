"""Windows reinstall after orch exits (winfinish.py). The finisher is plain Python and runs anywhere."""

import contextlib
import json
import os
import subprocess
import sys

import pytest

from orch import addons, winfinish
from orch.errors import Refused


@pytest.fixture
def uv_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(addons, "run_uv", lambda args: calls.append(args))
    return calls


def _run_finisher(tmp_path, job):
    (tmp_path / "finish.py").write_text(winfinish.FINISHER, encoding="utf-8")
    (tmp_path / "job.json").write_text(json.dumps(job), encoding="utf-8")
    return subprocess.run([sys.executable, "-I", str(tmp_path / "finish.py"), str(tmp_path / "job.json")])


def _job(tmp_path, uv_code="print('uv ok')", then_code="print('then ok')"):
    env = tmp_path / "tool-env"
    env.mkdir()
    return {
        "uv": [sys.executable, "-c", uv_code],
        "free": [str(env)],
        "wait": 5,
        "uv_timeout": 30,
        "registry": [str(tmp_path / "addons.json"), '[{"name": "dashboard"}]'],
        "then": [{"argv": [sys.executable, "-c", then_code, "x"], "cwd": str(tmp_path)}],
        "log": str(tmp_path / "finish.log"),
        "done": "dashboard installed and turned on",
        "pending": str(tmp_path / "finish.pending"),
        "updating": str(winfinish.marker_path(tmp_path)),
    }


def test_finisher_reinstalls_saves_the_list_and_runs_the_next_step(tmp_path):
    (tmp_path / "finish.pending").write_text("1")
    assert _run_finisher(tmp_path, _job(tmp_path)).returncode == 0
    assert not (tmp_path / "finish.pending").exists()  # the next install may start
    log = (tmp_path / "finish.log").read_text()
    assert "then ok" in log and log.rstrip().endswith("RESULT ok: dashboard installed and turned on")
    assert json.loads((tmp_path / "addons.json").read_text()) == [{"name": "dashboard"}]
    assert (tmp_path / "tool-env").is_dir()


_UTF8_OUT = "import sys; sys.stderr.buffer.write('a \\u2192 b \\u00d7 c '.encode() + bytes([255])); {}"


@pytest.mark.parametrize("which", ["uv", "next step"])
def test_uv_and_next_step_output_is_read_as_utf8(tmp_path, which):
    # ORCH-1788: on Windows the finisher read uv's UTF-8 as cp1252 and the log showed "â†’" for "→"
    w = _UTF8_OUT.format("sys.exit(3)")
    job = _job(tmp_path, uv_code=w) if which == "uv" else _job(tmp_path, then_code=w)
    assert _run_finisher(tmp_path, job).returncode == 1
    log = (tmp_path / "finish.log").read_text(encoding="utf-8")
    assert "a \u2192 b \u00d7 c \ufffd" in log and "\u00e2" not in log  # a bad byte does not stop it either


def test_a_failed_reinstall_changes_nothing(tmp_path):
    job = _job(tmp_path, uv_code="import sys; print('boom', file=sys.stderr); sys.exit(3)")
    assert _run_finisher(tmp_path, job).returncode == 1
    log = (tmp_path / "finish.log").read_text()
    assert "boom" in log and "RESULT fail" in log
    assert not (tmp_path / "addons.json").exists()  # the add-on list stays as it was


def test_orch_still_running_changes_nothing(tmp_path):
    """Something still runs from the tool folder: give up, change nothing (POSIX simulates the held file)."""
    job = _job(tmp_path)
    job["wait"] = 1
    job["test_held"] = job["free"]
    if sys.platform != "win32":
        assert _run_finisher(tmp_path, job).returncode == 1
    else:  # Windows: really hold a file open (no sharing allowed), as a running orch does
        held = tmp_path / "tool-env" / "held.exe"
        job["free"] = [str(held)]
        with open(held, "w"):
            assert _run_finisher(tmp_path, job).returncode == 1
    assert "still in use after 1s" in (tmp_path / "finish.log").read_text()
    assert not (tmp_path / "addons.json").exists()
    assert (tmp_path / "tool-env").is_dir()  # nothing was renamed


def test_a_failing_next_step_is_reported(tmp_path):
    job = _job(tmp_path, then_code="import sys; print('no consent'); sys.exit(2)")
    assert _run_finisher(tmp_path, job).returncode == 1
    log = (tmp_path / "finish.log").read_text()
    assert "no consent" in log and "RESULT fail:" in log


def test_a_crash_is_logged_and_clears_the_pending_mark(tmp_path):
    job = _job(tmp_path)
    job["registry"] = [str(tmp_path / "no-such-dir" / "addons.json"), "[]"]  # the write fails
    (tmp_path / "finish.pending").write_text("1")
    assert _run_finisher(tmp_path, job).returncode == 1
    assert "RESULT fail: Traceback" in (tmp_path / "finish.log").read_text()
    assert not (tmp_path / "finish.pending").exists()


def test_a_second_install_waits_for_the_first(proj, monkeypatch, uv_calls):
    """Each job carries the whole add-on list: a second one could undo the first (security review)."""
    monkeypatch.setattr(winfinish, "needed", lambda: True)
    addons.home().mkdir(parents=True, exist_ok=True)
    (addons.home() / "finish.pending").write_text("starting")
    with pytest.raises(Refused, match="still finishing"):
        addons._reinstall([], save=True, then=[], root=proj, done="x")


def test_start_writes_its_files_in_orchs_home_and_marks_pending(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(winfinish, "_popen", lambda argv, **k: calls.append(argv) or 4242)
    monkeypatch.setattr(winfinish.sys, "_base_executable", "/base/python", raising=False)
    log = winfinish.start(tmp_path, ["uv", "tool"], [["update", "--project-only"]], tmp_path, "done")
    assert log == tmp_path / "finish.log"
    assert (tmp_path / "finish.pending").read_text() == "4242"  # the finisher's pid
    assert calls[0][:2] == ["/base/python", "-I"] and calls[0][2] == str(tmp_path / "finish" / "finish.py")
    job = json.loads((tmp_path / "finish" / "job.json").read_text())
    assert job["updating"] == str(winfinish.marker_path(tmp_path))
    assert job["then"][0]["argv"][1:] == ["-I", "-P", "-m", "orch", "update", "--project-only"]


def test_start_refuses_without_an_outside_python(tmp_path, monkeypatch):
    monkeypatch.setattr(winfinish.sys, "prefix", str(tmp_path / "tool-env"))
    monkeypatch.setattr(
        winfinish.sys,
        "_base_executable",
        str(tmp_path / "tool-env" / "Scripts" / "python.exe"),
        raising=False,
    )
    with pytest.raises(RuntimeError):
        winfinish.start(tmp_path, ["uv"], [], tmp_path, "done")


def test_windows_hands_the_reinstall_to_the_finisher(proj, monkeypatch, uv_calls, capsys):
    """On Windows orch must not run uv on its own folder (it broke itself: 'No module named orch')."""
    started = []
    monkeypatch.setattr(winfinish, "needed", lambda: True)
    monkeypatch.setattr(addons, "_which_uv", lambda: "uv.exe")
    monkeypatch.setattr(
        winfinish,
        "start",
        lambda home, uv, then, cwd, done, reg=None: started.append((uv, then, reg)) or home,
    )
    reexecs = []
    monkeypatch.setattr(addons, "reexec", lambda a: reexecs.append(a))
    entries = [{"name": "dashboard", "source": "built-in", "version": "0.0.0"}]
    assert (
        addons._reinstall(entries, save=True, then=[["update", "--project-only"]], root=proj, done="x")
        is False
    )
    assert not uv_calls and not reexecs and not addons.registry_path().exists()
    (uv, then, reg) = started[0]
    assert uv[0] == "uv.exe" and uv[1:4] == ["tool", "install", "--reinstall"]
    assert then == [["update", "--project-only"]]
    assert json.loads(reg[1])[0]["name"] == "dashboard"
    assert "finishes in the background" in capsys.readouterr().out


def test_other_systems_reinstall_at_once(proj, monkeypatch, uv_calls):
    monkeypatch.setattr(winfinish, "needed", lambda: False)
    reexecs = []
    monkeypatch.setattr(addons, "reexec", lambda a: reexecs.append(a))
    entries = [{"name": "dashboard", "source": "built-in", "version": "0.0.0"}]
    assert addons._reinstall(entries, save=True, then=[["update", "--project-only"]], root=proj, done="x")
    assert uv_calls and reexecs == [["update", "--project-only"]]
    assert addons.registry() == entries


def test_a_dead_finisher_does_not_block(tmp_path):
    """It died with the SSH session that started it: its mark must not block the next install."""
    import subprocess as sp

    p = sp.Popen([sys.executable, "-c", "pass"])
    p.wait()
    (tmp_path / "finish.pending").write_text(str(p.pid))
    assert winfinish.pending(tmp_path) is False
    (tmp_path / "finish.pending").write_text(str(__import__("os").getpid()))  # alive
    assert winfinish.pending(tmp_path) is True
    (tmp_path / "finish.pending").write_text("starting")
    assert winfinish.pending(tmp_path) is True


def test_start_falls_back_when_breaking_away_is_not_allowed(tmp_path, monkeypatch):
    seen = []

    def popen(argv, creationflags=0, **kw):
        seen.append(creationflags)
        if creationflags & 0x01000000:
            raise PermissionError("not allowed")
        return 77

    monkeypatch.setattr(winfinish, "_popen", popen)
    monkeypatch.setattr(winfinish.sys, "_base_executable", "/base/python", raising=False)
    winfinish.start(tmp_path, ["uv"], [], tmp_path, "done")
    assert seen[0] & 0x01000000 and not seen[1] & 0x01000000
    assert (tmp_path / "finish.pending").read_text() == "77"


def test_only_one_start_gets_the_mark(tmp_path, monkeypatch):
    """Two orch commands at the same moment: the second one is refused, never a second job."""
    monkeypatch.setattr(winfinish, "_popen", lambda argv, **k: __import__("os").getpid())  # alive
    monkeypatch.setattr(winfinish.sys, "_base_executable", "/base/python", raising=False)
    winfinish.start(tmp_path, ["uv"], [], tmp_path, "done")
    with pytest.raises(winfinish.Busy):
        winfinish.start(tmp_path, ["uv"], [], tmp_path, "done")


def test_a_dead_mark_is_taken_over(tmp_path, monkeypatch):
    import subprocess as sp

    p = sp.Popen([sys.executable, "-c", "pass"])
    p.wait()
    (tmp_path / "finish.pending").write_text(str(p.pid))
    monkeypatch.setattr(winfinish, "_popen", lambda argv, **k: 99)
    monkeypatch.setattr(winfinish.sys, "_base_executable", "/base/python", raising=False)
    winfinish.start(tmp_path, ["uv"], [], tmp_path, "done")
    assert (tmp_path / "finish.pending").read_text() == "99"


def test_any_start_failure_frees_the_mark(tmp_path, monkeypatch):
    def boom(argv, **kw):
        raise ValueError("bad argument")

    monkeypatch.setattr(winfinish, "_popen", boom)
    monkeypatch.setattr(winfinish.sys, "_base_executable", "/base/python", raising=False)
    with pytest.raises(RuntimeError):
        winfinish.start(tmp_path, ["uv"], [], tmp_path, "done")
    assert not (tmp_path / "finish.pending").exists()


def _windows_with_one_finisher(monkeypatch):
    started = []
    monkeypatch.setattr(winfinish, "needed", lambda: True)
    monkeypatch.setattr(addons, "_which_uv", lambda: "uv.exe")
    monkeypatch.setattr(addons, "_reinstall_plan", lambda: None)
    monkeypatch.setattr(addons, "_reinstall_anywhere", lambda: True)

    def start(home, uv, then, cwd, done, reg=None, extra=None):
        # like the real one: a second job is refused while the first is pending
        if started:
            raise winfinish.Busy("an add-on install or update is still finishing in the background")
        started.append((uv, then, reg, done))
        return home

    monkeypatch.setattr(winfinish, "start", start)
    return started


def test_init_recommended_hands_all_addons_to_ONE_finisher(proj, monkeypatch, uv_calls):
    """I11b: init --recommended started one finisher per add-on; the second was refused ('still finishing')
    and every retry only got one more add-on."""
    from orch import init

    started = _windows_with_one_finisher(monkeypatch)
    rows = {
        n: {"name": n, "version": "0.1.0", "description": "d", "background": False}
        for n in ("automation", "dashboard", "focus")
    }
    monkeypatch.setattr(addons, "listing", lambda root: [])
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: rows)
    monkeypatch.setattr(addons, "discover", lambda: {})
    monkeypatch.setattr(addons, "_is_local", lambda r: False)
    monkeypatch.setattr(addons, "preview_builtin", lambda n: rows[n])
    monkeypatch.setattr(addons, "consent_text", lambda m, x: m["name"])
    assert init.recommended(proj, yes=True) == ["automation", "dashboard", "focus"]
    assert len(started) == 1
    uv, then, reg, done = started[0]
    assert [e["name"] for e in json.loads(reg[1])] == ["automation", "dashboard", "focus"]
    assert then == [["addon", "add", n, "--project-only"] for n in ("automation", "dashboard", "focus")]
    assert "automation, dashboard, focus" in done


def _entry(name):
    return {"name": name, "source": "built-in", "version": "1"}


def _collect(root, name):
    """What add() does for a new add-on inside a batch."""
    addons._batch_for(root).items.append((_entry(name), [["addon", "add", name, "--project-only"]]))


def test_batch_install_installs_nothing_when_one_add_fails(proj, monkeypatch):
    started = _windows_with_one_finisher(monkeypatch)
    with pytest.raises(Refused, match="boom"), addons.batch_install(proj):
        _collect(proj, "automation")
        raise Refused("boom")
    assert started == [] and addons._BATCH.get() is None
    assert addons.consented(proj, "automation") is False


def test_batch_install_on_other_systems_is_one_uv_run(proj, monkeypatch, uv_calls):
    monkeypatch.setattr(winfinish, "needed", lambda: False)
    reexecs = []
    monkeypatch.setattr(addons, "reexec", lambda a: reexecs.append(a))
    monkeypatch.setattr(addons, "record_consent", lambda *a, **k: None)
    with addons.batch_install(proj):
        _collect(proj, "automation")
        _collect(proj, "dashboard")
    assert len(uv_calls) == 1 and len(reexecs) == 2
    assert [e["name"] for e in addons.registry()] == ["automation", "dashboard"]


def test_a_refused_batch_leaves_no_consent(proj, monkeypatch):
    """A finisher is still running: refused before anything is confirmed or recorded (M1)."""
    _windows_with_one_finisher(monkeypatch)
    addons.home().mkdir(parents=True, exist_ok=True)
    (addons.home() / "finish.pending").write_text("starting")
    with pytest.raises(Refused, match="still finishing"), addons.batch_install(proj):
        raise AssertionError("the body must not run")
    # and a refusal inside _reinstall drops the consents the batch wrote
    (addons.home() / "finish.pending").unlink()
    monkeypatch.setattr(addons, "_which_uv", lambda: None)
    with pytest.raises(Refused, match="uv is not installed"), addons.batch_install(proj):
        _collect(proj, "automation")
    assert addons.consented(proj, "automation") is False


def test_partial_failure_undoes_only_this_batchs_items_and_says_so(proj, monkeypatch, uv_calls):
    """POSIX: the project step of the 2nd add-on fails after the 1st one is on (H1). A pre-existing
    active add-on is never touched (L1)."""
    from orch import init

    monkeypatch.setattr(winfinish, "needed", lambda: False)
    on = {"focus": True}  # was on before the batch
    removed = []
    monkeypatch.setattr(addons, "active", lambda root: {k: {} for k, v in on.items() if v})
    monkeypatch.setattr(addons, "remove", lambda root, n, purge=False: removed.append(n) or on.pop(n))
    monkeypatch.setattr(addons, "record_consent", lambda *a, **k: None)
    dropped = []
    monkeypatch.setattr(addons, "drop_consent", lambda root, n: dropped.append(n))

    def reexec(args):
        if args[2] == "dashboard":
            raise Refused("The project step failed (see above).")
        on[args[2]] = True

    monkeypatch.setattr(addons, "reexec", reexec)
    monkeypatch.setattr(addons, "listing", lambda root: [])
    rows = {
        n: {"name": n, "version": "1", "description": "d", "background": False}
        for n in ("automation", "dashboard")
    }
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: rows)
    monkeypatch.setattr(addons, "discover", lambda: {})
    monkeypatch.setattr(addons, "consent_text", lambda m, x: m["name"])

    def add(root, n, yes=False):
        addons._batch_for(root).items.append((_entry(n), [["addon", "add", n, "--project-only"]]))

    monkeypatch.setattr(addons, "add", add)
    with pytest.raises(Refused) as e:
        init.recommended(proj, yes=True)
    assert removed == ["automation"] and "focus" in on  # only this batch's, focus stays on
    assert sorted(dropped) == ["automation", "dashboard"]
    assert "Turned off again: automation" in str(e.value) and "Nothing was changed" not in str(e.value)


def test_a_failed_batch_with_nothing_on_says_nothing_was_changed(proj, monkeypatch):
    from orch import init

    _windows_with_one_finisher(monkeypatch)
    monkeypatch.setattr(addons, "_which_uv", lambda: None)
    rows = {"automation": {"name": "automation", "version": "1", "description": "d", "background": False}}
    monkeypatch.setattr(addons, "listing", lambda root: [])
    monkeypatch.setattr(addons, "shipped_recommended", lambda fetch=True: rows)
    monkeypatch.setattr(addons, "discover", lambda: {})
    monkeypatch.setattr(addons, "consent_text", lambda m, x: m["name"])
    monkeypatch.setattr(addons, "add", lambda root, n, yes=False: _collect(root, n))
    with pytest.raises(Refused, match="Nothing was changed"):
        init.recommended(proj, yes=True)


def test_a_concurrent_caller_is_not_collected(proj, tmp_path):
    """Another thread's add() (e.g. a dashboard hand-off) never joins a running batch (M2); another folder
    does not either."""
    import threading

    seen = {}
    with addons.batch_install(proj):
        t = threading.Thread(target=lambda: seen.update(thread=addons._batch_for(proj)))
        t.start()
        t.join()
        seen["other"] = addons._batch_for(tmp_path / "elsewhere")
        seen["own"] = addons._batch_for(proj)
    assert seen["thread"] is None and seen["other"] is None and seen["own"] is not None


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("crash", [False, True])
def test_failed_project_step_restores_registry(tmp_path, existing, crash):
    path = tmp_path / "addons.json"
    before = b'[ {"name": "automation"} ]\n'
    if existing:
        path.write_bytes(before)
    job = _job(tmp_path, then_code="import sys; sys.exit(2)")
    if crash:
        job["then"][0]["argv"] = [str(tmp_path / "missing-executable")]
    assert _run_finisher(tmp_path, job).returncode == 1
    assert path.read_bytes() == before if existing else not path.exists()
    assert not (tmp_path / "finish.pending").exists()


@pytest.mark.parametrize("failure", [None, "uv", "then"])
def test_a_failed_finisher_drops_the_consents_of_its_job(tmp_path, failure):
    """#437: init --recommended on Windows recorded consents for all its add-ons before the finisher ran;
    a failed finisher drops exactly those (other workspaces and add-ons keep theirs)."""
    cpath = tmp_path / "consent.json"
    keep = [{"workspace_id": "w1", "name": "focus"}, {"workspace_id": "w2", "name": "dashboard"}]
    cpath.write_text(json.dumps([*keep, {"workspace_id": "w1", "name": "dashboard"}]))
    job = _job(
        tmp_path,
        uv_code="import sys; sys.exit(3)" if failure == "uv" else "pass",
        then_code="import sys; sys.exit(2)" if failure == "then" else "pass",
    )
    job["consents"] = [str(cpath), "w1", ["automation", "dashboard"]]
    assert _run_finisher(tmp_path, job).returncode == (1 if failure else 0)
    left = json.loads(cpath.read_text())
    assert left == keep if failure else len(left) == 3


def test_windows_batch_hands_its_new_consents_to_the_finisher(proj, monkeypatch):
    jobs = []
    monkeypatch.setattr(winfinish, "needed", lambda: True)
    monkeypatch.setattr(addons, "_which_uv", lambda: "uv.exe")
    monkeypatch.setattr(addons, "_reinstall_plan", lambda: None)
    monkeypatch.setattr(addons, "_reinstall_anywhere", lambda: True)
    monkeypatch.setattr(
        winfinish, "start", lambda home, uv, then, cwd, done, reg=None, extra=None: jobs.append(extra) or home
    )
    monkeypatch.setattr(addons, "active", lambda root: {"focus": {}})  # on before: its consent stays
    with addons.batch_install(proj):
        for n in ("automation", "dashboard", "focus"):
            _collect(proj, n)
    wid = addons.workspace_id(proj)
    assert jobs == [
        {
            "services": [str(proj.resolve())],  # the added add-ons start after the finisher (#705)
            "consents": [str(addons.consent_path()), wid, ["automation", "dashboard"]],
        }
    ]


@pytest.mark.parametrize("failure", ["ok", "exit", "exception"])
def test_updating_marker_covers_reinstall_and_followup(tmp_path, failure):
    mark = winfinish.marker_path(tmp_path)
    check = f"from pathlib import Path; assert Path({str(mark)!r}).read_text().isdigit(); "
    job = _job(
        tmp_path,
        uv_code=check + ("raise SystemExit(2)" if failure == "exit" else "pass"),
        then_code=check + "pass",
    )
    if failure == "exception":
        job["uv"] = [str(tmp_path / "missing-uv")]
    assert _run_finisher(tmp_path, job).returncode == (0 if failure == "ok" else 1)
    assert not mark.exists()
    assert f"RESULT {'ok' if failure == 'ok' else 'fail'}:" in winfinish.log_path(tmp_path).read_text()


def test_finisher_logs_each_step_with_its_time(tmp_path):
    """ORCH-1794: finish.log had no line for 6 minutes. Now a line per step (and its time), and the step file
    the entry guard reads exists while a step runs and is gone after."""
    step = winfinish.step_path(tmp_path)
    show = f"import json; from pathlib import Path; print('seen', Path({str(step)!r}).read_text())"
    uv = show.replace("print('seen', ", "assert json.loads(") + '["n"] == 1'
    assert _run_finisher(tmp_path, _job(tmp_path, uv_code=uv, then_code=show)).returncode == 0
    log = winfinish.log_path(tmp_path).read_text()
    assert "step 1 of 2: replacing orch" in log and "step 1 of 2 done (" in log
    assert "step 2 of 2: running orch" in log and "step 2 of 2 done (" in log
    assert '"n": 2, "of": 2' in log  # uv (asserted above) and the next step saw their step
    assert log.index("step 2 of 2 done") < log.index("RESULT ok:")
    assert not step.exists()


# ---- services: the finisher stops them first and starts them again (also after a failure)


def _with_services(tmp_path, **kw):
    """A job whose `orch` is a fake python (a shell script) that records `stop`/`start` and its folder."""
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "fakepy"
    fake.write_text(f'#!/bin/sh\necho "$5 $(basename "$PWD")" >> {calls}\n', encoding="utf-8")
    fake.chmod(0o755)
    ws = tmp_path / "ws"
    ws.mkdir()
    job = _job(tmp_path, **kw)
    job.update({"py": str(fake), "services": [str(ws)], "stop_delay": 0})
    return job, calls


@pytest.mark.skipif(sys.platform == "win32", reason="the fake orch is a shell script")
def test_finisher_stops_the_services_then_starts_them_again(tmp_path):
    job, calls = _with_services(tmp_path)
    assert _run_finisher(tmp_path, job).returncode == 0
    assert calls.read_text().split() == ["stop", "ws", "start", "ws"]
    log = (tmp_path / "finish.log").read_text().splitlines()
    assert "RESULT ok:" in log[-1]  # the result comes after the services are back
    assert any("started the services" in x for x in log)
    assert any("step 1 of 4: stopping" in x for x in log) and any("step 4 of 4: starting" in x for x in log)


@pytest.mark.skipif(sys.platform == "win32", reason="the fake orch is a shell script")
def test_started_the_services_line_keeps_an_umlaut_path_for_windows_readers(tmp_path):
    """ORCH-3630: the R78 walk read 'Test W\u00c3\u00b6rkspace' in finish.log. The finisher writes UTF-8;
    a log with no BOM is read as cp1252 by Windows PowerShell 5.1. A new log starts with one BOM, so it
    reads as typed."""
    job, calls = _with_services(tmp_path)
    ws = tmp_path / "Test W\u00f6rkspace"
    ws.mkdir()
    job["services"] = [str(ws)]
    assert _run_finisher(tmp_path, job).returncode == 0
    folder = ["Test", "W\u00f6rkspace"]
    assert calls.read_text(encoding="utf-8").split() == ["stop", *folder, "start", *folder]
    raw = winfinish.log_path(tmp_path).read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\xef\xbb\xbf") == 1  # one BOM, at the start only
    line = f"started the services in {ws} again"
    assert line.encode("utf-8") in raw  # the path as typed, not read back as cp1252 and written again
    assert any(x.endswith(line) for x in raw.decode("utf-8-sig").splitlines())  # what PowerShell 5.1 shows
    assert "\u00c3" not in raw.decode("utf-8-sig")
    # a second run appends to the log: no second BOM in the middle
    (tmp_path / "tool-env").mkdir(exist_ok=True)
    assert _run_finisher(tmp_path, job).returncode == 0
    assert winfinish.log_path(tmp_path).read_bytes().count(b"\xef\xbb\xbf") == 1
    assert winfinish.result_ok_since(tmp_path, 0)


@pytest.mark.skipif(sys.platform == "win32", reason="the fake orch is a shell script")
def test_failed_reinstall_still_gets_the_services_back(tmp_path):
    job, calls = _with_services(tmp_path, uv_code="import sys; sys.exit(3)")
    assert _run_finisher(tmp_path, job).returncode == 1
    assert calls.read_text().split() == ["stop", "ws", "start", "ws"]
    assert (tmp_path / "finish.log").read_text().splitlines()[-1].count("RESULT fail:") == 1


@pytest.mark.skipif(sys.platform == "win32", reason="the fake orch is a shell script")
def test_no_services_means_no_orch_calls(tmp_path):
    job, calls = _with_services(tmp_path)
    job["services"] = []
    assert _run_finisher(tmp_path, job).returncode == 0
    assert not calls.exists()


def test_start_hands_the_services_to_the_finisher(tmp_path, monkeypatch):
    monkeypatch.setattr(winfinish, "_popen", lambda argv, **kw: 4242)
    base = tmp_path / "base" / "python.exe"
    monkeypatch.setattr(winfinish.sys, "_base_executable", str(base), raising=False)
    winfinish.start(tmp_path, ["uv"], [], tmp_path, "done", extra={"services": [str(tmp_path / "w")]})
    job = json.loads((tmp_path / "finish" / "job.json").read_text())
    assert job["services"] == [str(tmp_path / "w")]
    assert job["py"].endswith("python.exe")


def test_reinstall_collects_the_running_services(proj, monkeypatch):
    from orch import services

    started = _windows_with_one_finisher(monkeypatch)
    extras = []
    monkeypatch.setattr(
        winfinish,
        "start",
        lambda home, uv, then, cwd, done, reg=None, extra=None: extras.append(extra) or home,
    )
    monkeypatch.setattr(
        services, "running", lambda: [{"workspace": str(proj), "addon": "dashboard", "pid": 5}]
    )
    monkeypatch.setattr(services, "pid_alive", lambda pid: True)
    addons._reinstall(
        [{"name": "dashboard", "source": "built-in", "version": "0.0.0"}],
        save=False,
        then=[],
        root=proj,
        done="x",
    )
    assert extras == [{"services": [str(proj.resolve())]}] and not started


def test_reinstall_starts_the_workspace_of_a_just_added_addon(proj, monkeypatch):
    """#705: Windows starts a newly added background add-on like Mac/Linux: the finisher gets the workspace
    even when nothing ran there before."""
    from orch import services

    _windows_with_one_finisher(monkeypatch)
    extras = []
    monkeypatch.setattr(
        winfinish,
        "start",
        lambda home, uv, then, cwd, done, reg=None, extra=None: extras.append(extra) or home,
    )
    monkeypatch.setattr(services, "running", lambda **_: [])
    addons._reinstall(
        [{"name": "factory", "source": "built-in", "version": "0.0.0"}],
        save=False,
        then=[],
        root=proj,
        done="x",
        start=["factory"],
    )
    assert extras and extras[0]["services"] == [str(proj.resolve())]


@pytest.mark.parametrize(
    "line, expect",
    [
        ("RESULT fail: still in use after 120s: C:\\x\\orch-workspace. Nothing", "still running"),
        ("RESULT fail: the reinstall failed. Run it again: orch update", "reinstall failed"),
        ("RESULT fail: Traceback (most recent call last)", "failed"),
    ],
)
def test_update_status_reports_the_failure_in_plain_words(tmp_path, line, expect):
    winfinish.log_path(tmp_path).write_text("old\n" + line + "\n", encoding="utf-8")
    assert expect in winfinish.fail_reason_since(tmp_path, 4)
    assert "C:" not in winfinish.fail_reason_since(tmp_path, 4)
    assert "Run" in winfinish.fail_reason_since(tmp_path, -1)


def test_start_runs_the_finisher_with_a_hidden_console_not_detached(tmp_path, monkeypatch):
    """DETACHED_PROCESS (no console) made uv and orch open an empty console window each."""
    seen = []
    monkeypatch.setattr(
        winfinish, "_popen", lambda argv, creationflags=0, **kw: seen.append(creationflags) or 5
    )
    monkeypatch.setattr(winfinish.sys, "_base_executable", "/base/python", raising=False)
    winfinish.start(tmp_path, ["uv"], [], tmp_path, "done")
    assert seen[0] & 0x08000000 and not seen[0] & 0x00000008
    assert "creationflags=NO_WINDOW" in winfinish.FINISHER


def test_failure_shows_the_last_log_line_on_screen(tmp_path):
    winfinish.log_path(tmp_path).write_text(
        "RESULT fail: Traceback (most recent call last)\n  File x\n"
        "PermissionError: [WinError 5] C:\\Users\\a\\b\n",
        encoding="utf-8",
    )
    why = winfinish.fail_reason_since(tmp_path, 0)
    assert "PermissionError" in why and "C:" not in why


# ---- ORCH-1794: the "orch is updating" page on the dashboard's address while the services are off


def _free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url):
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read()


@pytest.mark.skipif(sys.platform == "win32", reason="the fake orch is a shell script")
@pytest.mark.parametrize("failure", [False, True])
def test_finisher_serves_the_updating_page_while_the_services_are_off(tmp_path, failure):
    import socket
    import threading

    port = _free_port()
    seen = tmp_path / "seen.json"
    probe = (
        "import json, urllib.request, urllib.error\n"
        "def get(p):\n"
        "    try:\n"
        f"        r = urllib.request.urlopen('http://127.0.0.1:{port}' + p, timeout=2)\n"
        "    except urllib.error.HTTPError as e:\n"
        "        r = e\n"
        "    return [r.status if hasattr(r, 'status') else r.code, r.read().decode()]\n"
        "paths = ('/', '/ticket/x', '/orch-updating/state', '/orch-updating/widgets.css')\n"
        "out = {p: get(p) for p in paths}\n"
        f"open({str(seen)!r}, 'w').write(json.dumps(out))\n"
    ) + ("raise SystemExit(3)\n" if failure else "")
    job, _calls = _with_services(tmp_path, uv_code=probe)
    job["page"] = winfinish._copy_page(tmp_path / "page", [["127.0.0.1", port]])
    job["page_linger"] = 1.2
    states, done = [], threading.Event()

    def poll():  # what an open page sees, up to the moment the dashboard starts again
        while not done.is_set():
            try:
                states.append(json.loads(_get(f"http://127.0.0.1:{port}/orch-updating/state")[2]))
            except OSError:
                pass
            done.wait(0.1)

    t = threading.Thread(target=poll)
    t.start()
    try:
        assert _run_finisher(tmp_path, job).returncode == (1 if failure else 0)
    finally:
        done.set()
        t.join()
    out = json.loads(seen.read_text())
    assert out["/"][0] == out["/ticket/x"][0] == 503 and "orch is updating" in out["/"][1]
    css = out["/orch-updating/widgets.css"]
    assert css[0] == 200 and ".run-steps" in css[1]
    st = json.loads(out["/orch-updating/state"][1])
    assert st["orch_updating"] is True and st["n"] == 2 and st["result"] is None
    assert st["names"] == [
        "Stopping the dashboard",
        "Getting the new orch",
        "Updating this workspace",
        "Starting the dashboard again",
    ]
    assert len(st["took"]) == 1 and isinstance(st["took"][0], float)  # step 1 is done, with its time
    end = states[-1]
    assert end["result"] == ("fail" if failure else "ok") and end["n"] == 4
    assert end["bad"] == (2 if failure else None)
    with socket.socket() as s:  # the page let the port go (bound as the dashboard does: reuse on POSIX)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen()
    log = (tmp_path / "finish.log").read_text()
    assert f"the updating page is on port {port}" in log
    took = tmp_path / "took.json"
    assert took.exists() != failure  # the step times are kept for next time only after an update that worked
    if not failure:
        assert set(json.loads(took.read_text())) == set(st["names"])


@pytest.mark.skipif(sys.platform == "win32", reason="the fake orch is a shell script")
def test_a_failed_update_with_new_consents_keeps_the_step_names_on_the_page(tmp_path):
    """Dropping the job's consents after a failure reused the name `names`, which is the page's list of step
    names: the last state an open page read ("Starting the dashboard again", how it ended) then listed the
    add-on names as its steps."""
    import threading

    port = _free_port()
    cpath = tmp_path / "consent.json"
    cpath.write_text(json.dumps([{"workspace_id": "w1", "name": "automation"}]))
    job, _calls = _with_services(tmp_path, uv_code="raise SystemExit(3)")
    job["consents"] = [str(cpath), "w1", ["automation", "dashboard"]]
    job["page"] = winfinish._copy_page(tmp_path / "page", [["127.0.0.1", port]])
    job["page_linger"] = 1.2
    states, done = [], threading.Event()

    def poll():
        while not done.is_set():
            try:
                states.append(json.loads(_get(f"http://127.0.0.1:{port}/orch-updating/state")[2]))
            except (OSError, ValueError):
                pass
            done.wait(0.1)

    t = threading.Thread(target=poll)
    t.start()
    try:
        assert _run_finisher(tmp_path, job).returncode == 1
    finally:
        done.set()
        t.join()
    assert json.loads(cpath.read_text()) == []  # the consents were dropped as before
    end = states[-1]
    assert end["result"] == "fail" and end["n"] == 4
    assert end["names"] == [
        "Stopping the dashboard",
        "Getting the new orch",
        "Updating this workspace",
        "Starting the dashboard again",
    ]


def test_start_copies_the_page_next_to_the_finisher(tmp_path, monkeypatch):
    monkeypatch.setattr(winfinish, "_popen", lambda argv, **kw: 4242)
    base = str(tmp_path / "base" / "python.exe")
    monkeypatch.setattr(winfinish.sys, "_base_executable", base, raising=False)
    extra = {"services": [str(tmp_path)], "page": [["127.0.0.1", 8791]]}
    winfinish.start(tmp_path, ["uv"], [["addon", "add", "files"], ["update"]], tmp_path, "done", extra=extra)
    job = json.loads((tmp_path / "finish" / "job.json").read_text())
    page = tmp_path / "finish" / "page"
    assert job["page"] == {"dir": str(page), "at": [["127.0.0.1", 8791]]}
    assert sorted(p.name for p in page.iterdir()) == sorted(winfinish.PAGE_FILES)
    assert [c["name"] for c in job["then"]] == ["Turning on files", "Updating this workspace"]
    (tmp_path / "b").mkdir()
    winfinish.start(tmp_path / "b", ["uv"], [], tmp_path, "done")
    assert json.loads((tmp_path / "b" / "finish" / "job.json").read_text())["page"] is None  # no dashboard


def test_reinstall_hands_the_dashboard_addresses_to_the_finisher(proj, monkeypatch):
    from orch import services

    _windows_with_one_finisher(monkeypatch)
    extras = []
    monkeypatch.setattr(
        winfinish,
        "start",
        lambda home, uv, then, cwd, done, reg=None, extra=None: extras.append(extra) or home,
    )
    ws = str(proj.resolve())
    monkeypatch.setattr(
        services,
        "running",
        lambda: [{"workspace": ws, "addon": "dashboard", "pid": 5, "url": "http://127.0.0.1:8791/"}],
    )
    monkeypatch.setattr(services, "pid_alive", lambda pid: True)
    monkeypatch.setattr(addons, "_registered_workspaces", lambda root: {proj.resolve()})
    cfg = proj / ".orch" / "config.toml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(
        '[dashboard]\nlisten = "0.0.0.0"\nlisten_port = 8800\nlisten_all = true\n', encoding="utf-8"
    )
    addons._reinstall(
        [{"name": "dashboard", "source": "built-in", "version": "0.0.0"}],
        save=False,
        then=[],
        root=proj,
        done="x",
    )
    assert extras[0]["page"] == [["127.0.0.1", 8791], ["0.0.0.0", 8800]]
    # ORCH-4310: an older default of all addresses (no listen_all) never makes the finisher listen on all;
    # ORCH-4391: its port on 127.0.0.1 (where a gateway on this computer reaches it) still shows the page
    cfg.write_text('[dashboard]\nlisten = "0.0.0.0"\nlisten_port = 8800\n', encoding="utf-8")
    assert addons._dashboard_addresses([ws]) == [["127.0.0.1", 8791], ["127.0.0.1", 8800]]


_SPAWN_STRAY = (
    "import subprocess,sys;"
    "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(300)'],"
    "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);print(p.pid)"
)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX simulates the held folder with a pid")
def test_finisher_stops_a_program_that_outlived_its_caller_and_goes_on(tmp_path):
    """ORCH-2927: an orphaned probe holds the tool folder; the finisher stops it instead of giving up."""
    out = subprocess.run(
        [sys.executable, "-c", _SPAWN_STRAY],
        capture_output=True,
        text=True,
        check=True,
    )
    pid = int(out.stdout.strip())  # not a child of this test: it is reaped by init when stopped
    job = _job(tmp_path)
    job["wait"] = 20
    job["grace"] = 0
    job["test_held"] = job["free"]
    job["test_held_by"] = pid
    try:
        assert _run_finisher(tmp_path, job).returncode == 0
    finally:
        with contextlib.suppress(OSError):
            os.kill(pid, 9)
    log = (tmp_path / "finish.log").read_text()
    assert "still runs from orch's folder" in log
    assert "RESULT ok" in log


def test_holder_that_cannot_be_stopped_still_fails_after_the_wait(tmp_path):
    job = _job(tmp_path)
    job["wait"] = 1
    job["grace"] = 0
    job["test_held"] = job["free"]
    if sys.platform != "win32":
        assert _run_finisher(tmp_path, job).returncode == 1
        assert "still in use after 1s" in (tmp_path / "finish.log").read_text()


def test_start_names_the_stand_in_inside_orchs_own_tool_folder(tmp_path):
    """ORCH-4096: the stand-in goes into this tool folder's site-packages, where the console script imports
    orch_entry from; never into another Python's packages."""
    from pathlib import Path

    s = winfinish._stand_in(Path(sys.prefix))
    assert s and s["path"].endswith("orch_entry.py") and "def main():" in s["source"]
    assert Path(s["path"]).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert winfinish._stand_in(tmp_path) is None


def test_uv_has_longer_than_it_gives_compiling(tmp_path, monkeypatch):
    # ORCH-6783: uv was ended after 480 s while its compiling alone was given 600 s
    monkeypatch.delenv("UV_COMPILE_BYTECODE_TIMEOUT", raising=False)
    said = tmp_path / "limit.txt"
    code = f"import os; open({str(said)!r}, 'w').write(os.environ['UV_COMPILE_BYTECODE_TIMEOUT'])"
    assert _run_finisher(tmp_path, _job(tmp_path, uv_code=code)).returncode == 0
    assert winfinish.UV_TIMEOUT >= int(said.read_text()) + 300  # and time to download and install


def test_the_marks_stay_fresh_while_uv_runs(tmp_path):
    # ORCH-6783: with uv allowed longer than a mark lives, a second install must not start meanwhile
    job = _job(tmp_path)
    marks = [job["pending"], job["updating"]]
    said = tmp_path / "ages.json"
    job["uv"] = [
        sys.executable,
        "-c",
        "import json, os, time\n"
        f"marks = {marks!r}\n"
        "for m in marks: os.utime(m, (0, 0))\n"
        "time.sleep(1.5)\n"
        f"json.dump([time.time() - os.stat(m).st_mtime for m in marks], open({str(said)!r}, 'w'))\n",
    ]
    job["beat"] = 0.1
    (tmp_path / "finish.pending").write_text("1")
    assert _run_finisher(tmp_path, job).returncode == 0
    assert all(age < 60 for age in json.loads(said.read_text()))
