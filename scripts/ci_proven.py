#!/usr/bin/env python3
"""Was this develop commit already proven by a green merge queue group? Then its push runs no suite (ORCH-559).

The merge queue checks a group of pull requests on top of develop (branch `orch-queue/...`, the full suite) and
merges the group with a merge commit. When that merge commit has exactly the files of the group commit (same git
tree), the push to develop would run the very same tests on the very same files again. This answers `true` then,
and ci.yml skips every suite of that push; macOS still runs nightly and in the release check. The Windows parts
(queue groups skip them) and page-smoke (ORCH-1457) still run on that push (ORCH-1107).

Proven = the commit has two parents, its tree equals the tree of its second parent, and a `ci` pull request run of
that second parent on an `orch-queue/` branch of this repository (not a fork's branch of that name, ORCH-5170)
finished green with its `gate` job run and green (not skipped: a group the local check checked, ORCH-1124, skips
every job, and that run proves nothing). Anything else (a lone pull request merged on its own light checks, a merge
by a person, develop moved in between, GitHub did not answer) is `false`: the push runs as before.

--release (ORCH-6232): the same question for a release pull request into main. The release keeper first runs the
full ci on a `release-test/...` branch and only then opens the pull request, whose release branch merges main with
`-s ours`: the very same files. Proven = the release branch tip has two parents and the tree of the first one (the
tested commit), the merge commit GitHub checks out has that tree too (main brought nothing), and a manual `ci` run
of the tested commit on a `release-test/` branch of this repository finished green less than a day ago with its
`gate`, Linux, macOS, Windows and Windows-standard-user jobs all run and green. Then ci.yml skips what that run
already ran; the CLI smoke and the e2e smoke (a manual run has neither) and the dashboard pictures still run.

Usage: python3 scripts/ci_proven.py --sha <commit> --repo <owner/name>   prints true or false (exit 0)
       python3 scripts/ci_proven.py --release --head <release branch tip> --sha <merge commit> --repo <owner/name>
Reads git and `gh api` (GH_TOKEN with actions: read).
"""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def of_queue(run: dict, repo: str) -> bool:
    """A ci run of a queue group: the branch name alone proves nothing, a fork can use the same name."""
    return (
        run.get("name") == "ci"
        and str(run.get("head_branch") or "").startswith("orch-queue/")
        and (run.get("head_repository") or {}).get("full_name") == repo
    )


def decide(parents: list[str], tree: str, tree_of_second: str, runs: list[dict], repo: str) -> tuple[bool, str]:
    """(proven, why). Pure."""
    if len(parents) != 2:
        return False, "not a merge commit"
    if tree != tree_of_second:
        return False, "its files differ from the group commit"
    for r in runs:
        if (
            of_queue(r, repo)
            and r.get("event") == "pull_request"  # a manual run on a queue branch skips the smoke jobs
            and r.get("status") == "completed"
            and r.get("conclusion") == "success"
            and r.get("rollup") == "success"  # its gate job ran (main() reads it); a skipped run proves nothing
        ):
            return True, f"same files as the green queue group run {r.get('html_url') or r.get('id')}"
    return False, "no green ci run of a queue group for its second parent"


def runs_of(repo: str, sha: str) -> list[dict]:
    got = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/runs?head_sha={sha}&per_page=20"],
        capture_output=True,
        text=True,
        check=False,
    )
    if got.returncode != 0:
        return []
    try:
        return list(json.loads(got.stdout).get("workflow_runs") or [])
    except ValueError:
        return []


def rollup_of(repo: str, run_id) -> str:
    """The conclusion of the run's `gate` job ('' when GitHub did not answer or there is none)."""
    got = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100"],
        capture_output=True,
        text=True,
        check=False,
    )
    if got.returncode != 0:
        return ""
    try:
        jobs = json.loads(got.stdout).get("jobs") or []
    except ValueError:
        return ""
    return next((str(j.get("conclusion") or "") for j in jobs if j.get("name") == "gate"), "")


# a release-test run that skipped one of these proves nothing for a release: the job names start so
RELEASE_JOBS = (
    "workspace / test (ubuntu-latest",
    "workspace / test (macos-latest",
    "workspace / test (windows-latest",
    "workspace / windows-standard-user",
)
RELEASE_MAX_AGE_H = 24  # an older run says too little about today's machines and packages


