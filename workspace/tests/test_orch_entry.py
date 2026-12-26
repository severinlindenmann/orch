import contextlib
import os
import re
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import orch_entry
from orch import addons, winfinish


def test_paths_agree(monkeypatch, tmp_path):
    home = addons.real_home() / "toolhome"
    home.mkdir()
    monkeypatch.setenv("ORCH_HOME", str(home))
    monkeypatch.setattr(orch_entry, "real_home", addons.real_home)
    assert orch_entry.home_candidates() == addons.home_candidates()
    assert orch_entry.marker_path(tmp_path) == winfinish.marker_path(tmp_path)
    # Outside pytest's account-home fixture, verify the duplicated account lookup too.
    r = _entry(
        tmp_path,
        "import orch_entry; from orch import addons; assert orch_entry.real_home() == addons.real_home()",
        fake_home=False,
    )
    assert r.returncode == 0, r.stderr


def _entry(tmp_path, code, *, fake_home=True):
    env = dict(os.environ, ORCH_HOME=str(tmp_path))
    if fake_home:
        code = (
            "import orch_entry; from pathlib import Path; "
            f"orch_entry.real_home = lambda: Path({str(tmp_path.parent)!r}); " + code
        )
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=10)


@pytest.mark.parametrize(
    "case", ["normal", "outside", "home", "cwd", ".git", ".orch", ".agents", "world-writable", "symlink"]
)
def test_resolved_home_marker_blocks_entry(monkeypatch, tmp_path, case):
    top = addons.real_home()
    home = top / "tool"
    home.mkdir()
    if case == "outside":
        home = tmp_path
    elif case == "home":
        home = top
    elif case == "cwd":
        monkeypatch.chdir(home)
    elif case.startswith("."):
        (home / case).mkdir()
    elif case == "world-writable":
        if sys.platform == "win32":
            pytest.skip("POSIX permissions")
        home.chmod(0o777)
    elif case == "symlink":
        link = top / "link"
        try:
            link.symlink_to(home, target_is_directory=True)
        except OSError:
            if sys.platform != "win32":
                raise
            pytest.skip("symlinks require Windows privileges")
        home = link
    monkeypatch.setattr(orch_entry, "real_home", lambda: top)
    monkeypatch.setenv("ORCH_HOME", str(home))
    monkeypatch.delenv("ORCH_HOME_STRICT")  # a normal install: the account default is guarded too
    orch_entry.marker_path(home).write_text(str(os.getpid()))
    assert orch_entry.home_candidates() == [home.resolve(), (top / ".orch-tool").resolve()]
    assert orch_entry.main() == 3
    # The default remains guarded even when the override has no marker.
    orch_entry.marker_path(home).unlink()
    default = top / ".orch-tool"
    default.mkdir()
    orch_entry.marker_path(default).write_text(str(os.getpid()))
    assert orch_entry.main() == 3


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX home ownership")
@pytest.mark.parametrize("symlink", [False, True])
def test_foreign_home_owner_runs_normally(monkeypatch, symlink):
    top = addons.real_home()
    home = top / "tool"
    home.mkdir()
    override = home
    if symlink:
        override = top / "link"
        override.symlink_to(home, target_is_directory=True)
    orch_entry.marker_path(home).write_text(str(os.getpid()))
    original = Path.stat

    def foreign_stat(path, *args, **kwargs):
        result = original(path, *args, **kwargs)
        if path == home:
            return types.SimpleNamespace(st_mode=result.st_mode, st_uid=os.getuid() + 1)
        return result

    monkeypatch.setattr(Path, "stat", foreign_stat)
    monkeypatch.setattr(orch_entry, "real_home", lambda: top)
    monkeypatch.setenv("ORCH_HOME", str(override))
    monkeypatch.delenv("ORCH_HOME_STRICT")
    cli = types.ModuleType("orch.cli")
    cli.main = lambda: 17
    monkeypatch.setitem(sys.modules, "orch.cli", cli)
    assert orch_entry.home_candidates() == [(top / ".orch-tool").resolve()]
    assert orch_entry.main() == 17
    # Even with a foreign-owned override, the account default remains guarded.
    default = top / ".orch-tool"
    default.mkdir()
    orch_entry.marker_path(default).write_text(str(os.getpid()))
    assert orch_entry.main() == 3


