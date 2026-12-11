"""ORCH-3818: the Merge when green and failed-checks watchers read this round's poll (prs.json) first and ask
GitHub only when a pull request could need them. Fake GitHub that counts every read: no network."""

from __future__ import annotations

from datetime import UTC, datetime

from test_checks import FakeGitHub as ChecksGitHub
from test_checks import Limit, Waker, job
from test_checks import ticket as checks_ticket
from test_switch import FakeGitHub as SwitchGitHub
from test_switch import ticket as switch_ticket

from orch_pull_requests import checks, poll, switch

REPO = "acme/app"
NOW = 1000.0
HEAD = "a" * 40


def url(n: int) -> str:
    return f"https://github.com/{REPO}/pull/{n}"


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def polled(ws, rows: dict[int, dict], at: float = NOW, error: str | None = None) -> None:
    """prs.json as the poll of this round leaves it: {number: {state, draft, head_sha, word}}."""
    rec = {"polled_at": stamp(at), "own": True, "open": list(rows)}
    if error:
        rec["error"] = error
    prs = {
        url(n): {
            "repo": REPO, "number": n, "url": url(n), "state": r.get("state", "OPEN"),
            "draft": r.get("draft", False), "head_sha": r.get("head_sha", HEAD),
            "checks": {"word": r.get("word", "passed")},
        }
        for n, r in rows.items()
    }  # fmt: skip
    poll.save(ws, {"schema": poll.SCHEMA, "polled_at": stamp(at), "repos": {REPO: rec}, "prs": prs})


# -- poll.fresh ------------------------------------------------------------------------------------------------
def test_fresh_keeps_only_rows_of_repositories_read_lately_without_an_error(ws):
    assert poll.fresh(ws, NOW) == {}  # no prs.json yet: nothing is trusted
    polled(ws, {1: {}})
    assert list(poll.fresh(ws, NOW)) == ["acme/app#1"]
    assert poll.fresh(ws, NOW + poll.FRESH_SECS + 1) == {}  # an old read is not trusted
    assert poll.fresh(ws, NOW - 5) == {}  # nor one from the future
    polled(ws, {1: {}}, error="GitHub could not be read just now")
    assert poll.fresh(ws, NOW) == {}


# -- Merge when green (switch.tend) ----------------------------------------------------------------------------
def stend(ws, gh, at=NOW):
    return switch.tend(ws, gh, clock=lambda: at, log=lambda s: None)


def test_switch_does_not_read_a_draft_or_closed_pull_request_the_poll_already_read(ws):
    switch_ticket(ws, 1, 2)
    polled(ws, {1: {"draft": True}, 2: {"state": "MERGED"}})
    gh = SwitchGitHub({1: {"isDraft": True}, 2: {"state": "MERGED"}})
    got = stend(ws, gh)
    assert gh.calls == [] and got["added"] == []
    assert dict(got["skipped"]) == {url(1): "a draft", url(2): "not open"}


def test_switch_reads_github_when_the_poll_row_says_it_could_go_in_line(ws):
    switch_ticket(ws, 1)
    polled(ws, {1: {"head_sha": f"{1:040d}"}})
    gh = SwitchGitHub({1: {}})
    assert stend(ws, gh)["added"] == [url(1)] and gh.calls and set(gh.calls) == {1}  # admit reads it too


def test_switch_without_a_fresh_poll_reads_github_as_before(ws):
    switch_ticket(ws, 1)
    polled(ws, {1: {"draft": True}}, at=NOW - poll.FRESH_SECS - 60)
    gh = SwitchGitHub({1: {"isDraft": True}})
    assert dict(stend(ws, gh)["skipped"]) == {url(1): "a draft"} and gh.calls == [1]


