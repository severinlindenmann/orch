"""Add-ons and helper runs never depend on the terminal that started them (report r-1206-1524-t_n7ktu3,
ORCH-3317).

`orch start` from a cmux terminal passed cmux's whole environment to every add-on: cmux's `claude` wrapper
came first on PATH, so helper runs got cmux's hooks and tools, and quitting cmux ended every add-on."""

from __future__ import annotations

import json
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

import pytest

from orch import adapters, addons, cli, detach, launchenv, procs, runs, services
from orch.diag_checks import addon_terminal_env

posix = pytest.mark.skipif(os.name == "nt", reason="Windows keeps the caller's environment")


def _dir(p: Path) -> str:
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


def _prog(folder: Path, name: str = "claude") -> str:
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    f.write_text("#!/bin/sh\n")
    f.chmod(0o755)
    return str(f)


@pytest.fixture
def terminal_path(tmp_path):
    """A PATH as cmux hands it: its per-tab shim folder and its app folder first, then the person's
    folders."""
    shim = _dir(tmp_path / "state" / "cmux-cli-shims" / "surface-1")
    app = _dir(tmp_path / "Applications" / "cmux.app" / "Contents" / "Resources" / "bin")
    own = _dir(tmp_path / "own" / "bin")
    gone = str(tmp_path / "gone")
    return {
        "shim": shim,
        "app": app,
        "own": own,
        "gone": gone,
        "PATH": os.pathsep.join([shim, app, own, gone]),
    }


def test_a_terminal_folder_is_told_apart_from_the_persons():
    assert launchenv.terminal_dir("/Applications/cmux.app/Contents/Resources/bin")
    assert launchenv.terminal_dir("/Users/x/Library/Application Support/cmux/cmux-cli-shims/abc")
    assert launchenv.terminal_dir("/private/var/folders/q/T/cmux-cli-shims/abc")
    assert not launchenv.terminal_dir("/opt/homebrew/bin")
    assert not launchenv.terminal_dir("/Users/x/.local/share/mise/shims")  # a version manager is the person's
    assert not launchenv.terminal_dir("/Users/x/.local/bin")
    assert launchenv.terminal_dir("/Applications/Ghostty.app/Contents/MacOS")
    assert launchenv.terminal_dir("/Applications/iTerm.app/Contents/Resources/utilities")
    # other apps' tools and a person's folders that merely hold the word stay
    assert not launchenv.terminal_dir("/Applications/Visual Studio Code.app/Contents/Resources/app/bin")
    assert not launchenv.terminal_dir("/Applications/Python 3.13/IDLE.app/Contents/MacOS")
    assert not launchenv.terminal_dir("/home/cmux-user/.local/bin")


@posix
def test_an_addon_starts_without_the_terminal_whatever_terminal_ran_the_command(terminal_path, monkeypatch):
    monkeypatch.delenv("ORCH_HOME_STRICT")
    env = {
        "PATH": terminal_path["PATH"],
        "HOME": "/home/x",
        "LANG": "en_US.UTF-8",
        "LC_ALL": "C",
        "ORCH_SOMETHING": "1",
        "CMUX_SOCKET_PATH": "/tmp/cmux.sock",
        "CMUX_CLAUDE_WRAPPER_SHIM": "x",
        "TERM_PROGRAM": "ghostty",
        "ZDOTDIR": "/Applications/cmux.app/Contents/Resources/shell-integration",
        "AGENT_CONFIG_DIR": "/home/x/.agent-work",  # the person's own: a helper keeps its login and settings
        "HTTPS_PROXY": "http://proxy:3128",
    }
    out = launchenv.service_env(env, (terminal_path["own"],))
    assert {k for k in out if k != "PATH"} == {
        "HOME", "LANG", "LC_ALL", "ORCH_SOMETHING", "AGENT_CONFIG_DIR", "HTTPS_PROXY",
    }  # fmt: skip
    parts = out["PATH"].split(os.pathsep)
    assert parts[0] == terminal_path["own"]
    assert terminal_path["shim"] not in parts and terminal_path["app"] not in parts
    assert terminal_path["gone"] not in parts  # a folder that does not exist is left out
    assert parts.count(terminal_path["own"]) == 1
    assert "/usr/bin" in parts  # the system's folders are always there


