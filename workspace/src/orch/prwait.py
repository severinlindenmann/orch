"""Wait for a pull request's checks and merge it on green, without an AI call (`orch ref wait`).

The verdict follows the rules the helpers' hand-made pr-green script learned the hard way (its recorded cases
are the tests in tests/fixtures/prwait/):

- a draft is never green (a draft runs only the light CI, so all its checks can pass without the full run);
- wait until at least one check exists, none is pending, every required check of the base branch exists, and
  no pull-request workflow run of the head is still queued or running (a second workflow can register its
  checks after the first one finished: PR 978, 16 Nov);
- green ONLY when every check is SUCCESS; when the base branch has required checks, a SKIPPED (path-filtered)
  job is accepted only while no check failed and every required check is present and SUCCESS;
- FAILURE, CANCELLED, TIMED_OUT, NEUTRAL, ACTION_REQUIRED, no checks in time, or still pending at the timeout:
  never green. Anything unreadable keeps waiting or reads as not green, never as green.

A check that failed only by timeout (TIMED_OUT) or by a network error in its log is run once more by orch
(`gh run rerun --failed`, one retry per pull request and commit) before the verdict says red; each retry is
counted (checkretry.py, shown on Insights). A real failure is red after that one retry.

A merge queue group (queue=True, ORCH-1118): once a check failed, the rest of its run ends (ORCH-2670: it is
no longer cancelled), then only the failed jobs run once more whatever the reason (a flaky test must not split
a group of ten). Green then: merged. Red again: the rest is cancelled and the queue splits the group.

Merging (`--merge`) takes only the commit that was checked (`--match-head-commit`) and runs with the helper's
own GitHub login; GitHub's branch rules decide the rest. When the base branch got commits since the branch
last took it in and they touch a file the pull request changes (or a test file of the same module), the
base branch is taken in and the checks are waited for once more, so two green pull requests on the same
code cannot break it together. A pull request a person merges with a Merge card is never merged here.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field

from orch import checkretry, cibusy, ghlimit
from orch.errors import Refused
from orch.ghmerge import is_pr_url  # noqa: F401  (orch ref wait checks addresses with it)

NO_CHECKS_SECS = 900  # a fresh push reports no checks for a while; after this long that is an answer
TIMEOUT_SECS = 3600
# How much longer a wait goes on past TIMEOUT_SECS while nothing failed and every unfinished check still
# waits for a machine at GitHub (ORCH-5099). Giving up there helps nobody: the next try joins the same line
# at its end.
MACHINE_WAIT_SECS = 5400
POLL_SECS = 60
SAY_SECS = 60  # at most one progress line a minute while it waits
FIRST_NAP = 30
NET_TRIES = 7
NET_SLEEP = 20
# errors where the request never reached GitHub: a retry can never make a second merge or comment
NET_ERROR = re.compile(
    r"connection refused|connect: |could not resolve host|failed to connect|no route to host"
    r"|network is unreachable",
    re.I,
)
# lines of a failed job's log that mean the job could not reach something, not that the code is wrong
LOG_NET_ERROR = re.compile(
    r"connection reset|connection timed out|connection refused|temporary failure in name resolution"
    r"|could not resolve host|network is unreachable|econnreset|etimedout|econnrefused|socket hang up"
    r"|tls handshake timeout|read timed out|received request to deprovision|runner has received a shutdown",
    re.I,
)
UNEXPANDED = "${{"  # a draft-time matrix job whose name was never expanded
HARD = ("FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR")  # a check that is red for sure
OLD = (*HARD, "CANCELLED")  # what a job just run once more still shows until it runs again
CANCEL_WAIT_SECS = 180  # how long cancelled workflow runs may take to end before their jobs are run again


@dataclass
class Verdict:
    green: bool
    why: str
    checks: list = field(default_factory=list)  # [(name, state)] as seen last, green first
    # not green because GitHub did not answer in time (unreadable, no checks, timeout), not because a check
    # failed: a caller that can try again later does not count it as red
    unknown: bool = False
    retried: list = field(default_factory=list)  # check names orch ran once more before this verdict
    stopped: bool = False  # the caller's stop() said to stop waiting (the merge queue's group behind another)

    def line(self) -> str:
        return f"GREEN: {self.why}" if self.green else f"NOT green: {self.why}"


class Replay:
    """Plays a recorded case: {"repo", "isDraft", "required", "polls": [<checks list> | {"checks", "runs"}]}.
    Each poll counts as POLL_SECS; the last poll repeats. No GitHub, no waiting."""

    def __init__(self, data: dict):
        polls = data.get("polls") if isinstance(data, dict) else None
        if not isinstance(polls, list) or not polls:
            raise Refused("The recorded case has no polls.")
        self.data, self.polls, self.n, self.t = data, polls, 0, 0.0
        self.repo = str(data.get("repo") or "severinlindenmann/orch")

    def is_draft(self):
        v = self.data.get("isDraft")
        return False if v is None else v

    def required(self) -> list[str]:
        req = self.data.get("required")
        self.fallback = self.data.get("requiredFrom") == "default branch"
        return list(req) if isinstance(req, list) else []  # a recorded case lists its base branch's

    def look(self) -> tuple[list, str]:
        p = self.polls[min(self.n, len(self.polls) - 1)]
        self.n += 1
        p = {"checks": p} if isinstance(p, list) else p
        runs = p.get("runs") or []
        open_ = sorted({r["name"] for r in runs if r.get("status") != "completed"})
        return list(p.get("checks") or []), ", ".join(open_)

    def sleep(self, secs: float) -> None:
        self.t += secs

    def elapsed(self) -> float:
        return self.t

    def take(self, kind: str, what: str) -> bool:
        return True  # a recorded case writes nothing to GitHub

    def count(self, kind: str, what: str) -> None:
        self.counted = [*getattr(self, "counted", []), (kind, what)]  # a recorded case writes nothing

    def retryable(self, names: list[str]) -> str:
        """Why these failed checks may run again ('timeout', 'network'), or '' when one is a real failure."""
        states = {c.get("name"): c.get("state") for c in self.polls_last()}
        if names and all(states.get(n) == "TIMED_OUT" for n in names):
            return "timeout"
        net = set(self.data.get("networkFailed") or [])
        return "network" if names and set(names) <= net else ""

    def polls_last(self) -> list:
        p = self.polls[min(max(self.n - 1, 0), len(self.polls) - 1)]
        p = {"checks": p} if isinstance(p, list) else p
        return [c for c in p.get("checks") or [] if isinstance(c, dict)]

    def rerun(self, names: list[str], cancelled: bool = False) -> bool:
        self.reran = list(names)
        return True

    def ci_room(self) -> tuple[bool, int | None]:
        busy = self.data.get("ciWaiting")  # jobs waiting for a machine in the recorded case
        return (not isinstance(busy, int) or busy < cibusy.LIMIT), busy

    def cancel_runs(self) -> bool:
        self.cancels = getattr(self, "cancels", 0) + 1
        return True

    def say(self, text: str) -> None:
        self.said = [*getattr(self, "said", []), (self.t, text)]  # a recorded case keeps its lines


def _run(argv: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    """One gh call with the helper's own environment; a connection-level failure is retried (the request
    never reached GitHub), anything else comes back at once."""
    for i in range(NET_TRIES):
        try:
            got = subprocess.run(
                argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, stdin=subprocess.DEVNULL,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            got = subprocess.CompletedProcess(argv, 124, "", "connect: timed out")
        except OSError:
            raise Refused("This needs the GitHub command line (gh), signed in.") from None
        if got.returncode == 0 or not NET_ERROR.search(got.stderr or "") or i == NET_TRIES - 1:
            return got
        time.sleep(NET_SLEEP)
    return got  # pragma: no cover


NOT_SIGNED_IN = "GitHub isn't signed in on this computer. Sign in once: gh auth login. Then try again."


def signed_out(gh: str) -> bool:
    """Asked only after GitHub did not show a pull request: is it because gh is not signed in here? Then "try
    again" or "fix it, push" would send the person the wrong way."""
    got = _run([gh, "auth", "status", "--hostname", "github.com"])
    said = f"{got.stdout or ''}\n{got.stderr or ''}".lower()
    # only "not logged in": with GitHub unreachable gh calls a stored login invalid and names it too
    return got.returncode != 0 and "not logged in" in said


