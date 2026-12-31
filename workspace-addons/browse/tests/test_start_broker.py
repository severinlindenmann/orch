"""Starting a broker judges only this start: an old log line or an old "ended" state never decides it."""

import json
import os
import time
import types

import pytest

from orch_browse import cli, paths, use


@pytest.fixture(autouse=True)
def _locked(monkeypatch):
    """The ticket's own broker is the walled one. Asking the core for that depends on which test ran before on this
    worker (a test with `core` leaves orch half unloaded and the temp orch home is then refused: ci run 52386665364)."""
    monkeypatch.setattr(use, "on", lambda root: False)


OLD_LOG = b"Executable doesn't exist at /old/chromium\nRun: playwright install\n"


class _Proc:
    def __init__(self, pid=4242, exits=False):
        self.pid, self.exits = pid, exits

    def poll(self):
        return 1 if self.exits else None


def _setup(ws, monkeypatch, proc, pings_until_ready=None, new_log=b""):
    run = paths.run_dir(ws, "t_abc123")
    (run / "broker.log").write_bytes(OLD_LOG)
    paths.write_state(run, {"pid": 1111, "state": "ended", "why": "the browser is not downloaded"})

    def popen(argv, stdout, **kw):
        stdout.write(new_log)
        stdout.flush()
        return proc

    calls = []

    def call(run_, cmd, args, timeout=0):
        calls.append(cmd)
        if pings_until_ready is not None and len(calls) >= pings_until_ready:
            return {"ok": True}
        return None

    clock = iter(range(0, 10_000, 10))
    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    monkeypatch.setattr(cli.channel, "call", call)
    # only cli's own clock: patching the time module would reach other threads too
    monkeypatch.setattr(
        cli, "time", types.SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda s: None)
    )
    return run, calls


def test_a_slow_start_after_an_old_failed_one_waits_for_the_new_broker(ws, monkeypatch):
    run, calls = _setup(ws, monkeypatch, _Proc(), pings_until_ready=5)
    cli._start_broker(ws, "t_abc123", run)
    assert len(calls) == 5


def test_still_starting_at_the_deadline_says_so_not_setup(ws, monkeypatch):
    run, _ = _setup(ws, monkeypatch, _Proc())
    with pytest.raises(cli.Refused, match="still starting"):
        cli._start_broker(ws, "t_abc123", run)


def test_the_setup_line_comes_only_from_this_starts_log(ws, monkeypatch):
    run, _ = _setup(ws, monkeypatch, _Proc(exits=True), new_log=b"Traceback: something else broke\n")
    with pytest.raises(cli.Refused, match="did not start"):
        cli._start_broker(ws, "t_abc123", run)
    run, _ = _setup(ws, monkeypatch, _Proc(exits=True), new_log=OLD_LOG)
    with pytest.raises(cli.Refused, match="not downloaded yet"):
        cli._start_broker(ws, "t_abc123", run)


def test_an_ended_state_written_after_this_start_stops_the_wait(ws, monkeypatch):
    proc = _Proc()
    run, calls = _setup(ws, monkeypatch, proc)
    real_call = cli.channel.call

    def call(run_, cmd, args, timeout=0):
        paths.write_state(run_, {"pid": 9999, "state": "ended", "why": "x"})
        return real_call(run_, cmd, args, timeout)

    monkeypatch.setattr(cli.channel, "call", call)
    with pytest.raises(cli.Refused, match="did not start"):
        cli._start_broker(ws, "t_abc123", run)
    assert len(calls) == 1
    assert json.loads((run / "state.json").read_text())["pid"] == 9999


def test_the_last_why_stays_while_starting(ws, monkeypatch):
    run, _ = _setup(ws, monkeypatch, _Proc())
    with pytest.raises(cli.Refused, match="still starting"):
        cli._start_broker(ws, "t_abc123", run)
    assert paths.read_state(run) == {"state": "starting", "why": "the browser is not downloaded"}


# ---- two opens at once (ORCH-3850): one broker, never a second that deletes the first's profile and socket


