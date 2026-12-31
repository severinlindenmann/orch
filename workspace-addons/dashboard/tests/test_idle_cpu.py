"""An open tab that nobody looks at costs (almost) nothing (ORCH-2507).

Measured on 29 Nov: a dashboard process at 90 to 110% of a processor for hours. A tab kept its event stream open,
so the watcher looked at every file about once a second, and each changed file (helpers write several a second)
started a full build of the state, one after the other, for a page nobody saw. Now:
- the watcher stops looking when nobody has asked for the state for a while, and looks again at the next request;
- while nothing changes it looks less often;
- builds have a budget: a quarter of the time in the long run, a short burst free.
The share of a processor itself is measured on a real dashboard at 10,000 tickets by e2e/perf/check_limits.py
(limits.json: idle_cpu_percent)."""

import itertools
import threading
import time
from types import SimpleNamespace

import pytest

from orch_dashboard import events, state_cache
from orch_dashboard.events import Revisions


def _ws(tmp_path):
    root = tmp_path / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (root / ".orch" / "tickets" / "t_aaaaaa.json").write_text("{}")
    return root


class Counted(Revisions):
    def __init__(self, root):
        super().__init__(root)
        self.looks = []

    def fingerprint(self, ticket_files=None):
        self.looks.append(time.monotonic())
        return super().fingerprint(ticket_files)