class Live:
    """Reads one pull request at GitHub through gh."""

    def __init__(self, url: str):
        m = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/([0-9]+)", url)
        if m is None:
            raise Refused("That is not a GitHub pull request address.")
        gh = shutil.which("gh")
        if gh is None:
            raise Refused("This needs the GitHub command line (gh), signed in.")
        self.gh, self.url, self.repo, self.num = gh, url, m[1], m[2]
        self.start = time.monotonic()
        self.base = ""
        self.last: list = []
        self.unread = False  # the last look got no list of checks from GitHub (an error, not "no checks")

    def take(self, kind: str, what: str) -> bool:
        """Wait for room in this computer's hourly GitHub write limit (orch github writes), then count it."""
        said = [0.0]

        def on_wait(left: float, waited: float) -> None:
            if waited - said[0] >= SAY_SECS or waited == 0:
                said[0] = waited
                self.say(_room_line(self.url, kind, left, waited))

        return ghlimit.take(kind, what, on_wait=on_wait)

    def count(self, kind: str, what: str) -> None:
        """Count a write that did not wait for room (the merge queue's merges: one per run of the checks)."""
        ghlimit.count(kind, what)

    def gh_json(self, *args: str):
        got = _run([self.gh, *args])
        if got.returncode != 0:
            return None
        try:
            return json.loads(got.stdout)
        except ValueError:
            return None

    def view(self) -> dict | None:
        """{state, isDraft, baseRefName, headRefOid} or None when GitHub did not answer."""
        v = self.gh_json("pr", "view", self.url, "--json", "state,isDraft,baseRefName,headRefOid")
        if not isinstance(v, dict) or not isinstance(v.get("headRefOid"), str):
            return None
        self.base = v.get("baseRefName") or self.base
        return v

    def is_draft(self):
        v = self.view()
        return None if v is None else v.get("isDraft")

    def _rules(self, branch: str) -> list[str]:
        """The required checks of `branch`'s rules; Refused when GitHub did not say."""
        rules = self.gh_json("api", f"repos/{self.repo}/rules/branches/{branch}") if branch else None
        if not isinstance(rules, list):
            raise Refused(f"could not read the rules of the branch {branch or '(unknown)'}")
        out: list[str] = []
        for r in rules:
            if isinstance(r, dict) and r.get("type") == "required_status_checks":
                for c in (r.get("parameters") or {}).get("required_status_checks") or []:
                    if isinstance(c, dict) and c.get("context") and c["context"] not in out:
                        out.append(c["context"])
        return out

    def required(self) -> list[str]:
        """The required checks of the branch the pull request goes INTO. A branch without any of its own (a
        release into main) falls back to the repository's default branch's (self.fallback): the pull
        request must report each of them, a skipped one counts as GitHub counts it, and one must pass."""
        self.fallback = False
        base = self.base or (self.view() or {}).get("baseRefName") or ""
        own = self._rules(base)
        if own:
            return own
        repo = self.gh_json("api", f"repos/{self.repo}")
        default = repo.get("default_branch") if isinstance(repo, dict) else None
        if not isinstance(default, str) or not default or default == base:
            return []
        self.fallback = True
        return self._rules(default)

    def look(self) -> tuple[list, str]:
        v = self.view()
        got = _run([self.gh, "pr", "checks", self.url, "--json", "name,state,bucket,link"])
        try:  # gh pr checks exits non-zero while checks are pending or failed: read the list anyway
            checks = json.loads(got.stdout) if got.stdout.strip() else None
        except ValueError:
            checks = None
        # only gh's own "no checks reported" says there are none; a dropped call says nothing (ORCH-4786)
        self.unread = not isinstance(checks, list) and "no checks reported" not in (got.stderr or "")
        checks = checks if isinstance(checks, list) else []
        self.last = [c for c in checks if isinstance(c, dict)] if isinstance(checks, list) else []
        if v is None:
            return checks if isinstance(checks, list) else [], "(pull request unreadable)"
        runs = self.gh_json("api", f"repos/{self.repo}/actions/runs?head_sha={v['headRefOid']}&per_page=100")
        if not isinstance(runs, dict) or not isinstance(runs.get("workflow_runs"), list):
            return checks if isinstance(checks, list) else [], "(workflow runs unreadable)"
        rows = [r for r in runs["workflow_runs"] if isinstance(r, dict)]
        open_ = sorted(
            {
                r.get("name") or "?"
                for r in rows
                if str(r.get("event") or "").startswith("pull_request") and r.get("status") != "completed"
            }
        )
        checks = settle(checks if isinstance(checks, list) else [], rows, self.job, self.repo)
        self.last = checks
        return checks, ", ".join(open_)

    def job(self, job: int) -> dict | None:
        """One Actions job as GitHub shows it (status, conclusion, run_attempt); None when unreadable."""
        v = self.gh_json("api", f"repos/{self.repo}/actions/jobs/{int(job)}")
        return v if isinstance(v, dict) else None

    def landed(self, head: str, base: str) -> list[str] | None:
        """Files changed on the base branch since the branch last took it in ([] when nothing landed)."""
        got = self.gh_json("api", f"repos/{self.repo}/compare/{head}...{base}")
        if not isinstance(got, dict) or not isinstance(got.get("ahead_by"), int):
            return None
        if got["ahead_by"] == 0:
            return []
        if got.get("files") == []:
            # commits whose sum changes no file: the empty merge commit of a queue group that this branch was
            # built on top of (ORCH-1118: six green groups were never merged because this read as unknown)
            return []
        files = [f.get("filename") for f in got.get("files") or [] if isinstance(f, dict)]
        return [f for f in files if isinstance(f, str)] or None  # no file list at all: unknown

    def changed_files(self) -> list[str] | None:
        got = _run([self.gh, "pr", "diff", self.url, "--name-only"], 60)
        names = [x.strip() for x in got.stdout.splitlines() if x.strip()] if got.returncode == 0 else []
        return names or None

    def update_branch(self, head: str) -> str | None:
        """Take the base branch in on GitHub (a merge commit, as a person's Update branch button); the new
        newest commit, or None when GitHub could not (a conflict)."""
        got = _run(
            [self.gh, "api", "-X", "PUT", f"repos/{self.repo}/pulls/{self.num}/update-branch",
             "-f", f"expected_head_sha={head}"],
            60,
        )  # fmt: skip
        if got.returncode != 0:
            return None
        for i in range(20):  # GitHub makes the merge commit a moment later
            if i and i % 4 == 0:
                base = self.base or "the base branch"
                self.say(f"{i // 4} min: waiting for GitHub to take {base} into {self.url}.")
            time.sleep(15)
            v = self.view()
            if v and v.get("headRefOid") != head:
                new = v["headRefOid"]
                # only GitHub's own merge of the checked commit and the base branch: any other new commit
                # (someone pushed meanwhile) is never taken for it
                if not self.merge_of(new, head):
                    return None
                self.start = time.monotonic()  # the wait for the new checks starts now
                return new
        return None

    def merge_of(self, sha: str, head: str) -> bool:
        """True when `sha` is a merge commit whose first parent is `head` and whose second parent is on the
        base branch."""
        got = self.gh_json("api", f"repos/{self.repo}/commits/{sha}")
        parents = [p.get("sha") for p in (got or {}).get("parents") or [] if isinstance(p, dict)]
        if len(parents) != 2 or parents[0] != head:
            return False
        on_base = self.gh_json("api", f"repos/{self.repo}/compare/{self.base}...{parents[1]}")
        return isinstance(on_base, dict) and on_base.get("ahead_by") == 0

    def head_runs(self, head: str) -> list[dict] | None:
        """The head's pull-request workflow runs; None when GitHub did not answer."""
        runs = self.gh_json("api", f"repos/{self.repo}/actions/runs?head_sha={head}&per_page=100")
        rows = runs.get("workflow_runs") if isinstance(runs, dict) else None
        if not isinstance(rows, list):
            return None
        return [
            r for r in rows if isinstance(r, dict) and str(r.get("event") or "").startswith("pull_request")
        ]

    def failed_runs(self, head: str, cancelled: bool = False) -> list[dict]:
        """The head's red runs. cancelled: also those GitHub ended as cancelled, when a check that counts now
        is red or cancelled in it (never an older run that a newer one replaced)."""
        links = (JOB_LINK.match(str(c.get("link") or "")) for c in self.last if c.get("state") in OLD)
        shown = {m[2] for m in links if m} if cancelled else set()
        return [
            r
            for r in self.head_runs(head) or []
            if r.get("conclusion") in ("failure", "timed_out")
            or (r.get("conclusion") == "cancelled" and str(r.get("id")) in shown)
        ]

    def cancel_runs(self) -> bool:
        """Cancel the head's unfinished workflow runs (a merge queue group that is red already) and wait until
        they ended, so their jobs can run again. True when every run of the head has ended (nothing was left
        running, or the cancels went through in time); False when one may still run or GitHub did not say."""
        v = self.view()
        rows = self.head_runs(v["headRefOid"]) if v is not None else None
        if rows is None:
            return False
        open_ = [r for r in rows if r.get("status") != "completed"]
        if not open_:
            return True
        if not self.take("other", f"{self.url} cancel the rest of a red run"):
            return False
        for r in open_:
            _run([self.gh, "run", "cancel", str(r.get("id")), "--repo", self.repo], 60)
        end = time.monotonic() + CANCEL_WAIT_SECS
        while time.monotonic() < end:
            time.sleep(10)
            rows = self.head_runs(v["headRefOid"])
            if rows is not None and all(r.get("status") == "completed" for r in rows):
                _say(self, f"Cancelled the rest of the checks of {self.url}.")
                return True
        return False

    def retryable(self, names: list[str]) -> str:
        """'timeout' when every failed check timed out, 'network' when every other failed job's log shows a
        network error, else '' (a real failure is never retried)."""
        v = self.view()
        if not names or v is None:
            return ""
        states = {c.get("name"): c.get("state") for c in self.last}
        if all(states.get(n) == "TIMED_OUT" for n in names):
            return "timeout"
        runs = self.failed_runs(v["headRefOid"])
        if not runs or len(runs) > 6:
            return ""
        for r in runs:
            got = _run([self.gh, "run", "view", str(r.get("id")), "--repo", self.repo, "--log-failed"], 90)
            log = got.stdout[-200_000:] if got.returncode == 0 else ""
            if not LOG_NET_ERROR.search(log):
                return ""
        return "network"

    def rerun(self, names: list[str], cancelled: bool = False) -> bool:
        """Run the failed jobs of the head's failed workflow runs once more; False when GitHub would not.
        cancelled: also the runs that ended as cancelled: one job cancelled or past its time limit makes the
        whole run that, whatever else failed in it (GitHub runs its cancelled jobs again too)."""
        v = self.view()
        if v is None:
            return False
        runs = self.failed_runs(v["headRefOid"], cancelled)
        if not runs or not self.take("other", f"{self.url} rerun failed checks"):
            return False
        ok = False
        for r in runs:
            got = _run([self.gh, "run", "rerun", str(r.get("id")), "--repo", self.repo, "--failed"], 60)
            ok = ok or got.returncode == 0
        if ok:
            self.start = time.monotonic()  # the wait for the new checks starts now
        return ok

    def sleep(self, secs: float) -> None:
        time.sleep(secs)

    def elapsed(self) -> float:
        return time.monotonic() - self.start

    def ci_room(self) -> tuple[bool, int | None]:
        """Wait (up to cibusy.WAIT_SECS) until fewer than cibusy.LIMIT jobs wait for a machine (ORCH-454)."""
        return cibusy.wait_room(self.repo, say=self.say)

    def say(self, text: str) -> None:
        """One progress line while it waits (at most one a minute), so a helper or person watching sees what
        it waits for (17 Nov: a silent wait for the hourly merge limit looked like a hang for 50 minutes)."""
        print(f"{time.strftime('%H:%M')} {text}", file=sys.stderr, flush=True)


