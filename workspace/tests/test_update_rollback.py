"""A failed update never removes orch: the old tool environment and bin entries come back, the reason is
recorded in plain words, and uv is pinned to the bin folder orch was installed to."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from orch import addons, winfinish
from orch import home as orch_home
from orch.errors import Refused


def _install(tmp_path, monkeypatch):
    """A fake uv tool env (record + receipt) and its bin/orch link, like the installer leaves them."""
    tools = tmp_path / "tools"
    env = tools / "orch-workspace"
    (env / "bin").mkdir(parents=True)
    (env / "bin" / "orch").write_text("#!/bin/sh\necho old orch\n")
    (env / "bin" / "orch").chmod(0o755)
    (env / "lib.py").write_text("OLD = True\n")
    bindir = tmp_path / "home" / ".local" / "bin"
    bindir.mkdir(parents=True)
    (bindir / "orch").symlink_to(env / "bin" / "orch")
    install_path = json.dumps(
        str(bindir / "orch")
    )  # a TOML basic string, backslashes escaped as uv writes them
    (env / "uv-receipt.toml").write_text(
        "[tool]\nentrypoints = [\n"
        f'    {{ name = "orch", install-path = {install_path}, from = "orch-workspace" }},\n]\n'
    )
    (env / "orch-install.json").write_text(orch_home.install_record_text("test", env))
    monkeypatch.setattr(orch_home.sys, "prefix", str(env))
    monkeypatch.setattr(orch_home, "_source_tree", lambda: False)
    monkeypatch.setattr(addons, "_tool_args", lambda e: ["tool", "install", "--reinstall"])
    return env, bindir


def _uv_removes_then_fails(env, bindir, message):
    """What uv did on lane C's run: the old env and bin/orch removed, then an error."""

    def run(args):
        shutil.rmtree(env)
        (bindir / "orch").unlink()
        raise Refused(f"uv failed: {message}")

    return run


@pytest.mark.parametrize(
    ("message", "words"),
    [
        ("error: Executable already exists: orch (use `--force` to overwrite)", "Another program named orch"),
        ("error: Failed to fetch: `https://github.com/x.zip` dns error", "No internet connection to GitHub"),
        ("error: something else", "The reinstall failed"),
        (
            "error: uv is not installed. Run the orch install script first.",
            "orch cannot find uv",
        ),  # ORCH-6558
        # ORCH-871: a build error is not "no internet", though uv starts it with "Failed to download"
        (
            "  x Failed to download and build `orch-workspace @ https://github.com/x.zip#subdirectory=a`\n"
            "  -> Package metadata name `orch-automation` does not match given name `orch-workspace`",
            "The reinstall failed",
        ),
        (
            "error: Failed to download `https://github.com/x.zip`\n  Caused by: error sending request",
            "No internet connection to GitHub",
        ),
    ],
)
def test_failed_reinstall_keeps_the_old_orch(tmp_path, monkeypatch, message, words):
    env, bindir = _install(tmp_path, monkeypatch)
    monkeypatch.setattr(addons, "run_uv", _uv_removes_then_fails(env, bindir, message))
    with pytest.raises(Refused) as e:
        addons._install_tool([])
    assert words in str(e.value) and "orch is still the old version" in str(e.value)
    assert (env / "lib.py").read_text() == "OLD = True\n" and (env / "orch-install.json").is_file()
    assert os.readlink(bindir / "orch").removeprefix("\\\\?\\") == str(
        env / "bin" / "orch"
    )  # Windows: \\?\ form
    if os.name != "nt":  # the fake orch is a sh script
        out = subprocess.run([str(bindir / "orch")], capture_output=True, text=True)
        assert out.stdout.strip() == "old orch"  # orch still runs
    assert not (tmp_path / "tools" / "orch-workspace.orch-backup").exists()  # no backup left behind
    log = winfinish.log_path(addons.home()).read_text()
    assert "uv failed:" in log and message.split(":")[1].strip()[:10] in log
    assert "RESULT fail: package reinstall: " + words in log


def test_good_reinstall_drops_the_backup_and_keeps_the_new_one(tmp_path, monkeypatch):
    env, bindir = _install(tmp_path, monkeypatch)

    def run(args):
        (env / "lib.py").write_text("NEW = True\n")

    monkeypatch.setattr(addons, "run_uv", run)
    addons._install_tool([], "orch updated; workspace /Users/me/My Work\nx")
    assert (env / "lib.py").read_text() == "NEW = True\n"
    assert not (tmp_path / "tools" / "orch-workspace.orch-backup").exists()
    # ORCH-3177: what asked for the reinstall and where, on one line (a walk's install guard reads it)
    log = winfinish.log_path(addons.home()).read_text()
    assert "RESULT ok: package reinstall (orch updated; workspace /Users/me/My Work x)\n" in log