def test_switch_backs_off_at_the_same_commit_after_it_left_the_queue(ws):
    from orch_pull_requests import store

    switch_ticket(ws, 1)
    head = f"{1:040d}"
    gh = SwitchGitHub({1: {}})
    polled(ws, {1: {"head_sha": head}})
    assert stend(ws, gh)["added"] == [url(1)]
    store.remove(ws, url(1), switch.BY)  # it left the queue (say its checks failed)
    gh.calls.clear()
    polled(ws, {1: {"head_sha": head}}, at=NOW + 60)
    assert dict(stend(ws, gh, NOW + 60)["skipped"]) == {url(1): switch.SOON}
    assert gh.calls == []  # too soon at this commit: known without GitHub
    # its checks failed at this commit: GitHub says so once, then the poll's row stands for RETRY_SECS
    gh.prs[1]["failed"] = True
    at = NOW + switch.RETRY_SECS + 1
    polled(ws, {1: {"head_sha": head, "word": "failed"}}, at=at)
    assert dict(stend(ws, gh, at)["skipped"]) == {url(1): switch.FAILED_HERE} and gh.calls == [1]
    for later in (at + 60, at + 120):
        polled(ws, {1: {"head_sha": head, "word": "failed"}}, at=later)
        assert dict(stend(ws, gh, later)["skipped"]) == {url(1): switch.FAILED_HERE}
    assert gh.calls == [1]
    # the poll sees it green again (a rerun passed): GitHub is read at once and it goes back in line
    gh.prs[1]["failed"] = False
    polled(ws, {1: {"head_sha": head, "word": "passed"}}, at=at + 180)
    assert stend(ws, gh, at + 180)["added"] == [url(1)] and len(gh.calls) > 1


# -- failed checks (checks.tend) -------------------------------------------------------------------------------
class CountingChecks(ChecksGitHub):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.reads: list[int] = []

    def checks(self, u):
        self.reads.append(int(u.rsplit("/", 1)[1]))
        return super().checks(u)


def ctend(ws, gh, waker, at=NOW):
    return checks.tend(ws, gh, take=Limit(), wake_fn=waker, clock=lambda: at, log=lambda s: None,
                       room=lambda repo: (True, 0))  # fmt: skip


def test_failed_checks_does_not_read_green_running_or_closed_pull_requests(ws):
    checks.set_on(ws, True)
    checks_ticket(ws, 1, 2, 3, 4)
    polled(ws, {1: {"word": "passed"}, 2: {"word": "running"}, 3: {"word": "none"}, 4: {"state": "CLOSED"}})
    gh = CountingChecks({n: [job("test", "SUCCESS", n)] for n in (1, 2, 3, 4)})
    got = ctend(ws, gh, Waker())
    assert gh.reads == [] and got["woke"] == [] and got["reran"] == []


def test_failed_checks_reads_a_failure_once_and_then_backs_off_at_that_commit(ws):
    checks.set_on(ws, True)
    tid = checks_ticket(ws, 1)
    polled(ws, {1: {"word": "failed"}})
    gh, waker = CountingChecks({1: [job("test", "FAILURE", 11)]}), Waker()
    assert ctend(ws, gh, waker)["woke"] == [url(1)] and gh.reads == [1]
    assert [t for t, _ in waker.calls] == [tid]
    for later in (NOW + 60, NOW + 120):  # told at this commit: no second read, no second wake
        polled(ws, {1: {"word": "failed"}}, at=later)
        assert ctend(ws, gh, waker, later)["woke"] == []
    assert gh.reads == [1] and len(waker.calls) == 1
    # a new commit that fails again: read and told again
    gh.head = "b" * 40
    polled(ws, {1: {"word": "failed", "head_sha": "b" * 40}}, at=NOW + 180)
    assert ctend(ws, gh, waker, NOW + 180)["woke"] == [url(1)] and gh.reads == [1, 1]


def test_failed_checks_reads_a_cancelled_job_to_run_it_again(ws):
    checks.set_on(ws, True)
    checks_ticket(ws, 1)
    polled(ws, {1: {"word": "failed"}})  # the poll counts a cancelled job as not green
    gh = CountingChecks({1: [job("test", "CANCELLED", 11)]})
    assert ctend(ws, gh, Waker())["reran"] == [(url(1), "ci / test")] and gh.reads == [1]


def test_failed_checks_without_a_fresh_poll_reads_github_as_before(ws):
    checks.set_on(ws, True)
    checks_ticket(ws, 1)
    polled(ws, {1: {"word": "passed"}}, error="GitHub's read limit is used up for now")
    gh = CountingChecks({1: [job("test", "SUCCESS", 11)]})
    ctend(ws, gh, Waker())
    assert gh.reads == [1]