def _say(src, text: str) -> None:
    say = getattr(src, "say", None)
    if callable(say):
        say(text)


def _mins(secs: float) -> str:
    return f"{int(secs // 60)} min"


JOB_LINK = re.compile(r"https://github\.com/([^/]+/[^/]+)/actions/runs/([0-9]+)/job/([0-9]+)")
BUCKET = {"SUCCESS": "pass", "NEUTRAL": "pass", "SKIPPED": "skipping", "CANCELLED": "cancel"}


def _ended(job: dict | None, run: dict) -> str:
    """The result of a job gh still shows running although its run has finished: the job's own conclusion
    (GitHub may keep status in_progress beside it), else the run's when the job is of the same attempt.
    '' (keep waiting, read again next poll) when the job could not be read, or for a job of a newer attempt:
    a job just run again, while GitHub still shows the run of the attempt before as finished."""
    if job is None:
        return ""
    if job.get("run_attempt") is not None and job.get("run_attempt") != run.get(
        "run_attempt", job["run_attempt"]
    ):
        return ""
    return str(job.get("conclusion") or run.get("conclusion") or "")


def settle(checks: list, runs: list, read_job, repo: str) -> list:
    """Checks gh still shows running whose workflow run has finished (22 Nov, group #2465: GitHub kept the job
    'changes' in_progress for 46 min although it and its run had ended success) are finished, with the result
    _ended gives. A check of a run that still goes, or of another repository, is left as it is."""
    done = {r.get("id"): r for r in runs if r.get("status") == "completed"}
    out = []
    for c in checks:
        m = JOB_LINK.match(str(c.get("link") or "")) if isinstance(c, dict) else None
        if m is None or m[1] != repo or c.get("bucket") != "pending" or int(m[2]) not in done:
            out.append(c)
            continue
        state = _ended(read_job(int(m[3])), done[int(m[2])]).upper()
        out.append({**c, "state": state, "bucket": BUCKET.get(state, "fail")} if state else c)
    return out


