"""The watcher's runtime files in .orch/run/factory/ and how a running watcher is found again (R1.6, R8.4)."""

import json
import os
import sys

import pytest
from conftest import needs_links, posix_only
from orch import runfiles

from orch_factory import service

FOLDER = "Mein Ordner ü"


@pytest.fixture
def odd_ws(ws, tmp_path, monkeypatch):
    """A workspace in a folder with a space and an umlaut, run without any locale (launchd, `env -i`, a service)."""
    root = tmp_path / FOLDER / "Kunden Ä"
    (root / ".orch").mkdir(parents=True)
    monkeypatch.setenv("ORCH_ROOT", str(root))
    for name in ("LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES"):
        monkeypatch.delenv(name, raising=False)
    return root


def test_watcher_in_a_folder_with_spaces_and_umlauts_is_found_again(odd_ws):
    pid = service.start(odd_ws)
    try:
        assert service.running_pid(odd_ws) == pid
        assert service.running_pid(odd_ws, clean=False) == pid
    finally:
        assert service.stop(odd_ws) == "stopped"
    assert service.running_pid(odd_ws, clean=False) is None


def test_a_watcher_that_is_still_alive_after_the_stop_is_not_called_stopped(ws, monkeypatch, capsys):
    """ORCH-5542: the stop signal was refused, the watcher lives: stop says so, exits 1 and keeps the record,
    so status still shows it and the next stop ends it."""
    from orch_factory import cli

    pid = service.start(ws)
    record = ws / ".orch" / "run" / "factory" / service.RECORD
    try:
        with monkeypatch.context() as m:
            m.setattr(service, "STOP_WAIT", 0.3)
            m.setattr(service, "_end", lambda root, rec, pid: None)  # what a refused os.kill leaves behind
            with pytest.raises(service.StillRunning, match=f"pid {pid}.*still running"):
                service.stop(ws)
            assert service.alive(pid) and record.exists()
            assert service.running_pid(ws) == pid
            assert cli.main(["--dir", str(ws), "stop", "--json"]) == 1
            out = json.loads(capsys.readouterr().out.splitlines()[-1])
            assert out["stopped"] is False and "still running" in out["error"]
            assert record.exists()
    finally:
        assert service.stop(ws) == "stopped"
    assert not service.alive(pid) and not record.exists()


def test_a_stop_the_core_could_not_carry_out_keeps_the_record(ws, monkeypatch):
    """ORCH-5542: Windows refused to end the process (the core's stop raises): never 'stopped', record kept."""

    def refused(root, rec, pid):
        raise RuntimeError("The service could not be stopped. Try again in a moment.")

    pid = service.start(ws)
    try:
        with monkeypatch.context() as m:
            m.setattr(service, "_end", refused)
            with pytest.raises(service.StillRunning, match="could not be stopped. Try again in a moment."):
                service.stop(ws)
            assert service.running_pid(ws) == pid
    finally:
        assert service.stop(ws) == "stopped"


@needs_links
def test_run_dir_refuses_a_linked_or_wrong_run_folder(ws, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (ws / ".orch" / "run").symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match="symbolic link"):
        runfiles.run_dir(ws, "factory")
    assert service.running_pid(ws) is None  # the view never crashes on it
    with pytest.raises(RuntimeError, match="symbolic link"):  # refused with what to do, nothing signalled
        service.stop(ws)
    assert list(outside.iterdir()) == []
    (ws / ".orch" / "run").unlink()
    (ws / ".orch" / "run").mkdir()
    (ws / ".orch" / "run" / "factory").write_text("a file, not a folder")
    with pytest.raises(RuntimeError, match="not a folder"):
        runfiles.run_dir(ws, "factory")


def test_status_and_stop_with_nothing_recorded(ws):
    assert service.running_pid(ws) is None
    assert service.page_url(ws) is None
    assert service.stop(ws) == "not running"
    service.forget(ws, None)  # nothing to forget, nothing raised


def test_announce_needs_the_nonce_from_start(ws, monkeypatch):
    monkeypatch.delenv(service.NONCE_ENV, raising=False)
    assert service.announce(ws) is None
    monkeypatch.setenv(service.NONCE_ENV, "not-a-nonce")
    assert service.announce(ws) is None
    assert not (ws / ".orch" / "run" / "factory" / "factory.json").exists()


def test_forget_leaves_another_watchers_record(ws):
    d = runfiles.run_dir(ws, "factory")
    rec = {"pid": os.getpid() + 1, "nonce": "d" * 32, "started": "x"}
    runfiles.write_json(d / "factory.json", rec)
    service.forget(ws, "d" * 32)  # same nonce, other pid: not ours
    service.forget(ws, "e" * 32)
    assert runfiles.read_json(d / "factory.json") == rec


@posix_only
def test_start_lock_refuses_something_that_is_not_a_file(ws):
    d = runfiles.run_dir(ws, "factory")
    os.mkfifo(d / "start.lock")
    with pytest.raises(RuntimeError, match="not a regular file"):
        service.start(ws, wait=0.3)


@posix_only
def test_a_watcher_that_dies_at_once_is_reported_with_the_log(ws, tmp_path, monkeypatch):
    dead = tmp_path / "dead-python"
    dead.write_text("#!/bin/sh\necho 'boom' >&2\nexit 3\n")
    dead.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(dead))
    with pytest.raises(RuntimeError, match=r"did not start\. See \.orch/run/factory/factory\.log"):
        service.start(ws, wait=0.3)
    assert "boom" in (ws / ".orch" / "run" / "factory" / "factory.log").read_text()
    assert service.running_pid(ws, clean=False) is None
