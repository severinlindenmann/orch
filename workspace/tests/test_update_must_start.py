"""ORCH-6576: an installed update must show that it starts before the old orch goes. One that does not is
taken back, in words a person can read, and an update cut off by a power loss heals at the next orch call."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

import orch_entry
from orch import addons, autoupdate, keepold, updaterequest, winfinish
from orch import home as orch_home
from orch.errors import Refused

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX reinstall in place")

# A Python for the fake tool folder: `-m orch ...` runs the folder's orch.txt, `-m orch_files` its files.txt.
FAKE_PY = """#!/bin/sh
here="$(dirname "$0")"
echo "$ORCH_HOME $PWD $*" >> "$here/../../../calls.txt"
case "$*" in
  *entry_points*) echo orch_files; exit 0 ;;
  *orch_files*) . "$here/../files.txt" ;;
  *) . "$here/../orch.txt" ;;
esac
"""
BROKEN = "echo 'Traceback (most recent call last):' >&2; echo \"ImportError: no module 'gone'\" >&2; exit 1\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    env = tmp_path / "tools" / "orch-workspace"
    (env / "bin").mkdir(parents=True)
    (env / "bin" / "python").write_text(FAKE_PY)
    (env / "bin" / "python").chmod(0o755)
    (env / "orch.txt").write_text("echo old\n")
    (env / "files.txt").write_text("echo old\n")
    (env / "uv-receipt.toml").write_text("[tool]\nentrypoints = []\n")
    (env / "orch-install.json").write_text(orch_home.install_record_text("test", env))
    monkeypatch.setattr(orch_home.sys, "prefix", str(env))
    monkeypatch.setattr(orch_home, "_source_tree", lambda: False)
    monkeypatch.setattr(addons, "_tool_args", lambda e: ["tool", "install"])
    return env


def _uv_installs(monkeypatch, env, orch="echo new\n", files="echo new\n"):
    def run(args):
        (env / "orch.txt").write_text(orch)
        (env / "files.txt").write_text(files)

    monkeypatch.setattr(addons, "run_uv", run)


@posix
@pytest.mark.parametrize(
    ("new", "words"),
    [
        ({"orch": BROKEN}, "The new version of orch does not start on this computer"),
        ({"files": BROKEN}, "The new version of files does not start on this computer"),
    ],
)
def test_a_version_that_does_not_start_is_taken_back(env, monkeypatch, capsys, new, words):
    _uv_installs(monkeypatch, env, **new)
    with pytest.raises(Refused) as e:
        addons._install_tool([])
    assert str(e.value) == words + " - orch is still the old version."
    assert len(str(e.value)) <= 120  # the update page shows no more
    assert (env / "orch.txt").read_text() == (env / "files.txt").read_text() == "echo old\n"
    assert "ImportError" in capsys.readouterr().err  # the cause stays in the terminal and the update log
    log = winfinish.log_path(addons.home()).read_text()
    assert "the new orch does not start: Traceback" in log and "uv failed" not in log
    assert "RESULT fail: package reinstall: " + words in log
    assert sorted(p.name for p in env.parent.iterdir()) == ["orch-workspace"]
    assert not winfinish.updating(addons.home())


@posix
def test_a_version_that_starts_stays_also_with_an_add_on_that_never_started(env, monkeypatch):
    (env / "files.txt").write_text(BROKEN)  # broken before: no reason to refuse every later update
    _uv_installs(monkeypatch, env, files=BROKEN)
    addons._install_tool([])
    assert (env / "orch.txt").read_text() == "echo new\n"
    assert sorted(p.name for p in env.parent.iterdir()) == ["orch-workspace"]


@posix
def test_the_new_version_tries_on_a_copy_of_the_settings(env, monkeypatch, tmp_path):
    """A version that rewrites the settings and then breaks leaves the person's as they were."""
    home = addons.home()
    home.mkdir(parents=True, exist_ok=True)
    (home / "addons.json").write_text("[]")
    spoils = 'test "$(cat "$ORCH_HOME/addons.json")" = "[]" || exit 7\n'
    spoils += 'echo spoiled > "$ORCH_HOME/addons.json"; echo x > "$ORCH_HOME/new.db"; echo x > here\n'
    _uv_installs(monkeypatch, env, orch=spoils + BROKEN)
    with pytest.raises(Refused, match="still the old version"):
        addons._install_tool([])
    assert (home / "addons.json").read_text() == "[]"
    assert not (home / "new.db").exists() and not list(home.glob("start-check-*"))
    assert str(home) + " " not in (tmp_path / "calls.txt").read_text()