def _waiting_line(src, el, checks, pending, required, names, open_runs) -> str:
    """What the wait waits for right now, in one line."""
    url = getattr(src, "url", "") or "the pull request"
    if not checks:
        return f"{_mins(el)}: waiting for the checks of {url} to start (none reported yet)."
    running = [str(c.get("name")) for c in checks if c.get("bucket") == "pending"]
    parts = []
    if pending:
        parts.append(f"{pending} of {len(checks)} still running (" + ", ".join(running[:3])
                     + (" ..." if len(running) > 3 else "") + ")")  # fmt: skip
    missing = [r for r in required if r not in names]
    if missing:
        parts.append("required not reported yet: " + ", ".join(missing))
    if open_runs:
        parts.append(f"workflow runs not finished: {open_runs}")
    return f"{_mins(el)}: waiting for the checks of {url}: " + "; ".join(parts or ["reading them"]) + "."


def _only_machines(checks: list) -> bool:
    """Nothing failed and every unfinished check still waits for a machine: GitHub has not started it."""
    left = [c for c in checks if c.get("bucket") == "pending"]
    return (
        bool(left)
        and all(c.get("state") == "QUEUED" for c in left)
        and not any(c.get("state") in OLD for c in checks)
    )


def _room_line(url: str, kind: str, left: float, waited: float) -> str:
    """The wait for room in this computer's hourly GitHub write limit, in one line."""
    try:
        row = next((r for r in ghlimit.status() if r["kind"] == kind), None)
    except (OSError, Refused):
        row = None
    used = f"{row['used']} of {row['per_hour']} this hour, " if row else ""
    what = f"checks of {url} passed" if kind == "merge" else url
    return (
        f"{_mins(waited)}: {what}; waiting for room in this computer's GitHub limit for "
        f"{ghlimit.WHAT[kind]} ({used}next fits in about {max(1, round(left / 60))} min; orch github writes)."
    )


