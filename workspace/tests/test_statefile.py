"""orch.statefile: the one state-file helper add-ons share (ORCH-3851 A)."""

import json
import os
import subprocess
import sys
import threading

import pytest

from orch import procs, statefile


def test_read_json_skips_a_byte_order_mark_and_keeps_letters(tmp_path):
    p = tmp_path / "state.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"name": "Ístvan Müller"}, ensure_ascii=False).encode())
    assert statefile.read_json(p) == {"name": "Ístvan Müller"}


def test_read_json_missing_is_the_default_without_a_note(tmp_path):
    notes: list[str] = []
    assert statefile.read_json(tmp_path / "none.json", notes=notes) == {}
    assert statefile.read_json(tmp_path / "none.json", [], kind=list) == []
    assert notes == []


def test_read_json_default_is_a_fresh_dict_each_time(tmp_path):
    a = statefile.read_json(tmp_path / "none.json")
    a["x"] = 1
    assert statefile.read_json(tmp_path / "none.json") == {}


@pytest.mark.parametrize(
    "raw, why",
    [(b"{half", "not valid JSON"), (b"\xff\xfe", "not valid JSON"), (b"[1, 2]", "not the expected shape")],
)
def test_read_json_broken_gives_default_and_one_note(tmp_path, raw, why):
    p = tmp_path / "state.json"
    p.write_bytes(raw)
    notes: list[str] = []
    assert statefile.read_json(p, notes=notes) == {}
    assert len(notes) == 1 and why in notes[0] and "state.json" in notes[0]


def test_read_json_too_big_and_kind_none(tmp_path):
    p = tmp_path / "big.json"
    p.write_text(json.dumps(["x" * 50]))
    notes: list[str] = []
    assert statefile.read_json(p, None, kind=None, max_bytes=10, notes=notes) is None
    assert "too big" in notes[0]
    assert statefile.read_json(p, kind=None) == ["x" * 50]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need rights on Windows")
def test_read_json_never_follows_a_link(tmp_path):
    (tmp_path / "real.json").write_text('{"a": 1}')
    (tmp_path / "state.json").symlink_to(tmp_path / "real.json")
    notes: list[str] = []
    assert statefile.read_json(tmp_path / "state.json", notes=notes) == {}
    assert "link" in notes[0]


def test_write_json_round_trip_and_no_temp_left(tmp_path):
    p = tmp_path / "sub" / "state.json"
    statefile.write_json(p, {"name": "Í", "n": 1}, fsync=True)
    assert p.read_bytes().decode("utf-8") == '{\n  "name": "Í",\n  "n": 1\n}\n'
    statefile.write_json(p, {"n": 2}, indent=None)
    assert statefile.read_json(p) == {"n": 2}
    assert [x.name for x in p.parent.iterdir()] == ["state.json"]


def test_write_text_keeps_crlf(tmp_path):
    p = tmp_path / "s.toml"
    statefile.write_text(p, "a = 1\r\nb = 2\r\n")
    assert p.read_bytes() == b"a = 1\r\nb = 2\r\n"


