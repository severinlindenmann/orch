"""The per-ticket run lock when a dead helper's lock is taken over (ORCH-5660, R8.2)."""

import errno
import os
import threading
from pathlib import Path

import pytest

from orch import procs, runs

DEAD = "999999 2020-01-01T00:00:00Z"


@pytest.mark.parametrize("hard_links", [True, False])
def test_a_late_waiter_on_a_dead_helpers_lock_never_lets_a_third_process_in(proj, monkeypatch, hard_links):
    """Helper D died inside the run lock. Waiter B judges D dead; before B acts, waiter A takes the lock over
    and is inside. B goes on with what it judged, and process C tries to get in at every step B takes. B used
    to rename A's fresh lock away and C made its own in that gap (always, where a put-back by hard link is not
    possible). No threads: the order is driven step by step."""
    lock = runs.run_dir(proj) / "tickets" / "t_lockee.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(DEAD, encoding="utf-8")
    who, inside, judged, renamed = {"now": "B"}, [], [], []
    monkeypatch.setattr(procs, "own_token", lambda: f"token-{who['now']}")
    if not hard_links:  # exFAT, SMB: the lock is made by a plain exclusive create

        def no_links(*a, **k):
            raise OSError(errno.EPERM, "no hard links")

        monkeypatch.setattr(runs.os, "link", no_links)

    def enter(name):
        was, who["now"] = who["now"], name
        try:
            runs._create_lock(lock)
            inside.append(name)
        except (FileExistsError, PermissionError):
            pass
        finally:
            who["now"] = was

    def owner_dead(text, age=None):
        if who["now"] == "B":
            judged.append(text)
            if len(judged) == 1:  # B has judged D's lock; A takes over before B acts on it
                who["now"] = "A"
                assert runs._break_dead(lock) is True
                who["now"] = "B"
                enter("A")
            else:
                enter("C")  # B looks again: C tries right then
        return text == DEAD

    monkeypatch.setattr(procs, "owner_dead", owner_dead)
    real_replace = os.replace

    def replace(src, dst, *a, **k):
        real_replace(src, dst, *a, **k)
        if Path(src) == lock:
            renamed.append(Path(dst).name)
            if who["now"] == "B":
                enter("C")  # the old gap: the lock's name is free

    monkeypatch.setattr(runs.os, "replace", replace)

    assert runs._break_dead(lock) is False  # B: what it finds now is A's lock, and A is alive
    enter("C")
    assert inside == ["A"]
    assert lock.read_text(encoding="utf-8") == "token-A"
    assert renamed == [] and len(judged) >= 2
    assert [p.name for p in lock.parent.iterdir()] == [lock.name]  # no marker or temp file is left


def test_leaving_the_run_lock_removes_only_the_own_lock(proj):
    lock = runs.run_dir(proj) / "tickets" / "t_lockff.lock"
    with runs.locked(proj, "t_lockff"):
        assert lock.read_text(encoding="utf-8") == procs.own_token()
        lock.write_text("424242 -", encoding="utf-8")  # another process's lock sits there now
    assert lock.read_text(encoding="utf-8") == "424242 -"
    lock.unlink()
    with runs.locked(proj, "t_lockff"):
        pass
    assert not lock.exists()  # its own lock is removed as before


def test_a_dead_helpers_run_lock_is_taken_over_at_once(proj):
    lock = runs.run_dir(proj) / "tickets" / "t_lockgg.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(DEAD, encoding="utf-8")
    with runs.locked(proj, "t_lockgg", wait=2.0):
        assert lock.read_text(encoding="utf-8") == procs.own_token()
    assert not list(lock.parent.iterdir())


def test_two_threads_of_one_process_are_never_inside_together(proj):
    """ORCH-5687: both threads write the same words into the lock, so the second one took the first one's lock
    for its own (kept for NFS) and walked in, and whoever left first removed it."""
    inside, second_in = threading.Event(), threading.Event()
    leave = threading.Event()
    failed = []

    def first():
        with runs.locked(proj, "t_lockhh"):
            inside.set()
            leave.wait(20)

    def second():
        try:
            with runs.locked(proj, "t_lockhh", wait=20.0):
                second_in.set()
        except Exception as e:  # noqa: BLE001
            failed.append(e)

    a, b = threading.Thread(target=first), threading.Thread(target=second)
    a.start()
    assert inside.wait(10)
    b.start()
    try:
        assert not second_in.wait(0.5), "the second thread is inside while the first still is"
    finally:
        leave.set()
        a.join(20)
        b.join(20)
    assert second_in.is_set() and failed == [], "it gets in once the first left"
    assert not list((runs.run_dir(proj) / "tickets").iterdir())