@posix
def test_a_test_install_keeps_its_harness_but_never_the_terminal(terminal_path):
    env = {"PATH": terminal_path["PATH"], "PYTHONPATH": "/x", "CMUX_SOCKET_PATH": "s", "TERM_SESSION_ID": "t"}
    out = launchenv.service_env(env)  # ORCH_HOME_STRICT=1 in every test
    assert out["PYTHONPATH"] == "/x"
    assert "CMUX_SOCKET_PATH" not in out and "TERM_SESSION_ID" not in out
    assert out["PATH"].split(os.pathsep) == [terminal_path["own"], terminal_path["gone"]]


HELPER = {
    "ORCH_RUN": "r_1", "ORCH_TICKET": "t_1", "ORCH_AGENT": "claude", "ORCH_VIA": "cli", "CLAUDECODE": "1",
    "ORCH_HANDED_ENV": "SOME_KEY", "SOME_KEY": "x",
}  # fmt: skip


def test_an_addon_orch_starts_never_carries_the_helper_that_ran_the_command(tmp_path, monkeypatch):
    """ORCH-5363: an update a helper's ticket started left ORCH_TICKET in the automation's environment, so
    orch took its own background program for a helper and refused every start on a stored key."""
    seen = {}

    def run(argv, **kw):
        seen[argv[-2]] = kw["env"]
        return subprocess.CompletedProcess(argv, 0, '{"running": true}', "")

    monkeypatch.setattr(services.subprocess, "run", run)
    monkeypatch.setattr(services, "WINDOWS", False)  # the fake stands in for the call
    monkeypatch.setattr(services.detach, "run", lambda *a, **k: None)
    for k, v in {**HELPER, "HTTPS_PROXY": "http://proxy:3128"}.items():
        monkeypatch.setenv(k, v)
    for sub in ("start", "stop"):
        services._call(tmp_path, "automation", {"run": "x_addon"}, sub)
    assert not set(HELPER) & set(seen["start"])
    assert adapters.helper_mark(seen["start"]) is None
    assert seen["start"]["HTTPS_PROXY"] == "http://proxy:3128" and seen["start"]["ORCH_ADDON"] == "automation"
    assert seen["stop"]["ORCH_TICKET"] == "t_1"  # only the program that stays loses them


def test_an_addons_own_command_still_sees_the_helper(tmp_path, monkeypatch):
    """`orch services restart <id>` goes the same way as a start and refuses a helper by these names."""
    seen = {}

    def run(cmd, root, env, limit):
        seen.update(env)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(detach, "run", run)
    env = {"PATH": os.environ["PATH"], **HELPER}
    assert addons._start_detached(tmp_path, "services", ["x"], env) == 0
    assert {k for k in HELPER if k in seen} == set(HELPER) - {"SOME_KEY", "ORCH_HANDED_ENV"}  # no handed key


@pytest.mark.parametrize("given", [True, False])
def test_a_program_that_stays_carries_no_helper(tmp_path, monkeypatch, given):
    """ORCH-6761: `orch <add-on> start` from a helper keeps the names for the add-on's own check; the program
    it leaves running (procs.service_start, the one door) holds neither them nor the handed keys."""
    handed = {**HELPER, "ORCH_MCP_KEY": "x", "ORCH_RUN_TOKEN_FILE": "/x/token"}
    for k, v in {**handed, "HTTPS_PROXY": "http://proxy:3128"}.items():
        monkeypatch.setenv(k, v)
    env = {**os.environ, "ORCH_ROOT": str(tmp_path)} if given else None
    out = tmp_path / "env.json"
    code = "import json, os, sys; open(sys.argv[1], 'w').write(json.dumps(dict(os.environ)))"
    kw = {"env": env} if given else {}
    assert procs.service_start(tmp_path, [sys.executable, "-c", code, str(out)], **kw).wait(60) == 0
    seen = json.loads(out.read_text(encoding="utf-8"))
    assert not set(handed) & set(seen)
    assert adapters.helper_mark(seen) is None
    assert seen["HTTPS_PROXY"] == "http://proxy:3128"
    assert os.environ["ORCH_TICKET"] == "t_1"  # this command keeps its own


