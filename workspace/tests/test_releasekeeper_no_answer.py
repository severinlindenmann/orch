"""ORCH-6088: a read from GitHub that got no answer is tried again within the same pass. Only reads, only for
network errors, at most 3 more times, and all tries of one pass share one cap."""

import contextlib
import json
import subprocess

import pytest
from test_releasekeeper import DEV, KNOWN, cfg

from orch import releasekeeper as rk
from orch import secreview
from orch.errors import Refused

DIAL = 'Post "https://api.github.com/graphql": dial tcp 140.82.121.6:443: connect: operation timed out'
NO_ANSWER = [
    DIAL,
    "read tcp 10.0.0.2:5000->140.82.121.6:443: read: connection reset by peer",
    "read tcp 10.0.0.2:5000->140.82.121.6:443: read: operation timed out",
    "net/http: TLS handshake timeout",
    "gh: Bad Gateway (HTTP 502)",
    "HTTP 503: Service Unavailable (https://api.github.com/graphql)",
    "non-200 OK status code: 504 Gateway Timeout body: ...",
]
REFUSALS = [
    "HTTP 401: Bad credentials (https://api.github.com/graphql)",
    "HTTP 403: API rate limit exceeded; the last request timed out (https://api.github.com/graphql)",
    "gh: Not Found (HTTP 404)",
    "gh: Validation Failed (HTTP 422)",
    "GraphQL: Could not resolve to a PullRequest with the number of 502. (repository.pullRequest)",
    "unknown flag: --jsn",
]


class Clock:
    """Time that only moves when the keeper pauses or a call takes `cost` seconds."""

    def __init__(self, monkeypatch):
        self.t, self.pauses = 1000.0, []
        monkeypatch.setattr(rk, "monotonic", lambda: self.t)
        monkeypatch.setattr(rk, "sleep", self.sleep)

    def sleep(self, s):
        self.pauses.append(s)
        self.t += s


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


@pytest.fixture
def proj_on(proj, run, new_ticket):
    (proj / "clone" / ".git").mkdir(parents=True)
    tid = new_ticket("Release keeper role")
    for k, v in (("keeper", tid), ("repo", "acme/app"), ("clone", str(proj / "clone"))):
        assert run("config", "set", f"github.release_{k}", v, "--by", "human:t")[0] == 0
    return proj


def world(tmp_path, clock, answers, cost=0.0, **over):
    """A real World whose processes answer from `answers` (the last one repeats): text = an error on stderr,
    a number = no answer until that time limit, anything else = its JSON."""
    w = rk.World(None, cfg(tmp_path, **over), None, known=KNOWN)
    w.calls, w.limits = [], []

    def run(argv, cwd=None, timeout=120):
        w.calls.append(argv[1:])
        w.limits.append(timeout)
        a = answers[min(len(w.calls), len(answers)) - 1]
        if a is TimeoutError:
            clock.t += timeout
            raise subprocess.TimeoutExpired(argv, timeout)
        clock.t += cost
        if isinstance(a, str):
            return subprocess.CompletedProcess(argv, 1, "", a)
        return subprocess.CompletedProcess(argv, 0, json.dumps(a), "")

    w._run = run
    return w


@pytest.mark.parametrize("error", NO_ANSWER)
def test_a_read_without_an_answer_is_tried_again(tmp_path, clock, error):
    w = world(tmp_path, clock, [error, error, [{"number": 7}]])
    assert w.open_prs() == [{"number": 7}]
    assert len(w.calls) == 3 and w.calls[0] == w.calls[1] == w.calls[2]
    assert len(clock.pauses) == 2 and w.no_answer_line() is None


def test_a_call_stopped_at_its_time_limit_is_tried_again(tmp_path, clock):
    w = world(tmp_path, clock, [TimeoutError, {"jobs": [{"name": "a"}]}])
    assert w.jobs(5, strict=True) == [{"name": "a"}]


def test_it_stops_after_three_more_tries_and_stays_a_refusal(tmp_path, clock):
    w = world(tmp_path, clock, [DIAL])
    with pytest.raises(Refused, match="dial tcp"):
        w.open_prs()
    assert len(w.calls) == 4 and sum(clock.pauses) < 30
    line = w.no_answer_line()
    assert "\n" not in line and "pr list" in line and "GitHub gave no answer" in line


@pytest.mark.parametrize("error", REFUSALS)
def test_a_refusal_is_never_tried_again(tmp_path, clock, error):
    w = world(tmp_path, clock, [error, [{"number": 7}]])
    with pytest.raises(Refused):
        w.open_prs()
    assert len(w.calls) == 1 and clock.pauses == [] and w.no_answer_line() is None


def test_an_answer_that_is_not_json_is_not_tried_again(tmp_path, clock):
    w = world(tmp_path, clock, [[]])
    w._run = lambda argv, **k: w.calls.append(argv) or subprocess.CompletedProcess(argv, 0, "timed out", "")
    with pytest.raises(Refused, match="not JSON"):
        w.open_prs()
    assert len(w.calls) == 1