def _until(what, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not what() and time.monotonic() < deadline:
        time.sleep(0.01)
    return what()


@pytest.fixture
def watched(tmp_path, monkeypatch):
    """A watcher with one open stream and a state cache's change hook; nobody has asked after 0.4 s."""
    monkeypatch.setattr(events, "ATTENTION", 0.4)
    rev = Counted(_ws(tmp_path))
    rev.changes = []
    rev.on_change = rev.changes.append
    assert rev.join()
    yield rev
    rev.leave()
    rev.close()


def test_the_watcher_stops_looking_when_nobody_asks(watched):
    assert _until(lambda: watched.resting), "the watcher rests once nobody asked for a while"
    n = len(watched.looks)
    (watched.root / ".orch" / "tickets" / "t_bbbbbb.json").write_text("{}")
    time.sleep(1.0)
    assert len(watched.looks) == n, "no look at the files while nobody asks"
    assert watched.changes == [], "and no build for a page nobody sees"


def test_the_next_request_wakes_the_watcher_and_finds_the_change(watched):
    assert _until(lambda: watched.resting)
    (watched.root / ".orch" / "tickets" / "t_bbbbbb.json").write_text("{}")
    watched.touch()  # a page asks for the state again (a hidden tab is shown)
    assert _until(lambda: watched.changes), "the change made meanwhile starts a build now"
    assert watched.changes == ["t_bbbbbb"]


def test_a_request_while_the_watcher_rests_gets_a_new_look(watched):
    assert _until(lambda: watched.resting)
    old = watched.seen
    (watched.root / ".orch" / "tickets" / "t_bbbbbb.json").write_text("{}")
    with watched.condition:  # the watcher cannot wake in between: this is the request's own look
        resting = watched.resting
    assert resting
    assert watched.current() != old, "never the watcher's old look"


def test_a_newly_opened_page_wakes_the_watcher(watched):
    assert _until(lambda: watched.resting)
    n = len(watched.looks)
    assert watched.join()  # its own look, then the watcher's
    try:
        assert _until(lambda: len(watched.looks) >= n + 2)
    finally:
        watched.leave()


def test_without_a_state_cache_the_watcher_keeps_looking(tmp_path, monkeypatch):
    """The streams alone carry the changes then (nothing ever asks for a state), as before."""
    monkeypatch.setattr(events, "ATTENTION", 0.2)
    rev = Counted(_ws(tmp_path))
    assert rev.join()
    try:
        time.sleep(0.6)
        n = len(rev.looks)
        assert _until(lambda: len(rev.looks) > n, 3)
        assert not rev.resting
    finally:
        rev.leave()
        rev.close()


def test_the_watcher_looks_less_often_while_nothing_changes(tmp_path, monkeypatch):
    """One look costs 20 ms here (a big workspace): after a change the watcher rests 16 times that, after a few
    looks that found nothing 24 times that, so quiet looks stay a few percent of a processor.
    The watcher reads a clock only the looks and its own rests move, and the change is written by the look that
    then finds it: with real time a loaded runner made a short rest look like a quiet one (ORCH-3433, ORCH-6522)."""
    clock = [1000.0]
    monkeypatch.setattr(events, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(events, "ATTENTION", float("inf"))
    change, found_by = threading.Event(), []

    class Slow(Counted):
        def fingerprint(self, ticket_files=None):
            if change.is_set() and not found_by:
                found_by.append(len(self.looks))  # this look is the first to see the file
                (self.root / ".orch" / "tickets" / "t_bbbbbb.json").write_text("{}")
            clock[0] += 0.02
            return super().fingerprint(ticket_files)

    rev = Slow(_ws(tmp_path))
    rev.on_change = lambda _tid: None
    # the rests the watcher asks for, by the number of looks before each
    rests, wait = {}, rev.condition.wait

    def noted(timeout=None):
        rests[len(rev.looks)] = timeout
        clock[0] += timeout
        return wait(0.005)

    rev.condition.wait = noted
    assert rev.join()
    try:
        assert _until(lambda: len(rev.looks) >= events.QUIET_LOOKS + 4, 60)
        assert rests[events.QUIET_LOOKS + 2] == pytest.approx(events.QUIET_FACTOR * 0.02)
        change.set()
        assert _until(lambda: found_by and len(rev.looks) >= found_by[0] + 3, 60)
        # after the look that found the change, and after the next one: the next look comes sooner again
        for n in (found_by[0] + 1, found_by[0] + 2):
            assert rests[n] == pytest.approx(events.REST_FACTOR * 0.02)
    finally:
        rev.leave()
        rev.close()


def test_a_state_request_counts_as_asked(tmp_path, monkeypatch):
    rev = Revisions(_ws(tmp_path))
    cache = state_cache.StateCache(rev.root, None, rev)
    monkeypatch.setattr(state_cache, "load_state", lambda *a, **kw: {"tickets": [], "rev": "r"})
    try:
        rev.asked = 0.0
        cache.get()
        assert time.monotonic() - rev.asked < 5
        rev.asked = 0.0
        cache.fresh()
        assert time.monotonic() - rev.asked < 5
    finally:
        cache.close()
        rev.close()


def _churn(cache):
    """Changes all the time, as helpers at work make them; returns the function that ends them."""
    stop = threading.Event()

    def changes():
        while not stop.wait(0.02):
            cache.kick()

    t = threading.Thread(target=changes, daemon=True)
    t.start()
    return lambda: (stop.set(), t.join())


def test_builds_get_a_quarter_of_the_time_once_the_burst_is_used(tmp_path, monkeypatch):
    """Changes all the time and a build that takes 0.2 s: builds do not run back to back for good (ORCH-2507: one
    changed file a second kept a 4,000-ticket workspace at 100% of a processor). Once the free burst is used,
    each build is followed by a rest of three times its cost."""
    builds = []

    def slow(*a, **kw):
        builds.append(time.monotonic())
        time.sleep(0.2)
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", slow)
    monkeypatch.setattr(state_cache, "BUILD_BURST", 0.0)
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.credit = 0.0
    cache.get()  # the first build, in the request
    end = _churn(cache)
    try:
        assert _until(lambda: len(builds) >= 5, 20)
    finally:
        end()
        cache.close()
    gaps = [b - a for a, b in itertools.pairwise(builds[2:])]  # between background builds
    assert min(gaps) >= 0.2 / state_cache.BUILD_SHARE - 0.1, f"builds {gaps} apart"


def test_a_build_that_keeps_two_processors_busy_costs_both(tmp_path, monkeypatch):
    """ORCH-5741: the budget counted a build's time, but it reads side by side: at 10,000 tickets the dashboard used
    more than half a processor where its budget says a quarter."""
    cpu = [0.0]

    def build(*a, **kw):
        time.sleep(0.05)
        cpu[0] += 0.4
        return {"tickets": [], "rev": "r"}

    monkeypatch.setattr(state_cache, "load_state", build)
    monkeypatch.setattr(state_cache.time, "process_time", lambda: cpu[0])
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.get()
    cache.kick()
    try:
        assert _until(lambda: not cache.busy, 5)
        assert cache.credit <= state_cache.BUILD_BURST - 0.35
    finally:
        cache.close()


def test_a_burst_of_changes_builds_as_fast_as_before(tmp_path, monkeypatch):
    """A few changes in a row after a quiet time (commands in the terminal, a helper finishing a step) do not
    wait for the budget: the page lagged seconds behind them otherwise (click-throughs a-ticket-tasks-manage and
    a-ticket-compact-28nov failed on exactly that)."""
    builds = []

    def slow(*a, **kw):
        builds.append(time.monotonic())
        time.sleep(0.2)
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", slow)
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.get()
    end = _churn(cache)
    try:
        assert _until(lambda: len(builds) >= 4, 20)
    finally:
        end()
        cache.close()
    gaps = [b - a for a, b in itertools.pairwise(builds[1:4])]
    assert max(gaps) < 0.2 + state_cache.MIN_GAP + 0.4, f"builds {gaps} apart within the free burst"


def test_a_cheap_build_keeps_the_short_rest(tmp_path, monkeypatch):
    """A small workspace is as quick as before: the rest between two builds stays MIN_GAP."""
    builds = []

    def quick(*a, **kw):
        builds.append(time.monotonic())
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", quick)
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.get()
    try:
        began = time.monotonic()
        cache.kick()
        assert _until(lambda: len(builds) >= 2)
        cache.kick()
        assert _until(lambda: len(builds) >= 3)
        assert time.monotonic() - began < state_cache.MIN_GAP + 1.0
    finally:
        cache.close()


def test_a_click_does_not_wait_for_the_budget(tmp_path, monkeypatch):
    """The build after a person's click (the rest of the page) starts after MIN_GAP, whatever the budget says,
    and the click fills the budget up again: the build for the files it changed (the watcher sees them as a
    change of their own) comes promptly too, not seconds later under the person's next click."""
    builds = []

    def slow(*a, **kw):
        builds.append(time.monotonic())
        time.sleep(0.4)
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", slow)
    monkeypatch.setattr(state_cache, "BUILD_BURST", 0.5)
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.credit = 0.0
    cache.get()
    try:
        cache.kick()
        assert _until(lambda: len(builds) == 2 and cache.credit < 0), "one background build uses the budget"
        cache.kick()  # a helper's change: it waits about 1.6 s for the budget
        time.sleep(0.1)
        clicked = time.monotonic()
        cache.quick({"tickets": [], "rev": "click"})
        assert _until(lambda: len(builds) == 3, 3)
        assert builds[2] - clicked < state_cache.MIN_GAP + 0.3, "the click's build waited for the budget"
        assert _until(lambda: not cache.busy, 3)
        again = time.monotonic()
        cache.kick()
        assert _until(lambda: len(builds) == 4, 3)
        assert builds[3] - again < state_cache.MIN_GAP + 0.3, "the build after a click waited for the budget"
    finally:
        cache.close()


def test_requests_during_the_rebuild_of_an_old_copy_do_not_start_one_more(tmp_path, monkeypatch):
    """An old copy is built again once. The page's requests that arrive while that build runs each asked for one
    more before: at 10,000 tickets every safety rebuild (seconds of a dozen `orch` processes) ran twice, and the
    second one landed in the perf check's next page loads (ORCH-2507, merge queue group of #3566)."""
    builds = []
    # the background build runs until the page stopped asking, however slow this Mac is
    asked = threading.Event()

    def slow(*a, **kw):
        builds.append(time.monotonic())
        if len(builds) == 2:
            asked.wait(5)
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", slow)
    monkeypatch.setattr(state_cache, "MAX_AGE", 0.0)  # every copy counts as old at once
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    try:
        cache.get()  # the first build, in the request
        cache.get()  # old: one background build
        assert _until(lambda: len(builds) == 2)
        for _ in range(5):  # the page keeps asking while it runs
            cache.get()
            time.sleep(0.02)
        asked.set()
        assert _until(lambda: not cache.busy)
        time.sleep(0.2)
        assert len(builds) == 2
        cache.get()  # old again, nothing running: built again
        assert _until(lambda: len(builds) == 3)
    finally:
        cache.close()


def test_two_requests_at_the_same_moment_start_one_build(tmp_path, monkeypatch):
    """A page asks for the state twice as it loads. Both requests saw the change and no build running, and the
    second one asked for a build again just after the first one's had begun: two full builds for one change at
    every first page (the second one, moved by the budget, ran in the perf check's idle minute; ORCH-2507)."""
    builds = []
    both = threading.Barrier(2)

    class Files:
        on_change = None
        now = "a"

        def fingerprint(self):
            return self.now

        def current(self):
            both.wait(5)  # both requests have looked before either asks for a build
            return self.now

    def slow(*a, **kw):
        builds.append(time.monotonic())
        time.sleep(0.3)
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", slow)
    files = Files()
    cache = state_cache.StateCache(_ws(tmp_path), None, files)
    try:
        cache.fresh()  # the first build
        files.now = "b"  # a change
        asks = [threading.Thread(target=cache.get, daemon=True) for _ in range(2)]
        for t in asks:
            t.start()
            time.sleep(0.05)  # the first request's build has begun when the second one asks
        for t in asks:
            t.join(5)
        assert _until(lambda: not cache.busy)
        time.sleep(0.2)
        assert len(builds) == 2
        assert cache.sig == "b"
    finally:
        cache.close()


def test_a_very_slow_build_does_not_put_the_next_ones_off_for_minutes(tmp_path, monkeypatch):
    """ORCH-6691: a build of 40 s left a debt of 30 s in the budget, and the next change waited two minutes for it
    while the page said "Newer changes are being loaded". The rest is BUILD_REST_MOST at most, and it pays the whole debt:
    the build after that is prompt again."""
    cpu, cost, builds = [0.0], [0.0], []

    def build(*a, **kw):
        builds.append(time.monotonic())
        cpu[0] += cost[0]  # what the build costs, without waiting for it here
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", build)
    monkeypatch.setattr(state_cache.time, "process_time", lambda: cpu[0])
    monkeypatch.setattr(state_cache, "BUILD_REST_MOST", 1.0)
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.get()
    try:
        cost[0] = 40.0
        cache.kick()
        assert _until(lambda: len(builds) == 2 and not cache.busy)
        cost[0] = 0.0
        cache.kick()  # a change made in the terminal: nobody clicked
        assert _until(lambda: len(builds) == 3, 4), "the change still waits for the slow build's debt"
        assert builds[2] - builds[1] >= 0.9, "a costly build is still followed by a rest"
        assert _until(lambda: not cache.busy)
        cache.kick()
        assert _until(lambda: len(builds) == 4, 4), "the debt is still there one build later"
        assert builds[3] - builds[2] < state_cache.MIN_GAP + 0.4
    finally:
        cache.close()


def test_a_page_nobody_clicks_on_gets_a_twentieth_of_the_time(tmp_path, monkeypatch):
    """ORCH-3671: a tab left open on a workspace where helpers change files all the time kept the dashboard at a
    quarter of a processor (and near a whole one while a build was slow) for hours. Once nobody clicked for
    IDLE_AFTER, each build is followed by a rest of 19 times its cost; a click makes them prompt again."""
    builds = []

    def slow(*a, **kw):
        builds.append(time.monotonic())
        time.sleep(0.1)
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", slow)
    monkeypatch.setattr(state_cache, "BUILD_BURST", 0.0)
    monkeypatch.setattr(state_cache, "IDLE_AFTER", 0.0)  # nobody clicked since the start
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.credit = 0.0
    cache.get()
    end = _churn(cache)
    try:
        assert _until(lambda: len(builds) >= 4, 20)
        gaps = [b - a for a, b in itertools.pairwise(builds[2:4])]
        assert min(gaps) >= 0.1 / state_cache.IDLE_SHARE - 0.1, f"builds {gaps} apart"
        monkeypatch.setattr(state_cache, "IDLE_AFTER", 60.0)
        n = len(builds)
        cache.active()  # somebody clicks on the page
        assert _until(lambda: len(builds) >= n + 3, 6)
        after = builds[n + 2] - builds[n + 1]  # MIN_GAP and the build: a quarter of the time again
        assert after < 0.1 / state_cache.BUILD_SHARE + state_cache.MIN_GAP + 0.4, (
            f"builds {after:.2f} s apart"
        )
    finally:
        end()
        cache.close()


def test_a_page_that_sits_open_builds_less_soon_after_the_last_click(tmp_path, monkeypatch):
    """ORCH-6800: for five minutes after a click the builds took a quarter of a processor while helpers wrote. A
    budget is a share of the time, so cheaper builds only came more often. Nobody clicked for CALM_AFTER: CALM_SHARE."""
    builds = []

    def slow(*a, **kw):
        builds.append(time.monotonic())
        time.sleep(0.2)
        return {"tickets": [], "rev": f"r{len(builds)}"}

    monkeypatch.setattr(state_cache, "load_state", slow)
    monkeypatch.setattr(state_cache, "BUILD_BURST", 0.0)
    monkeypatch.setattr(state_cache, "CALM_AFTER", 0.0)
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.active()  # a click just now: not idle yet, only calm
    cache.credit = 0.0
    cache.get()
    end = _churn(cache)
    try:
        assert _until(lambda: len(builds) >= 4, 20)
        gap = builds[3] - builds[2]
        assert gap >= 0.2 / state_cache.CALM_SHARE - 0.1, f"builds {gap:.2f} s apart"
        monkeypatch.setattr(state_cache, "CALM_AFTER", 60.0)
        n = len(builds)
        cache.active()  # somebody clicks on the page
        assert _until(lambda: len(builds) >= n + 3, 6)
        after = builds[n + 2] - builds[n + 1]
        assert after < 0.2 / state_cache.BUILD_SHARE + state_cache.MIN_GAP + 0.4, f"{after:.2f} s apart"
    finally:
        end()
        cache.close()


def test_a_long_burst_saved_up_while_clicking_is_not_spent_on_a_page_that_sits_open(tmp_path, monkeypatch):
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.active()
    cache.credit = state_cache.BUILD_BURST
    assert cache._credit() == state_cache.BUILD_BURST
    monkeypatch.setattr(state_cache, "CALM_AFTER", 0.0)
    assert cache._credit() == state_cache.CALM_BURST
    cache.active()  # somebody is back on the page: the full budget again
    assert cache.credit == state_cache.BUILD_BURST
    cache.close()


def test_the_watcher_looks_less_often_while_nobody_acts_even_when_files_change(tmp_path, monkeypatch):
    """ORCH-3671: helpers change some file every few seconds, so a look rarely finds nothing new and the watcher
    stayed at REST_FACTOR: a tenth of a processor for a tab nobody used. While the state cache says nobody acted
    on a page (idle), every rest is IDLE_FACTOR times the look before it (ORCH-6800: 24 times was still 6 of the 17%
    of a core an untouched page took)."""

    class Slow(Counted):
        def __init__(self, root):
            super().__init__(root)
            self.took = []

        def fingerprint(self, ticket_files=None):
            began = time.monotonic()
            time.sleep(0.02)
            news = self.root / ".orch" / "tickets" / f"t_{len(self.looks):06d}.json"
            news.write_text("{}")  # every look finds a change
            try:
                return super().fingerprint(ticket_files)
            finally:
                self.took.append(time.monotonic() - began)

    monkeypatch.setattr(events, "ATTENTION", 60)
    rev = Slow(_ws(tmp_path))
    rev.on_change = lambda _tid: None
    rev.idle = lambda: True
    assert rev.join()
    try:
        assert _until(lambda: len(rev.looks) >= 4, 60)
        for i in (1, 2):
            gap = rev.looks[i + 1] - rev.looks[i]
            assert gap >= min(events.IDLE_MOST, events.IDLE_FACTOR * rev.took[i]), (
                f"look {gap:.2f} s after one of {rev.took[i]:.3f} s"
            )
    finally:
        rev.leave()
        rev.close()


def test_an_untouched_page_reads_every_file_only_when_a_folder_moved(tmp_path, monkeypatch):
    """ORCH-6800: helpers write all the time, so there were never QUIET_LOOKS quiet looks in a row and every look went
    through every file. While nobody acts, a look at the few folders decides."""
    monkeypatch.setattr(events, "ATTENTION", 60)
    monkeypatch.setattr(events, "IDLE_FACTOR", 0)
    monkeypatch.setattr(events, "QUIET_LOOKS", 10**6)  # never quiet: only the idle state may skip a full look
    monkeypatch.setattr(events, "FULL_FACTOR", 10**9)
    rev = Counted(_ws(tmp_path))
    rev.changes = []
    rev.on_change = rev.changes.append
    rev.idle = lambda: True
    assert rev.join()
    try:
        assert _until(lambda: len(rev.looks) >= 2)
        time.sleep(0.3)
        n = len(rev.looks)
        time.sleep(1.0)
        assert len(rev.looks) == n, "no folder moved: no look at every file"
        (rev.root / ".orch" / "tickets" / "t_cccccc.json").write_text("{}")
        assert _until(lambda: rev.changes == ["t_cccccc"], 3), "a new file is found all the same"
    finally:
        rev.leave()
        rev.close()


def test_somebody_back_just_before_the_rest_begins_is_not_missed(tmp_path):
    rev = Counted(_ws(tmp_path))
    rev.clients = 1
    rev.look_again()  # the watcher is between its look and its rest: nobody waits on the condition yet
    began = time.monotonic()
    rev._pause(30)
    assert time.monotonic() - began < 5
    assert not rev.again, "for one rest only"
    rev.clients = 0
    rev.close()


def test_somebody_coming_back_ends_the_watchers_long_rest(tmp_path, monkeypatch):
    """ORCH-6800: the watcher rests up to IDLE_MOST while nobody acts; a person who comes back does not wait for it."""
    monkeypatch.setattr(events, "IDLE_FACTOR", 1e9)
    monkeypatch.setattr(events, "IDLE_MOST", 60.0)
    monkeypatch.setattr(state_cache, "load_state", lambda *a, **kw: {"tickets": [], "rev": "r"})
    rev = Counted(_ws(tmp_path))
    cache = state_cache.StateCache(rev.root, None, rev)
    cache.clicked = time.monotonic() - state_cache.IDLE_AFTER - 1
    assert cache.idle() and rev.join()
    try:
        assert _until(lambda: len(rev.looks) >= 2), "the join's look and the watcher's first"
        time.sleep(0.6)
        n = len(rev.looks)
        time.sleep(0.6)
        assert len(rev.looks) == n, "it rests"
        cache.active()
        assert _until(lambda: len(rev.looks) > n, 3), "and looks at once when somebody is back"
    finally:
        rev.leave()
        cache.close()
        rev.close()


def test_a_changed_ticket_waits_for_the_budgeted_build_while_nobody_acts(tmp_path, monkeypatch):
    """ORCH-3671: the quick copy for one changed ticket reads the whole Review list again. Helpers that write a
    ticket every few seconds kept it running outside any budget; while nobody acts on a page the change waits for
    the next background build instead. Somebody at the page gets the quick copy as before."""
    patched = []
    monkeypatch.setattr(
        state_cache, "patch_tickets", lambda r, o, held, tids, **k: patched.extend(tids) or (held, set(tids))
    )
    monkeypatch.setattr(
        state_cache, "load_state", lambda *a, **kw: {"tickets": [{"id": "t_aaaaaa"}], "rev": "r"}
    )
    cache = state_cache.StateCache(_ws(tmp_path), None, None)
    cache.get()
    cache.sig = "s1"  # a full build's copy (with a watcher it carries the files' look)
    kicks = []
    monkeypatch.setattr(cache, "kick", lambda *a, **kw: kicks.append(1))
    try:
        monkeypatch.setattr(state_cache, "IDLE_AFTER", 0.0)
        cache._changed("t_aaaaaa")
        assert patched == [] and kicks == [1], "no quick copy, the budgeted build takes the change"
        monkeypatch.setattr(state_cache, "IDLE_AFTER", 60.0)
        cache.active()
        cache._changed("t_aaaaaa")
        assert patched == ["t_aaaaaa"] and kicks == [1, 1]
    finally:
        cache.close()


def test_coming_back_to_an_open_tab_counts_like_a_reload(server, monkeypatch):
    """ORCH-5935: a tab nobody clicked for a while got slow builds until it was reloaded. The read a page sends
    when it is shown or picked again says so, and a plain poll still does not."""
    import urllib.request

    seen, real = [], state_cache.StateCache.active
    monkeypatch.setattr(state_cache.StateCache, "active", lambda self: seen.append(1) or real(self))
    for headers, counted in (({"X-Orch-Poll": "1"}, 0), ({"X-Orch-Poll": "1", "X-Orch-Back": "1"}, 1)):
        seen.clear()
        req = urllib.request.Request(server + "/api/state?have=abc", headers=headers)
        urllib.request.urlopen(req, timeout=30).read()
        assert len(seen) == counted, headers
