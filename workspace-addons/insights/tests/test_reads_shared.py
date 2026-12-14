"""ORCH-2288: Insights opened in 2.9-4 s at 10,000 tickets. Its reads started a new Python process each, six at
once when the page opened, and the counts were read up to four times side by side. Now a read goes through the
core's read worker (one long-lived process) and one counts answer serves every ask of the next few seconds."""

import math
import subprocess
import threading
import time

from orch_insights import server


def test_a_read_goes_through_the_read_worker_with_the_cleaned_environment(ws, monkeypatch):
    seen = []

    class Reads:
        @staticmethod
        def call(root, argv, timeout, environ):
            seen.append((root, argv, timeout, environ))
            return 0, {"schema": "orch.counts/1"}

    import orch

    monkeypatch.setattr(orch, "reads", Reads, raising=False)
    monkeypatch.setitem(__import__("sys").modules, "orch.reads", Reads)
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no process"))
    )
    assert server.read_json(ws, None, ["record", "counts", "--json"]) == {"schema": "orch.counts/1"}
    ((root, argv, timeout, env),) = seen
    assert (str(root), argv, timeout) == (str(ws), ["record", "counts", "--json"], 10)
    assert env["ORCH_ROOT"] == str(ws)


def test_a_refused_read_is_unknown_and_a_worker_miss_runs_the_command(ws, monkeypatch):
    answers = iter([(2, {"error": "no"}), None])

    class Reads:
        @staticmethod
        def call(root, argv, timeout, environ):
            return next(answers)

    import sys

    import orch

    monkeypatch.setattr(orch, "reads", Reads, raising=False)
    monkeypatch.setitem(sys.modules, "orch.reads", Reads)
    started = []

    def run(args, **kwargs):
        started.append(args)
        return subprocess.CompletedProcess(args, 0, '{"ok": true}', "")

    monkeypatch.setattr(subprocess, "run", run)
    assert server.read_json(ws, None, ["usage", "list", "--json"]) is None  # refused: no command after it
    assert started == []
    assert server.read_json(ws, None, ["usage", "list", "--json"]) == {
        "ok": True
    }  # the worker could not answer
    assert started and started[0][-3:] == ["usage", "list", "--json"]


def test_a_test_orch_keeps_its_own_process(ws, fake_orch, monkeypatch):
    monkeypatch.setattr(server, "_by_worker", lambda *a: (_ for _ in ()).throw(AssertionError("no worker")))
    assert server.read_counts(ws, fake_orch)["schema"] == "orch.counts/1"


def test_the_slow_tokens_read_keeps_its_own_process(ws, monkeypatch):
    # it takes seconds at 10,000 tickets: in the worker it held a place the overview waited for on a first open
    monkeypatch.setattr(server, "_by_worker", lambda *a: (_ for _ in ()).throw(AssertionError("no worker")))
    started = []

    def run(args, **kwargs):
        started.append(args)
        return subprocess.CompletedProcess(args, 0, '{"models": []}', "")

    monkeypatch.setattr(subprocess, "run", run)
    assert server.read_json(ws, None, ["tokens", "--days", "30", "--json"]) == {"models": []}
    assert started[0][-4:] == ["tokens", "--days", "30", "--json"]