def decide_release(
    parents: list[str], tree: str, tree_of_first: str, merge_tree: str, runs: list[dict], repo: str, now: str
) -> tuple[bool, str]:
    """(proven, why) for a release pull request. Each run carries `jobs`: its job list. Pure."""
    if len(parents) != 2:
        return False, "the release branch tip is not a merge commit"
    if not tree or tree != tree_of_first:
        return False, "its files differ from the tested commit"
    if merge_tree != tree:
        return False, "main brought files the tested commit does not have"
    when = datetime.datetime.fromisoformat(now.replace("Z", "+00:00"))
    for r in runs:
        if not (
            r.get("path") == ".github/workflows/ci.yml"
            and r.get("event") == "workflow_dispatch"
            and str(r.get("head_branch") or "").startswith("release-test/")
            and r.get("head_sha") == parents[0]
            and (r.get("head_repository") or {}).get("full_name") == repo
            and r.get("status") == "completed"
            and r.get("conclusion") == "success"
        ):
            continue
        stamp = str(r.get("updated_at") or "1970-01-01T00:00:00Z")
        ended = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if when - ended > datetime.timedelta(hours=RELEASE_MAX_AGE_H):
            continue
        green = [str(j.get("name")) for j in r.get("jobs") or [] if j.get("conclusion") == "success"]
        if "gate" in green and all(any(n.startswith(want) for n in green) for want in RELEASE_JOBS):
            return True, f"same files as the green release test run {r.get('html_url') or r.get('id')}"
    return False, "no green, complete ci run on a release-test branch for the tested commit in the last day"


def release_runs(repo: str, sha: str) -> list[dict]:
    got = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/runs?head_sha={sha}&event=workflow_dispatch&per_page=50"],
        capture_output=True,
        text=True,
        check=False,
    )
    if got.returncode != 0:
        return []
    try:
        return list(json.loads(got.stdout).get("workflow_runs") or [])
    except ValueError:
        return []


def jobs_of(repo: str, run_id) -> list[dict]:
    """The jobs of the run's newest try ([] when GitHub did not answer)."""
    out: list[dict] = []
    for page in range(1, 5):
        got = subprocess.run(
            ["gh", "api", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100&page={page}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if got.returncode != 0:
            return []
        try:
            jobs = list(json.loads(got.stdout).get("jobs") or [])
        except ValueError:
            return []
        out += jobs
        if len(jobs) < 100:
            break
    return out


def release(head: str, merge: str, repo: str) -> tuple[bool, str]:
    parents = git("rev-list", "--parents", "-n", "1", head).split()[1:]
    if len(parents) != 2:
        return False, "the release branch tip is not a merge commit"
    tree, first, merged = (git("rev-parse", f"{c}^{{tree}}") for c in (head, parents[0], merge))
    runs = release_runs(repo, parents[0]) if tree == first == merged else []
    for r in runs:
        if str(r.get("head_branch") or "").startswith("release-test/") and r.get("conclusion") == "success":
            r["jobs"] = jobs_of(repo, r.get("id"))
    return decide_release(parents, tree, first, merged, runs, repo, datetime.datetime.now(datetime.UTC).isoformat())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sha", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--release", action="store_true")
    ap.add_argument("--head", help="with --release: the tip of the release branch")
    a = ap.parse_args(argv)
    if a.release:
        try:
            ok, why = release(a.head or "", a.sha, a.repo)
        except (subprocess.CalledProcessError, ValueError, IndexError):
            ok, why = False, "git could not read the commits"
        print("true" if ok else "false")
        print(why, file=sys.stderr)
        return 0
    try:
        parents = git("rev-list", "--parents", "-n", "1", a.sha).split()[1:]
        tree = git("rev-parse", f"{a.sha}^{{tree}}")
        second = git("rev-parse", f"{parents[1]}^{{tree}}") if len(parents) == 2 else ""
    except (subprocess.CalledProcessError, IndexError):
        print("false")
        print("git could not read the commit", file=sys.stderr)
        return 0
    runs = runs_of(a.repo, parents[1]) if len(parents) == 2 and tree == second else []
    for r in runs:
        if of_queue(r, a.repo):
            r["rollup"] = rollup_of(a.repo, r.get("id"))
    ok, why = decide(parents, tree, second, runs, a.repo)
    print("true" if ok else "false")
    print(why, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