def _sorted(checks: list) -> list[tuple[str, str]]:
    rank = {"SUCCESS": 0, "SKIPPED": 1}
    rows = [(str(c.get("name")), str(c.get("state"))) for c in checks]
    return sorted(rows, key=lambda r: rank.get(r[1], 2))


def wait(
    src, no_checks: float = NO_CHECKS_SECS, timeout: float = TIMEOUT_SECS, queue: bool = False
) -> Verdict:
    """Wait for the checks; when they failed only by timeout or network error, run them once more (once per
    call) and wait again before saying red. The retry is counted (checkretry). queue: a merge queue group,
    see _queue_wait."""
    if queue:
        return _queue_wait(src, no_checks, timeout)
    v = _wait_once(src, no_checks, timeout)
    if v.green or v.unknown or not v.checks:
        return v
    bad = [n for n, s in v.checks if s not in ("SUCCESS", "SKIPPED")]
    try:
        reason = src.retryable(bad) if bad else ""
        if not reason or not src.rerun(bad):
            return v
    except Refused:
        return v
    print(f"{', '.join(bad)} failed by {reason}: running it once more.", file=sys.stderr, flush=True)
    for n in bad:
        checkretry.record(getattr(src, "repo", ""), getattr(src, "num", ""), n, reason)
    v2 = _wait_once(src, no_checks, timeout)
    v2.retried = bad
    if not v2.green:
        v2.why += f" (run once more after a {reason}, still not green)"
    return v2


def _cancel(src) -> bool:
    """Stop the rest of a red group's run; True when nothing of it runs any more."""
    cancel = getattr(src, "cancel_runs", None)
    try:
        return bool(cancel()) if callable(cancel) else False
    except Refused:
        return False


def _queue_wait(src, no_checks: float, timeout: float) -> Verdict:
    """A merge queue group (ORCH-1118): at the first failed check, the rest of the run ends on its own, then
    the failed and cancelled jobs run once more whatever the reason; red again: red, the rest is cancelled
    and the queue splits the group.

    ORCH-2670: the rest used to be cancelled at once and run again with the failed jobs. On 30 Nov that put
    a whole group run (about 25 jobs) back in GitHub's line in one go, three times in 13 minutes while the
    next group's full run held the machines: 29 jobs waited (cibusy.LIMIT is 20). Letting the rest end takes
    about as long (a failed job mostly fails near its own end) and runs only the failed jobs again."""
    v = _wait_once(src, no_checks, timeout, early=True)
    if v.green or v.unknown or not v.checks:
        return v
    rest = _wait_once(src, no_checks, timeout)  # the run ends: nothing of it is still going when it reruns
    if rest.green or rest.unknown:
        if rest.unknown:
            _cancel(src)
        return rest
    # also what failed after the first red one, and what was only cancelled or ran out of time (#7025: nothing
    # ran again, a pull request left the queue with nothing to fix). It all runs again: its old result is void
    bad = [n for n, s in rest.checks if s in OLD]
    stale = frozenset(bad)
    try:
        again = bool(bad) and src.rerun(bad, cancelled=True)
    except Refused:
        again = False
    if not again:
        return rest
    print(
        f"{', '.join(bad)} failed in a merge queue group: running the failed jobs once more.", file=sys.stderr
    )
    for n in bad:
        checkretry.record(getattr(src, "repo", ""), getattr(src, "num", ""), n, "flaky")
    v2 = _wait_once(src, no_checks, timeout, early=True, stale=stale)
    v2.retried = bad
    if not v2.green:
        if not v2.unknown:
            _cancel(src)
        v2.why += " (its failed jobs ran once more, still not green)"
    return v2


