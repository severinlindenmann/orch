"""Runtime files in .orch/run/<name>/ (orch.runfiles, the one file every add-on with a service uses): a
workspace folder with spaces and umlauts, links refused, broken or hostile files read as "nothing there", and
the process checks failing safe."""

import errno
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from orch import runfiles

links = pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
fifos = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX only")
ps = pytest.mark.skipif(os.name == "nt", reason="ps is POSIX only")


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(runfiles, "WINDOWS", False)
    r = tmp_path / "Mein Büro" / "Kunde Zürich"
    (r / ".orch").mkdir(parents=True)
    return r


def test_run_dir_in_a_folder_with_spaces_and_umlauts_is_private(root):
    d = runfiles.run_dir(root, "demo")
    assert d == root / ".orch" / "run" / "demo" and d.is_dir()
    if os.name != "nt":
        assert oct(d.stat().st_mode & 0o777) == oct(0o700)
    assert runfiles.run_dir(root, "demo") == d  # a second run uses the same folder
    assert runfiles.in_orch_area(d) and runfiles.in_orch_area(d, root)
    assert not runfiles.in_orch_area(root) and not runfiles.in_orch_area(root / "elsewhere")


@links
def test_run_dir_refuses_links_and_files(root, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (root / ".orch" / "run").symlink_to(other)
    with pytest.raises(RuntimeError, match="symbolic link"):
        runfiles.run_dir(root, "demo")
    (root / ".orch" / "run").unlink()
    (root / ".orch" / "run").mkdir()
    (root / ".orch" / "run" / "demo").write_text("")
    with pytest.raises(RuntimeError, match="is not a folder"):
        runfiles.run_dir(root, "demo")
    (root / ".orch" / "run" / "demo").unlink()
    (root / ".orch" / "run" / "demo").symlink_to(other)
    with pytest.raises(RuntimeError, match="symbolic link"):
        runfiles.run_dir(root, "demo")
    assert list(other.iterdir()) == []


def test_json_round_trip_with_umlauts(root):
    d = runfiles.run_dir(root, "demo")
    runfiles.write_json(d / "server.json", {"dir": str(root), "pid": 4242})
    assert runfiles.read_json(d / "server.json") == {"dir": str(root), "pid": 4242}
    assert [p.name for p in d.iterdir()] == ["server.json"]  # no temp file left


def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp_file(root):
    d = runfiles.run_dir(root, "demo")
    runfiles.write_json(d / "server.json", {"pid": 1234})
    with pytest.raises(TypeError):
        runfiles.write_json(d / "server.json", {"pid": object()})
    assert runfiles.read_json(d / "server.json") == {"pid": 1234}
    assert [p.name for p in d.iterdir()] == ["server.json"]


@links
def test_write_replaces_a_link_and_never_writes_through_it(root, tmp_path):
    d = runfiles.run_dir(root, "demo")
    target = tmp_path / "victim.json"
    target.write_text("keep")
    (d / "server.json").symlink_to(target)
    assert runfiles.read_json(d / "server.json") is None
    runfiles.write_json(d / "server.json", {"pid": 7})
    assert target.read_text() == "keep"
    assert not (d / "server.json").is_symlink() and runfiles.read_json(d / "server.json") == {"pid": 7}


@pytest.mark.parametrize("content", [b"", b"{not json", b"[1, 2]", b'"text"', b"\xff\xfe"])
def test_broken_files_read_as_nothing(root, content):
    p = runfiles.run_dir(root, "demo") / "server.json"
    p.write_bytes(content)
    assert runfiles.read_json(p) is None


@fifos
def test_missing_files_folders_and_fifos_read_as_nothing_without_hanging(root):
    d = runfiles.run_dir(root, "demo")
    assert runfiles.read_json(d / "gone.json") is None
    (d / "dir.json").mkdir()
    assert runfiles.read_json(d / "dir.json") is None
    os.mkfifo(d / "pipe.json")
    got = []
    t = threading.Thread(target=lambda: got.append(runfiles.read_json(d / "pipe.json")), daemon=True)
    t.start()
    t.join(5)
    hung = t.is_alive()
    if hung:  # unblock the hung reader so the run goes on, then fail
        os.close(os.open(d / "pipe.json", os.O_WRONLY | os.O_NONBLOCK))
        t.join(5)
    assert not hung and got == [None]


@links
def test_append_refuses_a_link_and_remove_never_follows_one(root, tmp_path):
    d = runfiles.run_dir(root, "demo")
    target = tmp_path / "victim.log"
    target.write_text("keep")
    (d / "server.log").symlink_to(target)
    with pytest.raises(RuntimeError, match="symbolic link"):
        runfiles.open_append(d / "server.log")
    runfiles.remove(d / "server.log")
    runfiles.remove(d / "never-there.log")
    assert target.read_text() == "keep" and not (d / "server.log").exists()
    with runfiles.open_append(d / "server.log") as f:
        f.write("Grüße\n")
    assert (d / "server.log").read_text(encoding="utf-8") == "Grüße\n"


def test_posix_write_errors_name_the_folder(root, monkeypatch):
    d = runfiles.run_dir(root, "demo")

    def deny(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(runfiles.tempfile, "mkstemp", deny)
    with pytest.raises(RuntimeError, match="is not writable"):
        runfiles.write_json(d / "server.json", {})
    with monkeypatch.context() as m:
        m.setattr(runfiles.os, "open", deny)
        with pytest.raises(RuntimeError, match="is not writable"):
            runfiles.open_append(d / "server.log")


@pytest.mark.parametrize("pid", [None, "123", 1.0, True, 0, 1, -5, 2**31])
def test_a_pid_from_a_file_counts_only_when_it_is_a_real_pid(pid):
    assert not runfiles.valid_pid(pid)
    assert runfiles.alive(pid) is False
    assert runfiles.proc_start(pid) is None


@ps
def test_this_process_is_alive_and_has_a_start_and_command():
    assert runfiles.alive(os.getpid())
    assert runfiles.proc_start(os.getpid())
    assert "python" in runfiles.command(os.getpid()).lower()


@ps
@pytest.mark.parametrize("err", [OSError("no ps"), subprocess.TimeoutExpired("ps", 5)])
def test_a_failing_ps_means_unknown_never_a_crash(monkeypatch, err):
    def boom(*a, **k):
        raise err

    monkeypatch.setattr(runfiles, "_run", boom)
    assert runfiles.proc_start(os.getpid()) is None
    assert runfiles.command(os.getpid()) == ""


@ps
def test_an_empty_ps_answer_means_unknown(monkeypatch):
    monkeypatch.setattr(runfiles, "_run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "  \n", ""))
    assert runfiles.proc_start(os.getpid()) is None  # never ""


def test_runs_args_matches_whole_arguments_only():
    ws = "/Users/jürg/Mein Büro"
    cmd = f"/usr/bin/python3 -m orch_demo --dir {ws} serve"
    assert runfiles.runs_args(cmd, ["-m", "orch_demo", "--dir", ws, "serve"])
    assert runfiles.runs_args(cmd + " --quiet", ["--dir", ws, "serve"])
    assert not runfiles.runs_args(cmd, ["--dir", "/Users/jürg/Mein", "serve"])
    assert not runfiles.runs_args(cmd.replace("Büro", "Büro2"), ["--dir", ws, "serve"])


def test_folder_rights_change_only_inside_the_orch_folder(root):
    with pytest.raises(RuntimeError, match="not inside the workspace's .orch folder"):
        runfiles.mkdir_private(root / "x")
    assert runfiles.mkdir_private(root / ".orch" / "neu", root) is True
    assert runfiles.mkdir_private(root / ".orch" / "neu", root) is False
    runfiles.check_orch_area(root / ".orch" / "neu")


def test_no_add_on_carries_its_own_copy():
    addons = Path(__file__).resolve().parents[2] / "workspace-addons"
    assert [str(p) for p in addons.glob("*/src/*/runfiles.py")] == []


def test_another_workspaces_orch_folder_is_not_inside_this_one(tmp_path):
    a, b = tmp_path / "a ws", tmp_path / "b ws"
    (a / ".orch").mkdir(parents=True)
    (b / ".orch").mkdir(parents=True)
    assert runfiles.in_orch_area(a / ".orch" / "run", a)
    assert not runfiles.in_orch_area(b / ".orch" / "run", a)
    assert runfiles.in_orch_area(a / ".ORCH" / "x") == (os.path.normcase("A") == "a")  # one folder on Windows


def test_rights_are_never_given_on_a_file_swapped_in_for_the_folder(root, monkeypatch):
    calls = []
    monkeypatch.setattr(runfiles, "user_sid", lambda: "S-1-5-21-1")
    monkeypatch.setattr(runfiles, "_run", lambda cmd, **kw: calls.append(cmd))
    runfiles.grant_user(root / ".orch" / "gone", root)  # vanished before the grant: nothing to do
    (root / ".orch" / "f").write_text("x")
    with pytest.raises(RuntimeError, match="not a plain folder"):
        runfiles.grant_user(root / ".orch" / "f", root)
    assert calls == []


def test_a_file_in_place_of_the_folder_is_refused_plainly_on_windows_too(root, monkeypatch):
    """Listing it there raises NotADirectoryError, which is not the "made by an administrator" case."""
    monkeypatch.setattr(runfiles, "WINDOWS", True)
    monkeypatch.setattr(runfiles, "grant_user", lambda d, root=None: None)
    (root / ".orch" / "run").mkdir()
    (root / ".orch" / "run" / "demo").write_text("")
    with pytest.raises(RuntimeError, match="is not a folder"):
        runfiles.run_dir(root, "demo")


@fifos
def test_a_fifo_in_place_of_the_log_is_refused_never_waited_on(root):
    d = runfiles.run_dir(root, "demo")
    os.mkfifo(d / "server.log")
    with pytest.raises(RuntimeError, match="not a regular file"):
        runfiles.open_append(d / "server.log")
    reader = os.open(d / "server.log", os.O_RDONLY | os.O_NONBLOCK)  # with a reader the open itself works
    try:
        with pytest.raises(RuntimeError, match="not a regular file"):
            runfiles.open_append(d / "server.log")
    finally:
        os.close(reader)


def test_a_folder_in_place_of_the_log_is_refused(root):
    d = runfiles.run_dir(root, "demo")
    (d / "server.log").mkdir()
    with pytest.raises(RuntimeError, match="not a regular file"):
        runfiles.open_append(d / "server.log")


def test_a_full_disk_is_not_called_a_wrong_file(root, monkeypatch):
    d = runfiles.run_dir(root, "demo")

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as m, pytest.raises(OSError) as e:
        m.setattr(runfiles.os, "open", full)
        runfiles.open_append(d / "server.log")
    assert e.value.errno == errno.ENOSPC


def test_a_finished_process_is_not_alive():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not runfiles.alive(p.pid)


@ps
def test_process_start_is_the_same_text_in_every_language(monkeypatch):
    """fb20 / fb31: a service started under one Mac language and checked or stopped under another got a
    different start text for the same process, so `orch stop` said "nothing was running", deleted the
    records and left the service running."""
    seen = set()
    for loc in ("de_CH.UTF-8", "en_US.UTF-8", "en_GB.UTF-8", "C"):
        monkeypatch.setenv("LC_ALL", loc)
        monkeypatch.setenv("LANG", loc)
        seen.add(runfiles.proc_start(os.getpid()))
    assert len(seen) == 1 and None not in seen


@ps
def test_the_command_line_keeps_umlauts_without_a_locale(root, monkeypatch):
    """launchd and `env -i` give no locale: ps would print "ü" as "M-CM-<"."""
    for name in ("LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES"):
        monkeypatch.delenv(name, raising=False)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--dir", str(root)])
    try:
        assert runfiles.command(child.pid).endswith(f" --dir {root}")
    finally:
        child.kill()
        child.wait()