def _strict_setup(monkeypatch, tmp_path):
    top = tmp_path / "account"
    (top / ".orch-tool").mkdir(parents=True)
    home = tmp_path / "lane"
    home.mkdir()
    monkeypatch.setattr(orch_entry, "real_home", lambda: top)
    monkeypatch.setenv("ORCH_HOME", str(home))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    cli = types.ModuleType("orch.cli")
    cli.main = lambda: 17
    monkeypatch.setitem(sys.modules, "orch.cli", cli)
    return top, home


def test_strict_home_ignores_real_home_marker(monkeypatch, tmp_path):
    """A lane's strict ORCH_HOME is not blocked by an update marker in the account's real ~/.orch-tool."""
    top, home = _strict_setup(monkeypatch, tmp_path)
    orch_entry.marker_path(top / ".orch-tool").write_text(str(os.getpid()))
    assert orch_entry.updating(top / ".orch-tool")  # the marker itself is live
    assert orch_entry.home_candidates() == [home.resolve()]
    assert addons.home_candidates() == [home.resolve()]
    assert orch_entry.main() == 17
    # non-strict: the account default is still a candidate and still blocks
    for off in ("", "0"):
        monkeypatch.setenv("ORCH_HOME_STRICT", off)
        assert orch_entry.home_candidates() == [home.resolve(), (top / ".orch-tool").resolve()]
        assert orch_entry.main() == 3


def test_strict_home_marker_still_blocks(monkeypatch, tmp_path):
    _, home = _strict_setup(monkeypatch, tmp_path)
    orch_entry.marker_path(home).write_text(str(os.getpid()))
    assert orch_entry.main() == 3


def test_strict_bad_home_has_no_candidates(monkeypatch, tmp_path):
    top, _ = _strict_setup(monkeypatch, tmp_path)
    monkeypatch.setenv("ORCH_HOME", str(tmp_path / "missing"))
    orch_entry.marker_path(top / ".orch-tool").write_text(str(os.getpid()))
    assert orch_entry.home_candidates() == []
    assert orch_entry.main() == 17


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX marker ownership")
@pytest.mark.parametrize("stage", ["lstat", "fstat"])
def test_foreign_marker_owner_runs_normally(monkeypatch, tmp_path, stage):
    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    original = Path.lstat if stage == "lstat" else os.fstat

    def foreign_stat(*args, **kwargs):
        result = original(*args, **kwargs)
        fields = list(result)
        fields[4] = os.getuid() + 1
        return os.stat_result(fields)

    monkeypatch.setattr(Path if stage == "lstat" else os, stage, foreign_stat)
    monkeypatch.setattr(orch_entry, "home_candidates", lambda: [tmp_path])
    cli = types.ModuleType("orch.cli")
    cli.main = lambda: 17
    monkeypatch.setitem(sys.modules, "orch.cli", cli)
    assert orch_entry.main() == 17


def test_live_marker_never_imports_orch(tmp_path):
    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    r = _entry(
        tmp_path,
        "import sys, orch_entry; code = orch_entry.main(); assert 'orch' not in sys.modules; sys.exit(code)",
    )
    assert r.returncode == 3
    assert r.stderr == "orch is still updating, try again in a moment.\n"


def test_live_marker_keeps_the_work_check_hook_silent(tmp_path):
    """ORCH-3068: the prompt and stop hook (work-check --hook) exit 0 with no words while orch updates."""
    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    run = "import sys, orch_entry; sys.argv = ['orch', {}]; sys.exit(orch_entry.main())"
    r = _entry(tmp_path, run.format("'work-check', '--hook', 'claude'"))
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    r = _entry(tmp_path, run.format("'work-check'"))
    assert r.returncode == 3


def test_live_marker_keeps_the_protected_check_hook_silent(tmp_path):
    """ORCH-5598: the before-command hook (protected-check --hook) exits 0, no words, while orch updates."""
    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    run = "import sys, orch_entry; sys.argv = ['orch', {}]; sys.exit(orch_entry.main())"
    r = _entry(tmp_path, run.format("'protected-check', '--hook', 'claude'"))
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    r = _entry(tmp_path, run.format("'protected-check'"))  # by hand: still says updating
    assert r.returncode == 3 and "still updating" in r.stderr