def _stopped(src) -> Verdict | None:
    """src.stop() (set by run_one's stop) returns a reason to stop waiting, or None to go on."""
    stop = getattr(src, "stop", None)
    why = stop() if stop is not None else None
    return Verdict(False, f"stopped: {why}", unknown=True, stopped=True) if why else None


def _wait_once(
    src, no_checks: float, timeout: float, early: bool = False, stale: frozenset = frozenset()
) -> Verdict:
    """Wait until the checks have finished, then say GREEN or NOT green. Never raises for GitHub trouble:
    what cannot be read keeps the wait going or ends NOT green. early: NOT green as soon as one check failed
    for sure, without waiting for the others. stale: checks just run once more; their old failed result
    counts for nothing until they were seen running again (or no_checks went by)."""
    fresh: set = set()
    draft = src.is_draft()
    if draft is not False:
        return Verdict(False, "the pull request is a draft (or unreadable)", unknown=draft is None)
    try:
        required = src.required()
    except Refused as e:
        return Verdict(False, str(e), unknown=True)
    own = getattr(src, "own_mark", "")  # the queue's own mark: it sets it after this wait (ORCH-3380)
    required = [r for r in required if r != own] if own else required
    src.sleep(FIRST_NAP)  # a fresh push reports "no checks" for a moment
    idle_since = None  # since when nothing runs any more although a required check is missing
    machines = False  # at the last list, every unfinished check waited for a machine at GitHub
    seen = False  # checks were listed once: an empty answer after that is a failed read, never "no checks"
    while True:
        halt = _stopped(src)
        if halt is not None:
            return halt
        raw, open_runs = src.look()
        checks = [
            c
            for c in raw
            if isinstance(c, dict) and not (c.get("state") == "SKIPPED" and UNEXPANDED in str(c.get("name")))
        ]
        seen = seen or bool(checks)
        lost = not checks and (seen or getattr(src, "unread", False))
        names = {c.get("name") for c in checks}
        pending = sum(1 for c in checks if c.get("bucket") == "pending")
        have_required = all(r in names for r in required)
        el = src.elapsed()
        fresh |= {c.get("name") for c in checks if c.get("name") in stale and c.get("state") not in OLD}
        old = (stale - fresh) if el < no_checks else frozenset()  # still the result from before the re-run
        if checks and not pending and have_required and not open_runs and not old:
            break
        if early and any(c.get("state") in HARD and c.get("name") not in old for c in checks):
            break  # red for sure: the verdict below names it, whatever still runs
        if checks and not pending and not open_runs and not have_required:
            idle_since = el if idle_since is None else idle_since
            if el - idle_since >= no_checks:  # every run finished without it (18 Nov: a cancelled group run)
                gone = ", ".join(r for r in required if r not in names)
                why = (
                    f"required check(s) never reported: {gone}; every check and workflow run finished "
                    f"without it for {int(el - idle_since)}s (a cancelled run? run it again)"
                )
                return Verdict(False, why, _sorted(checks), unknown=True)
        else:
            idle_since = None
        if not checks and not lost and el >= no_checks:
            return Verdict(False, f"no checks after {int(el)}s", unknown=True)
        # ORCH-5099: what is left has no machine yet (23 Dec: GitHub's macOS machines were busy for over an
        # hour). Ending here would close a merge queue group with every other check green; the next group's
        # run would stand at the end of the same line.
        # One look without a list keeps the last answer: a dropped call must not end that wait either.
        machines = machines if lost else _only_machines(checks)
        for_machine = el >= timeout and el < timeout + MACHINE_WAIT_SECS and machines
        if el >= timeout and not for_machine:
            why = f"still waiting after {int(el)}s (pending checks: {pending}"
            if lost:
                why += "; GitHub did not list the checks at the last look"
            if not have_required:
                why += "; required not reported yet: " + ", ".join(r for r in required if r not in names)
            if open_runs:
                why += f"; unfinished workflow runs: {open_runs}"
            return Verdict(False, why + ")", _sorted(checks), unknown=True)
        if lost:
            url = getattr(src, "url", "") or "the pull request"
            line = f"{_mins(el)}: GitHub did not list the checks of {url} just now; looking again."
        else:
            line = _waiting_line(src, el, checks, pending, required, names, open_runs)
        if for_machine:
            more = _mins(timeout + MACHINE_WAIT_SECS - el)
            line += f" What is left waits for a machine at GitHub, so the wait goes on (at most {more} more)."
        _say(src, line)
        src.sleep(POLL_SECS)
    rows = _sorted(checks)
    bad = [f"{n} {s}" for n, s in rows if s != "SUCCESS"]
    if not required:
        if bad:
            return Verdict(False, ", ".join(bad), rows)
        return Verdict(True, f"all {len(rows)} checks SUCCESS", rows)
    hard = [f"{n} {s}" for n, s in rows if s not in ("SUCCESS", "SKIPPED")]
    if hard:
        return Verdict(False, ", ".join(hard), rows)
    fallback = getattr(src, "fallback", False)  # the base branch has none: the default branch's count
    passing = ("SUCCESS", "SKIPPED") if fallback else ("SUCCESS",)
    missing = [r for r in required if not any(n == r and s in passing for n, s in rows)]
    if missing:
        return Verdict(False, "required check(s) not SUCCESS: " + ", ".join(missing), rows)
    if fallback and not any(n in required and s == "SUCCESS" for n, s in rows):
        return Verdict(False, "none of the required checks ran (all skipped)", rows)
    draft = src.is_draft()
    if draft is not False:
        return Verdict(False, "the pull request is a draft (or unreadable)", rows, unknown=draft is None)
    ok = sum(1 for _, s in rows if s == "SUCCESS")
    skipped = sum(1 for _, s in rows if s == "SKIPPED")
    return Verdict(
        True,
        f"{ok} checks SUCCESS, {skipped} path-filtered job(s) SKIPPED; "
        + (
            f"the base branch has no required checks: the default branch's passed ({', '.join(required)})"
            if fallback
            else f"all required checks SUCCESS ({', '.join(required)})"
        ),
        rows,
    )


