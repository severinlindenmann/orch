"""The run folder, site list file and the helper's channel: hand-edited files, odd folder names, dead brokers."""

import json
import os
import shutil
import sys
import tempfile
import threading
import time

import pytest

from orch_browse import channel, paths

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Unix socket path and 0700 folders")


@pytest.mark.parametrize(
    "text",
    [
        '["example.com"]',  # a plain list, not the {"sites": [...]} file
        '{"sites": "example.com"}',
        '{"sites": ["example.com", 5]}',
        '{"sites": [null]}',
        "null",
    ],
)
def test_a_hand_edited_site_list_of_the_wrong_shape_is_damaged_not_a_crash(ws, text):
    f = paths.sites_file(ws, "t_abc123")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        paths.load_sites(ws, "t_abc123")


def test_site_list_round_trip_in_a_workspace_with_spaces_and_umlauts(tmp_path):
    root = tmp_path / "Mein Ordner Ünterlagen" / "ws"
    paths.save_sites(root, "t_abc123", ["docs.python.org", "example.com", "example.com"])
    assert paths.load_sites(root, "t_abc123") == ["docs.python.org", "example.com"]
    assert not list(paths.sites_file(root, "t_abc123").parent.glob("*.tmp"))
    # Missing is an empty list, never an error.
    assert paths.load_sites(root, "t_other") == []


def test_a_crlf_site_list_from_windows_reads_the_same(ws):
    f = paths.sites_file(ws, "t_abc123")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b'{\r\n "sites": [\r\n  "Example.com"\r\n ]\r\n}\r\n')
    assert paths.load_sites(ws, "t_abc123") == ["example.com"]


def test_a_damaged_state_file_reads_as_no_state(tmp_path):
    assert paths.read_state(tmp_path) == {}
    (tmp_path / "state.json").write_text("{ half", encoding="utf-8")
    assert paths.read_state(tmp_path) == {}
    paths.write_state(tmp_path, {"state": "open", "why": "für Tests"})
    assert paths.read_state(tmp_path) == {"state": "open", "why": "für Tests"}


@posix_only
def test_run_folder_is_private_even_with_spaces_and_umlauts(tmp_path):
    run = paths.run_dir(tmp_path / "Dokumente Müller", "t_abc123")
    assert run.is_dir() and (run.stat().st_mode & 0o777) == 0o700
    shots = paths.shots_dir(tmp_path / "Dokumente Müller", "t_abc123")
    assert (shots.stat().st_mode & 0o777) == 0o700


@posix_only
def test_socket_path_counts_bytes_not_characters(tmp_path, monkeypatch):
    """macOS allows 104 bytes: an umlaut takes two, so a folder short in characters can still be too long."""
    monkeypatch.setattr(paths, "SOCK_MAX", len(os.fsencode(tmp_path)) + 30)
    short_run = tmp_path / "abc"
    assert paths.socket_path(short_run) == short_run / "b.sock"
    run = tmp_path / ("ü" * 14)  # 14 characters but 28 bytes: with "/b.sock" over the limit in bytes only
    assert len(str(run / "b.sock")) <= paths.SOCK_MAX < len(os.fsencode(run / "b.sock"))
    got = paths.socket_path(run)
    assert got.parent == paths.Path(tempfile.gettempdir()) / got.parent.name and got.suffix == ".sock"
    assert paths.socket_path(run) == got  # the same run always gets the same socket


@posix_only
def test_channel_round_trip_from_a_long_umlaut_folder(tmp_path):
    run = paths.run_dir(tmp_path / ("Geschäftsunterlagen Überblick " * 3) / "ws", "t_abc123")
    assert len(os.fsencode(run / "b.sock")) > paths.SOCK_MAX
    listener, _wake = channel.listen(run)
    try:
        assert (run / "channel.json").stat().st_mode & 0o777 == 0o600
        got = []

        def serve():
            got.append(r := channel.accept(listener))
            if r:
                channel.answer(r[0], True, f"{r[1]}:{','.join(r[2])}")

        t = threading.Thread(target=serve)
        t.start()
        assert channel.call(run, "look", ["ä b", "2"], timeout=10) == {"ok": True, "out": "look:ä b,2"}
        t.join(10)
    finally:
        channel.close(listener, run)
        paths.forget_run(run)
    assert not (run / "channel.json").exists()
    assert not paths.socket_path(run).exists()


def test_no_broker_means_no_answer_and_no_watch(tmp_path):
    assert channel.call(tmp_path, "ping", [], timeout=1) is None
    assert list(channel.watch(tmp_path, stop_after=0.1)) == []
    (tmp_path / "channel.json").write_text("{ half", encoding="utf-8")
    assert channel.call(tmp_path, "ping", [], timeout=1) is None
    assert channel.stop(tmp_path, "g1") is None and channel.person(tmp_path, "who", []) is None