def test_two_opens_at_once_start_one_broker(ws, monkeypatch):
    import threading

    run = paths.run_dir(ws, "t_abc123")
    started = threading.Event()
    starts = []

    def popen(argv, stdout, **kw):
        starts.append(argv)
        time.sleep(0.3)  # a slow start: the other open pings in the meantime and finds nothing
        started.set()
        return _Proc()

    def call(run_, cmd, args, timeout=0, slow=None):
        if cmd == "ping":
            return {"ok": True} if started.is_set() else None
        return {"ok": True, "out": "opened"}

    monkeypatch.setattr(cli.paths, "load_sites", lambda root, tid: ["a.com"])
    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    monkeypatch.setattr(cli.channel, "call", call)
    results = []
    together = threading.Barrier(2)

    def one():
        together.wait()
        results.append(cli._browser(ws, "t_abc123", "open", ["https://a.com"]))

    threads = [threading.Thread(target=one) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(starts) == 1
    assert results == [(0, "opened"), (0, "opened")]
    assert (run / "start.lock").exists()


def test_an_open_waiting_too_long_for_another_start_says_still_starting(ws, monkeypatch):
    run = paths.run_dir(ws, "t_abc123")
    monkeypatch.setattr(cli.paths, "load_sites", lambda root, tid: ["a.com"])
    monkeypatch.setattr(cli.channel, "call", lambda *a, **k: None)
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: pytest.fail("a second broker started"))
    real = paths.start_lock
    monkeypatch.setattr(cli.paths, "start_lock", lambda r: real(r, wait=0.3))
    with real(run) as held:
        assert held
        code, out = cli._browser(ws, "t_abc123", "open", ["https://a.com"])
    assert code == 2 and "still starting" in out
    with real(run, wait=0) as again:  # freed once the holder is done
        assert again


def test_a_broker_does_not_start_while_another_runs_or_starts(ws, monkeypatch):
    from orch_browse import broker

    run = paths.run_dir(ws, "t_abc123")
    (run / "profile.path").write_text("/tmp/orch-browse-live", encoding="utf-8")
    (run / "channel.json").write_text('{"address": "live"}', encoding="utf-8")
    first = paths.broker_lock(run)  # the first broker, still starting: it does not answer a ping yet
    assert first is not None
    monkeypatch.setattr(broker, "_main", lambda b: pytest.fail("the second broker started"))
    try:
        assert broker.serve(ws, "t_abc123") == broker.BUSY == cli.BROKER_BUSY
    finally:
        os.close(first)
    assert (run / "profile.path").read_text(encoding="utf-8") == "/tmp/orch-browse-live"
    assert (run / "channel.json").read_text(encoding="utf-8") == '{"address": "live"}'
    again = paths.broker_lock(run)  # freed once the first broker is gone
    assert again is not None
    os.close(again)


def test_a_start_whose_broker_found_another_starting_waits_for_that_one(ws, monkeypatch):
    run, calls = _setup(ws, monkeypatch, _Proc(exits=True), pings_until_ready=4)
    monkeypatch.setattr(_Proc, "poll", lambda self: cli.BROKER_BUSY)
    other = paths.broker_lock(run)  # the other broker, starting
    starts = []
    real_popen = cli.subprocess.Popen
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: starts.append(1) or real_popen(*a, **k))
    try:
        cli._start_broker(ws, "t_abc123", run)
    finally:
        os.close(other)
    assert len(calls) == 4
    assert starts == [1]  # no second start while the other holds its lock


def test_a_busy_broker_whose_other_never_answers_says_still_starting(ws, monkeypatch):
    run, _ = _setup(ws, monkeypatch, _Proc())
    monkeypatch.setattr(_Proc, "poll", lambda self: cli.BROKER_BUSY)
    other = paths.broker_lock(run)  # the other broker, starting
    starts = []
    real_popen = cli.subprocess.Popen
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: starts.append(1) or real_popen(*a, **k))
    try:
        with pytest.raises(cli.Refused, match="still starting"):
            cli._start_broker(ws, "t_abc123", run)
    finally:
        os.close(other)
    assert starts == [1]


def test_an_open_right_after_a_close_starts_again_once_the_old_broker_is_gone(ws, monkeypatch):
    run = paths.run_dir(ws, "t_abc123")
    old = paths.broker_lock(run)  # the old broker, still closing: it holds the lock and wrote "ended"
    procs = []

    def popen(argv, stdout, **kw):
        procs.append(_Proc())
        if len(procs) == 1:
            monkeypatch.setattr(procs[0], "poll", lambda: cli.BROKER_BUSY)
            paths.write_state(run, {"pid": 1, "state": "ended", "why": "closed"})
            os.close(old)  # the old broker is gone now
        return procs[-1]

    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    pings = []

    def call(
        *a, **k
    ):  # the new broker answers only after a few pings: the old "ended" must not stop the wait
        pings.append(len(procs))
        return {"ok": True} if pings.count(2) >= 3 else None

    monkeypatch.setattr(cli.channel, "call", call)
    monkeypatch.setattr(cli, "time", types.SimpleNamespace(monotonic=lambda: 0, sleep=lambda s: None))
    cli._start_broker(ws, "t_abc123", run)
    assert len(procs) == 2