def test_all_tries_of_a_pass_share_one_cap(tmp_path, clock):
    """GitHub is away for the whole pass and every call hangs to its limit: the tries together never take more
    than the cap; after that each read is made once, as before."""
    w = world(tmp_path, clock, [TimeoutError])
    first = 0
    for _ in range(6):
        with pytest.raises(subprocess.TimeoutExpired):
            w.open_prs()
        first += 120  # the call a read always made
    assert clock.t - 1000 - first <= rk.RETRY_PASS_S
    assert w.limits[-3:] == [120, 120, 120] and all(x > 0 for x in w.limits)
    assert rk.RETRY_PASS_S <= 300  # far below the hour a script may run


def test_quick_errors_use_the_cap_up_too(tmp_path, clock):
    w = world(tmp_path, clock, [DIAL], cost=1.0)
    for _ in range(60):
        with pytest.raises(Refused):
            w.open_prs()
    assert clock.t - 1000 - 60 <= rk.RETRY_PASS_S


def test_no_write_is_ever_tried_again(tmp_path, clock):
    w = world(tmp_path, clock, [DIAL])
    w.bot_ok = lambda: None
    for write in (lambda: w.rerun(5), lambda: w.dispatch("ci.yml", []), lambda: w.rerun_failed("5")):
        w.calls.clear()
        with pytest.raises(Refused):
            write()
        assert len(w.calls) == 1
    for force in (False, True):
        w.calls.clear()
        assert w.cancel_run(5, force=force) is False
        assert len(w.calls) == 1
    assert clock.pauses == []


@pytest.mark.parametrize(
    "args",
    [
        ["pr", "merge", "5"],
        ["pr", "comment", "5", "--body", "x"],
        ["workflow", "run", "ci.yml"],
        ["run", "rerun", "5"],
        ["api", "-X", "POST", "repos/o/r/x"],
        ["api", "-XPOST", "repos/o/r/x"],
        ["api", "repos/o/r/x", "--method=DELETE"],
        ["api", "repos/o/r/x", "-f", "a=b"],
        ["api", "graphql", "-f", "query=mutation{x}"],
        ["api", "graphql", "-f", "query=query{x}", "-f", "query=mutation{x}"],
    ],
)
def test_a_write_given_to_the_read_path_is_made_once(tmp_path, clock, args):
    w = world(tmp_path, clock, [DIAL])
    with pytest.raises(Refused):
        w._gh_json(args)
    assert len(w.calls) == 1 and clock.pauses == []


def test_the_windows_status_and_the_job_logs_are_reads(tmp_path, clock):
    w = world(tmp_path, clock, [DIAL, {"data": {}}])
    assert w.winvm_results() == [] and len(w.calls) == 2
    w = world(tmp_path, clock, [DIAL, "gh: Not Found (HTTP 404)"])
    assert w.all_passed(5) is False and len(w.calls) == 2
    w = world(tmp_path, clock, [DIAL, "gh: Not Found (HTTP 404)"])
    assert w.failed_tests(5) == [] and len(w.calls) == 2


def test_the_bot_check_is_a_read_and_still_needs_the_bots_name(tmp_path, clock):
    w = world(tmp_path, clock, [DIAL], bot="the-bot")
    with pytest.raises(Refused, match="does not act as the bot"):
        w.bot_ok()
    assert len(w.calls) == 4 and w._bot_checked is False


def test_the_security_check_still_holds_the_release_without_an_answer(tmp_path, clock, monkeypatch):
    """A doubt stays "wait": after the tries the pass holds the release exactly as before."""
    w = world(tmp_path, clock, [DIAL])
    monkeypatch.setattr(
        w, "heads", lambda: {"develop": DEV, "green": DEV, "main": "m" * 40, "unreleased": []}
    )
    for name in ("develop_red", "winvm_red", "quarantine_red"):
        monkeypatch.setattr(rk, name, lambda *a: [])
    monkeypatch.setattr(rk.cihang, "tend", lambda *a: [])
    monkeypatch.setattr(secreview, "tend", lambda w, st, role: (w.open_prs(), []))
    monkeypatch.setattr(w, "open_release", lambda: None)
    seen = []
    monkeypatch.setattr(rk, "fix_lane", lambda w, st, hold, holds: seen.append(holds) or ["stop"])
    monkeypatch.setattr(w, "changes", list)
    st = {}
    with contextlib.suppress(Refused):  # the later reads of the pass got no answer either
        rk.pass_once(w, st, "ORCH-79", None)
    assert seen == [["the security check could not run"]] and w.did == [] and not st.get("release")


def test_the_pass_says_it_in_one_line(proj_on, clock, monkeypatch):
    w = rk.World(proj_on, rk.Cfg(proj_on), None, known=KNOWN)
    w._run = lambda argv, **k: subprocess.CompletedProcess(argv, 1, "", DIAL)

    def two_reads(w, *a):
        for read in (w.open_prs, w.urgent):
            with pytest.raises(Refused):
                read()
        return ["nothing to do"]

    monkeypatch.setattr(rk, "pass_once", two_reads)
    lines = rk.run(proj_on, dry_run=True, world=w)["lines"]
    assert lines[0] == "nothing to do" and len(lines) == 2
    assert "GitHub gave no answer to 2 reads" in lines[1]
