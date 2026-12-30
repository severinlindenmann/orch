"""Jobs waiting for a machine on GitHub (ORCH-454): the count, the shared answer, the day's peak and the hold.
A fake GitHub API: no network."""

from __future__ import annotations

import json

import pytest

from orch import cibusy

REPO = "acme/app"
NOW = 1_763_401_200.0  # 2025-11-17T17:40:00Z


class Api:
    def __init__(self, queued=(), running=(), jobs=None, fail=False):
        self.queued, self.running, self.jobs, self.fail = list(queued), list(running), jobs or {}, fail
        self.calls: list[str] = []
        self.created = "2025-11-17T17:20:00Z"  # 20 minutes before NOW

    def __call__(self, path):
        self.calls.append(path)
        if self.fail:
            return None
        if "status=queued" in path:
            return {"workflow_runs": [{"id": i} for i in self.queued]}
        if "status=in_progress" in path:
            return {"workflow_runs": [{"id": i} for i in self.running]}
        rid = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": [{"status": s, "created_at": self.created} for s in self.jobs.get(rid, [])]}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    from orch import addons

    monkeypatch.setattr(addons, "home", lambda root=None: tmp_path)
    return tmp_path


def test_counts_queued_and_waiting_jobs_of_queued_and_running_runs():
    api = Api(queued=[1], running=[2, 3], jobs={1: ["queued", "queued"], 2: ["in_progress", "queued"],
                                                 3: ["completed", "in_progress"]})  # fmt: skip
    assert cibusy.count(REPO, api) == 3


def test_an_unreadable_github_gives_none_and_never_blocks():
    assert cibusy.count(REPO, Api(fail=True)) is None
    assert cibusy.room(REPO, api=Api(fail=True), clock=lambda: 1000.0) == (True, None)
    assert cibusy.count("not a repo; rm", Api()) is None


def test_the_answer_is_shared_for_two_minutes_and_the_days_peak_is_kept():
    busy = Api(queued=[1], jobs={1: ["queued"] * 25})
    assert cibusy.room(REPO, api=busy, clock=lambda: 1_763_400_000.0) == (False, 25)
    calls = len(busy.calls)
    calm = Api()
    assert cibusy.waiting(REPO, api=calm, clock=lambda: 1_763_400_060.0) == 25  # shared answer, no read
    assert calm.calls == [] and len(busy.calls) == calls
    assert cibusy.waiting(REPO, api=calm, clock=lambda: 1_763_400_000.0 + cibusy.CACHE_SECS + 1) == 0
    day = next(iter(cibusy.peaks(REPO)))
    assert cibusy.peaks(REPO)[day]["n"] == 25  # a lower count later never lowers the peak
    assert cibusy.peaks("ACME/app")[day]["n"] == 25  # one repository whatever its case


def test_wait_room_waits_until_there_is_room_and_says_so_once(monkeypatch):
    counts = iter([30, 30, 5])
    said, slept, t = [], [], iter(range(0, 10_000, 60))
    monkeypatch.setattr(cibusy, "room", lambda repo, **kw: ((c := next(counts)) < cibusy.LIMIT, c))
    ok, n = cibusy.wait_room(REPO, say=said.append, sleep=slept.append, clock=lambda: next(t))
    assert (ok, n) == (True, 5) and len(slept) == 2 and len(said) == 1 and "30 jobs wait" in said[0]


def test_wait_room_gives_up_after_its_time(monkeypatch):
    t = iter(range(0, 100_000, 600))
    monkeypatch.setattr(cibusy, "room", lambda repo, **kw: (False, 40))
    ok, n = cibusy.wait_room(REPO, max_wait=1800, sleep=lambda s: None, clock=lambda: next(t))
    assert (ok, n) == (False, 40)


def test_cli_says_the_count_and_refuses_while_busy(proj, run, monkeypatch):
    monkeypatch.setattr(cibusy, "look", lambda repo, api=None, now=0: {"n": 4, "runs": 1, "waited": 9})
    code, out, _ = run("github", "ci-waiting", "--repo", REPO)
    assert code == 0 and "4 jobs of acme/app wait for a machine (limit 20)" in out
    monkeypatch.setattr(cibusy, "look", lambda repo, api=None, now=0: {"n": 25, "runs": 1, "waited": 9})
    code, out, err = run("github", "ci-waiting", "--repo", REPO, "--json")
    assert code == 2 and json.JSONDecoder().raw_decode(out)[0]["waiting"] == 25
    assert "start no runs now" in out + err
    code, out, err = run("github", "ci-waiting")
    assert code == 2 and "--repo owner/name" in out + err


def _full(api, now=NOW):
    cibusy.waiting(REPO, api=api, fresh=True, clock=lambda: now)
    return [v["full"] for v in cibusy.peaks(REPO).values() if "full" in v]


def test_one_full_run_that_fills_the_queue_is_a_peak_but_not_a_full_queue():
    """ORCH-6694: one full check run has about 70 jobs, over the limit all by itself."""
    assert _full(Api(running=[1, 2], jobs={1: ["queued"] * 23, 2: ["queued"] * 3})) == []
    assert [v["n"] for v in cibusy.peaks(REPO).values()] == [26]


def test_a_burst_of_runs_is_a_full_queue_also_after_a_higher_peak_of_one_run():
    assert _full(Api(running=[1], jobs={1: ["queued"] * 60})) == []
    small = {n: ["queued"] * 5 for n in range(1, 7)}
    (full,) = _full(Api(queued=list(small), jobs=small), NOW + 600)
    assert (full["n"], full["runs"]) == (30, 6)
    assert [v["n"] for v in cibusy.peaks(REPO).values()] == [60]


def test_two_full_runs_at_once_are_a_full_queue():
    (full,) = _full(Api(running=[1, 2], jobs={1: ["queued"] * 50, 2: ["queued"] * 40}))
    assert (full["n"], full["runs"]) == (90, 2)


def test_jobs_of_one_run_that_wait_over_an_hour_are_a_full_queue():
    api = Api(running=[1], jobs={1: ["queued"] * 23})
    assert _full(api) == []
    (full,) = _full(api, NOW + cibusy.LONG_WAIT)
    assert full["runs"] == 1 and full["waited"] >= cibusy.LONG_WAIT


def test_a_job_that_waits_for_a_persons_go_does_not_count_as_waiting_long():
    api = Api(running=[1], jobs={1: ["waiting"] * 23})
    assert _full(api, NOW + 5 * cibusy.LONG_WAIT) == []
