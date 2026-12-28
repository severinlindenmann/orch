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

--release (ORCH-6232): for a release pull request into main, which suites were already run green on these files?
The release keeper first runs the full ci on a `release-test/...` branch and only then opens the pull request, whose
release branch merges main with `-s ours`: the very same files. The answer is per suite (SUITES), never one yes
for all. A run counts only when the release branch tip has two parents and the tree of the first one (the tested
commit), the merge commit GitHub checks out has that tree too, and it is a manual (not nightly) `ci` run of the
tested commit on a `release-test/` branch of this repository that ended green less than a day ago. A suite of such a
run is proven only when every job SUITES names for it is there, every part of it (k of n) is there, and every job of
it is green. Anything else (skipped, cancelled, missing, unread, a GitHub error, a doubt) means that suite runs.
It prints the proven suites as ",a,b," (only "," when none), which ci.yml reads with contains(). The CLI smoke, the
e2e smoke, the story run and the dashboard pictures are not in SUITES (a manual run has none of them).

Usage: python3 scripts/ci_proven.py --sha <commit> --repo <owner/name>   prints true or false (exit 0)
       python3 scripts/ci_proven.py --release --head <release branch tip> --sha <merge commit> --repo <owner/name>   (the list)
Reads git and `gh api` (GH_TOKEN with actions: read).
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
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


def decide(
    parents: list[str], tree: str, tree_of_second: str, runs: list[dict], repo: str, touched: tuple[str, ...] = ()
) -> tuple[bool, str]:
    """(proven, why). Pure. Each run of a queue group carries `jobs`: its whole job list.
    The push skips the suites of PUSH_ALWAYS and the filtered ones its diff touched (`touched`), so each of those
    must have run green there, every part: a gate that is green over a skipped job proves nothing for it."""
    if len(parents) != 2:
        return False, "not a merge commit"
    if tree != tree_of_second:
        return False, "its files differ from the group commit"
    wanted = {**PUSH_ALWAYS, **{s: SUITES[s] for s in touched if s in PUSH_TOUCHED}}
    why = "no green ci run of a queue group for its second parent"
    for r in runs:
        if not (
            of_queue(r, repo)
            and r.get("event") == "pull_request"  # a manual run on a queue branch skips the smoke jobs
            and r.get("status") == "completed"
            and r.get("conclusion") == "success"
        ):
            continue
        jobs = r.get("jobs") or []
        if [j.get("conclusion") for j in jobs if j.get("name") == ROLLUP] != ["success"]:
            continue  # its gate job did not run green: a skipped run proves nothing
        missing = [s for s, w in wanted.items() if not suite_green(jobs, w, GROUP_SKIPS)]
        if not missing:
            return True, f"same files as the green queue group run {r.get('html_url') or r.get('id')}"
        why = f"the queue group run did not run these green and whole: {', '.join(missing)}"
    return False, why


def runs_of(repo: str, sha: str) -> list[dict]:
    got = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/runs?head_sha={sha}&per_page=100"],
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


ROLLUP = "gate"  # ci.yml's last job, which sums up the others
# The jobs of each suite ci.yml may skip on a release pull request, by the names GitHub gives them ("caller / job").
# "{part}" stands for "k/n": every k from 1 to n must be there. The keys are outputs of ci.yml's `changes` job.
# brand/tests/test_ci_light.py keeps this list in step with the workflow files.
SUITES = {
    "contracts": ("contracts / validate",),
    "workspace": (
        "workspace / plan",
        "workspace / test (ubuntu-latest, {part})",
        "workspace / test (macos-latest, {part})",
        "workspace / test (windows-latest, {part})",
        "workspace / windows-standard-user",
    ),
    "addons": (
        "addons / dashboard",
        "addons / small-addons",
        "addons / factory",
        "addons / factory-windows",
        "addons / sync",
        "addons / sync-windows",
        "addons / services",
        "addons / browse",
        "addons / py311",
        "addons / page-smoke (pages)",
        "addons / page-smoke (focus-1)",
        "addons / page-smoke (focus-2)",
        "addons / dashboard-clickthroughs ({part})",
    ),
    "wall": ("browse-wall / wall",),
    "publish": ("publish / test",),
    "relay": ("relay / test", "relay / browser-page"),
    "transcription": ("transcription / test",),
    "w2w": ("e2e-w2w / MSG-A to MSG-G",),
    # 1/1 is a smoke or a single hunted test
    "mobile": (
        "mobile / plan",
        "mobile / build",
        "mobile / test (1/3)",
        "mobile / test (2/3)",
        "mobile / test (3/3)",
    ),
    "brand": ("brand",),
    "clock": tuple(
        f"clock / at {at} UTC ({part})"
        for at in ("22:30:00", "23:59:40")
        for part in ("sync", "factory-dashboard", "workspace", "rest")
    ),
}
# What a queue group always runs and the develop push then skips; a group's ci is a pull request into develop, so
# Linux only for the workspace suite and one fake hour for the clock suites (ORCH-4970)
PUSH_ALWAYS = {
    "contracts": SUITES["contracts"],
    "workspace": ("workspace / plan", "workspace / test (ubuntu-latest, {part})"),
    "addons": SUITES["addons"],
    "brand": SUITES["brand"],
    "clock": tuple(w for w in SUITES["clock"] if "23:59:40" in w),
}
PUSH_TOUCHED = ("wall", "publish", "relay", "transcription")  # run by path: needed when the push's diff has them
GROUP_SKIPS = ("workspace / windows-standard-user",)  # skipped in a group by design; the push runs it itself
NIGHTLY = "(nightly)"  # a nightly dispatch runs other things (releasekeeper.is_orch_nightly)
RELEASE_MAX_AGE_H = 24  # an older run says too little about today's machines and packages
MAX_PAGES = 20  # of 100 jobs; a longer list is not read to the end, so it proves nothing