TEST_PREFIX, TEST_SUFFIXES = "test_", ("_test", ".test", ".spec")
UPDATE_ROUNDS = 2  # times develop is taken in for an overlap before it is left to the helper
MANY_FILES = 300  # GitHub's compare lists at most this many: more than that counts as an overlap
READ_TRIES = 3  # looks at what changed before a green pull request is left unmerged
READ_PAUSE_SECS = 10


def _module(path: str) -> tuple[str, bool]:
    """(module name, is a test file): tests/test_prwait.py and src/orch/prwait.py are both prwait."""
    full = path.rsplit("/", 1)[-1]
    stem = full.split(".", 1)[0]
    test = (
        stem.startswith(TEST_PREFIX) or stem.endswith("_test") or any(f"{x}." in full for x in TEST_SUFFIXES)
    )
    return stem.removeprefix(TEST_PREFIX).removesuffix("_test"), test


def overlap(changed: list[str], landed: list[str]) -> list[str]:
    """The files that landed on the base branch and touch the pull request: the same file, a test file of a
    module the pull request changes, or a module whose test file the pull request changes."""
    mine = set(changed)
    mods: dict[str, set[bool]] = {}
    for f in changed:
        name, test = _module(f)
        if name:
            mods.setdefault(name, set()).add(test)
    hits = []
    for f in landed:
        name, test = _module(f)
        if f in mine or (name in mods and (test or True in mods[name])):
            hits.append(f)
    return hits


@dataclass
class Outcome:
    url: str
    ok: bool  # green (and merged, when asked)
    status: str  # what the ticket's reference shows: checks passed | checks failed | merged | ...
    line: str  # the one line written on the ticket
    verdict: Verdict | None = None
    unanswered: bool = False  # not merged only because GitHub gave no answer: ask again, nothing said "no"


def _no_room(url: str, kind: str) -> str:
    return (
        f"Checks of {url} passed, but this computer's GitHub limit for {ghlimit.WHAT[kind]} had no room "
        "within an hour (orch github writes); not merged. Run it again later."
    )