def test_live_marker_says_the_finishers_step_and_time(tmp_path):
    """ORCH-1794: while the finisher works, the answer names its step and how long it runs."""
    import json

    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    now = time.time()
    orch_entry.step_path(tmp_path).write_text(
        json.dumps(
            {
                "n": 3,
                "of": 4,
                "label": "running orch update --project-only",
                "since": now - 60,
                "began": now - 240,
            }
        )  # fmt: skip
    )
    r = _entry(tmp_path, "import sys, orch_entry; sys.exit(orch_entry.main())")
    assert r.returncode == 3
    assert "step 3 of 4, running orch update --project-only (60 s so far, 4 min in all)" in r.stderr
    assert str(tmp_path / "finish.log") in r.stderr and "Try again in a moment" in r.stderr
    orch_entry.step_path(tmp_path).write_text("{broken")  # a bad step file: the plain answer
    r = _entry(tmp_path, "import sys, orch_entry; sys.exit(orch_entry.main())")
    assert r.stderr == "orch is still updating, try again in a moment.\n"


@pytest.mark.parametrize(
    "stale",
    ["age", "future", "dead", "absent", "text", "pid1", "invalid", "huge", "long", "fifo", "link", "dir"],
)
def test_stale_marker_runs_cli_and_preserves_argv_and_exit(tmp_path, stale):
    mark = orch_entry.marker_path(tmp_path)
    if stale == "dead":
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        mark.write_text(str(p.pid))
    elif stale in {"age", "future"}:
        mark.write_text(str(os.getpid()))
        os.utime(mark, (time.time() + (900 if stale == "future" else -(orch_entry.MAX_AGE + 1)),) * 2)
    elif stale in {"text", "pid1", "invalid", "huge", "long"}:
        mark.write_bytes(
            {
                "text": b"starting",
                "pid1": b"1",
                "invalid": b"\xff",
                "huge": b"9" * 63,
                "long": str(os.getpid()).encode() + b" " * 64,
            }[stale]
        )
    elif stale == "fifo":
        if sys.platform == "win32":
            pytest.skip("POSIX FIFO")
        os.mkfifo(mark)
    elif stale == "link":
        target = tmp_path / "owner"
        target.write_text(str(os.getpid()))
        try:
            mark.symlink_to(target)
        except OSError:
            if sys.platform != "win32":
                raise
            pytest.skip("symlinks require Windows privileges")
    elif stale == "dir":
        mark.mkdir()
    r = _entry(
        tmp_path,
        "import sys, types, orch_entry; "
        "cli = types.ModuleType('orch.cli'); "
        "cli.main = lambda: 17 if sys.argv[1:] == ['start'] else 19; "
        "sys.modules['orch.cli'] = cli; sys.argv = ['orch', 'start']; "
        "sys.exit(orch_entry.main())",
    )
    assert r.returncode == 17, r.stderr
    assert not winfinish.updating(tmp_path)


@pytest.mark.parametrize("fail", [False, True])
def test_posix_marker_lifecycle(tmp_path, fail):
    with pytest.raises(ValueError) if fail else contextlib.nullcontext():
        with winfinish.replacing(tmp_path):
            assert orch_entry.updating(tmp_path)
            if fail:
                raise ValueError("boom")
    assert not orch_entry.marker_path(tmp_path).exists()
    line = winfinish.log_path(tmp_path).read_text(encoding="utf-8-sig").splitlines()[-1]  # BOM
    assert f"RESULT {'fail' if fail else 'ok'}:" in line
    assert re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", line)  # ORCH-3068: dated


def test_live_marker_with_json_prints_an_error_object(tmp_path):
    """ORCH-3398: `orch needs --json` while orch updates printed the words, not JSON; a script broke."""
    import json

    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    run = "import sys, orch_entry; sys.argv = ['orch', {}]; sys.exit(orch_entry.main())"
    r = _entry(tmp_path, run.format("'needs', '--json'"))
    assert r.returncode == 3
    data = json.loads(r.stdout)
    assert data == {"error": "orch is still updating, try again in a moment.", "updating": True}
    assert r.stderr == "orch is still updating, try again in a moment.\n"
    r = _entry(tmp_path, run.format("'needs'"))  # without --json stdout stays empty, as before
    assert r.returncode == 3 and r.stdout == ""