@posix
def test_a_stopped_update_puts_the_old_orch_back(env, monkeypatch):
    def run(args):
        (env / "orch.txt").unlink()
        raise KeyboardInterrupt

    monkeypatch.setattr(addons, "run_uv", run)
    with pytest.raises(KeyboardInterrupt):
        addons._install_tool([])
    assert (env / "orch.txt").read_text() == "echo old\n"


@posix
def test_a_full_disk_leaves_no_half_copy_and_says_so(env, monkeypatch):
    def full(src, dst):
        raise OSError(28, "No space left on device", str(dst))

    monkeypatch.setattr(keepold, "_copy_if_there", full)
    monkeypatch.setattr(addons, "run_uv", lambda a: pytest.fail("nothing may be replaced"))
    with pytest.raises(Refused, match="The disk is full - orch is still the old version"):
        addons._install_tool([])
    assert sorted(p.name for p in env.parent.iterdir()) == ["orch-workspace"]


def _cut_off(env, age=3600):
    """A power loss after uv replaced orch: the copy is there, the new orch is broken, no marker counts."""
    keepold.backup_tool(env, [])
    (env / "orch.txt").write_text(BROKEN)
    state = env.parent / "orch-workspace.orch-backup-bin" / "state.json"
    os.utime(state, (time.time() - age,) * 2)


@posix
def test_after_a_power_loss_the_version_before_is_put_back(env, monkeypatch):
    _cut_off(env)
    assert orch_entry.put_back_unfinished() is True
    assert (env / "orch.txt").read_text() == "echo old\n"
    assert sorted(p.name for p in env.parent.iterdir()) == ["orch-workspace"]
    assert orch_entry.put_back_unfinished() is False  # once


@posix
@pytest.mark.parametrize("age", [30, 30 * 86400])
def test_a_copy_too_fresh_or_too_old_is_left_alone(env, age):
    _cut_off(env, age)  # fresh: uv may still be at work; old: not the version before any more
    assert orch_entry.put_back_unfinished() is False
    assert (env / "orch.txt").read_text() == BROKEN


@posix
def test_a_half_deleted_copy_is_never_put_back(env, monkeypatch):
    _cut_off(env)
    seen = []
    monkeypatch.setattr(
        keepold._shutil, "rmtree", lambda p, **k: seen.append(os.path.exists(keepold._state_file(p)))
    )
    keepold.discard_backup({"bak": str(env) + ".orch-backup"})
    assert seen and not any(seen)  # the state file went before the first folder


ENTRY = """
import sys, types, orch_entry
from pathlib import Path
orch_entry.real_home = lambda: Path(sys.argv[1])
orch_entry.ensure_stand_in = lambda: None
orch_entry.run_again = lambda argv: (print("again", argv), sys.exit(0))
sys.prefix = sys.argv[2]
sys.modules["orch.cli"] = None  # the import fails, and not with one of orch's own names
sys.argv = ["orch", "status"]
sys.exit(orch_entry.main())
"""


@posix
def test_the_next_orch_call_heals_and_goes_on(env, tmp_path):
    clean = {k: v for k, v in os.environ.items() if k != "ORCH_HOME"}
    argv = [sys.executable, "-c", ENTRY, str(tmp_path / "nobody"), str(env)]
    r = subprocess.run(argv, capture_output=True, text=True, env=clean)
    assert r.returncode != 0 and "again" not in r.stdout  # nothing to put back: the error stays
    _cut_off(env)
    r = subprocess.run(argv, capture_output=True, text=True, env=clean)
    assert r.stdout.strip() == "again ['status']", r.stderr
    assert (env / "orch.txt").read_text() == "echo old\n"


@posix
def test_the_stand_in_heals_too(env, tmp_path):
    _cut_off(env)
    stand = tmp_path / "stand" / "orch_entry.py"
    stand.parent.mkdir()
    stand.write_text(orch_entry.stand_in_source())
    code = (
        f"import sys; sys.path.insert(0, {str(stand.parent)!r}); import orch_entry as o\n"
        "from pathlib import Path\n"
        f"o.real_home = lambda: Path({str(tmp_path / 'nobody')!r}); sys.prefix = {str(env)!r}\n"
        "o.run_again = lambda argv: (print('again', argv), sys.exit(0))\n"
        "sys.argv = ['orch', 'status']; o.main()"
    )
    clean = {k: v for k, v in os.environ.items() if k != "ORCH_HOME"}
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, env=clean)
    assert r.stdout.strip() == "again ['status']", r.stderr


