"""Bugs found by reading Monitor (sprint job 31-f-factory); each test failed before its fix.

1. The rules log said "stopped programs" / "cleaned up" for a try run and for an action that was skipped.
2. On Windows a loop that died was never started again by the start check (the lock used was POSIX only and the
   error was swallowed).
"""

import contextlib
import sys

import pytest

from orch_monitor import cli, rulelines, service, store

from .test_engine import T0


def _did(root):
    from orch import rulelog

    return [r["what"] for r in rulelog.read(root, area="computer", did=True)]


# ---------------------------------------------------------------- 1


@pytest.mark.parametrize(
    "entry",
    [
        {"rule": "b-uv-cache", "target": "folders:uv-cache", "do": "clean", "try": True, "count": 1, "gb": 2.0},
        {"rule": "b-leftover-programs", "target": "programs:x", "do": "stop", "try": True, "count": 2},
        {"rule": "b-test-homes", "target": "folders:test-homes", "do": "clean", "skipped": "orch pause is on"},
        {"rule": "b-leftover-programs", "target": "programs:x", "do": "stop", "skipped": "limit"},
        {"rule": "b-leftover-programs", "target": "programs:x", "do": "stop", "stopped": 0, "names": []},
        {"rule": "b-test-homes", "target": "folders:test-homes", "do": "clean", "cleaned": 0, "freed_gb": 0.0},
    ],
)
def test_a_try_run_or_a_skipped_action_is_not_logged_as_done(ws, entry):
    root, _ = ws
    assert rulelines.to_record(root, entry) is None
    store.audit(root, entry)
    assert _did(root) == []


def test_a_real_stop_and_clean_are_still_logged(ws):
    root, _ = ws
    store.audit(
        root, {"rule": "b-leftover-programs", "target": "programs:x", "do": "stop", "stopped": 2, "names": ["node"]}
    )
    store.audit(root, {"rule": "b-test-homes", "target": "folders:test-homes", "do": "clean", "cleaned": 3})
    assert len(_did(root)) == 2 and any("stopped programs: node" in w for w in _did(root))


# ---------------------------------------------------------------- 2


def test_a_dead_loop_is_started_again_where_there_is_no_fcntl(ws, monkeypatch):
    """Windows has no fcntl: the start check takes the core's lock, which works on every system."""
    import orch.procs

    root, _ = ws
    taken = []

    @contextlib.contextmanager
    def lock(path, wait=0):
        taken.append(path.name)
        yield True

    monkeypatch.setitem(sys.modules, "fcntl", None)  # `import fcntl` fails, as on Windows
    monkeypatch.setattr(orch.procs, "file_lock", lock)
    started = []
    monkeypatch.setattr(service, "start", lambda r: started.append(r) or 1)
    cli._restart_loop(root, T0)
    assert started == [root] and taken == ["restart.lock"]
    cli._restart_loop(root, T0 + 60)  # at most once in RESTART_EVERY_S
    assert started == [root]


def test_a_second_start_check_at_the_same_moment_starts_nothing(ws, monkeypatch):
    import orch.procs

    root, _ = ws

    @contextlib.contextmanager
    def held(path, wait=0):
        yield False

    monkeypatch.setattr(orch.procs, "file_lock", held)
    started = []
    monkeypatch.setattr(service, "start", lambda r: started.append(r) or 1)
    cli._restart_loop(root, T0)
    assert started == []