def test_one_counts_read_answers_every_ask_at_once(ws, monkeypatch):
    calls = []

    def read_json(root, orch_bin, argv, timeout=10):
        calls.append(argv)
        time.sleep(0.2)
        return {"n": len(calls)}

    monkeypatch.setattr(server, "read_json", read_json)
    got = []
    threads = [threading.Thread(target=lambda: got.append(server.read_counts(ws))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert calls == [["record", "counts", "--days", "30", "--json"]]
    assert got == [{"n": 1}] * 4
    assert server.read_counts(ws) == {"n": 1}  # still fresh


def test_an_older_answer_is_served_at_once_while_it_is_read_again(ws, monkeypatch):
    """ORCH-3584: `record counts` took 12 s on a big record. An answer older than KEPT_FRESH is served at once and
    renewed in the background; the next ask gets the new one."""
    hold, began, calls = threading.Event(), threading.Event(), []

    def read_json(root, orch_bin, argv, timeout=10):
        calls.append(timeout)
        if len(calls) > 1:
            began.set()
            hold.wait(5)
        return {"n": len(calls)}

    monkeypatch.setattr(server, "read_json", read_json)
    assert server.read_counts(ws) == {"n": 1}
    monkeypatch.setattr(server, "KEPT_FRESH", 0.0)
    started = time.monotonic()
    assert server.read_counts(ws) == {"n": 1}  # the old answer, without waiting for the slow read
    job = server._RENEWING[(str(ws), "None", server.COUNTS)]  # the renewal it started, held until hold is set
    assert server.read_counts(ws) == {"n": 1}  # one renewing read at a time
    assert time.monotonic() - started < 1
    # the renewing read runs in a thread of its own: wait until it has begun (CI saw it not started yet, ORCH-4086,
    # ORCH-4089), on an event, never on a guessed sleep
    assert began.wait(5)
    assert len(calls) == 2
    assert calls[0] == server.KEPT_TIMEOUT  # a kept read is not cut at the request's 10 s
    hold.set()
    assert job["done"].wait(5)  # set once the new answer is kept
    assert server._KEPT[(str(ws), "None", server.COUNTS)][1] == {"n": 2}
    monkeypatch.setattr(server, "KEPT_FRESH", 30.0)
    assert server.read_counts(ws) == {"n": 2}


def test_warm_reads_every_page_answer_once(ws, monkeypatch):
    calls = []
    monkeypatch.setattr(
        server, "read_json", lambda root, orch_bin, argv, timeout=10: calls.append(argv) or {}
    )
    server.warm(ws).join(5)
    assert calls == [list(argv) for argv in server.WARM]
    calls.clear()
    for argv in server.WARM:
        assert server.kept_read(ws, None, argv) == {}
    assert calls == []  # every page read now answers from what warm read


def test_a_failed_counts_read_is_not_kept_and_a_click_forgets_them(ws, monkeypatch):
    answers = iter([None, {"n": 1}, {"n": 2}])
    monkeypatch.setattr(server, "read_json", lambda *a: next(answers))
    assert server.read_counts(ws) is None
    assert server.read_counts(ws) == {"n": 1}
    server.forget_counts()
    assert server.read_counts(ws) == {"n": 2}


def test_a_read_on_its_way_during_a_click_is_not_kept(ws, monkeypatch):
    answers = iter([{"n": 1}, {"n": 2}])

    def read_json(*a):
        server.forget_counts()  # the click ends while this read is on its way
        return next(answers)

    monkeypatch.setattr(server, "read_json", read_json)
    assert server.read_counts(ws) == {"n": 1}
    monkeypatch.setattr(server, "read_json", lambda *a: next(answers))
    assert server.read_counts(ws) == {"n": 2}  # read again, not the answer from before the click


def test_an_answer_that_cannot_be_renewed_is_dropped_after_a_while(ws, monkeypatch):
    answers = iter([{"n": 1}, None, None])
    monkeypatch.setattr(server, "read_json", lambda *a: next(answers))
    assert server.read_counts(ws) == {"n": 1}
    monkeypatch.setattr(server, "KEPT_FRESH", 0.0)

    def settle():
        for _ in range(50):
            if not server._RENEWING:
                break
            time.sleep(0.05)

    assert server.read_counts(ws) == {"n": 1}  # renew fails: old numbers stay for now
    settle()
    monkeypatch.setattr(server, "KEPT_LIVES", 0.0)
    assert server.read_counts(ws) is None  # too old: no number is better than a very old one


def test_ORCH_3673_old_answers_are_renewed_one_at_a_time_first_answers_at_once(ws, monkeypatch):
    """An open after a quiet half minute found six old answers and renewed them all at once (seconds of processor
    each): renewals of shown answers take one lane; a first answer a request waits for does not wait for it."""
    lock, now, most, hold, began = threading.Lock(), [0], [0], threading.Event(), threading.Event()

    def read_json(root, orch_bin, argv, timeout=10):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        if argv[0] != "first":
            began.set()
            hold.wait(5)
        with lock:
            now[0] -= 1
        return {"argv": argv}

    monkeypatch.setattr(server, "read_json", read_json)
    hold.set()
    for argv in server.WARM:
        server.kept_read(ws, None, argv)  # first answers, kept
    hold.clear()
    most[0] = 0
    monkeypatch.setattr(server, "KEPT_FRESH", 0.0)
    for argv in server.WARM:
        assert server.kept_read(ws, None, argv) == {"argv": list(argv)}  # the old answer at once
    jobs = list(server._RENEWING.values())
    assert len(jobs) == len(server.WARM)
    # the renewals run in threads of their own: wait until the first has begun (CI clock job saw none begun after a
    # 0.2 s sleep, ORCH-4057), on an event, never on a guessed sleep
    assert began.wait(5)
    # room for a second renewal to start if the lane let it: this sleep can only hide a fault, never fail the test
    time.sleep(0.1)
    assert most[0] == 1  # one renewal runs, the others wait in the lane
    assert server.kept_read(ws, None, ("first", "--json")) == {
        "argv": ["first", "--json"]
    }  # not held by the lane
    hold.set()
    for job in jobs:
        assert job["done"].wait(5)
    assert not server._RENEWING and most[0] <= 2


def test_ORCH_3673_after_a_click_a_request_does_not_wait_behind_a_queued_renewal(ws, monkeypatch):
    hold, calls = threading.Event(), []

    def read_json(root, orch_bin, argv, timeout=10):
        calls.append(list(argv))
        if argv[0] == "slow":
            hold.wait(5)
        return {"argv": list(argv)}

    monkeypatch.setattr(server, "read_json", read_json)
    hold.set()
    server.kept_read(ws, None, ("slow", "--json"))  # nothing kept yet: not in the lane
    server.kept_read(ws, None, server.COUNTS)
    hold.clear()
    monkeypatch.setattr(server, "KEPT_FRESH", 0.0)
    server.kept_read(ws, None, ("slow", "--json"))  # an old answer: its renewal takes the lane and holds it
    server.kept_read(ws, None, server.COUNTS)  # queued behind it
    server.forget_counts()  # a click
    started = time.monotonic()
    assert server.read_counts(ws) == {"argv": list(server.COUNTS)}  # its own read, not the queued one
    assert time.monotonic() - started < 2
    hold.set()
    for _ in range(100):
        if not server._RENEWING:
            break
        time.sleep(0.05)
    assert calls.count(list(server.COUNTS)) == 2  # the queued renewal of a forgotten answer read nothing


def test_ORCH_3806_a_click_keeps_the_old_answer_while_a_slow_read_renews_it(ws, monkeypatch):
    """A click emptied every kept answer: the next page waited 15 s for a 14 s read and came up blank."""
    hold, answers = threading.Event(), iter([{"n": 1}, {"n": 2}])

    def read_json(root, orch_bin, argv, timeout=10):
        got = next(answers)
        if got["n"] == 2:
            hold.wait(5)
        return got

    monkeypatch.setattr(server, "read_json", read_json)
    monkeypatch.setattr(server, "FORGOT_WAIT", 0.2)
    assert server.read_counts(ws) == {"n": 1}
    server.forget_counts()
    started = time.monotonic()
    assert server.read_counts(ws) == {"n": 1}  # the old answer after a short wait, not a blank
    assert time.monotonic() - started < 2
    hold.set()
    for _ in range(100):
        if server._KEPT[(str(ws), "None", server.COUNTS)][1] == {"n": 2}:
            break
        time.sleep(0.05)
    assert server.read_counts(ws) == {"n": 2}


def test_ORCH_3806_only_a_click_that_may_change_something_forgets_and_only_what_it_changes(ws, monkeypatch):
    n = [0]

    def read_json(root, orch_bin, argv, timeout=10):
        n[0] += 1
        return {"n": n[0]}

    monkeypatch.setattr(server, "read_json", read_json)
    counts = server.read_counts(ws)
    listed = server.kept_read(ws, None, server.CHECKUP_LIST)
    for op, code in (("settings.set", 400), ("settings.set", 403), ("checkup.start", 409)):
        server.forget_after(op, code)  # refused: nothing changed
    assert server.read_counts(ws) == counts and server.kept_read(ws, None, server.CHECKUP_LIST) == listed
    server.forget_after("checkup.start", 200)
    assert server.read_counts(ws) == counts  # a check-up click never changes the counts
    assert server.kept_read(ws, None, server.CHECKUP_LIST) != listed
    server.forget_after("record.delete_detail", 504)  # cut off after the write: it may have happened
    assert server.read_counts(ws) != counts


def test_ORCH_3806_a_failed_read_after_a_click_does_not_make_every_page_wait(ws, monkeypatch):
    answers = iter([{"n": 1}, None, {"n": 3}])
    monkeypatch.setattr(server, "read_json", lambda *a, **k: next(answers))
    assert server.read_counts(ws) == {"n": 1}
    server.forget_after("settings.set", 500)  # failed after the write: it may have changed something
    assert server.read_counts(ws) == {"n": 1}  # the read failed: the old answer
    hit = server._KEPT[(str(ws), "None", server.COUNTS)]
    assert hit[0] != -math.inf and hit[1] == {"n": 1}  # an older answer now, served without the wait


def test_ORCH_3806_a_check_up_click_keeps_a_counts_read_on_its_way(ws, monkeypatch):
    hold = threading.Event()

    def read_json(root, orch_bin, argv, timeout=10):
        hold.wait(5)
        return {"argv": list(argv)}

    monkeypatch.setattr(server, "read_json", read_json)
    server.kept_read(ws, None, server.COUNTS, wait=0)  # a first counts read starts
    server.forget_after("checkup.start", 200)  # it is not about the counts
    hold.set()
    assert server.read_counts(ws) == {"argv": list(server.COUNTS)}
    assert (str(ws), "None", server.COUNTS) in server._KEPT  # kept, not thrown away as from before the click