@posix
def test_the_addon_start_gets_no_terminal_variable_or_folder(terminal_path, tmp_path, monkeypatch):
    seen = {}

    def run(argv, **kw):
        seen[argv[-2]] = kw["env"]
        return subprocess.CompletedProcess(argv, 0, '{"running": true}', "")

    monkeypatch.setattr(services.subprocess, "run", run)
    monkeypatch.setattr(services, "WINDOWS", False)  # the fake stands in for the call
    monkeypatch.setenv("PATH", terminal_path["PATH"])
    monkeypatch.setenv("CMUX_SOCKET_PATH", "/tmp/cmux.sock")
    assert services._call(tmp_path, "automation", {"run": "x_addon"}, "start") == {"running": True}
    services._call(tmp_path, "automation", {"run": "x_addon"}, "stop")
    for sub in ("start", "stop"):
        env = seen[sub]
        assert "CMUX_SOCKET_PATH" not in env
        assert terminal_path["shim"] not in env["PATH"].split(os.pathsep)
        assert env["ORCH_ADDON"] == "automation"


def test_the_start_goes_through_the_service_manager_when_it_can(tmp_path, monkeypatch):
    calls = []

    def fake(argv, cwd, env, timeout):
        calls.append((argv[-2], cwd, timeout))
        return detach.Done(0, 'noise\n{"running": true, "pid": 5}\n', "")

    monkeypatch.setattr(detach, "run", fake)
    monkeypatch.setattr(services.subprocess, "run", lambda *a, **k: pytest.fail("started directly"))
    assert services._call(tmp_path, "files", {"run": "x_addon"}, "start") == {"running": True, "pid": 5}
    assert calls == [("start", tmp_path, services.START_LIMIT)]

    monkeypatch.setattr(detach, "run", lambda *a: detach.Done(1, "", "Refused: port in use\n"))
    assert services._call(tmp_path, "files", {"run": "x_addon"}, "start") == {"error": "port in use"}

    def slow(*a):
        raise detach.TimedOut

    monkeypatch.setattr(detach, "run", slow)
    assert (
        f"did not answer within {services.START_LIMIT} seconds"
        in services._call(tmp_path, "files", {"run": "x"}, "start")["error"]
    )


def test_the_service_manager_is_only_used_where_it_should(monkeypatch):
    assert not detach.wanted()  # a test install: started directly, as before
    monkeypatch.setenv(detach.MODE_ENV, "manager")
    assert detach.wanted() is (os.name != "nt")
    monkeypatch.delenv("ORCH_HOME_STRICT")
    monkeypatch.setenv(detach.MODE_ENV, "direct")
    assert not detach.wanted()
    monkeypatch.delenv(detach.MODE_ENV)
    assert detach.wanted() is (os.name != "nt")