def test_uv_is_pinned_to_the_receipt_bin_dir(tmp_path, monkeypatch):
    """A service runs with the account's HOME: uv must still use the bin folder orch was installed to."""
    env, bindir = _install(tmp_path, monkeypatch)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", "/agent/bin")
    seen = []
    monkeypatch.setattr(
        addons, "run_uv", lambda a: seen.append((os.environ["UV_TOOL_DIR"], os.environ["UV_TOOL_BIN_DIR"]))
    )
    addons._install_tool([])
    assert seen == [(os.path.realpath(env.parent), str(bindir))]
    assert os.environ["UV_TOOL_BIN_DIR"] == "/agent/bin"


def test_page_reason_from_the_update_log():
    from orch import pagesession

    tail = "uv failed: ...\nerror: Executable already exists: orch\nRefused: " + winfinish.plain_reason(
        "error: Failed to fetch", True
    )
    assert pagesession._short_reason(tail).startswith("No internet connection to GitHub")


def test_finisher_restores_the_old_orch_when_uv_fails(tmp_path):
    """Windows finisher: same keep-and-restore, the plain reason in RESULT, fail_reason_since passes it on."""
    env = tmp_path / "tools" / "orch-workspace"
    (env / "Scripts").mkdir(parents=True)
    (env / "keep.txt").write_text("old")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "orch.exe").write_text("old exe")
    (tmp_path / "finish.py").write_text(winfinish.FINISHER, encoding="utf-8")
    code = (
        "import shutil,sys,os; shutil.rmtree(sys.argv[1]); os.remove(sys.argv[2]); "
        "sys.stderr.write('error: Failed to fetch: dns error'); sys.exit(2)"
    )
    job = {
        "uv": [sys.executable, "-c", code, str(env), str(bindir / "orch.exe")],
        "free": [],
        "wait": 5,
        "uv_timeout": 30,
        "registry": None,
        "then": [],
        "backup": {"env": str(env), "bins": [str(bindir / "orch.exe")]},
        "log": str(tmp_path / "finish.log"),
        "done": "ok",
        "pending": str(tmp_path / "finish.pending"),
    }
    (tmp_path / "finish.pending").write_text("1")
    (tmp_path / "job.json").write_text(json.dumps(job))
    r = subprocess.run([sys.executable, "-I", str(tmp_path / "finish.py"), str(tmp_path / "job.json")])
    assert r.returncode == 1
    assert (env / "keep.txt").read_text() == "old" and (bindir / "orch.exe").read_text() == "old exe"
    log = (tmp_path / "finish.log").read_text()
    assert "uv failed: error: Failed to fetch" in log and "the old orch was put back" in log
    reason = winfinish.fail_reason_since(tmp_path, 0)
    assert reason.startswith("No internet connection to GitHub") and "still the old version" in reason
    assert not (tmp_path / "tools" / "orch-workspace.orch-backup").exists()


def test_plain_reason_when_nothing_could_be_put_back():
    assert "install script" in winfinish.plain_reason("anything", False)


def test_finisher_tries_again_when_orch_held_its_files(tmp_path):
    """A probe started orch while uv replaced it (Windows: Access is denied / Executable already exists):
    the old orch is put back and the reinstall runs again; the second try succeeds."""
    env = tmp_path / "tools" / "orch-workspace"
    (env / "Scripts").mkdir(parents=True)
    (env / "keep.txt").write_text("old")
    (tmp_path / "finish.py").write_text(winfinish.FINISHER, encoding="utf-8")
    flag = tmp_path / "tried"
    code = (
        "import os,sys,shutil; f=sys.argv[1]\n"
        "if not os.path.exists(f):\n"
        "    open(f,'w').close(); shutil.rmtree(sys.argv[2])\n"
        "    sys.stderr.write('error: Executable already exists: orch.exe (use `--force` to overwrite)')\n"
        "    sys.exit(2)\n"
        "open(os.path.join(sys.argv[2],'new.txt'),'w').write('new')\n"
    )
    job = {
        "uv": [sys.executable, "-c", code, str(flag), str(env)],
        "free": [str(env)],
        "wait": 5,
        "uv_timeout": 30,
        "registry": None,
        "then": [],
        "backup": {"env": str(env), "bins": []},
        "log": str(tmp_path / "finish.log"),
        "done": "orch updated",
        "pending": str(tmp_path / "finish.pending"),
    }
    (tmp_path / "finish.pending").write_text("1")
    (tmp_path / "job.json").write_text(json.dumps(job))
    r = subprocess.run([sys.executable, "-I", str(tmp_path / "finish.py"), str(tmp_path / "job.json")])
    log = (tmp_path / "finish.log").read_text()
    assert r.returncode == 0, log
    assert "trying again (2 of 3)" in log and log.rstrip().endswith("RESULT ok: orch updated")
    assert (env / "keep.txt").read_text() == "old" and (env / "new.txt").read_text() == "new"
    assert not (tmp_path / "tools" / "orch-workspace.orch-backup").exists()