def test_command_waits_out_a_short_update(monkeypatch, tmp_path):
    """ORCH-3398: a command that starts during the package swap waits for it and then runs, not refuses."""
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        orch_entry.marker_path(tmp_path).write_text(str(holder.pid))
        monkeypatch.setattr(orch_entry, "home_candidates", lambda: [tmp_path])
        monkeypatch.setenv("ORCH_UPDATE_WAIT", "20")
        monkeypatch.setattr(sys, "argv", ["orch", "review", "list", "--json"])
        cli = types.ModuleType("orch.cli")
        cli.main = lambda: 17
        monkeypatch.setitem(sys.modules, "orch.cli", cli)
        import threading

        # the update ends while the command waits (reaped: a zombie still answers kill 0)
        threading.Timer(0.6, lambda: (holder.kill(), holder.wait())).start()
        began = time.monotonic()
        assert orch_entry.main() == 17
        assert 0.5 < time.monotonic() - began < 15
    finally:
        holder.kill()
        holder.wait()


def test_wait_ends_with_the_refusal_and_hooks_never_wait(monkeypatch, tmp_path):
    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    monkeypatch.setattr(orch_entry, "home_candidates", lambda: [tmp_path])
    monkeypatch.setenv("ORCH_UPDATE_WAIT", "0.5")
    monkeypatch.setattr(sys, "argv", ["orch", "ticket", "--help"])
    began = time.monotonic()
    assert orch_entry.main() == 3
    assert 0.4 < time.monotonic() - began < 5
    monkeypatch.setenv("ORCH_UPDATE_WAIT", "60")
    monkeypatch.setattr(sys, "argv", ["orch", "protected-check", "--hook", "claude"])
    began = time.monotonic()
    assert orch_entry.main() == 0  # ORCH-5598: a tool's hook is silent while orch updates
    assert time.monotonic() - began < 5  # and answers at once
    # a --hook call the entry does not know as a tool's hook (a flag before the word): refused, never waits
    monkeypatch.setattr(sys, "argv", ["orch", "--json", "protected-check", "--hook", "claude"])
    began = time.monotonic()
    assert orch_entry.main() == 3
    assert time.monotonic() - began < 5
    for bad, want in (("x", orch_entry.default_wait()), ("-3", 0.0), ("9999", 600.0)):
        monkeypatch.setenv("ORCH_UPDATE_WAIT", bad)
        assert orch_entry.wait_limit() == want


def test_stand_in_prints_json_with_json(tmp_path):
    import json

    src = tmp_path / "standin.py"
    src.write_text(orch_entry.stand_in_source(), encoding="utf-8")
    run = (
        "import sys, runpy; sys.argv = ['orch', 'needs', '--json']; "
        f"m = runpy.run_path({str(src)!r}); sys.exit(m['main']())"
    )
    r = subprocess.run([sys.executable, "-c", run], capture_output=True, text=True, timeout=10)
    assert r.returncode == 3
    assert json.loads(r.stdout)["updating"] is True


def test_windows_answers_at_once_while_the_finisher_replaces_orch(monkeypatch):
    """ORCH-4096 (R82 walk): on Windows a waiting orch ran from the tool folder the finisher must replace, so
    uv failed "Access is denied" halfway. There a call answers at once; elsewhere it waits out the swap."""
    monkeypatch.delenv("ORCH_UPDATE_WAIT", raising=False)
    monkeypatch.setattr(orch_entry.sys, "platform", "win32")
    assert orch_entry.wait_limit() == 0.0
    monkeypatch.setattr(orch_entry.sys, "platform", "darwin")
    assert orch_entry.wait_limit() == orch_entry.WAIT_S


def _stand_in(tmp_path, *argv):
    src = tmp_path / "standin.py"
    src.write_text(orch_entry.stand_in_source(), encoding="utf-8")
    run = (
        f"import sys, runpy; sys.argv = ['orch', *{list(argv)!r}]; "
        f"m = runpy.run_path({str(src)!r}); sys.exit(m['main']())"
    )
    env = dict(os.environ, ORCH_HOME=str(tmp_path), ORCH_HOME_STRICT="1")
    return subprocess.run(
        [sys.executable, "-I", "-S", "-c", run], capture_output=True, text=True, timeout=10, env=env
    )