@posix
def test_launchd_runs_the_start_once_and_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(detach, "_launchctl", lambda: "/bin/launchctl")
    monkeypatch.setattr(detach.tempfile, "mkdtemp", lambda prefix: _dir(tmp_path / "work"))
    seen = {}

    def tool(cmd):
        verb = cmd[1]
        seen.setdefault("verbs", []).append(verb)
        if verb == "bootstrap":
            job = plistlib.loads(Path(cmd[3]).read_bytes())
            seen["job"] = job
            Path(job["StandardOutPath"]).write_text('{"running": true}\n')
            Path(job["StandardErrorPath"]).write_text("")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if verb == "print":
            n = seen.setdefault("prints", 0)
            seen["prints"] = n + 1
            if n == 0:
                return subprocess.CompletedProcess(
                    cmd, 0, "\tstate = running\n\tlast exit code = (never exited)\n", ""
                )
            text = "\tstate = not running\n\t\tstate = active\n\tlast exit code = 0\n"
            return subprocess.CompletedProcess(cmd, 0, text, "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(detach, "_tool", tool)
    done = detach._launchd(["/py", "-m", "x", "start", "--json"], tmp_path, {"PATH": "/usr/bin"}, 5)
    assert done == detach.Done(0, '{"running": true}\n', "")
    job = seen["job"]
    assert job["KeepAlive"] is False and job["RunAtLoad"] is True and job["AbandonProcessGroup"] is True
    assert job["ProcessType"] == "Interactive"  # never the background band (ORCH-3569)
    assert job["EnvironmentVariables"] == {"PATH": "/usr/bin"}
    assert job["ProgramArguments"] == ["/py", "-m", "x", "start", "--json"]
    assert seen["verbs"][0] == "bootstrap" and seen["verbs"][-1] == "bootout"
    assert not (tmp_path / "work").exists()  # the job file (and its environment) is gone


@posix
def test_launchd_that_refuses_falls_back_and_a_slow_start_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(detach, "_launchctl", lambda: "/bin/launchctl")
    monkeypatch.setattr(detach.tempfile, "mkdtemp", lambda prefix: _dir(tmp_path / "w1"))
    monkeypatch.setattr(
        detach, "_tool", lambda cmd: subprocess.CompletedProcess(cmd, 5, "", "no gui session")
    )
    assert detach._launchd(["/py"], tmp_path, {}, 5) is None
    assert not (tmp_path / "w1").exists()

    verbs = []

    def running(cmd):
        verbs.append(cmd[1])
        return subprocess.CompletedProcess(cmd, 0, "\tstate = running\n", "")

    monkeypatch.setattr(detach.tempfile, "mkdtemp", lambda prefix: _dir(tmp_path / "w2"))
    monkeypatch.setattr(detach, "_tool", running)
    with pytest.raises(detach.TimedOut):
        detach._launchd(["/py"], tmp_path, {}, 0.3)
    assert verbs[-1] == "bootout"


def test_systemd_without_a_user_session_falls_back(tmp_path):
    assert detach._systemd(["/py"], tmp_path, {"PATH": str(tmp_path)}, 5) is None


@posix
def test_the_agent_program_is_never_a_terminals_wrapper(terminal_path, tmp_path, monkeypatch):
    _prog(Path(terminal_path["shim"]))
    _prog(Path(terminal_path["app"]))
    real = _prog(Path(terminal_path["own"]))
    monkeypatch.setenv("PATH", terminal_path["PATH"])
    assert adapters.find_binary("claude") == real


@posix
def test_a_run_started_from_a_terminal_gets_none_of_its_variables(terminal_path, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", terminal_path["PATH"])
    monkeypatch.setenv("CMUX_SOCKET_PATH", "s")
    monkeypatch.setenv("SOME_PERSON_VAR", "kept")
    env = runs._agent_environ(tmp_path)
    assert "CMUX_SOCKET_PATH" not in env and env["SOME_PERSON_VAR"] == "kept"
    assert env["PATH"].split(os.pathsep) == [terminal_path["own"], terminal_path["gone"]]


def _snap(addons):
    return {
        "now": 0,
        "events": [],
        "collected": {"services": {"data": {"services": [{"workspace": "/w", "addons": addons}]}}},
    }


def test_the_check_names_an_addon_that_still_carries_a_terminal():
    bad = addon_terminal_env.check(
        _snap([{"addon": "automation", "pid": 7, "alive": True, "terminal": ["CMUX_X"]}])
    )
    assert bad["verdict"] == "problem" and "automation in /w (pid 7): CMUX_X" in bad["evidence"][0]
    ok = addon_terminal_env.check(_snap([{"addon": "files", "pid": 8, "alive": True, "terminal": []}]))
    assert ok["verdict"] == "ok"
    unread = addon_terminal_env.check(_snap([{"addon": "files", "pid": 8, "alive": True, "terminal": None}]))
    assert unread["verdict"] == "cannot_check"
    assert addon_terminal_env.check({"now": 0, "events": [], "collected": {}})["verdict"] == "cannot_check"


@pytest.mark.skipif(not (sys.platform == "darwin" or sys.platform.startswith("linux")), reason="macOS/Linux")
def test_the_report_reads_what_of_a_terminal_a_process_carries(terminal_path):
    from orch import diag_collect

    env = {"PATH": terminal_path["PATH"], "CMUX_SURFACE_ID": "1", "HOME": os.environ.get("HOME", "/")}
    p = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], env=env, stdin=subprocess.DEVNULL
    )
    try:
        time.sleep(0.3)
        marks = diag_collect.terminal_marks(p.pid)
    finally:
        p.kill()
        p.wait()
    assert marks == ["CMUX_SURFACE_ID", "PATH has 2 terminal folders"]
    assert "1" not in " ".join(marks[:1])  # names only, never values