# uv's first run: an orch is started while uv replaces the tool folder (the person ran a command right after
# the install line). It keeps running and holds Scripts\; uv has removed part of orch and fails "Access is
# denied". Later runs install the new orch.
_UV_WITH_A_NEW_ORCH = (
    "import os,sys,subprocess\n"
    "flag, env, pidfile = sys.argv[1:4]\n"
    "if not os.path.exists(flag):\n"
    "    open(flag,'w').close(); os.remove(os.path.join(env,'orch_entry.py'))\n"
    "    p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(300)'],stdin=subprocess.DEVNULL,"
    "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)\n"
    "    open(pidfile,'w').write(str(p.pid))\n"
    "    sys.stderr.write('error: failed to remove directory `'+env+'/Scripts`: '\n"
    "                     'Access is denied. (os error 5)')\n"
    "    sys.exit(2)\n"
    "open(os.path.join(env,'orch_entry.py'),'w').write('NEW = True')\n"
)


def _job_with_a_new_orch(tmp_path, restore_wait):
    env = tmp_path / "tools" / "orch-workspace"
    (env / "Scripts").mkdir(parents=True)
    (env / "orch_entry.py").write_text("OLD = True")
    (tmp_path / "finish.py").write_text(winfinish.FINISHER, encoding="utf-8")
    pidfile = tmp_path / "new-orch.pid"
    job = {
        "uv": [sys.executable, "-c", _UV_WITH_A_NEW_ORCH, str(tmp_path / "tried"), str(env), str(pidfile)],
        "free": [str(env)],
        "wait": 20,
        "grace": 0,
        "restore_wait": restore_wait,
        "uv_timeout": 30,
        "registry": None,
        "then": [],
        "backup": {"env": str(env), "bins": []},
        "log": str(tmp_path / "finish.log"),
        "done": "orch updated",
        "pending": str(tmp_path / "finish.pending"),
        "test_held": [str(env)],
        "test_held_by_file": str(pidfile),
    }
    (tmp_path / "finish.pending").write_text("1")
    (tmp_path / "job.json").write_text(json.dumps(job))
    return env, pidfile, job


def _run_and_stop_the_new_orch(tmp_path, pidfile):
    try:
        return subprocess.run([sys.executable, "-I", str(tmp_path / "finish.py"), str(tmp_path / "job.json")])
    finally:
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text()), 9)
            except OSError:
                pass


