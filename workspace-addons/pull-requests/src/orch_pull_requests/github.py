"""The few GitHub calls the merge queue makes besides the core waiter (orch.prwait), through gh."""

from __future__ import annotations

import json
import re
import shutil
import time
from urllib.parse import quote

from orch.ghmerge import BASE_MOVED, FILES_SHOWN, MOVED, files_cut

from .store import Refused, parse_url

VIEW = (
    "url,state,isDraft,baseRefName,headRefOid,number,title,closingIssuesReferences,isCrossRepository,"
    "reviewDecision,reviews,labels,files,changedFiles,headRefName,author"
)
MERGE_WAITS = (3, 6, 12)  # seconds before each next try of a merge that met another one
# the commit status the queue sets on what it checked (a develop rule can require it)
MARK = "orch/merge-queue"
FILES_MOST = 3000  # and GitHub's own whole list here: with this many, some may be left out
# GitHub also answers 404 when the token cannot see the ref: only this 422 line means the branch is really gone
GONE = ("reference does not exist",)
RUNS_MOST = 1000  # GitHub's limit for a search of workflow runs by time
# ORCH-2707: what gh's bucket would be for a check run's conclusion (gh reads only the status while a check
# run is not "completed", so a result GitHub already gave is lost there)
ENDED = {
    "success": "pass", "skipped": "skipping", "neutral": "skipping", "cancelled": "cancel",
    "failure": "fail", "timed_out": "fail", "action_required": "fail", "startup_failure": "fail",
}  # fmt: skip
LAG_READS = 30  # reads per look at most; a pull request has a few runs, so this is never reached by its own


def _first_line(text: str) -> str:
    line = next((x.strip() for x in (text or "").splitlines() if x.strip()), "no reason given")
    return line.removeprefix("X ").removeprefix("! ")[:200]


def _cut(compare: dict) -> bool:
    """GitHub listed only some of the commits."""
    return int(compare.get("total_commits") or 0) > len(compare.get("commits") or [])


def _as_gh(f: dict) -> dict:
    """A file of a compare in gh's form, with a renamed file's old path: moving a guarded file away changes what was
    there (ORCH-3815), and without the change type nobody would see that the old path is missing."""
    out = {"path": f.get("filename"), "changeType": str(f.get("status") or "").upper()}
    if f.get("previous_filename"):
        out["previousPath"] = f["previous_filename"]
    return out


def _changes(compare: dict) -> dict | None:
    """What a compare changes, without where in the file: {name: (status, old name, added and removed lines)}; a
    file with no patch (binary, very large) by its content. None when GitHub cut the list (300 files)."""
    files = compare.get("files")
    if not isinstance(files, list) or len(files) >= 300:
        return None
    out = {}
    for f in files:
        patch = f.get("patch")
        lines = f.get("sha") if patch is None else tuple(x for x in patch.split("\n") if x[:1] in ("+", "-"))
        out[f.get("filename")] = (f.get("status"), f.get("previous_filename"), lines)
    return out