@posix_only
def test_a_broker_that_died_leaves_no_hang(tmp_path):
    run = paths.run_dir(tmp_path, "t_abc123")
    listener, _wake = channel.listen(run)
    listener.close()  # the broker is gone; its channel.json stays behind
    assert (run / "channel.json").exists()
    assert channel.call(run, "ping", [], timeout=1) is None
    assert list(channel.watch(run, stop_after=0.1)) == []


@pytest.mark.parametrize(
    "raw",
    [b"not json", b"[1, 2]", b'{"cmd": "look", "args": 5}', b'{"cmd": "wake"}'],
)
def test_odd_or_wake_requests_are_dropped(tmp_path, raw):
    from multiprocessing.connection import Client

    listener, _wake = channel.listen(tmp_path)
    info = json.loads((tmp_path / "channel.json").read_text(encoding="utf-8"))
    got = []
    t = threading.Thread(target=lambda: got.append(channel.accept(listener)))
    t.start()
    try:
        with Client(info["address"], family=info["family"], authkey=bytes.fromhex(info["key"])) as c:
            c.send_bytes(raw)
            t.join(10)
    finally:
        channel.close(listener, tmp_path)
    assert got == [None]


def test_args_are_text_and_never_cut(tmp_path):
    """ORCH-3854: the broker kept the first 20 words and dropped the rest without a word; `type` then said
    'Typed into [3].' with half the text. Every word arrives now."""
    from multiprocessing.connection import Client

    listener, _wake = channel.listen(tmp_path)
    info = json.loads((tmp_path / "channel.json").read_text(encoding="utf-8"))
    got = []
    t = threading.Thread(target=lambda: got.append(channel.accept(listener)))
    t.start()
    try:
        with Client(info["address"], family=info["family"], authkey=bytes.fromhex(info["key"])) as c:
            c.send_bytes(json.dumps({"cmd": "type", "args": [3, *(f"w{i}" for i in range(25))]}).encode())
            t.join(10)
            conn, cmd, args = got[0]
            conn.close()
    finally:
        channel.close(listener, tmp_path)
    assert cmd == "type" and len(args) == 26 and args[:2] == ["3", "w0"] and args[-1] == "w24"


@pytest.mark.parametrize(
    "args",
    [["w"] * (channel.MAX_ARGS + 1), ["x" * (channel.MAX_ARGS_CHARS + 1)]],
    ids=["too many words", "too many characters"],
)
def test_too_long_args_are_refused_in_plain_words_on_both_sides(tmp_path, args):
    from multiprocessing.connection import Client

    assert channel.call(tmp_path, "type", args) == {"ok": False, "out": channel.TOO_LONG}
    listener, _wake = channel.listen(tmp_path)
    info = json.loads((tmp_path / "channel.json").read_text(encoding="utf-8"))
    got = []
    t = threading.Thread(target=lambda: got.append(channel.accept(listener)))
    t.start()
    try:
        with Client(info["address"], family=info["family"], authkey=bytes.fromhex(info["key"])) as c:
            c.send_bytes(json.dumps({"cmd": "type", "args": args}).encode())
            t.join(10)
            back = json.loads(c.recv_bytes())
    finally:
        channel.close(listener, tmp_path)
    assert got == [None] and back == {"ok": False, "out": channel.TOO_LONG}