def _alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX simulates the held folder with a pid")
def test_an_orch_started_during_the_replace_is_stopped_and_the_new_orch_goes_in(tmp_path):
    """ORCH-3628 (R78 walk): an orch started while the finisher replaces orch holds the folder, so uv fails
    halfway and the old orch can not be put back while it runs. The finisher stops it, puts the old orch back,
    tries again and ends with the new orch; no copy stays in uv's tools folder."""
    env, pidfile, _ = _job_with_a_new_orch(tmp_path, restore_wait=30)
    r = _run_and_stop_the_new_orch(tmp_path, pidfile)
    log = (tmp_path / "finish.log").read_text()
    assert r.returncode == 0, log
    assert "still runs from orch's folder" in log and "the old orch was put back" in log
    assert "trying again (2 of 3)" in log and log.rstrip().endswith("RESULT ok: orch updated")
    assert (env / "orch_entry.py").read_text() == "NEW = True"
    assert not _alive(int(pidfile.read_text()))
    assert sorted(p.name for p in (tmp_path / "tools").iterdir()) == ["orch-workspace"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX simulates the held folder with a pid")
def test_when_the_old_orch_can_not_be_put_back_the_next_try_installs_the_new_one(tmp_path):
    """ORCH-3628: the put-back runs out of time while the new orch still holds the folder. The finisher keeps
    the copy (never copies the half-replaced orch over it), stops the holder, installs the new orch and only
    then drops the copy: orch works afterwards and no *.orch-backup folder stays."""
    env, pidfile, _ = _job_with_a_new_orch(tmp_path, restore_wait=0)
    r = _run_and_stop_the_new_orch(tmp_path, pidfile)
    log = (tmp_path / "finish.log").read_text()
    assert r.returncode == 0, log
    assert "the old orch could NOT be put back" in log and "trying again (2 of 3)" in log
    assert log.rstrip().endswith("RESULT ok: orch updated")
    assert (env / "orch_entry.py").read_text() == "NEW = True"
    assert sorted(p.name for p in (tmp_path / "tools").iterdir()) == ["orch-workspace"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX simulates the held folder with a pid")
def test_an_orch_call_during_the_addon_replace_leaves_orch_working(proj, tmp_path, monkeypatch):
    """ORCH-3665 (R79 walk): `orch addon add services --yes` hands the reinstall to the finisher, and the
    person runs `orch addon list` meanwhile, as the output invites. That orch holds the tool folder while uv
    replaces it. The add-on job (registry, the turn-on step) must end like the update job of ORCH-3628: the
    held orch stopped, the new orch in, the add-on on, RESULT ok and no *.orch-backup folder."""
    monkeypatch.setattr(addons, "run_uv", lambda args: None)
    monkeypatch.setattr(winfinish, "needed", lambda: True)
    monkeypatch.setattr(addons, "_which_uv", lambda: "uv.exe")
    monkeypatch.setattr(winfinish, "_popen", lambda argv, **kw: os.getpid())
    monkeypatch.setattr(winfinish.sys, "_base_executable", "/base/python", raising=False)
    entries = [{"name": "services", "source": "built-in", "version": "0.0.0"}]
    then = [["addon", "add", "services", "--project-only"]]
    done = "services installed and turned on"
    assert addons._reinstall(entries, save=True, then=then, root=proj, done=done) is False
    job = json.loads((addons.home() / "finish" / "job.json").read_text(encoding="utf-8"))
    assert job["registry"] and job["then"][0]["argv"][-4:] == then[0]
    # what needs a real Windows tool folder: uv (the stub starts an orch during the replace), the new orch's
    # python for the turn-on step, the folder and the log
    env, pidfile, rollback_job = _job_with_a_new_orch(tmp_path, restore_wait=30)
    job.update({k: rollback_job[k] for k in ("uv", "free", "wait", "grace", "restore_wait", "backup", "log")})
    job.update({k: rollback_job[k] for k in ("test_held", "test_held_by_file", "uv_timeout")})
    turn_on = "import sys; print(sys.argv[-2], 'is turned on in this workspace.')"
    job["then"][0]["argv"] = [sys.executable, "-c", turn_on, *then[0]]
    job["page"] = None
    (tmp_path / "job.json").write_text(json.dumps(job), encoding="utf-8")
    r = _run_and_stop_the_new_orch(tmp_path, pidfile)
    log = (tmp_path / "finish.log").read_text()
    assert r.returncode == 0, log
    assert "still runs from orch's folder" in log and "trying again (2 of 3)" in log
    assert "services is turned on in this workspace." in log
    assert log.rstrip().endswith("RESULT ok: " + done)
    assert (env / "orch_entry.py").read_text() == "NEW = True"
    assert json.loads(addons.registry_path().read_text())[0]["name"] == "services"
    assert not _alive(int(pidfile.read_text()))
    assert sorted(p.name for p in (tmp_path / "tools").iterdir()) == ["orch-workspace"]


def test_a_failed_restore_keeps_the_copy(tmp_path):
    from orch import keepold

    env = tmp_path / "env"
    env.mkdir()
    (env / "a").write_text("old")
    state = keepold.backup_tool(env, [])
    shutil.rmtree(env)
    os.rename(state["bak"], tmp_path / "moved")  # restore can not work now
    assert keepold.restore_tool(state, wait=0) is False
    os.rename(tmp_path / "moved", state["bak"])
    assert keepold.restore_tool(state, wait=1) is True and (env / "a").read_text() == "old"


def test_backup_survives_a_file_that_leaves_while_it_is_copied(tmp_path, monkeypatch):
    """ORCH-2720 (e2e SVC-1, release 56): a running orch writes compiled files into the tool folder under a
    temporary name and renames them. Such a file was listed, then gone, and the update was refused."""
    from orch import keepold

    env = tmp_path / "env"
    (env / "pkg" / "__pycache__").mkdir(parents=True)
    (env / "pkg" / "mod.py").write_text("OLD = True\n")
    gone = env / "pkg" / "__pycache__" / "mod.cpython-313.pyc.4391"
    gone.write_text("half written")
    real = shutil.copy2

    def copy2(src, dst, **kw):
        if str(src) == str(gone):
            gone.unlink()  # renamed away by the other orch between the listing and the copy
        return real(src, dst, **kw)

    monkeypatch.setattr(keepold._shutil, "copy2", copy2)
    state = keepold.backup_tool(env, [])
    assert (tmp_path / "env.orch-backup" / "pkg" / "mod.py").read_text() == "OLD = True\n"
    assert not (tmp_path / "env.orch-backup" / "pkg" / "__pycache__" / gone.name).exists()
    shutil.rmtree(env)
    assert keepold.restore_tool(state) is True and (env / "pkg" / "mod.py").is_file()


def test_backup_still_fails_on_a_file_it_cannot_read(tmp_path, monkeypatch):
    from orch import keepold

    env = tmp_path / "env"
    env.mkdir()
    (env / "a").write_text("old")

    def copy2(src, dst, **kw):
        raise PermissionError(13, "Permission denied", str(src))

    monkeypatch.setattr(keepold._shutil, "copy2", copy2)
    with pytest.raises(OSError):
        keepold.backup_tool(env, [])


def test_locked_failures_are_recognised():
    from orch import keepold

    assert keepold.locked_failure("failed to remove directory `C:\\x`: Access is denied. (os error 5)")
    assert keepold.locked_failure("error: Executable already exists: orch.exe (use `--force` to overwrite)")
    assert not keepold.locked_failure("error: Failed to fetch: dns error")


def test_stand_in_answers_while_orch_entry_is_gone(tmp_path, monkeypatch):
    """The uv window: orch_entry gone from site-packages; the .pth stand-in says still updating."""
    import orch_entry

    prefix = tmp_path / "env"
    site = prefix / "site"
    site.mkdir(parents=True)
    (prefix / "uv-receipt.toml").write_text("")
    monkeypatch.setattr(orch_entry.sys, "prefix", str(prefix))
    import sysconfig

    monkeypatch.setattr(sysconfig, "get_paths", lambda: {"purelib": str(site)})
    orch_entry.ensure_stand_in()
    folder = (site / orch_entry.STAND_IN_PTH).read_text().strip()
    code = (
        "import sys; sys.path.append(sys.argv[1]); sys.argv = ['orch', *sys.argv[2:]]; "
        "import orch_entry; sys.exit(orch_entry.main())"
    )
    py = [sys.executable, "-I", "-S", "-c", code, folder]
    r = subprocess.run([*py, "status"], capture_output=True, text=True)
    assert r.returncode == 3 and "still updating" in r.stderr and "Traceback" not in r.stderr
    r = subprocess.run([*py, "record", "hook"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == ""
    r = subprocess.run([*py, "work-check", "--hook", "claude"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""  # ORCH-3068: a reminder hook never errors
    r = subprocess.run([*py, "work-check"], capture_output=True, text=True)  # by hand: still says updating
    assert r.returncode == 3 and "still updating" in r.stderr
    r = subprocess.run([*py, "protected-check", "--hook", "claude"], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""  # ORCH-5598: the before-command hook too
    r = subprocess.run([*py, "protected-check"], capture_output=True, text=True)
    assert r.returncode == 3 and "still updating" in r.stderr
    r = subprocess.run([*py, "record", "--by", "x", "hook", "--strict"], capture_output=True, text=True)
    assert r.returncode == 2 and r.stderr == "Refused: nothing was recorded.\n"
    for other in (["record", "auth"], ["record"], ["--json", "record", "hook"]):  # not a hook call: no pass
        r = subprocess.run([*py, *other], capture_output=True, text=True)
        assert r.returncode == 3 and "still updating" in r.stderr, other
    monkeypatch.setattr(orch_entry.sys, "prefix", str(tmp_path / "dev-venv"))  # not a uv tool env: nothing
    (tmp_path / "dev-venv").mkdir()
    (site / orch_entry.STAND_IN_PTH).unlink()
    orch_entry.ensure_stand_in()
    assert not (site / orch_entry.STAND_IN_PTH).exists()


def test_reinstall_swaps_orch_packages_in_place(tmp_path, monkeypatch):
    """With a receipt, uv reinstalls orch's own packages by name (no whole-env --reinstall that removes the
    Scripts folder while an orch runs); without one, the whole env as before."""
    env = tmp_path / "orch-workspace"
    env.mkdir()
    monkeypatch.setattr(addons.sys, "prefix", str(env))
    assert addons._reinstall_flags() == ["--reinstall"]
    (env / "uv-receipt.toml").write_text(
        "[tool]\nrequirements = [\n"
        '    { name = "orch-workspace", url = "https://x/a.zip", subdirectory = "workspace" },\n'
        '    { name = "orch-dashboard", url = "https://github.com/x/orch/archive/abc.zip" },\n'
        '    { name = "--evil" },\n'
        "]\n"
    )
    assert addons._reinstall_flags() == [
        "--reinstall-package",
        "orch-workspace",
        "--reinstall-package",
        "orch-dashboard",
    ]
    args = addons._tool_args([])
    assert "--reinstall" not in args
    assert args[:4] == ["tool", "install", "--reinstall-package", "orch-workspace"]


def test_addon_add_or_remove_restarts_what_runs(tmp_path, monkeypatch):
    """An add-on add/remove replaces the shared tool env: running services (still on the old files) are
    restarted like after an update; the update itself restarts in its project step (no second restart)."""
    monkeypatch.setattr(winfinish, "needed", lambda: False)
    monkeypatch.setattr(addons, "tool_env_change_ok", lambda: None)
    monkeypatch.setattr(addons, "_install_tool", lambda entries, why="": None)
    monkeypatch.setattr(addons, "_save_registry", lambda entries: None)
    seen = []
    monkeypatch.setattr(addons, "_restart_updated", lambda root=None, **_: seen.append(root) or ["Restarted"])
    assert addons._reinstall([], save=True, then=[], root=tmp_path, done="x") is True
    assert seen == [tmp_path]
    addons._reinstall([], save=False, then=[], root=tmp_path, done="orch updated", restart=False)
    assert seen == [tmp_path]


def test_tool_args_keep_the_python(tmp_path, monkeypatch):
    """Both reinstall forms (whole env, and #679's per package) carry the --python pin."""
    exe = tmp_path / "py" / "python3.11"
    exe.parent.mkdir()
    exe.write_text("")
    monkeypatch.setattr(addons.sys, "_base_executable", str(exe))
    env = tmp_path / "orch-workspace"
    env.mkdir()
    monkeypatch.setattr(addons.sys, "prefix", str(env))
    for receipt in (None, '[tool]\nrequirements = [{ name = "orch-workspace" }]\n'):
        if receipt:
            (env / "uv-receipt.toml").write_text(receipt)
        args = addons._tool_args([])
        i = args.index("--python")
        assert args[i + 1] == str(exe)


def test_restart_waits_until_the_calling_service_has_answered(tmp_path, monkeypatch):
    """Started by the dashboard (its click): restarting now would kill the request before its answer. The
    restart runs from a detached helper after this command has ended; from a terminal it runs at once."""
    from orch import services

    monkeypatch.setattr(winfinish, "needed", lambda: False)
    monkeypatch.setattr(addons, "tool_env_change_ok", lambda: None)
    monkeypatch.setattr(addons, "_install_tool", lambda entries, why="": None)
    monkeypatch.setattr(addons, "_save_registry", lambda entries: None)
    now, later = [], []
    monkeypatch.setattr(addons, "_restart_updated", lambda root=None, **_: now.append(root) or [])
    monkeypatch.setattr(addons, "_restart_later", lambda root, start=(), **_: later.append(root))
    monkeypatch.setattr(services, "pid_alive", lambda pid: True)
    monkeypatch.setattr(
        services, "running", lambda: [{"pid": os.getppid(), "addon": "dashboard", "workspace": "w"}]
    )
    addons._reinstall([], save=True, then=[], root=tmp_path, done="x")
    assert later == [tmp_path] and now == []
    monkeypatch.setattr(services, "running", lambda **_: [{"pid": 1, "addon": "dashboard", "workspace": "w"}])
    addons._reinstall([], save=True, then=[], root=tmp_path, done="x")
    assert now == [tmp_path] and later == [tmp_path]


def test_restartlater_waits_for_the_command_then_restarts(tmp_path, monkeypatch):
    from orch import restartlater, services

    alive = iter([True, True, False])
    monkeypatch.setattr(services, "pid_alive", lambda pid: next(alive))
    monkeypatch.setattr(restartlater.time, "sleep", lambda s: None)
    seen, started = [], []
    monkeypatch.setattr(addons, "_restart_updated", lambda root=None, **_: seen.append(root) or [])
    monkeypatch.setattr(addons, "_start_added", lambda root, names: started.append(list(names)) or [])
    assert restartlater.main([str(tmp_path), "4242", "factory", "../x"]) == 0
    assert seen == [tmp_path] and started == [["factory"]]


def test_an_added_addon_starts_its_service(tmp_path, monkeypatch):
    """(c) After an add-on add the restart also starts the new add-on's background service (what "Start now"
    did), from a terminal at once and from the dashboard in the detached helper."""
    from orch import services

    monkeypatch.setattr(winfinish, "needed", lambda: False)
    monkeypatch.setattr(addons, "tool_env_change_ok", lambda: None)
    monkeypatch.setattr(addons, "_install_tool", lambda entries, why="": None)
    monkeypatch.setattr(addons, "_save_registry", lambda entries: None)
    monkeypatch.setattr(addons, "_restart_updated", lambda root=None, **_: [])
    calls = []
    monkeypatch.setattr(
        services,
        "start",
        lambda root, only=None, envs=None: (
            calls.append(sorted(only)) or [{"addon": "factory", "running": True}]
        ),
    )
    monkeypatch.setattr(addons, "_called_by_a_service", lambda: False)
    addons._reinstall([], save=True, then=[], root=tmp_path, done="x", start=["factory"])
    assert calls == [["factory"]]
    assert addons._start_added(tmp_path, []) == []  # a removal starts nothing
    later = []
    monkeypatch.setattr(addons, "_called_by_a_service", lambda: True)
    monkeypatch.setattr(addons, "_restart_later", lambda root, start=(), **_: later.append(list(start)))
    addons._reinstall([], save=True, then=[], root=tmp_path, done="x", start=["factory"])
    assert later == [["factory"]] and calls == [["factory"]]
    monkeypatch.setattr(
        services, "start", lambda root, only=None, envs=None: [{"addon": "factory", "error": "boom"}]
    )
    assert addons._start_added(tmp_path, ["factory"]) == ["factory did not start: boom"]


def test_fetch_failure_matches_whole_words_only():
    from orch import keepold

    assert keepold.fetch_failure("error: tls handshake eof")
    assert keepold.fetch_failure("Caused by: dns error: failed to lookup address")
    assert not keepold.fetch_failure("Failed to download and build `orch-x @ https://github.com/x.zip`")
    assert not keepold.fetch_failure("no module named settlsx")
    assert not keepold.fetch_failure(None)


def _snap(**dists):
    """A fake _tool_files snapshot: name=(digest, add-on names)."""
    return {k: (v[0], frozenset(v[1])) for k, v in dists.items()}


def test_changed_addons_names_only_what_the_reinstall_replaced():
    """ORCH-2744: turning on an add-on in one workspace restarts only the add-ons whose code changed."""
    before = _snap(orch_workspace=("c1", ()), orch_usage=("u1", ("usage",)), six=("s1", ()))
    same = dict(before)
    assert addons._changed_addons(before, same) == set()
    added = {**before, **_snap(orch_dashboard=("d1", ("dashboard",)), jinja=("j1", ()))}
    assert addons._changed_addons(before, added) == set()  # only new packages: nothing that runs changed
    assert addons._changed_addons(before, {**before, **_snap(orch_usage=("u2", ("usage",)))}) == {"usage"}
    assert addons._changed_addons(before, {**before, **_snap(orch_workspace=("c2", ()))}) is None  # orch
    assert addons._changed_addons(before, {k: v for k, v in before.items() if k != "six"}) is None  # library
    assert addons._changed_addons(None, before) is None and addons._changed_addons(before, None) is None


def test_code_id_changes_with_the_code_not_with_a_reinstall(tmp_path, monkeypatch):
    """ORCH-4727: the same files installed again are no update; one changed file anywhere is; a missing file
    list (an install being written) or a source checkout has no answer."""
    import sysconfig

    monkeypatch.setattr(sysconfig, "get_path", lambda name: str(tmp_path))

    def install(name, sha, url="{}"):
        d = tmp_path / f"{name}-0.1.0.dist-info"
        d.mkdir(exist_ok=True)
        (d / "METADATA").write_text(f"Name: {name.replace('_', '-')}\nVersion: 0.1.0\n")
        (d / "direct_url.json").write_text(url)
        (d / "RECORD").write_text(
            f"{name}/data.py,sha256={sha},9\n{d.name}/direct_url.json,sha256=x{url!r},2\n"
        )
        return d

    both = ("orch-workspace", "orch-dashboard")
    install("orch_workspace", "a")
    assert addons.code_id(both) is None
    d = install("orch_dashboard", "b")
    first = addons.code_id(both)
    assert first
    install("orch_dashboard", "b", '{"url": "other"}')
    install("orch_usage", "u")
    assert addons.code_id(both) == first
    install("orch_dashboard", "c")
    assert addons.code_id(both) not in (None, first)
    (d / "RECORD").unlink()
    assert addons.code_id(both) is None
    install("orch_dashboard", "b", '{"dir_info": {"editable": true}}')
    assert addons.code_id(both) is None


def test_code_id_sees_a_package_installed_within_one_tick_of_the_folder_time(tmp_path, monkeypatch):
    """ORCH-4837: Python remembers a folder's packages by the folder's change time. On a file system that
    counts that time in coarse steps (Linux a few ms, Windows more) a package written right after a read left
    the time as it was, and code_id kept the old list: "not installed" (red in 9 merge queue groups on 22 and
    23 Dec). The folder time is set back here, so this fails on every file system without the fix."""
    import sysconfig

    monkeypatch.setattr(sysconfig, "get_path", lambda name: str(tmp_path))

    def install(name):
        d = tmp_path / f"{name}-0.1.0.dist-info"
        d.mkdir()
        (d / "METADATA").write_text(f"Name: {name.replace('_', '-')}\nVersion: 0.1.0\n")
        (d / "RECORD").write_text(f"{name}/data.py,sha256=a,9\n")

    both = ("orch-workspace", "orch-dashboard")
    install("orch_workspace")
    before = tmp_path.stat()
    assert addons.code_id(both) is None
    install("orch_dashboard")
    os.utime(tmp_path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert addons.code_id(both)


def test_tool_files_reads_this_env_and_names_the_addons():
    snap = addons._tool_files()
    assert snap and "orch_workspace" in snap
    assert all(len(d) in (32, 64) for d, _ in snap.values())
    again = addons._tool_files()
    assert {k: v for k, v in snap.items() if len(v[0]) == 64} == {
        k: v for k, v in again.items() if len(v[0]) == 64
    }  # the same files read twice: unchanged (editable installs always count as changed)


def test_adding_a_new_addon_restarts_only_what_changed(tmp_path, monkeypatch):
    """The reinstall that adds one add-on leaves other add-ons (in every workspace) running when their code
    is the same; a changed add-on is the only one restarted."""
    monkeypatch.setattr(winfinish, "needed", lambda: False)
    monkeypatch.setattr(addons, "tool_env_change_ok", lambda: None)
    monkeypatch.setattr(addons, "_install_tool", lambda entries, why="": None)
    monkeypatch.setattr(addons, "_save_registry", lambda entries: None)
    old = _snap(orch_workspace=("c1", ()), orch_usage=("u1", ("usage",)))
    snaps = iter([old, {**old, **_snap(orch_dashboard=("d1", ("dashboard",)))}])
    monkeypatch.setattr(addons, "_tool_files", lambda: next(snaps))
    seen = []
    monkeypatch.setattr(addons, "_restart_updated", lambda root=None, only=None, **_: seen.append(only) or [])
    addons._reinstall([], save=True, then=[], root=tmp_path, done="x", start=["dashboard"])
    assert seen == [set()]
    snaps = iter([old, {**old, **_snap(orch_workspace=("c2", ()))}])
    addons._reinstall([], save=True, then=[], root=tmp_path, done="x")
    assert seen == [set(), None]  # orch itself changed: everything restarts, as before


def test_restart_later_hands_the_changed_addons_to_the_helper(tmp_path, monkeypatch):
    from orch import restartlater, services

    argv = []
    monkeypatch.setattr(addons.subprocess, "Popen", lambda a, **k: argv.extend(a))
    addons._restart_later(tmp_path, ["dashboard"], only={"usage"})
    assert "--only=usage" in argv and "dashboard" in argv
    assert restartlater._only(argv) == {"usage"}
    assert restartlater._only(["--only="]) == set() and restartlater._only(["x"]) is None
    seen = []
    monkeypatch.setattr(restartlater.time, "sleep", lambda s: None)
    monkeypatch.setattr(services, "pid_alive", lambda pid: False)
    monkeypatch.setattr(addons, "_restart_updated", lambda root=None, only=None, **_: seen.append(only) or [])
    monkeypatch.setattr(addons, "_start_added", lambda root, names: [])
    assert restartlater.main([str(tmp_path), "4242", "dashboard", "--only="]) == 0
    assert seen == [set()]


# uv's second run first does what the person did in the R82 walk: an orch call through the console script
# (`from orch_entry import main` with the tool folder on the path) while the package is missing.
_ORCH_CALL = (
    "import subprocess, sys, json\n"
    "env, home, seen = sys.argv[1:4]\n"
    'code = \'import sys; sys.path.insert(0, sys.argv[1]); sys.argv = ["orch", "ticket", "list"]; \' \\\n'
    "       'from orch_entry import main; sys.exit(main())'\n"
    "r = subprocess.run([sys.executable, '-I', '-S', '-c', code, env], capture_output=True, text=True,\n"
    "                   env={'ORCH_HOME': home, 'ORCH_HOME_STRICT': '1', 'PATH': '/usr/bin:/bin'})\n"
    "open(seen, 'w').write(json.dumps({'code': r.returncode, 'err': r.stderr, 'out': r.stdout}))\n"
)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX simulates the held folder with a pid")
def test_an_orch_call_while_the_package_is_missing_says_still_updating(tmp_path):
    """ORCH-4096 (R82 walk): uv failed halfway (orch_entry gone), the old orch could not be put back, and
    `orch ticket list` meanwhile printed a raw "No module named 'orch_entry'" traceback. The finisher now puts
    orch_entry's stand-in in place: the call prints the same step line as orch --version, exit 3."""
    import orch_entry

    env, pidfile, job = _job_with_a_new_orch(tmp_path, restore_wait=0)
    seen = tmp_path / "seen.json"
    first = job["uv"]
    job["uv"] = [
        sys.executable,
        "-c",
        _ORCH_CALL + _UV_WITH_A_NEW_ORCH.replace("sys.argv[1:4]", "sys.argv[4:7]"),
        str(env),
        str(tmp_path),
        str(seen),
        *first[3:],
    ]
    job["stand_in"] = {
        "env": str(env),
        "path": str(env / "orch_entry.py"),
        "source": orch_entry.stand_in_source(),
    }
    (tmp_path / "job.json").write_text(json.dumps(job))
    r = _run_and_stop_the_new_orch(tmp_path, pidfile)
    log = (tmp_path / "finish.log").read_text()
    assert r.returncode == 0, log
    assert "the old orch could NOT be put back" in log and log.rstrip().endswith("RESULT ok: orch updated")
    call = json.loads(seen.read_text())
    assert call["code"] == 3, call
    assert "Traceback" not in call["err"] and "orch_entry" not in call["err"], call
    assert call["err"].startswith("orch is still updating: step 1 of 1, replacing orch"), call
    assert "Try again in a moment" in call["err"] and call["err"].count("\n") == 1, call
    assert (env / "orch_entry.py").read_text() == "NEW = True"  # the next try put the new orch over it


def test_a_missing_uv_is_not_called_too_old(monkeypatch, capsys, tmp_path):
    """ORCH-6558: orch said "this uv is too old" where there was no uv at all."""
    from orch import addons_tested

    (tmp_path / addons_tested._TESTED_PATH).parent.mkdir(parents=True)
    (tmp_path / addons_tested._TESTED_PATH).write_text("x==1\n")
    monkeypatch.setattr(addons, "repo", lambda: str(tmp_path))
    monkeypatch.setattr(addons, "_is_local", lambda r: True)
    monkeypatch.setattr(addons, "_which_uv", lambda: None)
    assert addons_tested._tested_flags([]) == []
    assert "too old" not in capsys.readouterr().out