class GitHub:
    def __init__(self):
        gh = shutil.which("gh")
        if gh is None:
            raise Refused("The merge queue needs the GitHub command line (gh), signed in.")
        self.gh = gh

    def _run(self, *args: str, timeout: int = 60):
        from orch import prwait

        return prwait._run([self.gh, *args], timeout)

    def _json(self, *args: str):
        got = self._run(*args)
        if got.returncode != 0:
            return None
        try:
            return json.loads(got.stdout)
        except ValueError:
            return None

    def login(self) -> str | None:
        """The GitHub login gh signs in with, or None when GitHub did not say."""
        got = self._run("api", "user", "--jq", ".login")
        name = (got.stdout or "").strip() if got.returncode == 0 else ""
        return name or None

    def pr(self, url: str) -> dict | None:
        """{state, isDraft, baseRefName, headRefOid, number, title, closingIssuesReferences, reviewDecision}
        or None when GitHub did not answer."""
        v = self._json("pr", "view", url, "--json", VIEW)
        if not isinstance(v, dict) or not isinstance(v.get("headRefOid"), str):
            return None
        self._old_names(url, v.get("files"), v["headRefOid"])
        if files_cut(v):
            whole = self._all_files(url, v)
            if whole is not None:
                v["files"], v["filesWhole"] = whole, True
        return v

    def now_at(self, url: str) -> str | None:
        """The address GitHub gives this pull request now: it leads the old name of a renamed repository on to the
        new one. "": there is none any more. None: GitHub did not say."""
        repo, number = parse_url(url)
        got = self._run("api", f"repos/{repo}/pulls/{number}", "--jq", ".html_url")
        if got.returncode != 0:
            return "" if "HTTP 404" in (got.stderr or "") else None
        return (got.stdout or "").strip() or None

    def _all_files(self, url: str, v: dict) -> list[dict] | None:
        """Every file of a pull request with more than gh lists, in gh's form with each renamed file's old path
        (ORCH-6186); None when GitHub did not give the whole list for the head in `v`. A whole list is kept until
        the head, the base or the number of files changes, since each read counts against GitHub's call limit; a
        failed one is read again at the next look."""
        head, count = v["headRefOid"], v.get("changedFiles")
        if type(count) is not int or count >= FILES_MOST:
            return None
        kept = self.__dict__.setdefault("_whole", {})  # url -> (what it was read for, the files)
        key = (head, v.get("baseRefName"), count)
        if url in kept and kept[url][0] == key:
            return list(kept[url][1])
        try:
            repo, number = parse_url(url)
        except Refused:
            return None
        got = self._run(
            "api", "--paginate", f"repos/{repo}/pulls/{number}/files?per_page=100",
            "--jq", ".[] | [.filename, .status, .previous_filename] | @json", timeout=120,
        )  # fmt: skip
        if got.returncode != 0:
            return None
        files = {}
        for line in filter(None, (got.stdout or "").split("\n")):  # a name may hold other line breaks
            try:
                path, status, old = json.loads(line)
            except (ValueError, TypeError):
                return None
            if not (isinstance(path, str) and path and isinstance(status, str)):
                return None
            files[path] = {"path": path, "changeType": status.upper()}
            if isinstance(old, str) and old:
                files[path]["previousPath"] = old
        if len(files) != count or any(f.get("path") not in files for f in v["files"] if isinstance(f, dict)):
            return None  # cut off, or a list of something else than gh's first files
        now = self._json("pr", "view", url, "--json", "headRefOid,baseRefName,changedFiles")
        if not isinstance(now, dict):
            return None
        if (now.get("headRefOid"), now.get("baseRefName"), now.get("changedFiles")) != key:
            return None  # a push or another base branch in between: the list may be of either
        kept[url] = (key, list(files.values()))
        return list(files.values())

    def _old_names(self, url: str, files, head: str) -> None:
        """Give each renamed file its old path (previousPath), which gh's file list leaves out: moving a
        workflow or queue file away changes what was there (ORCH-3815). Read only when a file was renamed; a file
        GitHub did not answer for keeps no previousPath, and the queue then counts it as unknown. The old paths
        count only when the head is still the one the file list came from (a push in between could rename other
        files)."""
        moved = [f for f in files or () if isinstance(f, dict) and f.get("changeType") in MOVED]
        if not moved or len(files) >= FILES_SHOWN:  # a full list: _all_files reads it, old paths too
            return
        try:
            repo, number = parse_url(url)
        except Refused:
            return
        got = self._run(
            "api", "--paginate", f"repos/{repo}/pulls/{number}/files?per_page=100",
            "--jq", ".[] | select(.previous_filename != null) | [.filename, .previous_filename] | @json",
        )  # fmt: skip
        if got.returncode != 0:
            return
        old = {}
        for line in (got.stdout or "").splitlines():
            try:
                pair = json.loads(line)
            except ValueError:
                continue
            if isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) and x for x in pair):
                old[pair[0]] = pair[1]
        now = self._json("pr", "view", url, "--json", "headRefOid")
        if not isinstance(now, dict) or now.get("headRefOid") != head:
            return
        for f in moved:
            if str(f.get("path") or "") in old:
                f["previousPath"] = old[str(f.get("path") or "")]

    def own_checks_failed(self, url: str) -> bool:
        """True when one of the pull request's own checks has already failed (gh exits 8 while some run)."""
        return bool(self.failed_checks(url))

    def failed_checks(self, url: str) -> frozenset[str]:
        """The names of the pull request's checks that have already failed (empty: none, or unreadable)."""
        got = self.own_checks(url)
        return frozenset(x["name"] for x in got["failed"]) if got else frozenset()

    def own_checks(self, url: str) -> dict | None:
        """The pull request's own checks as the queue picks it (ORCH-1377): {"failed": [{name, link, state}],
        "pending": [name], "cancelled": [{name, link}]}; None when GitHub did not answer. gh exits 8 while some still run: still read.
        Only the checks that count (prstate.current, the page's rule too): a check of an older run of a workflow
        whose newer run still goes is pending, never failed (#2411). A check GitHub gave a result but still
        shows as in progress counts by its result (_ended, ORCH-2707). gh itself shows only the check that started
        last, so an old run that was run again hides the newer one: _hidden finds that one (#6504). "hidden" names
        the red checks that count as passed because of it; the key is there only then."""
        from . import prstate

        got = self._run(
            "pr", "checks", url, "--json", "name,bucket,link,workflow,startedAt,completedAt,state"
        )
        if not (got.stdout or "").strip() and "no checks reported" in (got.stderr or ""):
            # a repository without checks: nothing to wait for (an unreadable answer is None: the entry is held)
            return {"failed": [], "pending": [], "cancelled": []}
        try:
            rows = json.loads(got.stdout or "")
        except ValueError:
            return None
        if not isinstance(rows, list):
            return None
        rows = self._ended(rows, url.split("github.com/", 1)[-1].split("/pull/", 1)[0])
        rows = prstate.current(
            [
                {"workflow": r.get("workflow"), "name": r.get("name"), "run": prstate.run_of(r.get("link")),
                 "at": r.get("startedAt"), "pending": r.get("bucket") == "pending", "row": r}
                for r in rows
                if isinstance(r, dict)
            ]
        )  # fmt: skip
        bucket = [("pending" if x.get("replaced") else x["row"].get("bucket"), x["row"]) for x in rows]
        newer = self._hidden(url, [r for b, r in bucket if b == "fail"])
        bucket = [(newer.get((r.get("link"), r.get("name")), b) if b == "fail" else b, r) for b, r in bucket]
        green = [name for (_, name), b in newer.items() if b == "pass"]
        return {
            **({"hidden": green} if green else {}),
            "failed": [
                {
                    "name": str(r.get("name") or ""),
                    "link": str(r.get("link") or ""),
                    "state": str(r.get("state") or "").upper(),
                }
                for b, r in bucket
                if b == "fail"
            ],
            "pending": [str(r.get("name") or "") for b, r in bucket if b == "pending"],
            "cancelled": [
                {"name": str(r.get("name") or ""), "link": str(r.get("link") or "")}
                for b, r in bucket
                if b == "cancel"
            ],
        }

    def _hidden(self, url: str, red: list[dict]) -> dict[tuple, str]:
        """{(link, name): "pass" | "pending"} of the red checks a newer run of the same workflow already made again
        (#6504: a check from draft time fails by design, and running it again replays the draft; gh then showed
        that one instead of the green one of the ready pull request). Only a newer pull_request run of the same
        workflow on the same commit counts, and in it only a check of the same name that passed: that run still
        goes = pending. Anything else, or no answer from GitHub: the check stays red."""
        from .checks import JOB_URL

        repo = url.split("github.com/", 1)[-1].split("/pull/", 1)[0].lower()
        at = {}
        for r in red:
            m = JOB_URL.fullmatch(str(r.get("link") or ""))
            if m and m[1].lower() == repo:
                at[(r.get("link"), r.get("name"))] = int(m[2])
        if not at:
            return {}
        v = self._json("pr", "view", url, "--json", "headRefOid")
        head = str(v.get("headRefOid") or "") if isinstance(v, dict) else ""
        if not head:
            return {}
        got = self._json("api", f"repos/{repo}/actions/runs?head_sha={head}&event=pull_request&per_page=100")
        rows = got.get("workflow_runs") if isinstance(got, dict) else None
        runs = {
            r["id"]: r
            for r in (rows if isinstance(rows, list) else [])
            if isinstance(r, dict) and isinstance(r.get("id"), int) and r.get("workflow_id")
            and r.get("event") == "pull_request" and r.get("head_sha") == head
        }  # fmt: skip
        out: dict[tuple, str] = {}
        passed: dict[int, set[str]] = {}
        for key, old in at.items():
            if old not in runs:
                continue
            last = max(i for i, r in runs.items() if r["workflow_id"] == runs[old]["workflow_id"])
            if last == old:
                continue
            if runs[last].get("status") != "completed":
                out[key] = "pending"
                continue
            if last not in passed:
                got = self._json("api", f"repos/{repo}/actions/runs/{last}/jobs?per_page=100")
                jobs = got.get("jobs") if isinstance(got, dict) else None
                passed[last] = {
                    str(j.get("name"))
                    for j in (jobs if isinstance(jobs, list) else [])
                    if isinstance(j, dict) and j.get("conclusion") == "success"
                }
            if key[1] in passed[last]:
                out[key] = "pass"
        return out

    def _ended(self, rows: list, repo: str) -> list:
        """rows of `gh pr checks` with every job that has ended but still reads as running put right
        (ORCH-2707). GitHub now and then leaves a check run at status in_progress after it set its conclusion
        and end time (job 142502403849: "success", ended 1 Dec 08:27, in_progress days later). gh then says
        "pending" and the pull request waited for hours as "its own checks are still running". Such a row is
        known by its end time; its result is read from the jobs of its run, one read per run (a pull request has a
        few runs), so every lagging job is put right in the same look. A job the run's first page does
        not list is read from its check run alone. No result there, or no answer: the row stays pending.
        Only jobs of the pull request's own repository are read, and at most LAG_READS reads per look: a check
        another app posts may carry any link, so its rows must not set the number of reads. A row is put right
        only by the job of its own repository, run and id (the job's run and link must say the same)."""
        from .checks import JOB_URL

        lag: dict[tuple[str, str], list[str]] = {}
        for r in rows:
            m = JOB_URL.fullmatch(str(r.get("link") or "")) if isinstance(r, dict) else None
            ended = (
                isinstance(r, dict) and str(r.get("completedAt") or "")[:4] > "1999"
            )  # gh: year 1 = not ended
            if m and m[1].lower() == repo.lower() and ended and r.get("bucket") == "pending":
                lag.setdefault((m[1], m[2]), []).append(m[3])
        jobs: dict[tuple[str, str, str], dict] = {}
        reads = 0
        for (where, run), wanted in lag.items():
            if reads >= LAG_READS:
                break
            reads += 1
            got = self._json("api", f"repos/{where}/actions/runs/{run}/jobs?filter=all&per_page=100")
            listed = (
                [j for j in (got.get("jobs") or []) if isinstance(j, dict)] if isinstance(got, dict) else []
            )
            for j in listed:
                if j.get("id") is not None and str(j.get("run_id")) == run:
                    jobs[(where.lower(), run, str(j["id"]))] = j
            more = isinstance(got, dict) and int(got.get("total_count") or 0) > len(listed)
            for job in wanted:
                key = (where.lower(), run, job)
                if key not in jobs and more and reads < LAG_READS:  # past the first page of a very large run
                    reads += 1
                    one = self._json("api", f"repos/{where}/check-runs/{job}")
                    m = JOB_URL.fullmatch(str(one.get("html_url") or "")) if isinstance(one, dict) else None
                    if m and (m[1].lower(), m[2], m[3]) == key:
                        jobs[key] = one
        out = []
        for r in rows:
            m = JOB_URL.fullmatch(str(r.get("link") or "")) if isinstance(r, dict) else None
            got = jobs.get((m[1].lower(), m[2], m[3])) if m and r.get("bucket") == "pending" else None
            word = str(got.get("conclusion") or "").lower() if got else ""
            if word in ENDED and got.get("completed_at"):
                r = dict(r, bucket=ENDED[word], state=word.upper())
            out.append(r)
        return out

    def first_failure(self, link: str) -> str:
        """The first failing test a failed job's log names ('' when none or unreadable). Reads only."""
        from . import blame
        from .checks import JOB_URL

        m = JOB_URL.match(link or "")
        if not m:
            return ""
        return blame.first_failure(self.job_log(m[1], int(m[3]))[-400_000:])

    def failed_tests(self, url: str) -> list[str]:
        """The test files the logs of the pull request's failed jobs name as failed (blame.py, ORCH-1118);
        [] when none is named or GitHub did not answer. Reads only."""
        from . import blame

        v = self.pr(url)
        repo = url.split("github.com/", 1)[-1].split("/pull/", 1)[0]
        if v is None or repo.count("/") != 1:
            return []
        runs = self._json("api", f"repos/{repo}/actions/runs?head_sha={v['headRefOid']}&per_page=50")
        rows = runs.get("workflow_runs") if isinstance(runs, dict) else None
        bad = [
            r for r in rows or [] if isinstance(r, dict) and r.get("conclusion") in ("failure", "cancelled")
        ]
        bad.sort(
            key=lambda r: r.get("conclusion") != "failure"
        )  # the failed runs first: cancelled ones say less
        out: list[str] = []
        for r in bad[:4]:
            got = self._run("run", "view", str(r.get("id")), "--repo", repo, "--log-failed", timeout=90)
            for name in blame.failed_tests(got.stdout[-400_000:] if got.returncode == 0 else ""):
                if name not in out:
                    out.append(name)
        return out[:20]

    def base_runs(self, repo: str, base: str) -> list[dict] | None:
        """The base branch's last finished push run of each workflow (cancelled runs and runs still going are
        skipped), None when GitHub did not answer or nothing in the last 20 finished."""
        runs = self._json(
            "run", "list", "--repo", repo, "--branch", base, "--event", "push", "--limit", "20",
            "--json", "databaseId,workflowName,status,conclusion",
        )  # fmt: skip
        if not isinstance(runs, list):
            return None
        skip = ("cancelled", "skipped", "stale", None, "")
        done = [r for r in runs if isinstance(r, dict) and r.get("status") == "completed"]
        if len(runs) >= 20 and all(r.get("conclusion") in skip for r in done):
            return None  # 20 runs going or cancelled, none finished: not known, never "green"
        last: dict = {}
        for r in done:  # newest first, as gh lists them
            if r.get("conclusion") not in skip:
                last.setdefault(r.get("workflowName"), r)
        return list(last.values())

    def base_failed(self, repo: str, base: str) -> frozenset[str] | None:
        """The failed jobs of those runs: empty when the base branch is green, None when GitHub did not answer."""
        runs = self.base_runs(repo, base)
        if runs is None:
            return None
        bad = set()
        for r in runs:
            if r.get("conclusion") in ("success", "neutral"):
                continue
            v = self._json(
                "run", "view", str(int(r.get("databaseId") or 0)), "--repo", repo, "--json", "jobs"
            )
            if not isinstance(v, dict) or not isinstance(v.get("jobs"), list):
                return None
            bad |= {
                str(j.get("name") or "")
                for j in v["jobs"]
                if isinstance(j, dict) and j.get("conclusion") in ("failure", "timed_out")
            }
        return frozenset(bad)

    def checks(self, url: str) -> dict | None:
        """{state, isDraft, isCrossRepository, headRefOid, statusCheckRollup} of the pull request (one read), or None when GitHub
        did not answer. Used by the failed-checks part (checks.py)."""
        v = self._json(
            "pr", "view", url, "--json", "state,isDraft,isCrossRepository,headRefOid,statusCheckRollup"
        )
        return v if isinstance(v, dict) and isinstance(v.get("headRefOid"), str) else None

    def rerun_job(self, repo: str, job: int) -> bool:
        """Run one GitHub Actions job again (a write: the caller takes a slot of the write limit first)."""
        return self._run("run", "rerun", "--job", str(int(job)), "--repo", repo).returncode == 0

    def rerun_failed(self, repo: str, run: int) -> bool:
        """Run the failed jobs of one finished workflow run again (a write: the caller takes a slot first)."""
        return self._run("run", "rerun", str(int(run)), "--failed", "--repo", repo).returncode == 0

    def pr_runs(self, repo: str, head: str) -> list[dict] | None:
        """The newest pull_request-event workflow run of each workflow on head (ORCH-3396): [{id, workflow,
        status, conclusion, attempt}]; None when GitHub did not answer. A re-run keeps its id and shows its last
        attempt. Runs of other events (a workflow_dispatch run on the same commit) are left out: GitHub's required
        checks of a pull request count only its pull_request run. Workflows are told apart by their id (two may
        share a name)."""
        if repo.count("/") != 1 or not re.fullmatch(r"[0-9a-f]{40}", head or ""):
            return None
        got = self._json("api", f"repos/{repo}/actions/runs?head_sha={head}&event=pull_request&per_page=100")
        rows = got.get("workflow_runs") if isinstance(got, dict) else None
        if not isinstance(rows, list):
            return None
        newest: dict[str, dict] = {}
        for r in rows:
            if (
                not isinstance(r, dict)
                or not isinstance(r.get("id"), int)
                or r.get("event") != "pull_request"
            ):
                continue
            key = str(r.get("workflow_id") or r.get("name") or "")
            if key not in newest or r["id"] > newest[key]["id"]:
                newest[key] = {"id": r["id"], "workflow": str(r.get("name") or key),
                               "status": str(r.get("status") or ""), "conclusion": str(r.get("conclusion") or ""),
                               "attempt": int(r.get("run_attempt") or 1)}  # fmt: skip
        return sorted(newest.values(), key=lambda x: x["id"])

    def cancel_runs(self, repo: str, head: str) -> bool:
        """Cancel the unfinished pull_request workflow runs of head (a write: the caller takes a slot first). False
        when GitHub did not list them or refused one."""
        rows = self.pr_runs(repo, head)
        if rows is None:
            return False
        ok = True
        for x in rows:
            if x["status"] != "completed":  # one refused: the others are cancelled all the same
                ok = self._run("run", "cancel", str(x["id"]), "--repo", repo).returncode == 0 and ok
        return ok

    def job_log(self, repo: str, job: int) -> str:
        """The log of one GitHub Actions job (failed steps only when gh can tell them), '' when unreadable."""
        got = self._run("run", "view", "--job", str(int(job)), "--repo", repo, "--log-failed", timeout=90)
        if got.returncode != 0 or not (got.stdout or "").strip():
            got = self._run("run", "view", "--job", str(int(job)), "--repo", repo, "--log", timeout=90)
        return (got.stdout or "") if got.returncode == 0 else ""

    def create_pr(
        self, repo: str, base: str, branch: str, title: str, body: str, labels: tuple[str, ...] = ()
    ) -> str | None:
        args = [
            "pr",
            "create",
            "--repo",
            repo,
            "--base",
            base,
            "--head",
            branch,
            "--title",
            title,
            "--body",
            body,
        ]
        for name in labels:  # the owner-approved label of a member (ORCH-1363, runner.owner_label)
            args += ["--label", name]
        got = self._run(*args)
        lines = [
            x.strip() for x in (got.stdout or "").splitlines() if x.strip().startswith("https://github.com/")
        ]
        return lines[-1] if got.returncode == 0 and lines else None

    def check_state(self, repo: str, sha: str, name: str, number: int) -> str | None:
        """The newest check run called name on one commit that GitHub ties to pull request number (another pull
        request with the same head never counts: a run GitHub ties to several is left out): its conclusion (success, failure, skipped ...) once it ended,
        "pending" while it runs, None when there is none or GitHub did not answer. A rerun or a label change runs
        it again; the newest one is the one that counts."""
        v = self._json("api", f"repos/{repo}/commits/{sha}/check-runs?check_name={quote(name)}&per_page=100")
        runs = [r for r in (v.get("check_runs") or []) if isinstance(r, dict)] if isinstance(v, dict) else []
        tied = [
            (r, [p.get("number") for p in r.get("pull_requests") or [] if isinstance(p, dict)]) for r in runs
        ]
        tied = [(r, nums) for r, nums in tied if number in nums]
        if not tied:
            return None
        newest, nums = max(tied, key=lambda t: t[0].get("id") or 0)
        if nums != [
            number
        ]:  # the newest run is tied to other pull requests too (one shared head): never trusted
            return None
        if newest.get("status") != "completed":
            return "pending"
        return newest.get("conclusion") or None

    def set_status(
        self, repo: str, sha: str, description: str, target: str = "", state: str = "success"
    ) -> bool:
        """Set the queue's mark (commit status MARK, success) on one commit, or take it back (state failure: the
        newest status of a context is the one GitHub uses). A write: the caller takes a slot."""
        args = [
            "api", "-X", "POST", f"repos/{repo}/statuses/{sha}", "-f", f"state={state}",
            "-f", f"context={MARK}", "-f", f"description={description[:140]}",
        ]  # fmt: skip
        if target:
            args += ["-f", f"target_url={target}"]
        return self._run(*args).returncode == 0

    def post_status(self, repo: str, sha: str, context: str, state: str, description: str) -> bool:
        """One commit status under any name (the required checks a green local check stands for, ORCH-1124). A write: the
        caller takes a slot."""
        args = [
            "api", "-X", "POST", f"repos/{repo}/statuses/{sha}", "-f", f"state={state}",
            "-f", f"context={context}", "-f", f"description={description[:140]}",
        ]  # fmt: skip
        return self._run(*args).returncode == 0

    def has_mark(self, repo: str, sha: str) -> bool | None:
        """True when the commit carries the queue's mark as success; None when GitHub did not answer."""
        v = self._json("api", f"repos/{repo}/commits/{sha}/status")
        if not isinstance(v, dict):
            return None
        rows = v.get("statuses") or []
        return any(
            isinstance(r, dict) and r.get("context") == MARK and r.get("state") == "success" for r in rows
        )

    def merged_prs(self, repo: str, base: str, since: str) -> list[dict] | None:
        """Pull requests merged into base since an ISO time: {number, title, headRefName, headRefOid, createdAt,
        mergedAt, url}, None when GitHub did not answer."""
        v = self._json(
            "pr", "list", "--repo", repo, "--base", base, "--state", "merged", "--limit", "300",
            "--search", f"merged:>={since}", "--json", "number,title,headRefName,headRefOid,createdAt,mergedAt,url",
        )  # fmt: skip
        return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else None

    def runs(self, repo: str, since: str, until: str) -> list[dict] | None:
        """Workflow runs started between two ISO times: {head_sha, event, head_branch, name}, None when GitHub did
        not answer. GitHub lists at most RUNS_MOST of one such search."""
        got = self._run(
            "api", "--paginate", f"repos/{repo}/actions/runs?created={since}..{until}&per_page=100",
            "--jq", ".workflow_runs[] | {head_sha, event, head_branch, name}", timeout=120,
        )  # fmt: skip
        if got.returncode != 0:
            return None
        out = []
        for line in (got.stdout or "").splitlines():
            try:
                v = json.loads(line)
            except ValueError:
                continue
            if isinstance(v, dict):
                out.append(v)
        return out

    def create_issue(self, repo: str, title: str, body: str) -> str | None:
        """Open an issue (a write: the caller takes a slot of the write limit first); its address or None."""
        got = self._run("issue", "create", "--repo", repo, "--title", title, "--body", body)
        lines = [
            x.strip() for x in (got.stdout or "").splitlines() if x.strip().startswith("https://github.com/")
        ]
        return lines[-1] if got.returncode == 0 and lines else None

    def find_issue(self, repo: str, mark: str) -> str | None:
        """The open issue whose text carries `mark` (a broken test's key) and that this computer's own GitHub
        login opened (anyone can write the mark into an issue); None: none, or GitHub did not answer."""
        me = self.login()
        if not me:
            return None
        v = self._json(
            "issue", "list", "--repo", repo, "--state", "open", "--author", me, "--search", f"{mark} in:body",
            "--json", "url,body,author", "--limit", "5",
        )  # fmt: skip
        for i in v if isinstance(v, list) else []:
            if (
                isinstance(i, dict)
                and str((i.get("author") or {}).get("login") or "").lower() == me.lower()
                and mark in str(i.get("body") or "")
                and str(i.get("url") or "").startswith("https://")
            ):
                return i["url"]
        return None

    def issue_state(self, url: str) -> str | None:
        """OPEN or CLOSED, None when GitHub did not answer (one read)."""
        v = self._json("issue", "view", url, "--json", "state")
        return v.get("state") if isinstance(v, dict) and isinstance(v.get("state"), str) else None

    def set_variable(self, repo: str, name: str, value: str) -> bool:
        """Set a repository's Actions variable (a write: the caller takes a slot of the write limit first)."""
        return self._run("variable", "set", name, "--repo", repo, "--body", value).returncode == 0

    def approve(self, url: str, head: str, body: str) -> str:
        """Approve exactly this commit of the pull request with the queue's login (ORCH-1118: after a person's
        Merge on its card). '' when GitHub took the review, else GitHub's words."""
        repo, number = parse_url(url)
        got = self._run(
            "api", "-X", "POST", f"repos/{repo}/pulls/{number}/reviews",
            "-f", f"commit_id={head}", "-f", "event=APPROVE", "-f", f"body={body}",
        )  # fmt: skip
        return "" if got.returncode == 0 else _first_line(got.stderr or got.stdout)

    def merge_pr(self, url: str, head: str) -> str:
        """Merge the pull request itself, only while its newest commit is head. '' when merged, else GitHub's
        words. Another merge landed in the same seconds (ORCH-6718): tried again a few times; GitHub looks at
        the commit and its required checks anew each time."""
        for wait in (*MERGE_WAITS, None):
            got = self._run("pr", "merge", url, "--merge", "--match-head-commit", head)
            if got.returncode == 0:
                return ""
            if wait is None or not BASE_MOVED.search(f"{got.stderr}\n{got.stdout}"):
                break
            time.sleep(wait)
        return _first_line(got.stderr or got.stdout)

    def newer(
        self, repo: str, base: str, old: str, new: str, login: str | None
    ) -> tuple[str, list[dict] | None] | None:
        """What the commits a pull request got on top of `old` are, for a group that is checking `old`: (why the
        group may go on with `old`, the files `old` changes). why: "only takes in <base>" (only merge commits, and
        the pull request changes the same lines as before), "comes from a helper" (every new commit written and
        committed by `login`, the helpers' account) or "" (anything else, also a rewritten branch). None when
        GitHub did not answer."""
        step = self._json("api", f"repos/{repo}/compare/{old}...{new}")
        before = self._json("api", f"repos/{repo}/compare/{base}...{old}")
        after = self._json("api", f"repos/{repo}/compare/{base}...{new}")
        if not all(isinstance(x, dict) for x in (step, before, after)):
            return None
        changed = before.get("files")
        files = None  # cut or not given: the security rule then holds it
        if isinstance(changed, list) and len(changed) < 300:
            files = [_as_gh(f) for f in changed]
        if step.get("status") != "ahead" or _cut(step) or _cut(after):
            return "", files
        added = {c.get("sha") for c in step.get("commits") or []}
        fresh = [c for c in after.get("commits") or [] if c.get("sha") in added]  # not those of the base
        if not fresh:
            return "", files
        if all(len(c.get("parents") or []) > 1 for c in fresh):
            was, now = _changes(before), _changes(after)
            if was is not None and was == now:
                return f"only takes in {base}", files
        if login and all(
            str((c.get(k) or {}).get("login") or "").lower() == login.lower()
            for c in fresh
            for k in ("author", "committer")
        ):
            return "comes from a helper", files
        return "", files

    def open_prs(self, repo: str, base: str) -> list[dict] | None:
        """The open pull requests into base: {number, headRefOid, headRefName, isDraft}, None when GitHub did not
        answer (ORCH-4786: whose commits does one in line carry?)."""
        v = self._json(
            "pr", "list", "--repo", repo, "--base", base, "--state", "open", "--limit", "500",
            "--json", "number,headRefOid,headRefName,isDraft",
        )  # fmt: skip
        if not isinstance(v, list):
            return None
        return [
            r for r in v if isinstance(r, dict) and isinstance(r.get("number"), int) and r.get("headRefOid")
        ]

    def close(self, url: str) -> bool:
        """Close a group pull request (its branch is deleted on its own, one more write)."""
        return self._run("pr", "close", url).returncode == 0

    def delete_branch(self, repo: str, branch: str) -> bool:
        """True when the branch is gone afterwards (deleted now, or GitHub says it is not there)."""
        got = self._run("api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/{quote(branch, safe='/')}")
        return got.returncode == 0 or any(g in (got.stderr or "").lower() for g in GONE)