def test_two_site_list_changes_at_once_both_stay(tmp_path):
    """ORCH-3854: the dashboard and the orch browse command each read the list, added their site and saved through
    one fixed temp file: one change was lost. Under sites_lock both stay."""
    (tmp_path / ".orch").mkdir()
    paths.save_workspace_sites(tmp_path, ["a.example"])
    start = threading.Barrier(8)

    def add(site):
        start.wait(5)
        with paths.sites_lock(tmp_path):
            now = paths.load_workspace_sites(tmp_path)
            time.sleep(0.02)  # wide open for the other writers without the lock
            paths.save_workspace_sites(tmp_path, [*now, site])

    threads = [threading.Thread(target=add, args=(f"s{i}.example",)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert len(paths.load_workspace_sites(tmp_path)) == 9
    left = [p.name for p in (paths.base(tmp_path) / "sites").iterdir() if p.name.endswith(".tmp")]
    assert left == []


def test_state_writes_use_their_own_temp_file(tmp_path, monkeypatch):
    """Two writers of state.json at once never move each other's half-written temp file into place."""
    names = []
    real = tempfile.mkstemp

    def spy(*a, **kw):
        fd, name = real(*a, **kw)
        names.append(name)
        return fd, name

    monkeypatch.setattr(paths.tempfile, "mkstemp", spy)
    paths.write_state(tmp_path, {"state": "a"})
    paths.write_state(tmp_path, {"state": "b"})
    assert len(set(names)) == 2 and paths.read_state(tmp_path) == {"state": "b"}
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_a_silent_broker_says_it_did_not_answer_and_the_slow_note_runs_once(tmp_path):
    listener, _wake = channel.listen(tmp_path)
    held = []
    t = threading.Thread(target=lambda: held.append(channel.accept(listener)))
    t.start()
    notes = []
    try:
        t0 = time.monotonic()
        r = channel.call(tmp_path, "look", [], timeout=0.6, slow=(0.2, lambda: notes.append(1)))
        assert time.monotonic() - t0 < 5
    finally:
        t.join(10)
        if held and held[0]:
            held[0][0].close()
        channel.close(listener, tmp_path)
    assert r == {"ok": False, "out": "The browser did not answer in time."} and notes == [1]


def test_wake_unblocks_a_waiting_accept(tmp_path):
    listener, wake = channel.listen(tmp_path)
    got = []
    t = threading.Thread(target=lambda: got.append(channel.accept(listener)))
    t.start()
    wake()
    t.join(10)
    channel.close(listener, tmp_path)
    assert got == [None] and not t.is_alive()


def test_leftover_temp_profile_is_deleted_but_nothing_outside_the_temp_folder(tmp_path):
    run = paths.run_dir(tmp_path, "t_abc123")
    old = tempfile.mkdtemp(prefix="orch-browse-")
    (paths.Path(old) / "Default").mkdir()
    (run / "profile.path").write_text(old + "\n", encoding="utf-8")
    paths.clean_leftovers(run)
    assert not os.path.exists(old) and not (run / "profile.path").exists()

    # A hand-edited or odd path never deletes the person's folders.
    mine = tmp_path / "orch-browse-Meine Dateien"
    mine.mkdir()
    (run / "profile.path").write_text(str(mine), encoding="utf-8")
    paths.clean_leftovers(run)
    assert mine.is_dir() and not (run / "profile.path").exists()
    elsewhere = paths.Path(tempfile.mkdtemp(prefix="not-orch-"))
    try:
        (run / "profile.path").write_text(str(elsewhere), encoding="utf-8")
        paths.clean_leftovers(run)
        assert elsewhere.is_dir()
    finally:
        shutil.rmtree(elsewhere, ignore_errors=True)
    paths.clean_leftovers(run)  # nothing left behind: nothing to do
    paths.forget_run(run)  # and forgetting twice is fine


def test_a_state_or_site_list_save_waits_out_a_reader_on_windows(tmp_path, monkeypatch):
    """Windows refuses to replace a file while another process has it open (the filter reads the site list on
    every connection, every status call reads state.json): the save tries again instead of failing."""
    monkeypatch.setattr(paths, "_FILE_BUSY", True)
    real, calls = os.replace, []

    def busy(src, dst, **kw):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(13, "The process cannot access the file", str(dst))
        return real(src, dst, **kw)

    monkeypatch.setattr(os, "replace", busy)
    paths.write_state(tmp_path, {"state": "ready"})
    assert len(calls) == 3 and paths.read_state(tmp_path) == {"state": "ready"}
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_a_temp_profile_that_could_not_be_deleted_is_remembered_for_the_next_start(tmp_path):
    """Windows: the browser still runs when the broker leaves, so its profile folder cannot be deleted yet.
    The pointer to it stays, and the next start deletes the folder; a deleted one is forgotten as before."""
    run = paths.run_dir(tmp_path, "t_abc123")
    held = tempfile.mkdtemp(prefix="orch-browse-")
    try:
        (run / "profile.path").write_text(held, encoding="utf-8")
        (run / "channel.json").write_text("{}", encoding="utf-8")
        paths.forget_run(run)  # shutil.rmtree(profile, ignore_errors=True) did not get it away
        assert (run / "profile.path").exists() and not (run / "channel.json").exists()
        paths.clean_leftovers(run)  # the next start
        assert not os.path.exists(held) and not (run / "profile.path").exists()
    finally:
        shutil.rmtree(held, ignore_errors=True)
    gone = tempfile.mkdtemp(prefix="orch-browse-")
    os.rmdir(gone)
    (run / "profile.path").write_text(gone, encoding="utf-8")
    paths.forget_run(run)
    assert not (run / "profile.path").exists()