def run_one(
    url: str,
    merge: bool,
    timeout: float = TIMEOUT_SECS,
    src: Live | None = None,
    before_merge=None,
    queue: bool = False,
    stop=None,
    own_mark: str = "",
) -> Outcome:
    """Wait for one pull request's checks; with merge, merge it on green as GitHub's branch rules allow, only
    its checked commit. When the base branch got commits since the branch last took it in, and they touch a
    file the pull request changes (or a test file of the same module), the base branch is taken in first and
    the checks are waited for once more: two green pull requests on the same code must not break it
    together. before_merge(head) is asked right before the merge: a reason (text) stops it, status
    "held"; None lets it go on. stop() is asked before every look at the checks: a reason ends the wait
    without a verdict, status "stopped" (the merge queue stops a group built on top of one that failed).

    queue=True is the merge queue's call: the base branch is never taken into the branch (status "behind"
    instead; the queue checks it once on top of the base branch itself), and the merge does not wait for the
    hourly merge count (the queue merges one group per run of the checks); it is still counted.

    own_mark: the merge queue's own required check (commit status `orch/merge-queue`). The queue sets it in
    before_merge, after the checks are green, so the wait never waits for it (ORCH-3380: a pull request merged
    alone waited for it forever, "never reported"); GitHub still requires it on the merge."""
    src = src or Live(url)
    v = src.view()
    if v is None:
        if not queue and getattr(src, "gh", None) and signed_out(src.gh):
            return Outcome(url, False, "", NOT_SIGNED_IN)
        return Outcome(url, False, "", f"GitHub did not show {url}; nothing was done.", unanswered=True)
    if v.get("state") == "MERGED":
        return Outcome(url, True, "merged", f"{url} is merged already.")
    if v.get("state") != "OPEN":
        return Outcome(url, False, "closed", f"{url} is closed; nothing was done.")
    head, base = v["headRefOid"], v.get("baseRefName") or ""
    if stop is not None:  # asked before every look at the checks: a reason ends the wait (status "stopped")
        src.stop = stop
    if own_mark:
        src.own_mark = own_mark
    verdict = wait(src, timeout=timeout, queue=queue)
    if verdict.stopped:
        return Outcome(url, False, "stopped", f"Checks of {url}: {verdict.line()}", verdict)
    if not verdict.green:
        return Outcome(url, False, "checks failed", f"Checks of {url}: {verdict.line()}", verdict)
    if not merge:
        return Outcome(url, True, "checks passed", f"Checks of {url}: {verdict.line()}", verdict)
    rounds = 0
    while True:
        for attempt in range(READ_TRIES):
            if attempt:
                time.sleep(READ_PAUSE_SECS)
            now = src.view()
            if now is not None:
                break
        if now is None:  # no answer is not a new commit
            line = f"GitHub did not show {url} after its checks passed; not merged. Run it again."
            return Outcome(url, False, "checks passed", line, verdict, unanswered=True)
        if now.get("headRefOid") != head:
            line = f"{url} got a new commit while its checks ran; not merged."
            return Outcome(url, False, "changed", line, verdict)
        if (now.get("baseRefName") or base) != base:  # moved to another base branch: never merged there
            line = f"{url} was moved to another base branch while its checks ran; not merged."
            return Outcome(url, False, "changed", line, verdict)
        for attempt in range(READ_TRIES):  # one missed answer must not throw a green run away
            if attempt:
                time.sleep(READ_PAUSE_SECS)
            landed, changed = src.landed(head, base), src.changed_files()
            if landed is not None and changed is not None:
                break
        if landed is None or changed is None:
            line = f"GitHub did not say what changed on {base} or in {url}; not merged. Run it again."
            return Outcome(url, False, "checks passed", line, verdict, unanswered=True)
        hits = overlap(changed, landed) if len(landed) < MANY_FILES else landed[:3]
        if not landed:
            case = f"{base} had nothing new since the branch took it in"
            break
        if not hits:
            case = f"{base} moved ({len(landed)} files changed there), none of them touch this pull request"
            break
        shown = ", ".join(hits[:3]) + (" ..." if len(hits) > 3 else "")
        if queue:  # the queue checks it on top of the base branch itself: no take-in, no second run here
            line = f"{base} changed files of {url} since it took {base} in ({shown}); not merged alone."
            return Outcome(url, False, "behind", line, verdict)
        if rounds >= UPDATE_ROUNDS:
            line = (
                f"{base} keeps changing files of {url} ({shown}); not merged. Take {base} in, push, "
                "then run this again."
            )
            return Outcome(url, False, "behind", line, verdict)
        room = getattr(src, "ci_room", None)
        ok, n = room() if callable(room) else (True, None)
        if not ok:  # taking the base branch in starts every check again: never into a jammed CI (ORCH-454)
            busy = cibusy.busy_line(n)
            line = f"{base} changed files of {url} ({shown}); not taken in now: {busy}. Run it again later."
            return Outcome(url, False, "behind", line, verdict)
        rounds += 1
        note = f"{base} changed files of this pull request since it took {base} in ({shown}): "
        print(note + f"taking {base} in and waiting for the checks once more.", file=sys.stderr, flush=True)
        if not src.take("other", f"{url} take {base} in"):
            return Outcome(url, False, "checks passed", _no_room(url, "other"), verdict)
        new = src.update_branch(head)
        if new is None:
            line = (
                f"{base} changed files of {url} ({shown}) and was not taken in (a conflict, or a push "
                f"meanwhile); not merged. Merge {base} into the branch by hand and push, then run this again."
            )
            return Outcome(url, False, "behind", line, verdict)
        head = new
        verdict = wait(src, timeout=timeout)
        if not verdict.green:
            line = f"Checks of {url} after taking {base} in: {verdict.line()}"
            return Outcome(url, False, "checks failed", line, verdict)
    if not queue and not src.take("merge", url):
        return Outcome(url, False, "checks passed", _no_room(url, "merge"), verdict)
    try:  # after the wait for room, not before
        held = before_merge(head) if before_merge is not None else None
    except Exception as e:  # noqa: BLE001 - a check that broke never lets the merge through
        held = f"the last check before the merge failed ({e.__class__.__name__})"
    if held:
        if not queue:
            ghlimit.give_back("merge", url)  # no merge happened: the place goes back
        return Outcome(url, False, "held", f"Checks of {url} passed; not merged: {held}", verdict)
    done = _run([src.gh, "pr", "merge", url, "--merge", "--match-head-commit", head], 60)
    if done.returncode != 0:
        why = next((x.strip() for x in (done.stderr or done.stdout).splitlines() if x.strip()), "no reason")
        if not queue:
            ghlimit.give_back("merge", url)  # no merge happened: the place goes back
        after = src.view()
        if after is not None and after.get("state") == "MERGED":  # someone else merged it meanwhile
            return Outcome(url, True, "merged", f"{url} was merged meanwhile (not by this wait).", verdict)
        line = f"Checks of {url} passed but GitHub did not merge it ({case}): {why[:200]}"
        # not shown after a failed merge: nobody knows whether it merged, the next look says so
        return Outcome(url, False, "checks passed", line, verdict, unanswered=after is None)
    if queue:
        src.count("merge", url)  # shown in orch github writes; it never waited for room
    took = f"; {base} taken in {rounds}x first" if rounds else ""
    return Outcome(url, True, "merged", f"Merged {url} on green checks; {case}{took}.", verdict)