def test_windows_busy_target_is_waited_out(tmp_path, monkeypatch):
    """A fake Windows reader holds the target: os.replace refuses twice, the third try lands."""
    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    real, calls = os.replace, []

    def busy_replace(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(13, "The process cannot access the file")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", busy_replace)
    p = tmp_path / "state.json"
    statefile.write_json(p, {"ok": True})
    assert len(calls) == 3 and statefile.read_json(p) == {"ok": True}
    assert [x.name for x in tmp_path.iterdir()] == ["state.json"]


def test_windows_busy_for_too_long_raises_and_leaves_no_temp(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    monkeypatch.setattr(procs, "FILE_BUSY_SECONDS", 0.05)

    def always_busy(src, dst):
        raise PermissionError(13, "busy")

    monkeypatch.setattr(os, "replace", always_busy)
    with pytest.raises(PermissionError):
        statefile.write_json(tmp_path / "state.json", {"ok": True})
    assert list(tmp_path.iterdir()) == []


def test_elsewhere_a_permission_error_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(procs, "_FILE_BUSY", False)
    calls = []

    def refuse(src, dst):
        calls.append(1)
        raise PermissionError(13, "denied")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(PermissionError):
        statefile.write_json(tmp_path / "state.json", {})
    assert calls == [1]


# ---- the lock ---------------------------------------------------------------------------------------------


def test_lock_names_its_holder_and_is_removed_after(tmp_path):
    lock = tmp_path / "x" / ".lock"
    with statefile.locked(lock):
        assert lock.read_bytes().startswith(f"{os.getpid()} ".encode())
    assert not lock.exists()


def test_lock_busy_while_a_live_holder_has_it(tmp_path):
    lock = tmp_path / ".lock"
    with statefile.locked(lock), pytest.raises(statefile.Busy, match="Try again"):
        with statefile.locked(lock, wait=0.1):
            pass


def test_lock_raises_the_callers_error(tmp_path):
    class Refused(Exception):
        pass

    lock = tmp_path / ".lock"
    with statefile.locked(lock), pytest.raises(Refused, match="busy now"):
        with statefile.locked(lock, wait=0.05, busy="busy now", error=Refused):
            pass


def test_lock_of_a_dead_holder_is_taken_at_once(tmp_path, monkeypatch):
    lock = tmp_path / ".lock"
    lock.write_bytes(b"999999 2020-01-01T00:00:00Z dead")
    monkeypatch.setattr(procs, "owner_dead", lambda text, age=None: text.startswith("999999"))
    with statefile.locked(lock, wait=1.0):
        assert lock.read_bytes().startswith(f"{os.getpid()} ".encode())
    assert not lock.exists()


def test_an_old_lock_of_a_live_holder_stays_without_an_age_limit(tmp_path):
    lock = tmp_path / ".lock"
    lock.write_bytes(procs.lock_token())  # this process: alive
    os.utime(lock, (1, 1))  # very old
    with pytest.raises(statefile.Busy):
        with statefile.locked(lock, wait=0.1):
            pass
    with statefile.locked(lock, wait=1.0, stale_after=60):  # with an age limit it is taken over
        pass


def test_a_holder_never_removes_a_successors_lock(tmp_path):
    lock = tmp_path / ".lock"
    with statefile.locked(lock):
        lock.write_bytes(b"someone else")  # our lock was taken over while we held it
    assert lock.read_bytes() == b"someone else"


def test_lock_lets_one_writer_at_a_time(tmp_path):
    lock, p = tmp_path / ".lock", tmp_path / "n.json"
    statefile.write_json(p, {"n": 0})

    def bump():
        for _ in range(20):
            with statefile.locked(lock, wait=10):
                d = statefile.read_json(p)
                d["n"] += 1
                statefile.write_json(p, d)

    threads = [threading.Thread(target=bump) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert statefile.read_json(p) == {"n": 80}


def test_read_json_waits_out_a_file_being_renamed_into_place(tmp_path, monkeypatch):
    # ORCH-4343: on Windows, open refuses for a moment while a writer renames a new file over the target;
    # a reader then said "damaged". It waits like the writer does, and still gives up after the wait.
    p = tmp_path / "s.json"
    p.write_text('{"a": 1}', encoding="utf-8")
    real_open, refusals = os.open, []

    def busy_open(path, *a, **k):
        if str(path) == str(p) and len(refusals) < 3:
            refusals.append(1)
            raise PermissionError(13, "Access is denied")
        return real_open(path, *a, **k)

    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    monkeypatch.setattr(os, "open", busy_open)
    notes: list[str] = []
    assert statefile.read_json(p, None, notes=notes) == {"a": 1}
    assert len(refusals) == 3 and notes == []

    monkeypatch.setattr(procs, "FILE_BUSY_SECONDS", 0.05)

    def always_busy(*a, **k):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "open", always_busy)
    assert statefile.read_json(p, None, notes=notes) is None
    assert notes and "Access is denied" in notes[0]


def test_a_lock_a_full_disk_refuses_leaves_no_file_behind(tmp_path, monkeypatch):
    """ORCH-5551: the empty lock file stayed, and the next caller waited for a holder that never was."""
    import errno

    def full(fd, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    lock = tmp_path / "x.lock"
    with monkeypatch.context() as m:
        m.setattr(statefile.os, "write", full)
        with pytest.raises(OSError, match="No space left"), statefile.locked(lock):
            raise AssertionError("never held")
    assert not lock.exists()
    with statefile.locked(lock, wait=0):
        assert lock.exists()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no pipes in folders on Windows")
def test_a_pipe_in_place_of_the_file_is_no_file_and_nobody_waits(tmp_path):
    """Opening a pipe waits until somebody writes: `orch lock` stood still for ever (ORCH-6536)."""
    os.mkfifo(tmp_path / "state.json")
    code = (
        "import sys; from orch import statefile; n = []; print(statefile.read_json(sys.argv[1], notes=n), n)"
    )
    argv = [sys.executable, "-c", code, str(tmp_path / "state.json")]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=20)
    assert r.stdout.startswith("{} ") and "it is not a file" in r.stdout, r
