"""The workspace folder is moved away while Backup runs: nothing of it comes back at the old place. A folder left
there makes the moved one count as a copy, and `orch workspace move-here` is refused."""

import shutil
import time

import pytest
from test_step import configure, save

from orch_sync import loop, orchcli, repo, safecopy


@pytest.fixture
def git_calls(monkeypatch):
    """Runs `git_calls.before(n)` before the n-th git call of a pass."""

    class Calls:
        n, before = 0, staticmethod(lambda n: None)

    real = repo.git

    def git(*args, **kwargs):
        Calls.n += 1
        Calls.before(Calls.n)
        return real(*args, **kwargs)

    monkeypatch.setattr(repo, "git", git)
    return Calls


class StillThere(Exception):
    """The pass ended with the folder in its place."""


def end_if_there(root):
    def wait(secs):
        if root.with_name("moved").exists():
            return  # moved: the loop has to end by itself
        raise StillThere

    return wait


def test_moved_during_a_pass_the_old_place_stays_empty(root, git_calls, monkeypatch):
    monkeypatch.setattr(orchcli, "is_active", lambda root: None)
    save(root)
    configure(root)
    away = root.with_name("moved")
    for at in range(1, 200):
        save(root, "tickets/t_abc123/artifacts/a.txt", f"text {at}".encode())
        git_calls.n = 0
        git_calls.before = lambda n, at=at: root.rename(away) if n == at else None
        try:
            why = loop.Loop(root).run_forever(wait=end_if_there(root))
        except StillThere:
            break  # the pass has fewer git calls than that: every one was tried
        assert why == "the workspace folder was moved or removed"
        assert not root.exists(), f"back after git call {at}"
        away.rename(root)
        shutil.rmtree(
            root / ".orch/run"
        )  # the locks of this pass: their holder (this process) lives on in the test
        configure(root)
    assert at > 5


def test_moved_during_an_encrypted_copy_the_old_place_stays_empty(root, tmp_path, monkeypatch):
    save(root)
    place = tmp_path / "cloud"
    place.mkdir()
    safecopy.turn_on(root, place)
    real = safecopy._send

    def send(*args):
        root.rename(root.with_name("moved"))
        return real(*args)

    monkeypatch.setattr(safecopy, "_send", send)
    loop.Loop(root).safe_copy()
    assert not root.exists()


def test_a_waiting_loop_ends_at_once(root):
    save(root)
    configure(root)
    root.rename(root.with_name("moved"))
    begin = time.monotonic()
    loop.Loop(root).sleep(60)
    assert time.monotonic() - begin < 10