@posix
@pytest.mark.parametrize("broken", [True, False])
def test_the_windows_finisher_asks_the_same(env, tmp_path, broken):
    """The finisher is plain Python: here it runs with the same fake tool folder. Its services come back."""
    new = BROKEN if broken else "echo new\n"
    code = "import sys; open(sys.argv[1], 'w').write(sys.argv[2])"
    job = {
        "py": str(env / "bin" / "python"),
        "uv": [sys.executable, "-c", code, str(env / "orch.txt"), new],
        "free": [],
        "wait": 5,
        "uv_timeout": 30,
        "registry": [str(tmp_path / "addons.json"), "[]"],
        "then": [],
        "backup": {"env": str(env), "bins": []},
        "services": [str(tmp_path)],
        "stop_delay": 0,
        "log": str(tmp_path / "finish.log"),
        "done": "orch updated",
        "pending": str(tmp_path / "finish.pending"),
    }
    (tmp_path / "finish.pending").write_text("1")
    (tmp_path / "finish.py").write_text(winfinish.FINISHER, encoding="utf-8")
    (tmp_path / "job.json").write_text(json.dumps(job))
    r = subprocess.run([sys.executable, "-I", str(tmp_path / "finish.py"), str(tmp_path / "job.json")])
    log = (tmp_path / "finish.log").read_text(encoding="utf-8-sig")
    assert r.returncode == int(broken), log
    assert (env / "orch.txt").read_text() == ("echo old\n" if broken else new)
    assert (tmp_path / "addons.json").exists() is not broken
    assert "started the services in" in log
    assert sorted(p.name for p in env.parent.iterdir()) == ["orch-workspace"]
    if broken:
        assert "ImportError" in log
        words = "The new version of orch does not start on this computer - orch is still the old version."
        assert winfinish.fail_reason_since(tmp_path, 0) == words


@posix
def test_a_disk_that_fills_during_the_check_is_named(env, monkeypatch):
    asked = []

    def starts(py, home, beat):
        asked.append(1)
        if len(asked) > 1:
            raise OSError(28, "No space left on device")
        return {"orch": {}, "addons": {}}

    monkeypatch.setattr(winfinish, "starts", starts)
    _uv_installs(monkeypatch, env)
    with pytest.raises(Refused, match="The disk is full - orch is still the old version"):
        addons._install_tool([])
    assert (env / "orch.txt").read_text() == "echo old\n"


@posix
def test_a_power_loss_during_the_put_back_heals_later(env):
    _cut_off(env)
    state = env.parent / "orch-workspace.orch-backup-bin" / "state.json"
    taken = state.with_name("state.json.taken")
    state.rename(taken)
    os.utime(taken)  # whoever took it has only just started
    assert orch_entry.put_back_unfinished() is False
    os.utime(taken, (time.time() - 3600,) * 2)
    assert orch_entry.put_back_unfinished() is True
    assert (env / "orch.txt").read_text() == "echo old\n"


@posix
def test_the_windows_finisher_changes_nothing_when_it_cannot_check(env, tmp_path):
    (tmp_path / "file").write_text("")  # no folder for the check can be made below a file
    job = {
        "py": str(env / "bin" / "python"),
        "uv": [sys.executable, "-c", "raise SystemExit('nothing may be replaced')"],
        "free": [],
        "wait": 5,
        "uv_timeout": 30,
        "registry": [str(tmp_path / "addons.json"), "[]"],
        "then": [],
        "backup": {"env": str(env), "bins": []},
        "services": [],
        "stop_delay": 0,
        "log": str(tmp_path / "finish.log"),
        "done": "orch updated",
        "pending": str(tmp_path / "file" / "finish.pending"),
    }
    (tmp_path / "finish.py").write_text(winfinish.FINISHER, encoding="utf-8")
    (tmp_path / "job.json").write_text(json.dumps(job))
    r = subprocess.run([sys.executable, "-I", str(tmp_path / "finish.py"), str(tmp_path / "job.json")])
    log = (tmp_path / "finish.log").read_text(encoding="utf-8-sig")
    assert r.returncode == 1, log
    assert "RESULT fail:" in log and "nothing may be replaced" not in log
    assert (env / "orch.txt").read_text() == "echo old\n"


def test_the_automatic_update_does_not_take_the_same_broken_version_again(tmp_path, monkeypatch):
    reason = "The new version of orch does not start on this computer - orch is still the old version."
    monkeypatch.setattr(autoupdate, "_fail_reason", lambda root: reason)
    monkeypatch.setattr(autoupdate, "_update_under_way", lambda: False)
    addons._save_installed("a" * 40, 33)
    st = {"attempt": {"at": 1, "from_sha": "a" * 40, "to_sha": "b" * 40, "ref": "main", "to": "orch 34"}}
    assert autoupdate._settle(tmp_path, st, time.time()) == "failed"
    assert st["failed_sha"] == "b" * 40


def test_the_other_computer_hears_why():
    text = updaterequest.result_text(False, "orch 33", None, "The new version of orch does not start. ")
    assert "does not start" in text and "Still on orch 33." in text
    assert ".." not in updaterequest.result_text(False, "orch 33", None, "It broke.")