def test_an_addon_command_honours_its_own_dir(tmp_path):
    ws = tmp_path / "ws"
    (ws / ".orch").mkdir(parents=True)
    here = tmp_path / "here"
    assert cli._addon_dir_root(["--dir", str(ws), "status"], here) == ws.resolve()
    assert cli._addon_dir_root([f"--dir={ws}", "status"], here) == ws.resolve()
    assert cli._addon_dir_root(["status", "--", "--dir", str(ws)], here) == here  # after `--` it is a value
    assert cli._addon_dir_root(["--dir", str(tmp_path), "status"], here) == here  # not a workspace
    assert cli._addon_dir_root(["status"], here) == here
    # ORCH-5414: the short forms the add-ons' parsers take, and a folder inside the workspace: the checks
    # read the workspace the add-on will use
    (ws / "sub").mkdir()
    for front in (["--di", str(ws)], [f"--di={ws}"], ["--d", str(ws)], ["--dir", str(ws / "sub")]):
        assert cli._addon_dir_root([*front, "stop"], here) == ws.resolve(), front


@posix
def test_orch_addon_start_also_starts_without_the_terminal(tmp_path, monkeypatch, capsys):
    """`orch dashboard start` goes through dispatch, not `orch start`: the same clean start (ORCH-3317)."""
    from orch import addons

    monkeypatch.setattr(addons, "active", lambda root: {"files": {}})
    monkeypatch.setattr(addons, "discover", lambda: {"files": {"run": "x_addon"}})
    monkeypatch.setenv("CMUX_SOCKET_PATH", "s")
    seen = {}

    def fake(cmd, cwd, env, timeout):
        seen.update(cmd=cmd[-1], env=env)
        return detach.Done(0, "Started: http://127.0.0.1:1\n", "")

    monkeypatch.setattr(detach, "run", fake)
    assert addons.dispatch(tmp_path, "files", ["start"]) == 0
    assert seen["cmd"] == "start" and "CMUX_SOCKET_PATH" not in seen["env"]
    assert "Started: http://127.0.0.1:1" in capsys.readouterr().out

    def direct(cmd, **kw):
        seen["direct_env"] = kw["env"]
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(detach, "run", lambda *a: None)
    monkeypatch.setattr(addons.subprocess, "run", direct)
    assert addons.dispatch(tmp_path, "files", ["start"]) == 0
    assert "CMUX_SOCKET_PATH" not in seen["direct_env"]


_PROBE = r"""
import os, subprocess, sys, time
out = sys.argv[1]
if len(sys.argv) == 2:  # the start: leave a long-running child behind, like an add-on's start does
    subprocess.Popen([sys.executable, __file__, out, "child"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sys.exit(0)
time.sleep(0.5)  # the start job is gone by now: what is measured is what it left running
from orch import normalprio
pri = normalprio.priority(os.getpid())  # the base one: the current one sinks on a busy Mac (ORCH-6975)
ms = []
for _ in range(5):
    t = time.perf_counter()
    with open(out + ".log", "a") as f:
        f.write("one request line\n")
    ms.append((time.perf_counter() - t) * 1000)
with open(out + ".tmp", "w") as f:
    f.write(f"{pri} {max(ms):.2f}")
os.replace(out + ".tmp", out)
"""


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "darwin", reason="launchd")
def test_what_the_launchd_start_leaves_running_has_normal_priority(tmp_path):
    """ORCH-3569: the real start path (a one-shot launchd job). What it leaves running (the dashboard) ran
    at priority 4 with ProcessType Background, and every log write waited 0.6-1.1 s on a busy disk."""
    if subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}"], capture_output=True).returncode:
        pytest.skip("no login session (ssh)")
    probe, out = tmp_path / "probe.py", tmp_path / "result.txt"
    probe.write_text(_PROBE)
    done = detach._launchd([sys.executable, str(probe), str(out)], tmp_path, {"PATH": "/usr/bin:/bin"}, 30)
    if done is None:
        pytest.skip("launchd refused the job here")
    assert done.returncode == 0, done.stderr
    end = time.monotonic() + 20
    while not out.exists() and time.monotonic() < end:
        time.sleep(0.1)
    pri, worst = out.read_text().split()
    assert int(pri) >= 31  # an app's priority, not the background band (4)
    assert float(worst) < 50  # one logged request's write