def suite_green(jobs: list[dict], wanted: tuple[str, ...], may_skip: tuple[str, ...] = ()) -> bool:
    """Every job of `wanted` is in `jobs` with every part of it, and every job found for the suite is green."""
    names: dict[str, list] = {}
    for j in jobs:
        names.setdefault(str(j.get("name")), []).append(j.get("conclusion"))
    callers = {w.split(" / ", 1)[0] for w in wanted if " / " in w}
    # a job of the same workflow that SUITES does not name yet counts too: skipped or red is a doubt
    if len(callers) == 1:
        prefix = callers.pop() + " / "
        ours = {n: cs for n, cs in names.items() if n.startswith(prefix) and not (n in may_skip and cs == ["skipped"])}
        if any(c != "success" for cs in ours.values() for c in cs):
            return False
    for want in wanted:
        if "{part}" not in want:
            if names.get(want) != ["success"]:
                return False
            continue
        rx = re.compile(re.escape(want).replace(re.escape("{part}"), r"([0-9]+)/([0-9]+)"))
        found = [(int(m[1]), int(m[2]), names[n]) for n in names if (m := rx.fullmatch(n))]
        totals = {total for _, total, _ in found}
        if len(totals) != 1 or sorted(k for k, _, _ in found) != list(range(1, totals.pop() + 1)):
            return False
        if any(cs != ["success"] for _, _, cs in found):
            return False
    return True


def run_counts(r: dict, commit: str, repo: str, when: datetime.datetime) -> bool:
    """A run that may prove something for a release of `commit`."""
    title = r.get("display_title")
    if not (
        r.get("path") == ".github/workflows/ci.yml"
        and r.get("event") == "workflow_dispatch"
        and str(r.get("head_branch") or "").startswith("release-test/")
        and r.get("head_sha") == commit
        and (r.get("head_repository") or {}).get("full_name") == repo
        and isinstance(title, str)
        and NIGHTLY not in title
        and r.get("status") == "completed"
        and r.get("conclusion") == "success"
    ):
        return False
    stamp = str(r.get("updated_at") or "1970-01-01T00:00:00Z")
    ended = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return when - ended <= datetime.timedelta(hours=RELEASE_MAX_AGE_H)


def decide_release(
    parents: list[str], tree: str, tree_of_first: str, merge_tree: str, runs: list[dict], repo: str, now: str
) -> tuple[list[str], str]:
    """(the proven suites, why) for a release pull request. Each run carries `jobs`: its whole job list. Pure."""
    if len(parents) != 2:
        return [], "the release branch tip is not a merge commit"
    if not tree or tree != tree_of_first:
        return [], "its files differ from the tested commit"
    if merge_tree != tree:
        return [], "main brought files the tested commit does not have"
    when = datetime.datetime.fromisoformat(now.replace("Z", "+00:00"))
    good = [r for r in runs if run_counts(r, parents[0], repo, when)]
    suites = [s for s, wanted in SUITES.items() if any(suite_green(r.get("jobs") or [], wanted) for r in good)]
    if not suites:
        return [], "no green release test run of the tested commit in the last day proves a suite"
    used = ", ".join(str(r.get("html_url") or r.get("id")) for r in good)
    run_again = ", ".join(s for s in SUITES if s not in suites) or "none"
    return suites, f"same files as {used}; proven: {', '.join(suites)}; runs again if touched: {run_again}"


def release_runs(repo: str, sha: str) -> list[dict]:
    """The manual runs of the commit; one page is enough: a run that is not read proves nothing."""
    got = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/runs?head_sha={sha}&event=workflow_dispatch&per_page=100"],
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
    """Every job of the run's newest try; [] when any page could not be read or the list is not whole."""
    out: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        got = subprocess.run(
            ["gh", "api", f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100&page={page}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if got.returncode != 0:
            return []
        try:
            doc = json.loads(got.stdout)
            jobs, total = list(doc["jobs"]), int(doc["total_count"])
        except (ValueError, KeyError, TypeError):
            return []
        out += jobs
        if len(out) >= total:
            return out
        if not jobs:
            break
    return []


def release(head: str, merge: str, repo: str) -> tuple[list[str], str]:
    parents = git("rev-list", "--parents", "-n", "1", head).split()[1:]
    if len(parents) != 2:
        return [], "the release branch tip is not a merge commit"
    tree, first, merged = (git("rev-parse", f"{c}^{{tree}}") for c in (head, parents[0], merge))
    now = datetime.datetime.now(datetime.UTC)
    runs = release_runs(repo, parents[0]) if tree == first == merged else []
    for r in runs:
        if run_counts(r, parents[0], repo, now):
            r["jobs"] = jobs_of(repo, r.get("id"))
    return decide_release(parents, tree, first, merged, runs, repo, now.isoformat())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sha", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--release", action="store_true")
    ap.add_argument("--touched", default="", help="push: the path-filtered suites this diff would run")
    ap.add_argument("--head", help="with --release: the tip of the release branch")
    a = ap.parse_args(argv)
    if a.release:
        try:
            suites, why = release(a.head or "", a.sha, a.repo)
        except Exception as e:  # noqa: BLE001 - any doubt: nothing is proven, every job runs
            suites, why = [], f"not decided ({e.__class__.__name__})"
        print("".join(f",{s}" for s in suites) + ",")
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
            r["jobs"] = jobs_of(a.repo, r.get("id"))
    ok, why = decide(parents, tree, second, runs, a.repo, tuple(a.touched.split()))
    print("true" if ok else "false")
    print(why, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
