"""Sync add-on: bugs found by reading (third round, ORCH ticket in the pull request), each with the test
that fails without its fix."""

from test_act import SECRET, answer, sync
from test_pause import _history_pause, hostile, plain_args
from test_step import ART, NOW, configure, run, save, success, ticket
from test_two_machines import both, edit, machines, remote_sha

from orch_sync import pause, repo, step

__all__ = ["machines"]


def test_sync_now_does_not_say_synced_when_the_pass_failed(root, capsys):
    configure(root)
    save(root)
    save(root, ART, SECRET)  # a secret in a file stops the pass
    capsys.readouterr()
    assert sync(root, "now", "sync") == 0
    got = answer(capsys)
    assert got == {"still_paused": 1, "text": "Still paused: 1 thing needs you"}  # was "Synced."


def test_sync_now_says_what_stopped_the_pass(root, capsys, monkeypatch):
    configure(root)
    save(root)
    monkeypatch.setattr(step, "run_once", lambda *a, **k: {"last_error": "Sync stopped: KeyError"})
    capsys.readouterr()
    assert sync(root, "now", "sync") == 0
    got = answer(capsys)
    assert got["text"] == "Not synced: Sync stopped: KeyError" and got["last_error"], got


def test_keep_mine_does_not_say_kept_when_the_other_computer_changed_it_again(machines, capsys):
    a, b, _ = both(machines)
    save(a, ART, b"base")
    success(a)
    success(b)
    save(a, ART, b"theirs")
    save(b, ART, b"mine")
    success(a)
    assert run(b)["paused"]["files"] == [ART]
    save(a, ART, b"theirs again")  # after the person saw the two versions
    success(a)
    capsys.readouterr()
    assert sync(b, "keep-mine", ART) == 0
    got = answer(capsys)
    assert got["paused"], got  # the choice was not used: the file still waits
    assert got["text"] == "The other computer changed it again. Look at it and choose again.", got


def test_delete_them_runs_its_pass_under_the_step_lock(root, monkeypatch):
    configure(root)
    save(root)
    files = [f"tickets/t_abc123/artifacts/f{n}.txt" for n in range(8)]
    for f in files:
        save(root, f, b"plain")
    success(root)
    for f in files:
        repo.safe(root, f).unlink()
    assert run(root)["paused"]
    seen = _spy(monkeypatch)
    assert not pause.delete_them(root, files[0], now=NOW).get("paused")
    assert seen == [True]


def test_take_remote_runs_its_pass_under_the_step_lock(machines, monkeypatch):
    a, b, bare = both(machines)
    edit(a, title="Their title")
    success(a)
    _history_pause(b, remote_sha(bare).decode())
    seen = _spy(monkeypatch)
    result = pause.take_remote(b, plain_args(), now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert seen == [True]


def test_keep_key_runs_its_pass_under_the_step_lock(machines, monkeypatch):
    a, b, bare = both(machines)
    local, evil = "tickets/t_local1.json", "tickets/t_evil01.json"
    save(a, local, ticket() | {"id": "t_local1", "key": "DM1-5"})
    success(a)
    success(b)
    save(a, local, ticket() | {"id": "t_local1", "key": "DM1-99"})
    save(a, evil, ticket() | {"id": "t_evil01", "key": "DM1-5"})
    repo.git(a, "add", "--", local, evil)
    hostile(a, bare, ["commit", "-m", "remote key clash"])
    assert run(b)["paused"]
    seen = _spy(monkeypatch)
    result = pause.keep_key(b, "DM1-5", "t_local1", plain_args(), now=NOW)
    assert not result.get("paused") and not result.get("last_error"), result
    assert seen == [True]
    assert not repo.safe(b, "run/sync/step.lock").exists()


def _spy(monkeypatch):
    """Whether the step lock was held each time a sync pass ran: the loop and a person's choice share
    run/sync/pending.json and run/tmp-sync, so every pass runs under it."""
    real, seen = step._run, []

    def spy(root, *a, **k):
        seen.append(repo.safe(root, "run/sync/step.lock").exists())
        return real(root, *a, **k)

    monkeypatch.setattr(step, "_run", spy)
    return seen
