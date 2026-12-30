#!/usr/bin/env python3
"""Windows checks on our own Windows VM after the merge (ORCH-1127).

Runs on this Mac as a long-lived job (an orch service). While the repository variable WINDOWS_RUNNER is 'winvm'
(set by the owner; unset or any other value = GitHub's machines run them, see ci.yml), it picks ONE commit at a time
and runs e2e/winvm/run.sh on it in a fresh winvm clone that is removed afterwards. The result goes on the commit as
the status 'windows (winvm)' (bot rights only; no runner, no admin key on this Mac). Order (owner 21 Nov):
  1. the head of every open release pull request (into main) without a status of its own,
  2. the nightly run: the develop head once per day after 01:00 UTC (the time of ci.yml's schedule),
  3. the newest develop commit without a status (commits pushed while the clone was busy are skipped).
The VM slot is shared (ORCH-4173, slot.py): a run started by hand, by a helper or a winvm clone waits in its line.
While one waits, 2. and 3. are not picked, so it gets the slot right after the current run; 1. still goes first.
The scripts that run on this Mac are the dispatcher's own copy; only the tested source goes into the VM.
That copy keeps itself on develop (ORCH-4185): before each pick a detached, clean checkout moves to the newest
develop and the dispatcher starts itself again on it. A copy left on an old commit ran without
a merged fix and turned develop red (WINVM_SELF_UPDATE=0 turns it off; a branch or local changes are left alone).
Only release pull requests develop -> main of this repository count (public repository: never a fork).
The release keeper reads a failed status on develop like a red develop run (releasekeeper.winvm_red).
A busy VM slot is never a red either (ORCH-6493): run.sh gives up after its wait (exit 75) before anything ran, so
the commit keeps a 'pending' status "Windows VM busy, try later" like a full host, and is never counted.
A full host is never a red (ORCH-4373): when the host guard refuses, pauses or stops the clone (run.sh exit 76/77), the
commit keeps a 'pending' status that says "host full, try later", gets no re-run and no failure, and the dispatcher
picks nothing for WINVM_HOST_FULL_PAUSE seconds (default 30 min); then the commit runs again. A clone stopped mid-run
(exit 77) is read from 'winvm ls', which the tested code could cause itself (a shutdown inside Windows): after
WINVM_HOST_FULL_MAX such results (default 4) the same commit counts as failed. A refused start (76) is never counted;
a real failure followed by host full on the re-run stays a failure. Tests still moving at run.sh's time limit (exit 78,
a busy host runs the clone at background priority) are "host busy, try later" too, counted like 77 (ORCH-4532).
A pass of the short set only (a small clone, ORCH-6529) is never green (ORCH-6645): GitHub has no yellow end result, so
the commit keeps a 'pending' status "Not fully checked: ..." that links to NOT_FULL_URL. That link says it is final:
the dispatcher does not run the commit again, and nothing waits for it (orch/ghmerge.py, short_windows).

    dispatch.py [--once] [--dry-run]       env: ORCH_REPO_DIR (git clone to fetch into), WINVM_OUT (results)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import slot  # noqa: E402  (the shared VM slot and its waiting line, next to this file)

REPO = "severinlindenmann/orch"
CONTEXT = "windows (winvm)"
VARIABLE = "WINDOWS_RUNNER"
NIGHTLY_HOUR_UTC = 1
SLOT_BUSY_RC = slot.BUSY  # run.sh: the VM slot stayed taken for the whole wait, nothing of the commit ran
HOST_FULL_RC = 76  # run.sh: the host guard refused to start the clone (the tested code cannot cause that)
HOST_STOPPED_RC = 77  # run.sh: the clone was found paused or stopped after a failed step (counted, see main)
HOST_SLOW_RC = 78  # run.sh: the tests were still moving at the time limit (counted like 77: slow code looks the same)
HOST_FULL = "host full"
HOST_STOPPED = "host stopped"
HOST_SLOW = "host slow"
SHORT = "SHORT SET only"  # in the text of a failure from a small clone
NOT_FULL = "not fully checked"  # the outcome of a small clone whose short set passed: yellow, and final
NOT_FULL_URL = f"https://github.com/{REPO}/blob/develop/docs/ci-checks.md#windows-not-fully-checked"
SLOT_BUSY = "slot busy"
TRY_LATER = (SLOT_BUSY, HOST_FULL, HOST_STOPPED, HOST_SLOW)
COUNTED = (HOST_STOPPED, HOST_SLOW)
HERE = Path(__file__).resolve().parent
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")


def pick(mode: str, release_heads: list[str], develop_head: str | None, statuses: dict[str, str],
         nightly_done: str | None, now: dt.datetime, others_wait: bool = False) -> tuple[str, str] | None:
    """The next (sha, why) to run, or None. statuses: {sha: status_of} for the shas above (missing = none).
    'pending' counts as not run: this one process runs one commit at a time, so a pending status it sees while
    picking was left by a run that was stopped or could not write its result. others_wait: another run waits for
    the VM slot; it goes before the nightly and develop runs, never before a release pull request."""
    statuses = {k: v for k, v in statuses.items() if v != "pending"}
    if mode != "winvm":
        return None
    for sha in release_heads:
        if sha not in statuses:
            return sha, "release pull request"
    if others_wait:
        return None
    today = now.astimezone(dt.timezone.utc).date().isoformat()
    if develop_head and now.astimezone(dt.timezone.utc).hour >= NIGHTLY_HOUR_UTC and nightly_done != today:
        return develop_head, "nightly"
    if develop_head and develop_head not in statuses:
        return develop_head, "develop push"
    return None


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check)


def runner_mode() -> str:
    r = gh("api", f"repos/{REPO}/actions/variables/{VARIABLE}", "--jq", ".value", check=False)
    return r.stdout.strip() if r.returncode == 0 else "github"


def release_heads() -> list[str] | None:
    """Heads of open release pull requests: develop -> main of THIS repository only. The repository is public: a
    pull request from a fork (or any other branch) never reaches this Mac. None when GitHub did not answer (a short
    network or GitHub failure): the loop then waits and asks again, it never ends the service (ORCH-3864)."""
    r = gh("pr", "list", "--repo", REPO, "--base", "main", "--head", "develop", "--state", "open", "--json",
           "headRefOid,headRefName,isDraft,isCrossRepository", check=False)
    try:
        prs = json.loads(r.stdout or "[]") if r.returncode == 0 else None
    except json.JSONDecodeError:
        prs = None
    if prs is None:
        return None
    return [p["headRefOid"] for p in prs if trusted_release(p)]


def trusted_release(p: dict) -> bool:
    return p.get("headRefName") == "develop" and p.get("isCrossRepository") is False and not p.get("isDraft")


def develop_head() -> str | None:
    r = gh("api", f"repos/{REPO}/commits/develop", "--jq", ".sha", check=False)
    return r.stdout.strip() or None


def status_of(sha: str) -> str | None:
    """The newest state of CONTEXT on sha, '' when it has none, None when GitHub did not answer. A failed read is
    never 'no status': that ran an already checked commit again (ORCH-4097, d5a519ff went red after its green).
    NOT_FULL for a passed short set: a pending status that is final, so pick() does not run the commit again."""
    r = gh("api", f"repos/{REPO}/commits/{sha}/statuses", "--jq",
           f'[.[] | select(.context == "{CONTEXT}")][0] | "\\(.state // "") \\(.target_url // "")"', check=False)
    if r.returncode != 0:
        return None
    state, _, url = r.stdout.strip().partition(" ")
    return NOT_FULL if (state, url) == ("pending", NOT_FULL_URL) else state


def post(sha: str, state: str, text: str) -> None:
    """Write the status; three tries. A final result that cannot be written raises: the commit then keeps its
    'pending', which pick() treats as not run, so the next loop runs it again. NOT_FULL is written as a pending
    status with the link that says why."""
    final = [f"target_url={NOT_FULL_URL}"] if state == NOT_FULL else []
    for i in range(3):
        r = gh("api", "-X", "POST", f"repos/{REPO}/statuses/{sha}", "-f",
               f"state={'pending' if final else state}", "-f", f"context={CONTEXT}", "-f",
               f"description={text[:140]}", *(x for f in final for x in ("-f", f)), check=False)
        if r.returncode == 0:
            return
        time.sleep(10 * (i + 1))
    if state != "pending":
        raise RuntimeError(f"could not write the status {state} on {sha[:10]}: {r.stderr.strip()[:200]}")


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """git without a prompt and with a time limit: a stalled network never holds the loop."""
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=120,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["git", *args], 124, stdout="", stderr="timed out")


_STAY_SAID: set[str] = set()


def _stays(why: str) -> bool:
    if why not in _STAY_SAID:  # once per reason, not every minute
        _STAY_SAID.add(why)
        print(f"the dispatcher's own copy stays where it is: {why}", flush=True)
    return False


def keep_current(repo: Path) -> bool:
    """Move the dispatcher's own checkout to the newest develop; True when it moved. Only a detached checkout with
    no local changes moves (a deploy copy, never someone's branch); any git failure leaves it as it is. A develop
    whose dispatch.py does not compile is not taken (the copy goes back): a broken commit never ends the service.
    Trust: develop only takes commits through the merge queue on green checks; a deploy by hand ran the same code."""
    if os.environ.get("WINVM_SELF_UPDATE") == "0":
        return False
    if git(repo, "symbolic-ref", "-q", "HEAD").returncode == 0:
        return _stays("it is on a branch, not a deploy copy")
    if git(repo, "status", "--porcelain").stdout.strip():
        return _stays("it has local changes")
    if git(repo, "fetch", "-q", "origin", "develop").returncode != 0:
        print("could not fetch develop for the dispatcher's own copy; keeping it as it is", flush=True)
        return False
    head, new = (git(repo, "rev-parse", ref).stdout.strip() for ref in ("HEAD", "FETCH_HEAD^{commit}"))
    if not new or head == new:
        return False
    if git(repo, "checkout", "-q", "--detach", new).returncode != 0:
        print(f"could not move the dispatcher's own copy to develop {new[:10]}", flush=True)
        return False
    me = repo / "e2e" / "winvm" / "dispatch.py"
    ok = subprocess.run([sys.executable, "-m", "py_compile", str(me)], capture_output=True).returncode == 0
    if not ok:
        git(repo, "checkout", "-q", "--detach", head)
        return _stays(f"dispatch.py of develop {new[:10]} does not compile")
    print(f"dispatcher's own copy moved from {head[:10]} to develop {new[:10]}", flush=True)
    return True


def run(sha: str, why: str, repo_dir: Path, out_root: Path) -> tuple[str, str]:
    """Run e2e/winvm/run.sh on commit sha in a fresh clone; (outcome, one-line text), outcome 'success', 'failure',
    NOT_FULL or one of TRY_LATER. The scripts that run on this
    Mac are this dispatcher's own (its checkout, updated by deploying develop), never the tested commit's: the
    tested code only runs inside the throwaway VM. No GitHub login reaches the run."""
    subprocess.run(["git", "-C", str(repo_dir), "fetch", "-q", "origin", sha], check=True)
    out = out_root / f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}-{sha[:10]}"
    out.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if k not in TOKEN_VARS}
    env["WINVM_REPO"] = str(repo_dir)
    env["WINVM_KIND"] = kind_of(why)
    env["WINVM_WHO"] = f"dispatcher: {why} {sha[:10]}"
    t0 = time.monotonic()
    with open(out / "run.log", "w") as log:
        rc = subprocess.run(["bash", str(HERE / "run.sh"), sha, str(out)], env=env, stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT).returncode
    mins = round((time.monotonic() - t0) / 60)
    return outcome_of(rc, why, mins, (out / "short-set.txt").exists())


def outcome_of(rc: int, why: str, mins: int, short: bool = False) -> tuple[str, str]:
    if rc == SLOT_BUSY_RC:
        return SLOT_BUSY, f"{why}: Windows VM busy, try later (another run or clone held it for the whole wait)"
    if rc == HOST_FULL_RC:
        return HOST_FULL, f"{why}: host full, try later (the host guard refused to start the Windows VM)"
    if rc == HOST_STOPPED_RC:
        return HOST_STOPPED, f"{why}: host full, try later (the host guard paused or stopped the Windows VM)"
    if rc == HOST_SLOW_RC:
        return HOST_SLOW, f"{why}: host busy, try later (the tests were still running at the time limit)"
    if short and rc == 0:  # a small clone (run.sh): never read as the full check
        return NOT_FULL, (f"Not fully checked: too little memory on the test computer, only a short set "
                          f"passed ({why}, {mins} min)")
    if short:
        return "failure", f"{why}: {SHORT} failed (exit {rc}) (start, add-ons, processes, paths), small VM, {mins} min"
    if rc == 0:
        return "success", f"{why}: passed in {mins} min on a fresh Windows VM"
    return "failure", f"{why}: failed (exit {rc}) in {mins} min on a fresh Windows VM"


def kind_of(why: str) -> str:
    """The run's place in the slot's waiting line."""
    return "release" if why == "release pull request" else "develop"


_WAIT_SAID: set[str] = set()


def others_waiting() -> bool:
    """True when a run that goes before the dispatcher's develop runs waits for the slot (said once per waiter)."""
    line = slot.ahead_of("develop")
    for e in line:
        key = f"{e.get('who')}|{e.get('since')}"
        if key not in _WAIT_SAID:
            _WAIT_SAID.add(key)
            print(f"{e.get('who')} waits for the Windows VM slot: no develop pick until it had its turn", flush=True)
    return bool(line)


def attempt(sha: str, why: str, repo_dir: Path, out_root: Path) -> tuple[str, str]:
    try:
        return run(sha, why, repo_dir, out_root)
    except Exception as e:  # a broken set-up is a failed check, never a silent one
        return "failure", f"{why}: could not run ({type(e).__name__})"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def host_full_pause() -> int:
    return _env_int("WINVM_HOST_FULL_PAUSE", 1800)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="one pick (and run), then exit")
    ap.add_argument("--dry-run", action="store_true", help="print the pick, run nothing, post nothing")
    a = ap.parse_args()
    repo_dir = Path(os.environ.get("ORCH_REPO_DIR", Path(__file__).resolve().parents[2]))
    out_root = Path(os.environ.get("WINVM_OUT", Path.home() / ".orch-test" / "winvm-runs"))
    state_file = out_root / "dispatch-state.json"
    out_root.mkdir(parents=True, exist_ok=True)
    while True:
        if not (a.once or a.dry_run) and keep_current(HERE.parents[1]):  # the new dispatcher, on the new copy
            os.execv(sys.executable, [sys.executable, "-u", str(Path(__file__).resolve()), *sys.argv[1:]])
        st = json.loads(state_file.read_text()) if state_file.exists() else {}
        rest = st.get("host_full_until", 0) - time.time()
        if rest > 0:  # the host was full: no pick (and no gh call) until the pause is over
            print(f"the Windows VM was not free: next pick in {round(rest / 60)} min", flush=True)
            if a.once or a.dry_run:
                return 0
            time.sleep(min(rest, 60))
            continue
        mode = runner_mode()
        heads = release_heads() if mode == "winvm" else []
        if heads is None:  # GitHub did not answer: no pick without the release pull requests, ask again next minute
            print("GitHub did not answer the release pull request list; trying again in a minute", flush=True)
            if a.once or a.dry_run:
                return 1
            time.sleep(60)
            continue
        dev = develop_head() if mode == "winvm" else None
        read = {s: status_of(s) for s in {*heads, *([dev] if dev else [])}}
        if None in read.values():  # GitHub did not answer a status read: a pick now could run a checked commit again
            print("GitHub did not answer a status read; trying again in a minute", flush=True)
            if a.once or a.dry_run:
                return 1
            time.sleep(60)
            continue
        statuses = {s: v for s, v in read.items() if v}
        nxt = pick(mode, heads, dev, statuses, st.get("nightly_done"), dt.datetime.now(dt.timezone.utc),
                   others_waiting() if mode == "winvm" else False)
        if nxt and a.dry_run:
            print(f"would run {nxt[0]} ({nxt[1]})")
        elif nxt:
            sha, why = nxt
            post(sha, "pending", f"{why}: running on a fresh Windows VM")
            outcome, text = attempt(sha, why, repo_dir, out_root)
            if outcome == "failure":  # a test that failed by chance does not count: one re-run before it says failure
                post(sha, "pending", f"{why}: failed once, running again")
                first = text
                outcome, text = attempt(sha, why, repo_dir, out_root)
                if outcome in TRY_LATER:  # the first, real failure stands: a full host on the re-run never hides it
                    found = "Windows VM busy" if outcome == SLOT_BUSY else "host full"
                    outcome, text = "failure", f"{why}: failed, and the re-run found the {found}"
                elif outcome == NOT_FULL and SHORT not in first:  # it never ran what failed
                    outcome, text = "failure", f"{why}: failed, and the re-run could only do the short set"
                else:
                    text += " (after one re-run)"
            stops = st.setdefault("host_stopped", {})  # per commit, kept until that commit has a final result
            if outcome in COUNTED:
                stops[sha] = stops.pop(sha, 0) + 1
                for old in list(stops)[:-20]:  # commits skipped since: keep the newest 20
                    del stops[old]
                if stops[sha] >= _env_int("WINVM_HOST_FULL_MAX", 4):
                    outcome, text = "failure", f"{text}; {stops[sha]} times on this commit: counted as failed"
            before = statuses.get(sha)  # only the nightly picks a commit that already has a green or a red
            if before in ("success", "failure") and outcome in (NOT_FULL, *TRY_LATER):  # that result stays
                word = "passed" if before == "success" else "failed"
                post(sha, before, f"{why}: {word} earlier on this commit; this run could not check everything")
                if outcome in TRY_LATER:
                    st["host_full_until"] = time.time() + host_full_pause()
                else:
                    stops.pop(sha, None)
                    st["nightly_done"] = dt.datetime.now(dt.timezone.utc).date().isoformat()
                if not stops:
                    st.pop("host_stopped")
                state_file.write_text(json.dumps(st))
                print(text, flush=True)
                if a.once:
                    return 0
                continue
            if outcome in TRY_LATER:  # not the commit's fault: no red, it runs again after the pause
                post(sha, "pending", text)
                print(text, flush=True)
                st["host_full_until"] = time.time() + host_full_pause()
                state_file.write_text(json.dumps(st))
                if a.once:
                    return 0
                continue
            stops.pop(sha, None)
            if not stops:
                st.pop("host_stopped")
            state_file.write_text(json.dumps(st))
            try:
                post(sha, outcome, text)
            except RuntimeError as e:  # left pending: the next loop runs this commit again
                print(e, flush=True)
                continue
            print(text, flush=True)
            if why == "nightly":
                st["nightly_done"] = dt.datetime.now(dt.timezone.utc).date().isoformat()
                state_file.write_text(json.dumps(st))
        if a.once or a.dry_run:
            return 0
        if not nxt:
            time.sleep(60)


if __name__ == "__main__":
    sys.exit(main())