def test_stand_in_says_the_finishers_step_like_orch_version(tmp_path):
    """ORCH-4096: while orch's package is missing, the stand-in gives the same one line as orch_entry: the
    finisher's step and time while it holds the marker, else what to do. Never a traceback."""
    import json

    orch_entry.marker_path(tmp_path).write_text(str(os.getpid()))
    now = time.time()
    step = {
        "n": 1,
        "of": 1,
        "label": "replacing orch: download and install",
        "since": now - 5,
        "began": now - 5,
    }
    orch_entry.step_path(tmp_path).write_text(json.dumps(step))
    r = _stand_in(tmp_path, "ticket", "list")
    want = orch_entry.still_updating([tmp_path])
    assert r.returncode == 3 and r.stdout == "" and r.stderr == want + "\n", r.stderr
    assert want.startswith("orch is still updating: step 1 of 1, replacing orch")
    orch_entry.marker_path(tmp_path).unlink()  # the finisher ended, orch's files are still missing
    r = _stand_in(tmp_path, "start", "--json")
    assert r.returncode == 3 and "Traceback" not in r.stderr and r.stderr.count("\n") == 1
    assert "last update did not finish" in r.stderr and "install orch again" in r.stderr
    assert json.loads(r.stdout)["error"] == r.stderr.strip()


_HALF = {
    "import": "raise ImportError(\"cannot import name 'x' from 'orch.updateinfo'\", name='orch.updateinfo')",
    "gone": "import orch.no_such_module_of_orch",
    "file": "open(Path(orch_entry.__file__).parent / 'orch' / 'no_such_file.py')",
    "mixed": "import orch.errors; orch.errors.no_such_name",
}


def _half(tmp_path, how, *argv, tool=True):
    """orch's console entry in a tool folder whose orch.cli fails like a half-replaced install."""
    if tool:
        (tmp_path / "uv-receipt.toml").write_text("")
    lines = [
        "import sys, types, orch_entry",
        "from pathlib import Path",
        f"orch_entry.real_home = lambda: Path({str(tmp_path.parent)!r})",
        "orch_entry.ensure_stand_in = lambda: None",
        f"sys.prefix = {str(tmp_path)!r}",
        "def main():",
        f"    {_HALF.get(how, how)}",
        "sys.modules['orch.cli'] = cli = types.ModuleType('orch.cli')",
        "cli.main = main",
        f"sys.argv = ['orch', *{list(argv)!r}]",
        "sys.exit(orch_entry.main())",
    ]
    return _entry(tmp_path, "\n".join(lines), fake_home=False)


@pytest.mark.parametrize("how", sorted(_HALF))
def test_a_half_replaced_orch_says_what_to_do_never_a_traceback(tmp_path, how):
    """ORCH-4916: orch update was killed while uv went on replacing the files: the marker counts for nothing
    once its process is gone, and orch status printed an ImportError and a FileNotFoundError."""
    r = _half(tmp_path, how, "status")
    assert r.returncode == 3 and r.stdout == "" and "Traceback" not in r.stderr, r.stderr
    assert "its last update did not finish" in r.stderr and "install orch again" in r.stderr
    assert len(r.stderr.strip().splitlines()) == 1


def test_a_half_replaced_orch_keeps_json_and_hooks_as_they_are_while_updating(tmp_path):
    import json

    r = _half(tmp_path, "import", "status", "--json")
    assert r.returncode == 3 and json.loads(r.stdout)["updating"] is True
    r = _half(tmp_path, "import", "work-check", "--hook", "claude")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


@pytest.mark.parametrize(
    ("how", "tool"),
    [("import", False), ("raise ImportError('no', name='yaml')", True), ("open('/no/such/file')", True)],
)
def test_any_other_error_keeps_its_traceback(tmp_path, how, tool):
    """A source checkout, another package's import and a missing file that is not orch's own are no update."""
    r = _half(tmp_path, how, "status", tool=tool)
    assert r.returncode == 1 and "Traceback" in r.stderr
